"""Brand-graph schema: the controlled vocabulary + validator that makes the graph
safely extensible.

The graph today carries 66 distinct, free-text `best_categories` tokens — four
ways to say "knit" (knitwear / sweaters / cashmere_sweaters / cable_knit_sweaters),
several for sneakers (sneakers / sambas / trail_runners), six for trousers. That
fragmentation is why brand_gate can't reliably match a category to brands: it's
comparing against an un-normalized free-text field.

This module fixes that WITHOUT editing Marcus's data:

  - CANONICAL_CATEGORIES   the controlled garment taxonomy the gate matches on.
  - CATEGORY_ALIASES       free-text token -> canonical (absorbs the existing 66).
  - canonical_category()   resolve any token; None if it doesn't map yet.
  - validate_entry()       lint ONE record (required fields, valid tier / taste /
                           categories, parseable price) -> errors + warnings.
  - validate_graph_file()  lint the whole .jsonl; report drift + duplicate slugs.

New brands become gate-usable the moment they're added, as long as their
best_categories resolve here — and the linter tells you exactly what doesn't.
The graph data itself stays Marcus's to edit; this is read-only tooling over it.

Run the linter:  cd backend && python -m services.fashion.brand_graph_schema
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

# --- Controlled vocabularies ----------------------------------------------------

# The taste directions the IDF selector + brand_gate reason over. Keep in sync with
# what the graph actually uses; an unknown tag on a brand is a warning (it won't
# contribute to taste matching).
TASTE_DIRECTIONS: frozenset[str] = frozenset(
    {
        "casual-default",
        "classic",
        "minimalist",
        "streetwear",
        "fashion-forward",
        "workwear",
        "prep",
        "creative",
        "outdoor",
        "athletic",
    }
)

# Base price tiers. Compound "X_to_Y" ranges (entry_to_premium) are accepted by
# splitting on "_to_" and validating each half. `value` = cheap-but-real
# fast-fashion (SHEIN tier): real goods, low quality/ethics, carries a `caveat` and
# is only surfaced when the user signals budget/preference/function (2026-06-11
# brand-safety policy) — never a taste vouch.
BASE_TIERS: frozenset[str] = frozenset({"value", "entry", "entry_plus", "accessible", "premium", "luxury"})

# The canonical garment taxonomy brand_gate matches a need against. Deliberately
# coarse — one shelf per token — because the gate's job is "is this brand good at
# THIS kind of thing," not micro-merchandising.
CANONICAL_CATEGORIES: frozenset[str] = frozenset(
    {
        # tops
        "tees",
        "shirts",
        "polos",
        "knitwear",
        "sweatshirts",
        # bottoms
        "trousers",
        "chinos",
        "denim",
        "shorts",
        "joggers",
        # outerwear
        "outerwear",
        # footwear
        "sneakers",
        "boots",
        "dress_shoes",
        "sandals",
        # formal
        "suits",
        "blazers",
        "tailoring",
        # layering / underlayers
        "basics",
        "loungewear",
        "activewear",
        # extras
        "accessories",
        "leather_goods",
    }
)

# Free-text token -> canonical category. Absorbs every best_categories token
# currently in the graph plus the obvious synonyms a new entry might use. Extend
# this (not the gate) when a new flavor of an existing shelf shows up.
CATEGORY_ALIASES: dict[str, str] = {
    # tees
    "tee": "tees",
    "t-shirts": "tees",
    "tshirts": "tees",
    "pocket_tees": "tees",
    "graphic_tees": "tees",
    "printed_tees": "tees",
    "undershirts": "tees",
    "henleys": "tees",
    # shirts
    "shirt": "shirts",
    "oxford_shirts": "shirts",
    "camp_collar_shirts": "shirts",
    "printed_shirts": "shirts",
    "western_shirts": "shirts",
    "flannels": "shirts",
    "rugby_shirts": "shirts",
    "button_ups": "shirts",
    "overshirts": "shirts",
    # polos
    "polo": "polos",
    # knitwear
    "knits": "knitwear",
    "sweaters": "knitwear",
    "cashmere_sweaters": "knitwear",
    "cable_knit_sweaters": "knitwear",
    "merino": "knitwear",
    "cardigans": "knitwear",
    # sweatshirts / fleece-as-sweat
    "hoodies": "sweatshirts",
    "crewnecks": "sweatshirts",
    "tech_fleece": "sweatshirts",
    # trousers
    "pants": "trousers",
    "dress_pants": "trousers",
    "cargo_pants": "trousers",
    "trousers_tailored": "trousers",
    "non_denim_pants": "trousers",
    # "workwear" is really a taste tag, but the model often emits it as a category
    # for brands like Dickies/Carhartt; map the work garments to their shelf so the
    # entry validates (work pants are the archetypal workwear piece).
    "workwear": "trousers",
    "work_pants": "trousers",
    "coveralls": "trousers",
    "work_shirts": "shirts",
    "work_jackets": "outerwear",
    # chinos
    "chino": "chinos",
    # denim
    "jeans": "denim",
    "raw_denim": "denim",
    # shorts
    "baggies_shorts": "shorts",
    "swim_shorts": "shorts",
    # joggers / track
    "track_pants": "joggers",
    "sweatpants": "joggers",
    # outerwear (umbrella)
    "coats": "outerwear",
    "jackets": "outerwear",
    "trucker_jackets": "outerwear",
    "chore_coats": "outerwear",
    "detroit_jackets": "outerwear",
    "acg_outerwear": "outerwear",
    "shells": "outerwear",
    "rain_shells": "outerwear",
    "softshells": "outerwear",
    "puffer_vests": "outerwear",
    "insulation": "outerwear",
    "fleece": "outerwear",
    "parkas": "outerwear",
    "field_jackets": "outerwear",
    "waxed_jackets": "outerwear",
    # footwear
    "samba": "sneakers",
    "sambas": "sneakers",
    "spezial": "sneakers",
    "trail_runners": "sneakers",
    "new_balance_collabs": "sneakers",
    "originals_line": "sneakers",
    "running_shoes": "sneakers",
    "shoes": "sneakers",  # bare "shoes" most often means sneakers in this graph
    "dress_boots": "boots",
    "chelsea_boots": "boots",
    "work_boots": "boots",
    "derbies": "dress_shoes",
    "oxfords": "dress_shoes",
    "loafers": "dress_shoes",
    "clogs": "sandals",
    "slides": "sandals",
    "flip_flops": "sandals",
    "footwear": "sneakers",  # bare "footwear" -> the most common shelf
    "shoes_general": "sneakers",
    # formal
    "suit": "suits",
    "suiting": "suits",
    "formalwear": "suits",
    "blazer": "blazers",
    "sport_coats": "blazers",
    # layering
    "basics_on_sale": "basics",
    "basics_where_uniqlo_wins_on_price": "basics",
    "heattech": "basics",
    "base_layers": "basics",
    "underwear": "basics",
    "lounge": "loungewear",
    "loungewear": "loungewear",
    "linen": "basics",
    # activewear
    "performance": "activewear",
    "base_layer": "activewear",
    # accessories
    "hats": "accessories",
    "watch_hats": "accessories",
    "scarves": "accessories",
    "socks": "accessories",
    "belts": "accessories",
    "bags": "accessories",
    "eyewear": "accessories",
    "jewelry": "accessories",
    "ties": "accessories",
    "neckwear": "accessories",
    "pocket_squares": "accessories",
    # leather goods
    "leather": "leather_goods",
    # graph tokens that are real shelves but rare / experimental — map to nearest
    "trend_testing": "tees",
    "trend_silhouettes": "outerwear",
}

REQUIRED_FIELDS: tuple[str, ...] = ("brand", "tier", "price_range", "taste_directions", "best_categories")
# Authored on acceptance (Marcus's voice) — absence is a warning, not an error.
VOICE_FIELDS: tuple[str, ...] = ("eura_take", "quality_note")

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")
# Accept ASCII hyphen or Unicode en-dash (U+2013) - the graph uses both.
_EN_DASH = chr(0x2013)  # graph price_range strings use either ASCII '-' or U+2013
_PRICE_RANGE_RE = re.compile(r"\$?\s*(\d+)\s*-\s*\$?\s*(\d+)")


def canonical_category(token: str) -> str | None:
    """Resolve a free-text category token to its canonical form, or None if it
    doesn't map yet. Case/space/hyphen-insensitive."""
    if not isinstance(token, str) or not token.strip():
        return None
    norm = re.sub(r"[\s-]+", "_", token.strip().lower())
    if norm in CANONICAL_CATEGORIES:
        return norm
    return CATEGORY_ALIASES.get(norm)


def canonical_categories(tokens: Any) -> set[str]:
    """Resolve a list of best/skip tokens to the set of canonical categories that
    map. Unmapped tokens are dropped (use validate_entry to surface them)."""
    out: set[str] = set()
    for t in tokens or []:
        c = canonical_category(t)
        if c:
            out.add(c)
    return out


def _tier_ok(tier: Any) -> bool:
    if not isinstance(tier, str) or not tier.strip():
        return False
    parts = tier.strip().lower().split("_to_")
    return all(p in BASE_TIERS for p in parts)


def validate_entry(record: dict[str, Any]) -> dict[str, list[str]]:
    """Lint one brand record. Returns {'errors': [...], 'warnings': [...]}.

    Errors block gate-usability (missing required field, unknown best_category,
    bad tier, unparseable price). Warnings are drift/quality nudges (unknown taste
    tag, unresolved skip token, missing eura voice)."""
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(record, dict):
        return {"errors": ["record is not a JSON object"], "warnings": []}

    for f in REQUIRED_FIELDS:
        if not record.get(f):
            errors.append(f"missing required field {f!r}")

    slug = record.get("brand")
    if isinstance(slug, str) and slug and not _SLUG_RE.match(slug):
        errors.append(f"brand slug {slug!r} is not lowercase_snake_case")

    if "tier" in record and not _tier_ok(record.get("tier")):
        errors.append(f"tier {record.get('tier')!r} not in {sorted(BASE_TIERS)} (or X_to_Y)")

    pr = record.get("price_range")
    if isinstance(pr, str) and not _PRICE_RANGE_RE.search(pr.replace(_EN_DASH, "-")):
        errors.append(f"price_range {pr!r} does not parse to a $min-$max range")

    for t in record.get("taste_directions", []) or []:
        if t not in TASTE_DIRECTIONS:
            warnings.append(f"taste_direction {t!r} not in the controlled set (won't drive taste matching)")

    for c in record.get("best_categories", []) or []:
        if canonical_category(c) is None:
            errors.append(f"best_category {c!r} does not map to a canonical category (add a CATEGORY_ALIAS)")

    for c in record.get("skip_categories", []) or []:
        # skip mixes garment tokens with anti-pattern phrases ("logo_heavy_tees");
        # only nudge on garment-looking tokens that don't resolve.
        if (
            canonical_category(c) is None
            and "_" in str(c)
            and not any(
                w in str(c)
                for w in ("anything", "logo", "trend", "formal", "fashion", "hype", "resale", "price", "full")
            )
        ):
            warnings.append(f"skip_category {c!r} doesn't resolve — anti-pattern phrase, or add an alias?")

    for f in VOICE_FIELDS:
        if not record.get(f):
            warnings.append(f"{f!r} not authored yet (Marcus authors on acceptance)")

    return {"errors": errors, "warnings": warnings}


def validate_graph_file(path: str | Path | None = None) -> dict[str, Any]:
    """Lint the whole brand_graph.jsonl. Reports per-brand errors/warnings,
    duplicate slugs, adjacency targets that don't exist, and the full set of
    best_categories tokens that don't yet map (the to-alias worklist)."""
    if path is None:
        path = Path(__file__).parent / "data" / "brand_graph.jsonl"
    path = Path(path)
    report: dict[str, Any] = {
        "path": str(path),
        "n_brands": 0,
        "n_errors": 0,
        "n_warnings": 0,
        "brands": {},
        "duplicate_slugs": [],
        "unmapped_best_categories": [],
        "missing_adjacency_targets": [],
    }
    if not path.exists():
        report["errors"] = [f"file not found: {path}"]
        return report

    seen: set[str] = set()
    slugs: set[str] = set()
    adjacency_refs: set[str] = set()
    unmapped: set[str] = set()

    with path.open("r", encoding="utf-8") as f:
        for line_num, raw in enumerate(f, start=1):
            line = raw.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as e:
                report["brands"][f"line_{line_num}"] = {"errors": [f"malformed JSON: {e}"], "warnings": []}
                report["n_errors"] += 1
                continue
            report["n_brands"] += 1
            slug = str(rec.get("brand", f"line_{line_num}"))
            if slug in seen:
                report["duplicate_slugs"].append(slug)
            seen.add(slug)
            slugs.add(slug)
            for adj in rec.get("adjacencies", []) or []:
                adjacency_refs.add(str(adj).strip().lower())
            for c in rec.get("best_categories", []) or []:
                if canonical_category(c) is None:
                    unmapped.add(str(c))
            res = validate_entry(rec)
            if res["errors"] or res["warnings"]:
                report["brands"][slug] = res
            report["n_errors"] += len(res["errors"])
            report["n_warnings"] += len(res["warnings"])

    report["unmapped_best_categories"] = sorted(unmapped)
    report["missing_adjacency_targets"] = sorted(adjacency_refs - slugs)
    return report


def _print_report(report: dict[str, Any]) -> int:
    print(f"brand_graph lint -- {report['path']}")
    print(f"  {report['n_brands']} brands | {report['n_errors']} errors | {report['n_warnings']} warnings")
    if report["duplicate_slugs"]:
        print(f"  DUPLICATE slugs: {report['duplicate_slugs']}")
    if report["unmapped_best_categories"]:
        print(f"  UNMAPPED best_categories (add CATEGORY_ALIASES): {report['unmapped_best_categories']}")
    if report["missing_adjacency_targets"]:
        print(f"  adjacency targets not in graph: {report['missing_adjacency_targets']}")
    for slug, res in report["brands"].items():
        if res["errors"]:
            print(f"  [ERROR] {slug}: {'; '.join(res['errors'])}")
    return 1 if report["n_errors"] else 0


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else None
    sys.exit(_print_report(validate_graph_file(path)))


if __name__ == "__main__":
    main()
