"""Unit tests for brand_edge_intake — deterministic (fake completer, no network)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_edge_intake import (
    build_edge_prompt,
    edge_table_markdown,
    propose_all,
    propose_for_brand,
    write_staging,
)

_ROSTER_BRANDS = [
    {
        "brand": "uniqlo",
        "full_name": "Uniqlo",
        "tier": "entry",
        "price_range": "$10-50",
        "taste_directions": ["minimalist"],
        "best_categories": ["tees"],
        "aspiration_alternatives": ["cos"],
        "vibe_sentence": "basics",
    },
    {
        "brand": "cos",
        "full_name": "COS",
        "tier": "premium",
        "price_range": "$80-300",
        "taste_directions": ["minimalist"],
        "best_categories": ["knitwear"],
        "aspiration_alternatives": ["the_row"],
        "vibe_sentence": "elevated minimal",
    },
    # base-only: no edges, no vibe_sentence -> needs both edges AND the rich block
    {
        "brand": "everlane",
        "full_name": "Everlane",
        "tier": "accessible",
        "price_range": "$30-130",
        "taste_directions": ["minimalist"],
        "best_categories": ["tees", "trousers"],
    },
    {
        "brand": "carhartt",
        "full_name": "Carhartt",
        "tier": "accessible",
        "price_range": "$30-150",
        "taste_directions": ["workwear"],
        "best_categories": ["outerwear"],
    },
]


def _from_roster(*slugs):
    return [b for b in _ROSTER_BRANDS if b["brand"] in slugs]


def _fake(obj: dict):
    async def _fn(prompt: str) -> str:
        return json.dumps(obj)

    return _fn


def test_prompt_lists_roster_without_self_and_asks_both_directions():
    entry = _from_roster("everlane")[0]
    prompt = build_edge_prompt(entry, _roster_dicts(), need_rich=True)
    assert "everlane" not in prompt.split("PICK TARGETS")[1].split("Rules:")[0]  # self excluded from roster
    assert "uniqlo" in prompt and "cos" in prompt  # other brands present
    assert "aspiration_alternatives" in prompt and "budget_alternatives" in prompt
    assert "vibe_sentence" in prompt  # rich block requested for a base-only brand


def test_prompt_omits_rich_block_when_not_needed():
    entry = _from_roster("uniqlo")[0]
    prompt = build_edge_prompt(entry, _roster_dicts(), need_rich=False)
    assert '"vibe_sentence"' not in prompt  # not asked when the brand already has the block


def _roster_dicts():
    from services.fashion.brand_edge_intake import _roster

    return _roster(_ROSTER_BRANDS)


def test_propose_cleans_self_invalid_and_caps():
    entry = _from_roster("everlane")[0]
    obj = {
        "aspiration_alternatives": ["cos", "everlane", "made_up_brand", "uniqlo", "cos"],  # self + invalid + dup
        "budget_alternatives": ["uniqlo"],
        "audience": "value-minded minimalists",
        "vibe_sentence": "honest basics",
        "avoid_for": ["statement_pieces"],
        "reasoning": "same minimal lane",
    }
    valid = {b["brand"] for b in _ROSTER_BRANDS}
    rec = asyncio.run(propose_for_brand(entry, _roster_dicts(), valid, completer=_fake(obj), need_rich=True))
    assert rec["aspiration_alternatives"] == ["cos", "uniqlo"]  # self/invalid/dup dropped
    assert rec["budget_alternatives"] == ["uniqlo"]
    assert rec["audience"] == "value-minded minimalists"
    assert rec["vibe_sentence"] == "honest basics"
    assert rec["avoid_for"] == ["statement_pieces"]
    assert rec["_review"]["reasoning"] == "same minimal lane"


def test_propose_error_path_keeps_brand_with_note():
    async def _boom(prompt: str) -> str:
        raise RuntimeError("api down")

    entry = _from_roster("everlane")[0]
    valid = {b["brand"] for b in _ROSTER_BRANDS}
    rec = asyncio.run(propose_for_brand(entry, _roster_dicts(), valid, completer=_boom, need_rich=True))
    assert rec["brand"] == "everlane"
    assert rec["aspiration_alternatives"] == [] and rec["budget_alternatives"] == []
    assert rec["_review"]["error"] == "api down"


def test_propose_all_only_missing_skips_already_edged():
    obj = {"aspiration_alternatives": ["cos"], "budget_alternatives": ["uniqlo"], "reasoning": "x"}
    recs = asyncio.run(propose_all(_ROSTER_BRANDS, completer=_fake(obj), only_missing=True))
    slugs = {r["brand"] for r in recs}
    assert slugs == {"everlane", "carhartt"}  # uniqlo/cos already have edges -> skipped


def test_propose_all_can_run_full():
    obj = {"aspiration_alternatives": ["cos"], "budget_alternatives": ["uniqlo"], "reasoning": "x"}
    recs = asyncio.run(propose_all(_ROSTER_BRANDS, completer=_fake(obj), only_missing=False))
    assert len(recs) == 4


def test_staging_and_markdown_round_trip(tmp_path):
    recs = [
        {
            "brand": "everlane",
            "aspiration_alternatives": ["cos"],
            "budget_alternatives": ["uniqlo"],
            "_review": {"reasoning": "minimal lane", "error": None},
        },
        {
            "brand": "carhartt",
            "aspiration_alternatives": [],
            "budget_alternatives": [],
            "_review": {"reasoning": "", "error": "api down"},
        },
    ]
    path = write_staging(recs, tmp_path / "edges.jsonl")
    lines = Path(path).read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["brand"] == "everlane"

    md = edge_table_markdown(recs)
    assert "everlane" in md and "cos" in md and "uniqlo" in md
    assert "minimal lane" in md
    assert "⚠️ api down" in md  # the error surfaces in the review table
