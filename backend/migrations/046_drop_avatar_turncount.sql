-- Convergence cleanup Wave 1 follow-up (board #319 item 2): drop the two orphaned
-- columns that migration 045 deferred because they were named in explicit SQL
-- column lists. The preceding code edit removes every one of those refs, so both
-- columns are now unreferenced and safe to drop.
--
--   users.avatar               — was named in api/models.py auth register INSERT +
--                                RETURNING, the get_user_by_email/id/google/apple
--                                SELECTs, create_social_user RETURNING, update_user
--                                (param/setter/RETURNING), and _row_to_user_dict; also
--                                UserResponse/UpdateProfileRequest (api/schemas.py) and
--                                the /user/profile route. Never populated with a real
--                                value (register always INSERTed NULL; only writer was the
--                                profile-update passthrough), and the frontend does not
--                                read user.avatar. All refs removed in the same commit.
--   distilled_sessions.turn_count — was named in the prod distillation INSERT
--                                (services/memory/distillation_service.py), the MCP
--                                test-seeder INSERT (eura_mcp/profiles.py), and one
--                                harness SELECT (scripts/user_journey_harness.py). No
--                                production path READS it (session_memory.py uses
--                                SELECT *, null-safe; taste_context.py's SELECT never
--                                named it). All three refs removed in the same commit.

ALTER TABLE users DROP COLUMN IF EXISTS avatar;
ALTER TABLE distilled_sessions DROP COLUMN IF EXISTS turn_count;
