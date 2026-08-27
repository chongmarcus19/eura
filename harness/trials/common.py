"""Shared machinery for the A3 and A4 trials.

WHY THE COACHING DOOR AND NOT THE INSPECT STAGES. `pipeline_audit` drives the six
`inspect_*` tools, which run the perception pipeline directly and return each stage's
output. That is the right instrument for "what did OBSERVATION say", and it is the wrong one
for both of these trials: the inspect tools do not go through `MiraController`, so they
produce no `latency_ms`, no `prewarm_ordering`, no rewriter capture and no spoken line. A3
measures what the user waits through and A4 needs the raw-vs-rewritten pair, and both of
those exist only on the real coaching turn.

So these drive `send_message(verdict_photo=...)` — the same door `coach_loop` uses, and the
same one production uses.

CHECKPOINTED AFTER EVERY CELL, for the reason `pipeline_audit.run` documents: a single
transient failure 60 cells into an 80-cell run must degrade one cell rather than lose the
whole batch. A trial that dies at cell 70 with nothing on disk has cost an hour of box time
and measured nothing.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from harness.coach_loop import EuraMCP, eura_text
from harness.pipeline_audit import personas as personas_mod
from harness.pipeline_audit.mcp_pipeline import BoardMCP, MCPToolError, ProfileMCP

#: Where results land. The same folder the audit writes to, so one place holds everything a
#: reader needs to reconstruct a round.
TRIALS_FOLDER = "Eura Coaching Audit"

#: Fields lifted off `send_message` for every cell. NAMED rather than wholesale: the result
#: also carries prompt excerpts and the assembled user message, which run to tens of
#: thousands of characters and would bury the signal in an artifact nobody then opens.
#:
#: `rewrite` is here for A4 specifically — `rewrite.resp_raw` is the model's line BEFORE the
#: post-generation chain, which is the whole point of the crossed replay: a prompt fix
#: applied to a rewriter defect is the failure it exists to prevent.
CELL_FIELDS = (
    "latency_ms",
    "reasoner_ms",
    "a_ms",
    "b_ms",
    "prewarm_ordering",
    "intent",
    "verdict",
    "rewrite",
    "knowledge_fired",
    "reference_cards",
)


def log(msg: str) -> None:
    print(msg, flush=True)


def _percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile on a sorted sample. No interpolation — a fractional
    millisecond is not a measurement anyone acts on, and the reader is comparing against
    integer baselines."""
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


def summarise(values: list[float]) -> dict[str, Any]:
    """median / p90 / p95 / n, which is what both trials report.

    NO MEAN. Board #8 ruling 3 settled this for word counts and the same argument holds
    harder for latency: the mean of a tailed distribution describes a run nobody had. A p90
    is the turn the user actually complains about.
    """
    clean = [float(v) for v in values if isinstance(v, (int, float))]
    if not clean:
        return {"n": 0, "median": None, "p90": None, "p95": None, "min": None, "max": None}
    return {
        "n": len(clean),
        "median": _percentile(clean, 0.50),
        "p90": _percentile(clean, 0.90),
        "p95": _percentile(clean, 0.95),
        "min": min(clean),
        "max": max(clean),
    }


class TrialSession:
    """One seeded persona and an open door to `send_message`.

    The persona is seeded ONCE per trial and reset between context conditions rather than
    between cells. Re-seeding every cell would make each one a cold session, which is the
    thing A3's cold/warm axis is trying to VARY rather than hold constant.
    """

    def __init__(self, persona_id: str) -> None:
        self.persona_id = persona_id
        self.user_id = f"{EuraMCP.USER_PREFIX}{persona_id}"
        self.eura = EuraMCP()
        self.profile = ProfileMCP()
        self.board = BoardMCP()

    async def open(self) -> None:
        await self.eura.spawn()
        await self.profile.spawn()
        await self.board.spawn()
        await self.reset()

    async def reset(self) -> None:
        """Back to a cold session. Between context conditions, not between reps — a reset
        mid-cell would silently turn a warm rep into a cold one."""
        try:
            await self.profile.reset(self.persona_id)
            await self.profile.set_profile(**personas_mod.seed_kwargs(self.persona_id))
        except MCPToolError as e:
            log(f"    seed failed: {e}")

    async def say(self, text: str, *, photo: str | None = None, folder: str | None = None) -> dict:
        """One turn. Returns the named fields plus what she said and how long it took.

        WALL CLOCK IS MEASURED HERE TOO, not only read off `latency_ms`. `latency_ms` times
        the coaching call; the wall clock includes photo resolution and the reasoner join,
        which is the half A3 is actually asking about. Reporting only the server's own number
        would answer a question nobody posed.
        """
        kwargs: dict[str, Any] = {}
        if photo:
            kwargs["verdict_photo"] = photo
            if folder:
                kwargs["photo_folder"] = folder
        t0 = time.monotonic()
        try:
            result = await self.eura.send_message(self.user_id, text, **kwargs)
        except MCPToolError as e:
            return {"said": text, "photo": photo or "", "error": str(e), "_failed": True}
        wall_ms = int((time.monotonic() - t0) * 1000)

        cell: dict[str, Any] = {"said": text, "photo": photo or "", "wall_ms": wall_ms}
        cell["eura"] = eura_text(result)
        if isinstance(result, dict):
            for key in CELL_FIELDS:
                if key in result:
                    cell[key] = result[key]
        return cell

    async def close(self) -> None:
        for client in (self.profile, self.board, self.eura):
            try:
                await client.close()
            except Exception:  # noqa: BLE001 — teardown must not mask a finished run
                pass


class Checkpoint:
    """Write-after-every-cell, and upload at the end.

    `pipeline_audit.run` calls this "not optional" and it is right: the first version of that
    loop let one transient stage error escape and lose the report, the manifest and every
    photo already completed.
    """

    def __init__(self, workdir: Path, name: str) -> None:
        self.path = workdir / f"{name}.json"
        self.workdir = workdir
        self.name = name
        workdir.mkdir(parents=True, exist_ok=True)

    def write(self, doc: dict) -> None:
        self.path.write_text(json.dumps(doc, indent=2, default=str), encoding="utf-8")

    async def upload(self, board: BoardMCP, filename: str) -> str | None:
        try:
            res = await board.save_local_file_to_drive(str(self.path), TRIALS_FOLDER, filename)
            return res.get("url") or res.get("link") or res.get("webViewLink")
        except MCPToolError as e:
            log(f"  upload failed: {e} (results remain at {self.path})")
            return None
