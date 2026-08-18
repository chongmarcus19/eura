"""Slice 3A + amendment — the fork rating narrator voices a LEVEL IN WORDS, never a number
(board #383/#384/#388, amended #394 §6 / #404 / #405).

Pure, no LLM/DB. The behaviour lives in the module-level _build_fork_rating_user_msg; the narrator
gate is a thin `if fork_active(...)` override that leaves the prod path byte-identical.
"""

from __future__ import annotations

import inspect

import controller.handlers.rating_handlers as rh
from controller.handlers.rating_handlers import _build_fork_rating_user_msg

_MAJOR = [{"id": "b1", "mechanic": "occasion", "what": "under the formality floor for this", "severity": "major"}]
_MINOR = [{"id": "b1", "mechanic": "color", "what": "the belt clashes with the palette", "severity": "minor"}]
_FIX = [{"rank": 1, "fix": "swap to a brown leather belt"}]


def _verdict(
    disposition,
    breaks,
    fixes,
    *,
    judgment="clean lines, right for the setting",
    strength="the tailored jacket",
    enhancement=None,
    with_score=True,
    occasion=None,
):
    inner = {"judgment": judgment}
    if with_score:
        inner["execution_score"] = 8  # present pre-R3; the amended narrator must IGNORE it
    fb = {"fixes": fixes}
    if enhancement:
        fb["enhancement"] = enhancement
    return {
        "derived": {"disposition": disposition},
        # subject.occasion is stamped by the prewarm; the F2 guard matches it to the turn's occasion.
        "subject": {"occasion": occasion},
        "verdict_block": {"verdict": inner, "whats_carrying_it": strength, "breaks": breaks},
        "fit_block": fb,
    }


_NO_NUMBER_MARKERS = ("out of 10", "/10", "score to deliver", "internal score")


def _asserts_no_number(msg: str):
    low = msg.lower()
    for m in _NO_NUMBER_MARKERS:
        assert m not in low, f"spoken number leaked into the fork message: {m!r}"
    assert "NEVER speak a numeric score" in msg


def test_almost_voices_level_in_words_and_handed_fix():
    """AUTHORITY SWAP + LEVEL-NOT-NUMBER: 'almost' -> the level as a JUDGEMENT + the handed fix, no score.

    The level used to be the literal word "CLOSE", and this test asserted it. 0e3f775f (#566) removed
    it deliberately and measured why: "Almost there" opened 7 of 32 spoken lines on the voice matrix,
    the most common opener in the run and a direct violation of voice spec 1C.1. A short stock phrase
    at the front of the instruction is the easiest thing in the block to copy, so the level is now
    stated as a judgement to CONVEY rather than a phrase to open with. That commit changed the source
    and not this assertion, which is why it has been red on main since 2026-08-12.
    """
    msg = _build_fork_rating_user_msg(
        _verdict("almost", _MAJOR, _FIX, occasion="date night"), "how's this look", "date night", False, True
    )
    assert "it works and ONE thing needs fixing" in msg  # the level as a judgement, not a number
    # ...and the anti-catchphrase rule that replaced the stock phrase. Asserted because it IS the
    # behaviour change: without it the level reverts to something openable verbatim.
    assert "do NOT open with a stock phrase like 'almost there'" in msg
    assert "CLOSE —" not in msg, "the stock opener is back; 1C.1 regression"
    assert "swap to a brown leather belt" in msg  # the handed fix
    # (d) board #478 Q2: the fixes stay the reasoner's — coaching may not invent one or stack two —
    # but "do not pick a different one" is GONE by ruling: choosing a lower-ranked fix when the user's
    # words point at it is coaching's call now. Substance is owned; selection is delegated.
    assert "ALREADY CHOSEN" in msg and "do not invent a different one" in msg
    assert "do not pick a different one" not in msg
    # ...and the handed fix is the DEFAULT, not the instruction. Phrased as the fix to voice, this
    # line sits above the read and outranks it: the behaviour sim caught her voicing the hem fix at
    # "am I gonna be warm enough", ignoring the layering read that answered the question.
    assert "If his question does not point somewhere else in the read" in msg
    assert "do NOT ask a qualifying question" in msg  # occasion_known committed read
    _asserts_no_number(msg)


def test_yes_clean_agrees_and_leads_with_carrying_it():
    """'yes' clean -> lead with what's carrying it, agreement, never a fabricated fix."""
    msg = _build_fork_rating_user_msg(
        _verdict("yes", [], [], enhancement="a watch would sharpen it"), "how's this", "casual", False, False
    )
    assert "THIS WORKS" in msg
    assert "the tailored jacket" in msg  # whats_carrying_it, led with
    assert "Agreement is the correct answer" in msg
    assert "a watch would sharpen it" in msg  # optional light touch
    assert "ALREADY CHOSEN" not in msg  # no handed-fix directive on a clean read
    _asserts_no_number(msg)


def test_yes_with_minor_break_names_it_without_withholding():
    """Board #402 §2: a minor break stays 'yes' — she may name the small thing WITHOUT withholding
    approval, so the fix is offered as optional, not as the point."""
    msg = _build_fork_rating_user_msg(_verdict("yes", _MINOR, _FIX), "x", "y", False, False)
    assert "THIS WORKS" in msg
    assert "WITHOUT withholding approval" in msg
    assert "swap to a brown leather belt" in msg  # the minor thing, offered optionally
    _asserts_no_number(msg)


def test_no_voices_direct_level_and_fix():
    """'no' (floor fails) -> the direct level + the handed fix. Only the floor produces 'no'."""
    msg = _build_fork_rating_user_msg(_verdict("no", _MAJOR, _FIX), "x", "y", False, False)
    assert "NOT RIGHT" in msg and "occasion floor fails" in msg
    assert "swap to a brown leather belt" in msg
    _asserts_no_number(msg)


def test_reaction_question_instructed_on_every_path():
    """Board #438 (Marcus ruling): the fork changes ONLY the brain and coaches like PROD — which ends
    a rating turn with one short reaction question about the outfit. The earlier #415 §2 no-question /
    agree-and-STOP behaviour was a coaching-behaviour change, not a move-to-brain, and is reverted. The
    question is instructed on every disposition path now."""
    cases = {"yes": ([], []), "almost": (_MAJOR, _FIX), "no": (_MAJOR, _FIX)}
    for disp, (breaks, fixes) in cases.items():
        msg = _build_fork_rating_user_msg(_verdict(disp, breaks, fixes), "x", "y", False, False)
        assert "reaction question" in msg.lower()  # prod-parity question restored


def test_register_bleed_rule_present():
    msg = _build_fork_rating_user_msg(_verdict("almost", _MAJOR, _FIX), "x", "y", False, False)
    assert "Do NOT parrot its wording" in msg
    assert "clinical or schema vocabulary" in msg
    assert "formality_alignment" in msg
    assert "the way Eura would to a friend" in msg


def test_malformed_verdict_falls_back_via_none():
    """None => caller keeps the prod (score_result) user_msg. The fork never degrades below prod."""
    assert _build_fork_rating_user_msg(None, "x", "y", False, False) is None
    assert _build_fork_rating_user_msg({}, "x", "y", False, False) is None  # no disposition
    assert _build_fork_rating_user_msg({"derived": {"disposition": "maybe"}}, "x", "y", False, False) is None
    # an 'almost'/'no' with no voiceable fix -> None, not a broken line
    assert _build_fork_rating_user_msg(_verdict("almost", _MAJOR, []), "x", "y", False, False) is None


def test_yes_with_nothing_renderable_falls_back_rather_than_inventing():
    """(d): a 'yes' whose verdict_block and fit_block are both empty passes every guard above, and the
    pre-(d) message would have told her to lead with what's carrying it while naming nothing — an
    invitation to invent a strength. An empty advisor block is now itself the fallback signal."""
    assert (
        _build_fork_rating_user_msg({"derived": {"disposition": "yes"}, "subject": {}}, "x", "y", False, False) is None
    )
    # ... and the same verdict WITH something to voice still engages.
    assert _build_fork_rating_user_msg(_verdict("yes", [], []), "x", "y", False, False) is not None


def test_engages_after_r3_without_execution_score():
    """THE load-bearing test (board #405 §3): a WELL-FORMED verdict with NO execution_score (as R3
    will leave it) must STILL engage the fork — the narrator reads the disposition, not the score, so
    schema drift does NOT trigger the graceful fallback. Only a genuinely malformed verdict (no
    disposition) falls back. This is the difference between the fork working and silently not existing."""
    v = _verdict("almost", _MAJOR, _FIX, with_score=False)  # no execution_score, as post-R3
    assert _build_fork_rating_user_msg(v, "x", "y", False, False) is not None  # engages
    # contrast: remove the disposition -> malformed -> falls back (correct)
    v2 = _verdict("almost", _MAJOR, _FIX)
    del v2["derived"]
    assert _build_fork_rating_user_msg(v2, "x", "y", False, False) is None


def test_narrator_gates_on_verdict_present_and_has_no_score_path():
    """Board #711: the narrator is no longer ADDITIVE over a prod message - the score-built user_msg
    is deleted, so a turn with no voiceable verdict returns the honest failure line instead of
    falling back to a score-derived read."""
    src = inspect.getsource(rh.RatingHandlersMixin._narrate_rating_coaching)
    assert "verdict_present(coaching_ctx)" in src
    assert "_build_fork_rating_user_msg(" in src
    assert "if not _fork_msg:" in src
    assert "score_result.get(" not in src, "the score-derived message must be gone"
