-- Persistent sandbox state (CD #294 "DB later"): the dev sandbox's Mart ledger + feed snapshot.
--
-- Previously LOCAL JSON under services/sim/harness/fixtures/sandbox_state, which is EPHEMERAL on
-- Railway (no mounted volume) and reset on every redeploy. `DbStateStore`
-- (services/sim/harness/state_store.py) persists the same payload here instead, keyed by the
-- test_-prefixed sandbox slug. Every writer is `require_sandbox_slug`-guarded (test_* only).
--
-- DbStateStore ALSO self-bootstraps this table (CREATE TABLE IF NOT EXISTS) so the sandbox works
-- whether or not this migration has been applied — this file is the schema-of-record. Idempotent.
CREATE TABLE IF NOT EXISTS sandbox_state (
    slug       TEXT PRIMARY KEY,
    payload    JSONB NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
