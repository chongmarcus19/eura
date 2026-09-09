-- Session quality: what a session COST the user, alongside the fact that it happened.
--
-- WHY THESE COLUMNS AND NOT A SECOND TABLE. Every value here is a per-session COUNTER,
-- there is exactly one row per session already (071), and the read is always "this
-- session's quality alongside its retention". A separate table would buy nothing and
-- add a join to every query. They ride 071's row and its FK cascade.
--
-- WHY IT COSTS NO EXTRA WRITE. The counters are held in memory on SessionState and
-- flushed by the `upsert_turn` that 071 already performs once per turn. Adding quality
-- to this instrument was therefore free — no new DB round-trip, no new call site on the
-- turn path.
--
-- SUM, NOT AVERAGE, for latency. A stored average cannot be re-aggregated: AVG of
-- per-session averages is not the population average unless every session has the same
-- turn count, which is exactly what varies. Read it as
--     total_latency_ms / NULLIF(turn_count, 0)
-- and aggregate the numerator and denominator separately across sessions.
--
-- reconnect_count IS VOICE-ONLY, STRUCTURALLY. Text reconnects over stateless HTTP and
-- never touches the sidecar, so a text row is 0 because the question does not apply —
-- not because it was stable. Every aggregate over this column must carry
-- `FILTER (WHERE modality = 'voice')` or it reports voice instability at roughly half
-- its true rate. docs/analytics/retention.sql does this; so must anything new.
--
-- WHAT canned_turns COUNTS, and why it was ~0 before this shipped. A canned turn is one
-- that shipped an apology instead of an answer. `_note_canned_turn` has recorded those
-- since R1 — but the three sites that ship FORK_READ_FAILED_LINE never called it, so
-- canned READS (the most common kind, a photo whose verdict didn't come together) were
-- invisible to the one instrument built to count them. Those calls land with this
-- migration. Expect the rate to rise on deploy; that is the instrument starting to work,
-- not a regression.

ALTER TABLE session_activity ADD COLUMN IF NOT EXISTS canned_turns          INTEGER NOT NULL DEFAULT 0;
ALTER TABLE session_activity ADD COLUMN IF NOT EXISTS reasoner_completions  INTEGER NOT NULL DEFAULT 0;
ALTER TABLE session_activity ADD COLUMN IF NOT EXISTS reasoner_failures     INTEGER NOT NULL DEFAULT 0;
ALTER TABLE session_activity ADD COLUMN IF NOT EXISTS reconnect_count       INTEGER NOT NULL DEFAULT 0;
ALTER TABLE session_activity ADD COLUMN IF NOT EXISTS total_latency_ms      BIGINT  NOT NULL DEFAULT 0;

-- The reliability read: "which sessions had a reasoner failure", newest first. Partial,
-- because the healthy case is the overwhelming majority and indexing it is dead weight.
CREATE INDEX IF NOT EXISTS idx_session_activity_reasoner_failures
    ON session_activity (started_at DESC)
    WHERE reasoner_failures > 0;
