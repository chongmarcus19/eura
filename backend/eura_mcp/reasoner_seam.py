"""Reasoner seam for the coaching fork (board #381 §1, §6).

The seam is the FIRST connection between the reasoner (A/B/C, script-only until now) and the
coaching layer. It runs A+B+C on a camera-turn photo and writes the verdict artifact onto
SessionState via set_verdict — the SAME state field the later Visual-QA MMS reroute will write, by
the same path, so the harness exercises exactly what prod will.

It is also a LATENCY INSTRUMENT (Marcus's addition): running the fork through eura-profile-injection
makes the A+B wait FELT on a real controller turn instead of costed on paper. A and B timings are
recorded SEPARATELY (blended says it's slow; separate says which one to fix) into a run artifact,
not only stdout, so a harness pass produces a latency record comparable across runs.

What the harness does NOT settle, so nobody over-reads it: run synchronously here and the harness
never exhibits the LATE-VERDICT RACE (prod may fire A+B off the voice hot path, so the verdict may
be absent on the very turn the user asks). The seam answers HOW LONG, not WHAT IF IT IS LATE — that
is a reroute-and-beyond question. Keep the timings so the sync-vs-async call is made on data.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# The run artifact: one JSON line per seam verdict, A and B latency kept apart. Lives with the rest
# of the reasoner eval surface. Not committed (data), created on first write.
_LATENCY_ARTIFACT = Path(__file__).resolve().parents[1] / "evals" / "reasoner" / "fork_seam_latency.jsonl"


def record_seam_latency(record: dict) -> None:
    """Append one seam latency record to the run artifact. Never raises — a broken artifact must not
    cost the turn."""
    try:
        _LATENCY_ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
        with _LATENCY_ARTIFACT.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:  # pragma: no cover — observability must not break the seam
        logger.warning("could not write seam latency artifact", exc_info=True)


async def compute_verdict_from_photo(
    photo: str,
    user_uuid: str,
    *,
    occasion: str | None = None,
    utterance: str = "",
    session_id: str = "seam",
) -> tuple[dict, int, int]:
    """Run A+B (once) then C (for this user) on `photo`, returning (artifact_dict, a_latency_ms,
    b_latency_ms). Taste for C resolves from the uuid user_id (the prod contract). Needs OPENAI +
    ANTHROPIC + DB creds — this is the live latency path; offline/canned scenarios use inject_verdict
    instead. A and B latencies come straight off the phase runs, already separate."""
    # Local import: the reasoner pulls the LLM clients; keep it off MCP-server startup.
    from services.reasoner import artifact_to_dict, run_ab, run_c
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        garments=[],
        occasion=occasion,
        utterance=utterance,
        raw_ref=RawRef(image_url=photo),
    )
    img = Path(photo).read_bytes()
    ab = await run_ab(img, subject)
    art = await run_c(ab, session_id=session_id, turn_index=0, base_subject=subject, user_id=user_uuid)
    a_ms = int(ab.perception_run.latency_ms)
    b_ms = int(ab.verdict_run.latency_ms)
    record_seam_latency(
        {
            "photo": Path(photo).name,
            "user_uuid": user_uuid,
            "session_id": session_id,
            "a_perception_ms": a_ms,
            "b_verdict_ms": b_ms,
            "breaks": len(ab.verdict.breaks),
        }
    )
    logger.info("[FORK_SEAM] verdict computed A=%dms B=%dms (kept separate)", a_ms, b_ms)
    return artifact_to_dict(art), a_ms, b_ms
