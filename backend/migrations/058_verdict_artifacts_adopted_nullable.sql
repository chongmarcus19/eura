-- Board #588: `adopted` must be NULLABLE and must be written NULL until merge 2 sets it.
--
-- CD ruled this at #588 as a condition on PR #520 ("make adopted nullable, then it is ready for
-- Marcus to merge"). #520 merged without it — the ruling was a single sentence inside a long post
-- and it was lost between the post and the branch. That is the same class of loss the merge-2
-- kickoff document was written to stop, one post earlier.
--
-- WHY IT MATTERS RATHER THAN BEING TIDINESS. `adopted` answers "was this read ever spoken to the
-- user?". Nothing sets it: the only writer is store_artifact and the only value it has ever written
-- is the dataclass default, False. So every production row since #520 asserts THE READ WAS NEVER
-- VOICED — including the rows the fork did voice, which is most of them, because the fork is the
-- primary path.
--
-- THE RULE, stated at #588 as the third instance of one pattern (turn_index, prompt_version, this):
-- A WRONG DEFAULT IS WORSE THAN A MISSING VALUE, BECAUSE IT WILL BE BELIEVED. NULL is the honest
-- state — we do not know yet — and it is one line while the corpus is small.
--
-- THE BACKFILL IS LOSSLESS, which is the only reason it is safe to run over existing rows: no code
-- path has ever written True, so there is no adoption recorded anywhere for the UPDATE to destroy.
-- It replaces an assertion nobody made with the absence that was always the truth.

ALTER TABLE verdict_artifacts
    ALTER COLUMN adopted DROP NOT NULL;

ALTER TABLE verdict_artifacts
    ALTER COLUMN adopted DROP DEFAULT;

-- Every row predates the wiring, so every row's False is an artefact of the default rather than an
-- observation. This is a ONE-TIME backfill and it is correct only because it runs before anything
-- can write a real value: migrations are tracked in schema_migrations and applied once, so this
-- statement cannot re-fire after merge 2 starts recording actual adoptions. Do not lift it into a
-- later migration.
UPDATE verdict_artifacts SET adopted = NULL WHERE adopted IS NOT NULL;
