"""Persist + read VerdictArtifacts (§1, §11). The persistence IS the instrument.

Write path: store_artifact() inserts one row per phase-run keyed on artifact_id, with
(session_id, turn_index) as the non-unique logical key (re-runs accumulate for run comparison).
Read path: the offline harness reads persisted artifacts and never parses prose — it reads the
JSONB `artifact` back as a dict.

Uses the PUBLIC ClosetDatabase.get_connection() context manager; closet_db.py is not modified.
"""

from __future__ import annotations

from typing import Any

from psycopg2.extras import Json

from services.storage.closet_db import ClosetDatabase

from .config import FIT_PROMPT_VERSION, PERCEPTION_PROMPT_VERSION, VERDICT_PROMPT_VERSION
from .schema import VerdictArtifact, artifact_to_dict


def _prompt_version(artifact: VerdictArtifact) -> str:
    # Identifies the run for cross-run comparison (REDLINE 3). taste_fit is C-only.
    if artifact.endpoint == "taste_fit":
        return FIT_PROMPT_VERSION
    # READ THE VERSIONS OFF THE RUN, DO NOT RECOMPOSE THEM FROM CONFIG (board #586).
    #
    # This used to build the string from PERCEPTION_PROMPT_VERSION + VERDICT + FIT. After merge 1
    # the observation half runs on OBSERVATION_ROOM_PROMPT_VERSION, so the column would have
    # stamped "perc-1+..." on every row while "obsroom-1+..." was what actually ran. My merge broke
    # it and nobody could notice, because nothing wrote rows.
    #
    # A version column that lies is worse than no version column, because it will be believed —
    # and this one exists so run 3 and run 7 stay distinguishable during exactly the tuning we are
    # about to spend a week on. Composing from phase_runs makes it true BY CONSTRUCTION: it reports
    # the version each phase recorded at call time, so the next topology change cannot desync it.
    by_phase = {r.phase: r.prompt_version for r in (artifact.phase_runs or [])}
    parts = [by_phase.get(p) for p in ("perception", "verdict", "fit")]
    composed = "+".join(p for p in parts if p)
    return composed or f"{PERCEPTION_PROMPT_VERSION}+{VERDICT_PROMPT_VERSION}+{FIT_PROMPT_VERSION}"


def store_artifact(artifact: VerdictArtifact, db: ClosetDatabase | None = None) -> str:
    """Insert one artifact row. Returns its artifact_id."""
    db = db or ClosetDatabase()
    payload = artifact_to_dict(artifact)
    # No execution_score: board R3 deleted the field, and migration 056 (board #435 §3) drops the
    # now-dead column that 055 lifted. Historical rows keep their score inside the `artifact` JSONB.
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO verdict_artifacts (
                artifact_id, schema_version, session_id, turn_index, created_ts, endpoint,
                canonical, parent_artifact_id, read_narrated, disposition,
                prompt_version, user_id, frame_hash, artifact
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (artifact_id) DO NOTHING
            """,
            (
                artifact.artifact_id,
                artifact.schema_version,
                artifact.session_id,
                artifact.turn_index,
                artifact.created_ts,
                artifact.endpoint,
                artifact.canonical,
                artifact.parent_artifact_id,
                artifact.read_narrated,
                artifact.derived.disposition,
                _prompt_version(artifact),
                artifact.user_id,
                artifact.frame_hash,
                Json(payload),
            ),
        )
    return artifact.artifact_id


def read_artifacts(
    *,
    endpoint: str | None = None,
    canonical: bool | None = None,
    prompt_version: str | None = None,
    session_id: str | None = None,
    latest_per_turn: bool = False,
    db: ClosetDatabase | None = None,
) -> list[dict[str, Any]]:
    """Read persisted artifacts back as dicts (never parses prose).

    latest_per_turn: keep only the most recent run per (session_id, turn_index) — the Step-4
    scoring view. Otherwise returns every matching row (run history for provenance comparison).
    """
    db = db or ClosetDatabase()
    where: list[str] = []
    params: list[Any] = []
    if endpoint is not None:
        where.append("endpoint = %s")
        params.append(endpoint)
    if canonical is not None:
        where.append("canonical = %s")
        params.append(canonical)
    if prompt_version is not None:
        where.append("prompt_version = %s")
        params.append(prompt_version)
    if session_id is not None:
        where.append("session_id = %s")
        params.append(session_id)
    clause = (" WHERE " + " AND ".join(where)) if where else ""

    if latest_per_turn:
        sql = (
            "SELECT DISTINCT ON (session_id, turn_index) artifact "
            f"FROM verdict_artifacts{clause} "
            "ORDER BY session_id, turn_index, created_ts DESC"
        )
    else:
        sql = f"SELECT artifact FROM verdict_artifacts{clause} ORDER BY created_ts DESC"

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, tuple(params))
        return [row["artifact"] for row in cursor.fetchall()]


def mark_read_narrated(artifact_id: str, narrated: bool, db: ClosetDatabase | None = None) -> None:
    """Record whether this read was SPOKEN to the user as the rating (board #616/#618).

    A SECOND TOUCH, AND IT HAS TO BE. store_artifact runs in _run_verdict_once — the PREWARM — which
    is BEFORE anyone has decided whether to voice the read. Merge 2 would have moved the write onto
    the delivery beat where the answer already exists, which is why #588 could say "wire it in merge
    2" and mean one field; #610 ruled that seam out, so the write and the decision are on different
    beats and the answer arrives after the row.

    NOT by moving the write later, which is the tempting simplification and is wrong: #588
    deliberately writes reads that LOST the frame race, because recording only the reads that won
    "would give us a corpus that flatters the pipeline". Deferring the insert until narration would
    reintroduce exactly that.

    Same posture as store_artifact and for the same reason — a column added for observability must
    never be able to cost a user their coaching turn:
      * PK-keyed UPDATE, so it is a single index lookup on artifact_id (the primary key).
      * NEVER RAISES. Callers are on the voice path.
      * WARNING on failure, not debug (#588): a persistent failure here silently drops the signal
        while every turn still looks healthy.

    Idempotent-by-nature: the same artifact narrated once and marked twice lands the same value.
    """
    try:
        db = db or ClosetDatabase()
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE verdict_artifacts SET read_narrated = %s WHERE artifact_id = %s",
                (narrated, artifact_id),
            )
    except Exception as e:  # observability must never break a turn
        import logging

        logging.getLogger(__name__).warning(
            "[REASONER_PERSIST] read_narrated not recorded for %s: %s: %s", artifact_id, type(e).__name__, e
        )
