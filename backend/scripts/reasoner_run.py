#!/usr/bin/env python3
"""Run the Reasoning Multiplexer (offline) over the Visual QA labeled set — build order Step 2.

Reads labeled photos (Visual QA Sheet + Drive, or a local folder), runs A perception (gpt-4o) ->
B verdict (Sonnet 4.6, multimodal) -> C fit (Sonnet 4.6) per row, and PERSISTS a VerdictArtifact
keyed (session_id, turn_index). Three physical calls (board #350). Never touches a live turn.

Usage (from backend/):
  python -m scripts.reasoner_run --source sheet --limit 20 --user-id test_marcus
  python -m scripts.reasoner_run --source local --folder ../evals/reasoner/photos --utterance "how does this look"
  python -m scripts.reasoner_run --source sheet --user-ids test_marcus,test_theo   # A/B slice: one photo x N profiles
  python -m scripts.reasoner_run --source sheet --limit 5 --dry-run                 # no DB writes, print artifacts

Taste for C resolves per #350: an inline profile, then --user-id/--user-ids (users.taste_identity,
seeded by eura-profile-injection; ids start with test_), then VISUAL_QA_TASTE_JSON, else NULL —
NO placeholder is ever seeded. Seeded profiles also make the multi-profile A/B slice real. The
instrument READS the DB; the MCP writes it (no MCP dependency inside the instrument).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

# Allow `python -m scripts.reasoner_run` and `python scripts/reasoner_run.py` from backend/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.reasoner import artifact_to_dict, run_ab, run_c, store_artifact
from services.reasoner.data_sources.visual_qa_read import (
    LabeledRow,
    iter_local_folder,
    iter_sheet_rows,
)
from services.reasoner.schema import RawRef, SubjectBlock

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("reasoner_run")


def _subject_for(row: LabeledRow) -> SubjectBlock:
    return SubjectBlock(
        subject_type="worn_outfit",
        provenance="mms_photo",
        garments=[],  # perception fills these in
        occasion=row.occasion,
        utterance=row.utterance,
        raw_ref=RawRef(image_url=row.image_ref),
    )


def _profiles(args: argparse.Namespace) -> list[str | None]:
    """The seeded taste profiles to run each photo against (#350: the multi-profile A/B slice).
    --user-ids test_a,test_b runs the SAME photo across N profiles; --user-id is the single case;
    neither means one run with taste resolved from VISUAL_QA_TASTE_JSON (or NULL)."""
    if args.user_ids:
        return [u.strip() for u in args.user_ids.split(",") if u.strip()]
    return [args.user_id]


async def _run(args: argparse.Namespace) -> int:
    profiles = _profiles(args)
    if len(profiles) > 1:
        logger.info("multi-profile A/B slice: %d profiles x each photo -> %s", len(profiles), profiles)
    if not any(profiles) and not os.getenv("VISUAL_QA_TASTE_JSON"):
        logger.warning(
            "No --user-id/--user-ids and no VISUAL_QA_TASTE_JSON — C runs with NULL taste "
            "(lane-alignment unknown, no fixes taste_direction). Seed a test_ profile to exercise "
            "the taste half. No placeholder is ever seeded."
        )

    if args.source == "local":
        if not args.folder:
            logger.error("--source local requires --folder")
            return 2
        rows = list(iter_local_folder(args.folder, utterance=args.utterance))
    else:
        rows = list(iter_sheet_rows(limit=args.limit))

    ok = skipped = failed = 0
    for row in rows:
        if row.image_bytes is None:
            logger.warning("skip %s: no image bytes (download failed or missing)", row.session_id)
            skipped += 1
            continue
        # A+B run ONCE per photo (#352 Tier 2 / §11 cache); C reruns per profile.
        try:
            ab = await run_ab(row.image_bytes, _subject_for(row))
        except Exception:
            logger.exception("FAILED A+B for %s", row.session_id)
            failed += 1
            continue
        logger.info(
            "A+B %s | breaks=%s aesthetic=%s | B_know fired=%d/%d",
            row.session_id,
            len(ab.verdict.breaks),
            ab.verdict.aesthetic,
            len(ab.verdict.knowledge_fired),
            ab.verdict.knowledge_considered,
        )
        for profile in profiles:
            try:
                artifact = await run_c(
                    ab,
                    session_id=row.session_id,
                    turn_index=row.turn_index,
                    base_subject=_subject_for(row),
                    taste_identity=None,  # resolved in-pipeline: user_id -> users.taste_identity -> env
                    user_id=profile,
                )
            except Exception:
                logger.exception("FAILED C for %s (profile=%s)", row.session_id, profile)
                failed += 1
                continue

            fb = artifact.fit_block
            sub_ct = sum(1 for f in fb.fixes if f.source == "substitute_from_closet") if fb else 0
            logger.info(
                "  C [profile=%s] | disposition=%s fixes=%s(sub=%d) align=%s C_know=%d | diet_clean=%s",
                profile,
                artifact.derived.disposition,
                len(fb.fixes) if fb else 0,
                sub_ct,
                fb.direction_alignment.aligned if fb else None,
                len(fb.knowledge_fired) if fb else 0,
                not artifact.diet_audit.taste_in_verdict_room,
            )
            if args.dry_run:
                print(json.dumps(artifact_to_dict(artifact), indent=2, ensure_ascii=False))
            else:
                store_artifact(artifact)
            ok += 1

    logger.info("done: ok=%d skipped=%d failed=%d (dry_run=%s)", ok, skipped, failed, args.dry_run)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Run the Reasoning Multiplexer offline over labeled photos.")
    p.add_argument("--source", choices=["sheet", "local"], default="sheet")
    p.add_argument("--folder", help="local photo folder (with --source local)")
    p.add_argument("--utterance", help="utterance to attach to local photos", default=None)
    p.add_argument("--limit", type=int, default=None, help="max sheet rows to process")
    p.add_argument("--user-id", default=None, help="seeded test_ user for taste + closet (one profile)")
    p.add_argument("--user-ids", default=None, help="comma list of seeded test_ users -> multi-profile A/B slice")
    p.add_argument("--dry-run", action="store_true", help="do not persist; print artifacts")
    args = p.parse_args()
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
