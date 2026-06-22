"""Unit tests for brand_edge_merge — deterministic, no LLM, tmp files."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_edge_merge import apply_edges, merge_edges
from services.fashion.brand_graph_normalize import CANONICAL_FIELDS

# minimal-but-valid graph entries (mirror real shape)
_RICH = {
    "brand": "uniqlo",
    "full_name": "Uniqlo",
    "aliases": [],
    "tier": "entry",
    "price_range": "$10-50",
    "taste_directions": ["minimalist"],
    "audience": "everyone",
    "vibe_sentence": "basics",
    "best_categories": ["tees"],
    "skip_categories": [],
    "quality_note": "good",
    "eura_take": "foundation",
    "adjacencies": ["muji"],
    "avoid_for": ["statement"],
    "budget_alternatives": [],
    "aspiration_alternatives": ["cos"],
    "sub_lines": {},
}
_BASE = {
    "brand": "everlane",
    "full_name": "Everlane",
    "aliases": [],
    "tier": "accessible",
    "price_range": "$30-130",
    "taste_directions": ["minimalist"],
    "best_categories": ["tees"],
    "skip_categories": [],
    "adjacencies": [],
    "url": "https://everlane.com",
    "eura_take": "honest basics",
    "quality_note": "",
}


def test_apply_edges_sets_edges_and_fills_missing_rich_only():
    rec = {
        "brand": "everlane",
        "aspiration_alternatives": ["cos"],
        "budget_alternatives": ["uniqlo"],
        "adjacencies": ["uniqlo"],
        "audience": "value minimalists",
        "vibe_sentence": "honest basics",
    }
    out = apply_edges(_BASE, rec)
    assert out["aspiration_alternatives"] == ["cos"]
    assert out["budget_alternatives"] == ["uniqlo"]
    assert out["adjacencies"] == ["uniqlo"]
    assert out["audience"] == "value minimalists"  # was missing -> filled
    assert out["eura_take"] == "honest basics"  # untouched authored voice


def test_apply_edges_never_clobbers_existing_rich():
    rec = {"brand": "uniqlo", "aspiration_alternatives": ["cos"], "audience": "REPLACED", "vibe_sentence": "REPLACED"}
    out = apply_edges(_RICH, rec)
    assert out["audience"] == "everyone"  # existing content preserved
    assert out["vibe_sentence"] == "basics"


def _write(path, entries):
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")


def test_merge_updates_match_reports_unknown_and_normalizes(tmp_path):
    graph = tmp_path / "graph.jsonl"
    staging = tmp_path / "edges.jsonl"
    _write(graph, [_RICH, _BASE])
    _write(
        staging,
        [
            {
                "brand": "everlane",
                "aspiration_alternatives": ["cos"],
                "budget_alternatives": [],
                "adjacencies": ["uniqlo"],
                "audience": "value minimalists",
                "vibe_sentence": "honest basics",
                "_review": {"reasoning": "x"},
            },
            {
                "brand": "uniqlo",
                "aspiration_alternatives": ["cos"],
                "budget_alternatives": ["everlane"],
                "adjacencies": ["muji"],
                "_review": {"reasoning": "y"},
            },
            {"brand": "ghost_brand", "aspiration_alternatives": [], "_review": {}},  # not in graph
        ],
    )
    report = merge_edges(staging, graph)
    assert set(report["updated"]) == {"everlane", "uniqlo"}
    assert report["not_found"] == ["ghost_brand"]
    assert report["invalid"] == []

    out = [json.loads(line) for line in graph.read_text(encoding="utf-8").splitlines() if line.strip()]
    by = {e["brand"]: e for e in out}
    # edges applied
    assert by["everlane"]["adjacencies"] == ["uniqlo"]
    assert by["everlane"]["audience"] == "value minimalists"
    assert by["uniqlo"]["budget_alternatives"] == ["everlane"]
    # all entries now carry the uniform key set (normalized) + no _review leaked in
    assert all(set(e) >= set(CANONICAL_FIELDS) for e in out)
    assert all("_review" not in e for e in out)
    assert "url" in by["uniqlo"]  # normalization added the missing key


def test_merge_dry_run_writes_nothing(tmp_path):
    graph = tmp_path / "graph.jsonl"
    staging = tmp_path / "edges.jsonl"
    _write(graph, [_BASE])
    _write(staging, [{"brand": "everlane", "adjacencies": ["uniqlo"], "_review": {}}])
    before = graph.read_text(encoding="utf-8")
    report = merge_edges(staging, graph, dry_run=True)
    assert report["updated"] == ["everlane"]
    assert graph.read_text(encoding="utf-8") == before  # untouched
