-- 066: the human-readable name for the weather location picked in settings.
--
-- 065 stored one free-text string that was both what the user saw and what we
-- sent to Tomorrow.io. That conflated two jobs and carried the ambiguity typing
-- always has: about thirty US towns are called Springfield, and Tomorrow.io
-- picks one of them.
--
-- The picker resolves "which place did you mean" ONCE, at selection time, so
-- weather_location now holds coordinates ("40.6501,-73.9496") and this holds the
-- label to show ("Brooklyn, New York, United States"). Tomorrow.io accepts a
-- lat/lon string directly, so nothing downstream changes.
--
-- Nullable: rows written before the picker hold a typed city in
-- weather_location and nothing here, and they keep working — Tomorrow.io still
-- resolves the name, and the UI falls back to showing the raw value.

ALTER TABLE users ADD COLUMN IF NOT EXISTS weather_location_label TEXT;

COMMENT ON COLUMN users.weather_location_label IS
    'Display name for weather_location, e.g. "Brooklyn, New York, United States". Null for values typed before the city picker.';
