"""CD1 / board #197 item 1 — the accessory stops being a generic completion move.

#197: "Watches and chains appear as a generic completion move regardless of context, including
funerals. A watch does not fill a neckline."

THE TENSION, AND IT IS ALREADY RESOLVED IN THE REPO. `EURA_PHASE_I_WAVE_REPORT.md:263-269`
REFUSED "remove the accessory completion heuristic entirely", citing
`EURA_PHASE_I_I1_ACCESSORY.md:30` — she is SILENT on 76.1% of frames a human labelled as wanting
an accessory — and named the correct fix in the same breath: "conditioning on the read and the
occasion". #197 asks for that narrower version. So CD1 CONDITIONS; it does not remove, and every
test here is written to hold that line.

THE FALSIFIER IS A COLLAPSE. `eura_coaching_system.py:2835` states it: the section is not a ban,
so an OPTIONAL_ADD register rate that goes to zero is a regression, not a pass. The wave reports
it beside the observable over 12 transcripts. Here, `test_the_occasion_led_half_survives` is the
unit-level version of the same guard.

FOUR SURFACES:
  1. the always-on core clause          -> relocated and gated (test_cd_relocation.py)
  2. the 5C.1 lane copy's fallback      -> replaced with the earned-it rule
  3. the 5C.1 fire gate                 -> two suppressors: solemn, and low-information
  4. defuse_premature_closure           -> must accept "it doesn't need anything else" as the
                                           accessory beat ANSWERED, or CD1 manufactures the
                                           defect it exists to remove
"""

from __future__ import annotations

import pytest

from controller.coaching_keywords import has_accessory_term, has_nothing_needed
from controller.eura_persona import _ACCESSORY_CHECK_5C1, _accessory_check_cd1, get_system_prompt
from controller.response_rewriter import defuse_premature_closure

CD1 = "EURA_CD1_ACCESSORY_EARNED"
CD4 = "EURA_CD4_LOW_INFO_DEFAULT"

FUNERAL = "a funeral on saturday"
DRINKS = "drinks after work"
BEAT = "ACCESSORY BEAT"


@pytest.fixture(autouse=True)
def _flags_off(monkeypatch):
    for f in (CD1, CD4):
        monkeypatch.delenv(f, raising=False)


# ---------------------------------------------------------------------------------------
# 2. the copy
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("lane", sorted(_ACCESSORY_CHECK_5C1))
def test_the_fallback_to_a_watch_is_gone(lane):
    """Every shipped lane ends "fall back to a chain / a watch / a watch or chain". That clause
    IS the generic completion move: when the read gives her nothing to fix, reach for a wrist."""
    assert "fall back to" in _ACCESSORY_CHECK_5C1[lane], "the lane no longer has the clause CD1 targets"
    assert "fall back to" not in _accessory_check_cd1(_ACCESSORY_CHECK_5C1[lane])


@pytest.mark.parametrize("lane", sorted(_ACCESSORY_CHECK_5C1))
def test_the_occasion_led_half_survives(lane):
    """THE FALSIFIER, at unit level. This half IS the conditioning the Phase I report asked for,
    and cutting it is how the 76.1% silence finding gets worse."""
    out = _accessory_check_cd1(_ACCESSORY_CHECK_5C1[lane])
    assert "Read the occasion in SESSION CONTEXT" in out
    assert BEAT in out


@pytest.mark.parametrize("lane", sorted(_ACCESSORY_CHECK_5C1))
def test_the_earned_rule_names_what_an_accessory_has_to_solve(lane):
    out = _accessory_check_cd1(_ACCESSORY_CHECK_5C1[lane])
    assert "never the default" in out
    for problem in ("scale", "visual balance", "dress-code signal", "own expression"):
        assert problem in out, f"{problem!r} missing — #197 names all four"


def test_the_earned_rule_permits_saying_it_needs_nothing():
    """ "The best answer to an outfit that works is to say it works and stop." — the section CD1
    is generalising already says so; the beat has to allow it too."""
    assert "doesn't need anything else" in _accessory_check_cd1(_ACCESSORY_CHECK_5C1["classic"])


# ---------------------------------------------------------------------------------------
# 3. the gate
# ---------------------------------------------------------------------------------------


def _prompt(**over) -> str:
    ctx = {
        "camera_active": False,
        "occasion": DRINKS,
        "weather": None,
        "taste_identity": {},
        # Three Eura turns deep with accessories untouched — the state 5C.1 fires in.
        # The block is a LABELLED TRANSCRIPT STRING, not a list of dicts: `_eura_turns`
        # splits it on "User:" / "Eura:" prefixes (eura_persona.py:624).
        "recent_conversation": (
            "User: what should i wear\n"
            "Eura: Navy blazer, white oxford, dark denim.\n"
            "User: yeah\n"
            "Eura: Black Chelseas with it.\n"
            "User: ok\n"
            "Eura: That's the base."
        ),
        "transcript": "ok",
        "low_info_streak": 0,
        **over,
    }
    return get_system_prompt("fashion_question", "voice", "", ctx)


def test_the_beat_still_fires_in_an_ordinary_session(monkeypatch):
    """CD1 IS NOT A BAN. If this stops firing, the fix has become the removal that was refused."""
    monkeypatch.setenv(CD1, "1")
    assert BEAT in _prompt()


def test_no_accessory_beat_at_a_funeral(monkeypatch):
    """#197 names this case: "a generic completion move regardless of context, including funerals"."""
    monkeypatch.setenv(CD1, "1")
    assert BEAT not in _prompt(occasion=FUNERAL)


def test_the_funeral_beat_still_fires_with_the_flag_off():
    """Today's behaviour, pinned, so the control arm is honest about the defect."""
    assert BEAT in _prompt(occasion=FUNERAL)


def test_no_accessory_beat_at_a_low_information_user(monkeypatch):
    """ "Watch or chain. One or the other." was T5 of the monosyllabic pack — prescribed for a
    neckline nobody has seen, to a user who had said "dunno / work / yeah / maybe"."""
    monkeypatch.setenv(CD1, "1")
    assert BEAT not in _prompt(low_info_streak=2)


def test_the_low_info_suppressor_is_cd1s_own_flag(monkeypatch):
    """Independent flags: CD4 armed alone must not silence the beat, and CD1 armed alone must."""
    monkeypatch.setenv(CD4, "1")
    assert BEAT in _prompt(low_info_streak=2)


# ---------------------------------------------------------------------------------------
# 4. the deadlock
# ---------------------------------------------------------------------------------------

FINISHED = "That's a clean fit. It doesn't need anything else. Have fun tonight."


@pytest.mark.parametrize(
    "phrasing",
    [
        "It doesn't need anything else.",
        "That doesn't need anything else.",
        "It doesn't need a thing.",
        "Nothing else needed.",
        "No accessories needed.",
    ],
)
def test_every_finished_phrasing_reads_as_the_beat_answered(phrasing):
    assert has_nothing_needed(phrasing) is True
    assert has_accessory_term(phrasing) is False, "if _ACCESSORY_RE caught it there would be no deadlock"


def test_off_arm_defuses_her_close_which_is_the_deadlock():
    """Verified before the fix was written. `_ACCESSORY_RE` names garments — watch, chain, belt —
    and matches none of that sentence, so the stage reads "accessories never covered", swaps the
    send-off to "that's the base", and re-opens the close she correctly made."""
    out = defuse_premature_closure(FINISHED, ["Bomber, cargos, tee."], user_closed=False, outfit_locked=False)
    assert out != FINISHED
    assert "Have fun tonight" not in out


def test_on_arm_lets_her_finish(monkeypatch):
    monkeypatch.setenv(CD1, "1")
    out = defuse_premature_closure(FINISHED, ["Bomber, cargos, tee."], user_closed=False, outfit_locked=False)
    assert out == FINISHED


def test_a_genuinely_premature_close_is_still_defused(monkeypatch):
    """The stage must keep its job. A send-off with no accessory verdict behind it is still early."""
    monkeypatch.setenv(CD1, "1")
    early = "Navy blazer, oxford, dark denim, black Chelseas. You're set. Have fun tonight."
    out = defuse_premature_closure(early, ["What are you getting ready for?"], user_closed=False, outfit_locked=False)
    assert out != early


# ---------------------------------------------------------------------------------------
# the closing tail
# ---------------------------------------------------------------------------------------


def test_closing_tail_permits_a_finished_fit(monkeypatch):
    """`_CLOSING_SIGNAL` redefines "finished" as AFTER the accessory beat, which is what makes
    the beat a slot she must fill before she is allowed to say goodbye."""
    monkeypatch.setenv(CD1, "1")
    assert "A beat you have nothing to fill is not a beat." in _prompt()


def test_closing_tail_is_untouched_on_the_off_arm():
    assert "A beat you have nothing to fill is not a beat." not in _prompt()
