"""Eura invoking the camera — she asks to LOOK, the phone opens it.

The signal is HER decision (a [LOOK] marker she emits), not a regex over her prose, because whether
to look is judgement about the conversation — do I need eyes here, have they already told me no —
and judgement is the model's job. These tests cover the plumbing around that decision:

  1. the marker NEVER survives into what the user hears (it would be spoken aloud),
  2. prod and the MCP build loop read the SAME decision, so the sim can't mispredict prod,
  3. she doesn't offer a look that can't happen (permission denied) or isn't wanted (declined).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import CAMERA_INVOCATION_MARKER, strip_camera_invocation
from eura_mcp import build_loop
from prompts.eura_coaching_system import build_coaching_prompt


# ---------------------------------------------------------------------------
# The marker must never reach TTS. A missed strip means she literally says "bracket LOOK".
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Let me see it. [LOOK]", "Let me see it."),
        ("[LOOK] Show me what you've got on.", "Show me what you've got on."),
        ("Turn the camera on me [LOOK] for a sec.", "Turn the camera on me for a sec."),
        ("let me see it. [look]", "let me see it."),  # case-insensitive
        ("Let me see. [ LOOK ]", "Let me see."),  # tolerant of spacing
    ],
)
def test_marker_is_stripped_from_what_the_user_hears(raw, expected):
    clean, invoked = strip_camera_invocation(raw)
    assert invoked is True
    assert clean == expected
    assert "LOOK" not in clean.upper()


def test_no_marker_means_no_invocation():
    clean, invoked = strip_camera_invocation("Walk me through it — top, bottom, shoes.")
    assert invoked is False
    assert clean == "Walk me through it — top, bottom, shoes."


def test_strip_is_safe_on_empty_and_non_strings():
    assert strip_camera_invocation("") == ("", False)
    assert strip_camera_invocation(None) == (None, False)


def test_the_marker_she_is_told_to_emit_is_the_one_we_strip():
    # If the prompt and the parser ever disagree on the token, she'd say it out loud and the camera
    # would never open. Pin them together.
    clean, invoked = strip_camera_invocation(f"Let me see it. {CAMERA_INVOCATION_MARKER}")
    assert invoked is True and clean == "Let me see it."
    prompt = build_coaching_prompt({"camera_active": False})
    assert CAMERA_INVOCATION_MARKER in prompt, "the prompt must teach the exact marker we parse"


# ---------------------------------------------------------------------------
# Sim == prod. The build loop reads HER decision, not a regex over her prose.
# ---------------------------------------------------------------------------
def test_build_loop_reads_her_decision_not_her_prose():
    # The text says "let me see" but she did NOT invoke — the sim must report what she DECIDED.
    # (The old private regex in build_loop would have said invited=True here, and prod would have
    # opened no camera: exactly the two-fork drift this replaced.)
    graded = build_loop.grade("Let me see what works here — dark jeans, clean top.", camera_invoked=False)
    assert graded["camera_invite"]["invited"] is False

    # ...and it reports an invocation even when her phrasing is one no regex would have caught.
    graded = build_loop.grade("Mind flashing me the fit?", camera_invoked=True)
    assert graded["camera_invite"]["invited"] is True


def test_build_loop_still_reads_softness_from_the_text():
    # The marker says nothing about tone, so `soft` stays a phrasing signal.
    assert build_loop.grade("Show me if you want.", camera_invoked=True)["camera_invite"]["soft"] is True
    assert build_loop.grade("Show me.", camera_invoked=True)["camera_invite"]["soft"] is False


# ---------------------------------------------------------------------------
# She must not offer a look that can't happen, or one already turned down.
# ---------------------------------------------------------------------------
def test_prompt_teaches_her_to_look_when_the_camera_is_available():
    prompt = build_coaching_prompt({"camera_active": False, "camera_available": True})
    assert "YOU CAN OPEN THE CAMERA" in prompt
    assert "CAMERA UNAVAILABLE THIS SESSION" not in prompt


def test_prompt_drops_the_capability_when_the_camera_is_unavailable():
    # Permission denied. Offering a look would go nowhere and make her look broken on her own
    # suggestion — the exact failure the old "you cannot turn the camera on" rule existed to prevent.
    prompt = build_coaching_prompt({"camera_active": False, "camera_available": False})
    assert "CAMERA UNAVAILABLE THIS SESSION" in prompt
    assert "Never offer to look" in prompt


def test_prompt_tells_her_to_back_off_after_a_decline():
    # Includes the SILENT no: they opened the camera and closed it without showing her.
    prompt = build_coaching_prompt({"camera_active": False, "camera_declined": True})
    assert "ALREADY SAID NO TO THE CAMERA" in prompt


def test_declined_section_yields_to_unavailable():
    # Both true → only the stronger fact renders. She can't look at all, so "don't push" is noise.
    prompt = build_coaching_prompt({"camera_active": False, "camera_available": False, "camera_declined": True})
    assert "CAMERA UNAVAILABLE THIS SESSION" in prompt
    assert "ALREADY SAID NO TO THE CAMERA" not in prompt
