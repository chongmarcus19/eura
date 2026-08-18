"""M1 (board id 5, decision (a) option B) — a POINTED message is a question, not a dead end.

MEASURED, live gpt-4o-mini over 15 realistic typed-feedback messages: 6 of 15 dead-ended on
bucket five ("I can't handle a request like that just yet."), and 3 of those 6 were the user
POINTING at something — "stop showing me this brand", "I love this vibe", "I want something
for a trip". A fourth, "show me more like the first one", reached bucket four by a different
road because `first` is in none of the content-free sets.

In the worst of them the classifier had done its job perfectly — it returned
`away: [{"term": "this brand", "strength": "eliminate"}]`, the strongest magnitude in the
vocabulary — and `_drop_contentless` deleted the term because "this" is a determiner and
"brand" is a filler noun. Zero writes, and a reply telling the user their request could not be
handled.

These pin the split (reference vs filler vs real term) and the reply, WITHOUT the model: the
guards are deterministic, and the whole point of M1 is that this class of failure never
depended on a generation.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.mart import (
    Feedback,
    _feedback_reply,
    _is_reference,
    _reference_kind,
    _REFERENCE_QUESTION_ITEM,
)

BUCKET_FIVE = "I can't handle a request like that just yet."
FEED_BRANDS = ["Stüssy", "A.P.C.", "Buck Mason", "Taylor Stitch", "Uniqlo", "Nike"]


# --- the split -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "term", ["this brand", "that brand", "this vibe", "these items", "that stuff", "the first one", "this", "these"]
)
def test_pointers_are_references(term):
    assert _is_reference(term)


@pytest.mark.parametrize("term", ["things", "something", "stuff", "anything", "some things"])
def test_filler_is_still_filler(term):
    """ "show me things" named nothing, so there is nothing to ask about. It must keep dropping
    silently — that is the defect `_drop_contentless` was written for (board id 18 item 2: the
    filler noun out of "show me things" sat in Cole's toward ledger as a standing direction)."""
    assert not _is_reference(term)


@pytest.mark.parametrize("term", ["loud", "big", "excessive", "this loud print", "streetwear", "Nike", "colors"])
def test_real_terms_are_never_references(term):
    """THE ONE THAT MATTERS MOST. `_CONTENTLESS_LEAD`'s docstring records why the emptiness test
    is hand-authored: an earlier version reused `_canon`, which strips intensifiers, so "loud",
    "big" and "excessive" all canonicalised to '' and a user rejecting "loud" would have been
    deleted in silence. A term carrying any real word must never be treated as a bare pointer."""
    assert not _is_reference(term)


def test_a_brand_reference_is_distinguishable_from_an_item_one():
    assert _reference_kind("this brand") == "brand"
    assert _reference_kind("this vibe") == "item"


# --- the reply -------------------------------------------------------------------------------


def test_a_brand_reference_asks_which_brand_and_names_the_drop():
    reply = _feedback_reply([], [], {}, references=[{"term": "this brand", "kind": "brand"}], feed_brands=FEED_BRANDS)
    assert reply != BUCKET_FIVE
    assert "Which brand" in reply
    assert "Stüssy" in reply and "A.P.C." in reply


def test_the_brand_list_is_capped_so_the_question_stays_a_question():
    reply = _feedback_reply([], [], {}, references=[{"term": "this brand", "kind": "brand"}], feed_brands=FEED_BRANDS)
    assert "Nike" not in reply, "a drop's whole brand list is not a question"


def test_an_item_reference_points_at_the_affordance_that_can_carry_one():
    """The feedback box has no card context. Naming brands at someone who pointed at a VIBE would
    be answering a question they did not ask."""
    reply = _feedback_reply([], [], {}, references=[{"term": "this vibe", "kind": "item"}], feed_brands=FEED_BRANDS)
    assert reply == _REFERENCE_QUESTION_ITEM


def test_a_brand_reference_with_no_feed_brands_falls_back_rather_than_asking_an_empty_question():
    reply = _feedback_reply([], [], {}, references=[{"term": "this brand", "kind": "brand"}], feed_brands=[])
    assert reply == _REFERENCE_QUESTION_ITEM


def test_two_pointers_ask_one_question():
    """Two pointers in one message are one confusion; two questions read as an interrogation."""
    reply = _feedback_reply(
        [],
        [],
        {},
        references=[{"term": "this brand", "kind": "brand"}, {"term": "this vibe", "kind": "item"}],
        feed_brands=FEED_BRANDS,
    )
    assert reply.count("?") == 1


def test_bucket_five_survives_for_a_message_that_really_took_nothing():
    """M1 narrows bucket five; it must not empty it. A message with no terms AND no pointer is
    still the honest zero-write case, and that copy is ratified (R6 C3, board id 5)."""
    assert _feedback_reply([], [], {}, references=[], feed_brands=FEED_BRANDS) == BUCKET_FIVE


def test_a_resolved_term_beats_the_question():
    """A message that said something real AND pointed gets the real answer — the question is for
    a turn that would otherwise have written nothing at all."""
    reply = _feedback_reply(
        ["streetwear"],
        [],
        {"streetwear": "score"},
        references=[{"term": "this brand", "kind": "brand"}],
        feed_brands=FEED_BRANDS,
    )
    assert "Which brand" not in reply
    assert "streetwear" in reply


# --- the ledger ------------------------------------------------------------------------------


def test_a_reference_never_reaches_the_term_lists():
    """Board #6 P1: a raw card string reaching `toward` becomes a taste direction the generator
    is asked to steer by. Carrying references in their own bucket must not re-open that."""
    fb = Feedback(references=[{"term": "this brand", "kind": "brand", "direction": "away"}])
    assert fb.toward == [] and fb.away == [] and fb.target_negative == []


# --- classify_feedback, offline through the injectable completer -----------------------------


def _classify(payload: str):
    import asyncio

    from services.mart.harness.mart import classify_feedback

    async def _fake(_prompt: str) -> str:
        return payload

    return asyncio.run(classify_feedback("irrelevant", feed=None, completer=_fake))


def test_the_measured_failure_is_carried_not_deleted():
    """The exact response the live classifier returned for "stop showing me this brand" — a
    perfect parse at the strongest magnitude, which the guard then threw away."""
    fb = _classify('{"toward": [], "away": [{"term": "this brand", "strength": "eliminate"}], "target_negative": []}')
    assert fb.away == [], "a pointer must still never reach the ledger"
    assert [r["term"] for r in fb.references] == ["this brand"]
    assert fb.references[0]["kind"] == "brand"
    assert fb.references[0]["direction"] == "away"


def test_references_are_collected_across_every_direction_bucket():
    fb = _classify(
        '{"toward": [{"term": "this vibe", "strength": "soft"}], "away": [{"term": "that brand", "strength": "strong"}],'
        ' "target_negative": ["these"]}'
    )
    assert {r["term"] for r in fb.references} == {"this vibe", "that brand", "these"}
    assert fb.toward == [] and fb.away == [] and fb.target_negative == []


def test_a_real_term_rides_alongside_a_reference_untouched():
    fb = _classify(
        '{"toward": [{"term": "streetwear", "strength": "strong"}, {"term": "this brand", "strength": "soft"}], "away": []}'
    )
    assert fb.toward == ["streetwear"]
    assert [r["term"] for r in fb.references] == ["this brand"]


def test_filler_is_dropped_without_becoming_a_reference():
    fb = _classify('{"toward": [{"term": "something", "strength": "soft"}], "away": []}')
    assert fb.toward == [] and fb.references == []


def test_a_dropped_term_leaves_no_orphan_weight():
    """Board id 5, riding with M1. `weights` read the RAW parse, so a term the guards had just
    deleted still left its magnitude behind — measured, `{"this brand": -10.0}` over an empty
    `away`. Harmless only because every consumer looks a weight up BY a surviving term, which is
    a guarantee about the callers rather than about the data."""
    fb = _classify('{"toward": [], "away": [{"term": "this brand", "strength": "eliminate"}]}')
    assert fb.weights == {}


def test_surviving_terms_keep_their_weights():
    fb = _classify(
        '{"toward": [{"term": "streetwear", "strength": "strong"}], "away": [{"term": "this brand", "strength": "eliminate"}]}'
    )
    assert set(fb.weights) == {"streetwear"}
