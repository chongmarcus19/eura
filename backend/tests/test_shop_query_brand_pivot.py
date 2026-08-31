"""A brand pivot must not carry the last turn's ASR residue into the search.

Prod 2026-08-31, two consecutive turns:

    T1  "Can you just find me uni cloth shirts?"      # ASR for "Uniqlo"
    T2  "Can you just find me some H and M items?"

The search that ran on T2 was `H&M uni cloth shirts`. A mis-heard brand from one turn ago, welded
to the brand the user had actually just named. `_clean_shop_query` kept "uni cloth" on T1 because
"shirts" is a garment noun and the unknown tokens rode along as modifiers; on T2 "items" is not a
garment noun, so the fresh-request bail in `_maybe_adjust_prior_query` did not fire and the brand
branch prepended H&M to all of it.

THE STEER IS RIGHT AND STAYS. "Some H&M items" after two turns about shirts really does mean H&M
shirts, and bailing to None would have deflected with "what are you hunting for?" on a turn whose
answer was plain. What changed is what the steer is allowed to CARRY.

Run:  cd backend && pytest tests/test_shop_query_brand_pivot.py -q
"""

from __future__ import annotations

import pytest

from controller.handlers.chat_handlers import _accountable_terms, _maybe_adjust_prior_query


# (prior_query, utterance, expected) — the first row is the prod failure.
PIVOTS = [
    ("uni cloth shirts", "Can you just find me some H and M items?", "H&M shirts"),
    # The branch's own motivating case (2026-08-26) — must keep working unchanged.
    (
        "bomber jacket",
        "any chance you can find something like that from taylor stitch",
        "Taylor Stitch bomber jacket",
    ),
    # Silhouette survives the pivot. Without _SILHOUETTE_MODIFIERS this returned "Zara trousers"
    # and quietly dropped the only thing the user had specified about the shape.
    ("wide leg trousers", "something from zara", "Zara wide leg trousers"),
    ("navy linen shirt", "anything from uniqlo?", "Uniqlo navy linen shirt"),
    ("cropped slim chinos", "got anything from cos", "COS cropped slim chinos"),
]


@pytest.mark.parametrize("prior,utterance,expected", PIVOTS)
def test_a_brand_pivot_carries_only_accountable_terms(prior, utterance, expected):
    assert _maybe_adjust_prior_query(utterance, prior) == expected


def test_the_prod_failure_specifically():
    """Named separately because it is the whole reason this file exists."""
    got = _maybe_adjust_prior_query("Can you just find me some H and M items?", "uni cloth shirts")
    assert "uni cloth" not in got
    assert got == "H&M shirts"


@pytest.mark.parametrize(
    "prior,expected",
    [
        ("uni cloth shirts", "shirts"),
        ("bomber jacket", "bomber jacket"),
        ("navy linen shirt", "navy linen shirt"),
        ("wide leg trousers", "wide leg trousers"),
        ("heavyweight flannel overshirt", "heavyweight flannel overshirt"),
    ],
)
def test_accountable_terms(prior, expected):
    assert _accountable_terms(prior) == expected


def test_accountable_terms_never_empties_a_query():
    """The fallback chain matters more than the filter — a blank query is worse than a loose one."""
    assert _accountable_terms("qwerty asdf") == "qwerty asdf"
    assert _accountable_terms("") == ""


def test_non_brand_adjustments_are_untouched():
    """The other branches of the builder must not have moved."""
    assert _maybe_adjust_prior_query("do they have that in leather?", "bomber jacket") == "leather bomber jacket"
    assert _maybe_adjust_prior_query("cheaper", "oxford shirt") == "oxford shirt"
    # A named garment is a FRESH request and still bails before any of this.
    assert _maybe_adjust_prior_query("find me some nike shoes", "oxford shirt") is None
