"""The two `_cd_on`-shaped helpers must answer identically, including for an UNSET variable.

WHY THIS FILE EXISTS. `prompts/eura_coaching_system.py` cannot import `controller.cd_flags`
at module level -- `controller/__init__.py` imports `MiraController`, which imports that
module -- so it carries a private `_cd_on`. Until 2026-09-04 that copy returned False for an
unset variable while `cd_flags.cd_on` returned True, and the two gates that consult it are
INVERTED (`not _cd_on(...)`). So on a production process with no CD variables set,
`low_verbal_probe` and `accessory_default_elevation` rendered against their own flags: CD4's
tail said STOP ASKING AND MAKE THE CALL while `low_verbal_probe` said ask the smallest
concrete question, in one prompt, on one turn.

WHY NOTHING CAUGHT IT. `test_cd_flag_independence`'s autouse fixture forces every flag to
"0" -- the single state where a default-ON and a default-OFF helper agree. And a wave sets
every flag explicitly to "1", so both arms measure a prompt production does not ship; setting
a flag to its own default value is how a wave hides a default-value bug.

So this file tests the UNSET case first and hardest, and pins the two helpers to each other
across every spelling rather than restating either one's table.
"""

import importlib

import pytest

from controller.cd_flags import ALL as CD_FLAG_NAMES
from controller.cd_flags import cd_on

_eura_coaching_system = importlib.import_module("prompts.eura_coaching_system")
_cd_on = _eura_coaching_system._cd_on

#: Every spelling either helper documents, plus the two that decide the round.
_SPELLINGS = (
    None,  # unset -- THE ONE THAT WAS WRONG
    "",  # empty is unset
    "   ",  # whitespace is unset
    "1",
    "true",
    "yes",
    "on",
    "TRUE",
    "On",
    "0",
    "off",
    "no",
    "false",
    "treu",  # a typo lands on today's code with the flag DOWN, not on an arm nobody chose
)


@pytest.mark.parametrize("value", _SPELLINGS)
@pytest.mark.parametrize("name", sorted(CD_FLAG_NAMES))
def test_the_two_helpers_agree_on_every_spelling(name, value, monkeypatch):
    """PARITY, not a restated table. If one moves, this fails rather than the prompt drifting."""
    if value is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, value)
    assert _cd_on(name) == cd_on(name), (name, value)


@pytest.mark.parametrize("name", sorted(CD_FLAG_NAMES))
def test_unset_is_on_in_the_prompt_helper_too(name, monkeypatch):
    """THE SHIPPED STATE. The mirror of `test_every_flag_defaults_on`, on the other helper."""
    monkeypatch.delenv(name, raising=False)
    assert _cd_on(name) is True


def test_an_unset_cd4_suppresses_the_section_that_contradicts_it(monkeypatch):
    """THE DEFECT ITSELF, at the gate rather than at the helper.

    `low_verbal_probe` tells her to ask a smaller question; CD4's tail tells her to stop
    asking and make the call. With CD4 live -- which unset now means -- only one of them may
    be in the prompt, and it is not this section.
    """
    monkeypatch.delenv("EURA_CD4_LOW_INFO_DEFAULT", raising=False)
    gate = _eura_coaching_system._CONDITIONAL_SECTIONS["low_verbal_probe"]
    assert gate({}) is False


def test_an_explicit_zero_still_brings_the_section_back(monkeypatch):
    """THE ROLLBACK ARM. Turning CD4 off must restore the behaviour it replaced."""
    monkeypatch.setenv("EURA_CD4_LOW_INFO_DEFAULT", "0")
    gate = _eura_coaching_system._CONDITIONAL_SECTIONS["low_verbal_probe"]
    assert gate({}) is True


def test_the_accessory_gate_moves_with_cd1_the_same_way(monkeypatch):
    """The second of the two inverted gates, so neither is fixed by accident."""
    gate = _eura_coaching_system._CONDITIONAL_SECTIONS["accessory_default_elevation"]
    monkeypatch.delenv("EURA_CD1_ACCESSORY_EARNED", raising=False)
    assert gate({}) is False
    monkeypatch.setenv("EURA_CD1_ACCESSORY_EARNED", "0")
    assert gate({}) is True


def test_an_unreadable_environment_is_on_in_both(monkeypatch):
    """At that point the process cannot tell you anything and the shipped default is honest."""

    def _boom(*_a, **_k):
        raise RuntimeError("environ is gone")

    monkeypatch.setattr(_eura_coaching_system.os, "getenv", _boom)
    assert _cd_on("EURA_CD4_LOW_INFO_DEFAULT") is True
