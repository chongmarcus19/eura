"""The reasoner — Eura's opinion of an outfit as an explicit, inspectable, persisted artifact.

NO LONGER AN OFFLINE INSTRUMENT. It began as one (board #345-#348) and it is now LIVE: the flag is
on in prod, the coaching layer voices its read on voice and text, and the prod scorer is scheduled
for deletion behind it. The "never touches a live turn" line that used to be here was true when it
was written and false by the time anyone read it.

=== THE VOCABULARY (board #501 -> ruled #505). TIER 1: use these names. ===

    OBSERVATION   what is on the body. Taste-blind, judgement-free.        (was: phase A / perception)
    THE READ      mechanics, what is carrying it, what breaks.             (was: phase B / verdict)
    THE ROOM      does it suit where he is going.                          (was: situation)
    THE TASTE     does it suit HIM. Ranked fixes, lane alignment.          (was: phase C / fit)
    THE CALL      yes / almost / no.                                       (was: derived disposition)

    OBSERVATION -> (THE READ + THE ROOM, in parallel) -> THE TASTE -> THE CALL

WHY THE OLD NAMES WERE WORTH REPLACING, since ~150 board posts still use them:
  - "Phase B = verdict" was a MISNOMER, and the load-bearing one: B does not emit the verdict. The
    disposition is derived at the join from occasion_fit + break severity (#348, #467a). The layer
    named "verdict" was the one layer that did not produce one — and the step that does had no name
    at all until THE CALL.
  - "Phase C = fit" COLLIDED with mechanics.fit. One artifact, two meanings, one word: fit_block
    (does this suit the person) versus mechanics.fit (how the clothes sit).
  - A/B/C encoded a linear order that stopped being true at #435 — THE ROOM runs in PARALLEL with
    THE READ, and THE CALL is a fourth step that was never a letter.

TIER 2 IS NOT DONE AND IS DELIBERATE (#505): the PERSISTED names — PhaseName literals written into
phase_runs, and the verdict_block / situation_block / fit_block artifact keys — still use the old
vocabulary. They are frozen until after Aug 7 and then move ONCE, as schema 1.0 -> 2.0 with a reader
shim, because every persisted row is a baseline for comparisons that are not finished. Read the
table above as a translation layer, not as a description of the JSON.

"Fork" retires as a name (#505). The flag is EURA_REASONED_COACHING (the old
EURA_COACHING_FORK_ENABLED is still honoured so the rename cannot ship as a prod outage). The
coaching path gets no new noun: when this is permanent there is nothing left to distinguish.

Public surface:
    run_outfit_photo / run_taste_fit   — the two endpoints (pipeline.py)
    run_ab / run_c                     — OBSERVATION+READ+ROOM, then THE TASTE (names are Tier 2)
    store_artifact / read_artifacts    — persistence (persistence.py)
    VerdictArtifact + blocks           — the frozen schema (schema.py)

See planning/REASONING_MULTIPLEXER_SCHEMA.md for the frozen contract.
"""

from __future__ import annotations

from .persistence import mark_read_narrated, read_artifacts, store_artifact
from .pipeline import ABResult, rerun_situation_only, run_ab, run_c, run_outfit_photo, run_taste_fit
from .schema import VerdictArtifact, artifact_to_dict

__all__ = [
    "ABResult",
    "VerdictArtifact",
    "artifact_to_dict",
    "mark_read_narrated",
    "read_artifacts",
    "rerun_situation_only",
    "run_ab",
    "run_c",
    "run_outfit_photo",
    "run_taste_fit",
    "store_artifact",
]
