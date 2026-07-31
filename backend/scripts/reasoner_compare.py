#!/usr/bin/env python3
"""Baseline-arm comparison (board #353): run the SAME photos through today's live coaching path
AND the reasoner, and emit a BLINDED, randomized comparison for Marcus to score.

Three columns when labels exist (founder label / today / reasoner); two otherwise. The two OUTPUT
columns are randomized per row and the reveal mapping is written to a separate file, so scoring is
blind to which column is which (methodological hygiene — CD #353).

Shape mismatch is NOT reconciled mechanically (that would recreate the prose-parser #346 rejected):
today's arm is prose, the reasoner arm is the structured label-view rendered to text. The comparison
is a human judgment of which column is closer to the label.

CONFOUND (#353): the analyze_outfit zero-fire means today's path may run knowledge-OFF while the
reasoner runs knowledge-ON. We capture knowledge_count on BOTH arms so the confound is visible in
the data, not hidden — if today fires 0 and the reasoner fires several, read the delta accordingly.

Usage (from backend/):
  python -m scripts.reasoner_compare --photos data/clothing_images/grey_fit.jpg \
     --profile test_rm_minimal --seed 7 --env C:/.../.env --out ../evals/reasoner/compare.jsonl
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.WARNING)


def _load_env(path: str) -> None:
    import os

    p = Path(path)
    if not p.exists():
        raise SystemExit(f"env file not found: {path}")
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k, v.strip().strip('"').strip("'"))


def _render_reasoner(art: dict) -> str:
    """The reasoner arm as text — the §7 label-view, so Marcus compares like against the label."""
    from scripts.reasoner_harness import label_view

    v = label_view(art)
    return (
        f"verdict: {v['verdict']}\n"
        f"direction: {v['direction_read']}\n"
        f"carrying it: {v['whats_carrying_it']}\n"
        f"occasion: {v['occasion_read']}\n"
        f"what breaks: {v['what_breaks']}\n"
        f"proportion: {v['proportion_note']}\n"
        f"aesthetic: {v['taste_directions']}\n"
        f"fix: {v['fix'] or '(enhancement, nothing broken)'}"
    )


async def _compare(args: argparse.Namespace) -> list[dict]:
    from services.reasoner import artifact_to_dict, run_ab, run_c
    from services.reasoner.schema import RawRef, SubjectBlock
    from services.storage.closet_db import ClosetDatabase

    puuid = None
    if args.profile:
        db = ClosetDatabase()
        with db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT user_id FROM users WHERE name = %s", (args.profile,))
            row = cur.fetchone()
            if row:
                puuid = str(row["user_id"])

    photos = [p.strip() for p in args.photos.split(",") if p.strip()]
    rng = random.Random(args.seed)
    rows: list[dict] = []
    for photo in photos:
        img = Path(photo).read_bytes()
        subject = SubjectBlock(
            subject_type="worn_outfit",
            provenance="camera",
            garments=[],
            utterance=args.utterance,
            raw_ref=RawRef(image_url=photo),
        )
        ab = await run_ab(img, subject)
        art = artifact_to_dict(
            await run_c(ab, session_id=Path(photo).name, turn_index=0, base_subject=subject, user_id=puuid)
        )
        reasoner_col = {
            "text": _render_reasoner(art),
            "knowledge_count": len(art.get("verdict_block", {}).get("knowledge_fired", []))
            + len(art.get("fit_block", {}).get("knowledge_fired", [])),
        }

        # Baseline arm — today's live coaching path. Best-effort: if it can't run here, record why.
        try:
            from services.visual_qa_service import evaluate_photo

            today = await evaluate_photo(img, args.utterance or "how does this look")
            today_col = {
                "text": f"score: {today.get('score')}\n{today.get('response', '')}",
                "knowledge_count": today.get("knowledge_count"),
                "knowledge_fired": today.get("knowledge_fired"),
            }
        except Exception as e:
            today_col = {"text": f"(baseline arm unavailable: {type(e).__name__}: {e})", "knowledge_count": None}

        # Blind: randomize which arm is column A vs B; record the reveal.
        arms = [("reasoner", reasoner_col), ("today", today_col)]
        rng.shuffle(arms)
        rows.append(
            {
                "photo": Path(photo).name,
                "label": None,  # founder label — filled when run over the Visual QA sheet
                "column_A": arms[0][1]["text"],
                "column_B": arms[1][1]["text"],
                "_reveal": {"column_A": arms[0][0], "column_B": arms[1][0]},
                "_knowledge": {
                    "reasoner": reasoner_col["knowledge_count"],
                    "today": today_col.get("knowledge_count"),
                },
            }
        )
    return rows


def main() -> int:
    p = argparse.ArgumentParser(description="Blinded baseline-vs-reasoner comparison (#353).")
    p.add_argument("--photos", required=True)
    p.add_argument("--profile", default=None, help="seeded test_ user for the reasoner arm")
    p.add_argument("--utterance", default=None)
    p.add_argument("--seed", type=int, default=0, help="blinding shuffle seed (recorded for reveal)")
    p.add_argument("--env", default="<repo>/backend/.env")
    p.add_argument("--out", default=None)
    args = p.parse_args()

    _load_env(args.env)
    rows = asyncio.run(_compare(args))
    # The blinded review sheet: photo + label + the two columns, WITHOUT the reveal.
    review = [{k: r[k] for k in ("photo", "label", "column_A", "column_B")} for r in rows]
    reveal = [{"photo": r["photo"], **r["_reveal"], "knowledge": r["_knowledge"]} for r in rows]
    print(
        json.dumps(
            {"review": review, "confound_knowledge": [r["_knowledge"] for r in rows]}, indent=2, ensure_ascii=False
        )
    )
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in review), encoding="utf-8")
        out.with_suffix(".reveal.json").write_text(json.dumps(reveal, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nwrote blinded review -> {out}  (reveal -> {out.with_suffix('.reveal.json')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
