"""C2 — "IT SHOULD JUST SAY THIS IS NOT APPROPRIATE FOR A FUNERAL SERVICE, PERIOD" (Marcus).

Photo 8 of the 2026-08-12 audit: a jacket and cargo trousers, at a funeral. What Eura said:

    "This is almost there — tuck the shirt into the trousers before the jacket goes back on."

Round 3 (#654) made the garment move and the occasion move PEERS on one list, which is right when
both are plausible answers to what he asked. ON A `no` THEY ARE NOT PEERS. A micro-fix offered
beside "this is wrong for where you're going" tells him the outfit is nearly there, which is the
opposite of the message — and CHOOSE_RULE will reasonably pick the concrete, actionable tuck over
the uncomfortable truth, because that is what CHOOSE_RULE is for.

So on a floor-dispositive turn the garment moves come off the list entirely. This is not a
re-litigation of Round 3: it is one branch of it, and the branch where Round 3's premise (both are
candidate answers) does not hold.

NARROW ON PURPOSE. disposition `no` only, and `no` requires occasion_fit `off` — a hard,
non-bridgeable mismatch, which after the floor work means a room with a CODE. An `almost` keeps both
moves, because there the fix genuinely is the answer.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.rating_handlers import _build_fork_rating_user_msg

_FUNERAL = "a funeral service"
_SAID = "how's this"

# The photo-8 configuration: a real garment fix AND a hard occasion mismatch on the same turn. This
# combination is the whole defect — either one alone was already handled.
_TUCK_FIX = [{"rank": 1, "fix": "tuck the shirt into the trousers", "taste_direction": "workwear"}]
_OFF = {
    "occasion_fit": "off",
    "bridge": "a dark suit and dress shoes",
    "what_clashes": "cargo trousers and sunglasses at a funeral service",
}


def _verdict(disposition, fixes, situation, occasion=_FUNERAL):
    return {
        "derived": {"disposition": disposition},
        "subject": {"occasion": occasion},
        "verdict_block": {
            "verdict": {"judgment": "the pieces are clean"},
            "whats_carrying_it": "the jacket",
            "breaks": [{"id": "b1", "mechanic": "fit", "what": "shirt untucked", "severity": "minor"}],
            "mechanics": {"fit": {"assessment": "shirt untucked", "status": "minor"}},
        },
        "fit_block": {"fixes": fixes, "register": "direct"},
        "situation_block": situation,
    }


def _msg(disposition="no", fixes=None, situation=None):
    v = _verdict(disposition, fixes if fixes is not None else _TUCK_FIX, situation or _OFF)
    return _build_fork_rating_user_msg(v, _SAID, _FUNERAL, False, True)


def test_the_micro_fix_is_suppressed_on_a_hard_occasion_mismatch():
    """THE DEFECT, pinned. The tuck must not be offered as the move — not as the top-ranked fix, not
    as a peer on the candidate list, not as a small optional thing."""
    msg = _msg()
    assert "tuck the shirt" not in msg.lower()
    assert "the garment move:" not in msg


def test_the_occasion_is_what_she_is_handed_instead():
    """Suppressing the fix without supplying the alternative would leave her with a verdict and no
    content — which is how a stage ends up fabricating one."""
    msg = _msg()
    assert "a dark suit and dress shoes" in msg
    assert "OCCASION is the issue" in msg


def test_she_is_told_not_to_soften_it_with_an_adjustment():
    """The instruction has to be explicit. The advisor block still carries the full read, including
    the mechanics that produced the tuck, and without this she can reasonably assemble it herself."""
    msg = _msg()
    assert "Do NOT offer a small adjustment" in msg


def test_an_almost_keeps_both_moves():
    """ROUND 3 IS NOT UNDONE. On a bridgeable mismatch the garment fix is a real answer to a real
    question, and both moves must still arrive as peers."""
    borderline = {**_OFF, "occasion_fit": "borderline"}
    msg = _msg(disposition="almost", situation=borderline)
    assert "tuck the shirt" in msg
    assert "the garment move:" in msg
    assert "the occasion move" in msg


def test_a_garment_only_no_is_untouched():
    """`no` with no occasion problem is not this branch. Nothing should change for a turn where the
    verdict is driven by the garments alone."""
    on = {"occasion_fit": "on", "bridge": "", "what_clashes": ""}
    msg = _msg(disposition="no", situation=on)
    assert "tuck the shirt" in msg


def test_a_dispositive_no_with_nothing_to_say_falls_back_to_prod():
    """The F5 guard above this branch cannot reach the case: it requires `not handed_fix`, and here a
    fix EXISTS and has just been suppressed. Without its own guard, a `no` with an empty bridge and
    an empty clash produces "be direct about the occasion" with no occasion content — an instruction
    to fabricate, which is the one thing the whole reasoner exists to prevent."""
    empty = {"occasion_fit": "off", "bridge": "", "what_clashes": ""}
    assert _msg(disposition="no", situation=empty) is None
