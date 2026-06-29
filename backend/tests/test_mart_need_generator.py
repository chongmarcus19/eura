"""Unit tests for the need-generator — deterministic (fake completer + fake graph)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.need_generator import build_generation_prompt, generate_needs
from services.mart.harness.personas import get_persona

_PROFILE = {
    "gender": "men",
    "taste_identity": "rugged-casual, heritage",
    "preferences": ["earthy tones"],
    "rejections": ["nothing flashy"],
    "owns": ["work boots", "flannels"],
}


def test_prompt_rule_awareness_gated():
    # board #88 (a): with knowledge_rules on, the men's fit guidance is injected so the
    # generator stops emitting dated cuts; off (default) the prompt is unchanged.
    plain = build_generation_prompt(_PROFILE, n=7)
    ruled = build_generation_prompt(_PROFILE, n=7, knowledge_rules=True)
    assert "CURRENT FIT GUIDANCE" not in plain
    assert "CURRENT FIT GUIDANCE" in ruled
    assert "straight" in ruled.lower()


class _EmptyGraph:
    """No brands -> owned-brand inference never fires -> budgets fall to cold-start
    bands, so per-category budget is deterministic without loading the real graph."""

    brands: dict = {}


def _fake(content: str):
    async def _fn(prompt: str) -> str:
        return content

    return _fn


def test_generate_needs_parses_origins_and_resolves_per_category_budget():
    payload = json.dumps(
        [
            {
                "category": "outerwear",
                "query": "waxed cotton field jacket",
                "intent": "vouched",
                "origin": "gap",
                "rationale": "no jacket yet",
            },
            {
                "category": "knitwear",
                "query": "shawl-collar cardigan",
                "intent": "vouched",
                "origin": "affinity",
                "rationale": "very you",
            },
            {
                "category": "accessories",
                "query": "leather belt to match your boots",
                "intent": "open",
                "origin": "enhancement",
                "rationale": "ties the boots in",
            },
        ]
    )
    needs = asyncio.run(generate_needs(_PROFILE, completer=_fake(payload), graph=_EmptyGraph()))
    assert [n.origin for n in needs] == ["gap", "affinity", "enhancement"]
    assert [n.category for n in needs] == ["outerwear", "knitwear", "accessories"]
    # budget is the per-category COLD-START band (not from the model), deterministic:
    assert needs[0].constraints["budget_max"] == 300  # outerwear band
    assert needs[1].constraints["budget_max"] == 200  # knitwear band
    assert needs[2].constraints["budget_max"] == 100  # accessories band (CD #118)
    assert all(n.user_context["gender"] == "men" for n in needs)
    assert needs[1].rationale == "very you"


def test_generate_needs_ignores_model_budget_and_coerces_bad_fields():
    payload = json.dumps(
        [
            {"category": "tees", "query": "boxy tee", "intent": "nonsense", "origin": "weird", "budget_max": 9999},
            {"category": "denim", "query": "", "origin": "gap"},  # no query -> dropped
        ]
    )
    needs = asyncio.run(generate_needs(_PROFILE, completer=_fake(payload), graph=_EmptyGraph()))
    assert len(needs) == 1  # the empty-query one is dropped
    n = needs[0]
    assert n.intent == "vouched"  # bad intent -> default
    assert n.origin == "affinity"  # bad origin -> default
    assert n.constraints["budget_max"] == 70  # tees cold-start band (CD #118), NOT the model's 9999


def test_generate_needs_folds_jorts_into_shorts():
    # CD #118: jorts and shorts are one category -> jorts gets the shorts band/mapping.
    payload = json.dumps([{"category": "jorts", "query": "denim jorts", "origin": "affinity"}])
    needs = asyncio.run(generate_needs(_PROFILE, completer=_fake(payload), graph=_EmptyGraph()))
    assert len(needs) == 1
    assert needs[0].category == "shorts"
    assert needs[0].constraints["budget_max"] == 80  # the shorts cold-start band


def test_generate_needs_empty_on_garbage():
    assert asyncio.run(generate_needs(_PROFILE, completer=_fake("not json"), graph=_EmptyGraph())) == []


def test_palette_absent_prompt_unchanged():
    # board #96: no color_palette -> prompt is byte-identical (graceful degradation).
    assert "COLOR (soft preference" not in build_generation_prompt(_PROFILE, n=7)


def test_palette_warm_undertone_injects_earth_tones():
    p = {**_PROFILE, "color_palette": {"season": "autumn", "undertone": "warm", "best_colors": ["olive", "rust"]}}
    prompt = build_generation_prompt(p, n=7)
    assert "COLOR (soft preference" in prompt
    assert "earthy tones" in prompt and "camel" in prompt  # undertone logic, not raw JSONB
    assert "olive, rust" in prompt  # best_colors surfaced
    assert "never force it" in prompt  # stays a soft preference


def test_palette_cool_undertone_injects_jewel_tones():
    p = {**_PROFILE, "color_palette": {"undertone": "cool", "best_colors": []}}
    prompt = build_generation_prompt(p, n=7)
    assert "jewel tones" in prompt and "emerald" in prompt


def test_palette_empty_or_unknown_undertone_no_line():
    # empty dict, or an undertone we don't map + no best_colors -> no line (still graceful).
    assert "COLOR (soft preference" not in build_generation_prompt({**_PROFILE, "color_palette": {}}, n=7)
    p = {**_PROFILE, "color_palette": {"undertone": "mysterious", "best_colors": []}}
    assert "COLOR (soft preference" not in build_generation_prompt(p, n=7)


def test_generation_prompt_surfaces_avoids_and_origin_mix():
    p = get_persona("theo")
    prompt = build_generation_prompt(p.profile("warm"))
    assert prompt == build_generation_prompt(p.profile("warm"))  # pure
    assert "clean old-money" in prompt  # taste surfaced
    assert "logos" in prompt and "streetwear" in prompt  # rejections -> AVOID list
    assert "AVOID" in prompt
    assert "gap" in prompt and "affinity" in prompt and "enhancement" in prompt
    assert "budget" not in prompt.split("Do NOT include")[0]  # model isn't asked for budget


def test_generate_needs_stamps_mart_signals_on_user_context():
    # CD #207 P0-C: the mart's reshape signals ride onto each Need's user_context so the
    # engine's graph_prefer stage can demote / drop / boost in the RESULTS.
    payload = json.dumps([{"category": "outerwear", "query": "field jacket", "intent": "vouched", "origin": "gap"}])
    profile = {**_PROFILE, "mart_signals": {"toward": ["old-money"], "away": ["streetwear"], "drop": ["Nike"]}}
    needs = asyncio.run(generate_needs(profile, completer=_fake(payload), graph=_EmptyGraph()))
    assert needs[0].user_context["mart_signals"]["away"] == ["streetwear"]
    assert needs[0].user_context["mart_signals"]["drop"] == ["Nike"]


def test_generate_needs_without_signals_omits_key():
    # a plain profile (no mart signals) leaves user_context clean — the eval/feed path is
    # byte-identical, no empty mart_signals dict leaking onto specs.
    payload = json.dumps([{"category": "outerwear", "query": "field jacket", "intent": "vouched", "origin": "gap"}])
    needs = asyncio.run(generate_needs(_PROFILE, completer=_fake(payload), graph=_EmptyGraph()))
    assert "mart_signals" not in needs[0].user_context
