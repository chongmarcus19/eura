"""The branch's central claim, asserted once: nine flags, all OFF is production, each one alone.

EVERY OTHER test_cd*.py file proves ONE flag does its job. None of them proves the thing the whole
branch rests on and that board #197 asked for in as many words -- "flags default off and
independent". Those are two claims and the per-flag files only cover the first, one flag at a time:

  1. ALL NINE OFF IS PRODUCTION. An un-set environment behaves exactly as `origin/main` does.
  2. EACH FLAG ALONE MOVES ONLY ITS OWN SURFACE. Arming CD7 must not change what CD3 does.

Claim 2 is the one with no coverage at all before this file. The flags share real machinery --
CD1 reads CD4's `low_info_streak`, CD3 and CD5's brand guard both sit inside `preserve_meaning`,
CD7 and CD9 are two halves of `has_full_outfit` -- so accidental coupling is a live risk rather
than a theoretical one, and a wave that armed all nine at once could not have told the difference.

HOW IT WORKS. Each probe is a pure call whose value is flag-sensitive. The matrix arms one flag,
recomputes every probe, and asserts exactly one entry moved. A probe that moves under a flag it
does not belong to fails with both names in the message.

TWO FLAGS ARE NOT IN THE MATRIX AND THE REASON IS STRUCTURAL, not an omission.
`EURA_CD5_OCCASION_SCOPED_STATE` and `EURA_CD8_CLOSED_TURN_CLOSES` are read at a CALL SITE
(`mira_controller._build_coaching_context` decides whether to pass an occasion;
`chat_handlers._handle_general_chat` picks a prompt branch), not inside the function under test,
so there is no pure call whose value they change. `test_cd5_occasion_scoped.py` and
`test_cd8_closed_turn_closes.py` cover them at their own seams. Named here so the gap is a
recorded decision rather than a silence.
"""

from __future__ import annotations

import pytest

from controller.cd_flags import ALL as CD_FLAG_NAMES
from controller.cd_flags import cd_on

#: Recent-conversation fixture: three Eura turns deep, accessories untouched — the state 5C.1
#: fires in. A labelled transcript string, which is what `_eura_turns` splits on.
_RECENT = (
    "User: what should i wear\nEura: Navy blazer over a white tee.\n"
    "User: yeah\nEura: Dark indigo jeans with it.\n"
    "User: ok\nEura: That's the base."
)


def _prompt(occasion: str, **over) -> str:
    from controller.eura_persona import get_system_prompt

    ctx = {
        "camera_active": False,
        "occasion": occasion,
        "weather": None,
        "taste_identity": {},
        "recent_conversation": _RECENT,
        "transcript": "ok",
        "low_info_streak": 0,
        **over,
    }
    return get_system_prompt("fashion_question", "voice", "", ctx)


def _probe_cd1() -> object:
    """The accessory beat must not fire at a funeral."""
    return "ACCESSORY BEAT" in _prompt("a funeral on saturday")


def _probe_cd3() -> object:
    """A repeated send-off is dropped or rotated."""
    from controller.response_rewriter import suppress_repeat_sendoff_cd3

    return suppress_repeat_sendoff_cd3(
        "Have fun tonight.", ["Have fun tonight."], user_closed=True, occasion="drinks after work"
    )


def _probe_cd4() -> object:
    """The low-information default block."""
    return "HE IS GIVING YOU ONE-WORD ANSWERS" in _prompt("work", low_info_streak=2)


def _probe_cd5_brand() -> object:
    """A sentence-initial capital is not a brand."""
    from controller.response_rewriter import _brands_in

    return tuple(sorted(_brands_in("Wedding then. What's the dress code on the invite?")))


def _probe_cd6() -> object:
    """A closure signal routes to general_chat."""
    from controller.intent_classifier import _try_regex_fast_path

    result = _try_regex_fast_path("ok good. that works")
    return None if result is None else result[0]["params"].get("closure_signal")


def _probe_cd7() -> object:
    """A bare-plural shoe completes an outfit."""
    from controller.coaching_keywords import has_full_outfit

    return has_full_outfit("Navy blazer, white tee, dark jeans, black Chelseas.")


def _probe_cd9() -> object:
    """Denim completes an outfit as a bottom."""
    from controller.coaching_keywords import has_full_outfit

    return has_full_outfit("Dark indigo denim, white oxford, Chelsea boots.")


#: flag -> (probe, value with every flag OFF). The OFF values are `origin/main`'s behaviour and
#: are written out rather than computed, so a change to production shows up HERE as a diff a
#: reviewer has to look at, not as a silently-updated snapshot.
MATRIX: dict[str, tuple[object, object]] = {
    "EURA_CD1_ACCESSORY_EARNED": (_probe_cd1, True),  # the beat DOES fire at a funeral today
    "EURA_CD3_SENDOFF_REGISTER": (_probe_cd3, "Have fun tonight."),  # repeat ships today
    "EURA_CD4_LOW_INFO_DEFAULT": (_probe_cd4, False),
    "EURA_CD5_BRAND_TOKEN_GUARD": (_probe_cd5_brand, ("wedding", "what")),  # "What" reads as a brand
    "EURA_CD6_CLOSURE_FAST_PATH": (_probe_cd6, None),  # falls to the LLM today
    "EURA_CD7_SHOE_VOCAB": (_probe_cd7, False),
    "EURA_CD9_DENIM_BOTTOM": (_probe_cd9, False),
}

#: Read at a call site, so no pure probe can see them. Covered by their own files.
NOT_PROBEABLE = frozenset({"EURA_CD5_OCCASION_SCOPED_STATE", "EURA_CD8_CLOSED_TURN_CLOSES"})


@pytest.fixture(autouse=True)
def _all_flags_off(monkeypatch):
    """EXPLICITLY "0", not un-set. Since 2026-09-04 an un-set flag is ON, so a fixture that
    deleted the variable would silently test the ARMED arm and every "this is production"
    assertion below would be asserting the opposite of its own name."""
    for name in CD_FLAG_NAMES:
        monkeypatch.setenv(name, "0")


def test_every_flag_is_accounted_for():
    """A flag added later must land in the matrix or be named unprobeable — not just appear."""
    assert set(MATRIX) | NOT_PROBEABLE == set(CD_FLAG_NAMES), (
        f"unaccounted: {set(CD_FLAG_NAMES) - set(MATRIX) - NOT_PROBEABLE}"
    )


@pytest.mark.parametrize("name", sorted(CD_FLAG_NAMES))
def test_every_flag_defaults_on(name, monkeypatch):
    """THE SHIPPED STATE. Un-set means ON — these are live, not merged-and-inert."""
    monkeypatch.delenv(name, raising=False)
    assert cd_on(name) is True


@pytest.mark.parametrize("name", sorted(CD_FLAG_NAMES))
def test_an_explicit_zero_still_turns_it_off(name, monkeypatch):
    """THE ROLLBACK, and the harness's control arm. One env var, no deploy."""
    monkeypatch.setenv(name, "0")
    assert cd_on(name) is False


@pytest.mark.parametrize("name", sorted(MATRIX))
def test_all_off_is_production(name):
    """CLAIM 1. With every flag forced to "0", each probe returns what origin/main returns."""
    probe, off_value = MATRIX[name]
    assert probe() == off_value


@pytest.mark.parametrize("armed", sorted(MATRIX))
def test_one_flag_alone_moves_only_its_own_surface(monkeypatch, armed):
    """CLAIM 2, the one nothing covered before. The flags share machinery -- CD1 reads CD4's
    streak, CD3 and the brand guard both live inside `preserve_meaning`, CD7 and CD9 are two
    halves of `has_full_outfit` -- so coupling is a live risk, and a wave arming all nine at once
    could not tell the difference."""
    monkeypatch.setenv(armed, "1")
    for name, (probe, off_value) in MATRIX.items():
        actual = probe()
        if name == armed:
            assert actual != off_value, f"{armed} armed but its own probe did not move"
        else:
            assert actual == off_value, f"{armed} armed and it moved {name}'s surface: {actual!r}"


@pytest.mark.parametrize("spelling", ["0", "off", "no", "false", "FALSE", "Off"])
def test_a_falsy_spelling_turns_it_off(monkeypatch, spelling):
    """Every spelling a person might reach for when rolling back at 2am."""
    for name in MATRIX:
        monkeypatch.setenv(name, spelling)
    for _name, (probe, off_value) in MATRIX.items():
        assert probe() == off_value


@pytest.mark.parametrize("spelling", ["", "   "])
def test_an_empty_value_is_unset_and_therefore_on(monkeypatch, spelling):
    """`EURA_CD3=` in a shell or a Railway field is a variable nobody set a VALUE for, not a
    deliberate rollback. It reads as un-set, which is ON."""
    for name in MATRIX:
        monkeypatch.setenv(name, spelling)
    for _name, (probe, off_value) in MATRIX.items():
        assert probe() != off_value


@pytest.mark.parametrize("spelling", ["treu", "yeah", "maybe", "ON!"])
def test_an_unrecognised_value_fails_toward_off(monkeypatch, spelling):
    """A typo lands on today's code with the flag down, not on an arm nobody chose. That is the
    safer of the two wrong answers, and it is why `cd_on` reads as "unset OR truthy" rather than
    "not falsy"."""
    for name in MATRIX:
        monkeypatch.setenv(name, spelling)
    for _name, (probe, off_value) in MATRIX.items():
        assert probe() == off_value


def test_all_nine_armed_together_is_the_wave_arm(monkeypatch):
    """The composition board #204 ruled on. Every probe moves; nothing raises."""
    for name in CD_FLAG_NAMES:
        monkeypatch.setenv(name, "1")
    for name, (probe, off_value) in MATRIX.items():
        assert probe() != off_value, f"{name} did not move with everything armed"
