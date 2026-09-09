-- PMF survey: the Sean Ellis "how disappointed would you be" question, once per user.
--
-- WHY IT IS SOLICITED, AND WHAT THAT REVERSES. api/routes/feedback.py and board #223
-- ruled that feedback should be "findable, not solicited" — an in-session control was
-- designed and deliberately cut. This table is the exception to that ruling, taken
-- knowingly: the Sean Ellis metric is only interpretable against a response RATE, and a
-- passive row in Settings at TestFlight cohort size returns approximately nothing. A
-- prompt nobody answers measures nothing, which is the same failure as not asking.
--
-- The concession to #223 is WHEN: after an intentional hang-up, never mid-conversation,
-- and exactly once per user for the life of the account.
--
-- UNIQUE (user_id) IS THE "ONCE" GUARANTEE, and it lives here rather than in the client
-- because the client cannot be the place: a reinstall clears local storage, and
-- useHumeEVI already records that client-asserted session state is a hint and not a
-- fact. The endpoint is ON CONFLICT DO NOTHING against this constraint, so a double
-- submit — a retry, a double tap, a second device — is one row and the FIRST answer.
--
-- ELIGIBILITY IS NOT STORED. "Session 5 or day 14, whichever comes first" is computed at
-- read time from session_activity (migration 071) and users.created_at. A stored
-- eligible-at timestamp would be a second thing to keep true, and 071 is what made the
-- session count answerable server-side in the first place.
--
-- CASCADE FROM users IS LOAD-BEARING. `alternative_text` is free text a person typed
-- about what they would use instead; it will name products, people and habits. Account
-- deletion takes it with them rather than leaving it to age out — the same ruling as
-- user_feedback (070).

CREATE TABLE IF NOT EXISTS pmf_survey (
    id                   UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    -- UNIQUE, not just indexed: this IS the once-per-user rule.
    user_id              UUID        NOT NULL UNIQUE,
    responded_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    -- 'very' | 'somewhat' | 'not'. The Sean Ellis benchmark reads the 'very' share.
    disappointment_level TEXT        NOT NULL,
    -- "What would you use instead?" Optional, and the most valuable column here: at this
    -- cohort size one sentence of it outweighs the three-way tally.
    alternative_text     TEXT,

    CONSTRAINT fk_pmf_survey_user FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE,

    -- A CHECK, not an enum, per 070. Unlike most of ours this set is genuinely closed —
    -- the three options are the instrument, and adding a fourth would make the result
    -- incomparable to every published Sean Ellis benchmark.
    CONSTRAINT ck_pmf_survey_level
        CHECK (disappointment_level IN ('very', 'somewhat', 'not')),

    -- Storage-side backstop for the endpoint's cap. An empty string is not an answer;
    -- the column is nullable and NULL is how "they skipped it" is recorded.
    CONSTRAINT ck_pmf_survey_alternative
        CHECK (alternative_text IS NULL OR (length(alternative_text) > 0 AND length(alternative_text) <= 1000))
);

-- The read: "what has the cohort said", newest first.
CREATE INDEX IF NOT EXISTS idx_pmf_survey_responded
    ON pmf_survey (responded_at DESC);
