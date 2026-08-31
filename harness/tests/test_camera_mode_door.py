"""A0-fidelity — a pack may ask for the PROD frame door, and the two doors are not equivalent.

WHAT WAS WRONG. `eura_mcp.server.send_message` landed a pinned photo with
`controller.state.set_frame`. Production lands an invocation frame through
`camera_transport.receive_invocation_frame`, which enters Camera Mode BEFORE setting the frame
and uses the CONTROLLER's `set_frame` (which additionally fires speculative scoring). The
difference that matters for this round is `camera_active`: it is read by the LLM intent
classifier (`intent_classifier.py:741`) and it is the signal that tips a photo turn toward
camera intents. So every pinned-photo run ever fired classified its intents with
`camera_active` False while production classifies them True.

That is not a small mismatch for A0, whose entire question is where a shopping question over a
product photo ROUTES. Fired on the old seam, A0 would be systematically OPTIMISTIC about shop
intents surviving, because the thumb on the scale toward camera intents is absent.

WHY OPT-IN RATHER THAN A FIX FOR ALL PACKS. The twenty existing photo packs are the Phase D
baseline. Re-pointing them mid-round would move every number the round is being read against,
and the round has already booked one moved denominator. A pack declares `camera_mode: True`;
everything else keeps the seam it was measured on. The door a run used is recorded in
`scenario.camera_mode` so two runs of one pack are distinguishable after the fact.

WHAT THIS DOES NOT FIX. The harness still reads a file off disk. No camera opens, no phone
answers, and `receive_invocation_frame`'s `prewarm` is off here because the reasoner has
already run by that point in the seam. This closes the routing-signal gap and nothing else.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from harness.coach_drive import PACKS


_REPO = Path(__file__).resolve().parents[2]


def _server_source() -> str:
    return (_REPO / "backend" / "eura_mcp" / "server.py").read_text(encoding="utf-8")


class TestTheProdDoorIsWiredAndConditional:
    def test_the_seam_reaches_receive_invocation_frame(self):
        """The prod writer is named at the seam, not re-implemented beside it."""
        src = _server_source()
        assert (
            "from controller.camera_transport import receive_invocation_frame" in src
        ), (
            "the pinned-photo seam no longer reaches the prod frame writer; a pack declaring "
            "camera_mode would silently get the old door and read as prod-faithful"
        )
        assert "receive_invocation_frame(" in src

    def test_the_default_door_is_still_the_old_one(self):
        """The Phase D baseline packs must not move. An unconditional switch is the bug."""
        src = _server_source()
        assert "if camera_mode:" in src, (
            "the prod door is unconditional — every photo pack moved"
        )
        assert "controller.state.set_frame(_frame_bytes)" in src, (
            "the default seam is gone, so the twenty Phase D photo packs would be re-baselined "
            "by a commit that only meant to add a flag"
        )

    def test_prewarm_is_off_on_this_door(self):
        """The reasoner has already run at this point in the seam.

        With prewarm on, landing the frame starts a SECOND ~40s pipeline and puts two writers
        on `set_verdict` for one frame — which is the race the frame-hash comparison exists to
        detect, so it would surface as a spurious verdict_active=False rather than as a
        duplicated call.
        """
        src = _server_source()
        assert "prewarm=False" in src

    def test_the_flag_reaches_the_loop_and_the_wire(self):
        from harness import coach_drive, coach_loop

        assert "camera_mode" in inspect.signature(coach_loop.run_coach_loop).parameters
        loop_src = inspect.getsource(coach_loop)
        assert 'photo_args["camera_mode"] = True' in loop_src, (
            "coach_loop accepts the flag and never puts it on the wire — the pack would "
            "declare the prod door and get the old one"
        )
        drive_src = inspect.getsource(coach_drive)
        assert 'pack_spec.get("camera_mode")' in drive_src
        assert "camera_mode=_camera_mode" in drive_src


class TestThePackContractForTheFlag:
    @pytest.mark.parametrize("name", sorted(PACKS))
    def test_camera_mode_is_only_declared_where_a_photo_is_pinned(self, name):
        """A pack with no images declaring the flag is a no-op that reads as a test."""
        spec = PACKS[name]
        if not spec.get("camera_mode"):
            return
        assert spec.get("images"), (
            f"{name} declares camera_mode and pins no image, so the flag does nothing and the "
            f"pack looks like it is testing the prod door when it is testing nothing"
        )

    def test_the_phase_d_photo_packs_did_not_move(self):
        """Named individually. A regression here invalidates the baseline, silently."""
        baseline = [
            n for n, s in PACKS.items() if s.get("images") and n.startswith("photo_")
        ]
        assert baseline, (
            "no photo_* packs found — the guard is looking at the wrong thing"
        )
        moved = [n for n in baseline if PACKS[n].get("camera_mode")]
        assert not moved, (
            f"these Phase D photo packs now use the prod frame door: {moved}. Every number "
            f"they produced was measured on the other seam; moving them mid-round means the "
            f"round's comparisons no longer hold. If this is deliberate, say so at a wave "
            f"boundary and re-baseline on purpose."
        )
