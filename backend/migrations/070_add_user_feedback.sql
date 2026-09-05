-- Tester feedback capture (board #221, scoped by #223).
--
-- WHY. Founder transcript review is the TestFlight readiness gate, but a tester
-- had no way to tell us WHICH transcript to read. This is that pointer.
--
-- WHAT THE SERVER OWNS vs WHAT THE CLIENT ASSERTS. `session_id` is resolved
-- SERVER-SIDE from the authed user at submit time and is never taken from the
-- request: the phone only knows Hume's chatId, while every memory write keys on
-- the controller's own UUID (api/routes/hume.py prefers the cached controller's
-- session_id so reconnects don't fragment the pipeline), so a client-sent id
-- would not join to anything. `app_version` and `platform` ARE client-asserted —
-- the server has no way to know the installed build — so they are recorded as
-- claims and never consulted for authorization.
--
-- `flags` carries the server-attached context: the resolved recent session_ids
-- (most recent first), the active EURA_* feature flag state at submit time, and
-- any client correlation hints. JSONB because none of it is filtered or joined
-- on, and because the flag set changes faster than a schema does.
--
-- session_id AND turn_id ARE NULLABLE, and turn_id has no writer today. #223 cut
-- the in-session surface (a that-wasn't-right control on LiveScreen is a bad
-- trade in the getting-ready moment pre-TestFlight), so only Settings writes
-- here and Settings has no turn. The columns stay because the shape was ratified
-- in #221 and adding them later costs a migration; `source` distinguishes the
-- writers when the second one arrives.
--
-- CASCADE FROM users IS LOAD-BEARING, not boilerplate. A feedback body is free
-- text a person typed about their own experience and will contain PII. Account
-- deletion must take it with them rather than leaving it to age out.

CREATE TABLE IF NOT EXISTS user_feedback (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     UUID        NOT NULL,
    -- Resolved server-side; NULL when the user has no sessions yet (a tester who
    -- installs, never talks to Eura, and reports that the app won't connect —
    -- which is a report we especially want).
    session_id  UUID,
    -- The logical turn id the phone receives on a `thinking_ack` frame
    -- (`humeChatId:messageCount`). No writer until an in-session surface exists.
    turn_id     TEXT,
    source      TEXT        NOT NULL,
    category    TEXT,
    body        TEXT        NOT NULL,
    app_version TEXT,
    platform    TEXT,
    flags       JSONB       NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- Named `_user` rather than `fk_user_feedback`: that name is ALREADY TAKEN by
    -- the FK on `outfit_feedback` (schema.sql), where it greps like a table that
    -- does not exist. Postgres allows the collision; a reader searching for this
    -- table should not have to disambiguate.
    CONSTRAINT fk_user_feedback_user FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE,

    -- A CHECK, not a PG ENUM. The writer set will grow (in_session is already
    -- planned) and extending a CHECK is one migration line, where extending an
    -- enum is a type alteration that cannot run inside every transaction shape.
    CONSTRAINT ck_user_feedback_source
        CHECK (source IN ('settings', 'in_session')),

    -- The category chip is optional and closed. NULL means the tester skipped it.
    CONSTRAINT ck_user_feedback_category
        CHECK (category IS NULL OR category IN ('coaching', 'shopping', 'voice', 'bug', 'other')),

    -- Storage-side backstop for the endpoint's 2000-char cap. An empty body is a
    -- submission with nothing in it — the one row that is never worth reading.
    CONSTRAINT ck_user_feedback_body
        CHECK (length(body) > 0 AND length(body) <= 2000)
);

-- The primary read: "what has this tester told us", newest first.
CREATE INDEX IF NOT EXISTS idx_user_feedback_user_created
    ON user_feedback (user_id, created_at DESC);

-- The triage read: "what came in since I last looked", across all testers.
CREATE INDEX IF NOT EXISTS idx_user_feedback_created
    ON user_feedback (created_at DESC);
