"""The state-ledger round's flags. Read at CALL time, never at import. DEFAULT OFF.

WHY THIS IS NOT `cd_flags`, AND WHY IT IS NOT A `default=` PARAMETER ON `cd_on`.

`cd_on` returns True when its variable is UNSET. That is correct for #197 -- those nine are
measured, shipped, and the default IS the behaviour. It is exactly wrong here. S1 through S7 are
unmeasured, and a round whose flags ship armed has no control arm: the "before" would be the
after. The rule for this round is default OFF and independent, and reusing `cd_on` would have
shipped seven armed flags while the plan said otherwise.

A `default=False` parameter on `cd_on` was the other option and is worse. It puts the safety
property at the CALL site, where a new caller gets it wrong by omission and nothing fails --
which is the shape of every defect this round exists to fix. Here the module IS the answer:
importing from `s_flags` cannot accidentally mean default-on.

THE THREE STATES, mirroring `cd_on`'s shape but not its default:

    unset / empty          -> OFF   this round's ground rule; the control arm
    "1" / "true" / "on"    -> ON    explicit, what the probes set
    "0" / "off" / "no"     -> OFF   explicit, what the off arm forces

A value that is neither is OFF, for `cd_on`'s reason: a typo'd `EURA_S1_LOCK_CONTRACT=treu`
lands on today's code rather than on an arm nobody chose. Here that is also the safe direction
rather than merely the safer of two wrong answers, because OFF is production.

AN UNREADABLE ENVIRONMENT IS OFF. This is the one place the two modules genuinely disagree
rather than differing by a default. `cd_on` returns True there because the shipped default is
the honest fallback when the process cannot tell you anything. For an unmeasured flag the
honest fallback is not to fire.

`tests/test_s_flag_independence.py` is the mirror of `test_cd_flag_independence`, inverted:
where that one asserts every flag defaults ON, this asserts every flag defaults OFF. The two
files are the pin that keeps a round's flags on the side of the line its plan put them.
"""

from __future__ import annotations

import os

#: Accepted truthy spellings. Identical to `cd_flags._TRUE` on purpose -- a flag set the way the
#: last three rounds set theirs must work, and the DEFAULT is the only thing that differs.
_TRUE = ("1", "true", "yes", "on")

#: state-ledger item -> flag name. S0 has no flag: it is the substrate, it ships no behaviour of
#: its own, and its exit is a unit-test suite rather than an observable. A flag over a structure
#: nothing reads would be a flag over nothing.
S1_LOCK_CONTRACT = "EURA_S1_LOCK_CONTRACT"
S2_OCCASION_LEDGER = "EURA_S2_OCCASION_LEDGER"
S3_ONE_ASK = "EURA_S3_ONE_ASK"
S4_PREFERENCE_SCOPE = "EURA_S4_PREFERENCE_SCOPE"
S5_CORRECTION_ECHO = "EURA_S5_CORRECTION_ECHO"
S6_SIGHTED_CLAIMS = "EURA_S6_SIGHTED_CLAIMS"
S7_TIMEOUT_CARRY = "EURA_S7_TIMEOUT_CARRY"

#: Every S flag, so the wave and the tests enumerate one list rather than restating it. The
#: duplicated-flag-list mistake has been paid for once already (`phase_i_wave.FLAGS`, which
#: `phase_j_wave` imports rather than copies).
ALL: tuple[str, ...] = (
    S1_LOCK_CONTRACT,
    S2_OCCASION_LEDGER,
    S3_ONE_ASK,
    S4_PREFERENCE_SCOPE,
    S5_CORRECTION_ECHO,
    S6_SIGHTED_CLAIMS,
    S7_TIMEOUT_CARRY,
)


def s_on(flag: str) -> bool:
    """Is this state-ledger flag armed? UNSET MEANS OFF. Never raises.

    The inverse of `controller.cd_flags.cd_on` in its default and identical in everything else.
    See the module docstring for why that difference is deliberate rather than an oversight.
    """
    try:
        raw = os.getenv(flag)
        if raw is None or not raw.strip():
            return False
        return raw.strip().lower() in _TRUE
    except Exception:  # a flag read must never cost the turn
        return False
