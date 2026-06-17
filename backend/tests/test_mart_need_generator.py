"""Unit tests for the need-generator — deterministic (fake completer, offline)."""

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
    "owns": ["work boots", "flannels"],
    "budget_posture": "value",
}


def _fake(content: str):
    async def _fn(prompt: str) -> str:
        return content

    return _fn


def test_generate_needs_parses_origins_and_budgets():
    payload = json.dumps(
        [
            {
                "category": "outerwear",
                "query": "waxed cotton field jacket",
                "intent": "vouched",
                "budget_max": 150,
                "origin": "gap",
                "rationale": "no jacket yet",
            },
            {
                "category": "knitwear",
                "query": "shawl-collar cardigan",
                "intent": "vouched",
                "budget_max": 90,
                "origin": "affinity",
                "rationale": "very you",
            },
            {
                "category": "accessories",
                "query": "leather belt to match your boots",
                "intent": "open",
                "budget_max": 50,
                "origin": "enhancement",
                "rationale": "ties the boots in",
            },
        ]
    )
    needs = asyncio.run(generate_needs(_PROFILE, completer=_fake(payload)))
    assert [n.origin for n in needs] == ["gap", "affinity", "enhancement"]
    assert [n.category for n in needs] == ["outerwear", "knitwear", "accessories"]
    assert needs[0].constraints["budget_max"] == 150
    assert all(n.user_context["gender"] == "men" for n in needs)
    assert needs[1].rationale == "very you"


def test_generate_needs_coerces_bad_fields_and_drops_empty_query():
    payload = json.dumps(
        [
            {
                "category": "shirts",
                "query": "oxford shirt",
                "intent": "nonsense",
                "budget_max": "80",
                "origin": "weird",
            },
            {"category": "denim", "query": "", "origin": "gap"},  # no query -> dropped
        ]
    )
    needs = asyncio.run(generate_needs(_PROFILE, completer=_fake(payload)))
    assert len(needs) == 1  # the empty-query one is dropped
    n = needs[0]
    assert n.intent == "vouched"  # bad intent -> default
    assert n.origin == "affinity"  # bad origin -> default
    assert n.constraints["budget_max"] == 80  # "80" -> 80


def test_generate_needs_empty_on_garbage():
    assert asyncio.run(generate_needs(_PROFILE, completer=_fake("not json at all"))) == []


def test_generate_needs_clamps_budget_by_posture():
    student = {**_PROFILE, "budget_posture": "student"}  # cap 130
    payload = json.dumps(
        [
            {"category": "knitwear", "query": "cashmere crewneck", "budget_max": 200, "origin": "affinity"},
            {"category": "tees", "query": "pocket tee", "budget_max": 40, "origin": "gap"},
        ]
    )
    needs = asyncio.run(generate_needs(student, completer=_fake(payload)))
    assert needs[0].constraints["budget_max"] == 130  # $200 clamped to the student cap
    assert needs[1].constraints["budget_max"] == 40  # already under -> untouched


def test_generation_prompt_is_deterministic_and_profile_aware():
    p = get_persona("oldmoney_student")
    prompt = build_generation_prompt(p.profile())
    assert prompt == build_generation_prompt(p.profile())  # pure
    assert "old-money" in prompt and "student" in prompt  # taste + posture surfaced
    assert "gap" in prompt and "affinity" in prompt and "enhancement" in prompt  # origin mix required
