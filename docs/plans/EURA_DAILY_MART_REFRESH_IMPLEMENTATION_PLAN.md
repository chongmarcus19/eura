# Eura Daily Mart Refresh — Implementation Plan

**Repository:** Mira2
**Status:** Implemented on `codex/mart-daily-refresh`, 2026-09-01. Reviewer feedback disposition is
recorded in §2. Production rollout remains gated on migration 067, the internal cost probe, and the
feature flag.
**Goal:** Run one daily Mart release job, build at most one queued edition for a user who has consumed
Mart and has new Mart input or subsequent Mart consumption, and promote a safe, fresh candidate on
the user's first app foreground after the cron. Explicit refresh requests use the bounded exception
in §8. Opening Mart again on the same day never regenerates it.

## 1. Product contract

The behavior to ship is:

1. A user sees one stable active Mart throughout a daily release cycle. The only same-day exceptions
   are an explicit user-requested new drop/profile restatement and the existing wrong-gender safety
   correction; ordinary app/Mart opens never trigger them.
2. Positive, negative, interest, undo, and accepted written feedback update the persisted Mart
   ledger immediately. They do not change the visible feed immediately.
3. Conversation-derived Mart inputs continue to be persisted through the existing taste extraction
   and session-distillation paths.
4. A standalone daily cron builds one candidate Mart from the latest active ledger and latest DB
   profile only when eligibility in §7.2 proves new Mart input, Mart consumption, or an explicit
   refresh request. App foreground alone never incurs a build.
5. The first app foreground after the candidate is ready promotes it before Mart is prefetched.
6. Reopening Mart or foregrounding the app again that day returns the same active Mart.
7. An unconsumed candidate remains the only queued edition. Later cron runs do not generate another
   edition behind it, and promotion rejects it after the bounded freshness window in §4.5.
8. A voice-only user who never views Mart is not rebuilt merely because they foreground Eura or
   accumulate conversation-derived Mart revisions; those revisions remain durable until Mart is
   actually consumed.
9. A candidate can never overwrite a feedback signal that landed while or after it was generated.
10. The app never waits for the roughly 50-second Mart generation path. If no candidate is ready,
    the current active Mart remains available.

The v1 release boundary is one global Eura day, calculated in `America/Chicago`. This avoids
pretending that the current user schema has a reliable timezone. Per-user local-day delivery is a
future extension, not part of this build. Until that exists, user-facing copy must say “your latest
drop” or “your daily edit,” not make a timezone-sensitive promise such as “picked today.”

## 2. Reviewer feedback disposition

The review was directionally strong on cost, candidate age, mutation semantics, measurement, and
unresolved implementation choices. It also made two claims this plan does not adopt as written:

- The cited `EURA_SHOPPING_LAYER_RESEARCH_UPDATE.md` and `EURA_COMMERCE_ARCHITECTURE_AUDIT.md` are
  not present in Mira2. Their alleged rulings cannot silently supersede the explicit product
  decision made for this plan. The economic argument is independently valid, however, so the daily
  cron remains while eligibility changes from “any app foreground” to “new input or Mart
  consumption.”
- Positively signalled items must not carry into the next For You feed. The live engine deliberately
  treats liked and disliked cards as terminal exclusions; liked cards move to the saved collection
  and both leave recommendation churn. Bookmarks remain in the separate Saved view. Tests will pin
  those existing semantics instead of reintroducing liked products into the daily grid.

Accepted changes:

- Build eligibility is driven by input revision, Mart viewing, explicit refresh, and a bounded
  max-staleness rule—not generic app opens.
- Candidates expire before promotion.
- Explicit profile restatements request an urgent candidate rather than waiting silently for the
  next ordinary daily cycle.
- Candidate builds record and validate content delta. An exactly unchanged candidate is rejected;
  broader floor/ceiling thresholds begin as observability until cohort evidence establishes them.
- `POST /mart/drop` is converged onto candidate creation; it cannot remain an active-state writer.
- Locked mutations explicitly return whether they affect the next drop; callers do not guess before
  the callback runs.
- `drops_shown` receives a monotonic counter plus a bounded window, and all persistence capping moves
  to one shared boundary used by routes and cron.
- Every edition has an ID carried into Mart analytics, allowing edition consumption and engagement
  to be measured.
- Conversation/distillation invalidation is a separate ownership slice requiring approval; it does
  not block the Mart-native lifecycle.
- iOS activation is limited to real background-to-active transitions with a minimum interval;
  image prefetch is limited to recent Mart users.
- Mid-scroll behavior is decided: promotion may complete server-side, but the visible grid changes
  only on the next Mart focus.

Partially accepted or deferred:

- Feed delta measures freshness, not quality. The existing feed judge remains the quality gate. V1
  rejects only an exactly unchanged candidate and logs low/high churn; an arbitrary 95% threshold is
  not introduced without measured distributions.
- Bookmarks remain commerce intent, not Mart taste direction, because Mira2 deliberately separates
  bookmark and thumb controls. Edition analytics will measure bookmark behavior; changing its taste
  weight requires a separate product ruling.
- Coaching awareness of a promoted edition is valuable but touches the coaching/controller ownership
  boundary and needs a response-design decision. Edition identity and a read seam are included now;
  injecting full picks into every coaching prompt is a follow-up, not a cadence blocker.

Live-code verification of the review's three stated unknowns:

- `ClosetDatabase.apply_mart_state` already owns the row-locking select and subsequent users-table
  update, so it can increment a scalar revision in the same transaction. Its callback contract needs
  the explicit mutation result in §5.1.
- The history cap is route-local (`_capped_ledger`) while `drops_shown` is unbounded in
  `Mart.snapshot`; §7.1 resolves both through a shared persistence boundary plus monotonic
  `drop_count`.
- `post_feedback` computes `accepted` before the lock, but the locked replay returns a ledger rather
  than a dedicated “Mart input changed” result. §5.1/§5.2 make that result explicit instead of
  guessing from object inequality.

### 2.1 Current Mira2 behavior

The implementation starts from these live seams:

- `backend/api/routes/mart.py::get_feed` serves a stable drop from `users.mart_state`. It only
  background-builds when no feed exists or when the current onboarding profile-version guard
  invalidates it.
- `backend/api/routes/mart.py::post_signal` applies card reactions under
  `ClosetDatabase.apply_mart_state`, preserving concurrent signals with a row lock.
- `backend/api/routes/mart.py::post_feedback` classifies outside the row lock, replays the parse
  inside it, persists the ledger, and marks it dirty without rebuilding.
- `backend/api/routes/mart.py::post_drop` can rebuild in the background, but no frontend code calls
  it. Its current turn guard discards a build if a gesture lands while generation is running.
- `backend/services/mart/harness/mart.py::commit_drop` is the correct engine operation for folding
  accumulated signals into a new feed.
- `backend/services/mart/mart_factory.py::build_mart_for_user` reconstructs the profile from current
  DB state and hydrates the supplied Mart ledger.
- `backend/services/closet/profile.py::DbProfileReader` already feeds conversation-derived
  `preference_facts` and positive/negative `distilled_sessions.taste_signals` into a new build.
- `frontend/src/services/startupWarmup.ts` prefetches Mart for a returning user during a bounded
  startup warmup. `frontend/App.tsx` limits that warmup to 1.2 seconds.
- `frontend/src/screens/MartScreen.tsx` refetches on foreground after five minutes, but that fetch
  currently returns the same stored drop.
- `backend/railway.cron.json` belongs to the Shopify catalog sync fallback. It must not be repurposed
  for Mart generation; the Mart job needs its own Railway cron service.

## 3. State model

Keep `users.mart_state` as the active Mart ledger. Add a single candidate ledger plus indexed scalar
metadata to `users`.

### 3.1 Migration

Add `backend/migrations/067_daily_mart_refresh.sql` and register it in the ordered migration list in
`backend/api/main.py`. The original plan used 064, but migrations 064–066 landed before
implementation, so the next available ordered number is 067.

Proposed columns:

```sql
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS mart_candidate_state JSONB,
    ADD COLUMN IF NOT EXISTS mart_input_revision BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS mart_last_built_input_revision BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS mart_candidate_input_revision BIGINT,
    ADD COLUMN IF NOT EXISTS mart_active_drop_id UUID,
    ADD COLUMN IF NOT EXISTS mart_candidate_drop_id UUID,
    ADD COLUMN IF NOT EXISTS mart_active_drop_date DATE,
    ADD COLUMN IF NOT EXISTS mart_candidate_drop_date DATE,
    ADD COLUMN IF NOT EXISTS mart_last_app_open_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS mart_last_mart_view_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS mart_refresh_requested_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS mart_last_candidate_built_at TIMESTAMPTZ;
```

Add a partial eligibility index over users with an active feed/candidate lifecycle. The final index
shape should follow the cron query chosen in Slice 3 and avoid indexing the JSONB feed body.

Do not add a second feedback ledger. A candidate is a complete serialized Mart snapshot produced
from an immutable baseline; `mart_input_revision` determines whether that snapshot is still safe.

### 3.2 Field meanings

- `mart_state`: active ledger and active feed; this is the only state Mart signal routes mutate.
- `mart_candidate_state`: one ready, unconsumed candidate ledger; null means none is queued.
- `mart_input_revision`: monotonic counter for any write that can affect the next Mart.
- `mart_last_built_input_revision`: latest revision successfully represented by a persisted
  candidate or first active build; it makes new-input eligibility a scalar comparison.
- `mart_candidate_input_revision`: revision used to generate the candidate.
- `mart_active_drop_id` / `mart_candidate_drop_id`: immutable edition identifiers used by feed
  responses, promotion logs, and Mart/commerce events.
- `mart_active_drop_date`: Eura release day of the active feed.
- `mart_candidate_drop_date`: Eura release day the candidate is eligible to become active.
- `mart_last_app_open_at`: last authenticated app foreground, not last Mart-screen visit.
- `mart_last_mart_view_at`: last time the Mart screen actually became focused; prefetch does not
  count as a view.
- `mart_refresh_requested_at`: durable high-priority request from an expired candidate, explicit
  profile restatement, or future “new drop” action.
- `mart_last_candidate_built_at`: successful candidate-build time. It is the activity watermark that
  prevents rebuilding users who have neither consumed Mart nor changed its inputs since the last
  candidate was produced.

Add a nullable `drop_id UUID` column to `mart_events`, index it, and persist it in the batch writer.
This intentionally reverses none of migration 051's cleanup: `drop_id` identifies a measurable
edition and has a specified reader, unlike the removed `session_id`, `gap_id`, and generic metadata.
Add nullable `source_drop_id UUID` to `mart_bookmarks` so a saved product can be attributed to the
edition where it was saved without turning the bookmark itself into a taste signal.

Add a compact `mart_drop_editions` metadata table (never the feed body): `drop_id`, `user_id`,
`drop_date`, `baseline_input_revision`, `built_at`, `promoted_at`, `first_viewed_at`, `expired_at`,
`status`, and delta counts/rate. This is the durable denominator for build → promotion → first view
→ engagement. Keep the current/candidate scalar columns on `users` for locking and fast selection;
the edition table is analytics/audit history, not lifecycle authority.

Existing users remain compatible: null dates/candidate fields mean “legacy active drop, no queued
candidate.” Their first authenticated foreground records activity but does not create eligibility;
their first actual Mart view does. The following cron can then prepare their first daily candidate
without deleting the legacy active feed.

## 4. Lifecycle invariants

These are implementation gates, not documentation aspirations.

### 4.1 Stable active feed

`GET /mart/feed` must never rebuild merely because the daily date changed or because the ledger is
dirty. It returns `users.mart_state` until a ready candidate is promoted.

The existing wrong-gender invariant remains exceptional. A stored feed built for the wrong clothing
gender must still never be served. That path may remove the invalid active feed and use the current
background first-build behavior; correctness outranks daily stability there.

### 4.2 One candidate maximum

If `mart_candidate_state IS NOT NULL`, cron skips that user. The candidate remains queued until a
foreground promotes it, a revision mismatch invalidates it, or its promotion freshness window
expires. Start with `MART_CANDIDATE_MAX_AGE_DAYS=7`; expose the value as configuration and measure
the 1/3/7-day unconsumed distribution before tightening it.

### 4.3 No lost feedback

Candidate generation uses this compare-and-set protocol:

1. Read `mart_state`, `mart_input_revision`, and profile data without holding a DB lock during
   generation.
2. Build with `Mart.commit_drop()` outside all transactions.
3. Save the candidate only with a conditional update equivalent to:

   ```sql
   UPDATE users
   SET mart_candidate_state = %s,
       mart_candidate_input_revision = %s,
       mart_candidate_drop_id = %s,
       mart_candidate_drop_date = %s,
       mart_last_candidate_built_at = NOW(),
       mart_last_built_input_revision = %s
   WHERE user_id = %s
     AND mart_input_revision = %s
     AND mart_candidate_state IS NULL;
   ```

If the row count is zero, a signal moved the revision or another process won the candidate slot. The
generated result is discarded. It must never be written over the newer active ledger.

The compare-and-set must not advance `mart_last_built_input_revision` for a discarded or failed
candidate.

### 4.4 Candidate content gate

`Mart.commit_drop()` already returns the engine's `feed_delta` (`kept`, `new`, `dropped`, `moved`,
and `change_rate`). Candidate generation must capture that result before persistence.

- Reject and log a candidate with zero membership change (`new == 0 AND dropped == 0`). Moving the
  same cards is not a new daily edition. Persist the guarded attempt as an `unchanged` edition outcome
  and advance `mart_last_candidate_built_at` / `mart_last_built_input_revision` only if the baseline
  revision still matches; otherwise the cron would pay for the same no-op every night. Do not store
  it in `mart_candidate_state`.
- Persist the delta in candidate metadata and expose it to observability.
- Log configurable low- and high-churn bands in shadow mode during internal/TestFlight rollout.
  Do not make an arbitrary percentage a hard gate until actual daily-build distributions and user
  engagement establish the useful range.
- Assert that the existing feed judge ran successfully; delta is a novelty measure, not a substitute
  for recommendation quality.
- Assert existing engagement semantics: positive and negative cards are terminally excluded from
  the new For You feed; positively signalled products remain in the Mart saved collection; ordinary
  bookmarks remain in the separate Saved view. “Carry forward” means preserving those shelves and
  taste weights, not repeating liked cards in recommendation churn.

### 4.5 Safe promotion

Promotion runs in one row-locked transaction:

1. Update `mart_last_app_open_at` for every authenticated foreground.
2. If no eligible candidate exists, commit only the activity timestamp.
3. If `mart_candidate_input_revision != mart_input_revision`, clear the stale candidate, set
   `mart_refresh_requested_at`, and leave the active Mart unchanged.
4. If `current_eura_day - mart_candidate_drop_date` exceeds
   `MART_CANDIDATE_MAX_AGE_DAYS`, clear the expired candidate, set
   `mart_refresh_requested_at`, and keep the active Mart. Never promote an old-season/perishable
   candidate merely because its revision still matches.
5. If the revisions match, the candidate is fresh, and
   `candidate_drop_date <= current_eura_day`, replace `mart_state` with
   `mart_candidate_state`, move candidate ID/date to active ID/date, and clear all candidate fields
   atomically.

Replacing the full ledger is safe only because revision equality proves no Mart-affecting write
landed after the candidate baseline. Do not weaken this to a timestamp comparison.

### 4.6 Failure behavior

- A failed candidate build leaves the active feed and candidate fields untouched.
- The next cron may retry because `mart_last_candidate_built_at` was not advanced.
- One user's failure cannot abort the entire cron run.
- A systemic failure produces a non-zero process exit after the run summary is logged.
- Candidate promotion failure never blocks startup; the app continues with the current active Mart.

## 5. Slice 1 — persistence helpers and revision writes

### 5.1 Extend `ClosetDatabase`

Add focused helpers in `backend/services/storage/closet_db.py`:

- `get_mart_daily_context(user_id)`
- `record_mart_app_open_and_promote(user_id, eura_day)`
- `list_daily_mart_candidates(eura_day, limit, ...)`
- `save_mart_candidate_if_current(user_id, baseline_revision, eura_day, candidate_state)`
- `clear_stale_mart_candidate(user_id)` if not kept internal to promotion

Keep SQL parameterized and user-scoped. Candidate generation must not occur inside any helper that
holds `FOR UPDATE`.

Extend `apply_mart_state` so the locked mutation—not a caller-supplied precondition—reports whether
the persisted change affects the next drop. Do not perform a second unguarded update after releasing
the row lock.

Use an explicit result shape, for example:

```python
@dataclass(frozen=True)
class MartStateMutation:
    state: dict[str, Any] | None
    affects_next_drop: bool = False

apply_mart_state(user_id, mutate)  # mutate returns MartStateMutation or legacy dict/None
```

Inside the same transaction, `apply_mart_state` writes the returned state and increments
`mart_input_revision` only when `affects_next_drop` is true. `state=None` aborts both writes. Continue
accepting the current dict/None callback contract during migration, interpreting legacy dict as a
state write with no revision bump; migrate every Mart route explicitly before enabling the cron.

### 5.2 Slice 1a — Mart-native revision writes

Update these successful state-changing writes:

- `POST /mart/signal`: positive, negative, interest, and a resolved undo.
- `POST /mart/feedback`: accepted feedback that changed/persisted the ledger.

Unresolved refs, duplicate/no-op gestures, classifier failures, and feedback that only appends an
unactionable history turn do not bump the revision. `post_feedback` already computes `accepted`
outside the lock; its locked callback returns `affects_next_drop=accepted` only when the resulting
ledger carries the corresponding direction/sentiment change.

Bookmarks and analytics do not bump the revision. This is an explicit v1 product decision, not an
accident: the frontend deliberately separates “save this for later” from thumbs-based “shape my
recommendations,” while positive thumbs already persist both taste weight and the Mart saved
collection. Edition analytics added in §9 will quantify bookmark intent; changing its taste weight
requires a separate signal-hierarchy ruling.

### 5.3 Slice 1b — conversation-derived revision writes (separate owner/sign-off)

This slice touches the coaching/memory persistence lane (`taste_context`,
`upsert_taste_extraction`, and `distillation_service`). It must be reviewed and approved by the owner
of that lane before implementation. Slice 1a and the candidate lifecycle can land first; until 1b
lands, Mart-native feedback is complete and conversation-derived invalidation remains the known gap.

Two existing writers feed a future Mart build and therefore need invalidation:

- `ClosetDatabase.upsert_taste_extraction`: when the persisted Mart-relevant style/color/dislike
  projection changes, increment `users.mart_input_revision` in the same transaction.
- `services/memory/distillation_service.py`: after a new `distilled_sessions` row is actually
  inserted, increment the revision in the same transaction when `preference_facts`, `taste_signals`,
  or folded soft rejections are non-empty.

`ON CONFLICT (session_id) DO NOTHING` must not bump the revision on a duplicate distillation.
Capture the insert row count before issuing later statements in the transaction.

It is acceptable for direct extraction and end-of-session distillation to each increment the
counter: the counter is a concurrency/version token, not a count shown to users, and the daily cron
coalesces both into one candidate. It is not acceptable for a retry that wrote nothing to increment
it.

This slice deliberately does not broaden invalidation to every closet mutation. The requested gate
is Mart feedback plus conversation taste signals. Closet-driven invalidation can be added later
after its product cadence is decided.

### 5.4 Slice 1 tests

Extend existing offline tests rather than retesting the recommendation engine:

- `backend/tests/test_mart_state_locked_write.py`: revision bump is atomic with the locked ledger
  write; aborted mutations do not bump; concurrent writes produce two ledger changes and two
  monotonic increments.
- `backend/tests/test_mart_signal_route.py`: each resolved state-changing simple signal bumps once;
  unresolved and no-op signals do not.
- `backend/tests/test_mart_feedback_drop_routes.py`: accepted feedback bumps once; classifier failure
  and unaccepted feedback do not.
- Add a focused test around `upsert_taste_extraction` proving a persisted relevant change bumps and
  an empty/no-op extraction does not.
- Extend distillation tests to prove relevant inserted signals bump, empty summaries do not, and a
  duplicate `session_id` does not.

## 6. Slice 2 — foreground activation

### 6.1 Backend endpoint

Add an authenticated endpoint in `backend/api/routes/mart.py`:

```text
POST /mart/foreground
```

Response data:

```json
{
  "promoted": true,
  "active_drop_id": "550e8400-e29b-41d4-a716-446655440000",
  "active_drop_date": "2026-09-01",
  "candidate_stale": false,
  "candidate_expired": false,
  "should_prefetch_mart": true
}
```

The endpoint performs the transaction in §4.5. It does not generate a feed and does not return the
feed body. `GET /mart/feed` remains the feed read.

`should_prefetch_mart` is true only when `mart_last_mart_view_at` falls inside a configurable recent
engagement window (start at 14 days). Activation remains cheap for every foreground; feed/image
bandwidth does not.

Keep promotion separate from `GET /mart/feed`: the product trigger is app foreground, not Mart
screen open, pull-to-refresh, background polling, or pagination. A read endpoint should not silently
change the user's active daily edition.

Add `POST /mart/view`, called when the Mart screen actually gains focus. It atomically updates
`mart_last_mart_view_at` and returns the active `drop_id`; prefetch, lazy navigator mounting, and a
background feed request do not count as consumption. Deduplicate it per focus/edition on the client.

### 6.2 Frontend app lifecycle

In `frontend/src/services/api/mart.service.ts` add `activateDailyMart()` for
`POST /mart/foreground`.

In `frontend/src/services/startupWarmup.ts`, returning-user warmup becomes:

1. Check the existing onboarding-beats guard.
2. Call `activateDailyMart()`.
3. Call `prefetchFeed()` only when activation returns `should_prefetch_mart=true`. Otherwise do not
   download a Mart feed or images for a voice-primary user who has not recently used Mart.

The existing 1.2-second startup budget remains. Neither call can delay hiding the splash beyond that
budget.

Add one authenticated, app-global `AppState` foreground listener near `AppContent`/the authenticated
root rather than inside `MartScreen`. Trigger only on a real `background -> active` transition—not
`inactive -> active`, which iOS emits for Control Center, notification banners, and permission
dialogs. Apply a client-side minimum activation interval (start at 15 minutes):

1. Call `activateDailyMart()` once.
2. If promotion occurred and `should_prefetch_mart` is true, reset the Mart prefetch epoch and
   prefetch the new feed/images.
3. If no promotion occurred, do not force a feed request.

Deduplicate concurrent cold-start calls with a module-level in-flight promise, mirroring
`prefetchFeed`. The promise prevents overlap; the minimum interval prevents frequency. Reset both on
logout through the existing `resetPrefetch`/logout flow.

Do not live-swap an already-visible Mart grid. The rule is fixed: if promotion occurs while Mart is
focused, keep the rendered edition and mark a local refresh pending; fetch the promoted edition only
after Mart loses and next regains focus. Never replace cards mid-scroll.

### 6.3 Slice 2 tests

Backend route tests should cover:

- Ready, due, revision-matched candidate promotes atomically.
- A second foreground the same day is a no-op except for the activity timestamp.
- A future-dated candidate does not promote.
- Revision-mismatched candidate is cleared and the active ledger remains byte-identical.
- Candidate older than the configured freshness ceiling is cleared, requests a rebuild, and leaves
  the active ledger byte-identical.
- No candidate records activity without changing the active Mart.
- Concurrent promotion and signal writes cannot lose the signal.
- `POST /mart/view` records real screen consumption; startup prefetch does not.

Frontend verification should cover:

- Cold returning-user warmup activates before prefetch.
- Resume calls activation even if `MartScreen` has never mounted.
- `inactive -> active` does not activate; `background -> active` does, subject to the minimum
  interval.
- Promotion resets the feed/image prefetch cache only for a recently engaged Mart user.
- A voice-only user does not download Mart images on foreground.
- No promotion does not refetch unnecessarily.
- Logout clears user-scoped/in-flight Mart lifecycle state.
- A promoted edition does not replace a focused grid; it appears on the next Mart focus.

The frontend currently has no general automated screen suite, so the minimum gate is TypeScript plus
a focused unit test for any extracted lifecycle helper and an iOS Simulator checklist.

## 7. Slice 3 — daily candidate builder

### 7.1 Shared candidate-build service

Create `backend/services/mart/daily_refresh.py`. It owns:

- `current_eura_day(now=None)` using `zoneinfo.ZoneInfo("America/Chicago")`.
- Eligibility selection.
- One-user candidate generation.
- Bounded concurrent execution.
- Compare-and-set persistence.
- Run statistics and failure classification.

For one user:

1. Read the active ledger and baseline input revision.
2. Build with `mart_factory.build_mart_for_user(user_id, db=db, state=active_state)`.
3. Call `await mart.commit_drop()` rather than `ensure_feed()`. `ensure_feed()` intentionally returns
   a dirty-but-present active feed unchanged.
4. Apply the content gate in §4.4 to the returned delta.
5. Serialize through a new shared `services/mart/persistence.py::ledger_for_storage(mart)` boundary.
   Both REST routes and cron must use it; the route-local `_capped_ledger` is removed.
6. Stamp a new candidate drop UUID, target Eura day, delta, and any retained onboarding profile
   version into candidate metadata.
7. Persist through `save_mart_candidate_if_current`.

Resolve JSONB growth in the same slice, before the cron can produce daily rows:

- Keep the existing persisted `history` cap of 50 in the shared boundary.
- Add persisted `drop_count`, initialized from `len(drops_shown)` for legacy state and incremented by
  `_record_drop`.
- Bound `drops_shown` to the identities required by the no-repeat window (at least
  `NO_REPEAT_WINDOW`; use a small configured safety cap).
- Change occasion aging from `len(drops_shown)` to monotonic `drop_count`, so bounding the identity
  window cannot make occasions immortal.
- Pin legacy hydration, no-repeat behavior, occasion expiry, and bounded serialization in tests.

Do not import route-level process dictionaries such as `_DROPS_IN_FLIGHT`; the cron is a separate
process and database compare-and-set is the real concurrency boundary.

Refactor `POST /mart/drop` to request/build a candidate through the same
`daily_refresh.build_candidate_for_user` path and the same compare-and-set. It never writes
`mart_state` directly. The client receives candidate-building status; activation remains a separate
foreground operation. Delete the old `_commit_drop_in_background` active-writer implementation once
the focused route tests pass—there is no debug/legacy exception to the no-lost-feedback invariant.

### 7.2 Eligibility query

A user is eligible when all base conditions are true:

- Onboarding is complete.
- `mart_state` contains an active feed.
- `mart_candidate_state IS NULL`.
- `mart_last_mart_view_at IS NOT NULL`; revisions may accumulate for a voice-only user, but paid
  daily generation starts only after they have actually consumed Mart once.
- `mart_active_drop_date IS NULL OR mart_active_drop_date < target_eura_day`.
- The user has been quiet for a short safety interval, recommended 15 minutes, so the cron avoids
  racing an active conversation or Mart-feedback session.

And at least one eligibility reason is true:

- **New input:** `mart_input_revision > mart_last_built_input_revision`.
- **Consumed edition:**
  `mart_last_mart_view_at > COALESCE(mart_last_candidate_built_at, '-infinity')`.
- **Explicit/repair request:**
  `mart_refresh_requested_at > COALESCE(mart_last_candidate_built_at, '-infinity')`.
- **Freshness ceiling:** active drop age exceeds `MART_ACTIVE_MAX_AGE_DAYS` (start at 7) and
  `mart_last_mart_view_at` is within `MART_RECENT_VIEW_DAYS` (start at 30).

The reasoned eligibility gives the desired spend behavior:

- If a user actually views Tuesday's edition, Wednesday's cron may build once even with no new
  signal, preserving the daily edit for Mart consumers.
- If the user never consumes the candidate, it remains present and all later crons skip them.
- A daily voice user who never views Mart generates no daily Mart build even if conversation taste
  revisions accumulate; their first Mart view makes the latest revision eligible for the next job.
- A recently engaged Mart user cannot remain on an active edition forever if a view event or signal
  was lost; the max-staleness arm repairs it.
- An expired/stale candidate or explicit profile restatement sets a durable refresh request and is
  eligible at the next worker opportunity.

Fetch eligible users in bounded pages. Do not load all active user JSONB ledgers into memory at once.

### 7.3 Standalone runner

Create `backend/scripts/build_daily_marts.py` as a thin runner over `services.mart.daily_refresh`.

Suggested flags:

```text
--dry-run
--user-id UUID
--limit N
--concurrency N
--eura-day YYYY-MM-DD
```

Defaults:

- Do not lock concurrency or limit from intuition. Run a fixed 20-account internal probe first and
  record p50/p95 build latency, `standalone_diag.serp_calls`, need-generation calls, judge calls,
  link-resolution calls, provider throttles, and actual cost.
- Derive the daily limit as the minimum of: remaining daily/monthly provider quota divided by
  measured calls per build; the approved daily dollar budget divided by measured cost per build;
  and the cron window capacity (`window_seconds * concurrency / p95_build_seconds`).
- Derive concurrency from the strictest provider rate limit with headroom, then verify it in the dry
  run. As a planning sanity check only, concurrency 2 at 50 seconds/build is about 144 users/hour,
  or 288 users in a two-hour window—not “full rollout” capacity.
- Enforce both `--limit` and a hard environment cost/call ceiling; stop claiming new users when
  either is reached.
- One global PostgreSQL advisory lock for the run. A second overlapping cron exits cleanly without
  doing work.

The runner logs a final structured summary:

```text
eligible, attempted, built, unchanged, stale_discarded, already_claimed, skipped, failed,
duration_ms, actual_external_calls_by_provider, actual_cost_usd, budget_remaining_usd
```

Exit non-zero on database/systemic failure or when a configurable fraction of attempted user builds
fails. Individual retrieval failures remain isolated and retry on the next daily run.

### 7.4 Railway deployment

Create a separate Railway cron service using the Mira2 backend image and working directory:

```text
python scripts/build_daily_marts.py
```

Do not overwrite `backend/railway.cron.json`; that file documents the Shopify sync fallback. Add
`backend/railway.mart-cron.json` and `backend/scripts/DAILY_MART_CRON.md`, and configure the separate
Railway service from that checked-in config. The deployment shape is not left as a dashboard-only
alternative.

Recommended initial schedule:

```text
0 10 * * *
```

Railway cron is UTC; this runs at 4:00 AM Central Standard Time / 5:00 AM Central Daylight Time. The
script, not UTC, assigns `candidate_drop_date` using `America/Chicago`.

Deployment must use the same database and Mart provider secrets as the API service. It must not run
the FastAPI lifespan schedulers.

### 7.5 Slice 3 tests

Add `backend/tests/test_daily_mart_refresh.py` using a fake DB and the real offline Mart seams already
used by `test_mart_feed_route.py` and `test_mart_feedback_drop_routes.py`.

Required cases:

- Eligible active user produces one candidate via `commit_drop`.
- Existing candidate prevents another build.
- New input revision, actual Mart view, explicit refresh request, and recent-view max-staleness each
  qualify independently.
- App foreground alone does not qualify.
- Accumulated conversation revisions do not qualify a never-viewed Mart; the first real Mart view
  makes the latest revision eligible.
- No input/consumption/request since the last candidate build prevents another build.
- A signal arriving during generation changes the revision and discards the result.
- One user's generation failure does not block another user's success.
- A rerun after a failure retries the failed user.
- A rerun after success is idempotent.
- Global advisory lock prevents overlapping jobs.
- `POST /mart/drop` uses candidate compare-and-set and cannot write active state.
- Exactly unchanged candidate is discarded; delta is persisted for an accepted candidate; shadow
  low/high churn bands log without enforcing an uncalibrated threshold.
- Liked/disliked terminal items do not reappear in For You, while the liked saved collection and
  bookmark Saved view survive edition promotion.
- Shared persistence caps `history` and `drops_shown`; monotonic `drop_count` preserves occasion
  expiry and no-repeat behavior.
- Candidate includes simple-signal ledger changes.
- Candidate includes accepted written-feedback ledger changes.
- Candidate profile reads current conversation-derived preferences/rejections.

The last three are narrow wiring tests. Use fake need/search completers and assert the inputs/state
handed to the build; do not rerun the comprehensive Mart recommendation suite.

## 8. Slice 4 — feed-route convergence and legacy behavior

Update `backend/api/routes/mart.py::get_feed` so daily lifecycle state and current special cases agree:

- A ready candidate is not promoted by `GET /mart/feed`; foreground owns promotion.
- Dirty active state remains serveable.
- An explicit aesthetic/profile restatement is urgent but does not use a divergent active-state
  writer. Its route atomically increments `mart_input_revision`, clears any now-stale candidate, sets
  `mart_refresh_requested_at`, and dispatches the shared candidate builder after the request
  transaction only if the user has previously viewed Mart. For a never-viewer, the revision/request
  remains durable but no paid build runs until Mart is consumed. The current feed remains usable
  during the roughly 50-second build; the ready result promotes at the next safe foreground/focus
  boundary rather than waiting up to 24 hours or swapping mid-scroll.
- That explicit dispatch is a named exception to the ordinary daily-date eligibility condition: it
  may build one replacement candidate on the same Eura day, but it still requires no existing
  candidate, the quiet-period guard, the cost/call ceiling, and revision compare-and-set. It never
  promotes directly. Ordinary signals and conversation-derived revisions wait for the next cron.
- `mart_profile_version` remains part of candidate metadata/validation during migration, but ordinary
  profile mismatch no longer sends `GET /mart/feed` through a second daily rebuild mechanism.
- Wrong-gender active feeds remain invalid and follow the existing safety rebuild.
- First-ever Mart still uses the current background build/poll/failure-latch flow and writes directly
  to `mart_state`; it also stamps `mart_active_drop_date=current_eura_day`.
- A first-build background save must become compare-and-set safe if Mart-affecting input can change
  during that build. Reuse the input-revision guard rather than leaving `save_mart_state` as an
  unconditional last-write-wins operation.

Update `backend/tests/test_mart_feed_route.py` accordingly:

- Stored active drop is served throughout the day without regeneration.
- Date rollover alone does not make `GET /mart/feed` build.
- Dirty ledger does not make `GET /mart/feed` build.
- Daily candidate remains invisible until foreground promotion.
- Explicit profile restatement requests and dispatches an urgent candidate without clearing the
  active feed; its result still passes revision compare-and-set.
- Wrong-gender behavior remains pinned.
- First-build input revision movement cannot overwrite newer input.

## 9. Observability and operations

Add structured logs with stable event names:

- `mart_daily_candidate_eligible`
- `mart_daily_candidate_built`
- `mart_daily_candidate_discarded_revision`
- `mart_daily_candidate_failed`
- `mart_daily_candidate_promoted`
- `mart_daily_candidate_stale_on_open`
- `mart_daily_candidate_expired`
- `mart_daily_candidate_unchanged`
- `mart_daily_foreground_no_candidate`
- `mart_daily_drop_viewed`

Include user ID prefix, Eura day, active/candidate dates, baseline/current revision, duration, and
reason. Never log the full Mart state or raw user feedback.

Track at minimum:

- Candidate build success rate and p50/p95 duration.
- Eligible-to-built count.
- Revision-discard rate.
- Candidates queued but unconsumed after 1, 3, and 7 days.
- Promotion count per Eura day.
- Users receiving more than one promotion per Eura day; expected value is zero.
- Actual SerpAPI/LLM calls by provider, measured cost, and remaining daily cost/call ceilings (retain
  an explicitly labelled estimate only where a provider does not expose usage synchronously).
- Candidate `kept/new/dropped/moved/change_rate` distributions and the existing feed-judge outcome.
- Per-edition: promoted-to-view rate, time from promotion to first view, opens/focuses per edition,
  impressions/clicks/thumbs/bookmarks/buy-clicks per edition, and promoted editions skipped without a
  view.
- Days since promotion at first view and engagement split by eligibility reason (new input, consumed
  edition, explicit request, or max-staleness repair).

`GET /mart/feed` includes `drop_id`; `MartFeedResponse`, the frontend analytics buffer, and
`POST /tracking/mart/events/batch` carry it into `mart_events`. `POST /mart/view` marks
`mart_drop_editions.first_viewed_at` once and may record subsequent focus counts separately. This
instrumentation must land before broad rollout; otherwise daily cadence cannot be evaluated.

Add an operator command to inspect one user's dates/revisions/candidate status without printing the
entire feed, and a `--user-id` cron mode for a controlled retry.

### 9.1 Coaching relationship follow-up (designed now, separately approved)

The lifecycle stores enough identity for coaching to resolve a later explicit reference:

- `drop_id` identifies the edition.
- `users.mart_state.feed` remains the authoritative active picks.
- Add a small read helper that returns active drop ID/date/summary and a bounded list of display
  titles/brands; do not inject raw diagnostics or the full persisted ledger.

Wiring that helper into coaching is a separate owner-approved slice because it touches the
controller/prompt memory lane and needs language behavior for ambiguity (“that jacket from this
morning”). It is not required to make promotion safe, and the cadence implementation must not
silently widen every coaching prompt with an entire Mart. Before calling the feature relationship
complete, add an explicit-reference route/test proving Eura can resolve a current-edition item after
process/session restart.

## 10. Feature flag and rollout

Add a backend flag such as `EURA_DAILY_MART_REFRESH_ENABLED`, default false outside the intended
environment.

Roll out in this order:

1. Apply migration with the flag off.
2. Deploy revision writes and foreground endpoint with promotion disabled; verify revision movement
   and app-open timestamps.
3. Run the cron script in `--dry-run` and inspect eligibility/cost estimates.
4. Build candidates for internal/test accounts with `--user-id`; inspect candidate state and compare
   active versus candidate feeds.
5. Enable promotion for internal accounts and verify cold launch plus background/resume behavior on
   iOS Simulator and a physical device.
6. Enable a small TestFlight cohort with a low daily limit/concurrency.
7. Confirm no lost signals, no duplicate daily promotions, acceptable build cost, and acceptable
   revision-discard rate.
8. Expand only to the daily limit derived in §7.3. “Full cron” means the complete eligible cohort
   within measured quota, cost, rate, and runtime ceilings—not an unbounded query.

Flag-off behavior must be today's stable Mart behavior. Existing candidates may remain stored while
the flag is off, but they must not promote.

## 11. Manual acceptance walkthrough

Use one test account and fixed/offline retrieval where possible:

1. Open Eura and record active drop A/date/revision.
2. Like one card, dislike one card, open a third card for interest, undo one explicit reaction, and
   submit accepted written feedback.
3. Confirm the visible Mart remains A and the revision advances only for resolved changes.
4. End a coaching session containing a positive preference and a rejection; confirm extraction and
   distillation writes advance the revision as applicable.
5. Run `build_daily_marts.py --user-id ... --eura-day ...`.
6. Confirm candidate B exists, is tagged with the baseline revision, and A is still active.
7. Open Mart without sending the foreground activation call; confirm A is still served.
8. Foreground the app; confirm B promotes once and its images prefetch because this test account has
   a recent Mart view.
9. Reopen Mart and foreground repeatedly; confirm B remains stable and generation does not run.
10. Leave candidate C unconsumed across another cron run; confirm no D is built behind it.
11. Force a signal during a candidate build; confirm the candidate write is discarded and the
    signal remains in active state.
12. Seed a revision mismatch after a candidate is ready; foreground and confirm the candidate is
    cleared without replacing the active ledger.
13. Seed an over-age candidate; foreground and confirm it expires, requests a fresh build, and does
    not promote.
14. Use a voice-only account that has never viewed Mart; foreground it across two release days and
    confirm it creates no candidate and downloads no Mart images.
15. View Mart, run the next cron, and confirm the account now qualifies; verify the candidate delta
    is non-zero and its `drop_id` reaches view/impression/click events.
16. Keep Mart focused while a candidate promotes from an app lifecycle event; confirm the rendered
    grid remains on the old edition until Mart loses and regains focus.
17. Generate a byte-identical candidate fixture; confirm it is logged/rejected rather than promoted.

## 12. Definition of done

The feature is complete when:

- One active and at most one candidate Mart exist per user.
- The nightly Railway cron builds only users with new input, actual Mart consumption, an explicit
  request, or a recent-view max-staleness repair; app foreground alone is insufficient.
- Every resolved simple Mart signal and accepted written feedback is present in the baseline used by
  the next successful candidate build.
- Conversation-derived Mart inputs invalidate future candidates through the revision counter.
- App foreground, not Mart open, is the only automatic promotion trigger.
- Promotion is atomic, revision-guarded, and cannot lose feedback.
- The same Mart is served for all subsequent opens during the release day.
- An inactive user with an unconsumed candidate causes zero additional daily builds.
- An expired candidate never promotes, and an exactly unchanged candidate never becomes an edition.
- Edition IDs join builds/promotions/views to Mart engagement events.
- Daily user count, concurrency, and runtime are bounded by measured provider quota, approved spend,
  and the cron window.
- First-ever Mart and wrong-gender recovery still work.
- Startup never waits for generation and never exceeds the existing bounded warmup because of Mart.
- Focused backend tests, frontend type checking, and the manual iOS walkthrough pass.

## 13. Recommended commit sequence

Keep each seam independently reviewable:

1. `db: add daily Mart lifecycle and edition-measurement schema`
2. `mart: return locked mutation effects and version native feedback atomically` (Slice 1a)
3. `mart: add shared bounded persistence and drop_count`
4. `mart: add revision/age-guarded foreground promotion and Mart-view endpoint`
5. `ios: activate on real app background return and record Mart consumption`
6. `mart: add content-gated daily candidate builder; converge POST /mart/drop`
7. `ops: measure build calls/cost and set cron limits`
8. `ops: add standalone Railway Mart cron runner and deployment docs`
9. `mart: converge feed/profile invalidation and urgent candidate requests`
10. `taste: version Mart inputs from extraction and distillation` (Slice 1b, owner approval)
11. `ops: add edition metrics, cohort flag, and inspection command`
12. `coaching: resolve explicit references to the active Mart edition` (follow-up, owner approval)
