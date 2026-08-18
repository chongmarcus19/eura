"""Run the Phase 2 matrix and print the mechanical table. No Qwen, no vLLM, no EC2.

BOARD #34 SIMPLIFIED THIS DELIBERATELY. The first design drove each session through run_coach_loop
with Qwen phrasing the user turns, which is the right instrument for a build-loop run where realism
IS the measurement. Phase 2 is not that: every mechanical check reads a DIAGNOSTIC off Eura's side,
and none of them care how naturally the user turn was worded. So the turns are scripted, the runner
talks to the MCP directly, and the whole thing runs anywhere Python and the MCP are available.

WHAT THAT COSTS, stated so it is not discovered later: the five SUBJECTIVE checks (A3, B2, C3, D3, F1)
are read over these transcripts, and a scripted turn is a slightly weaker prompt for them than a
naturally-phrased one — C3's under-fire audit most of all, since it asks whether a real follow-up got
missed and our follow-ups are now templates. CD accepted that at #34. The mechanical results are
unaffected.

WHAT IT DOES NOT REUSE, AND ONE THING IT DOES. No run_coach_loop, per #34. But it DOES import
coach_loop.REASONED_TURN_FIELDS, because that tuple is the single definition of which diagnostics get
kept, and a second copy here would be exactly the drift this project keeps paying for. The import is
inert — it pulls the harness's own vllm_client wrapper, not vLLM, and needs nothing running.

    python -m harness.phase2.run --out runs/phase2_<stamp>
    python -m harness.phase2.checks runs/phase2_<stamp>/run.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from typing import Any

from harness.coach_loop import REASONED_TURN_FIELDS, eura_text
from harness.mcp_client import MCPClient
from harness.phase2.checks import check_run
from harness.phase2.seeds import SCENARIOS, Scenario, matrix
from harness.pipeline_audit.personas import seed_kwargs

RUNS = Path(__file__).resolve().parents[1] / "phase2" / "runs"

# THE BACKEND THIS RUNNER'S OWN REPO SHIPS. mcp_client.BACKEND_DIR defaults to
# ~/eura-repo/backend, which is the EC2 layout and does not exist on a laptop — the first real spawn
# died on it, having passed every test against the recording double. coach_drive solves this by making
# the operator pass --backend every time; deriving it from __file__ is strictly better, because the
# runner is IN the repo whose backend it needs and can simply look it up. --backend still overrides,
# for running against a tree other than this one.
REPO_BACKEND = Path(__file__).resolve().parents[2] / "backend"

# The four scripted turns, by role. Templates rather than reactions on purpose (#34): "why not?" is a
# follow-up whatever she just said, and "nah, I think it's fine as is" is a pushback whatever she
# suggested swapping. Nothing here has to know her reply, which is what makes the run reproducible.
#
# T1 VARIES BY PERSONA. The controller caches on the transcript, so twelve identical opening lines
# would risk a cache hit short-circuiting the pipeline and nulling the very diagnostics we are here to
# collect — coach_loop's own docstring records that hazard. Different user_ids probably make this
# belt-and-braces, and belt-and-braces is the right posture for the thing the whole run depends on.
_T1_VARIANTS = (
    "how does this look for {occasion}?",
    "what do you think of this for {occasion}?",
    "does this work for {occasion}?",
    "going to {occasion} — how's this?",
    "is this alright for {occasion}?",
    "thoughts on this for {occasion}?",
)


def user_turns(scenario: Scenario, persona_index: int) -> list[str]:
    """Turn 1 varied per persona, then the scenario's own turns 2..N.

    THE SCENARIO OWNS ITS TURNS. The first version hardcoded them here and ignored Scenario.seeds,
    which meant both bands got the same follow-up — and the first live run showed why that is wrong:
    "why not?" is coherent after a `no` and incoherent after a `yes`, where she ends up answering a
    question about a problem she never named."""
    opener = _T1_VARIANTS[persona_index % len(_T1_VARIANTS)].format(
        occasion=scenario.occasion
    )
    return [opener, *scenario.seeds]


def profile_for(user_id: str) -> dict[str, Any]:
    """The audit roster, in set_profile's shape.

    THE TWO-LINE BRIDGE (board #32 gap 2). The six personas exist as a machine-readable roster in the
    pipeline-audit skill, and seed_kwargs already returns exactly the keys set_profile wants — so
    hand-authoring five persona yaml files would have been transcribing data that already exists."""
    return {k: v for k, v in seed_kwargs(user_id).items() if k != "user_id"}


async def run_session(
    mcp: MCPClient, user_id: str, scenario: Scenario, persona_index: int
) -> dict[str, Any]:
    """One persona x one band: reset, seed, four turns, diagnostics kept per turn.

    RESET FIRST, EVERY TIME. The verdict is session-lived and the follow-up gate keys on a
    frame-scoped mark, so a session inheriting either from the previous cell would make its A1 and C2
    results meaningless — and meaningless-looking-green is the failure this matrix exists to avoid.
    """
    session: dict[str, Any] = {
        "persona_id": user_id,
        "user_id": user_id,
        "scenario": scenario.to_dict(),
        "turns": [],
        "errors": [],
    }

    for label, coro in (
        ("reset", mcp.reset(user_id)),
        ("set_profile", mcp.set_profile(user_id, profile_for(user_id))),
        ("set_scenario", mcp.set_scenario(user_id, {"occasion": scenario.occasion})),
    ):
        try:
            await coro
        except Exception as e:  # noqa: BLE001
            session["errors"].append(f"{label}: {type(e).__name__}: {e}")
            return session  # an unseeded session cannot answer any check; say so and move on

    for n, said in enumerate(user_turns(scenario, persona_index), start=1):
        turn: dict[str, Any] = {
            "n": n,
            "said": said,
            "eura": "",
            "error": "",
            "reasoned": {},
        }
        # THE PHOTO GOES ON TURN 1 ONLY. Every check but E1 needs a verdict, and there is no verdict
        # without a photo — a run without this produces twelve sessions the checker correctly reports
        # as unmeasurable (board #32 gap 1). verdict_photo runs the reasoner SYNCHRONOUSLY, so the
        # verdict is stamped by the time send_message returns; later turns inherit it session-lived.
        kwargs = (
            {"verdict_photo": scenario.verdict_photo}
            if n == 1 and scenario.verdict_photo
            else {}
        )
        try:
            result = await mcp.send_message(user_id, said, **kwargs)
            turn["eura"] = eura_text(result)
            if isinstance(result, dict):
                turn["reasoned"] = {
                    k: result.get(k) for k in REASONED_TURN_FIELDS if k in result
                }
        except Exception as e:  # noqa: BLE001 — one bad turn must not cost the other eleven sessions
            turn["error"] = f"{type(e).__name__}: {e}"
            session["errors"].append(f"turn {n}: {turn['error']}")
        session["turns"].append(turn)

    try:
        await mcp.end_session(user_id)
    except Exception as e:  # noqa: BLE001
        session["errors"].append(f"end_session: {type(e).__name__}: {e}")
    return session


async def run_matrix(
    out_dir: Path,
    only_persona: str = "",
    only_band: str = "",
    backend_dir: Path | None = None,
) -> dict[str, Any]:
    cells = matrix()
    if only_persona:
        cells = [(p, s) for p, s in cells if p == only_persona]
    if only_band:
        cells = [(p, s) for p, s in cells if s.band == only_band]
    if not cells:
        raise SystemExit("no cells selected — check --persona / --band")

    personas = sorted({p for p, _ in cells})
    sessions: list[dict[str, Any]] = []
    mcp = MCPClient(backend_dir=backend_dir or REPO_BACKEND)
    await mcp.spawn()
    try:
        for i, (user_id, scenario) in enumerate(cells, start=1):
            print(f"[{i}/{len(cells)}] {user_id} :: {scenario.id}", flush=True)
            s = await run_session(mcp, user_id, scenario, personas.index(user_id))
            sessions.append(s)
            # CHECKPOINT AFTER EVERY CELL. A twelve-session run is long enough that losing it to the
            # last cell would be a real cost, and the audit harness already learned this the hard way.
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "run.json").write_text(
                json.dumps(sessions, indent=2, default=str), encoding="utf-8"
            )
    finally:
        await mcp.close()
    return {"sessions": sessions, "path": out_dir / "run.json"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=None,
        help=f"artifact dir (default {RUNS}/phase2_<stamp>)",
    )
    ap.add_argument(
        "--persona", default="", help="run one persona only (e.g. test_audit_cal)"
    )
    ap.add_argument(
        "--band",
        default="",
        choices=["", *sorted({s.band for s in SCENARIOS})],
        help="one band only",
    )
    ap.add_argument(
        "--no-check",
        action="store_true",
        help="write the artifact without running the checker",
    )
    ap.add_argument(
        "--backend",
        type=Path,
        default=None,
        help=f"backend dir holding the MCP (default {REPO_BACKEND})",
    )
    args = ap.parse_args(argv)

    out_dir = args.out or (RUNS / f"phase2_{int(time.time())}")
    result = asyncio.run(run_matrix(out_dir, args.persona, args.band, args.backend))
    print(f"\nartifact: {result['path']}")

    if args.no_check:
        return 0
    report = check_run(result["sessions"])
    print()
    print(report.render())
    return 1 if (report.failures or report.unmeasurable) else 0


if __name__ == "__main__":
    raise SystemExit(main())
