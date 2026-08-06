"""THE GARMENT MOVE AND THE OCCASION MOVE ARRIVE AS PEERS (board #628 pattern 1 -> #654 ruling 3).

Pure, no LLM/DB/network — _build_fork_rating_user_msg is a module-level pure function.

THE DEFECT. `if occasion_driven and bridge and not handed_fix` promoted the situation BRIDGE only
when no garment fix existed, so whenever the reasoner produced a fix the occasion move could never be
the thing voiced. Both still reached coaching — the fix as an IMPERATIVE above the read block, the
bridge as a BULLET inside a section — so they were never ranked against each other, because they were
never on the same list. One of them wore an instruction.

MEASURED, 48 rows, both taste profiles: on kango_fit + a corporate office the blazer bridge reached
the spoken line in 0 OF 6 RUNS, deterministic on disposition. He asks "is this ok for work"; at
`almost` he hears a trouser-hem note, at `no` a verdict with no path forward.

WHAT THESE TESTS PIN, and the third is the one that would silently undo the fix:
  1. Both moves reach the message as peers when both exist.
  2. The single-move case still reads exactly as it did — this is a deletion, and a deletion that
     changes the common path is a rewrite.
  3. THE ENGAGEMENT GUARDS STILL KEY ON THE OLD INPUT. `handed_fix` continues to drive the
     fall-back-to-prod guards; only the RENDERING changed. If a future edit routes the guards through
     candidate_moves instead, the fork's engagement rate moves as a side effect of a rendering change
     and nothing about the output looks wrong.
"""

from __future__ import annotations

from controller.handlers.rating_handlers import _build_fork_rating_user_msg

_OCCASION = "a corporate office"
_SAID = "is this ok for work"

_HEM_FIX = [{"rank": 1, "fix": "have the trousers hemmed to a clean break", "taste_direction": "street"}]
_TWO_FIXES = [*_HEM_FIX, {"rank": 2, "fix": "swap the loafers for something with a harder toe"}]
_BRIDGE = {
    "occasion_fit": "borderline",
    "bridge": "swap the outerwear for a tailored blazer",
    "what_clashes": "more fashion-forward than corporate office attire",
}


def _verdict(disposition="almost", fixes=None, situation=None, occasion=_OCCASION):
    v = {
        "derived": {"disposition": disposition},
        "subject": {"occasion": occasion},
        "verdict_block": {
            "verdict": {"judgment": "clean lines"},
            "whats_carrying_it": "the leather outer layer",
            "breaks": [{"id": "b1", "mechanic": "fit", "what": "hems pool over the shoes", "severity": "minor"}],
            "mechanics": {"fit": {"assessment": "hems pool", "status": "minor"}},
        },
        "fit_block": {"fixes": fixes if fixes is not None else [], "register": "steer"},
    }
    if situation is not None:
        v["situation_block"] = situation
    return v


def _msg(**kw):
    return _build_fork_rating_user_msg(_verdict(**kw), _SAID, _OCCASION, False, True)


def test_both_moves_reach_the_message_when_both_exist():
    """THE FIX. This is the kango + corporate configuration: a garment fix AND an occasion bridge."""
    msg = _msg(fixes=_HEM_FIX, situation=_BRIDGE)
    assert "have the trousers hemmed" in msg
    assert "swap the outerwear for a tailored blazer" in msg
    assert "the garment move:" in msg
    assert "the occasion move" in msg


def test_neither_move_is_presented_as_outranking_the_other():
    """They are peers. The old wording named ONE as 'the one to voice', which is what made the
    garment fix win 6 of 6 — coaching obeyed the imperative because it was an imperative."""
    msg = _msg(fixes=_HEM_FIX, situation=_BRIDGE)
    assert "the one to voice is the top-ranked" not in msg
    assert "They are peers, not a ranking" in msg
    assert "VOICE EXACTLY ONE" in msg


def test_the_choice_is_pointed_at_his_question_not_at_a_default():
    """#478 Q2: coaching owns WHICH item leads, given the user's words. The list says so explicitly
    rather than leaving coaching to infer it from the absence of an instruction."""
    msg = _msg(fixes=_HEM_FIX, situation=_BRIDGE)
    assert "choose the one that answers what he actually asked" in msg
    assert "WHERE HE IS GOING" in msg


def test_single_move_case_is_unchanged():
    """A deletion that changes the common path is a rewrite. With only a garment fix and no bridge,
    the message must read exactly as it did before Round 3."""
    msg = _msg(fixes=_HEM_FIX, situation={"occasion_fit": "on", "bridge": "", "what_clashes": ""})
    assert "the one to voice is the top-ranked: have the trousers hemmed" in msg
    assert "the garment move:" not in msg
    assert "They are peers" not in msg


def test_bridge_only_case_is_unchanged():
    """No garment fix: the bridge is promoted into handed_fix exactly as before, and is NOT also
    listed as a second peer — that would hand coaching the same move twice."""
    msg = _msg(fixes=[], situation=_BRIDGE)
    assert "the one to voice is the top-ranked: swap the outerwear for a tailored blazer" in msg
    assert msg.count("swap the outerwear for a tailored blazer") == 2  # the fix line + the read block
    assert "They are peers" not in msg


def test_two_garment_fixes_and_a_bridge_all_list():
    """The reasoner ranks its fixes across breaks; the renderer caps at two, as the advisor block does."""
    msg = _msg(fixes=_TWO_FIXES, situation=_BRIDGE)
    assert "have the trousers hemmed" in msg
    assert "swap the loafers" in msg
    assert "swap the outerwear for a tailored blazer" in msg


def test_engagement_guards_still_key_on_the_old_input():
    """THE ONE THAT MATTERS MOST. Rendering changed; the guards did not. An almost with no fix and no
    occasion signal must still fall back to prod, and a malformed verdict must still return None —
    otherwise a rendering change silently moves how often the fork engages at all."""
    assert _msg(fixes=[], situation={"occasion_fit": "on", "bridge": "", "what_clashes": ""}) is None
    assert _build_fork_rating_user_msg(None, _SAID, _OCCASION, False, True) is None
    assert _build_fork_rating_user_msg({"derived": {"disposition": "maybe"}}, _SAID, _OCCASION, False, True) is None
    # occasion-driven with a blank bridge AND blank clashes is malformed -> prod fallback (F5)
    assert _msg(fixes=[], situation={"occasion_fit": "off", "bridge": "", "what_clashes": ""}) is None


def test_a_yes_disposition_is_untouched():
    """Round 3 is scoped to the almost/no branch. A `yes` turn never had this pre-selection and must
    not acquire a move list."""
    msg = _msg(disposition="yes", fixes=_HEM_FIX, situation={"occasion_fit": "on", "bridge": "", "what_clashes": ""})
    assert msg is not None
    assert "the garment move:" not in msg
    assert "LEAD with what's carrying it" in msg
