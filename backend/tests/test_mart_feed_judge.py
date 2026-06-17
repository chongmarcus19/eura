"""Unit tests for the holistic feed judge — deterministic (fake completer)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.feed_judge import build_judge_prompt, judge_feed

_PROFILE = {"gender": "men", "taste_identity": "rugged-casual", "owns": ["boots"], "budget_posture": "value"}
_FEED = {
    "feed": [
        {
            "category": "outerwear",
            "origin": "gap",
            "title": "Waxed Jacket",
            "brand": "Filson",
            "price": "$200",
            "source": "filson.com",
        },
        {
            "category": "denim",
            "origin": "affinity",
            "title": "Selvedge Jeans",
            "brand": "Flint",
            "price": "$120",
            "source": "huckberry.com",
        },
    ]
}


def _fake(content):
    async def _fn(prompt):
        return content

    return _fn


def test_judge_normalizes_and_clamps_score():
    out = asyncio.run(
        judge_feed(
            _FEED,
            _PROFILE,
            completer=_fake(json.dumps({"score": 8, "reasoning": "coherent + on-taste", "issues": ["belt missing"]})),
        )
    )
    assert out["applicable"] is True
    assert out["score_10"] == 8.0 and out["score"] == 0.8
    assert out["reasoning"] == "coherent + on-taste"
    assert out["issues"] == ["belt missing"]


def test_judge_clamps_out_of_range_score():
    out = asyncio.run(judge_feed(_FEED, _PROFILE, completer=_fake(json.dumps({"score": 99}))))
    assert out["score_10"] == 10.0  # clamped into 1-10


def test_judge_not_applicable_on_bad_output():
    out = asyncio.run(judge_feed(_FEED, _PROFILE, completer=_fake("no json here")))
    assert out["applicable"] is False


def test_judge_prompt_renders_set_and_profile():
    prompt = build_judge_prompt(_FEED, _PROFILE)
    assert prompt == build_judge_prompt(_FEED, _PROFILE)  # pure
    assert "Waxed Jacket" in prompt and "Selvedge Jeans" in prompt  # the set is shown
    assert "rugged-casual" in prompt and "value" in prompt  # taste + posture
    assert "as a SET" in prompt  # holistic framing, not item-by-item
