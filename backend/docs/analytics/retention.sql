-- ============================================================================
-- W4 RETENTION — the weekly read.
--
-- Source table: `session_activity` (migration 071). One row per session, written
-- from the TURN path, so a session that ended in a Railway redeploy is still here.
-- Use `last_turn_at`, not `ended_at`, for anything about duration: a NULL
-- `ended_at` means the end write was lost, not that the session is still open.
--
-- ---------------------------------------------------------------------------
-- TWO THINGS TO READ BEFORE YOU READ A NUMBER
-- ---------------------------------------------------------------------------
--
-- 1. THE THRESHOLD IS UNCONFIRMED. This query computes W4 retention. The go/no-go
--    threshold (35% as of this writing) is not sourced from any document in this
--    repo — "W4" and "35%" appear in no markdown file here — and should be
--    confirmed with Marcus before any result is read against it. The measurement
--    is worth having regardless of where the bar lands.
--
-- 2. THE WEEK STARTS MONDAY, deliberately. `date_trunc('week', ...)` is ISO. A user
--    whose first session is Sunday night therefore lands in a DIFFERENT cohort than
--    one who starts Monday morning, and nobody notices until two charts disagree.
--    If the team thinks in Sunday-start weeks, change it in BOTH CTEs below —
--        date_trunc('week', ts + INTERVAL '1 day') - INTERVAL '1 day'
--    — because a mismatch between them silently shifts every `week_offset` by one.
--
-- AND ONE ABOUT READING THE GRID: a cohort is only readable once it is five weeks
-- old. A W4 cell on a two-week-old cohort is not a low number, it is an ABSENT one.
-- Ignore w1..w4 for any cohort_week within 5 weeks of today.
--
-- DURATION, when you need it, is
--     COALESCE(ended_at, last_turn_at) - started_at
-- which is correct in both cases. `ended_at >= last_turn_at` is an invariant on rows
-- that closed cleanly (see migration 071's header) — if you ever see it violated, the
-- session-end stamp has drifted back ahead of the drain.
--
-- Backfilled rows (backend/scripts/backfill_session_activity.py) carry
-- modality='voice' as a GUESS — the pre-071 tables never recorded it. Any modality
-- split covering weeks before 071 shipped is wrong. Cohort membership is unaffected.
-- ============================================================================


-- ---------------------------------------------------------------------------
-- 1. THE GO/NO-GO GRID. Cohort by first-session week; survivors in weeks 1-4.
-- ---------------------------------------------------------------------------
WITH first_session AS (
    SELECT user_id, date_trunc('week', MIN(started_at)) AS cohort_week
    FROM session_activity
    GROUP BY user_id
),
activity AS (
    SELECT sa.user_id,
           fs.cohort_week,
           FLOOR(EXTRACT(EPOCH FROM (date_trunc('week', sa.started_at) - fs.cohort_week))
                 / 604800)::int AS week_offset
    FROM session_activity sa
    JOIN first_session fs USING (user_id)
)
SELECT cohort_week::date,
       COUNT(DISTINCT user_id) FILTER (WHERE week_offset = 0) AS cohort_size,
       COUNT(DISTINCT user_id) FILTER (WHERE week_offset = 1) AS w1,
       COUNT(DISTINCT user_id) FILTER (WHERE week_offset = 2) AS w2,
       COUNT(DISTINCT user_id) FILTER (WHERE week_offset = 3) AS w3,
       COUNT(DISTINCT user_id) FILTER (WHERE week_offset = 4) AS w4,
       ROUND(100.0 * COUNT(DISTINCT user_id) FILTER (WHERE week_offset = 4)
             / NULLIF(COUNT(DISTINCT user_id) FILTER (WHERE week_offset = 0), 0), 1) AS w4_pct
FROM activity
GROUP BY cohort_week
ORDER BY cohort_week;


-- ---------------------------------------------------------------------------
-- 2. SANITY: is the instrument actually recording? Run this first when a number
--    looks wrong. Zero rows today means the writer is skipping (non-UUID ids —
--    grep Railway for "[SESSION_ACTIVITY] skipping writes") or the flag is off.
-- ---------------------------------------------------------------------------
SELECT date_trunc('day', started_at)::date AS day,
       COUNT(*)                            AS sessions,
       COUNT(DISTINCT user_id)             AS users,
       COUNT(*) FILTER (WHERE modality = 'voice') AS voice,
       COUNT(*) FILTER (WHERE modality = 'text')  AS text,
       -- Expected to be well under 100%. A sustained 100% means every session is
       -- dying without a clean close, which is a deploy-cadence or crash signal,
       -- not a retention one.
       ROUND(100.0 * COUNT(*) FILTER (WHERE ended_at IS NULL) / NULLIF(COUNT(*), 0), 1) AS pct_no_end_write
FROM session_activity
GROUP BY 1
ORDER BY 1 DESC
LIMIT 30;


-- ---------------------------------------------------------------------------
-- 3. ENGAGEMENT DEPTH (Tier 4). Sessions and turns per user per week.
-- ---------------------------------------------------------------------------
SELECT date_trunc('week', started_at)::date AS week,
       user_id,
       COUNT(*)        AS sessions,
       SUM(turn_count) AS turns,
       ROUND(AVG(turn_count), 1) AS turns_per_session
FROM session_activity
GROUP BY 1, 2
ORDER BY 1 DESC, sessions DESC;


-- ---------------------------------------------------------------------------
-- 4. INTER-SESSION GAP. How long people go between visits — the shape behind the
--    retention number, and the earliest signal that a cohort is drifting away.
-- ---------------------------------------------------------------------------
WITH gaps AS (
    SELECT user_id,
           started_at,
           started_at - LAG(started_at) OVER (PARTITION BY user_id ORDER BY started_at) AS gap
    FROM session_activity
)
SELECT user_id,
       COUNT(gap)                                    AS return_visits,
       ROUND(EXTRACT(EPOCH FROM AVG(gap)) / 86400.0, 1) AS avg_gap_days,
       ROUND(EXTRACT(EPOCH FROM MAX(gap)) / 86400.0, 1) AS max_gap_days
FROM gaps
WHERE gap IS NOT NULL
GROUP BY user_id
ORDER BY return_visits DESC;


-- ============================================================================
-- SESSION QUALITY (Tier 2, migration 072)
--
-- The counters are SUMS held per session. Aggregate the numerator and the
-- denominator separately — never average a per-session average.
--
-- reconnect_count IS VOICE-ONLY. Text reconnects over stateless HTTP and never
-- reaches the sidecar, so a text row is 0 because the question does not apply.
-- Any aggregate over it without FILTER (WHERE modality = 'voice') reports voice
-- instability at roughly half its true rate.
-- ============================================================================


-- ---------------------------------------------------------------------------
-- 5. RELIABILITY, WEEK BY WEEK. The headline is `pct_sessions_with_failure`:
--    what share of sessions hit at least one reasoner failure.
-- ---------------------------------------------------------------------------
SELECT date_trunc('week', started_at)::date AS week,
       COUNT(*)                                                        AS sessions,
       COUNT(*) FILTER (WHERE reasoner_failures > 0)                   AS sessions_with_failure,
       ROUND(100.0 * COUNT(*) FILTER (WHERE reasoner_failures > 0)
             / NULLIF(COUNT(*), 0), 1)                                 AS pct_sessions_with_failure,
       SUM(canned_turns)                                               AS canned_turns,
       SUM(turn_count)                                                 AS turns,
       ROUND(100.0 * SUM(canned_turns) / NULLIF(SUM(turn_count), 0), 1) AS pct_turns_canned,
       -- Voice only, deliberately. See the header.
       SUM(reconnect_count) FILTER (WHERE modality = 'voice')          AS voice_reconnects,
       COUNT(*) FILTER (WHERE modality = 'voice')                      AS voice_sessions,
       ROUND(1.0 * SUM(reconnect_count) FILTER (WHERE modality = 'voice')
             / NULLIF(COUNT(*) FILTER (WHERE modality = 'voice'), 0), 2) AS reconnects_per_voice_session
FROM session_activity
GROUP BY 1
ORDER BY 1 DESC;


-- ---------------------------------------------------------------------------
-- 6. CANNED RATE PER USER. The distinction this exists to draw: a user hitting
--    an apology on 30% of turns has a RELIABILITY problem, not a product one,
--    and reading their retention as disinterest would be the wrong conclusion.
-- ---------------------------------------------------------------------------
SELECT user_id,
       COUNT(*)          AS sessions,
       SUM(turn_count)   AS turns,
       SUM(canned_turns) AS canned,
       ROUND(100.0 * SUM(canned_turns) / NULLIF(SUM(turn_count), 0), 1) AS pct_canned,
       SUM(reasoner_failures)    AS reasoner_failures,
       SUM(reasoner_completions) AS reasoner_completions
FROM session_activity
GROUP BY user_id
HAVING SUM(turn_count) > 0
ORDER BY pct_canned DESC NULLS LAST;


-- ---------------------------------------------------------------------------
-- 7. TURN LATENCY BY MODALITY. Mean only — the per-turn distribution lives in
--    turn_records.payload.timings; this column is a sum and cannot yield a
--    percentile. If you need p95, go there.
-- ---------------------------------------------------------------------------
SELECT modality,
       COUNT(*)        AS sessions,
       SUM(turn_count) AS turns,
       ROUND(SUM(total_latency_ms) / NULLIF(SUM(turn_count), 0)) AS mean_turn_ms
FROM session_activity
WHERE total_latency_ms > 0
GROUP BY modality
ORDER BY modality;


-- ============================================================================
-- ONBOARDING FUNNEL + ENGAGEMENT DEPTH (Tiers 3 & 4, migration 073)
--
-- Every milestone is server-witnessed and first-write-wins. Two things are
-- deliberately NOT here:
--   - `app_open`: nothing server-side witnesses a launch, and a milestone with
--     no writer reads as a 100% drop-off rather than as an absent measurement.
--   - Per-beat drop-off inside the frontend beats arc (useOnboardingBeats 2->6).
--     Those beats have no server witness; we see started and complete, not where
--     inside the arc someone stalled. Known gap.
--
-- `first_mart_interaction` counts card_click / modal_open / buy_click / like.
-- NOT `impression` — that is the card rendering, not the user acting.
-- ============================================================================


-- ---------------------------------------------------------------------------
-- 8. THE FUNNEL. Survivors per step, as a share of everyone who signed up.
--    Read the DROPS, not the counts: the biggest gap between two adjacent rows
--    is where the work is.
-- ---------------------------------------------------------------------------
WITH signups AS (
    SELECT user_id, created_at FROM users
),
steps(step, ord) AS (
    VALUES ('onboarding_started', 1),
           ('onboarding_complete', 2),
           ('first_real_turn', 3),
           ('first_camera_use', 4),
           ('first_mart_interaction', 5)
)
SELECT s.ord,
       s.step,
       COUNT(m.user_id)                                                AS users_reached,
       (SELECT COUNT(*) FROM signups)                                  AS signups,
       ROUND(100.0 * COUNT(m.user_id) / NULLIF((SELECT COUNT(*) FROM signups), 0), 1) AS pct_of_signups
FROM steps s
LEFT JOIN user_milestones m ON m.milestone = s.step
GROUP BY s.ord, s.step
ORDER BY s.ord;


-- ---------------------------------------------------------------------------
-- 9. TIME TO EACH STEP. A funnel that everyone eventually completes but slowly
--    is a different problem from one people abandon; the counts above cannot
--    tell them apart.
-- ---------------------------------------------------------------------------
SELECT m.milestone,
       COUNT(*) AS users,
       ROUND(EXTRACT(EPOCH FROM percentile_cont(0.5) WITHIN GROUP (ORDER BY m.first_at - u.created_at)) / 60.0, 1)
           AS median_minutes_from_signup
FROM user_milestones m
JOIN users u USING (user_id)
GROUP BY m.milestone
ORDER BY median_minutes_from_signup;


-- ---------------------------------------------------------------------------
-- 10. MART ENGAGEMENT PER USER PER WEEK.
--     PER-USER-PER-WEEK IS THE HONEST GRANULARITY — it cannot be joined to a
--     session. `mart_events.session_id` was dropped by migration 051, which
--     records that it "was declared for funnel analysis but never made it into
--     any INSERT". Do not re-add that column without a writer.
-- ---------------------------------------------------------------------------
SELECT date_trunc('week', created_at)::date AS week,
       user_id,
       COUNT(*) FILTER (WHERE event_type = 'impression') AS impressions,
       COUNT(*) FILTER (WHERE event_type = 'card_click') AS clicks,
       COUNT(*) FILTER (WHERE event_type = 'buy_click')  AS buy_clicks,
       ROUND(100.0 * COUNT(*) FILTER (WHERE event_type = 'card_click')
             / NULLIF(COUNT(*) FILTER (WHERE event_type = 'impression'), 0), 1) AS ctr_pct
FROM mart_events
GROUP BY 1, 2
ORDER BY 1 DESC, clicks DESC;


-- ---------------------------------------------------------------------------
-- 11. SESSIONS UNTIL TASTE IDENTITY LANDS.
--     CEILING WARNING: taste_context skips extraction entirely once confidence
--     reaches 0.5, so this measures time-to-0.5 and nothing beyond it. A user
--     sitting at exactly 0.5 has not stalled — they have finished, as far as
--     this mechanism is concerned.
-- ---------------------------------------------------------------------------
SELECT u.user_id,
       ROUND((u.taste_identity->>'confidence')::numeric, 2) AS confidence,
       (SELECT COUNT(*) FROM distilled_sessions d WHERE d.user_id = u.user_id) AS distilled_sessions,
       (SELECT COUNT(*) FROM session_activity a WHERE a.user_id = u.user_id)   AS sessions
FROM users u
WHERE u.taste_identity IS NOT NULL
ORDER BY confidence DESC NULLS LAST;


-- ---------------------------------------------------------------------------
-- VOICE → TEXT SWITCHES (Round 2, L3). A voice session followed by the SAME user's text
-- session within 10 minutes. On 2026-09-10 both voice users in the Railway logs did exactly
-- this after friction (a ~26s shop wait; an 89-word answer and a barge-in). A session never
-- changes modality (it is fixed at birth), so a switch is only visible across sessions.
--
-- `last_voice_turns` is the voice session's turn count — a switch after 0-1 turns is a
-- session that failed to start, one after several is a user who gave up mid-conversation.
-- Excludes backfilled rows' guessed modality by starting after migration 071 shipped.
-- Exclude internal accounts by user_id before reading a rate off this.
-- ---------------------------------------------------------------------------
WITH ordered AS (
    SELECT user_id, session_id, modality, turn_count, started_at,
           COALESCE(ended_at, last_turn_at) AS finished_at,
           LEAD(modality)   OVER w AS next_modality,
           LEAD(started_at) OVER w AS next_started_at
    FROM session_activity
    WHERE started_at >= DATE '2026-09-09'
    WINDOW w AS (PARTITION BY user_id ORDER BY started_at)
)
SELECT date_trunc('day', started_at)                                        AS day,
       COUNT(*) FILTER (WHERE modality = 'voice')                            AS voice_sessions,
       COUNT(*) FILTER (WHERE modality = 'voice' AND next_modality = 'text'
                          AND next_started_at - finished_at <= INTERVAL '10 minutes') AS switched_to_text,
       ROUND(AVG(turn_count) FILTER (WHERE modality = 'voice' AND next_modality = 'text'
                          AND next_started_at - finished_at <= INTERVAL '10 minutes'), 1) AS last_voice_turns
FROM ordered
GROUP BY 1
ORDER BY 1;
