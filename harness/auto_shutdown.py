"""Idle watchdog — shuts the box down when nothing has run for a while.

Runs from cron every 5 minutes.

SAFETY NOTE — deviation from the original sketch
------------------------------------------------
The sketch treated a MISSING activity marker as "assume active, don't shut
down". On a fresh boot /tmp is empty, so the marker never exists until the
first run — meaning a box that boots and is never used would never shut down,
which is exactly the bill this watchdog exists to prevent.

Inverted here: a missing marker is written on first sight and the countdown
starts from then. The box still gets a full idle window after boot, but an
unused box does eventually stop.

Also checks for an in-flight MCP subprocess, not just the orchestrator: the
orchestrator spawns `eura_mcp.server` as a child and a mid-run shutdown would
truncate a scenario.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

IDLE_MINUTES = 15
IDLE_MARKER = Path("/tmp/.harness_last_activity")
KEEP_UP_MARKER = Path("/tmp/.harness_keep_up")

# Any of these running means work is in flight.
#
# EVERY driver has to be listed. Two of them were missing until a coaching run
# exposed it: a coach run survived only BY ACCIDENT, because it holds an
# `eura_mcp.server` child that happened to match, while a MART run holds
# `mart_mcp.server` and matched nothing — so the box would have powered off
# under it at the 15-minute mark. An audit is 30-50 minutes and matched only
# through the same accident. A driver added here without a pattern is a run the
# box will kill halfway through, and the symptom is "SSH suddenly broke".
#
# NOTE the escaped dots. `pgrep -f` takes an ERE, so an unescaped
# "harness.orchestrator" matches "harness/orchestrator.py" too — which means a
# stray `vim harness/orchestrator.py`, a grep, or even this watchdog's own
# invocation line would read as "busy" and the box would never shut down.
# Anchor on the real invocation form instead: `-m harness.orchestrator`.
BUSY_PATTERNS = (
    r"-m harness\.orchestrator",
    r"-m harness\.pipeline_audit\.run",
    # A3/A4 (board #11). Without this the watchdog powers the box off 15 minutes into an
    # 80-minute latency trial and the symptom reads as "SSH suddenly broke, but the instance
    # says running". Caught by test_every_program_a_trigger_launches_is_one_the_watchdog_
    # calls_busy, which exists precisely because coach and mart both survived only by
    # accident before it.
    r"-m harness\.trials\.run",
    r"-m harness\.coach_drive",
    r"-m harness\.mart_drive",
    r"-m scripts\.onboarding_drive",
    r"-m harness\.publish",
    r"-m eura_mcp\.server",
)


def _pgrep(pattern: str) -> bool:
    """True if a live process other than us matches `pattern` (an ERE).

    The `--` is load-bearing: these patterns begin with "-m", and without an
    end-of-options marker pgrep parses that as a flag, exits non-zero, and this
    function reads the failure as "nothing running" — i.e. it would shut the box
    down mid-run. Failing in that direction is worse than never shutting down.
    """
    r = subprocess.run(["pgrep", "-f", "--", pattern], capture_output=True, text=True)
    if r.returncode not in (0, 1):
        # 0 = matches, 1 = no matches. Anything else is pgrep itself failing
        # (bad pattern, bad usage) — treat as busy so we never stop a live run.
        print(f"  pgrep error (rc={r.returncode}): {r.stderr.strip()[:200]} — assuming busy")
        return True
    if r.returncode != 0:
        return False

    import os

    me_pid = str(os.getpid())
    me_file = Path(__file__).name
    for pid in r.stdout.split():
        if not pid or pid == me_pid:
            continue
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="ignore")
        except OSError:
            continue  # process exited between pgrep and read
        if me_file in cmd:
            continue  # another copy of this watchdog — not real work
        return True
    return False


def is_busy() -> tuple[bool, str]:
    for pat in BUSY_PATTERNS:
        if _pgrep(pat):
            return True, pat
    return False, ""


def mark_active() -> None:
    """Called by the orchestrator to reset the idle countdown."""
    IDLE_MARKER.write_text(str(int(time.time())))


def idle_minutes() -> float:
    if not IDLE_MARKER.exists():
        # First sighting: start the clock now rather than treating unknown as
        # active forever (see module docstring).
        mark_active()
        return 0.0
    try:
        last = int(IDLE_MARKER.read_text().strip())
    except (ValueError, OSError):
        mark_active()
        return 0.0
    return (time.time() - last) / 60.0


def main() -> int:
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    if KEEP_UP_MARKER.exists():
        print(f"{ts} keep-up marker present — skipping shutdown check")
        return 0

    busy, pattern = is_busy()
    if busy:
        mark_active()
        print(f"{ts} busy ({pattern} running) — marking active")
        return 0

    idle = idle_minutes()
    print(f"{ts} idle for {idle:.1f} min (threshold {IDLE_MINUTES})")

    if idle >= IDLE_MINUTES:
        print(f"{ts} idle >= {IDLE_MINUTES} min — shutting down")
        subprocess.run(["sudo", "shutdown", "-h", "now"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
