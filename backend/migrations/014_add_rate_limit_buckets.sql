-- Rate limiter storage (DB-backed sliding window)
CREATE TABLE IF NOT EXISTS rate_limit_buckets (
    key        TEXT NOT NULL,
    bucket_ts  TIMESTAMPTZ NOT NULL,
    hit_count  INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (key, bucket_ts)
);
