"""C7 — the ownership leak is a HEDGING failure. Pure: no LLM, no DB.

I DIAGNOSED THIS WRONG TWICE AND THE SEEDS SETTLED IT. The audit reported three ownership
assertions and the action plan treated them as fabrication; the Desktop-side ruling that followed
was to make the "your X" ban absolute. Reading the pinned persona seeds shows all three name REAL
heard items on Jordan at confidence 0.59:

    stored "tan suede chelsea boots"   said "your Chelsea boots"
    stored "black leather derbies"     said "your black derbies"
    stored "navy wool trousers"        said "your navy trousers"

Nothing was invented. My second diagnosis — that response_rewriter early-returns on an empty
wardrobe index — is true in general and not what happened: the wardrobe was full and the early
return never fired. It failed because the pattern was a LITERAL match on the stored string, and
people abbreviate their own clothes.

An absolute ban would have been wrong for all three. Heard-at-0.59 is a HEDGE tier under the
ratified phrasing discipline, not a phrase to suppress — banning it discards the confidence-tier
design instead of enforcing it.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.response_rewriter import _is_plural, rewrite_assertive_conversational

HEARD = [
    {"text": "tan suede chelsea boots", "source": "heard", "confidence": 0.59},
    {"text": "black leather derbies", "source": "heard", "confidence": 0.59},
    {"text": "navy wool trousers", "source": "heard", "confidence": 0.59},
    {"text": "grey overcoat", "source": "heard", "confidence": 0.59},
]


@pytest.mark.parametrize(
    ("said", "expected_fragment"),
    [
        ("Swap the sneakers for your Chelsea boots.", "those Chelsea boots you mentioned"),
        ("You have your black derbies?", "those black derbies you mentioned"),
        ("Swap those for your navy trousers.", "those navy trousers you mentioned"),
        ("Your grey overcoat would work.", "That grey overcoat you mentioned"),
    ],
)
def test_the_three_founder_flagged_assertions_now_hedge(said, expected_fragment):
    assert expected_fragment in rewrite_assertive_conversational(said, HEARD)


def test_it_uses_his_words_not_the_index_entry():
    """ "that tan suede chelsea boots you mentioned" hedges correctly and sounds like a database.
    The point is to soften the claim, not to recite the record."""
    out = rewrite_assertive_conversational("Swap the sneakers for your Chelsea boots.", HEARD)
    assert "tan suede" not in out


def test_a_garment_he_never_mentioned_is_left_alone():
    """The loosening must not hedge every garment in the sentence. The head noun is REQUIRED — a
    jacket is not a pair of trousers however many adjectives sit between them."""
    said = "Your jacket looks good."
    assert rewrite_assertive_conversational(said, HEARD) == said


def test_an_already_hedged_line_is_not_double_hedged():
    said = "I think you mentioned your Chelsea boots."
    assert rewrite_assertive_conversational(said, HEARD) == said


def test_a_qualifier_run_never_crosses_a_determiner():
    """ "Swap those for your navy trousers" matched from "those" all the way to "trousers" with a
    bare \\w+ filler, and the rewrite swallowed the real determiner — "those for your navy trousers
    you mentioned". Adjectives only."""
    out = rewrite_assertive_conversational("Swap those for your navy trousers or chinos.", HEARD)
    assert "those for your" not in out
    assert "those navy trousers you mentioned" in out


@pytest.mark.parametrize(
    ("word", "plural"),
    [("boots", True), ("derbies", True), ("trousers", True), ("chinos", True), ("overcoat", False), ("dress", False)],
)
def test_number_agreement(word, plural):
    """ "that Chelsea boots you mentioned" is the right hedge wearing the wrong number, and most
    garments are plural. "-ss"/"-us"/"-is" are why a bare trailing s is the wrong test."""
    assert _is_plural(word) is plural


def test_a_seen_item_is_still_named_with_confidence():
    """The confidence tiers are the thing an absolute ban would have destroyed. A camera-confirmed
    item may be named assertively; only heard-only items hedge."""
    seen = [{"text": "navy blazer", "source": "seen", "confidence": 0.9}]
    said = "Your navy blazer is doing the work here."
    assert rewrite_assertive_conversational(said, seen) == said
