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
    entry = _from_roster("everlane")[0]  # no existing edges -> proposals are used as-is
    obj = {
        "aspiration_alternatives": ["cos", "everlane", "made_up_brand", "cos"],  # self + invalid + dup
        "budget_alternatives": ["uniqlo"],
        "adjacencies": ["carhartt", "made_up"],
        "audience": "value-minded minimalists",
        "vibe_sentence": "honest basics",
        "avoid_for": ["statement_pieces"],
        "reasoning": "same minimal lane",
    }
    valid = {b["brand"] for b in _ROSTER_BRANDS}
    rec = asyncio.run(propose_for_brand(entry, _roster_dicts(), valid, completer=_fake(obj), need_rich=True))
    assert rec["aspiration_alternatives"] == ["cos"]  # self(everlane)/invalid/dup dropped
    assert rec["budget_alternatives"] == ["uniqlo"]
    assert rec["adjacencies"] == ["carhartt"]  # invalid 'made_up' dropped
    assert rec["_review"]["preserved_aspiration"] is False
    assert rec["audience"] == "value-minded minimalists"
    assert rec["vibe_sentence"] == "honest basics"
    assert rec["avoid_for"] == ["statement_pieces"]
    assert rec["_review"]["reasoning"] == "same minimal lane"


def test_propose_preserves_existing_aspiration_and_fills_missing():
    # uniqlo already aspires to cos -> the model's aspiration is IGNORED (curator wins),
    # but budget (empty) gets filled and adjacencies union in.
    entry = _from_roster("uniqlo")[0]
    obj = {
        "aspiration_alternatives": ["everlane"],  # model says everlane -> must be ignored
        "budget_alternatives": ["everlane"],
        "adjacencies": ["carhartt"],
        "reasoning": "x",
    }
    valid = {b["brand"] for b in _ROSTER_BRANDS}
    rec = asyncio.run(propose_for_brand(entry, _roster_dicts(), valid, completer=_fake(obj), need_rich=False))
    assert rec["aspiration_alternatives"] == ["cos"]  # PRESERVED, not the proposed everlane
    assert rec["_review"]["preserved_aspiration"] is True
    assert rec["budget_alternatives"] == ["everlane"]  # filled (was empty)
    assert rec["adjacencies"] == ["carhartt"]
    assert "vibe_sentence" not in rec  # need_rich=False -> rich block untouched


def test_directions_are_mutually_exclusive():
    # the model double-lists 'carhartt' as both budget AND adjacent (the timberland case);
    # precedence aspiration > adjacent > budget keeps it lateral, not a wrong budget-down.
    entry = _from_roster("everlane")[0]
    obj = {
        "aspiration_alternatives": ["cos"],
        "budget_alternatives": ["carhartt", "uniqlo"],
        "adjacencies": ["carhartt", "cos"],  # carhartt also adjacent; cos also aspiration
        "reasoning": "",
    }
    valid = {b["brand"] for b in _ROSTER_BRANDS}
    rec = asyncio.run(propose_for_brand(entry, _roster_dicts(), valid, completer=_fake(obj), need_rich=False))
    assert rec["aspiration_alternatives"] == ["cos"]
    assert rec["adjacencies"] == ["carhartt"]  # cos removed (it's aspiration)
    assert rec["budget_alternatives"] == ["uniqlo"]  # carhartt removed (it's adjacent)


def test_adjacency_unions_existing_freetext_with_proposed():
    # an entry whose adjacencies are free-text NAMES gets slug-normalized + unioned.
    entry = {**_from_roster("everlane")[0], "adjacencies": ["Carhartt"]}
    obj = {"aspiration_alternatives": [], "budget_alternatives": [], "adjacencies": ["cos"], "reasoning": ""}
    valid = {b["brand"] for b in _ROSTER_BRANDS}
    rec = asyncio.run(propose_for_brand(entry, _roster_dicts(), valid, completer=_fake(obj), need_rich=False))
    assert rec["adjacencies"] == ["carhartt", "cos"]  # existing 'Carhartt' -> slug, then proposed


def test_propose_error_path_keeps_brand_with_note():
    async def _boom(prompt: str) -> str:
        raise RuntimeError("api down")

    entry = _from_roster("everlane")[0]
    valid = {b["brand"] for b in _ROSTER_BRANDS}
    rec = asyncio.run(propose_for_brand(entry, _roster_dicts(), valid, completer=_boom, need_rich=True))
    assert rec["brand"] == "everlane"
    assert rec["aspiration_alternatives"] == [] and rec["budget_alternatives"] == []
    assert rec["_review"]["error"] == "api down"


def test_propose_all_runs_every_brand_preserving_curators():
    # CD #118 scope: run ALL brands. Rich brands (uniqlo/cos) keep their curator
    # aspiration; base brands (everlane/carhartt) take the proposal.
    obj = {"aspiration_alternatives": ["uniqlo"], "budget_alternatives": ["everlane"], "reasoning": "x"}
    recs = asyncio.run(propose_all(_ROSTER_BRANDS, completer=_fake(obj)))
    assert {r["brand"] for r in recs} == {"uniqlo", "cos", "everlane", "carhartt"}
    by = {r["brand"]: r for r in recs}
    assert by["uniqlo"]["aspiration_alternatives"] == ["cos"]  # preserved
    assert by["uniqlo"]["_review"]["preserved_aspiration"] is True
    assert by["carhartt"]["aspiration_alternatives"] == ["uniqlo"]  # base brand -> proposed
    assert by["carhartt"]["_review"]["preserved_aspiration"] is False


def test_propose_all_can_narrow_targets():
    obj = {"aspiration_alternatives": ["cos"], "budget_alternatives": ["uniqlo"], "reasoning": "x"}
    recs = asyncio.run(propose_all(_ROSTER_BRANDS, completer=_fake(obj), targets=_from_roster("carhartt")))
    assert len(recs) == 1 and recs[0]["brand"] == "carhartt"


def test_staging_and_markdown_round_trip(tmp_path):
    recs = [
        {
            "brand": "everlane",
            "aspiration_alternatives": ["cos"],
            "budget_alternatives": ["uniqlo"],
            "adjacencies": ["carhartt"],
            "_review": {"reasoning": "minimal lane", "error": None, "preserved_aspiration": True},
        },
        {
            "brand": "carhartt",
            "aspiration_alternatives": [],
            "budget_alternatives": [],
            "adjacencies": [],
            "_review": {"reasoning": "", "error": "api down", "preserved_aspiration": False},
        },
    ]
    path = write_staging(recs, tmp_path / "edges.jsonl")
    lines = Path(path).read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["brand"] == "everlane"

    md = edge_table_markdown(recs)
    assert "everlane" in md and "cos" in md and "uniqlo" in md and "carhartt" in md
    assert "minimal lane" in md
    assert "✓ cos" in md  # preserved-aspiration marker
    assert "⚠️ api down" in md  # the error surfaces in the review table
