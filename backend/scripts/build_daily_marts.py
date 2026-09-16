#!/usr/bin/env python3
"""Build the bounded daily Eura Mart candidate cohort."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def _run(args, db) -> dict:
    from services.mart.daily_refresh import build_candidate_for_user, build_daily_candidates, current_eura_day

    target = date.fromisoformat(args.eura_day) if args.eura_day else current_eura_day()
    if args.user_id:
        context = await asyncio.to_thread(db.get_mart_daily_context, args.user_id)
        if not context:
            return {"eligible": 0, "attempted": 0, "failed": 1, "reason": "user_not_found"}
        if args.dry_run:
            return {"eligible": 1, "attempted": 0, "user_id": args.user_id, "eura_day": str(target)}
        result = await build_candidate_for_user(args.user_id, db=db, target_day=target)
        return {"eligible": 1, "attempted": 1, result.status: 1, "result": result.__dict__}
    if args.dry_run:
        import utils.config as cfg

        rows = await asyncio.to_thread(
            db.list_daily_mart_candidates,
            target,
            args.limit,
            active_max_age_days=cfg.MART_ACTIVE_MAX_AGE_DAYS,
            recent_view_days=cfg.MART_RECENT_VIEW_DAYS,
            quiet_minutes=cfg.MART_REFRESH_QUIET_MINUTES,
        )
        reasons: dict[str, int] = {}
        for row in rows:
            reason = str(row.get("eligibility_reason") or "unknown")
            reasons[reason] = reasons.get(reason, 0) + 1
        return {"eligible": len(rows), "attempted": 0, "reasons": reasons, "eura_day": str(target)}
    return await build_daily_candidates(
        db=db,
        target_day=target,
        limit=args.limit,
        concurrency=args.concurrency,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--user-id")
    parser.add_argument("--limit", type=int, default=int(os.getenv("MART_DAILY_LIMIT", "20")))
    parser.add_argument("--concurrency", type=int, default=int(os.getenv("MART_DAILY_CONCURRENCY", "2")))
    parser.add_argument("--eura-day")
    args = parser.parse_args()

    import utils.config as cfg
    from services.storage.closet_db import ClosetDatabase

    if not args.dry_run and not cfg.EURA_DAILY_MART_REFRESH_ENABLED:
        print(json.dumps({"skipped": 1, "reason": "EURA_DAILY_MART_REFRESH_ENABLED is off"}))
        return 0
    if args.limit < 1 or args.concurrency < 1:
        parser.error("--limit and --concurrency must be positive")

    # FAIL LOUDLY on a half-configured retriever. This service ran from 2026-09-01 to 09-14 with no
    # Shopify Catalog credentials: every Catalog call failed, each need fell back to SerpAPI, and
    # the queued drops shipped 1-6 cards instead of 8 while every run exited 0. A candidate built
    # here is promoted on the user's next app open, so a broken run is worse than no run.
    from services.mart.retrieval.factory import retrieval_config_problems

    problems = retrieval_config_problems()
    if problems:
        print(json.dumps({"failed": 1, "reason": "retrieval_not_configured", "problems": problems}), file=sys.stderr)
        return 2

    db = ClosetDatabase()
    with db.mart_refresh_run_lock() as acquired:
        if not acquired:
            print(json.dumps({"skipped": 1, "reason": "overlapping_run"}))
            return 0
        summary = asyncio.run(_run(args, db))
    print(json.dumps(summary, sort_keys=True, default=str))
    attempted = int(summary.get("attempted") or 0)
    failed = int(summary.get("failed") or 0)
    return 1 if attempted and failed / attempted > float(os.getenv("MART_DAILY_FAILURE_FRACTION", "0.25")) else 0


if __name__ == "__main__":
    raise SystemExit(main())
