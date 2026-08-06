-- Board #616/#618: rename `adopted` -> `read_narrated`, and give it a wirer.
--
-- WHY THE RENAME. `adopted` reads as "the user adopted a suggestion". The column answers a
-- different and narrower question: DID EURA SPEAK THIS READ TO THE USER AS THE RATING? CD ruled the
-- name should match the codebase's own vocabulary for that (_last_narration_used_fork, the
-- narration path) rather than a word nobody uses for it.
--
-- THE LOCKED DEFINITION (#618, and it goes in the schema comment too so it cannot drift):
--   TRUE  = this verdict was spoken to the user AS THE RATING.
--   FALSE = a turn tried to voice it and it did not land.
--   NULL  = nobody ever asked. Three states, three different facts, and #618 ruled explicitly that
--           they must not be collapsed. "Nobody asked" is the common case and folding it into FALSE
--           would make the True/False ratio a statement about a biased subset.
--
-- WHY IT NEEDED A WIRER AT ALL. Migration 058 made the column nullable-writing-NULL on the stated
-- basis that merge 2's delivery seam would set it. #610 then ruled merge 2's seam out, so the
-- column had no wirer and the schema comment documented a seam that will not exist. This is the
-- other half of that correction.
--
-- GUARDED, following migration 011 -- the only prior RENAME COLUMN in this repo. A bare
-- ALTER ... RENAME errors if it has already run, and these migrations are expected to be re-runnable
-- without exploding. The IF EXISTS check makes a second apply a no-op instead.
--
-- NO DATA CHANGE. 058 already made it nullable, dropped the default and set every row to NULL. The
-- four pre-existing rows stay exactly as they are (#618 Q2: LEAVE them) -- they are stamped
-- schema_version 1.0 and the bump to 1.1 is what makes the difference legible without rewriting
-- history.

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'verdict_artifacts' AND column_name = 'adopted'
    ) AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'verdict_artifacts' AND column_name = 'read_narrated'
    ) THEN
        ALTER TABLE verdict_artifacts RENAME COLUMN adopted TO read_narrated;
    END IF;
END $$;

-- The corpus query this column exists to answer: "of the reads we computed, how many were ever
-- spoken?" Partial index because the interesting rows are the ones with an answer -- NULL is the
-- majority state and scanning it buys nothing.
CREATE INDEX IF NOT EXISTS idx_verdict_artifacts_read_narrated
    ON verdict_artifacts (read_narrated, created_ts DESC)
    WHERE read_narrated IS NOT NULL;
