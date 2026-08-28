"""What she says when there is nothing to fix.

The gap these cover, from the first live review run: the persona sent a photo, the
reasoner returned `disposition: yes` with zero fixes and a ready enhancement, and the
user was told *"I'm having a temporary hiccup. Can you try that again in a moment?"*
Her best outcome was the one branch with no answer written for it (F-021), and the
verdict she had just paid for never reached the coaching prompt at all (F-022).

Both are one root cause: `suggest_improvements` was in the controller's rating flow and
absent from the coaching gate's delivery set.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.selection_handlers import SelectionHandlersMixin
from prompts.eura_coaching_system import _READ_DELIVERY_INTENTS, is_read_delivery

FRAME = "frame-hash-abc"


def _verdict(disposition="yes", fixes=None, enhancement="", carrying="", floor=None):
    return {
        "derived": {"disposition": disposition},
        "verdict_block": {
            "whats_carrying_it": carrying,
            "occasion_floor": floor if floor is not None else {"resolved": None},
        },
        "fit_block": {"fixes": fixes or [], "enhancement": enhancement},
    }


class _Handler(SelectionHandlersMixin):
    """Only the two seams the clean-yes branch touches."""

    def __init__(self, session_id="sess-default"):
        self.narrated: list[str] = []
        self.meta: list[dict] = []
        self.state = SimpleNamespace(session_id=session_id)

    async def _narrate_selection_coaching(self, base, user_input, meta):
        self.narrated.append(base)
        self.meta.append(meta)
        return f"NARRATED::{base}"


async def _answer(session_id="sess-default", said="how does this look?", **kw):
    # `said` is a parameter now because W3 (board #25) made the send-off conditional on it.
    # It was hardcoded when the send-off was unconditional and every turn got a farewell.
    h = _Handler(session_id)
    out = await h._answer_a_clean_yes(said, _verdict(**kw), "RENDERED BLOCK")
    return h, out


# --- F-022: the gate has to admit the intent the flow already runs ---------


def test_the_two_intent_sets_agree_about_photo_turns():
    """The whole of F-022. mira_controller._RATING_FLOW_INTENTS runs the rating flow for
    suggest_improvements; if this set excludes it, we pay for a read and throw it away."""
    from controller.mira_controller import _RATING_FLOW_INTENTS

    photo_intents = _RATING_FLOW_INTENTS - {"coaching_read"}
    assert photo_intents <= _READ_DELIVERY_INTENTS, (
        f"the controller runs the rating flow for {sorted(photo_intents - _READ_DELIVERY_INTENTS)} "
        "but the coaching gate will not deliver the verdict it produces"
    )


def test_general_chat_still_cannot_carry_a_verdict():
    """The C1/C2 bug is_read_delivery exists for: one photo putting EVERY later turn,
    chat included, onto the reasoned prompt. Widening must not reopen it."""
    ctx = {
        "verdict": {"x": 1},
        "verdict_frame_hash": FRAME,
        "current_frame_hash": FRAME,
        "_primary_intent": "general_chat",
    }
    assert is_read_delivery(ctx) is False


def test_a_photo_turn_that_asks_for_improvements_now_delivers():
    ctx = {
        "verdict": {"x": 1},
        "verdict_frame_hash": FRAME,
        "current_frame_hash": FRAME,
        "_primary_intent": "suggest_improvements",
    }
    assert is_read_delivery(ctx) is True


def test_the_frame_guard_is_what_still_protects_it():
    """Widening the intent set is safe only because the frame comparison is the real
    guard — a verdict for the PREVIOUS outfit must stay out."""
    ctx = {
        "verdict": {"x": 1},
        "verdict_frame_hash": FRAME,
        "current_frame_hash": "a-different-photo",
        "_primary_intent": "suggest_improvements",
    }
    assert is_read_delivery(ctx) is False


# --- F-021: a clean yes gets an answer ------------------------------------


@pytest.mark.asyncio
async def test_a_clean_yes_is_answered_instead_of_falling_through():
    """Falling through is what reached the scorer, which errored and served the hiccup."""
    _h, out = await _answer(carrying="the navy overshirt")
    assert out is not None
    assert "NARRATED::" in out["response"]


@pytest.mark.asyncio
async def test_the_affirmation_names_the_actual_garment():
    """A generic affirmation is worse than silence — it sounds like flattery. The
    recognition field's own instruction, applied here."""
    h, _out = await _answer(carrying="the heavily textured brown overcoat")
    assert "the heavily textured brown overcoat" in h.narrated[0]


@pytest.mark.parametrize("floor", [{"resolved": "pass", "for_occasion": "wedding"}, {"resolved": None}, {}])
@pytest.mark.asyncio
async def test_she_never_pitches_product_on_a_clean_yes(floor):
    """#776 ruling 1. The first cut spoke `enhancement` on important occasions, and the live
    artifact's was "add a slim, unbranded leather card holder" — a purchase, aimed at a man who
    asked how his jacket looked. She finishes the look with what he OWNS. Asserted across every
    occasion shape, because the ruling is not conditional."""
    h, out = await _answer(
        carrying="the coat",
        enhancement="add a slim, unbranded leather card holder",
        floor=floor,
    )
    whole = h.narrated[0] + " " + out["response"]
    assert "card holder" not in whole, "a clean yes must never become a shopping suggestion"


@pytest.mark.asyncio
async def test_an_important_room_is_sent_off_with_what_he_owns():
    h, _out = await _answer(carrying="the suit", floor={"resolved": "pass", "for_occasion": "wedding"})
    assert "wallet or a bag" in h.narrated[0]


@pytest.mark.asyncio
async def test_a_casual_CLOSING_turn_gets_the_practical_send_off():
    """W3 (board #25) NARROWED THIS, and the narrowing is the point. The send-off used to be
    unconditional on a casual clean-yes, so it fired on every turn — 15 of 15 rejections and
    9 of 9 change requests ended with a farewell in trial-crossed-33fa5855. It now needs a
    closure signal in his own words. This test kept its subject and gained the condition."""
    h, _out = await _answer(said="got it, thanks", carrying="the jacket", floor={"resolved": None})
    assert "wallet and keys" in h.narrated[0]


@pytest.mark.asyncio
async def test_a_casual_turn_that_is_NOT_a_close_gets_no_send_off():
    """The half that was the defect. Answering a live turn with a goodbye is approve-and-close."""
    h, _out = await _answer(said="what would you change", carrying="the jacket", floor={"resolved": None})
    assert "wallet and keys" not in h.narrated[0]


@pytest.mark.asyncio
async def test_the_verdict_survives_a_suppressed_send_off():
    """THE DIRECTNESS CONTROL. The canned line was doing double duty as a decisiveness
    signal; removing it must not take decisiveness with it. What remains is the approval."""
    h, _out = await _answer(said="let me try something else", carrying="the jacket", floor={"resolved": None})
    assert "the jacket is carrying it" in h.narrated[0]


# --- grooming and scent belong to rooms with a code ------------------------


@pytest.mark.asyncio
async def test_an_important_room_gets_a_grooming_close():
    """Wahab's direction: when it matters, the checks left are how you smell and whether you
    shaved. A RESOLVED floor is the signal — board #593, floors belong to rooms with a code."""
    from controller.handlers.selection_handlers import _GROOMING_CLOSES

    _h, out = await _answer(carrying="the suit", floor={"resolved": "pass", "for_occasion": "funeral"})
    assert any(c in out["response"] for c in _GROOMING_CLOSES)


@pytest.mark.asyncio
async def test_the_close_is_authored_verbatim_not_narrated():
    """#776 ruling 3. C6 established that a narrator handed an example both converges on it and
    drifts off the meaning, so the authored words must survive to the user unchanged."""
    from controller.handlers.selection_handlers import _GROOMING_CLOSES

    h, out = await _answer(carrying="the suit", floor={"resolved": "pass", "for_occasion": "funeral"})
    assert not any(c in h.narrated[0] for c in _GROOMING_CLOSES), "the close went through the narrator"
    assert any(c in out["response"] for c in _GROOMING_CLOSES)


def test_a_session_always_hears_the_same_close():
    """Two wordings inside one conversation reads as a glitch. Hashed, not random, so a retry of
    the same turn cannot swap her words either."""
    from controller.handlers.selection_handlers import _grooming_line

    state = SimpleNamespace(session_id="session-abc")
    assert _grooming_line(state) == _grooming_line(state)


def test_different_sessions_do_not_all_hear_one_line():
    """The whole point of the pool — the same close in every conversation reads as a script."""
    from controller.handlers.selection_handlers import _GROOMING_CLOSES, _grooming_line

    seen = {_grooming_line(SimpleNamespace(session_id=f"s-{i}")) for i in range(60)}
    assert len(seen) > 1, "every session got the same close — the pool is not rotating"
    assert seen <= set(_GROOMING_CLOSES)


@pytest.mark.asyncio
async def test_a_casual_room_is_not_given_a_checklist():
    """ "If casual he doesn't need to do all that." A creative room ends with NO floor at
    all, which is exactly what makes this test the same rule as the one above."""
    from controller.handlers.selection_handlers import _GROOMING_CLOSES

    _h, out = await _answer(carrying="the tee", floor={"resolved": None})
    assert not any(c in out["response"] for c in _GROOMING_CLOSES)


@pytest.mark.asyncio
async def test_no_occasion_stated_is_treated_as_casual():
    """The live run's own shape: subject.occasion was null. Unknown must not be lectured."""
    from controller.handlers.selection_handlers import _GROOMING_CLOSES

    _h, out = await _answer(carrying="the jacket", floor={})
    assert not any(c in out["response"] for c in _GROOMING_CLOSES)


# --- she must never affirm something she did not approve ------------------


@pytest.mark.parametrize("disposition", ["almost", "no", None])
@pytest.mark.asyncio
async def test_only_an_approval_is_affirmed(disposition):
    """`no fixes` is not the same fact as `this is good` — a verdict can decline without
    handing over a fix. Affirming there would praise an outfit she just rejected."""
    _h, out = await _answer(disposition=disposition, carrying="whatever")
    assert out is None, "prod's phrasing must stay untouched for anything but a yes"
