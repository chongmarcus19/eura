-- Board #584/#586: make the verdict artifact a corpus row rather than a session-lived object.
--
-- Nothing has ever written to this table from production. store_artifact had exactly two callers,
-- both offline harnesses, so the four rows in it are script runs. Every real coaching turn since
-- the reasoned path went primary computed a full structured read and discarded it. These two
-- columns are what the rows need before we start keeping them.
--
-- ADD-ONLY. Nothing to backfill.

-- WHO the read was for. The fit_block is the one per-user thing the pipeline produces, so a row
-- without user_id records the answer and throws away the question: the personalisation cannot be
-- graded, the taste half cannot be trained, and rule #342 ("taste never moves the verdict") stops
-- being checkable on real turns, since checking it means comparing one outfit across profiles.
--
-- ON DELETE CASCADE IS THE RETENTION PROMISE, NOT A CONVENIENCE. Marcus ruled these rows are kept
-- indefinitely (they are the training corpus, and a TTL would give the moat a rolling window),
-- conditional on account deletion purging them like crops and embeddings. Deletion is
-- `DELETE FROM users WHERE user_id = %s` (api/models.delete_user) and every user-scoped table
-- relies on this cascade to honour it. So the FK IS the purge path — without it the retention
-- ruling would have no deletion path, which per #586 is not a retention decision at all.
--
-- NULLABLE on purpose: offline harness runs have no real user, and forcing a fake one would put
-- rows in the corpus attributed to a person who does not exist.
ALTER TABLE verdict_artifacts
    ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES users(user_id) ON DELETE CASCADE;

-- WHICH PHOTO, without the photo. Marcus ruled frame hash and no URL (#586): full frames are
-- discarded and only per-garment crops persist, which is both shipped and advertised, so a URL
-- pointing at a full-body photo stored beside a structured judgement of how someone looks would be
-- a different product than the one users were told about.
--
-- The hash is already computed for the c2 partial-re-run cache and the #484 photo-identity guard.
-- It groups artifacts by photo across turns and sessions and detects the same outfit recurring --
-- everything the dataset needs from an image reference except the image.
ALTER TABLE verdict_artifacts
    ADD COLUMN IF NOT EXISTS frame_hash TEXT;

-- The two queries this table now has to answer: "every read for this user" (grading personalisation,
-- and the #342 cross-profile check) and "every read of this photo" (the same outfit across turns).
CREATE INDEX IF NOT EXISTS idx_verdict_artifacts_user
    ON verdict_artifacts (user_id, created_ts DESC);
CREATE INDEX IF NOT EXISTS idx_verdict_artifacts_frame
    ON verdict_artifacts (frame_hash)
    WHERE frame_hash IS NOT NULL;
