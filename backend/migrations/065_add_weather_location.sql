-- 065: the user's stated city or zip, used only to resolve weather.
--
-- Replaces GPS. expo-location was removed in audit F2 — it injected two
-- boilerplate "Always" purpose strings into the Info.plist for a permission the
-- app never actually requested, and the coordinate cache it was meant to fill
-- had no writer, so Eura has never had weather at all.
--
-- A typed city or zip is better than a coordinate here: no permission prompt, no
-- background-location question from App Review, and Tomorrow.io accepts either
-- string directly as its `location` query, so nothing downstream changes
-- (services/research/research_service.py:118).
--
-- Free text on purpose. We do not geocode or validate it — Tomorrow.io either
-- resolves it or returns an error the ambient loader already swallows, and a
-- rejected-because-unrecognised setting would be a worse experience than a
-- silently unresolved one.

ALTER TABLE users ADD COLUMN IF NOT EXISTS weather_location TEXT;

COMMENT ON COLUMN users.weather_location IS
    'User-stated city or zip for weather resolution. Replaces GPS (audit F2). Free text; passed to Tomorrow.io as-is.';
