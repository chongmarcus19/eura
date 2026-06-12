"""Unit tests for the brand-graph schema vocabulary + validator.

Offline: the canonical/alias resolution and validate_entry are pure; the
validate_graph_file test runs against the real (read-only) graph data and only
asserts structural invariants, not specific brand contents.

Run:  cd backend && pytest tests/test_brand_graph_schema.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph_schema import (
    canonical_categories,
    canonical_category,
    validate_entry,
    validate_graph_file,
)


def test_canonical_category_resolves_fragments_to_one_shelf():
    for token in ("knitwear", "sweaters", "cashmere_sweaters", "cable_knit_sweaters", "Cardigans"):
        assert canonical_category(token) == "knitwear"
    for token in ("sneakers", "sambas", "trail_runners", "shoes"):
        assert canonical_category(token) == "sneakers"
    assert canonical_category("dress_pants") == "trousers"
    assert canonical_category("totally_made_up_shelf") is None


def test_canonical_categories_drops_unmapped():
    got = canonical_categories(["cashmere_sweaters", "jeans", "totally_made_up"])
    assert got == {"knitwear", "denim"}


def test_validate_entry_clean_record():
    rec = {
        "brand": "drakes",
        "tier": "premium",
        "price_range": "$150-400",
        "taste_directions": ["classic", "prep"],
        "best_categories": ["knitwear", "shirts"],
        "skip_categories": ["streetwear"],
        "eura_take": "...",
        "quality_note": "...",
    }
    res = validate_entry(rec)
    assert res["errors"] == []


def test_validate_entry_flags_unknown_category_and_bad_tier():
    rec = {
        "brand": "Bad Slug",  # not snake_case
        "tier": "mid-range",  # invalid
        "price_range": "cheap",  # unparseable
        "taste_directions": ["vibes"],  # unknown -> warning
        "best_categories": ["space_suits"],  # unmapped -> error
    }
    res = validate_entry(rec)
    joined = " ".join(res["errors"])
    assert "snake_case" in joined
    assert "tier" in joined
    assert "price_range" in joined
    assert "space_suits" in joined  # the extensibility guardrail
    assert any("vibes" in w for w in res["warnings"])


def test_validate_entry_accepts_value_tier():
    rec = {
        "brand": "shein",
        "tier": "value",  # cheap-but-real fast-fashion tier
        "price_range": "$5-30",
        "taste_directions": ["casual-default"],
        "best_categories": ["basics", "tees"],
        "caveat": "Quality/longevity is low — fine for budget/trip-fill; check reviews.",
    }
    assert validate_entry(rec)["errors"] == []


def test_validate_entry_accepts_compound_tier():
    rec = {
        "brand": "x",
        "tier": "entry_to_premium",
        "price_range": "$10-200",
        "taste_directions": ["minimalist"],
        "best_categories": ["tees"],
    }
    assert validate_entry(rec)["errors"] == []


def test_real_graph_has_zero_errors():
    """Every best_categories token in the live graph must resolve — otherwise the
    gate silently can't match those brands. This is the regression guard for drift."""
    report = validate_graph_file()
    assert report["n_brands"] >= 30
    assert report["n_errors"] == 0, report["brands"]
    assert report["unmapped_best_categories"] == []
