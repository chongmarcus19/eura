#!/usr/bin/env python3
"""Walk a persona through a coaching arc and show whether Eura actually coached.

    # on the box, where vLLM and the MCPs both live
    ~/eura-venv/bin/python -m harness.coach_drive --persona smoke_jordan
    ~/eura-venv/bin/python -m harness.coach_drive --persona smoke_jordan --cold --turns 8
    ~/eura-venv/bin/python -m harness.coach_drive --persona smoke_jordan --server sandbox

    # no vLLM, no MCP - proves the wiring without spending anything
    python -m harness.coach_drive --persona smoke_jordan --dry-run

WHY THIS EXISTS. coach_loop and coach_scorecard are libraries; something has to
pick a persona, open the MCP, run the turns and write the artifact. That is this,
and it is the same shape mart_drive.py and scripts/onboarding_drive.py already
use — one entrypoint, a real run, then a scorecard printed at the end rather than
a transcript nobody reads.

WARM vs COLD. WARM seeds `owns` and is the cheaper, easier condition. COLD seeds
nothing and is the real product test: she has to ask what he owns before she can
substitute from it. Run WARM first to prove the plumbing, then COLD for the
finding. `--cold` sets BOTH the seed and the persona brief, because setting one
without the other produces a transcript that looks like a bug and is not.

WHAT A RUN COSTS. Every turn is a real coaching turn through the real controller —
that is Eura's model spend, and it is the meter. The Qwen turns are free; they run
on the box's own GPU. So `--turns` is the dial that matters, not the persona.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .coach_loop import EuraMCP, SandboxMCP, run_coach_loop
from .coach_scorecard import score_coach_run
from .persona_driver import PersonaDriver
from .publish import publish_run, run_dir_name
from .scenario import ScenarioError, load_persona
from .vllm_client import VLLMClient

HERE = Path(__file__).resolve().parent
RUNS = HERE / "runs"

SERVERS = {"eura": EuraMCP, "sandbox": SandboxMCP}

#: Directions, not a script — Qwen phrases each one. They walk the arc the build
#: loop is graded on: state the occasion, let her propose, push back once, then
#: make her resolve it. A run longer than this reuses the last seed, which is
#: fine: by then the conversation carries itself.
DEFAULT_SEEDS = [
    "tell her what you're getting ready for and ask what to wear",
    "react to what she proposed — say what works and what doesn't feel like you",
    "push back on one piece she suggested, or tell her you don't own it",
    "ask her what you'd actually need to buy to make it work",
    "ask her to commit to one final version of the outfit",
]


class _ScriptedVLLM:
    """A stand-in persona for --dry-run.

    Cycles fixed lines so the loop, the seeding and the scorecard can all be
    exercised without a GPU or a network. It is NOT a persona — it does not read
    what Eura said — so a dry run says nothing about whether Qwen behaves
    sensibly. It says the plumbing is connected.
    """

    _REPLIES = (
        "hey, got a first date at a wine bar tonight — what should i wear",
        "yeah that works, but the boots feel like a lot for a wine bar",
        "i don't own a field jacket actually",
        "what would i need to buy to make that work?",
        "cool, lock it in — what's the final look",
        "thanks, that's what i'll go with",
    )

    def __init__(self) -> None:
        self._n = 0

    async def generate(self, messages: list[dict], max_tokens: int = 200,
                       temperature: float = 0.8) -> str:
        reply = self._REPLIES[self._n % len(self._REPLIES)]
        self._n += 1
        return reply


class _DryEura:
    """An MCP that answers without touching the controller, the DB or a model.

    Returns the real send_message SHAPE — `response` plus a `build_loop` block —
    because that shape is the thing most likely to be wrong, and a dry run whose
    fixture is invented from memory proves nothing. Compare against
    eura_mcp/build_loop.py:grade() if this ever drifts.
    """

    USER_PREFIX = "test_"

    def __init__(self) -> None:
        self._n = 0
        self.seeded: dict = {}

    async def spawn(self) -> list[str]:
        return ["reset", "set_profile", "send_message", "end_session"]

    async def reset(self, user_id: str) -> dict:
        return {"ok": True}

    async def set_profile(self, user_id: str, persona: dict) -> dict:
        self.seeded = dict(persona)
        return {"ok": True, "seeded": sorted(persona)}

    async def send_message(self, user_id: str, text: str, **kwargs: object) -> dict:
        self._n += 1
        return {
            "user_id": user_id,
            "response": f"(dry) turn {self._n}: navy blazer over the white oxford, dark indigo denim.",
            "intent": "coaching",
            "latency_ms": 0,
            "knowledge_fired": [],
            "build_loop": {
                "proposed_items": True,
                "named_specific": True,
                "asked_gap": self._n == 2,
                "camera_invite": {"invited": False, "soft": False},
                "capability_leak": False,
            },
        }

    async def end_session(self, user_id: str) -> dict:
        return {"ok": True}

    async def close(self) -> None:
        return None


async def drive(persona_ref: str, turns: int, cold: bool, server: str, dry_run: bool,
                out_dir: Path, seeds: list[str] | None, occasion: str, in_play: str,
                user_id: str, backend: Path | None, scripted_persona: bool = False,
                run_id: str = "") -> int:
    persona = load_persona(persona_ref)
    scenario = {k: v for k, v in (("occasion", occasion), ("in_play", in_play)) if v}

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    mode = "cold" if cold else "warm"
    # A remote trigger passes the run_id it already handed the caller, so the run
    # dir, the Drive folder and the handle are all one name — otherwise the log
    # (published under the handle) and the artifacts (published under a stamp)
    # land in two different Drive folders for one run.
    run_dir = out_dir / run_dir_name(run_id, f"{stamp}_coach_{persona.id}_{mode}")
    run_dir.mkdir(parents=True, exist_ok=True)

    # One flag drives both sides: what Eura is seeded with, and what the persona
    # believes she knows. Passing closet_known=not cold is the whole contract.
    # --scripted-persona is the cheap half of a live run: the MCP is REAL, only
    # the user's words are canned. It isolates the seam that has broken twice
    # (what the server returns and where the reply lives) from the half that
    # needs a GPU, so the shape can be proven on any machine before the box is
    # ever booked. It proves nothing about whether Qwen plays a person well.
    fake_user = dry_run or scripted_persona
    driver = PersonaDriver(
        persona,
        client=_ScriptedVLLM() if fake_user else VLLMClient(),
        scenario=scenario,
        closet_known=not cold,
    )

    run = None
    # The publish lives in a `finally` because the runs worth reading include the
    # ones that DIED: an MCP that will not spawn, a model that drops halfway. Those
    # used to leave their only record on a box that powers itself off 15 minutes
    # later, and `publish_run` skips Drive entirely when nothing was written, so a
    # dead run costs an index line rather than an empty folder.
    #
    # A dry run's artifacts are canned, so publishing them would put fiction in the
    # same Drive folder as real runs. --scripted-persona DOES publish: only the
    # user's words are canned there, Eura's half is a real metered call.
    try:
        if dry_run:
            mcp = _DryEura()
        else:
            mcp = SERVERS[server](backend_dir=backend) if backend else SERVERS[server]()
            await mcp.spawn()

        if not user_id:
            prefix = getattr(mcp, "USER_PREFIX", "test_")
            user_id = f"{prefix}coach_{persona.id}"

        try:
            run = await run_coach_loop(
                persona, driver, mcp, user_id,
                turns=turns, seeds=seeds or DEFAULT_SEEDS, scenario=scenario, cold=cold,
                out_path=run_dir / "run.json",
            )
        finally:
            close = getattr(mcp, "close", None)
            if close is not None:
                await close()

        (run_dir / "transcript.md").write_text(run.transcript(), encoding="utf-8")
        card = score_coach_run(run, owns=persona.owns)
        (run_dir / "scorecard.json").write_text(
            json.dumps(card.to_dict(), indent=2, default=str), encoding="utf-8")

        print()
        for t in run.turns:
            got = f"{len(t.eura)} chars" if t.eura else "NO REPLY"
            print(f"  turn {t.n}: {got}" + (f"  [{t.error}]" if t.error else ""))
        print()
        print(card.render())
        print()
        print(f"artifacts: {run_dir}")
        if run.errors:
            print(f"\n{len(run.errors)} error(s):")
            for e in run.errors[:10]:
                print(f"  - {e}")
            return 1
        return 0
    finally:
        if not dry_run:
            publish_run(run_dir, f"coach_{persona.id}_{mode}", kind="coach",
                        extra={"turns": len(run.turns) if run else 0, "server": server})


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--persona", required=True,
                    help="persona id, e.g. smoke_jordan (resolved under harness/personas/)")
    ap.add_argument("--turns", type=int, default=6,
                    help="coaching turns (default 6). EVERY turn is a real controller turn.")
    ap.add_argument("--cold", action="store_true",
                    help="do not seed `owns` — she has to ask. Sets the persona brief to match.")
    ap.add_argument("--server", choices=sorted(SERVERS), default="eura",
                    help="eura = eura-profile-injection (default), sandbox = eura-sandbox")
    ap.add_argument("--occasion", default="first date, wine bar", help="seeded occasion")
    ap.add_argument("--in-play", dest="in_play", default="figuring out a first date outfit",
                    help="seeded in_play")
    ap.add_argument("--seed", action="append", dest="seeds", default=None,
                    help="direction for a turn; repeatable, one per turn in order")
    ap.add_argument("--user-id", default="", help="override the test user id (prefix is enforced)")
    ap.add_argument("--backend", type=Path, default=None,
                    help="backend dir holding the MCP servers (default: ~/eura-repo/backend)")
    ap.add_argument("--out", type=Path, default=RUNS, help=f"artifact dir (default {RUNS})")
    ap.add_argument("--run-id", dest="run_id", default="",
                    help="name the run dir (and so the Drive folder) after a caller's run id")
    ap.add_argument("--dry-run", action="store_true",
                    help="no vLLM, no MCP — exercises the wiring and the scorecard only")
    ap.add_argument("--scripted-persona", action="store_true",
                    help="REAL MCP, canned user turns — proves the live seam without a GPU. "
                         "Every turn still costs a real coaching call.")
    args = ap.parse_args()

    try:
        return asyncio.run(drive(args.persona, args.turns, args.cold, args.server,
                                 args.dry_run, args.out, args.seeds, args.occasion,
                                 args.in_play, args.user_id, args.backend,
                                 args.scripted_persona, args.run_id))
    except ScenarioError as e:
        print(f"persona: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
