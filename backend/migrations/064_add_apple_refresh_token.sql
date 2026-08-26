-- 064: store the Apple refresh token so account deletion can revoke it (audit F5).
--
-- Apple has required since June 2022 that an app offering account deletion and
-- using Sign in with Apple call the REST revoke endpoint. We verified the
-- identity token and stopped, so there was never a refresh token to revoke and
-- the user's Apple ID kept Eura listed under Settings > Apple ID after their
-- account was gone.
--
-- Written at sign-in (the authorization code is single-use, so it cannot be
-- deferred), read once at deletion, then the row goes with the users cascade.
-- Nullable on purpose: existing accounts have none, and a failed exchange must
-- never block a sign-in.

ALTER TABLE users ADD COLUMN IF NOT EXISTS apple_refresh_token TEXT;

COMMENT ON COLUMN users.apple_refresh_token IS
    'Apple Sign-In refresh token, used only to call auth/revoke on account deletion (F5).';
