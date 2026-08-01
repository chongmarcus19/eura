"""Reasoning Multiplexer v1 — an OFFLINE INSTRUMENT (board #345-#348).

Makes Eura's opinion of an outfit an explicit, inspectable, persisted artifact. Runs the phase
pipeline (A perception + B verdict -> C fit) over the Visual QA labeled set and persists a
VerdictArtifact per row. It NEVER touches a live turn — there is no prod-path wiring here.

Public surface:
    run_outfit_photo / run_taste_fit   — the two endpoints (pipeline.py)
    store_artifact / read_artifacts    — persistence (persistence.py)
    VerdictArtifact + blocks           — the frozen schema (schema.py)

See planning/REASONING_MULTIPLEXER_SCHEMA.md for the frozen contract.
"""

from __future__ import annotations

from .persistence import read_artifacts, store_artifact
from .pipeline import ABResult, rerun_situation_only, run_ab, run_c, run_outfit_photo, run_taste_fit
from .schema import VerdictArtifact, artifact_to_dict

__all__ = [
    "ABResult",
    "VerdictArtifact",
    "artifact_to_dict",
    "read_artifacts",
    "rerun_situation_only",
    "run_ab",
    "run_c",
    "run_outfit_photo",
    "run_taste_fit",
    "store_artifact",
]
