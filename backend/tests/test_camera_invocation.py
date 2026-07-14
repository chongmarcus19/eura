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
    assert "TURNED DOWN A LOOK EARLIER THIS SESSION" in prompt
    # ...but a no about THAT fit is not a no forever. Refusing to look at a suit they've just
    # changed into is sulking, not respect.
    assert "not a no forever" in prompt


def test_declined_section_yields_to_unavailable():
    # Both true → only the stronger fact renders. She can't look at all, so "don't push" is noise.
    prompt = build_coaching_prompt({"camera_active": False, "camera_available": False, "camera_declined": True})
    assert "CAMERA UNAVAILABLE THIS SESSION" in prompt
    assert "TURNED DOWN A LOOK EARLIER THIS SESSION" not in prompt


# ---------------------------------------------------------------------------
# EVERY exit that can carry LLM text must strip the marker. The unclear-intent path is the trap:
# it looks like a canned redirect, but it falls through to _handle_general_chat — a real LLM call
# on the coaching prompt — and it returns EARLY, before the main strip. A miss there means she
# says "bracket LOOK" out loud AND no camera opens.
# ---------------------------------------------------------------------------
def test_take_camera_marker_strips_and_records_on_any_exit():
    from controller.mira_controller import MiraController

    from controller.session_state import SessionState

    ctrl = MiraController.__new__(MiraController)  # no DB/LLM — we're testing the choke point only
    ctrl.state = SessionState(user_id="u1", session_id="s1")

    cleaned = ctrl._take_camera_marker("Let me see it. [LOOK]")
    assert cleaned == "Let me see it.", "the marker must never reach TTS"
    assert ctrl.state.camera_invoked is True, "the decision must reach the transport"


def test_take_camera_marker_leaves_a_normal_reply_alone():
    from controller.mira_controller import MiraController

    from controller.session_state import SessionState

    ctrl = MiraController.__new__(MiraController)
    ctrl.state = SessionState(user_id="u1", session_id="s1")

    cleaned = ctrl._take_camera_marker("Still fine — the silhouette is classic.")
    assert cleaned == "Still fine — the silhouette is classic."
    assert ctrl.state.camera_invoked is False


def test_the_unclear_early_return_goes_through_the_choke_point():
    # Guard against the exact regression: someone adds/keeps an early return that hands LLM text
    # straight back without stripping. Both unclear-path returns must call _take_camera_marker.
    import inspect

    from controller.mira_controller import MiraController

    src = inspect.getsource(MiraController.process_user_request)
    unclear_blocks = [ln for ln in src.splitlines() if "_handle_unclear_request" in ln]
    assert len(unclear_blocks) >= 2, "expected the two unclear early-return paths"
    assert src.count("_take_camera_marker") >= 3, (
        "every exit carrying LLM text must strip the marker — the two unclear early returns plus the main path"
    )


# ---------------------------------------------------------------------------
# camera_open — the register that closes the loop. Only the PHONE knows whether a camera is
# actually on screen; without it the backend is blind to its own effect, and pushes a second
# invoke into an already-open camera. (Hume splits one utterance into two turns, so she really
# does ask twice — seen on device.)
# ---------------------------------------------------------------------------
def test_prompt_tells_her_to_stop_asking_while_the_camera_is_up():
    prompt = build_coaching_prompt({"camera_active": False, "camera_open": True})
    assert "THE CAMERA IS ALREADY OPEN" in prompt
    assert "Do NOT ask again" in prompt


def test_camera_open_section_is_absent_when_the_camera_is_closed():
    assert "THE CAMERA IS ALREADY OPEN" not in build_coaching_prompt({"camera_active": False})


def test_camera_open_yields_to_unavailable():
    # Can't open it at all beats "it's already open" — the stronger fact wins, no contradiction.
    prompt = build_coaching_prompt({"camera_active": False, "camera_available": False, "camera_open": True})
    assert "CAMERA UNAVAILABLE THIS SESSION" in prompt
    assert "THE CAMERA IS ALREADY OPEN" not in prompt


def test_session_state_defaults_are_the_safe_ones():
    from controller.session_state import SessionState

    st = SessionState(user_id="u1", session_id="s1")
    # Default to CAN look / hasn't declined / not open: a fresh session must not have Eura silently
    # believing she's been refused.
    assert st.camera_available is True
    assert st.camera_declined is False
    assert st.camera_open is False
    assert st.camera_invoked is False


# ---------------------------------------------------------------------------
# THE TRAIL. Flags say what is true NOW; they carry no time and no causality, so they cannot answer
# "I invoked — did a camera ever actually appear?". That is exactly the shape of the routing bug
# (#385): camera_invoked=True, screen black, and nothing in the system comparing the two.
# ---------------------------------------------------------------------------
def _state():
    from controller.session_state import SessionState

    return SessionState(user_id="u1", session_id="s1")


def test_no_invoke_means_nothing_to_judge():
    assert _state().last_invoke_landed() is None


def test_an_invoke_that_produced_a_camera_landed():
    st = _state()
    st.record_camera_event("invoked")
    st.record_camera_event("invoke_pushed")
    st.record_camera_event("opened")
    assert st.last_invoke_landed() is True


def test_an_undelivered_invoke_did_not_land():
    # THE #385 SIGNATURE: she asked, the message went to a socketless session, nothing happened.
    st = _state()
    st.record_camera_event("invoked")
    st.record_camera_event("invoke_undelivered")
    assert st.last_invoke_landed() is False


def test_pushed_but_never_opened_did_not_land():
    # The silent version: the transport sent it, and no camera ever came up.
    st = _state()
    st.record_camera_event("invoked")
    st.record_camera_event("invoke_pushed")
    assert st.last_invoke_landed() is False


def test_a_refusal_counts_as_landed():
    # She asked and the system got a real answer back. That's not a broken invoke — it's a no.
    st = _state()
    st.record_camera_event("invoked")
    st.record_camera_event("declined")
    assert st.last_invoke_landed() is True


def test_only_the_MOST_RECENT_invoke_is_judged():
    st = _state()
    st.record_camera_event("invoked")
    st.record_camera_event("opened")  # first ask landed
    st.record_camera_event("invoked")  # ...second one didn't
    st.record_camera_event("invoke_undelivered")
    assert st.last_invoke_landed() is False, "a stale success must not mask a fresh failure"


def test_the_trail_is_bounded():
    st = _state()
    for _ in range(200):
        st.record_camera_event("opened")
    assert len(st.camera_events) <= 60, "in-memory session state, not an audit log"


def test_recording_never_raises_into_the_camera_path():
    st = _state()
    st.camera_events = None  # something has gone very wrong upstream
    st.record_camera_event("invoked")  # must not explode — observability can't cost the feature


def test_the_reader_never_raises_into_the_coaching_turn():
    # last_invoke_landed() runs on EVERY coaching turn. I guarded the WRITER ("observability must
    # not break the feature") and forgot the READER — a malformed trail would have thrown TypeError
    # and killed the turn. Observability must cost us the diagnostic, never the user's turn.
    st = _state()
    st.camera_events = None
    assert st.last_invoke_landed() is None
    st.camera_events = "not a list at all"
    assert st.last_invoke_landed() is None


# ---------------------------------------------------------------------------
# The model wraps its reply in quotes AND puts the marker AFTER the closing quote:
#     "Show me what you've got on." [LOOK]
# A naive .strip('"') runs before the marker is removed, takes the LEADING quote, and the trailing
# one survives — so she says:  Show me what you've got on."   (seen in prod output)
# The same strip also ate the opening quote of a legitimately quoted word:  "Baggy" -> Baggy"
# ---------------------------------------------------------------------------
def test_unwrap_quotes_does_not_leave_a_dangling_quote_when_the_marker_follows_it():
    from controller.handlers.rating_handlers import _unwrap_quotes

    out = _unwrap_quotes('"Show me what you\'ve got on." [LOOK]')
    assert out == "Show me what you've got on. [LOOK]"
    assert '"' not in out, "a stray quote here is a quote she SAYS"


def test_unwrap_quotes_keeps_quotes_that_belong_to_her():
    from controller.handlers.rating_handlers import _unwrap_quotes

    # Only unwrap when BOTH ends are quoted. A quoted first word is hers, not a wrapper.
    out = _unwrap_quotes('"Baggy" is a fit question — show me. [LOOK]')
    assert out == '"Baggy" is a fit question — show me. [LOOK]'


def test_unwrap_quotes_preserves_the_marker_for_the_choke_point():
    from controller.coaching_keywords import strip_camera_invocation
    from controller.handlers.rating_handlers import _unwrap_quotes

    # The handler must NOT consume the marker — the controller's choke point is the only thing
    # allowed to, and it's what sets camera_invoked. Eat it here and the camera never opens.
    out = _unwrap_quotes('"Let me see it." [LOOK]')
    _, invoked = strip_camera_invocation(out)
    assert invoked is True


def test_unwrap_quotes_handles_plain_and_fully_quoted_replies():
    from controller.handlers.rating_handlers import _unwrap_quotes

    assert _unwrap_quotes('"Let me see it."') == "Let me see it."
    assert _unwrap_quotes("Still fine — the silhouette is classic.") == "Still fine — the silhouette is classic."
    assert _unwrap_quotes("") == ""


# ---------------------------------------------------------------------------
# TEXT MODE HAS NO CAMERA. [LOOK] rides the VOICE transport (hume.py -> sidecar -> the camera sheet
# in LiveScreen). The text door never reads camera_invoked and there is no sheet to open — so she
# was cheerfully saying "Show me what you've got on" into a chat window where nothing would happen.
# The same ask-into-a-void this whole feature exists to kill. Text isn't blind, though: they can
# attach a photo. So she asks for one, and never emits the marker.
# ---------------------------------------------------------------------------
def test_text_mode_never_emits_the_marker():
    from controller.handlers.rating_handlers import _camera_stance

    stance = _camera_stance(can_look=True, declined=False, modality="text")
    assert "never emit" in stance and "[LOOK]" in stance
    assert "attach a photo" in stance, "text isn't blind — they can send one"


def test_voice_mode_keeps_the_camera():
    from controller.handlers.rating_handlers import _camera_stance

    stance = _camera_stance(can_look=True, declined=False, modality="voice")
    assert "You CAN see it" in stance
    assert "end your reply with the marker [LOOK]" in stance


def test_capability_and_decline_still_hold_in_voice():
    from controller.handlers.rating_handlers import _camera_stance

    # UNAVAILABLE = capability block. DECLINED = judgement input (a new outfit reopens the door).
    denied = _camera_stance(can_look=False, declined=False, modality="voice")
    assert "CANNOT see it" in denied and "never emit [LOOK]" in denied

    declined = _camera_stance(can_look=True, declined=True, modality="voice")
    assert "already turned down a look" in declined
    assert "genuinely" in declined and "different outfit" in declined
