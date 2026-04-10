"""
Wear Signal Scheduler

Background service that infers "worn" signals from scheduled outfits.
When a user schedules an outfit for a date and that date passes, we assume
the outfit was worn with ~0.8 confidence (schedule-inferred, not explicit).

Runs daily, similar to data_retention_scheduler.
"""

import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from psycopg2.extras import Json, execute_values

from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)


class WearSignalScheduler:
    """Infers outfit wear events from past scheduled outfits."""

    # How far back to look for untracked scheduled outfits (avoid processing
    # ancient data on first run or after a long outage).
    LOOKBACK_DAYS = 14

    # Confidence score for schedule-inferred wear signals.
    # 0.8 = strong but not explicit (user scheduled it, didn't cancel).
    INFERRED_CONFIDENCE = 0.8

    def __init__(self, db: ClosetDatabase):
        self.db = db
        self.scheduler = BackgroundScheduler()
        self._running = False

    def start(self, run_at_hour: int = 4, day_of_week: str = "sun"):
        """
        Start the scheduler.

        Args:
            run_at_hour: Hour of day (0-23) to run (default: 4 AM)
            day_of_week: Day of week to run (default: 'sun' — weekly)
        """
        if self._running:
            logger.warning("Wear signal scheduler already running")
            return

        self.scheduler.add_job(
            func=self._process_scheduled_wears,
            trigger=CronTrigger(day_of_week=day_of_week, hour=run_at_hour, minute=0),
            id="wear_signal_inference",
            name="Infer wear signals from past schedules",
            replace_existing=True,
        )

        self.scheduler.start()
        self._running = True
        logger.info(f"Wear signal scheduler started (runs weekly on {day_of_week} at {run_at_hour}:00)")

    def stop(self):
        """Stop the scheduler."""
        if self._running:
            self.scheduler.shutdown()
            self._running = False
            logger.info("Wear signal scheduler stopped")

    def process_now(self) -> dict[str, int]:
        """Manually trigger processing (for testing or admin use)."""
        return self._process_scheduled_wears()

    def _process_scheduled_wears(self) -> dict[str, int]:
        """
        Find scheduled outfits on past dates that haven't been tracked as worn
        and create inferred wear records in outfit_generations.

        Returns:
            Dict with counts: {"processed": N, "created": N, "skipped": N}
        """
        logger.info("Starting wear signal inference...")

        result = {"processed": 0, "created": 0, "skipped": 0}

        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()

                today = datetime.now(timezone.utc).date()
                lookback_start = today - timedelta(days=self.LOOKBACK_DAYS)

                # Find scheduled outfits for past dates that don't already have
                # a 'worn' record in outfit_generations for the same user+outfit.
                cursor.execute(
                    """
                    SELECT
                        so.schedule_id,
                        so.user_id,
                        so.outfit_id,
                        so.scheduled_date,
                        so.occasion,
                        COALESCE(
                            ARRAY_AGG(oi.item_id) FILTER (WHERE oi.item_id IS NOT NULL),
                            ARRAY[]::UUID[]
                        ) AS item_ids
                    FROM scheduled_outfits so
                    LEFT JOIN outfit_items oi ON oi.outfit_id = so.outfit_id
                    WHERE so.scheduled_date >= %s
                      AND so.scheduled_date < %s
                      AND NOT EXISTS (
                          SELECT 1
                          FROM outfit_generations og
                          WHERE og.saved_outfit_id = so.outfit_id
                            AND og.user_id = so.user_id
                            AND og.user_action = 'worn'
                            AND og.action_at >= so.scheduled_date::timestamp
                            AND og.action_at < (so.scheduled_date::timestamp + interval '1 day')
                      )
                    GROUP BY so.schedule_id, so.user_id, so.outfit_id,
                             so.scheduled_date, so.occasion
                    ORDER BY so.scheduled_date ASC
                """,
                    (lookback_start, today),
                )

                rows = cursor.fetchall()
                result["processed"] = len(rows)

                # Build batch values, skipping rows with no items
                values = []
                for row in rows:
                    item_ids = [str(uid) for uid in (row["item_ids"] or [])]
                    if not item_ids:
                        result["skipped"] += 1
                        continue

                    context = {
                        "trigger": "schedule_inferred",
                        "confidence": self.INFERRED_CONFIDENCE,
                        "schedule_id": str(row["schedule_id"]),
                        "scheduled_date": str(row["scheduled_date"]),
                    }
                    if row.get("occasion"):
                        context["occasion"] = row["occasion"]

                    values.append(
                        (
                            row["user_id"],
                            Json(item_ids),
                            Json(context),
                            Json({"inferred": True, "confidence": self.INFERRED_CONFIDENCE}),
                            row["scheduled_date"],
                            row["scheduled_date"],
                            row["outfit_id"],
                        )
                    )

                if values:
                    execute_values(
                        cursor,
                        """
                        INSERT INTO outfit_generations (
                            user_id, outfit_items, generation_context,
                            outfit_metadata, shown_at,
                            user_action, action_at, saved_outfit_id
                        )
                        VALUES %s
                        """,
                        values,
                        template="(%s, %s, %s, %s, %s::timestamp, 'worn', %s::timestamp, %s)",
                    )
                    result["created"] = len(values)

                conn.commit()

            logger.info(
                f"Wear signal inference complete: "
                f"{result['processed']} schedules checked, "
                f"{result['created']} wear records created, "
                f"{result['skipped']} skipped"
            )

        except Exception as e:
            logger.error(f"Error during wear signal inference: {e}", exc_info=True)

        return result


# Global scheduler instance
_wear_signal_instance: WearSignalScheduler | None = None


def get_wear_signal_scheduler(db: ClosetDatabase | None = None) -> WearSignalScheduler:
    """Get or create the global wear signal scheduler instance."""
    global _wear_signal_instance

    if _wear_signal_instance is None:
        if db is None:
            db = ClosetDatabase()
        _wear_signal_instance = WearSignalScheduler(db)

    return _wear_signal_instance


def start_wear_signal_scheduler(db: ClosetDatabase | None = None, run_at_hour: int = 4):
    """Convenience function to start the scheduler."""
    scheduler = get_wear_signal_scheduler(db)
    scheduler.start(run_at_hour)
    return scheduler


def stop_wear_signal_scheduler():
    """Convenience function to stop the scheduler."""
    global _wear_signal_instance
    if _wear_signal_instance:
        _wear_signal_instance.stop()
        _wear_signal_instance = None
