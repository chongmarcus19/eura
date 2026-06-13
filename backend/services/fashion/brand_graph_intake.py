"""Brand-graph intake: turn an LLM candidate batch into a fast vetting sheet +
graph-ready staging records.

The expansion method (per the harness findings doc): per aesthetic, an LLM chat
generates 50-100 candidate brands in the exact schema, each with a real URL, a
one-line "why", and a confidence flag; then humans (Marcus + founder) vet each —
confirm the aesthetic, correct tier/price, drop the misses — before it enters the
graph. The opinionated `eura_take` / `quality_note` (Eura's voice, the moat) are
authored ON ACCEPTANCE, never generated.

This module is the machinery around that human step:

  build_generation_prompt()  the prompt that makes the chat emit exact-schema
                             candidates (with the controlled category vocab inline
                             and existing slugs listed to avoid dupes).
  review_batch()             validate + dedup a candidate batch -> a per-candidate
                             verdict (NEW / DUP / INVALID) you can skim in seconds.
  to_staging_record()        normalize an accepted candidate into a graph-shaped
                             record with blank voice fields for you to author.

It is READ-ONLY over Marcus's brand_graph.jsonl — it never writes there. `--accept`
writes passing, non-duplicate candidates to a SEPARATE staging .jsonl that you
review, author the voice on, and merge by hand.

CLI:
  cd backend && python -m services.fashion.brand_graph_intake candidates.json
  cd backend && python -m services.fashion.brand_graph_intake candidates.json --accept --out staging.jsonl
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from services.fashion.brand_graph_schema import (
    CANONICAL_CATEGORIES,
    TASTE_DIRECTIONS,
    canonical_category,
    validate_entry,
)

# Candidate-only metadata the LLM supplies to speed vetting; kept on the staging
# record (the live loader ignores unknown keys) but not part of the taste/quality
# schema. confidence helps you triage; url + why let you verify in seconds.
_INTAKE_FIELDS: tuple[str, ...] = ("url", "confidence", "source_why")
_CONFIDENCE = ("high", "medium", "low")

# Field order for staging records — mirrors the existing graph entries so a merged
# line reads the same. Voice fields land blank, to author on acceptance.
_GRAPH_FIELD_ORDER: tuple[str, ...] = (
    "brand",
    "full_name",
    "aliases",
    "tier",
    "price_range",
    "taste_directions",
    "best_categories",
    "skip_categories",
    "adjacencies",
    "sub_lines",
    "caveat",
    "url",
    "confidence",
    "source_why",
    "eura_take",
    "quality_note",
    "user_take",
)


def _slugify(name: str) -> str:
    return re.sub(r"[\s-]+", "_", (name or "").strip().lower()).strip("_")


def _existing_slugs(graph: Any) -> set[str]:
    return set(getattr(graph, "brands", {}).keys())


def _safe_graph() -> Any:
    try:
        from services.fashion.brand_graph import get_brand_graph

        return get_brand_graph()
    except Exception:
        return None


def dedup_check(candidate: dict[str, Any], graph: Any) -> tuple[str, str]:
    """Return (verdict, detail): 'new', 'duplicate' (slug/full_name/alias already
    in the graph), or 'collision' (an alias resolves to a DIFFERENT existing
    brand). Deterministic — uses the graph's own resolver, no fuzzy matching."""
    if graph is None:
        return "new", "graph unavailable — cannot dedup"
    slug = candidate.get("brand") or _slugify(candidate.get("full_name", ""))
    names = [slug, candidate.get("full_name", ""), *(candidate.get("aliases") or [])]
    hits: set[str] = set()
    for name in names:
        if not name:
            continue
        rec = graph.get_brand(name)
        if rec is not None:
            hits.add(str(rec.get("brand", "")).lower())
    if not hits:
        return "new", "not in graph"
    if slug and hits == {slug.lower()}:
        return "duplicate", f"already in graph as {slug!r}"
    return "duplicate" if slug.lower() in hits else "collision", f"resolves to existing {sorted(hits)}"


def review_candidate(candidate: dict[str, Any], graph: Any) -> dict[str, Any]:
    """Validate one candidate against the schema + dedup it. Returns a verdict row."""
    if not candidate.get("brand") and candidate.get("full_name"):
        candidate = {**candidate, "brand": _slugify(candidate["full_name"])}
    validation = validate_entry(candidate)
    verdict, dup_detail = dedup_check(candidate, graph)

    notes: list[str] = []
    conf = candidate.get("confidence")
    if conf not in _CONFIDENCE:
        notes.append(f"confidence {conf!r} not in {_CONFIDENCE}")
    if not candidate.get("url"):
        notes.append("no url to verify against")
    if not candidate.get("source_why"):
        notes.append("no one-line 'why'")
    unmapped = [c for c in candidate.get("best_categories", []) or [] if canonical_category(c) is None]

    if validation["errors"]:
        status = "INVALID"
    elif verdict in ("duplicate", "collision"):
        status = "DUP"
    else:
        status = "NEW"
    return {
        "status": status,
        "brand": candidate.get("brand"),
        "full_name": candidate.get("full_name"),
        "dedup": verdict,
        "dedup_detail": dup_detail,
        "errors": validation["errors"],
        "warnings": validation["warnings"],
        "intake_notes": notes,
        "unmapped_categories": unmapped,
        "candidate": candidate,
    }


def review_batch(candidates: list[dict[str, Any]], graph: Any = None) -> dict[str, Any]:
    """Validate + dedup a whole candidate batch. Returns a summary + per-candidate
    rows. Acceptable candidates are status NEW with no errors."""
    graph = graph if graph is not None else _safe_graph()
    rows = [review_candidate(c, graph) for c in candidates if isinstance(c, dict)]
    summary = {
        "total": len(rows),
        "new": sum(1 for r in rows if r["status"] == "NEW"),
        "dup": sum(1 for r in rows if r["status"] == "DUP"),
        "invalid": sum(1 for r in rows if r["status"] == "INVALID"),
    }
    return {"summary": summary, "rows": rows}


def to_staging_record(candidate: dict[str, Any]) -> dict[str, Any]:
    """Normalize an accepted candidate into a graph-shaped record with blank voice
    fields (eura_take / quality_note) for authoring on acceptance."""
    rec: dict[str, Any] = {}
    brand = candidate.get("brand") or _slugify(candidate.get("full_name", ""))
    src = {**candidate, "brand": brand}
    for f in _GRAPH_FIELD_ORDER:
        if f in ("eura_take", "quality_note"):
            rec[f] = ""  # author on acceptance — never generated
        elif f in src and src[f] not in (None, ""):
            rec[f] = src[f]
    return rec


def build_generation_prompt(aesthetic: str, count: int = 50, graph: Any = None) -> str:
    """The prompt to hand an LLM chat so it emits exact-schema candidates: real URL,
    one-line why, confidence; controlled category vocab inline; existing slugs to
    avoid; and an explicit instruction NOT to write Eura's voice fields."""
    graph = graph if graph is not None else _safe_graph()
    existing = sorted(_existing_slugs(graph)) if graph is not None else []
    cats = ", ".join(sorted(CANONICAL_CATEGORIES))
    tastes = ", ".join(sorted(TASTE_DIRECTIONS))
    avoid = ", ".join(existing) if existing else "(none loaded)"
    return (
        f"Generate {count} menswear brand candidates for the '{aesthetic}' aesthetic.\n\n"
        "Output ONLY a JSON array. Each element is one brand object with these fields:\n"
        '  "brand": lowercase_snake_case slug (e.g. "drakes")\n'
        '  "full_name": display name (e.g. "Drake\'s")\n'
        '  "aliases": [] optional alternate names users might say\n'
        '  "tier": one of entry | entry_plus | accessible | premium | luxury (or X_to_Y)\n'
        '  "price_range": "$min-max" for the brand\'s core pieces\n'
        f'  "taste_directions": subset of [{tastes}] — pick the DISTINCTIVE ones, not just casual-default\n'
        f'  "best_categories": subset of [{cats}] — what they are genuinely good at\n'
        '  "skip_categories": what to NOT buy from them (categories or short anti-patterns)\n'
        '  "adjacencies": [] sibling brands at a similar position\n'
        '  "url": the real brand homepage\n'
        '  "source_why": ONE line on why it belongs to this aesthetic\n'
        '  "confidence": high | medium | low (your certainty on tier/price/fit)\n\n'
        "Rules:\n"
        f"- Use ONLY the category and taste vocab above; if something doesn't fit, pick the closest.\n"
        "- Prefer distinctive taste tags; do not put casual-default on everything.\n"
        "- Do NOT invent eura_take or quality_note — those are authored by a human on acceptance.\n"
        "- Be honest with confidence; mark emerging/uncertain labels 'low'.\n"
        f"- Do NOT duplicate brands already in the graph: {avoid}\n"
    )


# --- CLI ------------------------------------------------------------------------


def _fmt_row(r: dict[str, Any]) -> str:
    c = r["candidate"]
    head = f"[{r['status']}] {r['brand']} ({r.get('full_name') or '?'}) -- {c.get('tier', '?')} {c.get('price_range', '?')} | conf={c.get('confidence', '?')}"
    lines = [head]
    if c.get("url"):
        lines.append(f"    url: {c['url']}")
    if c.get("source_why"):
        lines.append(f"    why: {c['source_why']}")
    if c.get("best_categories"):
        lines.append(f"    categories: {', '.join(c['best_categories'])}")
    for e in r["errors"]:
        lines.append(f"    ERROR: {e}")
    if r["dedup"] != "new":
        lines.append(f"    DEDUP: {r['dedup_detail']}")
    return "\n".join(lines)


def main() -> None:
    args = sys.argv[1:]
    if not args:
        print("usage: python -m services.fashion.brand_graph_intake <candidates.json> [--accept] [--out staging.jsonl]")
        sys.exit(2)
    path = Path(args[0])
    accept = "--accept" in args
    out = Path(args[args.index("--out") + 1]) if "--out" in args else Path("brand_graph_staging.jsonl")

    candidates = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(candidates, dict):
        candidates = candidates.get("brands") or candidates.get("candidates") or [candidates]
    result = review_batch(candidates)
    s = result["summary"]
    print(f"intake -- {path}: {s['total']} candidates | {s['new']} NEW | {s['dup']} DUP | {s['invalid']} INVALID\n")
    for r in result["rows"]:
        print(_fmt_row(r))
        print()

    if accept:
        accepted = [r["candidate"] for r in result["rows"] if r["status"] == "NEW"]
        with out.open("w", encoding="utf-8") as f:
            for c in accepted:
                f.write(json.dumps(to_staging_record(c), ensure_ascii=False) + "\n")
        print(f"wrote {len(accepted)} staging records -> {out}  (author eura_take/quality_note, then merge)")


if __name__ == "__main__":
    main()
