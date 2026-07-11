-- Persistent sandbox metadata (CD #294 "DB later"): the dev sandbox's EXPERIMENT bookkeeping.
--
-- The sandbox's Mart LEDGER now converges onto the prod seam (users.mart_state) — see DbStateStore
-- in services/sim/harness/state_store.py. This table holds ONLY the sandbox-only metadata that has
-- no prod home: persona/variant, the seed card, and the delta + coaching history the arc report
-- reads. `payload` is that metadata dict, keyed by the test_-prefixed slug; every writer is
-- `require_sandbox_slug`-guarded (test_* only).
--
-- Previously the local-JSON fixtures dir was EPHEMERAL on Railway (no mounted volume, reset every
-- redeploy). DbStateStore ALSO self-bootstraps this table (CREATE TABLE IF NOT EXISTS) so the
-- sandbox works whether or not this migration has been applied — this file is the schema-of-record.
CREATE TABLE IF NOT EXISTS sandbox_state (
    slug       TEXT PRIMARY KEY,
    payload    JSONB NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
