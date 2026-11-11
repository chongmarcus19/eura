-- "Connect Pinterest" on eura.style/make: short-lived, anonymous Pinterest links.
--
-- WHY A TABLE. The web visitor has no Eura account, so the app's pinterest_connections
-- (keyed to users.user_id, NOT NULL) can't hold their token. There is no Redis/TTL store
-- on Railway, so the 24h expiry is a column and expired rows are swept on every new link.
-- Founder sign-off (Marcus, 2026-11-10).
--
-- WHAT IT HOLDS. One row per "Connect Pinterest" click, keyed by sha256(state). The state
-- itself only ever lives in the visitor's browser and the OAuth round trip. The access
-- token is Fernet-encrypted (services/mart_intake/pinterest_link.py) and the row is
-- deleted once the submission has fetched the chosen boards' pins.
--
-- mart_references.meta: what we read from a connected board (name, pins with image URLs)
-- so the review page can show it without calling Pinterest again.

CREATE TABLE IF NOT EXISTS mart_pinterest_links (
    state_hash       TEXT        PRIMARY KEY,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at       TIMESTAMPTZ NOT NULL,
    -- popup: the form stayed open and polls. redirect: the popup was blocked and the
    -- whole page went to Pinterest, so the callback sends the browser back to the form.
    mode             TEXT        NOT NULL,
    -- Where the form lives, for the redirect back: the /make page or the main-page popup.
    return_to        TEXT        NOT NULL,
    status           TEXT        NOT NULL DEFAULT 'pending',
    access_token_enc TEXT,

    CONSTRAINT ck_mart_pinterest_links_mode CHECK (mode IN ('popup', 'redirect')),
    CONSTRAINT ck_mart_pinterest_links_return CHECK (return_to IN ('page', 'popup')),
    CONSTRAINT ck_mart_pinterest_links_status CHECK (status IN ('pending', 'connected', 'denied', 'failed'))
);

CREATE INDEX IF NOT EXISTS idx_mart_pinterest_links_expires ON mart_pinterest_links (expires_at);

ALTER TABLE mart_references ADD COLUMN IF NOT EXISTS meta JSONB;
