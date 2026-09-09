-- Session activity: the durable record that a session EXISTED.
--
-- WHY. The go/no-go seed metric is W4 retention, and it could not be computed —
-- not approximately, at all — because there was no sessions table. A "session" in
-- this codebase is a UUID minted in-process by SessionState and stamped onto rows
-- in raw_session_logs / turn_records / distilled_sessions; it lived only on the
-- in-memory controller. Nothing recorded that a session began, when, how long it
-- ran, or whether it was voice or text.
--
-- THE ROW IS WRITTEN FROM THE TURN PATH, NOT THE SESSION-END PATH, and that is the
-- whole design. Two leaks make an end-write wrong:
--
--   1. Railway redeploys. The lifespan shutdown (api/main.py) never iterates
--      hume._controllers and never calls on_session_end_async(); close_pool() runs
--      unconditionally. _finalize_session_end then opens with a 10s grace sleep, so
--      a socket closing during a deploy loses the write before it starts.
--   2. Text has no session end at all. api/routes/conversation.py caches controllers
--      in a TTLCache(ttl=900) and eviction discards them without ending the session.
--
-- Writing on every turn means any session with at least one turn is on disk no
-- matter how the process died.
--
-- ended_at IS NULL MEANS "THE END WRITE WAS LOST", NOT "THE SESSION IS LIVE".
-- Read it that way. `last_turn_at` is the durable proxy for when a session stopped,
-- and it is the column to use for duration; `ended_at` is a refinement that lands
-- when the session got to close cleanly.
--
-- INVARIANT WHEN PRESENT: ended_at >= last_turn_at. The stamp is taken AFTER the
-- session-end drain (mira_controller._run_session_end stage 2b) precisely so this
-- holds — the drained turn-writes bump `last_turn_at`, and stamping before them
-- produced rows where `ended_at - started_at` was quietly short. So
--     duration = COALESCE(ended_at, last_turn_at) - started_at
-- is correct for both the closed and the lost-end case. A future reader will be tempted to treat a
-- NULL here as a bug and "fix" it by backfilling from the process — there is no
-- process left to ask. Do not add a NOT NULL.
--
-- NO cohort_week COLUMN, deliberately. Migration 053 states the house rule — a field
-- earns a column only if a query FILTERS or JOINS on it — and a denormalized cohort
-- is a derived value that goes stale the moment a row is backfilled or written out of
-- order. Cohort is computed from MIN(started_at) per user in docs/analytics/retention.sql,
-- which is self-healing and costs nothing at this scale.
--
-- CASCADE FROM users is the same ruling as user_feedback (070): these rows describe a
-- person's usage and must leave with the account rather than aging out.

CREATE TABLE IF NOT EXISTS session_activity (
    -- The CONTROLLER's session UUID (SessionState), never Hume's chatId. Every memory
    -- write keys on this one, so it is what joins to raw_session_logs / turn_records.
    session_id   UUID        PRIMARY KEY,
    user_id      UUID        NOT NULL,
    -- 'voice' | 'text'. Value domain matches onboarding_runs.input_mode (migration 061);
    -- named `modality` because that is what the controller calls it (self.modality).
    modality     TEXT        NOT NULL,
    started_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    -- Bumped on every turn. THE durable end-of-session signal — see the header.
    last_turn_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at     TIMESTAMPTZ,
    turn_count   INTEGER     NOT NULL DEFAULT 0,

    CONSTRAINT fk_session_activity_user FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE,

    -- A CHECK, not a PG enum, per 070's reasoning: extending a CHECK is one migration
    -- line, extending an enum is a type alteration that cannot run in every transaction
    -- shape. A third modality is plausible (an async/text-ticket path).
    CONSTRAINT ck_session_activity_modality
        CHECK (modality IN ('voice', 'text'))
);

-- The retention read: every session for one user, oldest first, to find their first week.
CREATE INDEX IF NOT EXISTS idx_session_activity_user_started
    ON session_activity (user_id, started_at);

-- The cohort sweep: all sessions in a date window, across all users.
CREATE INDEX IF NOT EXISTS idx_session_activity_started
    ON session_activity (started_at);
