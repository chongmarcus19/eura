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
from services.mart.harness.domains import is_known_dropship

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


# --- Judgment stage — the genuinely "Eura" part of vetting ----------------------
# Structural review (validate + dedup) only tells you a candidate is well-formed
# and new. This stage answers the two questions that actually decide a vouch:
#   is_real      — an established brand with its own products + returns, NOT a
#                  dropshipper / white-label reseller (the Pomuyoo/Cicinia trap).
#   worth_adding — distinctive and good enough to enter Eura's curated graph,
#                  not merely real.
# Mirrors the mart legitimacy design: a DETERMINISTIC dropship guard (the authored
# blocklist) the LLM can't override, plus Eura's model judgment + a hedged take.
# Still not a vouch — the human authors eura_take and merges.

_RECOMMENDATIONS = ("add", "watch", "reject")

_JUDGE_PROMPT = (
    "You are Eura, a taste-first menswear stylist deciding whether a brand belongs in your "
    "CURATED brand graph — the small set of labels you personally vouch for.\n\n"
    "Brand: {name}\n"
    "What's known so far: {summary}\n\n"
    "Judge it honestly and skeptically. Return ONLY a JSON object:\n"
    '  "is_real": true|false  (an established real brand with its own products and returns, '
    "NOT a dropshipper / white-label / marketplace reseller)\n"
    '  "legitimacy_note": one line on why it is or isn\'t real\n'
    '  "worth_adding": true|false  (distinctive and good enough to VOUCH for, not just real)\n'
    f'  "recommendation": one of {list(_RECOMMENDATIONS)}\n'
    '  "eura_view": one hedged line in your voice on what this brand is and who it\'s for '
    "(a first impression, NOT a final vouch)\n"
    '  "confidence": "high"|"medium"|"low"\n'
    '  "reason": one line justifying the recommendation\n\n'
    "If you don't recognize the brand, give your best guess and set confidence low. A real "
    "brand can still be 'watch' or 'reject' if it's generic, off-taste, or redundant."
)


def _candidate_summary(c: dict[str, Any]) -> str:
    bits = [
        f"tier={c.get('tier', '?')}",
        f"price={c.get('price_range', '?')}",
        f"categories={c.get('best_categories', [])}",
        f"taste={c.get('taste_directions', [])}",
    ]
    if c.get("url"):
        bits.append(f"url={c['url']}")
    if c.get("source_why"):
        bits.append(f"why={c['source_why']}")
    return " | ".join(bits)


def _normalize_judgment(j: dict[str, Any]) -> dict[str, Any]:
    rec = str(j.get("recommendation", "")).strip().lower()
    return {
        "is_real": bool(j.get("is_real", False)),
        "legitimacy_note": str(j.get("legitimacy_note", "")),
        "worth_adding": bool(j.get("worth_adding", False)),
        "recommendation": rec if rec in _RECOMMENDATIONS else "watch",
        "eura_view": str(j.get("eura_view", "")),
        "confidence": str(j.get("confidence", "")).strip().lower() or "low",
        "reason": str(j.get("reason", "")),
    }


async def judge_brand(candidate: dict[str, Any], *, completer: Completer | None = None) -> dict[str, Any]:
    """Eura's quality judgment on one candidate: is_real, worth_adding, a hedged
    take, and a recommendation (add/watch/reject). A deterministic known-dropship
    hit overrides the LLM to is_real=False / reject, independent of taste."""
    name = candidate.get("full_name") or candidate.get("brand") or ""
    prompt = _JUDGE_PROMPT.format(name=name, summary=_candidate_summary(candidate))
    raw = await (completer or _default_completer)(prompt)
    judgment = _normalize_judgment(parse_json_object(raw))

    # Deterministic guard — the authored dropship blocklist beats the model.
    if is_known_dropship(name, candidate.get("brand", ""), candidate.get("url", ""), candidate.get("source_why", "")):
        judgment.update(
            {
                "is_real": False,
                "worth_adding": False,
                "recommendation": "reject",
                "legitimacy_note": "on the authored known-dropship blocklist (deterministic, overrides the model)",
                "dropship_flag": True,
            }
        )
    else:
        judgment["dropship_flag"] = False
    return judgment


async def _attach_judgment(report: dict[str, Any], completer: Completer | None) -> dict[str, Any]:
    """Run judge_brand on the NEW (structurally valid, novel) rows — the ones you'd
    actually consider adding. DUP is already in the graph; INVALID is malformed."""
    for r in report.get("rows", []):
        if r["status"] == "NEW":
            r["judgment"] = await judge_brand(r["candidate"], completer=completer)
    return report


async def propose_and_vet(
    aesthetic: str,
    count: int = 20,
    *,
    completer: Completer | None = None,
    graph: Any = None,
    with_judgment: bool = True,
) -> dict[str, Any]:
    """Generate a batch for an aesthetic, vet it structurally, then judge the NEW
    ones (is_real / worth_adding / recommendation). with_judgment adds one LLM call
    per NEW candidate; set False for a structure-only pass."""
    candidates = await generate_candidates(aesthetic, count, completer=completer, graph=graph)
    report = review_batch(candidates, graph)
    report["aesthetic"] = aesthetic
    if with_judgment:
        await _attach_judgment(report, completer)
    return report


async def vet_brands(
    brands: list[Any],
    *,
    completer: Completer | None = None,
    graph: Any = None,
    with_judgment: bool = True,
) -> dict[str, Any]:
    """Vet a list of brand NAMES (Eura enriches each) and/or full candidate dicts,
    then judge the NEW ones for legitimacy + vouch-worthiness."""
    candidates: list[dict[str, Any]] = []
    for b in brands:
        if isinstance(b, str):
            candidates.append(await enrich_brand(b, completer=completer))
        elif isinstance(b, dict):
            candidates.append(b)
    report = review_batch(candidates, graph)
    if with_judgment:
        await _attach_judgment(report, completer)
    return report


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
                        "judgment": r.get("judgment"),  # is_real / worth_adding / recommendation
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
