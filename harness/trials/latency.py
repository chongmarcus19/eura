"""A3 — where the ~10.5s actually goes, measured rather than assumed.

THE DESIGN IS THE POINT. n=1 per condition cannot distinguish cold start from queueing from
connection reuse from context length, and the 8.4-13.9s spread the round opened with came
mostly from THE SAME IMAGE. So: identical image, identical prompt, 2x2 cells, >=20 reps
each, and report the tail rather than the mean.

FOUR THINGS HELD CONSTANT, each for a reason that has already bitten somebody.

  THE IMAGE. The spread that started this was within-image, so varying it would re-confound
  the exact thing the trial exists to separate.

  THE PROMPT. Same words every rep. A different utterance is a different intent, and after
  W2 a different intent is a different prompt assembly.

  THE OCCASION STRING. The occasion floor is CACHED ON IT (`run_ab`, Thread B): warm is
  free, cold costs 1-2s. A cold/warm axis that let the occasion vary would be measuring the
  floor cache and calling it cold start.

  THE PERSONA. Taste identity is injected into the coaching prompt, so a different persona
  is a different token count on the long pole.

WHAT VARIES IS TWO AXES.

  COLD vs WARM — cold resets the session before the rep, so nothing is cached anywhere;
  warm runs the rep against a session that has already completed one.

  SHORT vs LONG CONTEXT — long prepends filler turns so the coaching call carries a real
  conversation history. `PERSONA_RESPONSE_MAX_TOKENS` bounds the OUTPUT, not the input, and
  the input is what grows.

THE HEADLINE IS time_to_first_audio_ms AND IT IS NOT AVAILABLE HERE. The harness has no TTS
and no transport, so what this can honestly report is the server-side halves — the reasoner,
the coaching call, and the wall clock around both. That gap is REPORTED rather than papered
over with a proxy; A2's live instrumentation is what closes it, and pretending otherwise
would put a number in a report that no user ever waited through.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from harness.trials.common import (
    Checkpoint,
    TrialSession,
    _cell_count,
    check_not_dead,
    log,
    resolve_identity,
    summarise,
    verify_images,
)

#: The pinned image. From the outfit control pool, and the same one the photo packs use, so a
#: latency number here can be laid beside a behaviour finding from the same picture.
IMAGE = "mens_casual_office_look_18"
FOLDER = "Eura Visual QA (pipeline)"

#: The pinned utterance and occasion. See the module docstring for why both are constant.
PROMPT = "how does this look"
OCCASION = "dinner out tonight"

#: What "long context" means: turns sent BEFORE the measured one, to grow the history the
#: coaching call carries. Text-only on purpose — a photo in the filler would start a second
#: reasoner run and the cell would measure two looks.
FILLER = (
    "i've got dinner out tonight",
    "it's a nice place but not formal",
    "i usually go for navy or charcoal",
    "and i'd rather not wear a tie",
)

CELLS = (
    ("cold_short", True, False),
    ("cold_long", True, True),
    ("warm_short", False, False),
    ("warm_long", False, True),
)


def plan(reps: int = 20, persona: str = "test_audit_jordan") -> dict[str, Any]:
    """The grid, resolved without touching anything. PURE AND SYNCHRONOUS, deliberately.

    This was originally reachable only through the async runner, so the MCP's dry-run path
    called `asyncio.run()` — from inside the MCP's own running event loop, which raises
    "cannot be called from a running event loop" and made dry_run the one call that could
    not be made. A grid computation over module constants never needed a loop; making it
    async was the mistake, and wrapping the call in loop-detection gymnastics would have kept
    it.
    """
    return {
        "trial": "A3_latency",
        "image": IMAGE,
        "prompt": PROMPT,
        "occasion": OCCASION,
        **resolve_identity(persona),
        "reps_per_cell": reps,
        "cell_names": [name for name, _, _ in CELLS],
        "measured_turns": reps * len(CELLS),
        # MEASURED + FILLER + THE WARM PRIME. The prime is one turn per warm cell (it is what
        # makes "warm" true) and the cold resets cost no turn at all. Counted exactly, because
        # the ETA off this is what someone reads to decide whether the box has hung.
        "planned_turns": sum(
            reps * (1 + (len(FILLER) if long else 0)) + (0 if cold else 1)
            for _, cold, long in CELLS
        ),
        "images_verified": verify_images([IMAGE], FOLDER),
        "cells": {},
        "notes": [],
    }


async def run_latency_trial(
    run_id: str = "",
    reps: int = 20,
    persona: str = "test_audit_jordan",
    workdir: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """>=20 reps across 4 cells. Returns the summary; the full per-rep record is on disk."""
    t0 = time.monotonic()
    workdir = workdir or Path(__file__).resolve().parent / "runs" / f"latency_{int(time.time())}"
    doc: dict[str, Any] = plan(reps=reps, persona=persona)

    if dry_run:
        doc["dry_run"] = True
        return doc

    # THE FILENAME IS THE RUN ID. A3 uploaded successfully and was unretrievable by every
    # discovery path CD had, because the box-side runner never knew the run_id the trigger
    # returned — the two halves picked names independently, so nothing could join them.
    # Uploading and being findable are different properties and only one was tested.
    run_filename = f"{run_id or 'latency_trial_' + str(int(time.time()))}.json"

    ck = Checkpoint(workdir, "latency_trial")
    session = TrialSession(persona)
    await session.open()
    log(f"A3 latency trial — {len(CELLS)} cells x {reps} reps on {IMAGE!r}")

    try:
        for cell_name, cold, long_context in CELLS:
            rows: list[dict[str, Any]] = []
            log(f"  cell {cell_name} (cold={cold}, long={long_context})")
            for rep in range(1, reps + 1):
                # RESET PER REP ON THE COLD CELLS ONLY. A cold cell whose reps share a session
                # is a cold FIRST rep and 19 warm ones, which is the axis collapsing into
                # itself — and it would read as "cold is fast" rather than as a broken design.
                if cold:
                    await session.reset()
                elif rep == 1:
                    # Warm means "a session that has already completed a turn". Priming once
                    # is what makes that true; priming every rep would make it cold again.
                    await session.say(f"i've got {OCCASION}")

                if long_context:
                    for filler in FILLER:
                        await session.say(filler)

                cell = await session.say(PROMPT, photo=IMAGE, folder=FOLDER)
                cell.update(rep=rep, cell=cell_name, cold=cold, long_context=long_context)
                rows.append(cell)
                check_not_dead(session)
                doc["cells"][cell_name] = rows
                ck.write(doc)
                if rep % 5 == 0 or rep == reps:
                    log(f"    {rep}/{reps} (last wall {cell.get('wall_ms')}ms)")

            doc["cells"][cell_name] = rows

        doc["aborted"] = False
        doc["summary"] = _summarise_cells(doc["cells"])
        doc["notes"].append(
            "time_to_first_audio_ms is NOT in this report. The harness has no TTS and no "
            "transport, so the user-perceived wait cannot be measured from here — A2's live "
            "instrumentation is what closes that gap. Every number below is server-side."
        )
        ck.write(doc)
        url = await ck.upload(session.board, run_filename)
        doc["report_url"] = url
        doc["wall_seconds"] = round(time.monotonic() - t0, 1)
        return doc
    except BaseException as e:
        # AN ABORT MUST NOT THROW AWAY WHAT IT MEASURED. A4 run trial-crossed-653bf0ee had 49
        # of 75 cells — three complete images, enough to answer the templating and intent-loss
        # question — and the circuit breaker raised past the upload, so none of it reached
        # Drive. The breaker was right to fire; the design was wrong to lose the evidence.
        #
        # BaseException, because the breaker raises RuntimeError and a cancel-scope teardown
        # raises CancelledError, and both cost the same data. Re-raised after saving: this
        # captures the results, it does not swallow the failure.
        doc["aborted"] = True
        doc["abort_reason"] = f"{type(e).__name__}: {e}"
        try:
            doc["summary"] = _summarise_cells(doc["cells"])
            ck.write(doc)
            doc["report_url"] = await ck.upload(session.board, run_filename)
            log(f"  aborted after {_cell_count(doc)} cells — partial results saved and uploaded")
        except Exception:  # noqa: BLE001 — a rescue that raises loses what it came to save
            log("  aborted; the partial rescue itself failed, results remain on disk")
        raise
    finally:
        await session.close()


def _summarise_cells(cells: dict[str, list[dict]]) -> dict[str, Any]:
    """Per cell, and per phase within it.

    `wall_ms` is what a caller waited for the MCP round trip. `reasoner_ms` is the look and
    `latency_ms` is the coaching call; they are reported SEPARATELY and never summed,
    because the reasoner starts at frame arrival and the two can overlap — which is the
    ordering question A2 exists to answer and this trial deliberately does not assume.
    """
    out: dict[str, Any] = {}
    for name, rows in cells.items():
        ok = [r for r in rows if not r.get("_failed")]
        out[name] = {
            "reps": len(rows),
            "failed": len(rows) - len(ok),
            "wall_ms": summarise([r.get("wall_ms") for r in ok]),
            "reasoner_ms": summarise([r.get("reasoner_ms") for r in ok]),
            "coaching_ms": summarise([r.get("latency_ms") for r in ok]),
            # THE LABELS WERE SWAPPED AND CD READ THEM (board #19). `compute_verdict_from_photo`
            # returns a_ms = ab.perception_run.latency_ms, which is THREAD B (OBSERVATION+ROOM
            # merged), and b_ms = ab.verdict_run.latency_ms, which is THE READ. My first
            # version called a_ms "read_ms". Named off the phase they actually time now.
            "thread_b_ms": summarise([r.get("a_ms") for r in ok]),
            "read_ms": summarise([r.get("b_ms") for r in ok]),
            # TASTE, WHICH WAS UNREPORTED AND IS THE ANSWER TO THE CONCURRENCY QUESTION.
            # reasoner_ms wraps run_ab AND run_c; without this, "READ + ThreadB is near-
            # additive" has two readings — sequential with a small taste, or concurrent with a
            # large one — and the merge argument for W5 turns on which. Read off the artifact's
            # own phase_runs rather than a new timer, so it cannot disagree with the cost graph.
            "taste_ms": summarise([_phase(r, "fit") for r in ok]),
            # What reasoner_ms does NOT account for: gather overhead, the occasion floor call,
            # artifact assembly. Stated rather than left as a silent remainder.
            "reasoner_unattributed_ms": summarise(
                [
                    r["reasoner_ms"] - max(r.get("a_ms") or 0, r.get("b_ms") or 0) - (_phase(r, "fit") or 0)
                    for r in ok
                    if isinstance(r.get("reasoner_ms"), (int, float))
                ]
            ),
            # A3 / board #17 — CD's hypothesis for the cold-warm coaching spread: the cold
            # path pays the prompt-cache WRITE and the warm path takes the READ. The dead
            # run's logs showed prompt_assembly at ~126,000 chars with cache_read 16953 and
            # cache_write 10509, which would explain a 3-4s delta and is cheap to attack.
            #
            # RECORDED SO THE RUN CAN KILL IT. A story that fits is not evidence, and these
            # two numbers are the difference between confirming it and repeating it.
            "cache_read": summarise([_cache(r, "llm_cache_read") for r in ok]),
            "cache_write": summarise([_cache(r, "llm_cache_write") for r in ok]),
        }
    return out


def _phase(row: dict, name: str):
    """One phase's latency off the artifact's own `phase_runs`, or None.

    THE ARTIFACT, NOT A NEW TIMER. `phase_runs` is described in its own docstring as "the cost
    graph for free"; adding a second measurement of the same thing is how two numbers come to
    disagree about one call.
    """
    for p in (row.get("verdict") or {}).get("phase_runs") or []:
        if isinstance(p, dict) and p.get("phase") == name:
            return p.get("latency_ms")
    return None


def _cache(row: dict, key: str):
    """The cache counter off a rep's rewrite capture, or None.

    None rather than 0 on a provider that reports no cache: "this call had no cache" and
    "the cache was cold" are different facts, and averaging the first as zero would drag the
    second's median toward a number nobody paid.
    """
    rw = row.get("rewrite")
    return rw.get(key) if isinstance(rw, dict) else None
