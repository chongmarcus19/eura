"""Board id 20 — Item 5: one Eura-voice sentence when nothing could be done with a message.

Five of the six measured bucket-five dead ends have been closed by mechanisms (M1, price,
occasion). This is for what is left — "not my style" and its relatives, where there is genuinely
nothing in the sentence to act on and inventing a steer would be worse than saying so.

THE WHOLE RISK IS THE OVER-CLAIM. Buckets four and five exist specifically to avoid telling the
user we took a direction we did not take (rulings A1 and C3), and handing that turn to a language
model is the fastest way to reopen it. So: the substitution only ever happens over a dead end,
and every failure keeps the ratified deterministic copy.

Copy is DRAFT, pending the batched voice pass.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.mart import (
    _ACK_MAX_CHARS,
    Feedback,
    Mart,
    acknowledge,
    feedback_is_unactionable,
)

BUCKET_FIVE = "I can't handle a request like that just yet."
ACK = "what is it about them — the cut, the colours, the price?"


def _ack(payload):
    async def _fake(_p: str) -> str:
        return payload

    return asyncio.run(acknowledge("not my style", completer=_fake))


# --- when it fires ------------------------------------------------------------------------------


def test_a_message_with_nothing_in_it_is_unactionable():
    assert feedback_is_unactionable(Feedback())


def test_a_resolvable_brand_is_actionable():
    assert not feedback_is_unactionable(Feedback(away=["Nike"]))


def test_a_routable_garment_is_actionable():
    assert not feedback_is_unactionable(Feedback(toward=["running shoes"]))


@pytest.mark.parametrize(
    "fb",
    [
        Feedback(budget=[{"ceiling": 80.0, "category": ""}]),
        Feedback(occasions=[{"occasion": "wedding", "when": ""}]),
        Feedback(price_direction=[{"move": "cheaper", "category": ""}]),
        Feedback(references=[{"term": "this brand", "kind": "brand"}]),
        Feedback(adjacent=[{"brand": "Filson", "edge": "lateral"}]),
        Feedback(target_negative=["that jacket"]),
    ],
)
def test_every_structured_channel_counts_as_actionable(fb):
    """Each of these has its own reply bucket that reports something real. None may be replaced
    by a question about nothing."""
    assert not feedback_is_unactionable(fb)


def test_an_unroutable_term_is_unactionable():
    """Bucket four — the honest miss. The user named something, it reached no channel."""
    assert feedback_is_unactionable(Feedback(toward=["vacation"]))


def test_the_predicate_is_pure_and_needs_no_ledger():
    """It runs OUTSIDE the row lock, before any Mart exists for this request — `apply_mart_state`
    forbids I/O inside the lock, so the decision cannot depend on user state."""
    assert feedback_is_unactionable(Feedback(toward=["blah blah"])) is True


# --- the call itself ------------------------------------------------------------------------------


def test_a_good_sentence_comes_back_clean():
    assert _ack(ACK) == ACK


def test_surrounding_quotes_are_stripped():
    assert _ack(f'"{ACK}"') == ACK


@pytest.mark.parametrize("bad", ["", "   ", "x" * (_ACK_MAX_CHARS + 1)])
def test_an_unusable_answer_falls_back_to_empty(bad):
    """ "" is the DESIGNED value, not a degraded one — it means the caller keeps the ratified copy."""
    assert _ack(bad) == ""


def test_a_contraction_is_not_an_unbalanced_quote():
    """The first cut of the quote guard counted apostrophes and threw away four of five good
    replies — "didn't" carries exactly one. An apostrophe is a letter in English."""
    good = "I couldn't quite get that, try something like less formal."
    assert _ack(good) == good


def test_a_reply_carrying_double_quotes_is_rejected():
    """Measured from a live run: `try specifying a style like "bohemian or a budget like "under $50.`

    Note it carries TWO quotes, both used as openers — so a parity check (my first cut) calls it
    balanced and lets it through. The prompt forbids quotation marks, so their presence is itself
    evidence the model went off-script."""
    assert _ack('try a style like "bohemian or a budget like "under $50.') == ""
    assert _ack('try something like "less formal".') == ""


def test_an_unreachable_model_falls_back_to_empty():
    async def _boom(_p: str) -> str:
        raise RuntimeError("no model")

    assert asyncio.run(acknowledge("not my style", completer=_boom)) == ""


# --- substitution in the engine ---------------------------------------------------------------------


def _mart():
    m = Mart({"taste_identity": "minimalist"}, looks=[])
    m.feed = {"feed": []}

    async def _ensure():
        return m.feed

    m.ensure_feed = _ensure  # type: ignore[method-assign]
    return m


def _feedback(m, payload, ack=""):
    async def _fake(_p: str) -> str:
        return payload

    m.feedback_completer = _fake
    m._last_feedback = None
    return asyncio.run(m.apply_feedback("msg", regen_now=False, ack=ack))


def test_the_ack_replaces_a_dead_end():
    turn = _feedback(_mart(), "{}", ack=ACK)
    assert turn["reply"] == ACK


def test_no_ack_leaves_the_ratified_copy_standing():
    assert _feedback(_mart(), "{}")["reply"] == BUCKET_FIVE


def test_the_ack_never_replaces_a_reply_that_reported_a_real_change():
    """The failure this guards against: a turn that DID steer, answered with a question about
    nothing. That is the A1/C3 over-claim inverted, and just as wrong."""
    turn = _feedback(_mart(), '{"away": [{"term": "Nike", "strength": "strong"}]}', ack=ACK)
    assert turn["reply"] != ACK
    assert "Nike" in turn["reply"]


@pytest.mark.parametrize(
    "payload",
    [
        '{"budget": [{"ceiling": 80}]}',
        '{"occasions": [{"occasion": "wedding"}]}',
        '{"price_direction": [{"move": "cheaper"}]}',
    ],
)
def test_a_structured_channel_keeps_its_own_reply(payload):
    turn = _feedback(_mart(), payload, ack=ACK)
    assert turn["reply"] != ACK


def test_the_ack_is_what_gets_persisted_to_history():
    """Both model calls are made before the lock precisely so the sentence the user saw is the
    sentence the activity panel records. A reply computed after the write would not be."""
    m = _mart()
    _feedback(m, "{}", ack=ACK)
    assert m.snapshot()["ledger"]["history"][-1]["reply"] == ACK
