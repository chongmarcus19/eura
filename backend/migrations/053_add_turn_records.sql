-- Per-turn record carrier (board #127). One row per coaching turn, enough to
-- answer "why did she say that?" without opening logs.
--
-- SHAPE: six promoted columns + a JSONB payload. The promotion rule is narrow on
-- purpose — a field earns a column only if a query FILTERS or JOINS on it:
--
--   session_id, user_id, turn_number  join key + ordering
--   created_at                        retention + ordering
--   intent                            the coarse slice you group by
--   prompt_prefix_sha256              the drift query is literally
--                                     GROUP BY session_id, prompt_prefix_sha256
--
-- Everything else — decided_by, handler, knowledge_selected, taste_state,
-- mart_events, timings, cache tokens — is a payload key. Board #127 holds the
-- field list as a DRAFT until three genuinely-bad turns have been identified, so
-- the table is deliberately built to absorb new fields with no ALTER, no
-- migration, and no deploy ordering.
--
-- session_id has NO foreign key. The session boundary is being unified in a
-- parallel change; a bare UUID column is the clean seam and can gain the FK
-- later without touching a stored row.
--
-- user_id DOES cascade from users: this table holds verbatim prompt context
-- (the SESSION CONTEXT block includes what the user said), so deleting a user
-- must take it with them rather than leaving it to age out over 30 days.

CREATE TABLE IF NOT EXISTS turn_records (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL,
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    turn_number INTEGER NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    intent TEXT,
    prompt_prefix_sha256 CHAR(64),
    payload JSONB NOT NULL DEFAULT '{}'::jsonb
);

-- Replay one session in order — the primary read.
CREATE INDEX IF NOT EXISTS idx_turn_records_session
    ON turn_records(session_id, turn_number);

-- Retention sweep, and "what happened in the last hour".
CREATE INDEX IF NOT EXISTS idx_turn_records_created
    ON turn_records(created_at);

-- "Which of this user's turns looked like this" without a session in hand.
CREATE INDEX IF NOT EXISTS idx_turn_records_user_created
    ON turn_records(user_id, created_at DESC);

-- The cache-thrash query: does the prefix hash change WITHIN a session? A
-- session with more than one distinct hash re-read the ~15.4k-token cached
-- prefix mid-flight, which is the theory PR #433's cache_write numbers exist to
-- test. Partial index — turns with no coaching prompt (greeting fast path,
-- errors) are noise here.
CREATE INDEX IF NOT EXISTS idx_turn_records_prefix
    ON turn_records(session_id, prompt_prefix_sha256)
    WHERE prompt_prefix_sha256 IS NOT NULL;

-- Content-addressed prompt prefixes. The board asked for "full prefix ONCE per
-- session + sha256 per turn"; keying by hash is cheaper (the prefix is identical
-- across sessions, so this stores it once globally rather than once per session)
-- and more useful (when a hash flips mid-session, BOTH sides are stored, so the
-- diff the snapshot exists for is actually available).
CREATE TABLE IF NOT EXISTS turn_prompt_prefixes (
    prefix_sha256 CHAR(64) PRIMARY KEY,
    prefix_text TEXT NOT NULL,
    prefix_chars INTEGER NOT NULL,
    first_seen_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_turn_prompt_prefixes_first_seen
    ON turn_prompt_prefixes(first_seen_at);
