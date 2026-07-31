-- 055_add_verdict_artifacts.sql
-- Reasoning Multiplexer v1 (board #348) — persistence for the VerdictArtifact.
-- "THE PERSISTENCE IS THE INSTRUMENT" (#346): every phase run over the labeled set writes one
-- row here, keyed (session_id, turn_index). This is DDL only — v1 is an OFFLINE instrument and
-- there is NO live route reading or writing this table on the coaching path.
--
-- Design notes:
--   * artifact_id (uuid) is the PRIMARY KEY — unique per phase-run. (session_id, turn_index) is the
--     LOGICAL key but is NOT unique: REDLINE 3 wants run 3 and run 7 in the same table so a C-tuning
--     improvement is distinguishable from noise. The harness selects the latest run per turn.
--   * canonical distinguishes the worn outfit (true) from a counterfactual hypothesis (false, §9);
--     counterfactuals carry parent_artifact_id and never overwrite the worn row. Promotion to
--     canonical happens only on explicit adoption (adopted=true).
--   * The full frozen artifact lives in `artifact` (JSONB). A few fields are lifted into columns
--     for cheap harness queries (endpoint, canonical, disposition, execution_score, prompt_version).
-- Idempotent: CREATE ... IF NOT EXISTS throughout.

CREATE TABLE IF NOT EXISTS verdict_artifacts (
    artifact_id         UUID PRIMARY KEY,
    schema_version      TEXT        NOT NULL DEFAULT '1.0',
    session_id          TEXT        NOT NULL,
    turn_index          INTEGER     NOT NULL,
    created_ts          TIMESTAMPTZ NOT NULL DEFAULT now(),
    endpoint            TEXT        NOT NULL,                 -- outfit_photo | taste_fit
    canonical           BOOLEAN     NOT NULL DEFAULT TRUE,
    parent_artifact_id  UUID,                                -- counterfactual -> its canonical parent
    adopted             BOOLEAN     NOT NULL DEFAULT FALSE,
    disposition         TEXT,                                -- derived yes/almost/no (label: verdict)
    execution_score     INTEGER,                             -- within-intent 1-10 (null on taste_fit)
    prompt_version      TEXT,                                -- verdict/fit prompt version for run compare
    artifact            JSONB       NOT NULL                 -- the full VerdictArtifact
);

-- Latest-run-per-turn lookups + counterfactual chains.
CREATE INDEX IF NOT EXISTS idx_verdict_artifacts_turn
    ON verdict_artifacts (session_id, turn_index, created_ts DESC);
CREATE INDEX IF NOT EXISTS idx_verdict_artifacts_parent
    ON verdict_artifacts (parent_artifact_id);
CREATE INDEX IF NOT EXISTS idx_verdict_artifacts_endpoint
    ON verdict_artifacts (endpoint, canonical);
