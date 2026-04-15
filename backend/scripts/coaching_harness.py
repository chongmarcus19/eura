#!/usr/bin/env python3
"""
Coaching end-to-end harness.

Runs scripted multi-turn conversations against MiraController.process_user_request()
with no transport layer involved. Prints response, FSM transitions, camera mode,
latency, and structured data so coaching quality can be judged by reading output.

Uses real DB (taste profile, closet, memory) — same surface Hume CLM hits.
That's the point: validating coaching quality doesn't need Hume.

Usage:
  cd backend && python3 scripts/coaching_harness.py                 # all scenarios, Voice Mode
  cd backend && python3 scripts/coaching_harness.py --camera        # same in Camera Mode
  cd backend && python3 scripts/coaching_harness.py --scenario fashion_q
  cd backend && python3 scripts/coaching_harness.py --user-id <uuid>
  cd backend && python3 scripts/coaching_harness.py --list

Scenarios can be run in either Voice Mode (default) or Camera Mode (--camera flag).
Voice Mode = camera_active=False. Camera Mode sets camera_active=True on the FSM.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import logging
import sys
import time
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path

# Allow imports from backend/ when run as a script
sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.fsm_session import EuraState  # noqa: E402
from controller.mira_controller import MiraController  # noqa: E402

# Suppress noisy library logs during harness runs. Keep our own logs audible.
logging.basicConfig(level=logging.WARNING, format="%(message)s")
logging.getLogger("controller").setLevel(logging.WARNING)

# Default user with populated mock closet (56 items). Used by coaching
# features that read taste_preferences, color_palette, style_dna.
DEFAULT_USER_ID = "53aecb24-7674-4459-9901-82e2e87841e5"


# ---------------------------------------------------------------------------
# Scenarios — multi-turn scripts grouped by what they exercise
# ---------------------------------------------------------------------------

SCENARIOS: dict[str, dict] = {
    "chat": {
        "description": "Greetings and quick thanks — validates small-talk path of the coaching prompt.",
        "turns": [
            "hey",
            "thanks",
            "see you",
        ],
    },
    "smalltalk": {
        "description": "Emotional sharing — validates warmth without therapy-opener cliches.",
        "turns": [
            "i had a rough day at work",
            "just got promoted actually",
            "feeling nervous about tomorrow's interview",
        ],
    },
    "fashion_q": {
        "description": "Fashion knowledge questions — validates 'act, don't explain' rule.",
        "turns": [
            "what colors go with navy?",
            "how do I style a leather jacket?",
            "tuck or untuck with chinos?",
        ],
    },
    "escalation": {
        "description": "Escalation layer intents — validates new intents route to coaching context.",
        "turns": [
            "how does this look",
            "what watch should I wear with this?",
            "any cologne suggestions?",
            "should I do something with my hair?",
        ],
    },
    "voice_mode_full": {
        "description": "Full Voice Mode flow — user coaches blind; prompt should ask more questions.",
        "turns": [
            "what's up",
            "I have a date Saturday",
            "smart casual, nothing too dressed up",
            "what should I wear?",
        ],
    },
    "generation": {
        "description": "Outfit generation (currently BYPASSES coaching prompt — compare to wired paths).",
        "turns": [
            "build me an outfit for a casual dinner",
        ],
    },
    "rating": {
        "description": "Outfit rating (currently BYPASSES coaching prompt).",
        "turns": [
            "rate my outfit out of 10",
        ],
    },
    "multi_intent": {
        "description": "Multi-intent handling.",
        "turns": [
            "rate this outfit and save it to my closet",
        ],
    },
    "selection": {
        "description": "Selection handlers — validates coaching voice on complementary + compatibility paths.",
        "turns": [
            "what goes well with my black blazer?",
            "do my navy pants and white sneakers go together?",
            "what would you change about this fit?",
        ],
    },
    # -----------------------------------------------------------------
    # Multi-turn conversation scenarios. Each simulates a realistic
    # back-and-forth — first turn is the user's opener, subsequent
    # turns respond to Eura's likely question or escalate naturally.
    # Best read in Camera Mode with --frame so ratings / improvements
    # have something to analyze.
    # -----------------------------------------------------------------
    "convo_brunch": {
        "description": "Multi-turn: casual brunch hangout. User starts vague, gives occasion on ask.",
        "turns": [
            "how does this look",
            "just grabbing brunch with friends",
            "would different shoes help at all?",
            "what about accessories?",
        ],
    },
    "convo_date_night": {
        "description": "Multi-turn: date night at a nicer spot. Tests occasion-driven advice + escalation.",
        "turns": [
            "how does this look",
            "I have a date tonight, dinner at a nice spot",
            "should I swap anything?",
            "any cologne suggestions?",
        ],
    },
    "convo_interview": {
        "description": "Multi-turn: tech interview next day. Tests formality escalation when occasion demands it.",
        "turns": [
            "rate my outfit",
            "I have a tech interview tomorrow",
            "is this too casual?",
            "what would you change",
        ],
    },
    "convo_occasion_up_front": {
        "description": "Multi-turn: occasion named in first message. Gate should skip, full read on turn 1.",
        "turns": [
            "how does this look for my beach day tomorrow",
            "any improvements?",
            "what about a layer?",
            "good to go?",
        ],
    },
    "convo_pushback": {
        "description": "Multi-turn: user pushes back on the read and asks for more polish mid-conversation.",
        "turns": [
            "how does this look",
            "errands, nothing fancy",
            "yeah but i want to look a bit more put-together",
            "what would help",
        ],
    },
    "convo_tier2_recall": {
        "description": "Multi-turn: user references past sessions. Tests Tier 2 episodic retrieval.",
        "turns": [
            "what did I wear for that interview again",
            "oh yeah, what about Sarah's wedding — what did we pick for that?",
            "I have another date tomorrow — what did I do last time?",
            "just put together what I wore to the interview then",
        ],
    },
}


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


async def run_scenario(
    name: str, scenario: dict, user_id: str, camera: bool, frame_bytes: bytes | None = None
) -> dict:
    """Run one scripted scenario turn-by-turn. Returns per-scenario metrics.

    If ``frame_bytes`` is provided and ``camera=True``, the frame is set on the
    controller's session state before each turn so rating / improvement /
    complementary handlers have something to analyze.
    """
    header = f"Scenario: {name}  [camera={'on (Camera Mode)' if camera else 'off (Voice Mode)'}]"
    print(f"\n{'=' * 72}")
    print(header)
    print(f"{scenario['description']}")
    print("=" * 72)

    controller = MiraController(user_id=user_id, modality="voice")
    controller.init_fsm()
    controller.set_camera(camera)
    if camera and frame_bytes:
        controller.state.set_frame(frame_bytes)

    metrics = {
        "scenario": name,
        "turn_count": len(scenario["turns"]),
        "errors": 0,
        "total_ms": 0,
        "final_state": None,
    }

    for i, user_text in enumerate(scenario["turns"], 1):
        print(f"\n— Turn {i} —")
        print(f"USER:  {user_text}")

        # Re-seed frame every turn so multi-turn scenarios don't trip the 30s
        # frame-staleness check during generation-heavy flows.
        if camera and frame_bytes:
            controller.state.set_frame(frame_bytes)

        state_before = controller.get_fsm_state()
        t0 = time.monotonic()
        try:
            result = await controller.process_user_request(user_text, return_full_result=True)
        except Exception as e:
            elapsed = (time.monotonic() - t0) * 1000
            metrics["errors"] += 1
            metrics["total_ms"] += elapsed
            print(f"ERROR: {type(e).__name__}: {e}")
            continue

        elapsed = (time.monotonic() - t0) * 1000
        metrics["total_ms"] += elapsed

        state_after = controller.get_fsm_state()
        transition = f"{state_before} → {state_after}" if state_before != state_after else state_before

        resp_text = result.get("response") if isinstance(result, dict) else result
        print(f"EURA:  {resp_text}")
        print(f"  [fsm: {transition}  |  {elapsed:.0f}ms]")

        # Surface structured data so we can see whether outfit generation/rating
        # actually produced items or scores.
        if isinstance(result, dict) and result.get("data"):
            data = result["data"]
            if isinstance(data, dict):
                if "items" in data:
                    items = data.get("items") or []
                    print(f"  [data: outfit with {len(items)} items, score={data.get('score')}]")
                elif "outfits" in data:
                    outfits = data.get("outfits") or []
                    print(f"  [data: {len(outfits)} outfit options]")
                elif "score" in data:
                    print(f"  [data: rating score={data.get('score')}]")
                elif "success" in data:
                    print(f"  [data: success={data.get('success')}]")

    metrics["final_state"] = controller.get_fsm_state()
    # Surface FSM's accumulated session context
    if controller.fsm:
        print(
            f"\n[session state after scenario] "
            f"occasion={controller.fsm.occasion}, "
            f"items_mentioned={controller.fsm.in_session_state['items_mentioned']}, "
            f"escalation_offered={list(controller.fsm.escalation_offered)}"
        )
    return metrics


async def main() -> int:
    parser = argparse.ArgumentParser(description="Coaching end-to-end harness.")
    parser.add_argument(
        "--user-id",
        default=DEFAULT_USER_ID,
        help=f"User UUID to run coaching against (default: {DEFAULT_USER_ID[:8]}...)",
    )
    parser.add_argument(
        "--scenario",
        default="all",
        help=f"Scenario name to run, or 'all' (default). Valid: {', '.join(SCENARIOS)}",
    )
    parser.add_argument(
        "--camera",
        action="store_true",
        help="Run in Camera Mode (camera_active=True). Default is Voice Mode.",
    )
    parser.add_argument(
        "--frame",
        default=None,
        help=(
            "Path to an image file to seed as the camera frame on every turn "
            "(JPEG/PNG/AVIF supported via Pillow). Only meaningful with --camera."
        ),
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List available scenarios and exit.",
    )
    parser.add_argument(
        "--report",
        nargs="?",
        const="auto",
        default=None,
        help=(
            "Write the run to a markdown report file. Pass a path, or omit the value "
            "to auto-generate one at backend/reports/coaching/<timestamp>.md."
        ),
    )
    args = parser.parse_args()

    if args.list:
        print("Available scenarios:")
        for name, scenario in SCENARIOS.items():
            print(f"  {name:20s}  {scenario['description']}")
        return 0

    scenarios_to_run = (
        list(SCENARIOS.keys()) if args.scenario == "all" else [args.scenario]
    )
    for name in scenarios_to_run:
        if name not in SCENARIOS:
            print(f"Unknown scenario: {name}. Run --list to see options.")
            return 1

    # Load frame if provided — Pillow reads AVIF/JPEG/PNG transparently.
    # We encode to JPEG bytes since downstream vision calls expect JPEG.
    frame_bytes: bytes | None = None
    if args.frame:
        from io import BytesIO

        from PIL import Image

        img = Image.open(args.frame).convert("RGB")
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=90)
        frame_bytes = buf.getvalue()
        print(f"Loaded frame from {args.frame} ({img.size}, {len(frame_bytes)} bytes JPEG)")

    # Capture all stdout into a buffer when --report is set so we can write it
    # to a file verbatim. Simpler than threading a writer through every print.
    capture = io.StringIO() if args.report else None

    def _emit(text: str = "") -> None:
        print(text)
        if capture is not None:
            capture.write(text + "\n")

    # Redirect run_scenario's prints too
    async def _run():
        overall_start = time.monotonic()
        results = []
        for name in scenarios_to_run:
            metrics = await run_scenario(
                name, SCENARIOS[name], args.user_id, args.camera, frame_bytes
            )
            results.append(metrics)

        # Summary
        overall_ms = (time.monotonic() - overall_start) * 1000
        total_turns = sum(r["turn_count"] for r in results)
        total_errors = sum(r["errors"] for r in results)
        print(f"\n{'=' * 72}")
        print("Summary")
        print("=" * 72)
        print(f"Scenarios: {len(results)}  |  Turns: {total_turns}  |  Errors: {total_errors}")
        print(f"Wall time: {overall_ms:.0f}ms")
        for r in results:
            avg = r["total_ms"] / r["turn_count"] if r["turn_count"] else 0
            err = f" ({r['errors']} errors)" if r["errors"] else ""
            print(
                f"  {r['scenario']:20s}  {r['turn_count']} turns, "
                f"avg {avg:.0f}ms/turn, final_state={r['final_state']}{err}"
            )
        return total_errors

    if capture is not None:
        # Header
        header = (
            f"# Coaching Harness Report\n\n"
            f"- Timestamp: {datetime.now().isoformat(timespec='seconds')}\n"
            f"- User ID: `{args.user_id}`\n"
            f"- Camera: {'on (Camera Mode)' if args.camera else 'off (Voice Mode)'}\n"
            f"- Scenarios: {', '.join(scenarios_to_run)}\n\n"
            f"```\n"
        )
        capture.write(header)
        # Tee stdout: print to terminal AND capture
        class _Tee(io.StringIO):
            def write(self, s):
                sys.__stdout__.write(s)
                return super().write(s)

        tee = _Tee()
        with redirect_stdout(tee):
            total_errors = await _run()
        capture.write(tee.getvalue())
        capture.write("```\n")

        # Write to file
        if args.report == "auto":
            reports_dir = Path(__file__).parent.parent / "reports" / "coaching"
            reports_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            mode = "camera" if args.camera else "voice"
            report_path = reports_dir / f"{stamp}_{mode}.md"
        else:
            report_path = Path(args.report)
            report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(capture.getvalue())
        print(f"\n📝 Report written to: {report_path}")
    else:
        total_errors = await _run()

    return 1 if total_errors else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
