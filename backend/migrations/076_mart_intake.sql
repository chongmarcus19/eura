-- Mart intake: the web "make your mart" form on eura.style/make (Meta ads demand test).
--
-- WHAT THIS IS FOR. Someone describes what they're shopping for, one line per thing, on
-- the web — no account, no app install. Each line becomes its own mart (unless they chose
-- to combine lines). Founders curate the first finds by hand within 48h and deliver them
-- by email with a magic link. Nothing is shown instantly: the engine isn't good enough yet
-- to be the first impression, so the founders are the engine for the first marts, and
-- every review decision is logged so it can later train/grade the engine.
--
-- FIVE TABLES:
--   mart_submissions  one form submit: email, raw brief, sizes, the /marts/parse result
--   marts             one per line-group; what gets reviewed, delivered and refined
--   mart_references   photos (S3 keys) and Pinterest boards; mart_id NULL = "match it for me"
--   mart_items        candidates and decisions (the review tool writes these)
--   mart_request_events  shop clicks, refine, reserve-a-spot — the demand-test scorecard.
--                     NOT `mart_events`: that name is the in-app feed's tracking table
--                     (schema.sql, tracking.py) with different columns, and IF NOT EXISTS
--                     would silently skip ours and then fail on the index.
--
-- NO USER FOREIGN KEY ON THE WAY IN. Submitters have no account. `marts.user_id` is
-- nullable and only set if the same email later claims the marts in the app; deletion of
-- that account then cascades. Anonymous rows are deleted by email on request.
--
-- PHOTOS ARE NOT IN THE DATABASE. mart_references.s3_key points at
-- marts/<submission_id>/... in the existing bucket, so deleting a submission's photos is
-- one prefix. Retention is a founder decision still open — do not add a lifecycle rule
-- here; this migration only makes deletion possible.
--
-- CHECKs, not enums, per 070: these sets will grow (statuses, event types) and an ALTER
-- TYPE in a migration is worse than editing a CHECK.

CREATE TABLE IF NOT EXISTS mart_submissions (
    id           UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    email        TEXT        NOT NULL,
    -- The lines as typed, joined by newlines. Kept raw for review even though `marts`
    -- holds the structured version: what someone actually wrote is the evidence.
    brief        TEXT        NOT NULL,
    sizes        TEXT,
    -- POST /marts/parse output for these lines (kinds, stated facts, groups). Untrusted:
    -- it arrives from the browser. Review reads it as a hint, never as a decision.
    parsed       JSONB,
    hook         TEXT,
    placement    TEXT,
    utm          JSONB       NOT NULL DEFAULT '{}'::jsonb,
    -- Photos that failed to reach S3. The submission is saved anyway (losing a brief is
    -- worse than losing a photo); this tells the reviewer something is missing.
    upload_errors INTEGER    NOT NULL DEFAULT 0,

    CONSTRAINT ck_mart_submissions_email CHECK (length(email) BETWEEN 3 AND 254),
    CONSTRAINT ck_mart_submissions_brief CHECK (length(brief) BETWEEN 1 AND 4000),
    CONSTRAINT ck_mart_submissions_placement CHECK (placement IS NULL OR placement IN ('page', 'popup'))
);

CREATE INDEX IF NOT EXISTS idx_mart_submissions_created ON mart_submissions (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_mart_submissions_email ON mart_submissions (lower(email));

CREATE TABLE IF NOT EXISTS marts (
    id            UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    submission_id UUID        NOT NULL REFERENCES mart_submissions(id) ON DELETE CASCADE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    email         TEXT        NOT NULL,
    -- Set only when the email claims the mart in the app.
    user_id       UUID        REFERENCES users(user_id) ON DELETE CASCADE,
    name          TEXT        NOT NULL,
    -- [{label, max_price_usd|null, question|null, answer|null}], one per line in this mart.
    -- Budgets stay per line even when lines are combined.
    lines         JSONB       NOT NULL,
    -- Dated, switch-off-able rules: "no winter clothes until December", "I've come round
    -- to olive". Entries are deactivated, never deleted, so Undo is free. Written by hand
    -- during review for now; Refine on the mart page writes the same shape later.
    preferences   JSONB       NOT NULL DEFAULT '[]'::jsonb,
    status        TEXT        NOT NULL DEFAULT 'received',
    -- sha256 of the magic-link token. The token itself is only ever in the email.
    access_token_hash TEXT,
    delivered_at  TIMESTAMPTZ,

    CONSTRAINT ck_marts_status CHECK (status IN ('received', 'in_review', 'delivered', 'archived')),
    CONSTRAINT ck_marts_lines CHECK (jsonb_typeof(lines) = 'array' AND jsonb_array_length(lines) BETWEEN 1 AND 6),
    CONSTRAINT ck_marts_preferences CHECK (jsonb_typeof(preferences) = 'array')
);

CREATE INDEX IF NOT EXISTS idx_marts_submission ON marts (submission_id);
CREATE INDEX IF NOT EXISTS idx_marts_status_created ON marts (status, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_marts_access_token ON marts (access_token_hash) WHERE access_token_hash IS NOT NULL;

CREATE TABLE IF NOT EXISTS mart_references (
    id            UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    submission_id UUID        NOT NULL REFERENCES mart_submissions(id) ON DELETE CASCADE,
    -- NULL = "Match it for me": the reviewer (later, a background job) assigns it.
    mart_id       UUID        REFERENCES marts(id) ON DELETE SET NULL,
    kind          TEXT        NOT NULL,
    s3_key        TEXT,
    url           TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT ck_mart_references_kind CHECK (kind IN ('photo', 'board')),
    CONSTRAINT ck_mart_references_target CHECK (
        (kind = 'photo' AND s3_key IS NOT NULL) OR (kind = 'board' AND url IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_mart_references_submission ON mart_references (submission_id);

CREATE TABLE IF NOT EXISTS mart_items (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    mart_id     UUID        NOT NULL REFERENCES marts(id) ON DELETE CASCADE,
    batch_no    INTEGER     NOT NULL DEFAULT 1,
    -- Which line of the mart this piece is for (index into marts.lines), so a combined
    -- mart can still hold each line to its own budget.
    line_index  INTEGER,
    title       TEXT        NOT NULL,
    brand       TEXT,
    price_usd   NUMERIC(10, 2),
    url         TEXT        NOT NULL,
    image_url   TEXT,
    source      TEXT        NOT NULL DEFAULT 'manual',
    status      TEXT        NOT NULL DEFAULT 'candidate',
    -- Why it was rejected: off-brief, wrong price, junk source, duplicate, bad image,
    -- wrong variant. Free text by design until the set settles.
    reason_tag  TEXT,
    position    INTEGER,
    decided_at  TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT ck_mart_items_source CHECK (source IN ('engine', 'manual')),
    CONSTRAINT ck_mart_items_status CHECK (status IN ('candidate', 'approved', 'rejected'))
);

CREATE INDEX IF NOT EXISTS idx_mart_items_mart ON mart_items (mart_id, batch_no, position);

CREATE TABLE IF NOT EXISTS mart_request_events (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    mart_id     UUID        NOT NULL REFERENCES marts(id) ON DELETE CASCADE,
    type        TEXT        NOT NULL,
    meta        JSONB       NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT ck_mart_request_events_type CHECK (length(type) BETWEEN 1 AND 64)
);

CREATE INDEX IF NOT EXISTS idx_mart_request_events_mart ON mart_request_events (mart_id, created_at);
