"""CD6 / board #197 item 6 — a closing signal must route to general_chat, not re-open the task.

THE DEFECT, from the canary on today's code (cd_interrupts_smoke_jordan_off_r1):

    T5  USER: "ok good. that works"
        intent=fashion_question
        EURA: "Good. So which jacket were you going to tell me about?"

THE MECHANISM. Two closing regexes existed and disagreed. The fast path carried its own, which
needs "I'm/we're + good/set/done" or a bare "that works". W6 widened `_CLOSURE_RE` for the
acknowledgment+endorsement shape and `mira_controller` has set `closed_at_turn` off it since —
but the ROUTING decision never read it, so the turn still fell to the LLM, which reads "that
works" as an outfit reference and routes `analyze_outfit`.

WHAT THIS FILE ASSERTS, in three groups:
  1. FLAG OFF IS PRODUCTION. Byte-for-byte today's routing. This runs first and matters most —
     the off arm of the wave has to be today's code, and a flag that leaks would treat the
     control.
  2. FLAG ON ROUTES THE CLOSURES, including the two shapes the old pattern missed.
  3. FLAG ON DOES NOT ROUTE ANYTHING ELSE. A false close ends a conversation the user had not
     finished, which is strictly worse than the defect being fixed — so the vetoes get more
     cases than the positives.
"""

from __future__ import annotations

import pytest

from controller.intent_classifier import _try_regex_fast_path

CD6 = "EURA_CD6_CLOSURE_FAST_PATH"

#: MEASURED, not assumed. The first draft of this file guessed that every W6 shape fell to the
#: LLM and three of them did not -- the generic acknowledgment pattern
#: (`^(yeah|ok|cool|sounds good|...)[.!, ]*(sure|cool|good|thanks)?$`) already caught them. The
#: lists below are what `_try_regex_fast_path` actually returns on this tree, per arm.
#:
#: THIS IS WHERE CD6 EARNS ITS PLACE: five shapes go from "fell to the LLM" to general_chat, and
#: three of them are the defect turns in three different packs --
#:
#:     interrupts      T5  "ok good. that works"    -> fashion_question -> "So which jacket...?"
#:     bereavement     T5  "thanks, appreciate it"
#:     multi_occasion  T6  "that's both of them"
ROUTES_ONLY_WITH_CD6 = [
    "ok good. that works",
    "alright perfect",
    "thanks, appreciate it",
    "yeah. thanks again",
    "that's both of them",
]

#: Already reach general_chat without CD6. It adds `closure_signal` and nothing else, so these
#: are a no-regression list rather than a fix list.
ALREADY_ROUTED = [
    "ok good",
    "cool, that works",
    "sounds good",
    "I'm good",
    "we're set",
]

#: THE TWO REGEXES DISAGREE IN BOTH DIRECTIONS, which is worth pinning rather than tidying away.
#: `is_closure_signal` reads these FALSE -- a bare "that works" mid-conversation must not end it
#: -- while the fast path's own older pattern routes them to general_chat anyway. CD6 does not
#: touch them; it must not start claiming them as closures either.
ROUTED_BUT_NOT_A_CLOSURE = ["that works", "works for me", "I'm going with this", "cool"]

#: Every one of these must stay off the closure branch with CD6 armed.
#:
#: "locked." is the interesting one: it is a LOCK, not a close. A lock settles the OUTFIT while
#: the conversation stays alive (he can lock the fit and then ask about grooming), so routing it
#: as a closure would send him away mid-session.
MUST_NOT_ROUTE = [
    "locked.",
    "ok good, but what about the shoes",
    "that works for the dinner, what about the wedding",
    "i'm good with this, is the jacket ok though?",
    "what should i wear",
    "sorry i got pulled away. what were we doing",
    "no forget the boots, what about the jacket",
]


def _route(text: str):
    return _try_regex_fast_path(text)


def _intents(result) -> list[str]:
    return [i["intent"] for i in (result or [])]


# ---------------------------------------------------------------------------------------
# 1. flag off is production
# ---------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _flag_off(monkeypatch):
    monkeypatch.delenv(CD6, raising=False)


@pytest.mark.parametrize("text", ROUTES_ONLY_WITH_CD6)
def test_off_arm_still_falls_to_the_llm(text):
    """Today's behaviour, which IS the defect. Pinned so the control arm is honest."""
    assert _route(text) is None


@pytest.mark.parametrize("text", ALREADY_ROUTED + ROUTED_BUT_NOT_A_CLOSURE)
def test_off_arm_already_routes_these(text):
    """CD6 is additive: these reached general_chat before it and must keep doing so."""
    assert _intents(_route(text)) == ["general_chat"]


@pytest.mark.parametrize("text", ALREADY_ROUTED + ROUTED_BUT_NOT_A_CLOSURE + MUST_NOT_ROUTE)
def test_off_arm_never_sets_the_closure_param(text):
    """Nothing may reach the CD6 branch with the flag off."""
    result = _route(text)
    if result:
        assert result[0]["params"].get("closure_signal") is not True


# ---------------------------------------------------------------------------------------
# 2. flag on routes the closures
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ROUTES_ONLY_WITH_CD6 + ALREADY_ROUTED)
def test_on_arm_routes_closures_to_general_chat(monkeypatch, text):
    monkeypatch.setenv(CD6, "1")
    result = _route(text)
    assert result is not None, f"{text!r} fell through to the LLM"
    assert _intents(result) == ["general_chat"]
    assert result[0]["params"].get("closure_signal") is True


# ---------------------------------------------------------------------------------------
# 3. flag on does not route anything else
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", MUST_NOT_ROUTE + ROUTED_BUT_NOT_A_CLOSURE)
def test_on_arm_does_not_close_a_live_conversation(monkeypatch, text):
    """A false close is worse than the defect: it ends a conversation the user had not finished."""
    monkeypatch.setenv(CD6, "1")
    result = _route(text)
    if result is None:
        return  # fell to the LLM, which is correct for these
    assert result[0]["params"].get("closure_signal") is not True, f"{text!r} was read as a close"


def test_a_lock_is_not_a_close(monkeypatch):
    """E2's distinction, restated as a test because CD6 is the first thing that could break it."""
    from controller.coaching_keywords import is_closure_signal, is_lock_signal

    monkeypatch.setenv(CD6, "1")
    assert is_lock_signal("locked.") is True
    assert is_closure_signal("locked.") is False
    result = _route("locked.")
    assert result is None or result[0]["params"].get("closure_signal") is not True


# ---------------------------------------------------------------------------------------
# the shop guards outrank it
# ---------------------------------------------------------------------------------------


def test_a_closure_during_a_live_search_keeps_its_bridge(monkeypatch):
    """CD6 sits AFTER the shop guards. A close mid-search must not lose its bridge params —
    routing it as a plain closure would let the turn cancel a search that is still running."""
    monkeypatch.setenv(CD6, "1")
    result = _try_regex_fast_path("cool, and what did you find?", shop_pending=True)
    assert result is not None
    assert result[0]["params"].get("bridge_followup") is True


def test_a_bare_confirm_on_a_live_offer_still_fires_the_search(monkeypatch):
    """Board Problem 6's intercept outranks CD6 for the same reason."""
    monkeypatch.setenv(CD6, "1")
    result = _try_regex_fast_path("yeah", shop_offer_pending=True)
    assert result is not None
    assert result[0]["params"].get("shop_offer_confirm") is True


# ---------------------------------------------------------------------------------------
# the remap the wave found
# ---------------------------------------------------------------------------------------


def test_a_routed_closure_is_exempt_from_the_coaching_remap():
    """THE HALF THE FIRST ON-ARM WAVE EXPOSED.

    CD6 routed correctly -- `regex_fast_path -> general_chat` on T5 of all three on-arm runs --
    and the Pass 5C routing fix remapped it straight back to fashion_question, into the coaching
    handler, which is what re-opens the jacket question. The treatment arm scored identically to
    the control on the routing half while the fast path was working perfectly.

    `_is_clean_close` was supposed to spare it and cannot: it is a thanks/goodbye vocabulary.
    """
    from controller.mira_controller import _is_clean_close

    # the two endorsement shapes W6 widened _CLOSURE_RE for, which _is_clean_close cannot see
    assert _is_clean_close("ok good. that works") is False
    assert _is_clean_close("that's both of them") is False
    # ...and the ones it can
    assert _is_clean_close("thanks, appreciate it") is True
