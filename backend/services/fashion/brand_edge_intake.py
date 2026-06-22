"""brand_edge_intake — one-shot frontier batch that proposes substitution EDGES.

The budget-substitution engine (board #114/#115) reads `aspiration_alternatives` to
route a shopper DOWN from an over-budget brand to its value cousin. Only 30/104 brands
carry edges today, clustered in old-money/minimal — so the Theo A/B barely fired
(board #115-117). This module proposes edges for the rest, BOTH directions:

  - aspiration_alternatives : the pricier brands in the same lane this brand is a value
                              precursor to (value -> premium; the stored convention the
                              engine inverts to substitute down).
  - budget_alternatives     : the cheaper brands that serve as a value alternative to
                              this brand (premium -> value; the explicit down edge).

For brands also missing the rich descriptive block (the 74 base-only entries, CD #118)
it additionally proposes audience / vibe_sentence / avoid_for so a merged entry reads
identically to a curated one. It NEVER touches eura_take or quality_note — those are
Eura's/the human's authored voice.

This is PROPOSE-only: output is a staged X->Y table for Marcus to scan (approve /
correct / reject), mirroring brand intake. Nothing is written to brand_graph.jsonl here.

Frontier model: routed `brand_intake_research` = claude-sonnet-4-6 (NOT gpt-4o-mini —
edge judgment is the same lane-and-tier reasoning brand vetting needs). The completer is
injectable so tests run offline with a fake.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from services.fashion.brand_graph_research import parse_json_object

logger = logging.getLogger(__name__)

Completer = Callable[[str], Awaitable[str]]

_EDGE_TASK = "brand_intake_research"  # claude-sonnet-4-6 via model_router
_DATA = Path(__file__).resolve().parent / "data"
_STAGING = _DATA / "brand_edge_staging.jsonl"
_MAX_EDGES = 4  # cap per direction — a value cousin set, not an exhaustive list
_CONCURRENCY = 6

# Fields the LLM may propose for a base-only brand (never voice fields).
_RICH_TEXT = ("audience", "vibe_sentence")
_RICH_LIST = ("avoid_for",)


async def _default_completer(prompt: str) -> str:
    from services.llm.task_completer import complete

    return await complete(_EDGE_TASK, prompt, max_tokens=1200, temperature=0.3)


def _roster(graph_brands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compact, model-facing roster: only the fields needed to pick lane-and-tier
    appropriate edge targets, keyed by the canonical slug."""
    out = []
    for b in graph_brands:
        out.append(
            {
                "slug": b.get("brand"),
                "tier": b.get("tier"),
                "price_range": b.get("price_range"),
                "taste": b.get("taste_directions") or [],
                "categories": b.get("best_categories") or [],
            }
        )
    return out


def build_edge_prompt(entry: dict[str, Any], roster: list[dict[str, Any]], *, need_rich: bool) -> str:
    """Prompt the frontier model to propose edges (and, if need_rich, the descriptive
    block) for ONE brand, choosing targets only from the roster slugs. Three directions:
    aspiration (up), budget (down), and adjacent (same-tier lateral peer)."""
    slug = entry.get("brand")
    roster_lines = "\n".join(
        f"  {r['slug']} | {r['tier']} | {r['price_range']} | taste={','.join(r['taste'])} | "
        f"cats={','.join(r['categories'])}"
        for r in roster
        if r["slug"] != slug
    )
    rich_block = ""
    if need_rich:
        rich_block = (
            '  "audience": "one line on who wears this brand",\n'
            '  "vibe_sentence": "1-2 sentences on the brand\'s point of view (descriptive, not a sales pitch)",\n'
            '  "avoid_for": ["use-cases or category slugs this brand is the WRONG pick for"],\n'
        )
    return (
        "You are a menswear brand expert mapping SUBSTITUTION edges between brands in a "
        "curated graph. For the target brand below, map its cousins in THREE directions so "
        "a shopper can be rerouted within the same taste lane.\n\n"
        f"TARGET BRAND:\n  slug: {slug}\n  full_name: {entry.get('full_name')}\n"
        f"  tier: {entry.get('tier')}\n  price_range: {entry.get('price_range')}\n"
        f"  taste_directions: {entry.get('taste_directions')}\n"
        f"  best_categories: {entry.get('best_categories')}\n\n"
        "PICK TARGETS ONLY FROM THIS ROSTER (use the exact slug; never invent a brand):\n"
        f"{roster_lines}\n\n"
        "Rules:\n"
        "- aspiration_alternatives: 1-4 slugs of PRICIER brands in the same lane this brand "
        "is a value precursor to (this brand -> aspires UP). Empty if none fit.\n"
        "- budget_alternatives: 1-4 slugs of CHEAPER brands in the same lane that are a "
        "genuine value alternative DOWN from this brand. Empty if none fit.\n"
        "- adjacencies: 1-4 slugs of SAME-TIER LATERAL peers — similarly priced brands in "
        "the same or closely adjacent lane that are neither clearly pricier nor cheaper, "
        "just a sideways alternative (e.g. two similarly-priced heritage boot makers). "
        "Empty if none fit.\n"
        "- A brand goes in AT MOST ONE direction. Same TASTE lane matters more than exact "
        "category. Never list the brand itself. Never cross a wildly different aesthetic "
        "(don't pair streetwear with old-money).\n"
        "- Prefer a SMALL, high-confidence set over a long stretchy one.\n\n"
        "Respond ONLY with a JSON object:\n"
        "{\n"
        '  "aspiration_alternatives": ["slug", ...],\n'
        '  "budget_alternatives": ["slug", ...],\n'
        '  "adjacencies": ["slug", ...],\n'
        f"{rich_block}"
        '  "reasoning": "one short sentence on the lane logic"\n'
        "}"
    )


def _slugify(name: str) -> str:
    """'A.P.C.' / 'Dr. Martens' -> the canonical slug ('a_p_c' / 'dr_martens'), so a
    free-text adjacency name resolves to a roster slug."""
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def _clean_slugs(values: Any, valid: set[str], self_slug: str, *, slugify: bool = False) -> list[str]:
    """Keep only in-roster slugs, drop self + dupes, cap the count — so a hallucinated or
    self-referential target never reaches the staged table. With slugify=True, free-text
    names ('Timberland') are normalized to slugs first."""
    seen: set[str] = set()
    out: list[str] = []
    for v in values or []:
        s = _slugify(v) if slugify else str(v).strip()
        if s in valid and s != self_slug and s not in seen:
            seen.add(s)
            out.append(s)
        if len(out) >= _MAX_EDGES:
            break
    return out


def _merge_cap(existing: list[str], proposed: list[str]) -> list[str]:
    """Union existing + proposed (existing first, preserving curator order), capped."""
    out = list(existing)
    for s in proposed:
        if s not in out:
            out.append(s)
        if len(out) >= _MAX_EDGES:
            break
    return out[:_MAX_EDGES]


async def propose_for_brand(
    entry: dict[str, Any],
    roster: list[dict[str, Any]],
    valid_slugs: set[str],
    *,
    completer: Completer,
    need_rich: bool,
) -> dict[str, Any]:
    """Propose one brand's three-direction edges (+ rich block if needed). PRESERVES the
    curator's existing aspiration/budget edges (never clobbered — fills only when empty),
    UNIONS adjacencies (slug-normalizing the free-text ones already on the entry). On a
    model/parse failure, returns the record with the existing edges intact + an error
    note so the brand still appears in the review (never silently dropped)."""
    slug = entry.get("brand")
    existing_asp = _clean_slugs(entry.get("aspiration_alternatives"), valid_slugs, slug)
    existing_bud = _clean_slugs(entry.get("budget_alternatives"), valid_slugs, slug)
    existing_adj = _clean_slugs(entry.get("adjacencies"), valid_slugs, slug, slugify=True)
    prompt = build_edge_prompt(entry, roster, need_rich=need_rich)
    rec: dict[str, Any] = {
        "brand": slug,
        "aspiration_alternatives": existing_asp,
        "budget_alternatives": existing_bud,
        "adjacencies": existing_adj,
        "_review": {
            "need_rich": need_rich,
            "preserved_aspiration": bool(existing_asp),
            "reasoning": "",
            "error": None,
        },
    }
    try:
        raw = await completer(prompt)
        obj = parse_json_object(raw, fallback_name=slug or "")
    except Exception as e:
        rec["_review"]["error"] = str(e)
        return rec
    prop_asp = _clean_slugs(obj.get("aspiration_alternatives"), valid_slugs, slug)
    prop_bud = _clean_slugs(obj.get("budget_alternatives"), valid_slugs, slug)
    prop_adj = _clean_slugs(obj.get("adjacencies"), valid_slugs, slug)
    asp = existing_asp or prop_asp  # preserve curator edges
    bud = existing_bud or prop_bud  # fill only when missing
    adj = _merge_cap(existing_adj, prop_adj)  # union existing + proposed
    # Mutual exclusivity: a brand belongs to ONE direction. The model often double-lists a
    # similar-priced peer as both budget AND adjacent — precedence aspiration > adjacent >
    # budget keeps it LATERAL rather than a wrong budget-down (the timberland/dr_martens case).
    asp_set = set(asp)
    adj = [s for s in adj if s not in asp_set]
    drop = asp_set | set(adj)
    bud = [s for s in bud if s not in drop]
    rec["aspiration_alternatives"] = asp
    rec["budget_alternatives"] = bud
    rec["adjacencies"] = adj
    rec["_review"]["reasoning"] = str(obj.get("reasoning", "")).strip()
    if need_rich:
        for f in _RICH_TEXT:
            val = str(obj.get(f, "")).strip()
            if val:
                rec[f] = val
        for f in _RICH_LIST:
            vals = [str(v).strip() for v in (obj.get(f) or []) if str(v).strip()]
            if vals:
                rec[f] = vals
    return rec


def _needs_rich(entry: dict[str, Any]) -> bool:
    return not entry.get("vibe_sentence")  # the tell for a base-only entry


async def propose_all(
    graph_brands: list[dict[str, Any]],
    *,
    completer: Completer | None = None,
    targets: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Propose edges across the graph (CD #118 scope = ALL brands: fully edge the base-
    only set, fill the rich set's missing directions while preserving their aspiration
    edges). The roster is ALWAYS the full graph (so any brand can be an edge target);
    `targets` defaults to every brand but can be narrowed (tests / a partial re-run).
    Concurrency-bounded so the one-shot batch doesn't hammer the API."""
    completer = completer or _default_completer
    roster = _roster(graph_brands)
    valid = {r["slug"] for r in roster if r["slug"]}
    work = targets if targets is not None else graph_brands
    sem = asyncio.Semaphore(_CONCURRENCY)

    async def _one(entry: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            return await propose_for_brand(entry, roster, valid, completer=completer, need_rich=_needs_rich(entry))

    return await asyncio.gather(*[_one(e) for e in work])


def write_staging(records: list[dict[str, Any]], path: str | Path = _STAGING) -> str:
    path = Path(path)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
    return str(path)


def edge_table_markdown(records: list[dict[str, Any]]) -> str:
    """The X->Y review table for Marcus's 15-min scan (approve / correct / reject)."""
    lines = [
        "# Proposed substitution edges (CD #118 — propose/dispose)",
        "",
        f"{len(records)} brands. `aspiration` = pricier cousins UP; `budget` = cheaper "
        "alternatives DOWN; `adjacent` = same-tier lateral peers. A ✓ on aspiration means "
        "the curator's existing edges were PRESERVED (not model-proposed).",
        "",
        "| Brand | ↑ aspiration | ↓ budget | ↔ adjacent | lane logic |",
        "|-------|--------------|----------|------------|------------|",
    ]
    for r in sorted(records, key=lambda x: x.get("brand", "")):
        rev = r.get("_review", {})
        kept = "✓ " if rev.get("preserved_aspiration") else ""
        up = kept + (", ".join(r.get("aspiration_alternatives") or []) or "—")
        down = ", ".join(r.get("budget_alternatives") or []) or "—"
        side = ", ".join(r.get("adjacencies") or []) or "—"
        err = rev.get("error")
        note = f"⚠️ {err}" if err else (rev.get("reasoning", "") or "")
        lines.append(f"| {r.get('brand')} | {up} | {down} | {side} | {note} |")
    return "\n".join(lines) + "\n"
