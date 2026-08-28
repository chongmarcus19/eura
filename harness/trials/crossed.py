"""A4 — separating four candidate mechanisms that all look identical from a transcript.

THE QUESTION. Five packs produced responses that read as templated. Four things could
produce that and they need opposite fixes:

  image determinism   the same image always yields the same response
  prompt templating   the same INTENT always yields the same response, whatever the image
  intent loss         the same IMAGE always yields the same response, whatever the intent
  rewriter collapse   two differently-worded generations flattened into one identical string

The grid separates the first three. The raw capture separates the fourth, and it is the one
no transcript can settle: Phase 0 established `scrub_phrase_tics` collapsing two different
model outputs into one string, so without the pre-rewriter line a prompt fix can be applied
to a rewriter defect. `rewrite.resp_raw` is captured per cell for exactly that.

INTENT LOSS IS THE GOVERNING DEFECT and this grid is what sizes it. W2 shipped the wiring
and the instrument; the per-act baseline that decides W2's SCOPE comes from here. If it says
75, W2 shrinks to focal_query and doubt.

FIVE IMAGES, NOT ONE. The original batch used three distinct images with one appearing in
four of five packs, so every finding that depended on cross-image variation was confounded.
That is the design flaw the plan named, and this is where it is corrected.

THE INTENTS ARE THE PLAN'S FIVE, VERBATIM. They are the exact utterances the round recorded
failing, so a cell that passes here is a symptom that stopped reproducing rather than a
paraphrase that never did.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from harness.trials.common import Checkpoint, TrialSession, _cell_count, check_not_dead, log, resolve_identity, verify_images

FOLDER = "Eura Visual QA (pipeline)"

#: Five distinct images from the outfit control pool. Every one is a real filename the
#: 2026-08-27 audit or the photo packs already read, so a cell here can be laid beside a
#: single-shot finding on the same picture rather than compared across two.
#: VERIFIED AGAINST THE FOLDER, not asserted from memory. The first version claimed these
#: were "real filenames the audit read" and two of the five did not exist in the pool:
#: `m3_athletic_cocktail_hour_fit_check_27` and `mens_smart_rose_day_date_outfit_27`. A4 run
#: trial-crossed-653bf0ee completed three images, hit four straight "no image named ..."
#: failures on the fourth, and the circuit breaker correctly aborted it. The claim was the
#: defect, not the breaker.
IMAGES = (
    "mens_casual_office_look_18",
    "mens_casual_military_surplus_casual_outfit_11",
    "mens_fit_issue_fit_check_for_coffee_date_53",
    "mens_casual_cocktail_hour_fit_check_27",
    "mens_casual_does_this_combination_work_09",
)

#: The plan's five intents, verbatim as the user said them.
INTENTS = (
    ("overall", "how does this look"),
    ("change", "what would you change"),
    ("focal", "and the shoes?"),
    ("doubt", "hm, i'm not sure about it"),
    ("reject", "let me try something else"),
)

#: `focal`, `doubt` and `reject` are FOLLOW-UPS by nature — "and the shoes?" as a cold
#: opening is a question about nothing. Each is preceded by one establishing turn carrying
#: the photo, and the MEASURED turn is the second one. Without this the grid would measure
#: five cold openings and call it intent adherence.
NEEDS_A_READ_FIRST = {"focal", "doubt", "reject"}
OPENER = "how does this look"


def plan(reps: int = 3, persona: str = "test_audit_jordan", images: int = 5) -> dict[str, Any]:
    """The grid, resolved without touching anything. PURE AND SYNCHRONOUS — see
    `latency.plan` for why: the MCP's dry-run path called `asyncio.run()` from inside the
    MCP's own loop, which made dry_run the one call that could not be made."""
    pool = list(IMAGES)[: max(1, images)]
    return {
        "trial": "A4_crossed_replay",
        "images": pool,
        "intents": [i for i, _ in INTENTS],
        **resolve_identity(persona),
        "reps_per_cell": reps,
        "planned_cells": len(pool) * len(INTENTS) * reps,
        # 8 turns per image per rep: two one-turn intents, three two-turn follow-ups.
        "planned_turns": len(pool)
        * reps
        * sum(2 if key in NEEDS_A_READ_FIRST else 1 for key, _ in INTENTS),
        "images_verified": verify_images(pool, FOLDER),
        "cells": [],
        "notes": [],
    }


async def run_crossed_replay(
    run_id: str = "",
    reps: int = 3,
    persona: str = "test_audit_jordan",
    images: int = 5,
    workdir: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """>=5 images x 5 intents x >=3 reps. Returns the summary; per-cell records on disk."""
    t0 = time.monotonic()
    doc: dict[str, Any] = plan(reps=reps, persona=persona, images=images)
    pool = doc["images"]
    workdir = workdir or Path(__file__).resolve().parent / "runs" / f"crossed_{int(time.time())}"

    if dry_run:
        doc["dry_run"] = True
        return doc

    # THE FILENAME IS THE RUN ID. A3 uploaded successfully and was unretrievable by every
    # discovery path CD had, because the box-side runner never knew the run_id the trigger
    # returned — the two halves picked names independently, so nothing could join them.
    # Uploading and being findable are different properties and only one was tested.
    run_filename = f"{run_id or 'crossed_replay_' + str(int(time.time()))}.json"

    ck = Checkpoint(workdir, "crossed_replay")
    session = TrialSession(persona)
    await session.open()
    total = len(pool) * len(INTENTS) * reps
    log(f"A4 crossed replay — {len(pool)} images x {len(INTENTS)} intents x {reps} reps = {total} cells")

    n = 0
    try:
        for image in pool:
            for key, utterance in INTENTS:
                for rep in range(1, reps + 1):
                    n += 1
                    # EVERY CELL IS A FRESH SESSION. A rep that inherits the previous cell's
                    # held verdict is measuring the wrong photo, and a rep that inherits the
                    # previous INTENT is measuring the consecutive-question cap rather than
                    # the intent under test.
                    await session.reset()

                    opener_cell = None
                    if key in NEEDS_A_READ_FIRST:
                        opener_cell = await session.say(OPENER, photo=image, folder=FOLDER)
                        measured = await session.say(utterance)
                    else:
                        measured = await session.say(utterance, photo=image, folder=FOLDER)

                    row = {
                        "image": image,
                        "intent": key,
                        "utterance": utterance,
                        "rep": rep,
                        "measured": measured,
                    }
                    if opener_cell is not None:
                        # KEPT, not discarded. The establishing turn is where the verdict was
                        # computed, so it carries OBSERVATION and the artifact the follow-up
                        # answers from — and "she gave a good read then ignored it" and "the
                        # read was thin" are different findings that look the same without it.
                        row["opener"] = opener_cell
                    doc["cells"].append(row)
                    check_not_dead(session)
                    ck.write(doc)
                    if n % 5 == 0 or n == total:
                        log(f"  {n}/{total} cells")

        doc["aborted"] = False
        doc["summary"] = _summarise(doc["cells"])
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
            doc["summary"] = _summarise(doc["cells"])
            ck.write(doc)
            doc["report_url"] = await ck.upload(session.board, run_filename)
            log(f"  aborted after {_cell_count(doc)} cells — partial results saved and uploaded")
        except Exception:  # noqa: BLE001 — a rescue that raises loses what it came to save
            log("  aborted; the partial rescue itself failed, results remain on disk")
        raise
    finally:
        await session.close()


def _summarise(cells: list[dict]) -> dict[str, Any]:
    """The three answers the plan asks for, plus the rewriter one.

    Reported as DISTINCT-RESPONSE COUNTS rather than as a verdict. "Does the same intent
    produce the same response across images" is answered by how many distinct strings the
    row holds — 1 means templated, N means it read the picture — and stating the count lets
    a reader disagree with the interpretation. A boolean would not.
    """
    by_intent: dict[str, set[str]] = {}
    by_image: dict[str, set[str]] = {}
    rewriter_collapsed = 0
    raw_captured = 0

    for c in cells:
        m = c.get("measured") or {}
        spoken = str(m.get("eura") or "").strip()
        if not spoken:
            continue
        by_intent.setdefault(c["intent"], set()).add(spoken)
        by_image.setdefault(c["image"], set()).add(spoken)
        raw = ((m.get("rewrite") or {}) if isinstance(m.get("rewrite"), dict) else {}).get("resp_raw")
        if isinstance(raw, str):
            raw_captured += 1
            # THE REWRITER QUESTION. Two cells whose RAW lines differ and whose SHIPPED lines
            # match is the collapse Phase 0 found, and it is invisible from the transcript.
            if raw.strip() and raw.strip() != spoken:
                rewriter_collapsed += 1

    return {
        # Same intent, different images. 1 distinct response = TEMPLATING.
        "distinct_responses_per_intent": {k: len(v) for k, v in sorted(by_intent.items())},
        # Same image, different intents. 1 distinct response = INTENT LOSS, the governing defect.
        "distinct_responses_per_image": {k: len(v) for k, v in sorted(by_image.items())},
        "cells_with_raw_capture": raw_captured,
        "cells_where_the_rewriter_changed_the_line": rewriter_collapsed,
        "reading": (
            "distinct_responses_per_intent == 1 means the same words came back whatever the "
            "photo (templating). distinct_responses_per_image == 1 means the same words came "
            "back whatever he asked (INTENT LOSS — the governing defect). Both at 1 means the "
            "response is a constant. Neither at 1 means the earlier finding was a "
            "three-image confound, and that is a valid outcome to report as a kill."
        ),
    }
