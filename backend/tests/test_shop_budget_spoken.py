"""Spoken-number budget parsing (board #12, Commerce R2 Problem 2).

Voice transcripts render numbers as words ("under a hundred bucks"), but every
budget regex requires a digit group, so a spoken budget silently parsed to None and
no cap was applied — the reported footwear symptom (sneakers over a stated $100
budget). _parse_shop_budget now normalizes spoken numerals to digits FIRST, then
runs the existing regexes unchanged. These tests cover the normalizer, the
"normalize broadly / gate narrowly" contract, and that a parsed budget actually
drops an over-budget product via the existing hard cap.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from controller.handlers.chat_handlers import (
    _normalize_spoken_numbers,
    _parse_shop_budget,
    _words_to_number,
)
from services.mart.recommend import _within_budget


@pytest.mark.parametrize(
    "text,expected",
    [
        # The board symptom: spoken budget on a footwear ask.
        ("find me some clean white sneakers, under a hundred bucks", 100.0),
        # Scale words, with/without the leading article.
        ("under a hundred bucks", 100.0),
        ("two hundred dollars", 200.0),
        ("spend fifteen hundred", 1500.0),
        ("i can spend two thousand", 2000.0),
        ("under a grand", 1000.0),
        ("under two hundred and fifty", 250.0),
        # Deterministic quantifier: "couple" = 2 (review #1/#4).
        ("a couple hundred bucks", 200.0),
        # Ordering proof — normalizer runs BEFORE the regex, so the cue still matches.
        ("around fifty", 50.0),
        ("around a hundred", 100.0),
        # Standard tens+unit compounds.
        ("seventy five bucks", 75.0),
        ("twenty five dollars", 25.0),
        # Colloquial price shorthand: single digit + tens -> digit*100 + tens.
        ("no more than two fifty", 250.0),
        ("under three ninety nine", 399.0),
        ("one twenty bucks", 120.0),
    ],
)
def test_spoken_budget_parses(text, expected):
    assert _parse_shop_budget(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        # Non-budget spoken numbers: normalized to digits but rejected by the gate
        # (no cue / no money suffix) — "normalize broadly, gate narrowly" (review #3).
        "size ten",
        "I'm a forty-two",
        "the black one",
        # "a few hundred" is intentionally unmapped — too vague for a hard cap.
        "a few hundred bucks",
        # Spoken range with "and" ("fifty and a hundred") must NOT collapse to 50*100=5000
        # — the scale-after-"and" guard bails, leaving it unparsed rather than a bogus cap.
        "between fifty and a hundred bucks",
        # Bare number, no money context — rejected for parity with bare digits
        # ("a couple hundred" behaves exactly like "200" here, which is also None).
        "a couple hundred",
        # No number at all.
        "find me a leather belt",
        # Every-turn safety (board #8 parses budget on ALL turns): a number word in
        # ordinary chat with no money cue must not become a session budget.
        "im turning thirty next week",
        "show me a couple options",
    ],
)
def test_spoken_non_budget_returns_none(text):
    assert _parse_shop_budget(text) is None


@pytest.mark.parametrize(
    "text,expected",
    [
        # Existing digit forms must be untouched by the normalizer (regression).
        ("find me a navy field jacket under $300", 300.0),
        ("chelsea boots below 250", 250.0),
        ("max 150", 150.0),
        ("150 tops", 150.0),
        ("100 to 150 max", 150.0),
        ("i want a 200 dollar watch", 200.0),
        ("recommend me jeans", None),
    ],
)
def test_digit_forms_unchanged(text, expected):
    assert _parse_shop_budget(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("a hundred", 100),
        ("a couple hundred", 200),
        ("fifteen hundred", 1500),
        ("a grand", 1000),
        ("seventy five", 75),
        ("two fifty", 250),
        ("three ninety nine", 399),
        # No concrete value -> None (bare article, bare scale, unknown quantifier).
        ("a", None),
        ("hundred", None),
        ("a few", None),
    ],
)
def test_words_to_number(text, expected):
    assert _words_to_number(text.split()) == expected


def test_normalizer_leaves_non_numbers_alone():
    # Digits pass through; the surrounding non-number words are preserved verbatim.
    assert _normalize_spoken_numbers("under $150") == "under $150"
    assert _normalize_spoken_numbers("a few hundred bucks") == "a few hundred bucks"
    assert _normalize_spoken_numbers("under a hundred bucks") == "under 100 bucks"


def test_parsed_budget_drops_over_budget_product():
    """End-to-end chain: a spoken budget parses, and the existing hard cap
    (_within_budget) then drops an over-budget product it previously let through."""
    budget = _parse_shop_budget("clean white sneakers under a hundred bucks")
    assert budget == 100.0
    over = SimpleNamespace(price_amount=170.0)  # Nike Vomero 5 from the board example
    under = SimpleNamespace(price_amount=90.0)
    assert _within_budget(over, budget) is False
    assert _within_budget(under, budget) is True


# ---------------------------------------------------------------------------
# A VOICE PRODUCT CANNOT REQUIRE A DOLLAR SIGN (2026-08-26, board Goal 5).
#
# Measured before the fix, and the pair is the whole finding:
#
#     "nothing over $200"  -> 200.0
#     "nothing over 200"   -> None
#
# No cue covered the bare phrase and the bare-price fallback needs the sign, so nothing over
# two hundred parsed to no ceiling at all. That is the root cause of P1-9 AND of the
# `in_budget None` reading in the 20-run batch — one bug, not two paths with different
# enforcement. Nothing filtered the $532 Stone Island because nothing was ever asked to.
#
# The false-positive half matters more than usual here: `_parse_shop_budget` runs on EVERY
# turn, so a cue that over-fires turns an ordinary sentence into a price cap on a turn that
# was never about money.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "utterance,expected",
    [
        ("nothing over 200", 200.0),
        ("nothing over $200", 200.0),
        ("nothing above 150", 150.0),
        ("nothing past 300", 300.0),
        ("nothing more than 120", 120.0),
        ("keep it under 200", 200.0),
        ("stay under two hundred", 200.0),
        ("cap it at 180", 180.0),
        ("my budget is 250", 250.0),
        # Still working, unchanged — the cues this round did not touch.
        ("under 200", 200.0),
        ("200 max", 200.0),
        ("no more than 200", 200.0),
        ("400 dollars total", 400.0),
        ("nothing over five bucks", 5.0),
    ],
)
def test_a_budget_spoken_without_a_dollar_sign_is_still_a_budget(utterance, expected):
    assert _parse_shop_budget(utterance) == expected


@pytest.mark.parametrize(
    "utterance",
    [
        # The hazard the new cues create: "nothing over" in front of a non-money noun.
        "nothing over 30 degrees",
        "nothing over 3 hours",
        # TWO OF THESE WERE ALREADY BROKEN before this round, on the OLD cues, and are fixed
        # here rather than left because the new ones sit next to them: `_parse_shop_budget`
        # runs on every turn and both parsed to a ceiling.
        "keep it under 30 minutes",
        "about 40 people",
        # The money-signal guard cannot catch any of these and it is worth knowing why:
        # `_MONEY_SIGNAL` itself contains "under", "max" and "about", so every one of them
        # satisfies it by construction. The UNIT is the only discriminator.
        "in the next 3 days",
        "I am a 10 to 12",
    ],
)
def test_an_ordinary_sentence_with_a_number_is_not_a_budget(utterance):
    assert _parse_shop_budget(utterance) is None


def test_a_currency_that_looks_like_a_unit_is_still_a_budget():
    """ "pounds" is deliberately not in the non-money unit list. It is a currency as often as
    a weight, and reading GBP as a unit would silently drop a real ceiling — which is the
    exact failure this whole change exists to fix."""
    assert _parse_shop_budget("under 200 pounds") == 200.0
