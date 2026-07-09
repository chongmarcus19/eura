"""
PostgreSQL database client for Mira closet management.
Provides CRUD operations for users, closet items, and outfits.
"""

import logging
import os
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import psycopg2
import psycopg2.pool
from psycopg2.extras import Json, RealDictCursor

# Add backend to path for imports
backend_path = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_path))

from utils.config import DATABASE_CONFIG
from utils.image_utils import compress_image
from utils.perf import PerfTimer

logger = logging.getLogger(__name__)

# Module-level connection pool (shared across all ClosetDatabase instances)
_pool: psycopg2.pool.ThreadedConnectionPool | None = None
_pool_config: dict | None = None

# Track when each connection was last successfully used.
# Key: id(conn), Value: time.monotonic() timestamp.
# Only run SELECT 1 health check if connection has been idle > _HEALTH_CHECK_IDLE_THRESHOLD.
_conn_last_used: dict[int, float] = {}
_HEALTH_CHECK_IDLE_THRESHOLD = 30.0  # seconds


def _get_pool(config: dict) -> psycopg2.pool.ThreadedConnectionPool:
    """Get or create the shared connection pool."""
    global _pool, _pool_config
    if _pool is not None and not _pool.closed and _pool_config == config:
        return _pool
    if _pool is not None and not _pool.closed:
        _pool.closeall()
    logger.info("Creating database connection pool (minconn=2, maxconn=30)")
    # TCP keepalive options prevent Railway's proxy from silently killing idle connections.
    # keepalives_idle=60: send first probe after 60s idle (Railway kills at ~120-300s)
    # keepalives_interval=15: re-probe every 15s after first probe
    # keepalives_count=4: give up after 4 failed probes (~60s of no response)
    # statement_timeout=30s: prevent hung queries from blocking connections forever
    pool_config = {
        **config,
        "keepalives": 1,
        "keepalives_idle": 60,
        "keepalives_interval": 15,
        "keepalives_count": 4,
        "options": "-c statement_timeout=30000",
    }
    _pool = psycopg2.pool.ThreadedConnectionPool(minconn=2, maxconn=30, cursor_factory=RealDictCursor, **pool_config)
    _pool_config = config
    return _pool


def close_pool():
    """Close the shared connection pool. Call during app shutdown."""
    global _pool
    if _pool is not None and not _pool.closed:
        _pool.closeall()
        logger.info("Database connection pool closed")
        _pool = None


class ClosetDatabase:
    """Database client for Mira closet operations"""

    def __init__(self, config=None):
        """Initialize database client with connection config"""
        self.config = config or DATABASE_CONFIG

    @staticmethod
    def _getconn_with_timeout(pool, timeout: float = 5.0):
        """Get a connection from the pool, retrying for up to `timeout` seconds.
        Raises HTTPException 503 if the pool remains exhausted."""
        deadline = time.monotonic() + timeout
        interval = 0.1
        while True:
            try:
                return pool.getconn()
            except psycopg2.pool.PoolError:
                if time.monotonic() >= deadline:
                    from fastapi import HTTPException, status

                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Database connection pool exhausted, please try again",
                        headers={"X-Error-Code": "POOL_EXHAUSTED"},
                    )
                time.sleep(interval)
                interval = min(interval * 2, 0.5)

    @contextmanager
    def get_connection(self):
        """Context manager for database connections with automatic commit/rollback.
        Uses a shared ThreadedConnectionPool instead of opening a new connection each time.
        Validates connection health before use — if Railway's proxy killed it, we replace it.
        Retries for up to 5 seconds if the pool is exhausted.

        Optimization: only runs SELECT 1 health check if connection has been idle
        longer than _HEALTH_CHECK_IDLE_THRESHOLD (30s). Railway kills connections
        at ~120-300s, so 30s gives ample safety margin while eliminating 5-15ms
        overhead on frequently-used connections."""
        pool = _get_pool(self.config)
        conn = self._getconn_with_timeout(pool, timeout=5.0)
        try:
            # Health check: detect connections killed by Railway's proxy
            if conn.closed:
                _conn_last_used.pop(id(conn), None)
                pool.putconn(conn, close=True)
                conn = self._getconn_with_timeout(pool, timeout=5.0)
            else:
                last_used = _conn_last_used.get(id(conn), 0)
                idle_seconds = time.monotonic() - last_used
                if idle_seconds > _HEALTH_CHECK_IDLE_THRESHOLD:
                    try:
                        conn.cursor().execute("SELECT 1")
                        conn.commit()
                    except Exception:
                        _conn_last_used.pop(id(conn), None)
                        pool.putconn(conn, close=True)
                        conn = self._getconn_with_timeout(pool, timeout=5.0)
        except Exception:
            # If health check itself fails, try once more with a fresh connection
            try:
                _conn_last_used.pop(id(conn), None)
                pool.putconn(conn, close=True)
            except Exception:
                pass
            conn = self._getconn_with_timeout(pool, timeout=5.0)
        try:
            yield conn
            conn.commit()
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass  # Connection already dead — discard it below
            raise e
        finally:
            if conn.closed:
                _conn_last_used.pop(id(conn), None)
                try:
                    pool.putconn(conn, close=True)
                except Exception:
                    pass
            else:
                _conn_last_used[id(conn)] = time.monotonic()
                pool.putconn(conn)

    # ==================== USER OPERATIONS ====================

    def create_user(self, name: str, style_prefs: dict = None, color_prefs: dict = None) -> str:
        """Create a new user and return user_id.
        Note: style_prefs and color_prefs are stored in user_style_dna table via trigger."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO users (name)
                VALUES (%s)
                RETURNING user_id
            """,
                (name,),
            )
            user_id = str(cursor.fetchone()["user_id"])

            # If style_prefs provided, update user_style_dna
            if style_prefs or color_prefs:
                cursor.execute(
                    """
                    INSERT INTO user_style_dna (user_id, style_preferences, color_preferences, source)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (user_id) 
                    DO UPDATE SET 
                        style_preferences = EXCLUDED.style_preferences,
                        color_preferences = EXCLUDED.color_preferences,
                        updated_at = CURRENT_TIMESTAMP
                """,
                    (user_id, Json(style_prefs or {}), Json(color_prefs or {}), "manual"),
                )

            return user_id

    def get_user(self, user_id: str) -> dict | None:
        """Get user profile by ID"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE user_id = %s", (user_id,))
            result = cursor.fetchone()
            return dict(result) if result else None

    def get_mart_state(self, user_id: str) -> dict | None:
        """The user's persisted Mart ledger (Slice 1a, Option A: users.mart_state JSONB).

        Returns the serialized Mart.snapshot()["ledger"] (the stored DROP + feedback ledger),
        or None if the user has never opened Mart. Hydrates a Mart via Mart(state=...)."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT mart_state FROM users WHERE user_id = %s", (user_id,))
            row = cursor.fetchone()
            state = row.get("mart_state") if row else None
            return state if isinstance(state, dict) else None

    def save_mart_state(self, user_id: str, state: dict) -> bool:
        """Persist the Mart ledger (Mart.snapshot()["ledger"]) to users.mart_state. Last-write-
        wins for Slice 1a (single first-build write); Slice 2's feedback writes add row-level
        locking (§6 concurrency) when concurrent signal application lands.

        Returns False (+ warns) when no users row matched — otherwise a drop would be silently
        discarded and every open would rebuild it, burning SerpAPI/LLM (CD #294)."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE users SET mart_state = %s WHERE user_id = %s", (Json(state or {}), user_id))
            wrote = cursor.rowcount > 0
            if not wrote:
                logger.warning(f"save_mart_state: no users row for user_id={user_id[:8]} — drop not persisted")
            return wrote

    def get_user_style_preferences(self, user_id: str) -> dict | None:
        """Get user's style and color preferences from user_style_dna table"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT style_preferences, color_preferences, dislikes_constraints,
                       source, item_count, confidence
                FROM user_style_dna
                WHERE user_id = %s
            """,
                (user_id,),
            )
            result = cursor.fetchone()
            return dict(result) if result else None

    def update_user(self, user_id: str, name: str = None, style_prefs: dict = None, color_prefs: dict = None) -> bool:
        """Update user profile.
        Note: style_prefs and color_prefs are stored in user_style_dna table."""
        updates = []
        params = []

        if name:
            updates.append("name = %s")
            params.append(name)

        # Update user_style_dna if style/color prefs provided
        if style_prefs is not None or color_prefs is not None:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    INSERT INTO user_style_dna (user_id, style_preferences, color_preferences, source)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (user_id) 
                    DO UPDATE SET 
                        style_preferences = COALESCE(EXCLUDED.style_preferences, user_style_dna.style_preferences),
                        color_preferences = COALESCE(EXCLUDED.color_preferences, user_style_dna.color_preferences),
                        updated_at = CURRENT_TIMESTAMP
                """,
                    (
                        user_id,
                        Json(style_prefs) if style_prefs is not None else None,
                        Json(color_prefs) if color_prefs is not None else None,
                        "manual",
                    ),
                )

        if not updates:
            return True  # Return True if style/color prefs were updated

        params.append(user_id)
        query = f"UPDATE users SET {', '.join(updates)} WHERE user_id = %s"

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return cursor.rowcount > 0

    def update_style_preferences(self, user_id: str, updates: dict) -> bool:
        """Partially update user's style_preferences JSONB in user_style_dna.

        Merges `updates` into existing style_preferences without overwriting
        other keys. Creates the row if it doesn't exist.
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO user_style_dna (user_id, style_preferences, source)
                VALUES (%s, %s, 'manual')
                ON CONFLICT (user_id)
                DO UPDATE SET
                    style_preferences = user_style_dna.style_preferences || %s,
                    updated_at = CURRENT_TIMESTAMP
            """,
                (user_id, Json(updates), Json(updates)),
            )
            return cursor.rowcount > 0

    # ==================== TASTE LEDGER OPERATIONS ====================

    @staticmethod
    def _deep_merge_taste(existing: dict, incoming: dict) -> dict:
        """Deep-merge taste data: append to lists (deduplicated), merge dicts.

        Unlike JSONB || which replaces top-level keys, this preserves
        accumulated list entries (items, attributes, avoids) and merges
        dict entries (stated_reasons).
        """
        result = dict(existing) if existing else {}
        for key, value in incoming.items():
            if key not in result:
                result[key] = value
            elif isinstance(value, list) and isinstance(result[key], list):
                # Append and deduplicate, preserving order
                merged = list(result[key])
                try:
                    seen = set(result[key])
                    for item in value:
                        if item not in seen:
                            merged.append(item)
                            seen.add(item)
                except TypeError:
                    # Unhashable items (dicts) — fall back to O(n²) dedup
                    for item in value:
                        if item not in merged:
                            merged.append(item)
                result[key] = merged
            elif isinstance(value, dict) and isinstance(result[key], dict):
                # Recursive merge for nested dicts (e.g. stated_reasons)
                result[key] = {**result[key], **value}
            else:
                # Scalar or type mismatch: incoming wins
                result[key] = value
        return result

    @staticmethod
    def _count_taste_signals(*ledgers: dict) -> int:
        """Count distinct taste signals across the merged ledger dicts.

        A "signal" is one leaf preference value in the merged ledger:
          - each element of a list field (e.g. color_preferences.gravitates_toward,
            dislikes_constraints.attributes, style_preferences.silhouette_preferences)
          - each scalar field (fit_preference, style_notes)
          - each leaf inside a nested dict (formality_range.low/high, one per
            stated_reasons entry)
        counts once. Empty/None leaves count zero.

        Because it is a pure function of the *merged* content (which is already
        deduplicated by _deep_merge_taste), re-writing an unchanged payload yields
        the same count — item_count is therefore idempotent under reconnect churn,
        and grows by exactly one when one new distinct signal is appended.
        """

        def count_leaves(value) -> int:
            if isinstance(value, list):
                return len(value)
            if isinstance(value, dict):
                return sum(count_leaves(v) for v in value.values())
            return 1 if value not in (None, "", []) else 0

        total = 0
        for ledger in ledgers:
            if isinstance(ledger, dict):
                for v in ledger.values():
                    total += count_leaves(v)
        return total

    def upsert_taste_extraction(self, user_id: str, extraction: dict) -> bool:
        """Merge LLM-extracted preferences into user_style_dna.

        Uses read-merge-write with _deep_merge_taste to correctly APPEND
        to list fields (items, attributes, avoids) and MERGE dict fields
        (stated_reasons). Plain JSONB || would replace these, causing
        silent data loss on accumulated taste signals.

        Bumps item_count and confidence on each successful upsert.
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()

            # Read existing row for deep merge (FOR UPDATE prevents concurrent
            # extraction races from silently overwriting each other's merges)
            cursor.execute(
                """
                SELECT style_preferences, color_preferences, dislikes_constraints
                FROM user_style_dna WHERE user_id = %s
                FOR UPDATE
            """,
                (user_id,),
            )
            row = cursor.fetchone()

            existing_style = dict(row["style_preferences"]) if row and row["style_preferences"] else {}
            existing_color = dict(row["color_preferences"]) if row and row["color_preferences"] else {}
            existing_dislikes = dict(row["dislikes_constraints"]) if row and row["dislikes_constraints"] else {}

            # Build merged values
            has_changes = False

            # color_preferences: deep merge (appends to avoids, gravitates_toward)
            if "color_preferences" in extraction:
                merged_color = ClosetDatabase._deep_merge_taste(existing_color, extraction["color_preferences"])
                has_changes = True
            else:
                merged_color = existing_color

            # dislikes_constraints: deep merge (appends to items, attributes; merges stated_reasons)
            if "dislikes_constraints" in extraction:
                merged_dislikes = ClosetDatabase._deep_merge_taste(
                    existing_dislikes, extraction["dislikes_constraints"]
                )
                has_changes = True
            else:
                merged_dislikes = existing_dislikes

            # style_preferences: deep merge for nested keys
            style_updates = {}
            for key in (
                "silhouette_preferences",
                "formality_range",
                "style_notes",
                "fit_preference",
                "pattern_preferences",
                "material_preferences",
            ):
                if key in extraction:
                    style_updates[key] = extraction[key]
            if style_updates:
                merged_style = ClosetDatabase._deep_merge_taste(existing_style, style_updates)
                has_changes = True
            else:
                merged_style = existing_style

            if not has_changes:
                return False

            # item_count reflects the count of DISTINCT signals present in the
            # merged ledger — derived from deduped content, not bumped per write.
            # Two writes of an unchanged payload produce the same merged ledger and
            # therefore the same count (idempotent under reconnect churn); appending
            # one new distinct signal raises it by exactly one.
            signal_count = ClosetDatabase._count_taste_signals(merged_style, merged_color, merged_dislikes)

            cursor.execute(
                """
                INSERT INTO user_style_dna
                    (user_id, style_preferences, color_preferences,
                     dislikes_constraints, source, item_count, confidence)
                VALUES (%s, %s, %s, %s, 'conversation', %s, 0.1)
                ON CONFLICT (user_id)
                DO UPDATE SET
                    style_preferences = %s,
                    color_preferences = %s,
                    dislikes_constraints = %s,
                    item_count = %s,
                    confidence = LEAST(1.0, user_style_dna.confidence + 0.1),
                    updated_at = CURRENT_TIMESTAMP
            """,
                (
                    user_id,
                    Json(merged_style),
                    Json(merged_color),
                    Json(merged_dislikes),
                    signal_count,
                    Json(merged_style),
                    Json(merged_color),
                    Json(merged_dislikes),
                    signal_count,
                ),
            )
            return cursor.rowcount > 0

    # --------------------------------------------------------------------
    # Taste identity (Phase A / P1)
    # Three-register style articulation (practical / aspirational / emotional)
    # synthesized from sessions 1-3. Migration 032_taste_identity.sql.
    # --------------------------------------------------------------------

    def get_taste_identity(self, user_id: str) -> dict | None:
        """Return the user's taste_identity JSONB, or None if never extracted.

        A None return is the canonical "never extracted" signal — it's what
        the first-session consultation gate in fsm_session.py reads. The
        column is explicitly nullable (not default '{}') to keep that signal
        unambiguous.
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT taste_identity FROM users WHERE user_id = %s",
                (user_id,),
            )
            row = cursor.fetchone()
            if not row or row["taste_identity"] is None:
                return None
            return dict(row["taste_identity"])

    def upsert_taste_identity(self, user_id: str, incoming: dict) -> bool:
        """Merge a new taste_identity extraction with MIXED-POLICY semantics.

        Scalar fields (practical / aspirational / emotional / confidence /
        set_at_session): confidence-monotonic — a later extraction overwrites
        existing values only when its confidence >= existing confidence.

        user_phrasing: always accumulate-and-dedupe (case-insensitive normalize,
        cap 10 FIFO). Vivid user language survives low-confidence sessions —
        confidence measures signal strength, not phrasing quality, so the
        array isn't gated on confidence.

        FOR UPDATE lock prevents concurrent extraction/session-start races
        from silently overwriting each other's merges.

        Storage-boundary invariant (product-review v3): we refuse to write a
        brand-new identity that has no synthesized_anchor. The coaching
        prompt can't render without an anchor, so an anchor-less "new"
        identity is dead data. On an existing identity we still accept
        updates that only carry user_phrasing (the accumulation path) —
        the merge preserves the existing anchor.

        Returns True on write, False on no-op.
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT taste_identity FROM users WHERE user_id = %s FOR UPDATE",
                (user_id,),
            )
            row = cursor.fetchone()
            existing = dict(row["taste_identity"]) if row and row["taste_identity"] else {}

            # Storage invariant: no anchor on NEW rows.
            incoming_anchor = (incoming.get("synthesized_anchor") or "").strip()
            existing_anchor = (existing.get("synthesized_anchor") or "").strip()
            if not incoming_anchor and not existing_anchor:
                logger.warning(
                    f"upsert_taste_identity refused: no synthesized_anchor for "
                    f"user_id={user_id[:8]} and no existing identity to merge into"
                )
                return False

            # user_phrasing: always accumulate, dedupe, cap 10 FIFO.
            merged_phrasing = list(existing.get("user_phrasing") or [])
            seen = {p.lower().strip() for p in merged_phrasing if isinstance(p, str)}
            for phrase in (incoming.get("user_phrasing") or []):
                if not isinstance(phrase, str):
                    continue
                key = phrase.lower().strip()
                if key and key not in seen:
                    merged_phrasing.append(phrase)
                    seen.add(key)
            merged_phrasing = merged_phrasing[:10]

            # Scalar fields: confidence-monotonic overwrite. synthesized_anchor
            # joins the register labels here because it's a derived-from-
            # phrasing summary, so its freshness tracks the same signal as
            # the register fields (a higher-confidence extraction produces a
            # sharper anchor; a weak extraction shouldn't overwrite a good one).
            incoming_conf = float(incoming.get("confidence") or 0.0)
            existing_conf = float(existing.get("confidence") or 0.0)
            if incoming_conf >= existing_conf:
                merged = {
                    "practical": incoming.get("practical", existing.get("practical")),
                    "aspirational": incoming.get("aspirational", existing.get("aspirational")),
                    "emotional": incoming.get("emotional", existing.get("emotional")),
                    "synthesized_anchor": incoming.get(
                        "synthesized_anchor", existing.get("synthesized_anchor")
                    ),
                    "confidence": incoming_conf,
                    "set_at_session": incoming.get(
                        "set_at_session", existing.get("set_at_session")
                    ),
                }
            else:
                merged = {
                    "practical": existing.get("practical"),
                    "aspirational": existing.get("aspirational"),
                    "emotional": existing.get("emotional"),
                    "synthesized_anchor": existing.get("synthesized_anchor"),
                    "confidence": existing_conf,
                    "set_at_session": existing.get("set_at_session"),
                }
            merged["user_phrasing"] = merged_phrasing

            cursor.execute(
                "UPDATE users SET taste_identity = %s WHERE user_id = %s",
                (Json(merged), user_id),
            )
            # UPDATE returns rowcount==0 when no users row exists for user_id
            # (deleted user, or a test fixture that didn't seed users). The
            # FOR UPDATE lock only blocks the row if it exists. Caller treats
            # False as "write didn't happen" — surface a warning so a silent
            # no-op doesn't get logged as a successful extraction downstream.
            wrote = cursor.rowcount > 0
            if not wrote:
                logger.warning(
                    f"upsert_taste_identity: no users row for user_id={user_id[:8]} — "
                    f"write skipped (rowcount=0)"
                )
            return wrote

    def count_distilled_sessions(self, user_id: str) -> int:
        """Total distilled sessions for a user. Used by the first-session
        consultation gate (fires only when identity IS NULL AND count == 0)."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) AS n FROM distilled_sessions WHERE user_id = %s",
                (user_id,),
            )
            row = cursor.fetchone()
            return int(row["n"]) if row else 0

    def insert_outcome(self, user_id: str, outfit_id: str, outcome: str, notes: str = None) -> bool:
        """Insert outcome into outfit_outcomes table.

        Uses ON CONFLICT DO NOTHING for idempotency (one outcome per outfit per day).
        Returns True if a row was inserted, False if duplicate.
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO outfit_outcomes
                    (user_id, outfit_id, outcome, notes, outcome_date)
                VALUES (%s, %s, %s, %s, CURRENT_DATE)
                ON CONFLICT ON CONSTRAINT uq_outfit_outcome_daily DO NOTHING
            """,
                (user_id, outfit_id, outcome, notes),
            )
            inserted = cursor.rowcount > 0

        # Rebuild summary asynchronously after commit
        if inserted:
            try:
                self.rebuild_outcomes_summary(user_id)
            except Exception as e:
                logger.warning(f"Failed to rebuild outcomes summary: {e}")

        return inserted

    def update_outcome_rejection_reason(self, user_id: str, outfit_id: str, rejection_data: dict) -> bool:
        """Store structured rejection extraction on an existing outcome row.

        Called asynchronously after extraction completes. Scoped by user_id
        for safety. Returns True if a row was updated.
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE outfit_outcomes
                SET rejection_reason = %s
                WHERE ctid = (
                    SELECT ctid FROM outfit_outcomes
                    WHERE user_id = %s AND outfit_id = %s
                      AND outcome = 'rejected'
                    ORDER BY outcome_date DESC
                    LIMIT 1
                )
            """,
                (Json(rejection_data), user_id, outfit_id),
            )
            return cursor.rowcount > 0

    def rebuild_outcomes_summary(self, user_id: str) -> None:
        """Rebuild denormalized recent_outcomes_summary in user_style_dna.

        Queries outfit_outcomes for last 10 outcomes and 7-day wore count,
        then writes the summary to user_style_dna.recent_outcomes_summary.
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()

            # Last 10 outcomes
            cursor.execute(
                """
                SELECT outfit_id, outcome, outcome_date AS date
                FROM outfit_outcomes
                WHERE user_id = %s
                ORDER BY created_at DESC
                LIMIT 10
            """,
                (user_id,),
            )
            recent = [
                {
                    "outfit_id": str(row["outfit_id"]),
                    "outcome": row["outcome"],
                    "date": str(row["date"]),
                }
                for row in cursor.fetchall()
            ]

            # 7-day wore count (WDL metric)
            cursor.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM outfit_outcomes
                WHERE user_id = %s
                  AND outcome = 'wore'
                  AND outcome_date > CURRENT_DATE - INTERVAL '7 days'
            """,
                (user_id,),
            )
            wore_7d = cursor.fetchone()["cnt"]

            # Total outcomes
            cursor.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM outfit_outcomes
                WHERE user_id = %s
            """,
                (user_id,),
            )
            total = cursor.fetchone()["cnt"]

            summary = {
                "total_outcomes": total,
                "wore_count_7d": wore_7d,
                "recent": recent,
            }

            cursor.execute(
                """
                INSERT INTO user_style_dna (user_id, recent_outcomes_summary)
                VALUES (%s, %s)
                ON CONFLICT (user_id)
                DO UPDATE SET
                    recent_outcomes_summary = %s,
                    updated_at = CURRENT_TIMESTAMP
            """,
                (user_id, Json(summary), Json(summary)),
            )

    # Occasion family mapping for scoped outcome feedback (task 2.18 / 2C)
    _OCCASION_FAMILIES = {
        "work": "professional",
        "interview": "professional",
        "formal": "professional",
        "wedding": "professional",
        "presentation": "professional",
        "date": "social",
        "dinner": "social",
        "party": "social",
        "brunch": "social",
        "concert": "social",
        "bar": "social",
        "night out": "social",
        "casual": "casual",
        "errand": "casual",
        "travel": "casual",
        "outdoor": "casual",
        "casual outing": "casual",
        "gym": "athletic",
        "athletic": "athletic",
        "workout": "athletic",
    }

    def get_item_outcome_scores(self, user_id: str, lookback_days: int = 30, occasion: str = "") -> dict[str, float]:
        """Get per-item scoring adjustments based on outfit outcome history.

        Items from 'wore' outfits get a boost, items from 'rejected'/'discarded'
        outfits get a penalty. Scores decay with age (half-life = 7 days).

        When occasion is provided, only outcomes from the same occasion family
        are considered. Requires ≥3 data points in the family; otherwise returns
        empty dict (no adjustment).

        Returns: {item_id: adjustment} where adjustment is in [-0.25, +0.15].
        """
        import math

        # Resolve occasion family members for filtering
        family = self._OCCASION_FAMILIES.get(occasion.lower().strip(), "") if occasion else ""
        family_members = []
        if family:
            family_members = [k for k, v in self._OCCASION_FAMILIES.items() if v == family]

        with self.get_connection() as conn:
            cursor = conn.cursor()
            if family_members:
                # Occasion-scoped: join through outfits.event and filter to family
                _placeholders = ",".join(["%s"] * len(family_members))
                cursor.execute(
                    f"""
                    SELECT oi.item_id, oo.outcome, oo.outcome_date
                    FROM outfit_outcomes oo
                    JOIN outfit_items oi ON oi.outfit_id = oo.outfit_id
                    JOIN outfits o ON o.outfit_id = oo.outfit_id
                    WHERE oo.user_id = %s
                      AND oo.outcome_date > CURRENT_DATE - (%s * INTERVAL '1 day')
                      AND LOWER(COALESCE(o.event, '')) IN ({_placeholders})
                """,
                    (user_id, lookback_days, *family_members),
                )

                # Require minimum data points for signal strength
                rows = cursor.fetchall()
                if len(rows) < 3:
                    return {}
            elif occasion:
                # Occasion provided but not in family map — no adjustment
                # (avoids cross-occasion bleed from global fallback)
                return {}
            else:
                # No occasion provided at all — global fallback
                cursor.execute(
                    """
                    SELECT oi.item_id, oo.outcome, oo.outcome_date
                    FROM outfit_outcomes oo
                    JOIN outfit_items oi ON oi.outfit_id = oo.outfit_id
                    WHERE oo.user_id = %s
                      AND oo.outcome_date > CURRENT_DATE - (%s * INTERVAL '1 day')
                """,
                    (user_id, lookback_days),
                )
                rows = cursor.fetchall()

            item_scores: dict[str, float] = {}
            today = datetime.now().date()
            half_life = 7.0
            for row in rows:
                item_id = str(row["item_id"])
                days_ago = max(0, (today - row["outcome_date"]).days)
                decay = math.exp(-math.log(2) * days_ago / half_life)

                if row["outcome"] == "wore":
                    delta = 0.05 * decay
                elif row["outcome"] in ("rejected", "discarded"):
                    delta = -0.08 * decay
                else:
                    continue

                item_scores[item_id] = item_scores.get(item_id, 0.0) + delta

            # Clamp values — wide enough for repeated signals to accumulate,
            # tight enough to stay a minor adjustment (not dominate the score).
            for item_id in item_scores:
                item_scores[item_id] = max(-0.25, min(0.15, item_scores[item_id]))

            return item_scores

    def get_taste_context(self, user_id: str) -> str | None:
        """Load user_style_dna and format as natural language for prompt injection.

        Returns a taste context block written in Eura's internal-notes voice,
        or None if insufficient data (< 3 signals = cold start).
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT style_preferences, color_preferences,
                       dislikes_constraints,
                       recent_outcomes_summary, item_count, confidence
                FROM user_style_dna
                WHERE user_id = %s
            """,
                (user_id,),
            )
            row = cursor.fetchone()

        if not row or (row.get("item_count") or 0) < 3:
            return None

        parts = ["MY NOTES ON THIS USER:"]

        # Color preferences
        colors = row.get("color_preferences") or {}
        if isinstance(colors, dict):
            gt = colors.get("gravitates_toward")
            if isinstance(gt, list) and gt:
                parts.append(f"She gravitates toward {', '.join(str(c) for c in gt[:4])}.")
            avoids = colors.get("avoids")
            if isinstance(avoids, list) and avoids:
                parts.append(f"Hard no on {', '.join(str(c) for c in avoids[:3])}.")

        # Style preferences
        style = row.get("style_preferences") or {}
        if isinstance(style, dict):
            if style.get("fit_preference"):
                parts.append(f"Prefers {style['fit_preference']} fits.")
            sils = style.get("silhouette_preferences")
            if isinstance(sils, list) and sils:
                parts.append(f"Likes {', '.join(str(s) for s in sils[:3])} silhouettes.")
            fr = style.get("formality_range")
            if isinstance(fr, dict):
                parts.append(f"Formality range: {fr.get('low', '?')} to {fr.get('high', '?')}.")
            if style.get("style_notes"):
                parts.append(str(style["style_notes"]))

        # Dislikes
        dislikes = row.get("dislikes_constraints") or {}
        if isinstance(dislikes, dict):
            dl_items = dislikes.get("items")
            if isinstance(dl_items, list) and dl_items:
                parts.append(f"Dislikes: {', '.join(str(d) for d in dl_items[:4])}.")
            dl_attrs = dislikes.get("attributes")
            if isinstance(dl_attrs, list) and dl_attrs:
                parts.append(f"Avoids: {', '.join(str(a) for a in dl_attrs[:3])}.")

        # Outcomes summary
        outcomes = row.get("recent_outcomes_summary") or {}
        if outcomes.get("total_outcomes", 0) > 0:
            wore = outcomes.get("wore_count_7d", 0)
            total = outcomes.get("total_outcomes", 0)
            parts.append(f"She wore {wore} of my suggestions this week ({total} total outcomes logged).")

        # Priority frame — taste within occasion constraints
        parts.append(
            "\nSTYLING RULE: These preferences guide my choices WITHIN "
            "occasion-appropriate boundaries. Occasion, formality, and weather "
            "are hard constraints — I never sacrifice appropriateness for taste. "
            "If she asks for an interview outfit, I pick the most *her* version "
            "of interview-appropriate — not her casual style with a blazer "
            "thrown on. When giving feedback on an occasion-specific outfit, "
            "I evaluate appropriateness FIRST, then suggest taste-aligned swaps "
            "that stay within the formality floor."
        )

        return "\n".join(parts)

    def delete_user(self, user_id: str) -> bool:
        """Delete user (cascades to items and outfits)"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM users WHERE user_id = %s", (user_id,))
            return cursor.rowcount > 0

    # ==================== CLOSET ITEM OPERATIONS ====================

    def add_item(
        self,
        user_id: str,
        category: str,
        color: str = None,
        style: str = None,
        season: str = None,
        material: str = None,
        image_data: bytes = None,
        display_image_data: bytes = None,
        image_embedding: list = None,
        text_embedding: list = None,
        semantic_data: dict = None,
        compress: bool = False,
        compression_quality: int = 85,
        subcategory: str = None,
        formality: int = None,
        item_type: str = None,
        layer_position: str = None,
    ) -> str:
        """
        Add clothing item to user's closet with image and embeddings.

        Images are uploaded to S3 when configured (S3_BUCKET_NAME env var).
        Only lightweight URL references are stored in the database.
        """
        import uuid as _uuid

        # Compress image if provided and compression enabled
        if image_data and compress:
            original_size = len(image_data)
            image_data = compress_image(image_data, quality=compression_quality)
            compressed_size = len(image_data)
            savings = ((original_size - compressed_size) / original_size) * 100
            if semantic_data is None:
                semantic_data = {}
            semantic_data["compression"] = {
                "original_bytes": original_size,
                "compressed_bytes": compressed_size,
                "savings_percent": round(savings, 1),
                "quality": compression_quality,
            }

        # Upload images to S3 if configured — store URLs, not bytes
        image_url = None
        display_image_url = None
        item_id = str(_uuid.uuid4())
        if os.getenv("S3_BUCKET_NAME"):
            from services.storage.s3_storage import upload_image as s3_upload

            if image_data:
                image_url = s3_upload(image_data, user_id, item_id, "original")
            if display_image_data:
                display_image_url = s3_upload(display_image_data, user_id, item_id, "display")
            # Don't store bytes in DB — save disk space
            image_data = None
            display_image_data = None

        with self.get_connection() as conn:
            cursor = conn.cursor()
            img_emb = image_embedding if image_embedding else None
            txt_emb = text_embedding if text_embedding else None

            cursor.execute(
                """
                INSERT INTO closet_items
                (item_id, user_id, category, color, style, season, material,
                 image_data, display_image_data, image_url, display_image_url,
                 image_embedding, text_embedding, semantic_data,
                 subcategory, formality, item_type, layer_position)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING item_id
            """,
                (
                    item_id,
                    user_id,
                    category,
                    color,
                    style,
                    season,
                    material,
                    image_data,
                    display_image_data,
                    image_url,
                    display_image_url,
                    img_emb,
                    txt_emb,
                    Json(semantic_data or {}),
                    subcategory,
                    formality,
                    item_type,
                    layer_position,
                ),
            )
            return str(cursor.fetchone()["item_id"])

    def add_seen_item(
        self,
        user_id: str,
        *,
        item_id: str = None,
        name: str = None,
        category: str = None,
        subcategory: str = None,
        color: str = None,
        brand: str = None,
        layer_position: str = None,
        source: str = "seen",
        confidence: float = None,
        image_embedding: list = None,
        text_embedding: list = None,
        image_url: str = None,
        display_image_url: str = None,
        lifecycle_state: str = "ACTIVE",
        last_referenced_at=None,
        semantic_data: dict = None,
    ) -> str:
        """Insert an internal-closet item in one atomic statement, including the D1 columns
        add_item predates (source / confidence / last_referenced_at). This is the write seam for
        the internal-closet persistence adapter (services/closet/persist.py); add_item remains the
        legacy image-upload path. Keyword args map 1:1 to SeenItem fields (see persist.ROW_FIELDS).

        Embeddings pass through as lists (pgvector adapts them, same as add_item); heard rows leave
        image_embedding None. Returns the new item_id.
        """
        import uuid as _uuid

        item_id = item_id or str(_uuid.uuid4())
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO closet_items
                (item_id, user_id, name, category, subcategory, color, brand,
                 layer_position, source, confidence,
                 image_embedding, text_embedding, image_url, display_image_url,
                 lifecycle_state, last_referenced_at, semantic_data)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING item_id
            """,
                (
                    item_id,
                    user_id,
                    name,
                    category,
                    subcategory,
                    color,
                    brand,
                    layer_position,
                    source,
                    confidence,
                    image_embedding if image_embedding else None,
                    text_embedding if text_embedding else None,
                    image_url,
                    display_image_url,
                    lifecycle_state,
                    last_referenced_at,
                    Json(semantic_data or {}),
                ),
            )
            return str(cursor.fetchone()["item_id"])

    # Lightweight column set: excludes heavy BYTEA (images) and vector (embeddings) columns.
    # Use SELECT * only when you explicitly need image_data/display_image_data/embeddings.
    _LIGHT_COLS = (
        "item_id, user_id, name, category, subcategory, item_type, formality, "
        "color, style, season, material, brand, size, semantic_data, "
        "purchase_date, purchase_price, wear_count, last_worn_date, is_favorite, "
        "layer_position, lifecycle_state, is_signature_candidate, signature_confidence, "
        "signature_source, notes, tags, image_url, display_image_url, created_at, updated_at, "
        "source, confidence, last_referenced_at"
    )
    # Light cols + embeddings, without heavy image BYTEA columns.
    _EMB_COLS = _LIGHT_COLS + ", image_embedding, text_embedding"
    # Light cols + display image, without embeddings (for closet grid / UI display).
    _IMAGE_COLS = _LIGHT_COLS + ", display_image_data"

    def get_item(
        self, item_id: str, user_id: str = None, include_image: bool = False, include_embedding: bool = False
    ) -> dict | None:
        """Get single item by ID. When user_id is provided, also scope to that user (defense-in-depth).
        Use include_image/include_embedding=True to fetch heavy BYTEA/vector columns."""
        cols = "*" if include_image else (self._EMB_COLS if include_embedding else self._LIGHT_COLS)
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute(
                    f"SELECT {cols} FROM closet_items WHERE item_id = %s AND user_id = %s", (item_id, user_id)
                )
            else:
                cursor.execute(f"SELECT {cols} FROM closet_items WHERE item_id = %s", (item_id,))
            result = cursor.fetchone()
            return dict(result) if result else None

    def get_items_batch(
        self, item_ids: list[str], include_embeddings: bool = False, include_images: bool = False, user_id: str = None
    ) -> dict[str, dict]:
        """Fetch multiple items in a single query. Returns {item_id_str: item_dict}.

        Args:
            include_images: If True, selects all columns including BYTEA image data.
            user_id: If provided, scopes query to this user (defense-in-depth).
        """
        if not item_ids:
            return {}
        if include_images and include_embeddings:
            cols = "*"
        elif include_images:
            cols = self._IMAGE_COLS
        elif include_embeddings:
            cols = self._EMB_COLS
        else:
            cols = self._LIGHT_COLS
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute(
                    f"SELECT {cols} FROM closet_items WHERE item_id = ANY(%s::uuid[]) AND user_id = %s",
                    (item_ids, user_id),
                )
            else:
                cursor.execute(f"SELECT {cols} FROM closet_items WHERE item_id = ANY(%s::uuid[])", (item_ids,))
            return {str(row["item_id"]): dict(row) for row in cursor.fetchall()}

    def count_active_items(self, user_id: str) -> int:
        """Return count of active closet items without loading row data."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) AS cnt FROM closet_items WHERE user_id = %s AND lifecycle_state = 'ACTIVE'", (user_id,)
            )
            return cursor.fetchone()["cnt"] or 0

    def get_user_items(
        self,
        user_id: str,
        lifecycle_states: list[str] = None,
        category: str = None,
        color: str = None,
        style: str = None,
        season: str = None,
        material: str = None,
        limit: int = None,
        include_images: bool = False,
        include_embeddings: bool = False,
    ) -> list[dict]:
        """
        Get user's closet items with optional filters.

        Args:
            lifecycle_states: List of states to include.
                             None = ['ACTIVE', 'ARCHIVED', 'OFFBOARDING'] (excludes REMOVED)
                                          ['ACTIVE'] = only active items
                             Pass all states explicitly to include REMOVED items
            include_images: If True, selects all columns (includes BYTEA image data).
            include_embeddings: If True, selects metadata + embedding columns.
        """
        if include_images and include_embeddings:
            cols = "*"
        elif include_images:
            cols = self._IMAGE_COLS
        elif include_embeddings:
            cols = self._EMB_COLS
        else:
            cols = self._LIGHT_COLS
        query = f"SELECT {cols} FROM closet_items WHERE user_id = %s"
        params = [user_id]

        # Filter by lifecycle state (default excludes REMOVED)
        if lifecycle_states is None:
            lifecycle_states = ["ACTIVE", "ARCHIVED", "OFFBOARDING"]

        if lifecycle_states:
            placeholders = ",".join(["%s"] * len(lifecycle_states))
            query += f" AND lifecycle_state IN ({placeholders})"
            params.extend(lifecycle_states)

        if category:
            query += " AND category = %s"
            params.append(category)
        if color:
            query += " AND color = %s"
            params.append(color)
        if style:
            query += " AND style = %s"
            params.append(style)
        if season:
            query += " AND season = %s"
            params.append(season)
        if material:
            query += " AND material = %s"
            params.append(material)

        query += " ORDER BY created_at DESC"

        if limit:
            query += " LIMIT %s"
            params.append(limit)

        with PerfTimer("db_query", user_id=user_id, method="get_user_items"), self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def update_item(self, item_id: str, user_id: str = None, **kwargs) -> bool:
        """Update item attributes. When user_id is provided, also scope to that user (defense-in-depth)."""
        allowed_fields = [
            "category",
            "color",
            "style",
            "season",
            "material",
            "image_data",
            "display_image_data",
            "image_embedding",
            "text_embedding",
            "semantic_data",
            "layer_position",
            "last_referenced_at",  # internal-closet recency bump (touch_fn on re-sighting)
        ]

        updates = []
        params = []

        for field, value in kwargs.items():
            if field in allowed_fields and value is not None:
                if field == "semantic_data":
                    updates.append(f"{field} = %s")
                    params.append(Json(value))
                else:
                    updates.append(f"{field} = %s")
                    params.append(value)

        if not updates:
            return False

        params.append(item_id)
        query = f"UPDATE closet_items SET {', '.join(updates)} WHERE item_id = %s"
        if user_id:
            query += " AND user_id = %s"
            params.append(user_id)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return cursor.rowcount > 0

    def delete_item(self, item_id: str, user_id: str = None) -> bool:
        """Delete item from closet. When user_id is provided, also scope to that user (defense-in-depth)."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute("DELETE FROM closet_items WHERE item_id = %s AND user_id = %s", (item_id, user_id))
            else:
                cursor.execute("DELETE FROM closet_items WHERE item_id = %s", (item_id,))
            return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Tag management
    # ------------------------------------------------------------------

    def update_item_tags(self, item_id: str, tags: list[str], user_id: str = None) -> bool:
        """Replace the tags array for an item. Scopes to user_id when provided."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            query = "UPDATE closet_items SET tags = %s WHERE item_id = %s"
            params: list = [tags, item_id]
            if user_id:
                query += " AND user_id = %s"
                params.append(user_id)
            cursor.execute(query, params)
            return cursor.rowcount > 0

    def add_item_tag(self, item_id: str, tag: str, user_id: str = None) -> bool:
        """Append a single tag (if not already present)."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            query = (
                "UPDATE closet_items "
                "SET tags = array_append(tags, %s) "
                "WHERE item_id = %s AND NOT (%s = ANY(COALESCE(tags, '{}')))"
            )
            params: list = [tag, item_id, tag]
            if user_id:
                query += " AND user_id = %s"
                params.append(user_id)
            cursor.execute(query, params)
            return cursor.rowcount > 0

    def remove_item_tag(self, item_id: str, tag: str, user_id: str = None) -> bool:
        """Remove a single tag from the tags array."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            query = "UPDATE closet_items SET tags = array_remove(tags, %s) WHERE item_id = %s"
            params: list = [tag, item_id]
            if user_id:
                query += " AND user_id = %s"
                params.append(user_id)
            cursor.execute(query, params)
            return cursor.rowcount > 0

    def populate_tags_from_semantic_data(self, item_id: str, semantic_data: dict, user_id: str = None) -> bool:
        """Auto-populate the tags column from semantic_data fields (vibes, occasion, season, style)."""
        tags = set()
        for field in ("vibes", "occasions", "seasons"):
            vals = semantic_data.get(field, [])
            if isinstance(vals, list):
                tags.update(v.lower().strip() for v in vals if isinstance(v, str) and v.strip())
        for field in ("style", "occasion", "season"):
            val = semantic_data.get(field)
            if isinstance(val, str) and val.strip():
                tags.add(val.lower().strip())
        if not tags:
            return False
        return self.update_item_tags(item_id, sorted(tags), user_id=user_id)

    def get_item_image(self, item_id: str) -> bytes | None:
        """Get backend image data for an item (transparent PNG for processing)"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT image_data FROM closet_items WHERE item_id = %s", (item_id,))
            result = cursor.fetchone()
            return result["image_data"] if result else None

    def get_item_display_image(self, item_id: str) -> bytes | None:
        """Get display image data for an item (JPG with blurred background for frontend)"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT display_image_data FROM closet_items WHERE item_id = %s", (item_id,))
            result = cursor.fetchone()
            return result["display_image_data"] if result else None

    def search_similar_items(
        self,
        user_id: str,
        query_embedding: list,
        lifecycle_states: list[str] = None,
        category: str = None,
        limit: int = 10,
    ) -> list[dict]:
        """
        Find items similar to query embedding using fast inner product (normalized vectors).

        Args:
            lifecycle_states: List of states to include. Default: ['ACTIVE'] (outfit generation use case)
        """
        # Default to ACTIVE only for outfit generation
        if lifecycle_states is None:
            lifecycle_states = ["ACTIVE"]

        query = """
            SELECT item_id, category, color, style, semantic_data,
                   1 - (image_embedding::vector <#> %s::vector) as similarity
            FROM closet_items
            WHERE user_id = %s
              AND image_embedding IS NOT NULL
        """
        params = [query_embedding, user_id]

        # Add lifecycle filter
        if lifecycle_states:
            placeholders = ",".join(["%s"] * len(lifecycle_states))
            query += f" AND lifecycle_state IN ({placeholders})"
            params.extend(lifecycle_states)

        if category:
            query += " AND category = %s"
            params.append(category)

        query += " ORDER BY image_embedding::vector <#> %s::vector LIMIT %s"
        params.extend([query_embedding, limit])

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def search_similar_items_text(
        self,
        user_id: str,
        query_embedding: list,
        lifecycle_states: list[str] = None,
        category: str = None,
        limit: int = 10,
    ) -> list[dict]:
        """
        Find items similar to query text embedding using fast inner product (normalized vectors).

        Args:
            lifecycle_states: List of states to include. Default: ['ACTIVE'] (outfit generation use case)
        """
        # Default to ACTIVE only for outfit generation
        if lifecycle_states is None:
            lifecycle_states = ["ACTIVE"]

        query = """
            SELECT item_id, category, color, style, semantic_data,
                   1 - (text_embedding::vector <#> %s::vector) as similarity
            FROM closet_items
            WHERE user_id = %s
              AND text_embedding IS NOT NULL
        """
        params = [query_embedding, user_id]

        # Add lifecycle filter
        if lifecycle_states:
            placeholders = ",".join(["%s"] * len(lifecycle_states))
            query += f" AND lifecycle_state IN ({placeholders})"
            params.extend(lifecycle_states)

        if category:
            query += " AND category = %s"
            params.append(category)

        query += " ORDER BY text_embedding::vector <#> %s::vector LIMIT %s"
        params.extend([query_embedding, limit])

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    # ==================== SEMANTIC SEARCH ====================

    def search_items_semantic(
        self,
        user_id: str,
        category: str = None,
        styles: list = None,
        vibes: list = None,
        formality_min: int = None,
        formality_max: int = None,
        lifecycle_states: list = None,
        limit: int = 20,
    ) -> list[dict]:
        """
        Find items matching semantic criteria from semantic_data JSONB.
        Uses OR-based soft matching: items matching ANY criterion are returned.
        """
        if lifecycle_states is None:
            lifecycle_states = ["ACTIVE"]

        query = """
            SELECT item_id, category, color, style, semantic_data
            FROM closet_items
            WHERE user_id = %s
        """
        params = [user_id]

        # Lifecycle filter
        if lifecycle_states:
            placeholders = ",".join(["%s"] * len(lifecycle_states))
            query += f" AND lifecycle_state IN ({placeholders})"
            params.extend(lifecycle_states)

        # Category filter (hard — always applied when provided)
        if category:
            query += " AND category = %s"
            params.append(category)

        # Build OR-based soft filters on semantic_data
        soft_conditions = []

        if styles:
            style_placeholders = ",".join(["%s"] * len(styles))
            soft_conditions.append(f"LOWER(semantic_data->>'style') IN ({style_placeholders})")
            params.extend([s.lower() for s in styles])

        if vibes:
            for vibe in vibes:
                soft_conditions.append(
                    "EXISTS (SELECT 1 FROM jsonb_array_elements_text("
                    "COALESCE(semantic_data->'vibes', '[]'::jsonb)) v "
                    "WHERE LOWER(v) = %s)"
                )
                params.append(vibe.lower())

        if formality_min is not None and formality_max is not None:
            soft_conditions.append("COALESCE((semantic_data->>'formality')::int, 5) BETWEEN %s AND %s")
            params.extend([formality_min, formality_max])

        # Apply soft filters with OR (match ANY criterion)
        if soft_conditions:
            query += " AND (" + " OR ".join(soft_conditions) + ")"

        query += " LIMIT %s"
        params.append(limit)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    # ==================== LAYER-AWARE SEARCH ====================

    def search_similar_items_by_layer(
        self,
        user_id: str,
        query_embedding: list,
        layer_position: str,
        lifecycle_states: list[str] = None,
        limit: int = 10,
    ) -> list[dict]:
        """
        Find items similar to query embedding filtered by layer_position instead of category.
        Same CLIP inner-product similarity as search_similar_items — only the filter column differs.
        """
        if lifecycle_states is None:
            lifecycle_states = ["ACTIVE"]

        query = """
            SELECT item_id, category, subcategory, item_type, layer_position,
                   color, style, semantic_data,
                   1 - (image_embedding::vector <#> %s::vector) as similarity
            FROM closet_items
            WHERE user_id = %s
              AND image_embedding IS NOT NULL
              AND layer_position = %s
        """
        params = [query_embedding, user_id, layer_position]

        if lifecycle_states:
            placeholders = ",".join(["%s"] * len(lifecycle_states))
            query += f" AND lifecycle_state IN ({placeholders})"
            params.extend(lifecycle_states)

        query += " ORDER BY image_embedding::vector <#> %s::vector LIMIT %s"
        params.extend([query_embedding, limit])

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def search_similar_items_text_by_layer(
        self,
        user_id: str,
        query_embedding: list,
        layer_position: str,
        lifecycle_states: list[str] = None,
        limit: int = 10,
    ) -> list[dict]:
        """
        Find items similar to a text embedding filtered by layer_position.
        Mirrors search_similar_items_text() — queries text_embedding, not image_embedding.
        """
        if lifecycle_states is None:
            lifecycle_states = ["ACTIVE"]

        query = """
            SELECT item_id, category, subcategory, item_type, layer_position,
                   color, style, semantic_data,
                   1 - (text_embedding::vector <#> %s::vector) as similarity
            FROM closet_items
            WHERE user_id = %s
              AND text_embedding IS NOT NULL
              AND layer_position = %s
        """
        params = [query_embedding, user_id, layer_position]

        if lifecycle_states:
            placeholders = ",".join(["%s"] * len(lifecycle_states))
            query += f" AND lifecycle_state IN ({placeholders})"
            params.extend(lifecycle_states)

        query += " ORDER BY text_embedding::vector <#> %s::vector LIMIT %s"
        params.extend([query_embedding, limit])

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def search_items_semantic_by_layer(
        self,
        user_id: str,
        layer_position: str,
        styles: list = None,
        vibes: list = None,
        formality_min: int = None,
        formality_max: int = None,
        lifecycle_states: list = None,
        limit: int = 20,
    ) -> list[dict]:
        """
        Find items matching semantic criteria filtered by layer_position instead of category.
        Same soft OR-matching as search_items_semantic — only the filter column differs.
        """
        if lifecycle_states is None:
            lifecycle_states = ["ACTIVE"]

        query = """
            SELECT item_id, category, subcategory, item_type, layer_position,
                   color, style, semantic_data
            FROM closet_items
            WHERE user_id = %s
              AND layer_position = %s
        """
        params = [user_id, layer_position]

        if lifecycle_states:
            placeholders = ",".join(["%s"] * len(lifecycle_states))
            query += f" AND lifecycle_state IN ({placeholders})"
            params.extend(lifecycle_states)

        soft_conditions = []

        if styles:
            style_placeholders = ",".join(["%s"] * len(styles))
            soft_conditions.append(f"LOWER(semantic_data->>'style') IN ({style_placeholders})")
            params.extend([s.lower() for s in styles])

        if vibes:
            for vibe in vibes:
                soft_conditions.append(
                    "EXISTS (SELECT 1 FROM jsonb_array_elements_text("
                    "COALESCE(semantic_data->'vibes', '[]'::jsonb)) v "
                    "WHERE LOWER(v) = %s)"
                )
                params.append(vibe.lower())

        if formality_min is not None and formality_max is not None:
            soft_conditions.append("COALESCE((semantic_data->>'formality')::int, 5) BETWEEN %s AND %s")
            params.extend([formality_min, formality_max])

        if soft_conditions:
            query += " AND (" + " OR ".join(soft_conditions) + ")"

        query += " LIMIT %s"
        params.append(limit)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    # ==================== LIFECYCLE STATE MANAGEMENT ====================

    def update_lifecycle_state(self, item_id: str, new_state: str) -> dict:
        """
        Update item lifecycle state with transition validation.

        Allowed transitions:
        - ACTIVE ↔ ARCHIVED
        - ACTIVE/ARCHIVED → OFFBOARDING → REMOVED
        - OFFBOARDING → ARCHIVED (changed mind)

        Args:
            item_id: UUID of the item
            new_state: Target lifecycle state (ACTIVE, ARCHIVED, OFFBOARDING, REMOVED)

        Returns:
            Updated item dict

        Raises:
            ValueError: If item not found or transition is invalid
        """
        # Define allowed transitions
        ALLOWED_TRANSITIONS = {
            "ACTIVE": ["ARCHIVED", "OFFBOARDING"],
            "ARCHIVED": ["ACTIVE", "OFFBOARDING"],
            "OFFBOARDING": ["REMOVED", "ARCHIVED"],
            "REMOVED": [],  # No transitions allowed from REMOVED
        }

        with self.get_connection() as conn:
            cursor = conn.cursor()

            # Get current state
            cursor.execute("SELECT lifecycle_state FROM closet_items WHERE item_id = %s", (item_id,))
            result = cursor.fetchone()

            if not result:
                raise ValueError(f"Item {item_id} not found")

            current_state = result["lifecycle_state"]

            # Validate transition
            if new_state not in ALLOWED_TRANSITIONS.get(current_state, []):
                allowed = ALLOWED_TRANSITIONS.get(current_state, [])
                raise ValueError(
                    f"Invalid transition: {current_state} → {new_state}. "
                    f"Allowed: {', '.join(allowed) if allowed else 'none'}"
                )

            # Update state (trigger will handle timestamps)
            cursor.execute(
                """
                UPDATE closet_items 
                SET lifecycle_state = %s
                WHERE item_id = %s
                RETURNING *
            """,
                (new_state, item_id),
            )

            return dict(cursor.fetchone())

    def get_active_items(self, user_id: str, **filters) -> list[dict]:
        """
        Get ACTIVE items only (for outfit generation).

        Args:
            user_id: UUID of the user
            **filters: Same filters as get_user_items (category, color, etc.)

        Returns:
            List of active items
        """
        return self.get_user_items(user_id, lifecycle_states=["ACTIVE"], **filters)

    def get_all_lifecycle_items(self, user_id: str, **filters) -> list[dict]:
        """
        Get items in ALL lifecycle states including REMOVED (for analytics).

        Args:
            user_id: UUID of the user
            **filters: Same filters as get_user_items

        Returns:
            List of all items regardless of lifecycle state
        """
        return self.get_user_items(
            user_id, lifecycle_states=["ACTIVE", "ARCHIVED", "OFFBOARDING", "REMOVED"], **filters
        )

    def get_most_similar_item(self, user_id: str, image_embedding: list) -> dict | None:
        """
        Find the single most similar item to the given embedding.

        This is a low-level DB operation. For duplicate detection business logic,
        use methods/retrieval.py:check_duplicate_item() instead.

        Args:
            user_id: User's UUID
            image_embedding: 512-dim FashionCLIP embedding

        Returns:
            Dict with item info and similarity score, or None if no items exist:
            {
                'item_id': str,
                'category': str,
                'color': str,
                'style': str,
                'semantic_data': dict,
                'similarity': float  # 0.0 to 1.0
            }
        """
        query = """
            SELECT item_id, category, color, style, semantic_data,
                   1 - (image_embedding::vector <=> %s::vector) as similarity
            FROM closet_items
            WHERE user_id = %s
              AND image_embedding IS NOT NULL
            ORDER BY image_embedding::vector <=> %s::vector
            LIMIT 1
        """

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, [image_embedding, user_id, image_embedding])
            result = cursor.fetchone()

            if result:
                return dict(result)
            return None

    # ==================== OUTFIT OPERATIONS ====================

    def create_outfit(
        self,
        user_id: str,
        item_ids: list[str],
        score: float = None,
        event: str = None,
        reasoning: str = None,
        context: dict = None,
        preview_image: bytes = None,
        detail_image: bytes = None,
        layer_roles: dict = None,
    ) -> str:
        """Create outfit with associated items and optional preview image.

        Args:
            layer_roles: Optional dict mapping item_id -> layer_role string.
                         e.g. {'abc-123': 'base', 'def-456': 'outer', 'ghi-789': 'bottom'}
                         If provided, stores layer_role in outfit_items junction table.
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()

            # Insert outfit
            cursor.execute(
                """
                INSERT INTO outfits (user_id, score, event, reasoning, context, preview_image, detail_image)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING outfit_id
            """,
                (user_id, score, event, reasoning, Json(context or {}), preview_image, detail_image),
            )
            outfit_id = str(cursor.fetchone()["outfit_id"])

            # Insert outfit items (junction table)
            for position, item_id in enumerate(item_ids, start=1):
                role = (layer_roles or {}).get(str(item_id))
                cursor.execute(
                    """
                    INSERT INTO outfit_items (outfit_id, item_id, position, layer_role)
                    VALUES (%s, %s, %s, %s)
                """,
                    (outfit_id, item_id, position, role),
                )

            return outfit_id

    def get_outfit(self, outfit_id: str, user_id: str = None) -> dict | None:
        """Get outfit metadata. When user_id is provided, also scope to that user (defense-in-depth)."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute("SELECT * FROM outfits WHERE outfit_id = %s AND user_id = %s", (outfit_id, user_id))
            else:
                cursor.execute("SELECT * FROM outfits WHERE outfit_id = %s", (outfit_id,))
            result = cursor.fetchone()
            return dict(result) if result else None

    def get_outfit_items(self, outfit_id: str) -> list[str]:
        """Get list of item IDs in outfit (ordered by position)"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT item_id, layer_role FROM outfit_items
                WHERE outfit_id = %s
                ORDER BY position
            """,
                (outfit_id,),
            )
            return [row["item_id"] for row in cursor.fetchall()]

    def get_outfit_items_with_roles(self, outfit_id: str) -> list[dict]:
        """Get outfit items with their layer roles (ordered by position)"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT item_id, layer_role, position FROM outfit_items
                WHERE outfit_id = %s
                ORDER BY position
            """,
                (outfit_id,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_outfit_with_items(self, outfit_id: str) -> dict | None:
        """Get outfit with full item details"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT 
                    o.*,
                    json_agg(
                        json_build_object(
                            'item_id', ci.item_id,
                            'category', ci.category,
                            'color', ci.color,
                            'style', ci.style,
                            'name', ci.name,
                            'layer_role', oi.layer_role,
                            'layer_position', ci.layer_position
                        ) ORDER BY oi.position
                    ) as items
                FROM outfits o
                LEFT JOIN outfit_items oi ON o.outfit_id = oi.outfit_id
                LEFT JOIN closet_items ci ON oi.item_id = ci.item_id
                WHERE o.outfit_id = %s
                GROUP BY o.outfit_id
            """,
                (outfit_id,),
            )
            result = cursor.fetchone()
            return dict(result) if result else None

    def get_user_outfits(
        self,
        user_id: str,
        limit: int = 10,
        offset: int = 0,
        filters: dict = None,
        sort_by: str = "created_at",
        sort_order: str = "DESC",
    ) -> list[dict]:
        """Get user's outfit history with item IDs, supporting SQL-level pagination, filtering, and sorting."""
        # Whitelist sort columns to prevent SQL injection
        allowed_sort_cols = {"created_at", "updated_at", "name", "rating"}
        if sort_by not in allowed_sort_cols:
            sort_by = "created_at"
        if sort_order.upper() not in ("ASC", "DESC"):
            sort_order = "DESC"

        query = """
            SELECT
                o.*,
                ARRAY_AGG(oi.item_id ORDER BY oi.position) as item_ids,
                json_object_agg(oi.item_id::text, oi.layer_role)
                    FILTER (WHERE oi.layer_role IS NOT NULL) as layer_roles
            FROM outfits o
            LEFT JOIN outfit_items oi ON o.outfit_id = oi.outfit_id
            WHERE o.user_id = %s
        """
        params: list = [user_id]

        if filters:
            if "event" in filters:
                query += " AND o.event = %s"
                params.append(filters["event"])
            if "season" in filters:
                query += " AND o.season = %s"
                params.append(filters["season"])
            if "is_favorite" in filters:
                query += " AND o.is_favorite = %s"
                params.append(filters["is_favorite"])

        query += f" GROUP BY o.outfit_id ORDER BY o.{sort_by} {sort_order} LIMIT %s OFFSET %s"
        params.extend([limit, offset])

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def count_user_outfits(self, user_id: str, filters: dict = None) -> int:
        """Count user's outfits with optional filters (for pagination metadata)."""
        query = "SELECT COUNT(*) as cnt FROM outfits WHERE user_id = %s"
        params: list = [user_id]

        if filters:
            if "event" in filters:
                query += " AND event = %s"
                params.append(filters["event"])
            if "season" in filters:
                query += " AND season = %s"
                params.append(filters["season"])
            if "is_favorite" in filters:
                query += " AND is_favorite = %s"
                params.append(filters["is_favorite"])

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            result = cursor.fetchone()
            return result["cnt"] if result else 0

    def update_outfit(
        self,
        outfit_id: str,
        user_id: str = None,
        score: float = None,
        event: str = None,
        reasoning: str = None,
        context: dict = None,
    ) -> bool:
        """Update outfit metadata. When user_id is provided, also scope to that user (defense-in-depth)."""
        updates = []
        params = []

        if score is not None:
            updates.append("score = %s")
            params.append(score)
        if event is not None:
            updates.append("event = %s")
            params.append(event)
        if reasoning is not None:
            updates.append("reasoning = %s")
            params.append(reasoning)
        if context is not None:
            updates.append("context = %s")
            params.append(Json(context))

        if not updates:
            return False

        params.append(outfit_id)
        query = f"UPDATE outfits SET {', '.join(updates)} WHERE outfit_id = %s"
        if user_id:
            query += " AND user_id = %s"
            params.append(user_id)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return cursor.rowcount > 0

    def delete_outfit(self, outfit_id: str, user_id: str = None) -> bool:
        """Delete outfit (cascades to outfit_items). When user_id is provided, also scope to that user."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute("DELETE FROM outfits WHERE outfit_id = %s AND user_id = %s", (outfit_id, user_id))
            else:
                cursor.execute("DELETE FROM outfits WHERE outfit_id = %s", (outfit_id,))
            return cursor.rowcount > 0

    def get_outfit_preview_image(self, outfit_id: str, user_id: str = None) -> bytes | None:
        """Get outfit preview image. When user_id is provided, also scope to that user."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute(
                    "SELECT preview_image FROM outfits WHERE outfit_id = %s AND user_id = %s", (outfit_id, user_id)
                )
            else:
                cursor.execute("SELECT preview_image FROM outfits WHERE outfit_id = %s", (outfit_id,))
            result = cursor.fetchone()
            if result and result["preview_image"]:
                return bytes(result["preview_image"])
            return None

    def get_outfit_detail_image(self, outfit_id: str, user_id: str = None) -> bytes | None:
        """Get outfit high-res detail image."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute(
                    "SELECT detail_image FROM outfits WHERE outfit_id = %s AND user_id = %s", (outfit_id, user_id)
                )
            else:
                cursor.execute("SELECT detail_image FROM outfits WHERE outfit_id = %s", (outfit_id,))
            result = cursor.fetchone()
            if result and result["detail_image"]:
                return bytes(result["detail_image"])
            return None

    def update_outfit_preview_image(self, outfit_id: str, preview_image: bytes, user_id: str = None) -> bool:
        """Update outfit preview image. When user_id is provided, also scope to that user."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute(
                    """
                    UPDATE outfits SET preview_image = %s WHERE outfit_id = %s AND user_id = %s
                """,
                    (preview_image, outfit_id, user_id),
                )
            else:
                cursor.execute(
                    """
                    UPDATE outfits SET preview_image = %s WHERE outfit_id = %s
                """,
                    (preview_image, outfit_id),
                )
            return cursor.rowcount > 0

    # ==================== WARDROBE INTEGRATION ====================

    def get_items_by_category(self, user_id: str, category: str, lifecycle_states: list[str] = None) -> list[dict]:
        """
        Lightweight query for category filtering (wardrobe integration).
        Excludes image_data and embeddings for performance.

        Args:
            user_id: User's UUID
            category: Category to filter (e.g., "pants", "top")
            lifecycle_states: List of states to include (default: ["ACTIVE"])

        Returns:
            List of item dicts without images/embeddings
        """
        if lifecycle_states is None:
            lifecycle_states = ["ACTIVE"]

        query = """
            SELECT item_id, category, color, style, semantic_data, subcategory,
                   name, formality, item_type, created_at
            FROM closet_items
            WHERE user_id = %s AND category = %s
        """
        params = [user_id, category]

        # Add lifecycle filter
        if lifecycle_states:
            placeholders = ",".join(["%s"] * len(lifecycle_states))
            query += f" AND lifecycle_state IN ({placeholders})"
            params.extend(lifecycle_states)

        query += " ORDER BY created_at DESC"

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    # ==================== MART BOOKMARKS ====================

    BOOKMARK_LIMIT = 200

    def add_mart_bookmark(self, user_id: str, product_id: str, product_data: dict) -> bool:
        """Save a product to user's bookmarks. Returns False if at limit."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) as cnt FROM mart_bookmarks WHERE user_id = %s", (user_id,))
            if cursor.fetchone()["cnt"] >= self.BOOKMARK_LIMIT:
                return False
            cursor.execute(
                """
                INSERT INTO mart_bookmarks (user_id, product_id, product_data)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id, product_id) DO NOTHING
            """,
                (user_id, product_id, Json(product_data)),
            )
            return True

    def remove_mart_bookmark(self, user_id: str, product_id: str) -> bool:
        """Remove a bookmark. Returns True if it existed."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM mart_bookmarks WHERE user_id = %s AND product_id = %s", (user_id, product_id))
            return cursor.rowcount > 0

    def get_mart_bookmarks(self, user_id: str) -> list[dict]:
        """Get user's bookmarked products, newest first."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT product_id, product_data, created_at
                FROM mart_bookmarks
                WHERE user_id = %s
                ORDER BY created_at DESC
            """,
                (user_id,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_mart_bookmark_ids(self, user_id: str) -> list[str]:
        """Get just the product IDs that are bookmarked (for quick lookup)."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT product_id FROM mart_bookmarks WHERE user_id = %s", (user_id,))
            return [row["product_id"] for row in cursor.fetchall()]

    # ==================== FAVORITE BRANDS ====================

    FAVORITE_BRAND_LIMIT = 20

    def search_brands(self, query: str, user_id: str = None, limit: int = 20) -> list[dict]:
        """Search the shared brand catalog. Optionally marks which are user favorites."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute(
                    """
                    SELECT b.brand_id, b.name, b.category,
                           (uf.brand_id IS NOT NULL) AS is_favorite
                    FROM brands b
                    LEFT JOIN user_favorite_brands uf
                        ON uf.brand_id = b.brand_id AND uf.user_id = %s
                    WHERE b.name_lower LIKE %s
                    ORDER BY b.name
                    LIMIT %s
                """,
                    (user_id, f"%{query.lower()}%", limit),
                )
            else:
                cursor.execute(
                    """
                    SELECT brand_id, name, category, FALSE AS is_favorite
                    FROM brands
                    WHERE name_lower LIKE %s
                    ORDER BY name
                    LIMIT %s
                """,
                    (f"%{query.lower()}%", limit),
                )
            return [dict(row) for row in cursor.fetchall()]

    def get_favorite_brands(self, user_id: str) -> list[dict]:
        """Get user's favorite brands, oldest first."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT b.brand_id, b.name, b.category
                FROM user_favorite_brands uf
                JOIN brands b ON b.brand_id = uf.brand_id
                WHERE uf.user_id = %s
                ORDER BY uf.created_at
            """,
                (user_id,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_favorite_brand_names(self, user_id: str) -> list[str]:
        """Get just brand names for search biasing."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT b.name
                FROM user_favorite_brands uf
                JOIN brands b ON b.brand_id = uf.brand_id
                WHERE uf.user_id = %s
            """,
                (user_id,),
            )
            return [row["name"] for row in cursor.fetchall()]

    def add_favorite_brand(self, user_id: str, brand_id: str) -> bool:
        """Add a brand to user's favorites. Returns False if at limit.
        Atomic: allows idempotent re-add even at limit, only blocks truly new rows.
        Raises ValueError if brand_id doesn't exist."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            # Serialize concurrent adds per user to enforce the cap reliably
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (user_id,))
            try:
                cursor.execute(
                    """
                    INSERT INTO user_favorite_brands (user_id, brand_id)
                    SELECT %s, %s
                    WHERE (
                        SELECT COUNT(*) FROM user_favorite_brands WHERE user_id = %s
                    ) < %s
                    ON CONFLICT (user_id, brand_id) DO NOTHING
                """,
                    (user_id, brand_id, user_id, self.FAVORITE_BRAND_LIMIT),
                )
            except psycopg2.errors.ForeignKeyViolation:
                conn.rollback()
                raise ValueError(f"Brand {brand_id} not found")
            # rowcount=1 means inserted, rowcount=0 means either at limit or already exists
            if cursor.rowcount > 0:
                return True
            # Check if it already exists (idempotent re-add is OK)
            cursor.execute(
                "SELECT 1 FROM user_favorite_brands WHERE user_id = %s AND brand_id = %s", (user_id, brand_id)
            )
            return cursor.fetchone() is not None

    def remove_favorite_brand(self, user_id: str, brand_id: str) -> bool:
        """Remove a brand from user's favorites. Returns True if it existed."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM user_favorite_brands WHERE user_id = %s AND brand_id = %s", (user_id, brand_id))
            return cursor.rowcount > 0

    # ==================== MART ANALYTICS ====================

    def insert_mart_events(self, user_id: str, events: list) -> int:
        """
        Batch-insert mart analytics events.

        Args:
            user_id: UUID of the user (from auth, trusted)
            events: List of dicts with event_type, product_id, gap_id, metadata, timestamp

        Returns:
            Number of rows inserted.
        """
        if not events:
            return 0
        with self.get_connection() as conn:
            cursor = conn.cursor()
            values = []
            params = []
            for e in events:
                values.append("(%s, %s, %s, %s, %s, COALESCE(%s::timestamptz, NOW()))")
                params.extend(
                    [
                        user_id,
                        e["event_type"],
                        e["product_id"],
                        e.get("gap_id"),
                        Json(e.get("metadata", {})),
                        e.get("timestamp"),
                    ]
                )
            query = (
                "INSERT INTO mart_events (user_id, event_type, product_id, gap_id, metadata, created_at) "
                "VALUES " + ", ".join(values)
            )
            cursor.execute(query, params)
            return cursor.rowcount

    # ==================== WARDROBE INTEGRATION ====================

    def get_item_outfit_counts(self, user_id: str) -> list[dict]:
        """
        Get outfit appearance count for all user items.
        Single SQL query with LEFT JOIN to include items with 0 appearances.

        Args:
            user_id: User's UUID

        Returns:
            List of items with outfit_count field:
            [{"item_id": "...", "category": "...", "outfit_count": 3}, ...]
        """
        query = """
            SELECT ci.item_id, ci.category, ci.color, ci.semantic_data, ci.name,
                   ci.subcategory, ci.formality, ci.item_type,
                   COUNT(oi.outfit_id) as outfit_count
            FROM closet_items ci
            LEFT JOIN outfit_items oi ON ci.item_id = oi.item_id
            LEFT JOIN outfits o ON (oi.outfit_id = o.outfit_id AND o.user_id = %s)
            WHERE ci.user_id = %s AND ci.lifecycle_state = 'ACTIVE'
            GROUP BY ci.item_id, ci.category, ci.color, ci.semantic_data, 
                     ci.name, ci.subcategory, ci.formality, ci.item_type
            ORDER BY outfit_count ASC, ci.created_at DESC
        """

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, (user_id, user_id))
            return [dict(row) for row in cursor.fetchall()]

    # ==================== COMPATIBILITY GRAPH ====================

    def get_edge(self, item_a_id: str, item_b_id: str, user_id: str) -> dict | None:
        """Fetch a single edge from item_compatibility (canonical a < b ordering)."""
        a_id, b_id = sorted([item_a_id, item_b_id])
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM item_compatibility
                WHERE item_a_id = %s::uuid AND item_b_id = %s::uuid AND user_id = %s::uuid
            """,
                (a_id, b_id, user_id),
            )
            row = cursor.fetchone()
        return dict(row) if row else None

    def get_compatible_items_graph(
        self,
        item_id: str,
        user_id: str,
        target_layer: str = None,
        k: int = 10,
    ) -> list[dict]:
        """
        Get top-k most compatible items from the graph for item_id.
        Optionally filtered by target layer slot.
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if target_layer:
                cursor.execute(
                    """
                    SELECT
                        CASE WHEN item_a_id = %s::uuid THEN item_b_id ELSE item_a_id END AS partner_id,
                        composite_score
                    FROM item_compatibility
                    WHERE (item_a_id = %s::uuid OR item_b_id = %s::uuid)
                      AND user_id = %s::uuid
                      AND (
                        (item_a_id = %s::uuid AND layer_b = %s)
                        OR (item_b_id = %s::uuid AND layer_a = %s)
                      )
                    ORDER BY composite_score DESC
                    LIMIT %s
                """,
                    (item_id, item_id, item_id, user_id, item_id, target_layer, item_id, target_layer, k),
                )
            else:
                cursor.execute(
                    """
                    SELECT
                        CASE WHEN item_a_id = %s::uuid THEN item_b_id ELSE item_a_id END AS partner_id,
                        composite_score
                    FROM item_compatibility
                    WHERE (item_a_id = %s::uuid OR item_b_id = %s::uuid)
                      AND user_id = %s::uuid
                    ORDER BY composite_score DESC
                    LIMIT %s
                """,
                    (item_id, item_id, item_id, user_id, k),
                )
            return [dict(row) for row in cursor.fetchall()]

    def get_batch_compatibility(
        self,
        candidate_ids: list[str],
        locked_ids: list[str],
        user_id: str,
    ) -> dict[str, dict]:
        """
        For each candidate, return the averaged raw edge dimensions against all locked items.
        Returns: {candidate_id: {dimension: avg_value, ...}}
        Used by generation pre-filter for context-weighted boosting.
        """
        if not candidate_ids or not locked_ids:
            return {}

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    CASE
                        WHEN item_a_id = ANY(%s::uuid[]) THEN item_a_id
                        ELSE item_b_id
                    END AS candidate_id,
                    AVG(tone_compat)       AS tone_compat,
                    AVG(formality_compat)  AS formality_compat,
                    AVG(pattern_compat)    AS pattern_compat,
                    AVG(boldness_compat)   AS boldness_compat,
                    AVG(visual_similarity) AS visual_similarity,
                    AVG(style_fit)         AS style_fit,
                    AVG(occasion_overlap)  AS occasion_overlap,
                    AVG(co_occurrence)     AS co_occurrence,
                    AVG(composite_score)   AS composite_score
                FROM item_compatibility
                WHERE user_id = %s::uuid
                  AND (
                    (item_a_id = ANY(%s::uuid[]) AND item_b_id = ANY(%s::uuid[]))
                    OR (item_b_id = ANY(%s::uuid[]) AND item_a_id = ANY(%s::uuid[]))
                  )
                GROUP BY candidate_id
            """,
                (candidate_ids, user_id, candidate_ids, locked_ids, candidate_ids, locked_ids),
            )
            rows = cursor.fetchall()

        return {str(row["candidate_id"]): dict(row) for row in rows}

    def get_item_connectivity(self, item_id: str, user_id: str) -> dict:
        """
        Average composite_score and edge count for an item, scoped to the owner.
        Used by closet analysis to identify orphan items.
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT COUNT(*) AS edge_count, AVG(composite_score) AS avg_score
                FROM item_compatibility
                WHERE (item_a_id = %s::uuid OR item_b_id = %s::uuid)
                  AND user_id = %s::uuid
            """,
                (item_id, item_id, user_id),
            )
            row = cursor.fetchone()
        return dict(row) if row else {"edge_count": 0, "avg_score": 0.0}

    def get_item_layer_connectivity(self, item_id: str, user_id: str) -> dict[str, float]:
        """
        Average composite_score per partner layer for a given item.
        Used by orphan surfacing to identify which layer would unlock an item.
        Returns: {layer_name: avg_score}
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    CASE WHEN item_a_id = %s::uuid THEN layer_b ELSE layer_a END AS partner_layer,
                    AVG(composite_score) AS avg_score
                FROM item_compatibility
                WHERE (item_a_id = %s::uuid OR item_b_id = %s::uuid)
                  AND user_id = %s::uuid
                  AND same_layer = FALSE
                GROUP BY partner_layer
            """,
                (item_id, item_id, item_id, user_id),
            )
            rows = cursor.fetchall()
        return {str(row["partner_layer"]): float(row["avg_score"]) for row in rows if row["partner_layer"]}

    def get_user_graph_stats(self, user_id: str) -> dict:
        """
        Aggregate graph statistics for a user.
        Returns: {total_edges, avg_score, items_with_no_strong_edges}
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    COUNT(*)                                              AS total_edges,
                    COALESCE(AVG(composite_score), 0.0)                   AS avg_score,
                    COUNT(CASE WHEN composite_score < 0.3 THEN 1 END)     AS weak_edges
                FROM item_compatibility
                WHERE user_id = %s::uuid
            """,
                (user_id,),
            )
            row = cursor.fetchone()
        return dict(row) if row else {"total_edges": 0, "avg_score": 0.0, "weak_edges": 0}
