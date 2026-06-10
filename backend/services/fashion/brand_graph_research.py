"""Brand-graph research — Eura's model generating + enriching brand candidates,
then handing them to the deterministic vetter.

This is the LLM half of the intake pipeline (the validate/dedup half lives in
brand_graph_intake). It's what makes "Eura's vetting process" real: Eura's routed
model proposes brands for an aesthetic, or turns a bare brand NAME into a full
schema candidate, and the deterministic vetter then says NEW / DUP / INVALID. It's
also the front door to the dynamic-research path — "vet this brand I don't know"
is exactly enrich -> validate -> hedge.

The LLM call is injectable (`completer`) so every caller can be unit-tested
offline; the default routes through model_router's `research_extraction` task
(gpt-4o-mini), the same way the taste judge routes its call. LLM knowledge only
for now — web grounding (Tavily/Kimi) is the dynamic-research build.

READ-ONLY over the live graph. Nothing here writes brand_graph.jsonl; the optional
vetting log is a SEPARATE training-data file (candidate -> human decision).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from services.fashion.brand_graph_intake import (
    _slugify,
    build_generation_prompt,
    review_batch,
)

logger = logging.getLogger(__name__)

# An async completer: prompt -> raw model text. Default uses Eura's routed model.
Completer = Callable[[str], Awaitable[str]]

_RESEARCH_TASK = "research_extraction"  # gpt-4o-mini via model_router

_ENRICH_PROMPT = (
    "You are cataloguing a menswear brand for a curated style graph.\n"
    "Brand: {name}\n\n"
    "Return ONLY a single JSON object with these fields (no prose, no markdown):\n"
    '  "brand": lowercase_snake_case slug\n'
    '  "full_name": display name\n'
    '  "aliases": [] alternate names users might say\n'
    '  "tier": one of entry | entry_plus | accessible | premium | luxury (or X_to_Y)\n'
    '  "price_range": "$min-max" for the brand\'s core pieces\n'
    '  "taste_directions": the DISTINCTIVE style tags from [{tastes}] (avoid casual-default unless apt)\n'
    '  "best_categories": what they\'re genuinely good at, from [{cats}]\n'
    '  "skip_categories": what NOT to buy from them\n'
    '  "adjacencies": [] sibling brands at a similar position\n'
    '  "url": the real brand homepage\n'
    '  "source_why": ONE line on what this brand is / who it\'s for\n'
    '  "confidence": high | medium | low (your certainty on tier/price/fit)\n\n'
    "Use ONLY the vocab given. Do NOT invent eura_take or quality_note. If you don't "
    "recognize the brand, set confidence='low' and say so in source_why."
)


async def _default_completer(prompt: str) -> str:
    """Route the prompt through Eura's research model (model_router)."""
    from services.llm.model_router import get_client, get_model_for_task

    client = get_client(_RESEARCH_TASK)
    model = get_model_for_task(_RESEARCH_TASK)
    resp = await client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.4,
        max_tokens=3000,
    )
    return resp.choices[0].message.content or ""


def _strip_fence(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t.split("\n", 1)[-1] if "\n" in t else t
        if t.lstrip().lower().startswith("json"):
            t = t.lstrip()[4:]
    return t.strip()


def parse_json_array(content: str) -> list[dict[str, Any]]:
    """Parse a JSON array of candidate objects out of model text (tolerates fences
    and leading prose). Returns [] on failure rather than raising."""
    t = _strip_fence(content)
    try:
        data = json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\[.*\]", t, re.DOTALL)
        if not m:
            logger.warning("brand research: no JSON array found in model output")
            return []
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return []
    if isinstance(data, dict):
        data = data.get("brands") or data.get("candidates") or [data]
    return [d for d in data if isinstance(d, dict)]


def parse_json_object(content: str, *, fallback_name: str = "") -> dict[str, Any]:
    """Parse a single candidate object from model text. On failure, returns a
    minimal stub so the vetter still reports it (as INVALID) rather than dropping it."""
    t = _strip_fence(content)
    try:
        obj = json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.DOTALL)
        obj = json.loads(m.group(0)) if m else {}
    if not isinstance(obj, dict):
        obj = {}
    if not obj.get("brand") and (obj.get("full_name") or fallback_name):
        obj["brand"] = _slugify(obj.get("full_name") or fallback_name)
    if fallback_name and not obj.get("full_name"):
        obj["full_name"] = fallback_name
    return obj


async def generate_candidates(
    aesthetic: str, count: int = 20, *, completer: Completer | None = None, graph: Any = None
) -> list[dict[str, Any]]:
    """Eura proposes `count` brand candidates for an aesthetic (exact schema)."""
    prompt = build_generation_prompt(aesthetic, count, graph)
    raw = await (completer or _default_completer)(prompt)
    return parse_json_array(raw)


async def enrich_brand(name: str, *, completer: Completer | None = None) -> dict[str, Any]:
    """Turn a bare brand NAME into a full schema candidate via Eura's model."""
    from services.fashion.brand_graph_schema import CANONICAL_CATEGORIES, TASTE_DIRECTIONS

    prompt = _ENRICH_PROMPT.format(
        name=name,
        cats=", ".join(sorted(CANONICAL_CATEGORIES)),
        tastes=", ".join(sorted(TASTE_DIRECTIONS)),
    )
    raw = await (completer or _default_completer)(prompt)
    return parse_json_object(raw, fallback_name=name)


async def propose_and_vet(
    aesthetic: str, count: int = 20, *, completer: Completer | None = None, graph: Any = None
) -> dict[str, Any]:
    """Generate a batch for an aesthetic and vet it -> review report."""
    candidates = await generate_candidates(aesthetic, count, completer=completer, graph=graph)
    report = review_batch(candidates, graph)
    report["aesthetic"] = aesthetic
    return report


async def vet_brands(brands: list[Any], *, completer: Completer | None = None, graph: Any = None) -> dict[str, Any]:
    """Vet a list of brand NAMES (Eura enriches each) and/or full candidate dicts."""
    candidates: list[dict[str, Any]] = []
    for b in brands:
        if isinstance(b, str):
            candidates.append(await enrich_brand(b, completer=completer))
        elif isinstance(b, dict):
            candidates.append(b)
    return review_batch(candidates, graph)


# --- Training-data tap ----------------------------------------------------------
# Every proposal/vet row and every human decision can be appended to a JSONL, so
# the accumulated (candidate -> accept/reject) pairs become a labeled set to train
# an Eura vetting model later. SEPARATE from the curated graph.

_DEFAULT_LOG = "brand_vetting_log.jsonl"


def log_rows(report: dict[str, Any], *, source: str, path: str | Path | None = None) -> int:
    """Append each reviewed candidate (with its NEW/DUP/INVALID verdict) to the
    vetting log, decision left null for a later human label. Returns rows written."""
    path = Path(path or _DEFAULT_LOG)
    rows = report.get("rows", [])
    with path.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(
                json.dumps(
                    {
                        "source": source,
                        "brand": r.get("brand"),
                        "status": r.get("status"),
                        "errors": r.get("errors"),
                        "candidate": r.get("candidate"),
                        "decision": None,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    return len(rows)


def record_decision(brand: str, decision: str, *, note: str = "", path: str | Path | None = None) -> dict[str, Any]:
    """Append a human accept/reject label for a brand to the vetting log."""
    decision = decision.strip().lower()
    if decision not in ("accept", "reject"):
        return {"error": "decision must be 'accept' or 'reject'"}
    path = Path(path or _DEFAULT_LOG)
    entry = {"source": "human_decision", "brand": brand, "decision": decision, "note": note}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return {"ok": True, **entry}
