"""R6 C3 — when nothing was written to state, say so. Bucket five.

OBSERVED, Set 2 wedding probe: "I've got a wedding in September, show me things for that" produced
an empty `toward`, no occasion mechanism exists, the feed was unchanged in register — and the reply
was "Got it, noted." The drop that followed contained a flannel plaid shirt, a wax bucket hat, a
blank crewneck and a Steel City crewneck. Better than R4, which falsely claimed a steer, and worse
than an honest decline.

The machinery already existed and already fired correctly for the OTHER shape — a term written to
`toward` that then failed to resolve gets bucket four's ratified hedge. What had no copy was the
case where the utterance produced no state write at all.

COPY IS FOUNDER-AUTHORED AND FINAL (board id 5). No "Got it" prefix: the other four buckets lead
with it because they confirm acceptance, and this bucket is the opposite. That is the whole point
of C3, so `test_bucket_five_does_not_read_as_acceptance` is the test that matters here.

SCOPE: the zero-signal case ONLY. The partial cases (W18 — "that work for flat feet", "in my
budget") are deferred and this commit does not build for them.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.mart.harness.mart import (
    RES_NONE,
    RES_PROMPT,
    RES_SCORE,
    _drop_contentless,
    _feedback_reply,
    _is_contentless,
)

BUCKET_FIVE = "I can't handle a request like that just yet."


# ---------------------------------------------------------------------------
# Bucket five
# ---------------------------------------------------------------------------


def test_a_zero_write_message_says_nothing_was_recorded():
    assert _feedback_reply([], []) == BUCKET_FIVE


def test_bucket_five_does_not_read_as_acceptance():
    """THE RULING. The other four buckets confirm; this one declines. A "Got it" here would be the
    same over-claim C3 exists to close, in the one place the system knows for certain it did
    nothing."""
    reply = _feedback_reply([], [])
    assert not reply.startswith("Got it")
    assert "noted" not in reply.lower()


def test_bucket_four_is_untouched_and_still_names_the_miss():
    """Disjoint by construction: bucket four requires a term, bucket five requires none. Bucket
    four's copy was ratified 2026-08-10 and must not move."""
    reply = _feedback_reply(["danner"], [], {"danner": RES_NONE})
    assert reply == "Got it. I've noted danner, though that isn't something I can act on yet."
    assert reply != BUCKET_FIVE


def test_the_four_existing_bucket_strings_are_byte_unchanged():
    """F3 ratified copy. Extending membership must not restructure the reply."""
    assert _feedback_reply(["a"], ["b"]) == "Got it — leaning more into a and dialing back the b."
    assert (
        _feedback_reply(["x"], [], {"x": RES_PROMPT})
        == "Got it. I'll keep an eye out for x, though that's not something I can pin to a category yet."
    )
    assert _feedback_reply(["navy"], [], {"navy": RES_SCORE}) == "Got it — leaning more into navy."


@pytest.mark.parametrize(
    "kwargs",
    [
        {"adjacency": [{"brand": "Filson", "neighbours": True, "edge": "lateral"}]},
        {"budget": [{"category": "boots", "ceiling": 300}]},
    ],
)
def test_a_question_answered_is_not_a_zero_write(kwargs):
    """An adjacency ask or a stated ceiling DID write something, so bucket five must not fire."""
    assert _feedback_reply([], [], **kwargs) != BUCKET_FIVE


# ---------------------------------------------------------------------------
# W24 — the filler-noun guard, riding in the same commit
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("term", ["something", "everything", "things", "stuff", "some things", "that"])
def test_filler_nouns_never_reach_the_ledger(term):
    """`things` was already caught; `something` was the gap, and it produced the degenerate
    "I've noted something, though that isn't something I can act on yet.\""""
    assert _is_contentless(term)
    assert _drop_contentless([term]) == []


@pytest.mark.parametrize("term", ["loud", "big", "excessive", "too loud", "looser fits", "chelsea boots"])
def test_real_terms_are_never_dropped_as_filler(term):
    """The hazard the guard's own docstring names: `_canon` blanks INTENSIFIERS, and a user
    rejecting "loud" being deleted in silence is the worst failure this system has."""
    assert not _is_contentless(term)
    assert _drop_contentless([term]) == [term]


def test_the_wedding_probe_produces_an_honest_decline_end_to_end():
    """The observed defect, as a single assertion. The occasion noun and the filler both fall out
    at extraction, leaving nothing — and the reply now says so instead of confirming."""
    extracted = _drop_contentless(["something", "things"])
    assert extracted == []
    assert _feedback_reply(extracted, []) == BUCKET_FIVE
