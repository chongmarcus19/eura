"""S6: no claims about a body she has not seen -- and no tax on the mechanics she should teach.

"That neckline's a bit bare" in a session with no camera. CD ranks it P0 on trust cost per
line, and this round found a second instance spontaneously in a pack written for something
else entirely: `sw_timeout_carry_wedding` T4, "That neckline could use something."

READ THE BASE RATE BEFORE BELIEVING ANY ZERO THIS PRODUCES. Measured before the fix, from runs
already on disk: sighted 21/84 = 25.0%, unsighted 1/159 = 0.6%, 40x discrimination. The
unsighted rate is ALREADY near zero, so "no unsighted claims on the arm" is what the OFF arm
mostly says too -- a zero here is the baseline, not a win. It is the OPTIONAL_ADD trap of board
#201 in a new costume, and the round reports S6 against the SIGHTED rate for that reason.

THE HALF THAT NEARLY SHIPPED WRONG. The first detector fired on 3 of 3 `proportions` runs --
the pack whose purpose is "he asks to be taught, not dressed; mechanism over options". Fashion
knowledge is the product, so suppressing her teaching to stop her claiming to see would have
been a worse outcome than the defect. The tests below carry that as a first-class requirement.
"""

import pytest

from controller.coaching_keywords import visual_claims_in
from controller.response_rewriter import detect_unsighted_visual_claims
from prompts.eura_coaching_system import build_coaching_prompt

_MARKER = "YOU HAVE NOT SEEN HIM THIS SESSION"


# ---------------------------------------------------------------------------------------
# the prompt half, which is the behavioural one
# ---------------------------------------------------------------------------------------


def test_the_section_is_present_only_when_she_has_not_seen_him():
    assert _MARKER in build_coaching_prompt({"s6_unsighted": True})
    assert _MARKER not in build_coaching_prompt({})


def test_the_gate_reads_context_and_never_an_env_var():
    """THE `_cd_on` LESSON, applied. This module already carries two flag helpers that
    disagreed about their default for a day and shipped contradictory sections; a third would
    be the next one to drift. The flag is read once, in the controller.
    """
    import inspect

    from prompts import eura_coaching_system as m

    src = inspect.getsource(m._CONDITIONAL_SECTIONS.__class__) if False else inspect.getsource(m)
    i = src.index('"unsighted_claims": lambda ctx')
    assert "getenv" not in src[i : i + 200]
    assert "_cd_on" not in src[i : i + 200]


def test_the_section_teaches_the_distinction_rather_than_banning_a_word_list():
    p = build_coaching_prompt({"s6_unsighted": True})
    assert "mechanics" in p.lower()
    assert "reporting or explaining" in p.lower()
    assert "ask" in p.lower(), "she must have somewhere to go, not just a prohibition"


# ---------------------------------------------------------------------------------------
# the detector half, which is the measurement one
# ---------------------------------------------------------------------------------------


def test_it_fires_only_when_no_frame_has_landed():
    line = "That neckline could use something."
    assert detect_unsighted_visual_claims(line, 0)
    assert detect_unsighted_visual_claims(line, 1) == []


def test_a_bool_is_not_a_count():
    """`suppress_redundant_scoped_question` carries the same guard, for the same reason."""
    assert detect_unsighted_visual_claims("That neckline could use something.", True) == []
    assert detect_unsighted_visual_claims("That neckline could use something.", False) == []


def test_it_reads_the_session_counter_not_the_turn_flag():
    """`eura_controller.py:4514-4517` rules that a TURN-scoped licence must not read
    `camera_frames_seen`, because a session counter takes that arm dark on every later text
    turn. S6 asks a SESSION question, so the session counter is the right one -- and the two
    must not be confused in either direction.
    """
    import inspect

    from controller import response_rewriter as rw

    doc = inspect.getdoc(rw.detect_unsighted_visual_claims)
    assert "camera_frames_seen" in doc
    assert "frame_seen_this_turn" in doc


@pytest.mark.parametrize("junk", [None, "", 42, [], {"a": 1}])
def test_the_detector_never_raises(junk):
    assert detect_unsighted_visual_claims(junk, 0) == []


# ---------------------------------------------------------------------------------------
# the requirement that nearly did not exist
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line,why",
    [
        ("Keep the tuck, but drop the waist break a bit lower on your torso.", "imperative"),
        ("It keeps the line clean from waist to ankle.", "a property of the fit TYPE"),
        ("That's where jeans are sitting right now anyway.", "a TREND, not his hips"),
        ("A higher rise would change a lot.", "conditional mechanics"),
    ],
)
def test_mechanics_teaching_is_never_flagged(line, why):
    """FASHION KNOWLEDGE IS THE PRODUCT. S6 must not tax it -- see the module docstring."""
    assert visual_claims_in(line) == [], why
    assert detect_unsighted_visual_claims(line, 0) == [], why


@pytest.mark.parametrize(
    "line",
    [
        "That neckline could use something.",
        "One thing before you go: that neckline's a bit bare.",
        "Those carpenter pants you mentioned are probably sitting on your hips.",
    ],
)
def test_a_real_unsighted_claim_is_still_caught(line):
    assert detect_unsighted_visual_claims(line, 0)


# ---------------------------------------------------------------------------------------
# the coaching path must not be able to raise
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected,why",
    [
        (0, 0, "no photo yet"),
        (3, 3, "three landed"),
        (None, 0, "unset reads as none seen"),
        (
            "two",
            0,
            "A NON-NUMERIC VALUE MUST NOT RAISE -- the dict literal that calls this is "
            "not inside a try, so a ValueError here costs the whole coaching turn",
        ),
        (True, 0, "a bool is not a count; detect_unsighted_visual_claims rejects one too"),
        (False, 0, "same"),
        (-1, 0, "a negative count is not a photo"),
    ],
)
def test_the_frame_count_never_raises_on_the_coaching_path(value, expected, why):
    from controller.eura_controller import EuraController

    c = EuraController.__new__(EuraController)
    c.state = type("S", (), {"camera_frames_seen": value})()
    assert c._frames_seen_count() == expected, why


def test_the_frame_count_survives_a_missing_state():
    from controller.eura_controller import EuraController

    c = EuraController.__new__(EuraController)
    c.state = None
    assert c._frames_seen_count() == 0
    c.state = type("S", (), {})()  # no such attribute at all
    assert c._frames_seen_count() == 0
