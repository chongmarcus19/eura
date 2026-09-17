"""VS-B4 — the opening probe, and the four places it must stay silent.

WHY IT EXISTS. Free-form Qwen wave, 2026-09-17, four taste lanes, a local model playing the
user with nothing scripted: Sonnet opened with a direction AND one diagnostic question in 4/4
runs; terra opened with a complete four-piece outfit and no question in 0/4.

Scripted packs are structurally blind to this. The user's lines are fixed, so a missing
question changes nothing about what he says next — the run scores the same either way. It only
surfaces when the other half of the conversation is live, which is why 154 scripted harness
runs and a blinded dual-judge pass never saw it.

WHAT IS BEING ASSERTED. Not "she asks a question" — the gate. An always-on probe would trade
one deviation for another: VS-B16 says most sessions carry ZERO context questions and never one
at session start unprompted, and VS-B1 says ACT WHEN YOU CAN, you have enough the moment you
know the occasion. So the fire condition is narrow and these tests are mostly about silence.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

# Both CD arms OFF — production behaviour, and the arm the injections render in.
os.environ.setdefault("EURA_CD1_ACCESSORY_EARNED", "0")
os.environ.setdefault("EURA_CD4_LOW_INFO_DEFAULT", "0")

from controller.eura_persona import (  # noqa: E402
    _OPENING_PROBE_B4,
    _OPENING_PROBE_B4_SENTINEL,
    get_system_prompt,
)
from services.llm.persona_client import PersonaClient  # noqa: E402

BASE = dict(
    transcript="what should i wear",
    modality="voice",
    camera_available=True,
    _prior_substantive_turn=False,
)


def _prompt(**overlay) -> str:
    return get_system_prompt("general_chat", "voice", coaching_context={**BASE, **overlay})


def _fires(**overlay) -> bool:
    return _OPENING_PROBE_B4_SENTINEL in _prompt(**overlay)


# ---------------------------------------------------------------------------
# Fires: the occasion is named but does not pin a register
# ---------------------------------------------------------------------------

UNPINNED = [
    "drinks with friends friday",
    "a friend's birthday party saturday",
    "meeting my girlfriend's parents",
    "going out saturday",
    "a house party",
]


@pytest.mark.parametrize("occasion", UNPINNED)
def test_fires_when_the_occasion_does_not_pin_the_register(occasion):
    """VS-B4's own class: "house party", "going out" — the answer runs from jeans to tailored
    and which one is right depends on something he has not said yet."""
    assert _fires(occasion=occasion), f"probe did not fire for {occasion!r}"


# ---------------------------------------------------------------------------
# Silent: every suppressor, one test each so a failure names the rule
# ---------------------------------------------------------------------------

PINNED = [
    "client dinner thursday",
    "job interview monday",
    "a funeral service",
    "my cousin's wedding",
    "a deposition",
]


@pytest.mark.parametrize("occasion", PINNED)
def test_silent_when_the_occasion_already_pins_the_register(occasion):
    """The gate REUSES `_occasion_has_floor` rather than authoring a second vocabulary.

    That function already answers "does someone else set the minimum here" — which is the same
    question as "does the occasion pin the register", asked from the other side. A private list
    of casual occasions would drift from it the first time either was edited, and the two
    disagreeing is how a funeral ends up getting probed.
    """
    assert not _fires(occasion=occasion), f"probe fired on {occasion!r}, which pins the register"


def test_silent_after_the_first_substantive_turn():
    """VS-B16: at most one context question per session. The gate is `_prior_substantive_turn`,
    not a raw turn count, so it still lands when he opened with small talk — the same gate 16.1
    uses directly above it."""
    assert _fires(occasion="drinks friday")
    assert not _fires(occasion="drinks friday", _prior_substantive_turn=True)


def test_silent_when_no_occasion_is_known():
    """No occasion is a different beat. `_COLD_DISCOVERY` owns the opening where he has not
    said what he is dressing for, and two beats asking two questions on one turn is the
    interrogation VS-B16 exists to stop."""
    assert not _fires(occasion="")
    assert not _fires()


RUSHED = [
    "leaving in 5 minutes, what do i wear",
    "in a rush, need something quick",
    "running late for drinks",
    "what do i wear right now",
]


@pytest.mark.parametrize("transcript", RUSHED)
def test_silent_for_a_rushed_user(transcript):
    """VS-B11: rushed user, never probe — DECIDE. "5 minutes, dinner" gets an outfit, not a
    question about the venue."""
    assert not _fires(occasion="drinks friday", transcript=transcript)


DISTRESSED = [
    "having a rough day and nothing fits",
    "i feel gross and i hate how i look",
    "stressed about tonight, no idea what to wear",
]


@pytest.mark.parametrize("transcript", DISTRESSED)
def test_silent_for_a_distressed_user(transcript):
    """VS-N4: DISTRESS OVERRIDES THE PROBE. Distress alone is enough — he does not also have to
    be rushed, which is the original 9D failure."""
    assert not _fires(occasion="drinks friday", transcript=transcript)


# ---------------------------------------------------------------------------
# Placement — the reason this is an injection and not prose
# ---------------------------------------------------------------------------


def test_the_probe_is_marker_adjacent_and_displaces_nothing():
    """§3.5: prompt-prose bans moved 0/6 lanes, the same content injected next to the user turn
    moved 6/6. Position IS the mechanism, so it is asserted.

    Documented proximity order gains a member without moving one:
        [5A vocab][5C.2][5C.1][16.1 weather][VS-B4 probe][22 opinion-hold][User said:]
    The probe goes after 16.1 because 16.1 constrains WHAT is in the outfit and this constrains
    the SHAPE of the turn — on a turn where both fire, the shape instruction has to win.
    """
    p = _prompt(
        occasion="drinks with friends friday",
        weather="42F windy",
        taste_identity={"synthesized_anchor": "streetwear-leaning", "confidence": 0.8},
    )
    system, user = PersonaClient._split_turn_tail(p, "Your response:")
    whole = system + user
    marker = whole.find("User said:")

    probe = whole.rfind(_OPENING_PROBE_B4_SENTINEL, 0, marker)
    weather = whole.rfind("WEATHER NOTE: It is ", 0, marker)
    vocab = whole.rfind("GARMENT VOCABULARY FOR THIS USER", 0, marker)

    assert probe > 0, "probe is not before the user turn"
    assert vocab < weather < probe < marker, "documented injection order broke"


def test_the_probe_rides_the_user_message_not_the_cached_prefix():
    """It is per-turn by construction, so it must land below TURN_TAIL_MARKER — otherwise it
    is in the cached system prefix and every turn of the session pays for a T1-only beat, and
    the prefix stops being byte-identical the moment it toggles."""
    p = _prompt(occasion="drinks with friends friday")
    system, user = PersonaClient._split_turn_tail(p, "Your response:")
    assert _OPENING_PROBE_B4_SENTINEL in user
    assert _OPENING_PROBE_B4_SENTINEL not in system


# ---------------------------------------------------------------------------
# The copy itself
# ---------------------------------------------------------------------------


def test_the_copy_asks_for_one_question_and_carries_right_examples():
    """§3.5, two laws at once. Scenario-anchored RIGHT examples reliably move behaviour; WRONG
    examples placed near a training tendency become templates, so there are none here.

    And it must not fight `question_cap`, which is CORE and says one question per turn, hard.
    """
    assert "RIGHT:" in _OPENING_PROBE_B4
    assert "WRONG" not in _OPENING_PROBE_B4
    assert _OPENING_PROBE_B4.count("RIGHT:") == 2
    assert "One question" in _OPENING_PROBE_B4


def test_the_copy_is_brand_and_price_free():
    """KL-C6's lesson, one beat over: a shape-anchored example that gets "improved" into a
    concrete one seeds the fabrication it was meant to prevent. Nothing here names a label or
    a dollar figure."""
    import re

    assert not re.search(r"\$\d", _OPENING_PROBE_B4)
    for brand in ("Uniqlo", "Todd Snyder", "Carhartt", "Grailed", "Abercrombie"):
        assert brand.lower() not in _OPENING_PROBE_B4.lower()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
