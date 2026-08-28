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

    #: The pinned roster. A trial that names a persona this does not hold seeds NOTHING —
    #: which is how A3 ran 80 turns against a taste-less user and produced a checkpoint file
    #: of 80 identical errors. Resolved here so the failure is a refusal at startup rather
    #: than a clean-looking run of zero measurements.
    ROSTER = tuple(sorted(personas_mod.PERSONAS))

    def __init__(self, persona_id: str) -> None:
        if persona_id not in personas_mod.PERSONAS:
            raise ValueError(
                f"unknown persona {persona_id!r} — the roster is {', '.join(self.ROSTER)}. "
                "A3 run trial-latency-21b7b545 named 'jordan', which is not one of them; "
                "`reset` refused the slug, the seed never ran, and every turn came back "
                "'has no taste_identity'."
            )
        self.persona_id = persona_id
        #: RUN 1'S LESSON, ENCODED. trial-latency-21b7b545 produced a full 80-rep checkpoint
        #: file in which every rep was the same error. Degrading a cell is right; degrading
        #: eighty in a row is a broken run pretending to be a measured one, and it burned 25
        #: minutes of box time to say nothing.
        self.consecutive_failures = 0
        # THE ROSTER'S OWN user_id, not a prefix glued on here. `seed_kwargs` seeds under
        # `p["user_id"]`, so composing a different one would seed one user and talk to
        # another — the same slug-vs-identity mistake `pipeline_audit.run` reads
        # `resolved_uuid` to avoid.
        self.user_id = personas_mod.seed_kwargs(persona_id)["user_id"]
        self.eura = EuraMCP()
        self.profile = ProfileMCP()
        self.board = BoardMCP()

    async def open(self) -> None:
        await self.eura.spawn()
        await self.profile.spawn()
        await self.board.spawn()
        await self.reset()

    async def reset(self) -> None:
        """Back to a cold session, seeded.

        A FAILED SEED ABORTS THE TRIAL. It used to log and carry on, and that is precisely
        how A3 produced a full checkpoint file in which all 80 reps were the same error: an
        unseeded user cannot run a taste-bearing phase, so every turn failed and the run
        looked like a run. `pipeline_audit.run` refuses an empty photo pool for the same
        reason it gives out loud — "a run that measures nothing must not look like one that
        did".

        `reset` failing is tolerated; `set_profile` failing is not. A fresh user has nothing
        to clear, which is a non-event, but a profile that did not land means every
        measurement after it is void.
        """
        try:
            await self.profile.reset(self.persona_id)
        except MCPToolError as e:
            log(f"    reset (non-fatal, a fresh user has nothing to clear): {e}")
        try:
            await self.profile.set_profile(**personas_mod.seed_kwargs(self.persona_id))
        except MCPToolError as e:
            raise RuntimeError(
                f"seeding {self.persona_id!r} failed, so every measurement after this would "
                f"be taken against a taste-less user: {e}"
            ) from e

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
        except Exception as e:  # noqa: BLE001
            # BROADLY, NOT JUST MCPToolError. The single-cell verification fire died on
            # `mcp.shared.exceptions.McpError: Connection closed` — a TRANSPORT failure, not a
            # tool error — which walked past a MCPToolError-only guard and killed the trial on
            # rep 1, before the first checkpoint had been written. `pipeline_audit.run` wraps
            # every stage for the same reason it states: a single upstream error must degrade
            # its cell, not destroy the run.
            #
            # CancelledError is deliberately NOT caught: it derives from BaseException, and a
            # genuine cancellation must still cancel.
            self.consecutive_failures += 1
            return {
                "said": text,
                "photo": photo or "",
                "error": f"{type(e).__name__}: {e}",
                "_failed": True,
            }
        self.consecutive_failures = 0
        wall_ms = int((time.monotonic() - t0) * 1000)

        cell: dict[str, Any] = {"said": text, "photo": photo or "", "wall_ms": wall_ms}
        cell["eura"] = eura_text(result)
        if isinstance(result, dict):
            for key in CELL_FIELDS:
                if key in result:
                    cell[key] = result[key]
        return cell

    async def close(self) -> None:
        """Teardown. NEVER raises into the run, and `except Exception` was not enough.

        trial-latency-21b7b545 died here: `AsyncExitStack.aclose()` raised "Attempted to exit
        cancel scope in a different task than it was entered in", and the CancelledError that
        followed went straight past this guard — `CancelledError` derives from BaseException,
        not Exception, so the clause that was supposed to make teardown harmless caught the
        RuntimeError and let the cancellation through.

        REVERSE ORDER OF OPENING, and one guard each, so a stack that cannot unwind cleanly
        costs its own client and not the two after it.

        WHAT THIS DOES NOT DO is pretend the cancel-scope violation is fixed. It is not; it
        is contained. The results are checkpointed after every cell and uploaded BEFORE this
        runs, so the crash cost the exit code and nothing else — which is why the 80 reps of
        trial-latency-21b7b545 were still on disk to be read.
        """
        import asyncio as _asyncio

        for client in (self.board, self.profile, self.eura):
            try:
                await client.close()
            except (Exception, _asyncio.CancelledError) as e:  # noqa: BLE001
                log(f"    teardown ({type(client).__name__}): {type(e).__name__}: {e}")


def resolve_identity(persona_id: str) -> dict[str, Any]:
    """Who a trial WOULD seed, resolved without touching anything.

    THE DRY RUN HAS TO PROVE THE FIX, NOT MERELY NOT CONTRADICT IT (board #17). Before this
    the dry run reported `persona` and nothing else, so a dry run that would seed correctly
    and one that would not looked identical — which is the failure the seed abort had just
    fixed one level down, reappearing one level up. CD could not tell a fixed server from a
    stale one by reading the output, and was right not to fire on it.

    Never raises: an unknown persona is REPORTED here (`in_roster: False`, `would_seed:
    False`) rather than thrown, because the whole point of a dry run is to describe a bad
    configuration instead of dying on it. `TrialSession.__init__` is what refuses to run one.
    """
    known = persona_id in personas_mod.PERSONAS
    out: dict[str, Any] = {
        "persona": persona_id,
        "persona_in_roster": known,
        "roster": tuple(sorted(personas_mod.PERSONAS)),
    }
    if not known:
        out["resolved_user_id"] = None
        out["would_seed"] = False
        out["identity_note"] = (
            f"{persona_id!r} is not in the roster — `reset` would refuse the slug, the seed "
            "would never run, and every turn would come back 'has no taste_identity'. This is "
            "run trial-latency-21b7b545 exactly."
        )
        return out
    seed = personas_mod.seed_kwargs(persona_id)
    out["resolved_user_id"] = seed["user_id"]
    out["would_seed"] = bool(seed.get("taste_identity"))
    out["identity_note"] = (
        f"seeds {seed['user_id']!r} with a taste_identity before the first measured turn"
        if out["would_seed"]
        else f"{persona_id!r} is in the roster but carries no taste_identity — a taste-bearing "
        "phase cannot run against it"
    )
    return out


def _cell_count(doc: dict) -> int:
    """How many cells a run doc holds, whichever shape it is."""
    cells = doc.get("cells")
    if isinstance(cells, list):
        return len(cells)
    if isinstance(cells, dict):
        return sum(len(v) for v in cells.values() if isinstance(v, list))
    return 0


def verify_images(names: tuple[str, ...] | list[str], folder: str) -> dict[str, Any]:
    """Do these photos exist in the Drive folder? Answerable for free, before the box boots.

    THIS IS WHAT A4 NEEDED AND DID NOT HAVE. Two of the five crossed-replay images did not
    exist in the pool, the run completed three images, hit four straight "no image named ..."
    failures on the fourth, and the circuit breaker aborted it — correctly, 24 minutes in.
    The same question is answerable from a laptop in two seconds.

    Same argument `run_pipeline_audit` makes for refusing a folder that lists empty: the
    single check most worth paying nothing for. Drive being unreachable is REPORTED as
    `checked: False` rather than swallowed — saying "unchecked" is honest where saying "ok"
    would not be.
    """
    out: dict[str, Any] = {"folder": folder, "checked": False, "missing": [], "present": []}
    try:
        from harness.remote_mcp import drive_client

        pool = {i["name"] for i in drive_client.list_folder_images(folder)}
    except Exception as e:  # noqa: BLE001 — a laptop with no Drive creds still gets a grid
        out["note"] = f"could not list {folder!r}: {type(e).__name__}: {e}"
        return out
    out["checked"] = True
    for name in names:
        (out["present"] if any(n.startswith(name) for n in pool) else out["missing"]).append(name)
    if out["missing"]:
        out["note"] = (
            f"{len(out['missing'])} image(s) are not in {folder!r} — every cell using them "
            "would fail 'no image named ...', and five in a row stops the trial. This is A4 run "
            "trial-crossed-653bf0ee exactly."
        )
    return out


#: How many turns may fail back-to-back before a trial gives up. Small on purpose: a
#: transient blip is one or two, and anything past that is a broken configuration that will
#: not fix itself over the next seventy reps.
FAILURE_LIMIT = 5


def check_not_dead(session: "TrialSession") -> None:
    """Abort a trial that has stopped measuring. Raises; the caller does not catch it.

    The alternative is what run 1 did: keep going, write every failure to the checkpoint, and
    hand back a file that looks like results.
    """
    if session.consecutive_failures >= FAILURE_LIMIT:
        raise RuntimeError(
            f"{session.consecutive_failures} turns failed back-to-back — stopping rather than "
            "filling a checkpoint with identical errors. Read the last `error` in the run file; "
            "run trial-latency-21b7b545 failed this way for 25 minutes on an unseeded persona."
        )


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
