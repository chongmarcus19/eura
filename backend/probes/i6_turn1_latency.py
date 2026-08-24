"""I6 — WHERE THE 12 SECONDS GO ON COLD TURN 1.

    backend/.venv311/bin/python -m probes.i6_turn1_latency

The spec called turn 1 "a real UX problem" at ~11s. It is now worse than that: on
2026-08-22 three of six live scripted-persona runs answered turn 1 with "Sorry,
that's taking longer than expected", which is the `_HANDLER_TIMEOUTS` default of 15s
firing. A slow first turn is a UX problem; a first turn that sits close enough to its
own timeout that ordinary variance fails it outright is a correctness problem, and
that is the finding this probe exists to size.

WHAT IT MEASURES, and why it is not the harness. The harness records ONE number per
turn (`latency_ms`) and the controller logs a summary line, so "turn 1 took 12.2s"
was as far as attribution went. This times the stages separately against the real
controller, the real dev DB and real model calls, so the report can say which stage
to attack rather than guessing.

DELIBERATELY MEASURES THE DB BASELINE FIRST. The dev DB is remote (~325ms RTT) and
the pool serialises, so any DB-touching stage carries at least one round trip that
has nothing to do with this code. Reporting a stage as "slow" without subtracting
that is how a network hop gets optimised as if it were a query.

Read-only apart from creating a throwaway user row, which every harness run does too.
"""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TURN = "what should i wear for an important client meeting tomorrow"
RUNS = 3


class _Stage:
    """One timed stage, with its own name in the output."""

    def __init__(self, rows: dict, name: str):
        self.rows, self.name = rows, name

    async def __aenter__(self):
        self.t0 = time.monotonic()
        return self

    async def __aexit__(self, *exc):
        self.rows.setdefault(self.name, []).append((time.monotonic() - self.t0) * 1000)
        return False


async def _db_baseline(db) -> float:
    """One `SELECT 1`, so every other number can be read net of the network hop."""
    t0 = time.monotonic()

    def _q():
        with db.get_connection() as conn:
            conn.cursor().execute("SELECT 1")

    await asyncio.to_thread(_q)
    return (time.monotonic() - t0) * 1000


async def probe_once(rows: dict) -> None:
    from controller.intent_classifier import classify_intents
    from controller.mira_controller import MiraController

    user_id = str(uuid.uuid4())
    ctrl = MiraController(user_id=user_id)

    async with _Stage(rows, "db_select_1"):
        rows.setdefault("_db", []).append(await _db_baseline(ctrl.db))

    # Stage 1 — Tier 1 memory. Serial with intent classification today; the report's
    # first option is to overlap them.
    async with _Stage(rows, "tier1_memory"):
        await ctrl._ensure_tier1_loaded()

    # Stage 2 — intent classification. gpt-4o-mini unless the regex fast-path hits.
    async with _Stage(rows, "intent_classify"):
        await classify_intents(TURN)

    # Stage 3 — the whole turn, end to end, through the real entry point. Includes
    # the two stages above a SECOND time (they are inside it), which is the point:
    # the gap between this and the sum of its parts is the coaching call plus
    # knowledge selection plus the rewriter chain.
    ctrl2 = MiraController(user_id=str(uuid.uuid4()))
    async with _Stage(rows, "full_turn_cold"):
        await ctrl2.process_user_request(TURN)

    # Stage 4 — the SAME controller, second turn. Prompt cache warm, memory loaded,
    # session state live. The difference between this and stage 3 is what a cold
    # start actually costs.
    coaching_cold = _coaching_ms(ctrl2)
    if coaching_cold is not None:
        rows.setdefault("coaching_llm_cold", []).append(coaching_cold)

    async with _Stage(rows, "full_turn_warm"):
        await ctrl2.process_user_request("yeah that works")

    coaching_warm = _coaching_ms(ctrl2)
    if coaching_warm is not None:
        rows.setdefault("coaching_llm_warm", []).append(coaching_warm)


def _coaching_ms(ctrl) -> float | None:
    """The coaching model call's own duration, off whichever client made it.

    Read from the controller rather than timed here: the call happens several
    frames down inside the handler, and wrapping it from outside would time the
    handler, not the model.
    """
    for client in (getattr(ctrl, "_persona_llm", None), getattr(ctrl, "_coaching_read_llm", None)):
        ms = getattr(client, "last_call_ms", None)
        if ms is not None:
            return float(ms)
    return None


def _fmt(rows: dict) -> str:
    out = ["", "I6 — TURN-1 LATENCY ATTRIBUTION", "=" * 60, ""]
    baseline = statistics.median(rows.get("_db") or [0])
    out.append(f"  dev DB round trip (SELECT 1)   {baseline:7.0f} ms   <- subtract this from any DB stage")
    out.append("")
    for name in (
        "tier1_memory",
        "intent_classify",
        "coaching_llm_cold",
        "coaching_llm_warm",
        "full_turn_cold",
        "full_turn_warm",
    ):
        vals = rows.get(name) or []
        if not vals:
            continue
        out.append(
            f"  {name:<30} {statistics.median(vals):7.0f} ms   "
            f"(n={len(vals)}, min {min(vals):.0f}, max {max(vals):.0f})"
        )
    cold = rows.get("full_turn_cold") or [0]
    warm = rows.get("full_turn_warm") or [0]
    tier1 = rows.get("tier1_memory") or [0]
    intent = rows.get("intent_classify") or [0]
    out += [
        "",
        f"  cold-start premium             {statistics.median(cold) - statistics.median(warm):7.0f} ms",
        f"  serial memory + intent         {statistics.median(tier1) + statistics.median(intent):7.0f} ms",
        f"  ...if overlapped               {max(statistics.median(tier1), statistics.median(intent)):7.0f} ms",
        f"  ...saving                      {min(statistics.median(tier1), statistics.median(intent)):7.0f} ms",
        "",
        f"  handler timeout (fashion_question)  15000 ms",
        f"  headroom on a cold turn        {15000 - statistics.median(cold):7.0f} ms",
        "",
    ]
    return "\n".join(out)


async def main() -> int:
    rows: dict[str, list[float]] = {}
    for i in range(RUNS):
        try:
            await probe_once(rows)
        except Exception as e:  # a dead run still reports what it measured
            print(f"  run {i + 1} failed: {e}", file=sys.stderr)
    print(_fmt(rows))
    print(json.dumps({k: [round(x, 1) for x in v] for k, v in rows.items()}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
