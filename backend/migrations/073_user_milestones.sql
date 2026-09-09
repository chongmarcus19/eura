-- User milestones: the onboarding funnel, first-write-wins.
--
-- WHY. Drop-off was unobservable. We could see that a user existed and that they had
-- sessions, and nothing in between — so "people install and never talk to her" and
-- "people talk to her once and never come back" looked identical from the database.
--
-- SERVER-OWNED, NO CLIENT EVENT STREAM. Every writer is an existing backend chokepoint
-- (onboarding store, the session upsert, the camera transport, the mart events batch).
-- The alternative — a generic /events endpoint the phone posts to — buys per-beat
-- resolution inside useOnboardingBeats and costs a client-asserted stream that needs a
-- name allowlist, a rate limit, and a reason to be believed. useHumeEVI already rules
-- that client-asserted session state is a hint and not a fact; this table only holds
-- facts the server witnessed.
--
-- THE ACCEPTED BLIND SPOT: the frontend beats arc (2 -> 6) has no server witness for the
-- intermediate beats, so we see onboarding_started and onboarding_complete but not where
-- inside the arc someone stalled. That is a known gap, not an oversight.
--
-- `app_open` IS DELIBERATELY ABSENT. Nothing server-side witnesses an app launch, and a
-- milestone with no writer is not a zero — it is a column that reads as a 100% drop-off
-- to anyone who does not know better. `signup` is absent for the opposite reason:
-- users.created_at already is it.
--
-- COMPOSITE PRIMARY KEY IS THE MECHANISM. (user_id, milestone) makes every writer an
-- `INSERT ... ON CONFLICT DO NOTHING` — idempotent, first-write-wins, and impossible to
-- double-count without any read-before-write or any lock. `first_at` therefore always
-- means the FIRST time, which is the only thing a funnel wants to know.
--
-- A CHECK, NOT AN ENUM, per 070: the set will grow and extending a CHECK is one line.

CREATE TABLE IF NOT EXISTS user_milestones (
    user_id   UUID        NOT NULL,
    milestone TEXT        NOT NULL,
    first_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (user_id, milestone),

    CONSTRAINT fk_user_milestones_user FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE,

    CONSTRAINT ck_user_milestones_name CHECK (milestone IN (
        'onboarding_started',
        'onboarding_complete',
        'first_real_turn',
        'first_camera_use',
        -- INTENTIONAL ACTION ONLY. `mart_events` records 'impression' too — the card
        -- merely rendering — and the single writer handles every type, so this milestone
        -- is gated inside record_milestone to card_click / modal_open / buy_click / like.
        -- Ungated it fires for anyone who scrolls past the feed, and the funnel step
        -- degenerates into "the app opened", which first_real_turn already tells us.
        'first_mart_interaction'
    ))
);

-- The funnel sweep: everyone who reached a given step, in the order they reached it.
CREATE INDEX IF NOT EXISTS idx_user_milestones_milestone_first_at
    ON user_milestones (milestone, first_at);
