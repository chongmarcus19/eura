"""Unit tests for the Pass 1 coaching tail directives (1A opening / 1B build /
1C close) wired into eura_persona.get_system_prompt().

No LLM / no DB — pure prompt assembly off a coaching_context dict, mirroring the
conventions in test_brevity_directive.py. These pin three things a regression
would silently break:
  - GATING: each conditional directive fires only on its signal (and the
    occupation token-list tightening that excludes "meeting the parents").
  - ALWAYS-ON: the unconditional directives land on every coaching turn.
  - TAIL ORDER: the recency-ordered sequence 1A.2 → 1A.3 → 1A.1 → 1B.1 → 1B.2 →
    1B.3 → 1C.1 → 1C.2 → brevity (last), which the whole design depends on.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from controller.eura_persona import (
    _ACCESSORY_FINISH,
    _BREVITY_TIGHT,
    _CAMERA_INVITE,
    _CLOSING_SIGNAL,
    _COLD_DISCOVERY,
    _LAYERING_ADD,
    _OCCUPATION_CALIBRATION,
    _READS_VERB_SUPPRESSION,
    _VOICE_CALIBRATION,
    get_system_prompt,
)


def _ctx(**overrides):
    """Full coaching_context with neutral defaults; override per test.

    Defaults keep every conditional directive OFF (populated wardrobe, no
    occupation, non-work occasion, camera on) so each test turns exactly one
    signal on and asserts the effect in isolation.
    """
    base = {
        "transcript": "test",
        "modality": "voice",
        "current_state": "idle",
        "taste_identity": {},
        "camera_active": True,  # camera ON by default → camera-invite OFF
        "occasion": "brunch with friends",
        "weather": None,
        "current_season": "unknown",
        "user_color_season": None,
        "cv_output": [],
        "aesthetic_fingerprint": {},
        "escalation_offered": [],
        "escalation_declined": [],
        "items_mentioned_this_session": [],
        "decisions_made": [],
        "open_questions": [],
        # 3 items → COLD discovery OFF by default
        "wardrobe_knowledge": [
            {"text": "navy blazer", "source": "conversational"},
            {"text": "white tee", "source": "conversational"},
            {"text": "black jeans", "source": "conversational"},
        ],
        "known_facts": {},
        "recent_sessions": [],
        "taste_ledger": "empty",
        "recent_conversation": "",
        "_primary_intent": "fashion_question",
        "_prior_substantive_turn": True,
    }
    base.update(overrides)
    return base


def _prompt(**overrides):
    return get_system_prompt("general_chat", "voice", coaching_context=_ctx(**overrides))


# --------------------------------------------------------------------------- #
# Always-on directives — present regardless of any gate
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "directive",
    [_READS_VERB_SUPPRESSION, _ACCESSORY_FINISH, _LAYERING_ADD, _VOICE_CALIBRATION, _CLOSING_SIGNAL],
)
def test_always_on_directives_present_even_when_all_gates_off(directive):
    # Default ctx has every conditional gate OFF; always-on directives must still land.
    assert directive in _prompt()


# --------------------------------------------------------------------------- #
# 1A.1 — COLD-mode discovery gates on a SPARSE wardrobe (<3 items)
# --------------------------------------------------------------------------- #
def test_cold_discovery_present_when_wardrobe_sparse():
    assert _COLD_DISCOVERY in _prompt(wardrobe_knowledge=[])


def test_cold_discovery_absent_when_wardrobe_populated():
    assert _COLD_DISCOVERY not in _prompt()  # default has 3 items


def test_cold_discovery_boundary_two_items_fires_three_does_not():
    two = [{"text": "a", "source": "conversational"}, {"text": "b", "source": "conversational"}]
    assert _COLD_DISCOVERY in _prompt(wardrobe_knowledge=two)
    three = [*two, {"text": "c", "source": "conversational"}]
    assert _COLD_DISCOVERY not in _prompt(wardrobe_knowledge=three)


# --------------------------------------------------------------------------- #
# 1A.2 — occupation calibration gates on occupation OR a work-occasion token
# --------------------------------------------------------------------------- #
def test_occupation_calibration_present_when_occupation_known():
    assert _OCCUPATION_CALIBRATION in _prompt(known_facts={"occupation": "electrician"})


def test_occupation_calibration_present_on_work_occasion_token():
    assert _OCCUPATION_CALIBRATION in _prompt(occasion="heading to the job site")


def test_occupation_calibration_absent_when_neither():
    assert _OCCUPATION_CALIBRATION not in _prompt(known_facts={}, occasion="dinner date")


def test_occupation_calibration_not_triggered_by_meeting_the_parents():
    # Regression guard: bare "meeting" was dropped from the work-token list so the
    # canonical "meeting the parents" date does NOT misfire work calibration.
    assert _OCCUPATION_CALIBRATION not in _prompt(known_facts={}, occasion="meeting the parents tonight")


# --------------------------------------------------------------------------- #
# 1C.2 — camera invite gates on NOT camera_active
# --------------------------------------------------------------------------- #
def test_camera_invite_present_when_camera_off():
    assert _CAMERA_INVITE in _prompt(camera_active=False)


def test_camera_invite_absent_when_camera_on():
    assert _CAMERA_INVITE not in _prompt(camera_active=True)


def test_camera_invite_phrasing_is_leak_invisible():
    # The Do-line phrasings must fire the harness camera_invite detector
    # ("let me see how") while staying out of the production camera_reach log
    # (which keys on bare "show me"). "show me" appears ONLY in the Don't example.
    assert "let me see how" in _CAMERA_INVITE
    # exactly one "show me" occurrence, and it is the hard-push Don't example
    assert _CAMERA_INVITE.lower().count("show me") == 1
    assert "Don't: \"You should show me" in _CAMERA_INVITE


# --------------------------------------------------------------------------- #
# Tail order — recency sequence with every gate open and brevity firing
# --------------------------------------------------------------------------- #
def test_full_tail_order_is_strictly_ascending():
    # All conditional gates ON: sparse wardrobe, occupation known, camera off,
    # substantive voice turn so brevity (tight) fires last.
    p = get_system_prompt(
        "general_chat",
        "voice",
        coaching_context=_ctx(
            wardrobe_knowledge=[],
            known_facts={"occupation": "electrician"},
            occasion="job site",
            camera_active=False,
        ),
    )
    ordered = [
        _OCCUPATION_CALIBRATION,  # 1A.2
        _READS_VERB_SUPPRESSION,  # 1A.3
        _COLD_DISCOVERY,  # 1A.1
        _ACCESSORY_FINISH,  # 1B.1
        _LAYERING_ADD,  # 1B.2
        _VOICE_CALIBRATION,  # 1B.3
        _CLOSING_SIGNAL,  # 1C.1
        _CAMERA_INVITE,  # 1C.2
        _BREVITY_TIGHT,  # last
    ]
    positions = [p.find(block) for block in ordered]
    assert all(pos >= 0 for pos in positions), "a directive is missing from the assembled prompt"
    assert positions == sorted(positions), f"tail order regressed: {positions}"
