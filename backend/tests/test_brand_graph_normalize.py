"""Unit tests for brand_graph_normalize — deterministic, no LLM, no network."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph_normalize import (
    CANONICAL_FIELDS,
    audit_uniformity,
    missing_fields,
    normalize_entry,
    normalize_graph_file,
)

_RICH = {
    "brand": "uniqlo",
    "full_name": "Uniqlo",
    "aliases": ["uni qlo"],
    "tier": "entry",
    "price_range": "$10-50",
    "taste_directions": ["minimalist"],
    "audience": "everyone",
    "vibe_sentence": "solid basics",
    "best_categories": ["tees"],
    "skip_categories": ["collabs"],
    "quality_note": "good fabric",
    "eura_take": "best foundation",
    "adjacencies": ["cos"],
    "url": "https://uniqlo.com",
    "avoid_for": ["statement"],
    "budget_alternatives": [],
    "aspiration_alternatives": ["cos"],
    "sub_lines": {"uniqlo_u": {"tier": "entry_plus"}},
}

_BASE = {
    "brand": "dr_martens",
    "full_name": "Dr. Martens",
    "aliases": ["Docs"],
    "tier": "accessible",
    "price_range": "$100-300",
    "taste_directions": ["streetwear"],
    "best_categories": ["boots"],
    "skip_categories": ["suits"],
    "adjacencies": ["timberland"],
    "url": "https://drmartens.com",
    "eura_take": "iconic boots",
    "quality_note": "",
}


def test_normalize_fills_missing_keys_with_empty_defaults():
    out = normalize_entry(_BASE)
    assert set(out) >= set(CANONICAL_FIELDS)
    # the six rich fields the base entry lacked are now present + empty-typed
    assert out["audience"] == "" and out["vibe_sentence"] == ""
    assert out["avoid_for"] == [] and out["budget_alternatives"] == []
    assert out["aspiration_alternatives"] == [] and out["sub_lines"] == {}
    # existing content is preserved verbatim
    assert out["eura_take"] == "iconic boots"
    assert out["best_categories"] == ["boots"]


def test_normalize_preserves_rich_entry_and_orders_fields():
    out = normalize_entry(_RICH)
    assert out["aspiration_alternatives"] == ["cos"]
    assert out["sub_lines"] == {"uniqlo_u": {"tier": "entry_plus"}}
    assert list(out.keys())[: len(CANONICAL_FIELDS)] == list(CANONICAL_FIELDS)  # canonical order


def test_normalize_never_drops_unknown_extras():
    out = normalize_entry({**_BASE, "future_field": 7})
    assert out["future_field"] == 7


def test_missing_fields_reports_the_gap():
    assert set(missing_fields(_BASE)) == {
        "audience",
        "vibe_sentence",
        "avoid_for",
        "budget_alternatives",
        "aspiration_alternatives",
        "sub_lines",
    }
    assert missing_fields(_RICH) == []


def test_audit_flags_nonuniform_then_clean_after_normalize():
    before = audit_uniformity([_RICH, _BASE])
    assert before["uniform"] is False
    assert before["total"] == 2
    assert before["fields_not_universal"]["audience"] == 1  # only the rich one has it
    assert "dr_martens" in before["gaps"]["aspiration_alternatives"]
    assert before["missing_required"] == []

    after = audit_uniformity([normalize_entry(_RICH), normalize_entry(_BASE)])
    assert after["uniform"] is True
    assert after["fields_not_universal"] == {}


def test_audit_catches_missing_required():
    bad = {k: v for k, v in _BASE.items() if k != "tier"}
    assert "dr_martens" in audit_uniformity([bad])["missing_required"]


def test_normalize_graph_file_writes_uniform_copy(tmp_path):
    import json

    src = tmp_path / "g.jsonl"
    src.write_text(json.dumps(_RICH) + "\n" + json.dumps(_BASE) + "\n", encoding="utf-8")
    result = normalize_graph_file(src)
    assert result["before"]["uniform"] is False
    assert result["after"]["uniform"] is True
    out_lines = Path(result["out"]).read_text(encoding="utf-8").strip().splitlines()
    assert len(out_lines) == 2
    assert all(set(json.loads(line)) >= set(CANONICAL_FIELDS) for line in out_lines)
