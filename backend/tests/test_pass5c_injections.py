"""Unit tests for Pass 5C — accessory-finish (5C.1) and camera-invite (5C.2)
per-turn injections in eura_persona.get_system_prompt(), and the premature-closure
gate (5C.3) in response_rewriter.defuse_premature_closure().

No LLM / no DB — pure prompt assembly + pure string rewrite. Pins the gates,
injection ordering, depth cap, removal of the old 1B.1/1C.2 tails, and the
closure-regex anchoring (so "looks good" can't be defused but "you're good" is).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from controller import eura_persona as ep
from controller.coaching_keywords import (
    count_vague_garment_mentions,
    extract_temperature_f,
    has_accessory_term,
    has_camera_invite,
    has_full_outfit,
    has_pushback_pattern,
    has_suggestion_language,
    has_vague_camera_suggest,
    has_warmth_accessory_term,
)
from controller.response_rewriter import defuse_premature_closure, scrub_phrase_tics
from prompts.eura_coaching_system import _PROMPT_SECTIONS


def _ctx(
    turns=3,
    accessories=False,
    warmth_accessory=False,
    outfit=True,
    camera=False,
    count=2,
    anchor="classic clean tailored",
    weather=None,
    occasion=None,
):
    """Seed a coaching_context with `turns` Eura lines. The last line carries the
    outfit (or, if outfit=False, a vague non-outfit line); accessories=True adds a
    watch (style accessory) and warmth_accessory=True adds a scarf so the 5C.1 gate
    suppresses (Pass 21 — warmth gates the cold/blend tiers)."""
    eura = [
        "Eura: what is the occasion?",
        "Eura: nice, what do you have?",
        "Eura: chinos and an oxford with boots, clean.",
    ]
    if accessories:
        eura[-1] = "Eura: chinos, an oxford, boots, and a watch on the wrist."
    if warmth_accessory:
        eura[-1] = "Eura: chinos, an oxford, boots, and a wool scarf."
    if not outfit:
        eura[-1] = "Eura: what kind of vibe are you going for?"
    eura = eura[:turns]
    recent = "\n".join(f"User: msg{i}\n{line}" for i, line in enumerate(eura))
    return {
        "camera_active": camera,
        "session_turn_count": count,
        "recent_conversation": recent,
        "transcript": "ok cool",
        "taste_identity": {"confidence": 0.85, "synthesized_anchor": anchor},
        "_primary_intent": "fashion_question",
        "_prior_substantive_turn": True,
        "weather": weather,
        "occasion": occasion,
    }


def _prompt(**kw):
    return ep.get_system_prompt("fashion_question", modality="voice", coaching_context=_ctx(**kw))


# --------------------------------------------------------------------------- #
# Shared keyword scanners
# --------------------------------------------------------------------------- #
def test_keyword_scanners():
    assert has_accessory_term("throw a watch on") and not has_accessory_term("navy chinos and a tee")
    assert has_full_outfit("oxford shirt, chinos, loafers")
    assert not has_full_outfit("oxford shirt and chinos")  # no shoe
    assert has_camera_invite("want to show me how it is sitting?")
    assert not has_camera_invite("that looks clean on you")
    # Pass 21 — warmth scanner: warmth accessories match, style accessories don't.
    assert has_warmth_accessory_term("grab a wool scarf") and has_warmth_accessory_term("leather gloves")
    assert not has_warmth_accessory_term("a leather watch") and not has_warmth_accessory_term("silk tie")


def test_detect_lane():
    assert ep._detect_lane("streetwear, loud graphic") == "streetwear"
    assert ep._detect_lane("classic / clean tailored") == "classic"
    assert ep._detect_lane("rugged workwear heavyweight") == "workwear"
    assert ep._detect_lane("") is None and ep._detect_lane(None) is None


# --------------------------------------------------------------------------- #
# 5C.1 / 5C.2 injection gates + ordering + tail removal
# --------------------------------------------------------------------------- #
def test_base_case_accessory_first_camera_gated_and_old_tails_gone():
    # Pass 9.1 — with accessories not yet addressed, the accessory beat fires and
    # the camera offer is GATED (depends on has_accessory_term). The two beats are
    # mutually exclusive in a single turn → no shoes-before-accessories camera offer.
    p = _prompt()
    assert "ACCESSORY BEAT" in p  # 5C.1 fires
    assert "CAMERA OFFER" not in p  # 5C.2 gated until accessories addressed
    assert p.find("ACCESSORY BEAT") < p.find("User said:")
    # The removed 1B.1 / 1C.2 always-on tails must not reappear.
    assert "DON'T CLOSE AT TOP/BOTTOM/SHOES" not in p
    assert "CAMERA INVITE — OFFER A LOOK" not in p


def test_camera_unlocks_once_accessories_addressed():
    # Pass 9.1 — once accessories are in the transcript (Eura asked, or user
    # mentioned them), the accessory beat suppresses and the camera offer fires.
    # This is the sequencing handoff: shoes → accessories → camera.
    p = _prompt(accessories=True)
    assert "ACCESSORY BEAT" not in p  # accessories covered → beat suppresses
    assert "CAMERA OFFER" in p  # camera now unlocked
    assert p.find("CAMERA OFFER") < p.find("User said:")


def test_accessory_copy_is_lane_matched(monkeypatch):
    """Pass 11.2's lane-unique fallback token, asserted with CD1 explicitly OFF.

    CD1 REMOVES THE CLAUSE THIS TEST PINS, and that is the fix, not a regression: "fall back to a
    watch or minimal jewelry" IS the generic completion move board #197 asked to condition away,
    and `test_cd1_accessory_earned.py::test_the_fallback_to_a_watch_is_gone` asserts its absence.
    CD1 went default-ON on 2026-09-04, so this needs the control arm named explicitly.

    What it still guards is Pass 11.2's actual claim -- that the correct LANE string is selected.
    `test_the_occasion_led_half_survives` guards the same thing on the CD1 arm, where the
    occasion-led half of every lane is kept verbatim.
    """
    monkeypatch.setenv("EURA_CD1_ACCESSORY_EARNED", "0")
    assert "a watch or minimal jewelry" in _prompt(anchor="classic clean")  # classic
    assert "a chain or rings" in _prompt(anchor="streetwear loud graphic")  # streetwear
    assert "a watch or chain for the evening" in _prompt(anchor="")  # no lane → default


_NON_JEWELRY = ("sunglasses", "bag", "tote", "crossbody", "cap", "beanie", "scarf", "gloves", "belt")
_JEWELRY = ("chain", "ring", "watch", "bracelet")


def test_accessory_beat_leads_with_non_jewelry_before_jewelry():
    # Pass 11.2 position-bias fix (board #7): every lane's accessory beat must lead
    # with an occasion-appropriate non-jewelry option and demote jewelry to a
    # fallback. A revert to jewelry-first passes test_accessory_copy_is_lane_matched
    # but must fail here.
    for lane, copy in ep._ACCESSORY_CHECK_5C1.items():
        assert "Read the occasion in SESSION CONTEXT" in copy, lane
        low = copy.lower()
        first_non_jewelry = min((low.index(t) for t in _NON_JEWELRY if t in low), default=None)
        first_jewelry = min((low.index(t) for t in _JEWELRY if t in low), default=None)
        assert first_non_jewelry is not None, f"{lane}: no non-jewelry option offered"
        assert first_jewelry is None or first_non_jewelry < first_jewelry, (
            f"{lane}: jewelry leads non-jewelry — position-bias regression"
        )


# --------------------------------------------------------------------------- #
# Pass 17.1 — context-aware 5C.1 tiers (cold / formal / blend / lane default)
# --------------------------------------------------------------------------- #
def test_5c1_cold_tier_leads_with_warmth():
    p = _prompt(weather="42°F, clear")
    assert "ACCESSORY BEAT" in p and "untouched, and it's cold out" in p
    assert "Lead with warmth — scarf, gloves, or a beanie" in p
    assert "Read the occasion in SESSION CONTEXT" not in p  # not the lane default
    # Pass 17.3 tightening: cold tier drops the watch clause (model latched onto it).
    assert "watch" not in ep._ACCESSORY_CHECK_5C1_COLD


def test_5c1_formal_tier_leads_with_occasion_accessories():
    p = _prompt(occasion="wedding")
    assert "ACCESSORY BEAT" in p and "untouched, and this is a dressed-up" in p
    assert "belt matched to the shoes" in p and "pocket square" in p
    assert "Read the occasion in SESSION CONTEXT" not in p
    # "date night" is a formal token too (Pass 17.2 review add).
    assert "untouched, and this is a dressed-up" in _prompt(occasion="date night plans")


def test_5c1_blend_tier_when_cold_and_formal():
    p = _prompt(weather="40°F", occasion="client dinner")
    assert "ACCESSORY BEAT" in p and "it's cold and the occasion's" in p
    assert "a scarf or gloves" in p and "finishing piece for the occasion" in p
    # Pass 17.3 tightening: formal finish stays vague — no named jewelry in the blend.
    assert "watch" not in ep._ACCESSORY_CHECK_5C1_COLD_FORMAL


def test_5c1_casual_falls_through_to_lane_default():
    # Warm + no occasion → neither cold nor formal tier; lane-matched default fires.
    p = _prompt(weather="72°F, sunny")
    assert "Read the occasion in SESSION CONTEXT" in p
    # Anchor on the injection-unique sentence stems (bare "it's cold out" / "dressed-up"
    # also appear in the always-on prompt body, so match the full beat opener).
    assert "untouched, and it's cold out" not in p
    assert "untouched, and this is a dressed-up" not in p


def test_5c1_gloves_gated_below_50f():
    # Pass 17.2 — gloves only in the cold tier (below 50°F), never warmer. Use a
    # glove-free lane (anchor="" → _default) for the warm cases so the assertion
    # isolates the tier — the classic lane default already mentions gloves.
    assert "gloves" in _prompt(weather="42°F", anchor="")  # cold → gloves offered
    assert "gloves" not in _prompt(weather="55°F", anchor="")  # not cold → no gloves
    assert "gloves" not in _prompt(weather="70°F", anchor="")
    # Cold + formal blend also carries gloves.
    assert "gloves" in _prompt(weather="40°F", occasion="wedding", anchor="")


def test_5c1_selector_helper_branches():
    cold = ep._ACCESSORY_CHECK_5C1_COLD
    formal = ep._ACCESSORY_CHECK_5C1_FORMAL
    blend = ep._ACCESSORY_CHECK_5C1_COLD_FORMAL
    default = ep._ACCESSORY_CHECK_5C1["_default"]
    assert ep._accessory_check_5c1("classic", "42°F", "wedding") == blend
    assert ep._accessory_check_5c1("classic", "42°F", None) == cold
    assert ep._accessory_check_5c1("classic", "72°F", "wedding") == formal
    assert ep._accessory_check_5c1("classic", "72°F", "grocery run") == ep._ACCESSORY_CHECK_5C1["classic"]
    assert ep._accessory_check_5c1(None, None, None) == default
    # 50°F is the boundary — below 50 only, so exactly 50 is NOT cold.
    assert ep._accessory_check_5c1("classic", "50°F", None) == ep._ACCESSORY_CHECK_5C1["classic"]
    assert ep._accessory_check_5c1("classic", "49°F", None) == cold


def test_5c1_logs_inputs_and_selected_tier(caplog):
    # Pass 17.2 diagnostic (board id=2): the [ACCESSORY_5C1] log is the tool that
    # resolved the harness "default every time" bug. Pin its format so a silent
    # regression (removed log, wrong tier label, broken format string) is caught.
    import logging

    with caplog.at_level(logging.INFO, logger="controller.eura_persona"):
        ep._accessory_check_5c1("classic", "42°F, cold and clear", "drinks at a dive bar")
    recs = [r for r in caplog.records if "[ACCESSORY_5C1]" in r.getMessage()]
    assert len(recs) == 1
    msg = recs[0].getMessage()
    assert "tier=cold" in msg and "temp=42" in msg and "cold=True" in msg and "formal=False" in msg
    assert "42°F, cold and clear" in msg and "dive bar" in msg  # inputs echoed for diagnosis


def test_always_on_accessory_line_leads_with_non_jewelry():
    # Pass 11.2 follow-up (board #9): the always-on "ACCESSORIES ARE THE FASTEST
    # ELEVATION" line feeds organic asks (before the 3-turn gate fires). Non-jewelry
    # must lead there too, else organic asks default to jewelry.
    from prompts.eura_coaching_system import EURA_COACHING_PROMPT as p

    start = p.index("ACCESSORIES ARE THE FASTEST ELEVATION")
    line = p[start : start + 220]
    assert line.index("sunglasses") < line.index("watch"), "always-on line leads with jewelry"


def test_depth_cap_stops_injection_at_six_turns():
    p = _prompt(count=6)
    assert "ACCESSORY BEAT" not in p and "CAMERA OFFER" not in p


def test_accessory_gate_suppressed_when_already_covered():
    assert "ACCESSORY BEAT" not in _prompt(accessories=True)


# --------------------------------------------------------------------------- #
# Pass 21 — cold/blend tiers gate on WARMTH coverage, not all accessories
# --------------------------------------------------------------------------- #
def test_5c1_cold_still_fires_when_only_style_accessory_mentioned():
    # 38°F + a watch (style accessory) raised, but no warmth piece → the cold tier
    # must STILL ask about scarf/gloves (the bug Pass 21 fixes).
    p = _prompt(accessories=True, weather="38°F, clear")
    assert "ACCESSORY BEAT" in p


def test_5c1_cold_suppressed_when_warmth_accessory_mentioned():
    # 38°F + a scarf raised → warmth is covered, so the cold tier suppresses.
    assert "ACCESSORY BEAT" not in _prompt(warmth_accessory=True, weather="38°F, clear")


def test_5c1_camera_offer_stays_mutually_exclusive_in_cold():
    # 38°F + watch (style) → cold 5C.1 fires; the 5C.2 camera offer must be skipped
    # this turn (the `not _fire_5c1` guard preserves single-turn mutual exclusion).
    p = _prompt(accessories=True, weather="38°F, clear")
    assert "ACCESSORY BEAT" in p and "CAMERA OFFER" not in p


def test_5c1_blend_still_fires_when_only_style_accessory_mentioned():
    # cold + formal + a watch (style) but no warmth piece → the blend tier gates on
    # warmth too, so the beat must STILL fire (parity with the cold tier).
    p = _prompt(accessories=True, weather="40°F", occasion="client dinner")
    assert "ACCESSORY BEAT" in p and "it's cold and the occasion's" in p


def test_5c1_formal_tier_still_gates_on_general_accessory():
    # NON-cold formal + a watch (style) → formal tier is UNCHANGED by Pass 21: it
    # still suppresses on the general check. Pins that formal did not flip to warmth.
    assert "ACCESSORY BEAT" not in _prompt(accessories=True, occasion="wedding")
    # ...and with no accessory raised, the formal beat still fires.
    assert "ACCESSORY BEAT" in _prompt(occasion="wedding")


def test_camera_gate_suppressed_when_camera_active():
    assert "CAMERA OFFER" not in _prompt(camera=True)


def test_accessory_gate_needs_three_eura_turns():
    assert "ACCESSORY BEAT" not in _prompt(turns=2)


def test_camera_gate_needs_full_outfit():
    # turns=2 → last line is the outfit line is dropped; only 2 Eura turns, no full outfit yet.
    assert "CAMERA OFFER" not in _prompt(turns=2, outfit=False)


# --------------------------------------------------------------------------- #
# Pass 12.1 — vague-description camera shortcut (scanners + injection gate)
# --------------------------------------------------------------------------- #
def test_vague_scanner_counts_and_threshold():
    assert count_vague_garment_mentions("I have a blue sweater\nblack pants today") == 2
    assert count_vague_garment_mentions("charcoal merino crewneck and slim olive chinos") == 0
    assert count_vague_garment_mentions("just a blue sweater") == 1
    assert count_vague_garment_mentions("") == 0


def test_vague_camera_suggest_detector_is_scoped():
    # 12.1 piece-invite matches; 5C.2 fit-invite copy must NOT match it (independence).
    assert has_vague_camera_suggest("Want to show me what you've got on? Easier than describing it.")
    assert not has_vague_camera_suggest("want to show me how it's sitting?")


def test_narrowed_camera_invite_keeps_5c2_drops_piece_invite():
    # Pass 12.1 narrowed has_camera_invite to 5C.2 fit-invite phrasing only:
    # the "it is" spelling still matches (pin), the 12.1 piece-invite no longer does
    # (so a 12.1 offer can't trip 5C.2's suppressor → beats stay independent).
    assert has_camera_invite("want to show me how it is sitting?")
    assert has_camera_invite("how it's sitting")
    assert not has_camera_invite("show me what you've got on")


def _vague_ctx(turn_count=1, camera=False, eura_offered=False, specific=False, transcript="ok cool"):
    """coaching_context whose USER turns carry vague garment descriptions. Eura turns
    are neutral unless eura_offered (then Eura already gave the 12.1 piece-invite)."""
    user_lines = (
        ["charcoal merino crewneck", "slim olive chinos", "suede chelsea boots"]
        if specific
        else ["blue sweater", "black pants", "brown shoes"]
    )
    eura_line = (
        "Eura: show me what you've got on? easier than describing it" if eura_offered else "Eura: nice, tell me more"
    )
    recent = "\n".join(f"User: {u}\n{eura_line}" for u in user_lines)
    return {
        "camera_active": camera,
        "session_turn_count": turn_count,
        "recent_conversation": recent,
        "transcript": transcript,
        "taste_identity": {"confidence": 0.85, "synthesized_anchor": "classic clean tailored"},
        "_primary_intent": "fashion_question",
        "_prior_substantive_turn": True,
    }


def _vprompt(**kw):
    return ep.get_system_prompt("fashion_question", modality="voice", coaching_context=_vague_ctx(**kw))


def test_12_1_fires_on_two_plus_vague_descriptions():
    assert "CAMERA SHORTCUT" in _vprompt()


def test_12_1_counts_current_turn_transcript():
    # The 2nd vague mention lands on THIS turn (transcript), with one prior in
    # history → must still fire (transcript is not yet in conversation_history).
    ctx = {
        "camera_active": False,
        "session_turn_count": 1,
        "recent_conversation": "User: blue sweater\nEura: nice, tell me more",
        "transcript": "and some black pants",
        "taste_identity": {"confidence": 0.85, "synthesized_anchor": "classic clean tailored"},
        "_primary_intent": "fashion_question",
        "_prior_substantive_turn": True,
    }
    assert "CAMERA SHORTCUT" in ep.get_system_prompt("fashion_question", modality="voice", coaching_context=ctx)


def test_12_1_suppressed_on_first_turn():
    # session_turn_count == 0 → user's first message; don't fire even if 2+ vague.
    assert "CAMERA SHORTCUT" not in _vprompt(turn_count=0)


def test_12_1_suppressed_when_camera_active():
    assert "CAMERA SHORTCUT" not in _vprompt(camera=True)


def test_12_1_suppressed_when_already_offered():
    assert "CAMERA SHORTCUT" not in _vprompt(eura_offered=True)


def test_12_1_not_fired_on_specific_descriptions():
    assert "CAMERA SHORTCUT" not in _vprompt(specific=True)


def test_12_1_mutually_exclusive_with_5c_beats():
    # 3 vague user turns + 3 neutral Eura turns, no accessories → the 5C.1 accessory
    # beat WOULD be eligible (>=3 Eura turns, no accessory), but 12.1 fires first and
    # skips the 5C block this turn.
    p = _vprompt()
    assert "CAMERA SHORTCUT" in p
    assert "ACCESSORY BEAT" not in p and "CAMERA OFFER" not in p


def test_12_1_does_not_block_later_5c2():
    # Independence: a prior 12.1 piece-invite in Eura's transcript must not satisfy
    # the 5C.2 suppressor. Drive a full outfit + accessories addressed with the 12.1
    # line present in history → 5C.2 still fires.
    recent = (
        "User: blue sweater\nEura: show me what you've got on? easier than describing it\n"
        "User: ok i turned it off\nEura: chinos, an oxford, boots, and a watch on the wrist."
    )
    ctx = {
        "camera_active": False,
        "session_turn_count": 2,
        "recent_conversation": recent,
        "transcript": "ok cool",
        "taste_identity": {"confidence": 0.85, "synthesized_anchor": "classic clean tailored"},
        "_primary_intent": "fashion_question",
        "_prior_substantive_turn": True,
    }
    p = ep.get_system_prompt("fashion_question", modality="voice", coaching_context=ctx)
    assert "CAMERA OFFER" in p  # 5C.2 not blocked by the earlier 12.1 offer


def test_12_1_respects_depth_cap_boundary():
    # 12.1 lives inside the shared `session_turn_count < _INJECT_DEPTH_CAP` block.
    # Just under the cap it can fire; at the cap the whole injection block is skipped.
    assert "CAMERA SHORTCUT" in _vprompt(turn_count=ep._INJECT_DEPTH_CAP - 1)
    assert "CAMERA SHORTCUT" not in _vprompt(turn_count=ep._INJECT_DEPTH_CAP)


def test_12_1_counts_repeated_same_item():
    # Documented behavior: the scan counts garment MENTIONS, not distinct items, so
    # the same vague item repeated across turns accumulates. Acceptable (12.1 fires
    # once, and a repeatedly-undescribed item still warrants the offer) — pin it so a
    # future dedup change is a conscious decision, not an accident.
    assert count_vague_garment_mentions("I have a blue sweater. yeah the blue sweater") == 2


def test_vague_proximity_window():
    # A specificity term within ~5 words disqualifies the mention; far enough away it
    # doesn't bleed. "slim" right on "jeans" → specific (0). A specificity word far
    # from the only garment → still vague (1).
    assert count_vague_garment_mentions("slim jeans") == 0
    far = "merino is a great fabric in general but anyway i grabbed a blue sweater"
    assert count_vague_garment_mentions(far) == 1


def test_user_turns_requires_exact_prefix():
    # The gate scans _user_turns(recent); it keys strictly on the "User:" prefix.
    # If production ever changed the casing/label, _user_turns would return [] and the
    # gate would silently never fire — pin the contract.
    assert ep._user_turns(None) == [] and ep._user_turns("") == []
    parsed = ep._user_turns("user: lower\nUser: real one\nEura: hi there\nno prefix here")
    assert parsed == ["real one"]  # lowercase + non-prefixed + Eura lines all dropped


# --------------------------------------------------------------------------- #
# 5C.3 — premature-closure rewriter
# --------------------------------------------------------------------------- #
def test_closure_defused_when_outfit_unfinished():
    out = defuse_premature_closure("Top, bottom, boots. You're set.", [])
    assert "that's the base" in out.lower() and "you're set" not in out.lower()


def test_closure_regex_anchoring():
    # bare "good" must NOT trip; "you're good" must.
    assert defuse_premature_closure("That looks good on you.", []) == "That looks good on you."
    assert defuse_premature_closure("The layering is good.", []) == "The layering is good."
    assert "that's the base" in defuse_premature_closure("You're good.", []).lower()


def test_closure_left_alone_when_accessory_present():
    assert defuse_premature_closure("Throw the watch on, you're set.", []) == "Throw the watch on, you're set."


def test_closure_left_alone_when_camera_active_or_offered():
    assert defuse_premature_closure("You're set.", [], camera_active=True) == "You're set."
    assert defuse_premature_closure("You're set.", ["want to show me how it's sitting?"]) == "You're set."


def test_closure_rewriter_never_raises_on_bad_input():
    assert defuse_premature_closure(None, None) is None
    assert defuse_premature_closure("", []) == ""


def test_closure_locked_in_patterns():
    # "locked in" / "lock it in" are the same premature-close family.
    assert "that's the base" in defuse_premature_closure("Top, bottom, boots. You're locked in.", []).lower()
    assert "that's the base" in defuse_premature_closure("Bet, lock it in.", []).lower()
    # verb sense with an object is left alone (not a close)
    assert defuse_premature_closure("I locked in the loafers.", []) == "I locked in the loafers."


def test_closure_casing_after_period():
    # the swap that opens a new sentence is capitalized, not "…boots. that's the base."
    out = defuse_premature_closure("Top, bottom, boots. You're set.", [])
    assert "boots. That's the base" in out


def test_closure_cuts_send_off_farewells():
    # Pass 7 closure-attractor fix — send-offs are CUT, not swapped. These are the
    # exact strings from the Sonnet poke that the old rewriter missed.
    assert defuse_premature_closure("That's the base, Theo. Have fun tonight.", []) == "That's the base, Theo."
    out = defuse_premature_closure(
        "Clean call. Band tee, olive cargos, black Dunks — that's a solid fit. Have fun tonight.", []
    )
    assert "have fun" not in out.lower() and out.startswith("Clean call.")
    # "go ..." send-offs and trailing "— go" also cut
    assert "go kill it" not in defuse_premature_closure("Looks loud. Go kill it tonight.", []).lower()
    assert defuse_premature_closure("You're good — go.", []).lower().startswith("that's the base")


def test_closure_send_off_left_alone_when_finished():
    # accessory raised, camera offered, or camera on → the send-off has earned it
    assert defuse_premature_closure("Throw the watch on, you're set. Have fun tonight.", []) == (
        "Throw the watch on, you're set. Have fun tonight."
    )
    assert (
        defuse_premature_closure("You're set. Have fun tonight.", ["want to show me how it's sitting?"])
        == "You're set. Have fun tonight."
    )
    assert defuse_premature_closure("You're set. Have fun tonight.", [], camera_active=True) == (
        "You're set. Have fun tonight."
    )
    # a non-closer "Go loud..." must not be mangled
    assert defuse_premature_closure("Go loud up top — graphic tee.", []) == "Go loud up top — graphic tee."


# --------------------------------------------------------------------------- #
# Pass 5C routing fix — clean-close guard (greeting/goodbye/thanks skip)
# --------------------------------------------------------------------------- #
def test_clean_close_guard():
    from controller.fsm_session import EuraState
    from controller.mira_controller import _COACHING_STATES, _is_clean_close

    # greeting/goodbye/thanks — keep the clean close, do NOT remap
    assert _is_clean_close("thanks")
    assert _is_clean_close("bye")
    assert _is_clean_close("thanks, see you later")  # compound — classify_chat_type misses it
    assert _is_clean_close("appreciate it")
    # coaching continuations — should remap (NOT a clean close)
    assert not _is_clean_close("ok cool")
    assert not _is_clean_close("I'll go with the loafers")
    assert not _is_clean_close("bet, good looks")
    # the coaching states the remap applies in
    assert EuraState.COACHING_CLOTHING in _COACHING_STATES
    assert EuraState.COACHING_ACCESSORIES in _COACHING_STATES
    assert EuraState.IDLE not in _COACHING_STATES


def test_should_keep_in_coaching_decision():
    # The actual remap predicate used in process_user_request (extracted so the
    # decision — not just its helpers — is pinned).
    from controller.fsm_session import EuraState
    from controller.mira_controller import _should_keep_in_coaching as keep

    # casual turn mid-coaching, not a clean close → remap into the coaching handler
    assert keep("general_chat", EuraState.COACHING_CLOTHING, "ok cool")
    assert keep("small_talk", EuraState.COACHING_ACCESSORIES, "bet, that one")
    # clean close mid-coaching → stays general_chat (clean send-off)
    assert not keep("general_chat", EuraState.COACHING_CLOTHING, "thanks, see you later")
    # not in a coaching state → no remap
    assert not keep("general_chat", EuraState.IDLE, "ok cool")
    # already a coaching/fashion intent → no remap needed
    assert not keep("fashion_question", EuraState.COACHING_CLOTHING, "ok cool")


# --------------------------------------------------------------------------- #
# Pass 16.1 — cold-weather layer guarantee (T1 injection in get_system_prompt) #
# --------------------------------------------------------------------------- #
_WEATHER_SENTINEL = "WEATHER NOTE"


def _ctx_16_1(weather="58°F", prior_substantive=False):
    """coaching_context for the 16.1 gate: weather string + first-substantive-turn flag.
    Minimal — the gate only reads `weather` and `_prior_substantive_turn`."""
    return {
        "camera_active": False,
        "session_turn_count": 0,
        "recent_conversation": "",
        "transcript": "what should I wear today",
        "taste_identity": {"confidence": 0.85, "synthesized_anchor": "classic clean tailored"},
        "_primary_intent": "fashion_question",
        "weather": weather,
        "_prior_substantive_turn": prior_substantive,
    }


def _wprompt(**kw):
    return ep.get_system_prompt("fashion_question", modality="voice", coaching_context=_ctx_16_1(**kw))


def test_16_1_fires_mild_at_58_on_t1():
    # Round-4 failure case (Marcus, 58°F, no layer on T1).
    p = _wprompt(weather="58°F")
    assert _WEATHER_SENTINEL in p
    assert "Include a layer" in p  # mild tier
    assert "heavier layer" not in p
    assert p.find(_WEATHER_SENTINEL) < p.find("User said:")  # marker-adjacent


def test_16_1_fires_mild_at_62_on_t1():
    # Round-4 failure case (Dev, 62°F).
    p = _wprompt(weather="62°F")
    assert _WEATHER_SENTINEL in p and "Include a layer" in p


def test_16_1_fires_cold_at_38_on_t1():
    p = _wprompt(weather="38°F")
    assert _WEATHER_SENTINEL in p
    assert "heavier layer" in p and "not optional" in p  # cold tier


def test_16_1_silent_at_70():
    assert _WEATHER_SENTINEL not in _wprompt(weather="70°F")


def test_16_1_silent_on_t2_plus_even_when_cold():
    # _prior_substantive_turn=True → not the opening turn; the 10.2 directive carries it.
    assert _WEATHER_SENTINEL not in _wprompt(weather="58°F", prior_substantive=True)


def test_16_1_silent_when_weather_unknown():
    for w in ("mild", "unknown", ""):
        assert _WEATHER_SENTINEL not in _wprompt(weather=w), w


@pytest.mark.parametrize(
    "temp,fires,tier_marker",
    [
        ("65°F", False, None),  # boundary: >=65 → no fire
        ("64°F", True, "Include a layer"),  # mild
        ("50°F", True, "Include a layer"),  # boundary: 50 → mild, not cold
        ("49°F", True, "heavier layer"),  # boundary: <50 → cold
    ],
)
def test_16_1_tier_boundaries(temp, fires, tier_marker):
    # Pins the <65 / <50 thresholds against off-by-one drift.
    p = _wprompt(weather=temp)
    assert (_WEATHER_SENTINEL in p) is fires
    if fires:
        assert tier_marker in p


def test_extract_temperature_f_parses_formats():
    assert extract_temperature_f("58°F, clear") == 58
    assert extract_temperature_f("58F") == 58
    assert extract_temperature_f("58 degrees") == 58
    assert extract_temperature_f("0°F") == 0
    assert extract_temperature_f("-5°F") == -5


def test_extract_temperature_f_returns_none_on_missing():
    for t in ("mild", "unknown", "", None):
        assert extract_temperature_f(t) is None


def test_extract_temperature_f_non_string_is_none():
    # Defensive isinstance guard — a dict (or any non-str) yields None, so the gate
    # no-ops rather than throwing on an unexpected weather shape.
    assert extract_temperature_f({"temp_f": 58}) is None
    assert extract_temperature_f(58) is None


def _disagreement_eura_lines():
    # Extract the modeled "Eura:" few-shot turns from the Pass 18 disagreement_register
    # section so we can assert the prompt never teaches a phrase the deterministic
    # rewriters would undo at runtime.
    section = _PROMPT_SECTIONS["disagreement_register"]
    return [line[len("Eura:") :].strip() for line in section.splitlines() if line.strip().startswith("Eura:")]


def test_pass18_disagreement_fewshots_are_scrub_safe():
    # Pass 18 regression: the disagreement-register few-shots must not model any phrase
    # that defuse_premature_closure swaps or scrub_phrase_tics cuts — otherwise the
    # prompt teaches Eura a line the post-gen rewriters then rewrite (the "You're good."
    # / "Done." class of bug). Strictest gate: empty prior, camera off. If a line legitimately
    # contains an accessory term, defuse returns it early — still unchanged, still safe.
    lines = _disagreement_eura_lines()
    assert lines, "expected Eura: few-shot lines in disagreement_register"
    for line in lines:
        assert defuse_premature_closure(line, []) == line, f"closure rewriter alters few-shot: {line!r}"
        assert scrub_phrase_tics(line) == line, f"phrase-tic scrub alters few-shot: {line!r}"


def _styling_knowledge_eura_lines():
    # Pass 24 added "Eura:" few-shots to styling_knowledge (the missing-item bridge).
    # Same extraction as the disagreement_register helper so the same scrub-safe
    # invariant can be asserted on them.
    section = _PROMPT_SECTIONS["styling_knowledge"]
    return [line[len("Eura:") :].strip() for line in section.splitlines() if line.strip().startswith("Eura:")]


def test_pass24_styling_knowledge_fewshots_are_scrub_safe():
    # Pass 24 regression: the missing-item bridge few-shots in styling_knowledge must
    # survive the deterministic rewriters unchanged — same contract as the Pass 18
    # disagreement few-shots. Caught the "that's the move" tic (Pass 10.1 cut) that the
    # original draft modeled but scrub_phrase_tics strips at runtime.
    lines = _styling_knowledge_eura_lines()
    assert lines, "expected Eura: few-shot lines in styling_knowledge"
    for line in lines:
        assert defuse_premature_closure(line, []) == line, f"closure rewriter alters few-shot: {line!r}"
        assert scrub_phrase_tics(line) == line, f"phrase-tic scrub alters few-shot: {line!r}"


# --------------------------------------------------------------------------- #
# Pass 22 — opinion maintenance after pushback
# --------------------------------------------------------------------------- #


def _ctx22(last_eura, transcript, *, prior_user="what should I wear?"):
    """Coaching context for the Pass 22 gate. The last Eura turn is `last_eura`
    (the suggestion being declined or not), and `transcript` is the CURRENT user
    message (the pushback or not). prior_user="" with last_eura="" => first turn,
    no prior Eura line at all."""
    if last_eura:
        recent = f"User: {prior_user}\nEura: {last_eura}"
    else:
        recent = ""
    return {
        "camera_active": False,
        "session_turn_count": 2,
        "recent_conversation": recent,
        "transcript": transcript,
        "taste_identity": {"confidence": 0.85, "synthesized_anchor": "classic clean tailored"},
        "_primary_intent": "fashion_question",
        "_prior_substantive_turn": True,
    }


def _prompt22(**kw):
    return ep.get_system_prompt("fashion_question", modality="voice", coaching_context=_ctx22(**kw))


def test_pass22_pushback_detector():
    # Soft rejections fire; questions / counter-proposals / agreements do not.
    assert has_pushback_pattern("nah, sneakers")
    assert has_pushback_pattern("I'll stick with the hoodie")
    assert has_pushback_pattern("I'd rather keep it simple")
    assert has_pushback_pattern("I'm going with the boots")
    assert not has_pushback_pattern("what about the blue one instead?")
    assert not has_pushback_pattern("how about boots?")
    assert not has_pushback_pattern("yeah that works")
    assert not has_pushback_pattern("")


def test_pass22_suggestion_detector_incl_contraction():
    # Recommendation language fires; questions / confirmations do not.
    assert has_suggestion_language("I'd go with the boots, more weight")
    assert has_suggestion_language("try the loafers instead of sneakers")
    assert has_suggestion_language("the overshirt would land better")
    assert has_suggestion_language("the boots is the call")
    # Pass 22.2 — contraction form is how Eura usually phrases it.
    assert has_suggestion_language("bomber's the call")
    assert has_suggestion_language("the knit's the pick")
    assert has_suggestion_language("that's the right move")
    # No apostrophe → no false-match on a bare "...s the call".
    assert not has_suggestion_language("boots the call")
    assert not has_suggestion_language("what's the occasion?")
    assert not has_suggestion_language("that looks great")
    assert not has_suggestion_language("")


def test_pass22_opinion_hold_fires_on_pushback_after_suggestion():
    p = _prompt22(last_eura="I'd go with the boots, they'd give it more weight.", transcript="nah, sneakers")
    assert "OPINION HOLD:" in p
    # Injected before the user marker (highest recency) when the marker is present.
    if "User said:" in p:
        assert p.index("OPINION HOLD:") < p.index("User said:")


def test_pass22_opinion_hold_fires_on_contraction_suggestion():
    # The poke-test phrasing: contraction suggestion + pushback.
    p = _prompt22(last_eura="the bomber's the call here.", transcript="I'll stick with the denim jacket")
    assert "OPINION HOLD:" in p


def test_pass22_opinion_hold_suppressed_when_no_prior_suggestion():
    # Prior Eura turn is a question, not a suggestion → safety net keeps gate closed.
    p = _prompt22(last_eura="what's the occasion?", transcript="nah, sneakers")
    assert "OPINION HOLD:" not in p


def test_pass22_opinion_hold_suppressed_on_agreement():
    # User agrees rather than pushes back → no opinion to hold.
    p = _prompt22(last_eura="I'd go with the boots.", transcript="yeah that works")
    assert "OPINION HOLD:" not in p


def test_pass22_opinion_hold_suppressed_on_first_turn():
    # No prior Eura turn at all → gate closed even on a pushback.
    p = _prompt22(last_eura="", transcript="nah, sneakers", prior_user="")
    assert "OPINION HOLD:" not in p


# --------------------------------------------------------------------------- #
# Pass 26.1 — "you're there" joins the premature-closure SWAP family            #
# --------------------------------------------------------------------------- #
def test_closure_defuses_youre_there():
    # Same premature-closer family as done/set/good; swaps to "that's the base".
    assert "that's the base" in defuse_premature_closure("Gold hoops and you're there.", []).lower()
    # capitalized when it opens a new sentence after a period
    assert "boots. That's the base" in defuse_premature_closure("Top, bottom, boots. You're there.", [])


def test_closure_youre_there_left_alone_when_accessory_present():
    # Gated like the rest of the family: an accessory already on the table → no swap.
    out = defuse_premature_closure("Throw the watch on, you're there.", [])
    assert out == "Throw the watch on, you're there."


# --------------------------------------------------------------------------- #
# Pass 26.4 — below 45°F folds warmth accessories into the 16.1 opening injection #
# --------------------------------------------------------------------------- #
_DEEP_COLD_MARKER = "scarf, gloves, or beanie"  # unique to the deep_cold tier text


def test_16_1_deep_cold_adds_warmth_accessories_below_45():
    p = _wprompt(weather="40°F")
    assert _WEATHER_SENTINEL in p
    assert "heavier layer" in p and "not optional" in p  # cold-layer guarantee retained
    assert _DEEP_COLD_MARKER in p  # deep_cold warmth accessories folded in


def test_16_1_deep_cold_boundary_at_45():
    # 44 → deep_cold (warmth accessories); exactly 45 → cold (none). Pins the off-by-one,
    # and confirms the 45-49°F COLD band is unchanged.
    assert _DEEP_COLD_MARKER in _wprompt(weather="44°F")
    assert _DEEP_COLD_MARKER not in _wprompt(weather="45°F")
    assert "heavier layer" in _wprompt(weather="45°F")  # still the cold tier, just no accessories


# --------------------------------------------------------------------------- #
# Pass 26.5 — MISSING-ITEM BRIDGE (STRICT) renders inside the assembled prompt   #
# --------------------------------------------------------------------------- #
def test_missing_item_bridge_strict_renders_in_prompt():
    # Guards against section-key drift: the directive lives in the styling_knowledge
    # _PROMPT_SECTIONS value and MUST appear in the prompt the model actually receives.
    p = ep.get_system_prompt("fashion_question", modality="voice", coaching_context=_ctx_16_1(weather="58°F"))
    assert "MISSING-ITEM BRIDGE (STRICT)" in p
    assert "include ALL THREE parts in ONE response" in p
