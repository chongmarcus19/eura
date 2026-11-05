-- Mart intake photos live in Postgres, not S3.
--
-- WHY. 076 stored reference photos in S3 under marts/<submission_id>/, but production
-- has no S3 configured (no bucket, no AWS credentials on Railway), so the first live
-- submission dropped its photo. Founder call (2026-11-05): keep everything in the one
-- database for now rather than stand up a bucket. Photos arrive re-encoded as JPEG at
-- <= 1600px (EXIF stripped), roughly 100-300 KB each; at demand-test volume that's
-- small, and Postgres TOASTs bytea out of line. Move to object storage if volume grows.
--
-- WHAT CHANGES. mart_references gains image_data/content_type, and a photo row must
-- carry either an s3_key (none exist; kept so the column can be reused) or image_data.
-- Deleting a submission cascades to its references, so photos go with it — the
-- per-person deletion that 076 got from the S3 prefix is kept, just by a different route.
--
-- 076 is not edited: it has already run in production.

ALTER TABLE mart_references ADD COLUMN IF NOT EXISTS image_data BYTEA;
ALTER TABLE mart_references ADD COLUMN IF NOT EXISTS content_type TEXT;

ALTER TABLE mart_references DROP CONSTRAINT IF EXISTS ck_mart_references_target;
ALTER TABLE mart_references ADD CONSTRAINT ck_mart_references_target CHECK (
    (kind = 'photo' AND (s3_key IS NOT NULL OR image_data IS NOT NULL))
    OR (kind = 'board' AND url IS NOT NULL)
);

-- Re-encoded photos are well under this; the cap stops a bug from filling the table.
ALTER TABLE mart_references DROP CONSTRAINT IF EXISTS ck_mart_references_image_size;
ALTER TABLE mart_references ADD CONSTRAINT ck_mart_references_image_size CHECK (
    image_data IS NULL OR octet_length(image_data) <= 5242880
);
