#!/usr/bin/env python3
"""Walk a persona through N mart drops and show whether the feed listened.

    # on the box, where vLLM and the mart MCP both live
    ~/eura-venv/bin/python -m harness.mart_drive --persona smoke_jordan
    ~/eura-venv/bin/python -m harness.mart_drive --persona smoke_jordan --turns 5 --tier warm

    # no vLLM, no MCP - proves the wiring without spending anything
    python -m harness.mart_drive --persona smoke_jordan --dry-run

WHY THIS EXISTS. mart_loop and mart_scorecard are libraries; something has to
pick a persona, open the MCP, run the turns and write the artifact. That is this,
and it is the same shape scripts/onboarding_drive.py already uses for the
onboarding loop — one entrypoint, a real run, then a scorecard printed at the end
rather than a transcript nobody reads.

WHAT A RUN COSTS. Every drop is a real mart drop: product search and, when
`with_taste` is on, the taste judge. A 5-turn run is 5 drops. The Qwen turns are
free — they run on the box's own GPU. So the meter is the mart, not the persona,
and --turns is the dial that matters.

WHAT IT WILL NOT DO. Judge the products. The scorecard counts whether a stated
preference reached the next drop; whether the picks are any GOOD is a separate
question the mart's own taste judge already answers.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .mart_loop import MartMCP, run_mart_loop
from .mart_scorecard import score_mart_run
from .persona_driver import PersonaDriver
from .scenario import ScenarioError, load_persona
from .vllm_client import VLLMClient

HERE = Path(__file__).resolve().parent
RUNS = HERE / "runs"


class _ScriptedVLLM:
    """A stand-in persona for --dry-run.

    Cycles a fixed set of reactions so the loop, the parser and the scorecard can
    all be exercised without a GPU or a network. It is NOT a persona — it does not
    read the cards — and a dry run therefore says nothing about whether Qwen
    reacts sensibly. It says the plumbing is connected.
    """

    _REPLIES = ("less: {first}", "Too much of the same thing.", "save: {first}",
                "more: {first}", "Nothing here for me.")

    def __init__(self) -> None:
        self._n = 0

    async def generate(self, messages: list[dict], max_tokens: int = 200,
                       temperature: float = 0.8) -> str:
        text = messages[-1]["content"] if messages else ""
        first = ""
        for line in text.splitlines():
            line = line.strip()
            if line[:2].rstrip(".").isdigit() and "." in line:
                first = line.split(".", 1)[1].split("[")[0].strip()
                break
        reply = self._REPLIES[self._n % len(self._REPLIES)]
        self._n += 1
        return reply.format(first=first or "something")


async def drive(persona_ref: str, turns: int, tier: str, dry_run: bool,
                out_dir: Path, seeds: list[str] | None) -> int:
    persona = load_persona(persona_ref)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = out_dir / f"{stamp}_mart_{persona.id}"
    run_dir.mkdir(parents=True, exist_ok=True)

    driver = PersonaDriver(persona, client=_ScriptedVLLM() if dry_run else VLLMClient())

    if dry_run:
        mcp = _DryMart()
    else:
        mcp = MartMCP()
        await mcp.spawn()

    try:
        run = await run_mart_loop(
            persona, driver, mcp, turns=turns, tier=tier, seeds=seeds,
            out_path=run_dir / "run.json",
        )
    finally:
        close = getattr(mcp, "close", None)
        if close is not None:
            await close()

    card = score_mart_run(run)
    (run_dir / "scorecard.json").write_text(
        json.dumps(card.to_dict(), indent=2, default=str), encoding="utf-8")

    print()
    for t in run.turns:
        got = t.reaction.get("signal") or ("typed" if t.reaction.get("feedback") else "-")
        print(f"  turn {t.n}: {len(t.cards)} cards, reaction={got}"
              + (f"  [{t.error}]" if t.error else ""))
    print()
    print(card.render())
    print()
    print(f"artifacts: {run_dir}")
    if run.errors:
        print(f"\n{len(run.errors)} error(s):")
        for e in run.errors[:10]:
            print(f"  - {e}")
    return 0


class _DryMart:
    """A mart that returns plausible cards without touching the network."""

    _CARDS = [
        {"id": "a", "title": "Wool Chore Jacket", "brand": "Stussy", "price_cents": 24500},
        {"id": "b", "title": "Selvedge Denim Jeans", "brand": "Noah", "price": "$180"},
        {"id": "c", "title": "Pima Cotton Tee", "brand": "Buck Mason", "price": "$45"},
    ]

    def __init__(self) -> None:
        self._n = 0

    async def surface(self, **kwargs: object) -> dict:
        self._n += 1
        # Drop one card each turn so churn and honour are both non-trivial.
        return {"cards": self._CARDS[: max(1, len(self._CARDS) - (self._n - 1))]}


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--persona", required=True,
                    help="persona id, e.g. smoke_jordan (resolved under harness/personas/)")
    ap.add_argument("--turns", type=int, default=5,
                    help="mart drops (default 5). EVERY turn is a real drop.")
    ap.add_argument("--tier", default="cold", help="budget tier passed to mart_surface")
    ap.add_argument("--seed", action="append", dest="seeds", default=None,
                    help="direction for a turn; repeatable, cycled across turns")
    ap.add_argument("--out", type=Path, default=RUNS, help=f"artifact dir (default {RUNS})")
    ap.add_argument("--dry-run", action="store_true",
                    help="no vLLM, no MCP — exercises the wiring and the scorecard only")
    args = ap.parse_args()

    try:
        return asyncio.run(drive(args.persona, args.turns, args.tier,
                                 args.dry_run, args.out, args.seeds))
    except ScenarioError as e:
        print(f"persona: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
