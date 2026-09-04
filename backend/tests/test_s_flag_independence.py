"""The state-ledger flags must default OFF, and must not be `cd_on` wearing a different name.

THE MIRROR OF `test_cd_flag_independence`, INVERTED. That file's central assertion is
`test_every_flag_defaults_on`: the #197 flags are measured and shipped, so unset means on.
This round's flags are unmeasured, so unset must mean off -- otherwise the round has no
control arm, because the before would be the after.

WHY A SEPARATE FILE AND A SEPARATE MODULE. The handoff's trap, stated plainly: the plan said
S flags would use "the existing `_env_on(name)` helper shape". There is no `_env_on`. The
helper that exists is `cd_flags.cd_on`, and it returns True for an unset variable. Reusing it
would have shipped seven armed flags on a round whose first ground rule is that they ship
dark, and nothing would have failed to say so. These tests are what make that a failure
instead of a surprise.

The last assertion in this file is the one that matters most: the two helpers must DISAGREE on
unset. If someone later "unifies" them, that test fails and names the reason.
"""

import pytest

from controller.cd_flags import ALL as CD_FLAG_NAMES
from controller.cd_flags import cd_on
from controller.s_flags import ALL as S_FLAG_NAMES
from controller.s_flags import (
    S1_LOCK_CONTRACT,
    S2_OCCASION_LEDGER,
    S3_ONE_ASK,
    S4_PREFERENCE_SCOPE,
    S5_CORRECTION_ECHO,
    S6_SIGHTED_CLAIMS,
    S7_TIMEOUT_CARRY,
)
from controller.s_flags import s_on


@pytest.fixture(autouse=True)
def _no_leaked_arms(monkeypatch):
    """A shell export must not arm a flag under the test suite. `.env` is not loaded by pytest."""
    for name in S_FLAG_NAMES:
        monkeypatch.delenv(name, raising=False)


# ---------------------------------------------------------------------------------------
# the ground rule
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(S_FLAG_NAMES))
def test_every_flag_defaults_off(name, monkeypatch):
    """THE ROUND'S FIRST GROUND RULE. Unset means dark -- production is the off arm."""
    monkeypatch.delenv(name, raising=False)
    assert s_on(name) is False


@pytest.mark.parametrize("name", sorted(S_FLAG_NAMES))
@pytest.mark.parametrize("empty", ["", "   ", "\t"])
def test_an_empty_value_is_unset_and_therefore_off(name, empty, monkeypatch):
    """An exported-but-blank variable is not an arm. `EURA_S1_LOCK_CONTRACT=` arms nothing."""
    monkeypatch.setenv(name, empty)
    assert s_on(name) is False


@pytest.mark.parametrize("name", sorted(S_FLAG_NAMES))
@pytest.mark.parametrize("truthy", ["1", "true", "TRUE", "yes", "on", "On"])
def test_an_explicit_truthy_arms_it(name, truthy, monkeypatch):
    """Spellings match `cd_flags._TRUE`, so a flag set the last three rounds' way still works."""
    monkeypatch.setenv(name, truthy)
    assert s_on(name) is True


@pytest.mark.parametrize("name", sorted(S_FLAG_NAMES))
@pytest.mark.parametrize("falsy", ["0", "off", "no", "false", "FALSE"])
def test_an_explicit_falsy_is_the_off_arm(name, falsy, monkeypatch):
    """The wave's off arm FORCES "0" rather than unsetting, so a shell export cannot leak in."""
    monkeypatch.setenv(name, falsy)
    assert s_on(name) is False


@pytest.mark.parametrize("name", sorted(S_FLAG_NAMES))
def test_an_unrecognised_value_fails_toward_off(name, monkeypatch):
    """A typo lands on production, not on an arm nobody chose."""
    monkeypatch.setenv(name, "treu")
    assert s_on(name) is False


def test_an_unreadable_environment_is_off(monkeypatch):
    """WHERE THE TWO MODULES GENUINELY DIVERGE, not just in their default.

    `cd_on` answers ON when it cannot read the environment, because the shipped default is the
    honest fallback. For an unmeasured flag the honest fallback is not to fire.
    """

    def _boom(*_a, **_k):
        raise RuntimeError("environ is gone")

    import controller.s_flags as _s

    monkeypatch.setattr(_s.os, "getenv", _boom)
    assert _s.s_on(S1_LOCK_CONTRACT) is False


# ---------------------------------------------------------------------------------------
# independence, and the boundary with #197
# ---------------------------------------------------------------------------------------


def test_every_flag_is_accounted_for():
    """S0 has no flag ON PURPOSE -- it is the substrate and ships no behaviour of its own."""
    assert set(S_FLAG_NAMES) == {
        S1_LOCK_CONTRACT,
        S2_OCCASION_LEDGER,
        S3_ONE_ASK,
        S4_PREFERENCE_SCOPE,
        S5_CORRECTION_ECHO,
        S6_SIGHTED_CLAIMS,
        S7_TIMEOUT_CARRY,
    }
    assert len(S_FLAG_NAMES) == 7
    assert not any("S0" in n for n in S_FLAG_NAMES)


@pytest.mark.parametrize("name", sorted(S_FLAG_NAMES))
def test_one_flag_alone_leaves_the_others_dark(name, monkeypatch):
    """INDEPENDENT, as the round requires -- seven flags, not one switch with seven labels."""
    monkeypatch.setenv(name, "1")
    for other in S_FLAG_NAMES:
        assert s_on(other) is (other == name), other


def test_the_s_flags_do_not_collide_with_the_cd_flags():
    """Two namespaces, no shared variable. An S arm must not move a #197 surface."""
    assert not (set(S_FLAG_NAMES) & set(CD_FLAG_NAMES))


@pytest.mark.parametrize("name", sorted(S_FLAG_NAMES))
def test_arming_an_s_flag_does_not_arm_a_cd_flag(name, monkeypatch):
    """This round measures S against SHIPPED #197 behaviour; it must not perturb it."""
    monkeypatch.setenv(name, "1")
    for cd in CD_FLAG_NAMES:
        monkeypatch.delenv(cd, raising=False)
        assert cd_on(cd) is True, cd  # still their own default, untouched


# ---------------------------------------------------------------------------------------
# the assertion that exists to survive a future tidy-up
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(S_FLAG_NAMES))
def test_the_two_helpers_must_disagree_on_unset(name, monkeypatch):
    """DO NOT UNIFY `s_on` AND `cd_on`. The differing default is the point of both.

    If this fails, someone has made one helper serve both rounds. The #197 flags are measured
    and shipped, so unset means ON for them. These are unmeasured, so unset means OFF. A single
    helper cannot be right about both, and the round that loses the argument loses its control
    arm silently.
    """
    monkeypatch.delenv(name, raising=False)
    assert s_on(name) is False
    assert cd_on(name) is True  # same unset variable, opposite and correct answers
