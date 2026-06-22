"""brand_graph_normalize — give every brand entry an IDENTICAL field set.

The graph grew in two waves, so it carries two entry SHAPES (board #118 / CD #118):
  - 30 "rich" brands (the original curated set) carry audience / vibe_sentence /
    avoid_for / budget_alternatives / aspiration_alternatives / sub_lines.
  - 74 "base-only" brands (later gpt-4o-mini staging) carry only the base fields +
    `url`, and are MISSING the six rich fields above.

A forked shape is a quiet correctness hazard: the substitution engine reads
`aspiration_alternatives`, so a brand missing the key simply never substitutes (the
sparse-edge problem the Theo A/B hit, board #115-117). This module is the DETERMINISTIC
half of the fix — it guarantees every entry has the same keys in the same order, filling
absent keys with empty defaults (NEVER fabricating content; the LLM edge-intake pass
sources the actual values). Run `audit_uniformity` to verify the file is uniform.

No LLM, no network — pure data shaping. The brand graph is Marcus's curated data, so
the default output path is a SEPARATE normalized file, not an in-place rewrite.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_DATA = Path(__file__).resolve().parent / "data"
_GRAPH = _DATA / "brand_graph.jsonl"

# The canonical, uniform field order every entry should carry. Mirrors the rich-brand
# layout (so a normalized base brand reads identically to a curated one) with `url`
# slotted after the identity/voice block.
CANONICAL_FIELDS: tuple[str, ...] = (
    "brand",
    "full_name",
    "aliases",
    "tier",
    "price_range",
    "taste_directions",
    "audience",
    "vibe_sentence",
    "best_categories",
    "skip_categories",
    "quality_note",
    "eura_take",
    "adjacencies",
    "url",
    "avoid_for",
    "budget_alternatives",
    "aspiration_alternatives",
    "sub_lines",
)

# Empty default per field by type. brand/full_name/tier/price_range are intrinsic
# identity — they have no default and are expected to already be present.
_LIST_FIELDS = (
    "aliases",
    "taste_directions",
    "best_categories",
    "skip_categories",
    "adjacencies",
    "avoid_for",
    "budget_alternatives",
    "aspiration_alternatives",
)
_STR_FIELDS = ("audience", "vibe_sentence", "quality_note", "eura_take", "url")
_DICT_FIELDS = ("sub_lines",)
_REQUIRED = ("brand", "full_name", "tier", "price_range")


def _default_for(field: str) -> Any:
    if field in _LIST_FIELDS:
        return []
    if field in _STR_FIELDS:
        return ""
    if field in _DICT_FIELDS:
        return {}
    return ""


def normalize_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of `entry` carrying every CANONICAL_FIELDS key in canonical order,
    absent keys filled with their empty default. Existing values are preserved verbatim
    (no coercion, no content invented). Any extra keys not in CANONICAL_FIELDS are kept
    at the end so nothing is silently dropped."""
    out: dict[str, Any] = {}
    for field in CANONICAL_FIELDS:
        out[field] = entry.get(field, _default_for(field))
    for k, v in entry.items():  # preserve any non-canonical extras (e.g. future fields)
        if k not in out:
            out[k] = v
    return out


def missing_fields(entry: dict[str, Any]) -> list[str]:
    """Canonical fields absent from `entry` (the gaps a normalize would fill)."""
    return [f for f in CANONICAL_FIELDS if f not in entry]


def audit_uniformity(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Report whether all entries share the canonical key set. Returns the per-field
    presence count, the entries still missing each field, and a `uniform` flag — the
    'verify all 104 brands have identical formats' check (CD #118)."""
    n = len(entries)
    present: dict[str, int] = {f: 0 for f in CANONICAL_FIELDS}
    gaps: dict[str, list[str]] = {f: [] for f in CANONICAL_FIELDS}
    missing_required: list[str] = []
    for e in entries:
        slug = e.get("brand", "?")
        for f in CANONICAL_FIELDS:
            if f in e:
                present[f] += 1
            else:
                gaps[f].append(slug)
        for r in _REQUIRED:
            if not e.get(r):
                missing_required.append(slug)
    nonuniform = {f: c for f, c in present.items() if c != n}
    return {
        "total": n,
        "uniform": not nonuniform,
        "present": present,
        "fields_not_universal": nonuniform,  # field -> count present (< n)
        "gaps": {f: g for f, g in gaps.items() if g},  # field -> brands missing it
        "missing_required": sorted(set(missing_required)),
    }


def read_graph(path: str | Path = _GRAPH) -> list[dict[str, Any]]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def normalize_graph_file(path: str | Path = _GRAPH, out_path: str | Path | None = None) -> dict[str, Any]:
    """Normalize every entry in the graph file. Writes to `out_path` (default: a sibling
    `*.normalized.jsonl`, so Marcus's curated file is never rewritten in place). Returns
    the before/after uniformity audit."""
    path = Path(path)
    entries = read_graph(path)
    before = audit_uniformity(entries)
    normalized = [normalize_entry(e) for e in entries]
    after = audit_uniformity(normalized)
    target = Path(out_path) if out_path else path.with_suffix(".normalized.jsonl")
    target.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in normalized) + "\n", encoding="utf-8")
    return {"out": str(target), "before": before, "after": after}


def main() -> None:
    import sys

    if "--audit" in sys.argv:
        audit = audit_uniformity(read_graph())
        print(json.dumps(audit, ensure_ascii=False, indent=2))
        return
    result = normalize_graph_file()
    print(f"normalized {result['after']['total']} entries -> {result['out']}")
    print(f"uniform before: {result['before']['uniform']}  after: {result['after']['uniform']}")
    if result["before"]["gaps"]:
        print("filled gaps:")
        for field, brands in result["before"]["gaps"].items():
            print(f"  {field}: {len(brands)} brands")


if __name__ == "__main__":
    main()
