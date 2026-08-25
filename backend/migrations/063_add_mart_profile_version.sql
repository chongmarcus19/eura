-- Monotonic version of the onboarding taste inputs used to build a Mart drop.
-- Existing users remain at 0; newly written onboarding style/gender inputs bump it.
ALTER TABLE users
ADD COLUMN IF NOT EXISTS mart_profile_version INTEGER NOT NULL DEFAULT 0;
