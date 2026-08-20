"""Run one founder-review session end to end, and say what it cost.

    python -m harness.review_drive --persona test_audit_jordan --turns 6
    python -m harness.review_drive --dry-run          # shape check, no GPU, no Drive, no spend

Deliberately shaped like `coach_drive.py` — same dry-run escape hatch, same artifact layout, same
"print what happened" ending. A second runner that invented its own conventions would make two
runs impossible to compare, and comparing runs is the point.

WHAT IT PRINTS AT THE END, and why CD asked for it (#771): the token total, from the SAME numbers
the pipeline audit reads. A run that costs more than expected should say so at the end of that run
rather than being discovered a week later on a bill.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .coach_loop import EuraMCP
from .persona_driver import PersonaDriver
from .publish import publish_run
from .review_bank import AUDIT_POOL, Photo, PhotoBank
from .review_loop import ReviewRun, run_review_loop
from .scenario import Persona
from .vllm_client import VLLMClient

RUNS = Path(__file__).resolve().parent / "runs"

#: Directions, not a script — Qwen phrases every turn itself. Deliberately vague about the photo
#: beat: the persona decides what to ASK about what it is looking at, which is the exploratory
#: intent CD approved in #771. A seed that said "ask whether it suits the occasion" would be the
#: two-enum design wearing a different hat.
DEFAULT_SEEDS = [
    "open the conversation — say what you are getting dressed for",
    "",  # the photo turn: no steer at all, so what it asks is genuinely its own
    "react to what she said about it",
    "push back on one thing, or ask about something specific you own",
    "ask what you would change if you had to",
    "wrap up",
]


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def token_totals(run: ReviewRun) -> dict[str, Any]:
    """Sum the reasoner's OWN per-phase counts off the verdict artifacts.

    The key is `phase_runs`. The first version of this function read `runs`, which is what I
    ASSUMED the serialised name was — and because the dry-run fake was written to match my
    assumption rather than the schema, every offline test agreed with me and the first live run
    reported a confident `total=0`. Same shape as #767: validated against an interface I invented.
    A fake I author cannot falsify my belief about a structure I did not read.

    NO NEW INSTRUMENT. `PhaseRun` already carries phase / model / latency_ms / tokens_in /
    tokens_out / reasoning_tokens for every stage, and the artifact is now kept per turn — so the
    cost graph comes free with the reasoning we were already capturing. Building a second meter
    beside a working one is the thing CD explicitly warned against for the token round.

    Covers the REASONER only, and says so in `note`. The coaching call and the narrator are not
    PhaseRuns and are not counted here — reporting this as the run's whole bill would understate
    it, and a confidently wrong cost number is worse than an honestly partial one.
    """
    by_phase: dict[str, dict[str, int]] = {}
    tin = tout = think = 0
    for turn in run.verdict_turns:
        for pr in (turn.verdict or {}).get("phase_runs", []) or []:
            if not isinstance(pr, dict):
                continue
            phase = str(pr.get("phase") or "unknown")
            row = by_phase.setdefault(phase, {"tokens_in": 0, "tokens_out": 0, "reasoning_tokens": 0})
            for key in row:
                row[key] += int(pr.get(key) or 0)
            tin += int(pr.get("tokens_in") or 0)
            tout += int(pr.get("tokens_out") or 0)
            think += int(pr.get("reasoning_tokens") or 0)
    return {
        "tokens_in": tin,
        "tokens_out": tout,
        "reasoning_tokens": think,
        "total": tin + tout,
        "by_phase": by_phase,
        "note": "reasoner phases only — the coaching call and narrator are not PhaseRuns",
    }


def render_summary(run: ReviewRun, totals: dict[str, Any]) -> str:
    lines = [f"persona {run.persona_id}  ({'COLD' if run.cold else 'WARM'})  turns={len(run.turns)}"]
    if run.photo:
        lines.append(f"photo   {run.photo['name']}  [{run.photo.get('category')}]")
    else:
        lines.append("photo   NONE — text-only run, says nothing about her read")
    for t in run.turns:
        mark = " [PHOTO]" if t.photo else ""
        got = f"{len(t.eura)} chars" if t.eura else "NO REPLY"
        verdict = ""
        if t.photo:
            d = ((t.verdict or {}).get("derived") or {}).get("disposition")
            verdict = f"  verdict={d or 'MISSING'}"
        lines.append(f"  turn {t.n}{mark}: {got}{verdict}" + (f"  [{t.error}]" if t.error else ""))
    lines.append("")
    lines.append(
        f"tokens  in={totals['tokens_in']:,}  out={totals['tokens_out']:,}  "
        f"total={totals['total']:,}   ({totals['note']})"
    )
    for phase, row in sorted(totals["by_phase"].items(), key=lambda kv: -kv[1]["tokens_in"]):
        lines.append(f"    {phase:<14} in={row['tokens_in']:>7,}  out={row['tokens_out']:>6,}")
    return "\n".join(lines)


#: A real 1x1 PNG. Used only by --dry-run, and real rather than b"fake" so image_turn's PIL
#: decode, downscale and JPEG re-encode all actually run.
_DRY_PNG = __import__("base64").b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class _ScriptedVLLM:
    """A persona that needs no GPU. Proves the SHAPE of a run, nothing about realism."""

    async def generate(self, messages: list[dict], max_tokens: int = 200, temperature: float = 0.8) -> str:
        has_image = any(
            isinstance(m.get("content"), list) for m in messages if isinstance(m, dict)
        )
        return "here's what i've got on — does this work?" if has_image else "sounds good, what next?"


class _DryEura:
    """Eura, offline. Returns the same KEYS the real MCP does, including a verdict artifact with
    PhaseRuns, so the token accounting above is exercised rather than skipped in a dry run."""

    USER_PREFIX = "test_"

    def __init__(self) -> None:
        self.n = 0

    async def reset(self, user_id: str) -> dict:
        return {}

    async def set_profile(self, user_id: str, persona: dict[str, Any]) -> dict:
        return {}

    async def send_message(self, user_id: str, text: str, **kwargs: Any) -> dict:
        self.n += 1
        out: dict[str, Any] = {
            "response": f"(dry) turn {self.n}",
            "intent": "analyze_outfit",
            "knowledge_fired": [],
            "latency_ms": 0,
            "build_loop": {},
            "verdict_active": bool(kwargs.get("verdict_photo")),
        }
        if kwargs.get("verdict_photo"):
            out["verdict"] = {
                "derived": {"disposition": "almost"},
                "phase_runs": [
                    {"phase": "perception", "model": "dry", "tokens_in": 1000, "tokens_out": 200},
                    {"phase": "verdict", "model": "dry", "tokens_in": 3000, "tokens_out": 400,
                     "reasoning_tokens": 100},
                ],
            }
        return out

    async def end_session(self, user_id: str) -> dict:
        return {}


class _DryBank:
    """A pool with one photo, so a dry run exercises the photo path without touching Drive."""

    @staticmethod
    def pick(gender: str, key: str, category: str | None = None) -> Photo:
        return Photo(name="mens_casual_dry_run_01.jpg", drive_id="dry", link="",
                     category="mens_casual")


async def review_once(
    persona_id: str = "test_audit_jordan",
    *,
    turns: int = 6,
    photo_turn: int = 2,
    cold: bool = False,
    folder: str = AUDIT_POOL,
    dry_run: bool = False,
    out_dir: Path | None = None,
) -> ReviewRun:
    from .pipeline_audit.personas import gender_of, seed_kwargs

    seed = seed_kwargs(persona_id)
    persona = Persona(
        id=persona_id.replace("test_audit_", ""),
        taste_identity=seed.get("taste_identity"),
        known_facts=seed.get("known_facts"),
        colors=seed.get("colors"),
        owns=list(seed.get("owns") or []),
    )
    gender = gender_of(persona_id)

    run_dir = out_dir or (RUNS / f"{_stamp()}_review_{persona.id}_{'cold' if cold else 'warm'}")
    run_dir.mkdir(parents=True, exist_ok=True)

    photo = None
    # The publish is in a `finally`: a review that died mid-run is exactly the one
    # worth reading, and its artifacts used to sit on a box that powers itself off.
    # A dry run's photo and turns are canned, so publishing them would put fiction
    # in the same Drive folder as real runs.
    try:
        bank = _DryBank() if dry_run else PhotoBank.from_drive(folder)
        # Keyed on persona AND folder: the same persona drawing from two pools should not be pinned
        # to whichever photo happened to sort into the same slot in both.
        photo = bank.pick(gender, key=f"{persona_id}|{folder}")

        driver = PersonaDriver(
            persona,
            client=_ScriptedVLLM() if dry_run else VLLMClient(),
            scenario={},
            closet_known=not cold,
        )

        mcp: Any = _DryEura() if dry_run else EuraMCP()
        if not dry_run:
            await mcp.spawn()

        try:
            run = await run_review_loop(
                persona, driver, mcp, f"test_review_{persona.id}", photo,
                turns=turns, photo_turn=photo_turn, photo_folder=folder,
                seeds=DEFAULT_SEEDS, cold=cold, out_path=run_dir / "run.json",
                # A dry run must still WALK the photo turn, or it proves the shape of a run that is
                # not the one that will execute. These bytes are a valid 1x1 PNG so the downscale and
                # base64 path are genuinely exercised, not short-circuited.
                photo_bytes_fn=(lambda ph, fo: _DRY_PNG) if dry_run else None,
            )
        finally:
            close = getattr(mcp, "close", None)
            if close is not None:
                await close()

        (run_dir / "transcript.md").write_text(run.transcript(), encoding="utf-8")
        totals = token_totals(run)
        (run_dir / "tokens.json").write_text(json.dumps(totals, indent=2), encoding="utf-8")

        print()
        print(render_summary(run, totals))
        print()
        for n in run.notes:
            print(f"  note: {n}")
        for e in run.errors:
            print(f"  ERROR: {e}")
        print(f"\nartifacts: {run_dir}")
        return run
    finally:
        if not dry_run:
            publish_run(run_dir, f"review_{persona.id}_{'cold' if cold else 'warm'}", kind="review",
                        extra={"turns": turns, "photo": photo.name if photo else None})


def main() -> None:
    ap = argparse.ArgumentParser(description="One founder-review session against Eura.")
    ap.add_argument("--persona", default="test_audit_jordan")
    ap.add_argument("--turns", type=int, default=6)
    ap.add_argument("--photo-turn", type=int, default=2,
                    help="which turn carries the photo (default 2 — one turn of context first, so "
                         "the photo lands in a conversation rather than replacing it)")
    ap.add_argument("--cold", action="store_true", help="do not seed `owns`")
    ap.add_argument("--folder", default=AUDIT_POOL)
    ap.add_argument("--dry-run", action="store_true",
                    help="no GPU, no Drive, no spend — proves the shape only")
    args = ap.parse_args()

    asyncio.run(review_once(
        args.persona, turns=args.turns, photo_turn=args.photo_turn,
        cold=args.cold, folder=args.folder, dry_run=args.dry_run,
    ))


if __name__ == "__main__":
    main()
