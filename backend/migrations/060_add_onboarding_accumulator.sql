-- Voice-first onboarding accumulator (board #137, ruled on in #138).
--
-- Eura's onboarding becomes a spoken conversation before session 1: she plays a
-- pre-rendered Octave clip, the user answers, Whisper transcribes, a per-prompt
-- extractor pulls the one thing that prompt was designed to elicit. These two
-- tables hold that conversation until it can be written into the real stores
-- (users.known_facts, user_style_dna, users.taste_identity) at finalize.
--
-- ADD-ONLY. No existing table is touched. `users`, `user_style_dna` and every
-- memory table are unchanged; the finalize step (a later commit) reaches them
-- through their existing writers.
--
-- WHY TWO TABLES, not one accumulator with a derived state:
--   1. Finalize must happen exactly once. `onboarding_runs.status` is the row a
--      writer compare-and-swaps on (UPDATE ... WHERE status='awaiting_finalize'
--      RETURNING) — deriving "has this been finalized" from turn rows is a race.
--   2. A run is PINNED to the prompt-set and audio-manifest version it started
--      on, so re-recording clips or re-wording a prompt can never strand a user
--      mid-flow (board #137 §5 Q6). A pin needs a per-run home.
--
-- WHAT DELIBERATELY ISN'T HERE: a `distilled_sessions` row. The coaching
-- taste-identity formation window is `1 <= count_distilled_sessions <= 3` and it
-- counts ROWS, not sessions (mira_controller.py `_dispatch_taste_identity_after_distill`).
-- A row written at onboarding would consume a formation slot and close the window
-- at the end of coaching session 2 — the trap measured on the seeded-persona arc
-- in docs/analysis/ARC10_BASELINE.md. Onboarding writes raw_session_logs (append-
-- only training corpus) and calls the identity-facts merge directly instead.
-- Ruled and confirmed in board #138 Q1.

CREATE TABLE IF NOT EXISTS onboarding_runs (
    run_id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id                UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,

    -- in_progress      — still asking
    -- awaiting_finalize — every required prompt answered, writers not yet run
    -- complete         — writers ran; finalize_result records what landed
    -- abandoned        — resume window expired; rows kept, a new run supersedes it
    --
    -- CHECKed on purpose. A typo'd status doesn't fail loudly, it produces a run
    -- that `start_or_resume` neither resumes nor abandons — a user stuck at the
    -- same prompt forever, with nothing in the logs. Adding a state later costs
    -- one ALTER; that's the cheaper side of this trade.
    status                 TEXT NOT NULL DEFAULT 'in_progress'
                           CHECK (status IN ('in_progress', 'awaiting_finalize', 'complete', 'abandoned')),

    -- The two version axes, pinned at start and never rewritten for this run.
    -- prompt_set_version covers the SEQUENCE and the TEXT; audio_manifest_version
    -- covers the CLIPS. They move independently — a re-record on a new voice model
    -- changes the manifest without changing a word of what she asks.
    prompt_set_version     SMALLINT NOT NULL,
    audio_manifest_version TEXT NOT NULL,

    -- Run-wide re-ask budget. Per-prompt retries alone can still trap a user in a
    -- noisy room: seven prompts x one retry each is seven failures in a row.
    reask_count            SMALLINT NOT NULL DEFAULT 0,

    started_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_turn_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at           TIMESTAMPTZ,

    -- What finalize actually wrote (which stores, which counts, what was skipped).
    -- The debugging surface for "she came into session 1 not knowing him" — without
    -- it that question can only be answered from logs that have already rotated.
    finalize_result        JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS onboarding_accumulator (
    id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id                 UUID NOT NULL REFERENCES onboarding_runs(run_id) ON DELETE CASCADE,

    -- Denormalized from the run so the retention sweep and any per-user read
    -- don't need the join, and so the CASCADE below is direct rather than
    -- transitive. Both cascades point at the same user, so they can't disagree.
    user_id                UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,

    sequence_num           SMALLINT NOT NULL,
    prompt_id              TEXT NOT NULL,

    -- The version of the PROMPT TEXT that elicited this answer. Extractors are
    -- selected by (prompt_id, prompt_version), so a re-worded prompt is never
    -- parsed by an extractor written for the old wording.
    prompt_version         SMALLINT NOT NULL,

    transcript             TEXT,
    -- ok      — usable speech
    -- empty   — silence, too short, or a known Whisper near-silence hallucination
    -- failed  — transcription errored after its retry
    -- skipped — user skipped, or we exhausted the re-ask budget and moved on
    transcript_status      TEXT NOT NULL
                           CHECK (transcript_status IN ('ok', 'empty', 'failed', 'skipped')),
    audio_duration_ms      INTEGER,

    -- Per-prompt extractor output. Shape varies by prompt_id by design — each
    -- extractor is narrow, and a shared column set across seven different
    -- questions would be mostly NULL and immediately wrong on the eighth.
    extracted              JSONB NOT NULL DEFAULT '{}'::jsonb,
    extraction_status      TEXT NOT NULL DEFAULT 'pending'
                           CHECK (extraction_status IN ('pending', 'ok', 'empty', 'failed')),
    extraction_confidence  REAL,
    extractor_version      SMALLINT NOT NULL DEFAULT 1,

    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- THE IDEMPOTENCY KEY. A phone on a flaky connection retransmits the same turn;
-- without this, one answer becomes two rows and two Whisper bills, and the
-- sequence advances twice so a prompt is silently skipped. The writer inserts
-- ON CONFLICT DO NOTHING and reads back, which makes a retransmit a no-op that
-- returns the original result. Same failure the CLM path already guards against.
CREATE UNIQUE INDEX IF NOT EXISTS idx_onb_acc_run_seq
    ON onboarding_accumulator(run_id, sequence_num);

-- Deliberately NOT unique on (run_id, prompt_id): a re-ask after silence is the
-- same prompt at the next sequence_num, and both attempts are worth keeping.

-- Cross-run read: "everything this user has ever answered", which is what
-- finalize merges over when an abandoned run gets superseded (board #137 §5 Q4).
CREATE INDEX IF NOT EXISTS idx_onb_acc_user
    ON onboarding_accumulator(user_id, created_at DESC);

-- The resume lookup, on every entry into the voice step: newest run for this
-- user, filtered by status.
CREATE INDEX IF NOT EXISTS idx_onb_runs_user_status
    ON onboarding_runs(user_id, status, last_turn_at DESC);
