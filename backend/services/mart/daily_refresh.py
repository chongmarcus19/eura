"""Daily candidate generation and compare-and-set persistence for Eura Mart."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from contextlib import suppress
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from services.mart import mart_factory
from services.mart.persistence import ledger_for_storage

logger = logging.getLogger(__name__)
EURA_TZ = ZoneInfo("America/Chicago")


def current_eura_day(now: datetime | None = None) -> date:
    at = now or datetime.now(tz=EURA_TZ)
    if at.tzinfo is None:
        at = at.replace(tzinfo=EURA_TZ)
    return at.astimezone(EURA_TZ).date()


@dataclass(frozen=True)
class CandidateBuildResult:
    user_id: str
    status: str
    drop_id: str | None = None
    duration_ms: int = 0
    delta: dict[str, Any] | None = None
    external_calls: dict[str, int] | None = None
    reason: str | None = None


def _external_calls(ledger: dict[str, Any]) -> dict[str, int]:
    feed = ledger.get("feed") or {}
    meta = feed.get("standalone_meta") if isinstance(feed, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    return {
        "retrieval_search": int(meta.get("serp_calls") or 0),
        "retailer_link": int(meta.get("link_calls") or 0),
    }


async def build_candidate_for_user(
    user_id: str,
    *,
    db: Any,
    target_day: date | None = None,
    active_state: dict[str, Any] | None = None,
    baseline_revision: int | None = None,
    eligibility_reason: str | None = None,
) -> CandidateBuildResult:
    """Build outside a lock, then save only if the baseline revision is current."""
    started = time.monotonic()
    target = target_day or current_eura_day()
    if active_state is None or baseline_revision is None:
        context = await asyncio.to_thread(db.get_mart_daily_context, user_id)
        if not context or not isinstance(context.get("mart_state"), dict):
            return CandidateBuildResult(user_id, "skipped", reason="no_active_state")
        if isinstance(context.get("mart_candidate_state"), dict):
            return CandidateBuildResult(user_id, "already_claimed", reason="candidate_exists")
        active_state = context["mart_state"]
        baseline_revision = int(context.get("mart_input_revision") or 0)

    drop_id = str(uuid.uuid4())
    mart: Any | None = None
    external_calls: dict[str, int] = {}
    try:
        mart = await asyncio.to_thread(
            mart_factory.build_mart_for_user,
            user_id,
            db=db,
            state=active_state,
        )
        turn = await mart.commit_drop()
        delta = dict(turn.get("delta") or {})
        ledger = ledger_for_storage(mart)
        external_calls = _external_calls(ledger)
        unchanged = int(delta.get("new") or 0) == 0 and int(delta.get("dropped") or 0) == 0
        if unchanged:
            wrote = await asyncio.to_thread(
                db.record_unchanged_mart_attempt,
                user_id,
                baseline_revision,
                target,
                drop_id,
                delta,
            )
            status = "unchanged" if wrote else "stale_discarded"
        else:
            meta = dict(ledger.get("_eura_drop_meta") or {})
            meta.update(
                drop_id=drop_id,
                drop_date=target.isoformat(),
                baseline_input_revision=baseline_revision,
                eligibility_reason=eligibility_reason,
                delta=delta,
            )
            ledger["_eura_drop_meta"] = meta
            wrote = await asyncio.to_thread(
                db.save_mart_candidate_if_current,
                user_id,
                baseline_revision,
                target,
                drop_id,
                ledger,
                delta,
            )
            status = "built" if wrote else "stale_discarded"
        result = CandidateBuildResult(
            user_id=user_id,
            status=status,
            drop_id=drop_id,
            duration_ms=int((time.monotonic() - started) * 1000),
            delta=delta,
            external_calls=external_calls,
            reason=eligibility_reason,
        )
        logger.info("mart_daily_candidate_%s %s", status, asdict(result))
        return result
    except Exception as exc:
        if mart is not None:
            with suppress(Exception):
                external_calls = _external_calls(ledger_for_storage(mart))
        logger.error("mart_daily_candidate_failed user=%s", user_id[:8], exc_info=True)
        return CandidateBuildResult(
            user_id=user_id,
            status="failed",
            drop_id=drop_id,
            duration_ms=int((time.monotonic() - started) * 1000),
            external_calls=external_calls,
            reason=type(exc).__name__,
        )


async def build_daily_candidates(
    *,
    db: Any,
    target_day: date | None = None,
    limit: int = 100,
    concurrency: int = 2,
) -> dict[str, Any]:
    """Build a bounded eligible cohort; selection and generation stay injectable."""
    import utils.config as cfg

    target = target_day or current_eura_day()
    rows = await asyncio.to_thread(
        db.list_daily_mart_candidates,
        target,
        limit,
        active_max_age_days=cfg.MART_ACTIVE_MAX_AGE_DAYS,
        recent_view_days=cfg.MART_RECENT_VIEW_DAYS,
        quiet_minutes=cfg.MART_REFRESH_QUIET_MINUTES,
    )
    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def _one(row: dict[str, Any]) -> CandidateBuildResult:
        async with semaphore:
            return await build_candidate_for_user(
                str(row["user_id"]),
                db=db,
                target_day=target,
                active_state=row.get("mart_state"),
                baseline_revision=int(row.get("mart_input_revision") or 0),
                eligibility_reason=row.get("eligibility_reason"),
            )

    started = time.monotonic()
    results = await asyncio.gather(*(_one(row) for row in rows))
    summary: dict[str, Any] = {
        "eligible": len(rows),
        "attempted": len(results),
        "duration_ms": int((time.monotonic() - started) * 1000),
        "actual_external_calls_by_provider": {},
    }
    for result in results:
        summary[result.status] = int(summary.get(result.status) or 0) + 1
        for provider, count in (result.external_calls or {}).items():
            calls = summary["actual_external_calls_by_provider"]
            calls[provider] = int(calls.get(provider) or 0) + count
    logger.info("mart_daily_run_summary %s", summary)
    return summary
