"""Board #197's conversation-design flags. Read at CALL time, never at import.

WHY ONE MODULE AND NOT SEVEN `_xx_enabled()` FUNCTIONS. The repo's idiom is a per-module reader
(`_j5_enabled`, `_g2_enabled`, `_w2_enabled`, ...) and that is right when one flag is read in one
place. #197's seven are read from five modules -- `intent_classifier`, `response_rewriter`,
`eura_persona`, `coaching_keywords` and `prompts.eura_coaching_system` -- and several are read
from more than one. Seven copies of the same three-line reader in five files is seven things to
drift, and the round has already paid for a duplicated flag list once (phase_i_wave's FLAGS,
which phase_j_wave imports rather than restates).

CALL TIME, NOT IMPORT TIME, AND THAT IS THE WHOLE CONTRACT. Every reasoner flag in this repo is
read at import (handoff section 6), which is why the K probes have to set `os.environ` twice --
once before the reasoner is imported and once after `load_dotenv`. These are read on every call,
so a probe, a test or the wave can flip an arm without re-importing the controller, and
`monkeypatch.setenv` works the way a test author expects.

DEFAULT ON, AS OF 2026-09-04. They shipped default-OFF because that is what board #197 asked for,
and because it is what made the before/after measurable -- the control arm has to BE production,
in the same process on the same tree.

That job is done. All nine are measured, the founder-read wave is clean (28 cells, 0 failures,
159 turns), and a flag that ships off with nobody owning the switch tends to stay off:
`EURA_J5_CLOSURE_ROTATION` shipped default-OFF in Phase J and appears nowhere in this repo except
its own reader, still off. Merged-but-inert is not shipped.

AN EXPLICIT "0" STILL WINS, and that is the property worth keeping. `cd_on` returns True when the
variable is UNSET and False for "0"/"off"/"no"/"false". So the rollback is one env var, the
harness's off arm still works -- `cd_wave` names every flag on BOTH arms and forces "0" on the
control -- and every paired measurement in the round stays reproducible.
"""

from __future__ import annotations

import os

#: Accepted truthy spellings, matching `_j5_enabled` and `_j6b_enabled` so a flag set the way the
#: last two rounds set theirs keeps working.
_TRUE = ("1", "true", "yes", "on")

#: #197 item -> flag name. CD2 (doubt loop) was built, measured 0/3 and DROPPED at board #200:
#: "a real stylist who already approved the outfit holds her ground and keeps coaching. The user
#: second-guessing is not a defect worth adding 1s of latency to fix."
#: `BRAND_TOKEN_GUARD` is not one of the six; it is the `_brands_in`
#: capitalised-token bug the Step 0 diagnosis found under CD5's repeat-ask observable.
CD1_ACCESSORY_EARNED = "EURA_CD1_ACCESSORY_EARNED"
CD3_SENDOFF_REGISTER = "EURA_CD3_SENDOFF_REGISTER"
CD4_LOW_INFO_DEFAULT = "EURA_CD4_LOW_INFO_DEFAULT"
CD5_OCCASION_SCOPED_STATE = "EURA_CD5_OCCASION_SCOPED_STATE"
CD5_BRAND_TOKEN_GUARD = "EURA_CD5_BRAND_TOKEN_GUARD"
CD6_CLOSURE_FAST_PATH = "EURA_CD6_CLOSURE_FAST_PATH"

#: Found by the validation wave, not by #197. `_SHOE_RE` matches "Chelsea boots" and not the bare
#: plural "Chelseas", so an outfit whose footwear she names that way never reads as complete --
#: and the 5C.2 camera-offer gate never fires. Board #202: fix it, own flag, own commit.
CD7_SHOE_VOCAB = "EURA_CD7_SHOE_VOCAB"

#: CD6's second half. The routing is clean and `_handle_general_chat` re-asks anyway.
CD8_CLOSED_TURN_CLOSES = "EURA_CD8_CLOSED_TURN_CLOSES"

#: The bottom half of the same gate. `_BOTTOM_RE` has no "denim", so "dark indigo denim" is not a
#: bottom -- which the cdv2 wave showed is the binding constraint on CD4's own cell. Board #204.
CD9_DENIM_BOTTOM = "EURA_CD9_DENIM_BOTTOM"

ALL = (
    CD1_ACCESSORY_EARNED,
    CD3_SENDOFF_REGISTER,
    CD4_LOW_INFO_DEFAULT,
    CD5_OCCASION_SCOPED_STATE,
    CD5_BRAND_TOKEN_GUARD,
    CD6_CLOSURE_FAST_PATH,
    CD7_SHOE_VOCAB,
    CD8_CLOSED_TURN_CLOSES,
    CD9_DENIM_BOTTOM,
)


def cd_on(flag: str) -> bool:
    """Is this CD flag armed? UNSET means ON. Never raises.

    THREE STATES, and the middle one is the reason this is not just `not off`:

        unset / empty          -> ON    the shipped behaviour
        "0" / "off" / "no"     -> OFF   the rollback, and the wave's control arm
        "1" / "true" / "on"    -> ON    explicit, what the probes set

    A VALUE THAT IS NEITHER IS OFF. A typo'd `EURA_CD3_SENDOFF_REGISTER=treu` lands on today's
    code with the flag down, rather than on an arm nobody chose. That is the safer of the two
    wrong answers, and it is why this reads as "unset OR truthy" instead of "not falsy".

    An unreadable environment is ON: at that point the process cannot tell you anything, and the
    shipped default is the honest fallback.
    """
    try:
        raw = os.getenv(flag)
        if raw is None or not raw.strip():
            return True
        return raw.strip().lower() in _TRUE
    except Exception:  # a flag read must never cost the turn
        return True
