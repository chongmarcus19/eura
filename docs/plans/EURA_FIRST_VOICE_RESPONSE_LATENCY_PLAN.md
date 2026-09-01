# Eura first voice response latency — implementation plan

**Status:** Implementation complete behind dark flags; production measurement and device gates pending  
**Date:** 2026-09-01  
**Scope:** First real voice turn after opening Mira2. This plan does not change Eura's coaching behavior.

## Implementation checkpoint — 2026-09-01

Implemented on `codex/eura-first-voice-latency`:

- Phase 0 backend and frontend stage telemetry, durable turn attribution, first-turn/app-session markers, and a default-off delayed-chunk Hume streaming probe.
- Phase 1 shared startup warmkeeper with single-flight refresh, strong lifecycle ownership, jitter, and `EURA_VOICE_WARM_KEEPALIVE` **on by default**.
- Phase 2 authenticated preparation endpoint, bounded 90-second single-flight registry, explicit loader manifest, atomic CLM/camera adoption, live-controller precedence, profile/style invalidation, and a frontend trigger policy defaulting to `app_open`.
- Token prefetch after eligible authenticated startup without opening a microphone, WebSocket, sidecar, or Hume voice session.
- Phase 4's pure 1.8-second gate scaffold and default-off feature flag. Playback, copy, and PCM assets are intentionally not implemented until voice-spec approval and the physical-iPhone AEC/VAD gate pass.

Rollout controls. The two latency paths ship **on**; the two experiments ship **off**:

On by default, each disabled by setting the value to `false`/`disabled`:

- `EURA_VOICE_WARM_KEEPALIVE` — global shared refresh loop. One byte-identical cached
  coaching request per replica per `EURA_VOICE_WARM_INTERVAL_SEC` (default 2700s).
- `EURA_VOICE_PREPARE_ENABLED` — backend preparation endpoint.
- `EXPO_PUBLIC_VOICE_PREPARE_POLICY` — `app_open` (default) prepares on every
  authenticated app open; `recent_voice` restricts it to users who used voice in the
  last 7 days; `disabled` performs token prefetch only.

Off by default, and deliberately so:

- `EURA_HUME_STREAM_PROBE=1` — server half of the diagnostic probe; also requires
  `stream_probe=1` on the CLM request. It returns a synthetic delayed response, so it
  is a manual measurement tool, never a production setting.
- `FeatureFlags.ENABLE_FIRST_TURN_ACKNOWLEDGMENT` — gate scaffold only. Playback,
  copy, and PCM assets are not implemented; enabling it does nothing.

Verification completed locally: 42 targeted backend tests passed with 1 existing expected xfail; TypeScript passed; changed frontend files passed ESLint with warnings only and Prettier. Promotion is still blocked on the production identity trace, Hume partial-audio result, measured four-condition latency distribution, and physical-iPhone validation described below. No seconds-saved claim should be made until those gates are complete.

## Outcome

Reduce a measured cold typed-through-Hume turn from **9.13s to first audio** toward **4–5s to the real answer**. A local acknowledgment is an optional, default-off product experiment after the real path is improved; it is not part of the latency-saving promise.

The implementation must preserve these product constraints:

- Eura remains button-activated. App launch must not open the microphone or a Hume EVI session.
- An app open by a user who never taps the orb must consume no Hume voice minutes.
- Per-user preparation must not call a coaching LLM or write user state.
- A progress acknowledgment must never overlap Eura, the user, or onboarding audio.
- A prepared path must render the same coaching inputs as the ordinary cold path. Valid empty memory for a new user must remain distinguishable from a failed load.

## Baseline and what is already shipped

The 2026-09-01 backend-only Hume probe bypassed microphone/STT but retained Hume, the production CLM endpoint, controller/coaching, and Hume synthesis:

| Probe | Connect | Input to assistant text | Text to first audio | Input to first audio |
|---|---:|---:|---:|---:|
| Cold | 1.02s | 9.11s | 0.02s | **9.13s** |
| Immediate repeat | 0.88s | 5.99s | 0.07s | **6.06s** |

The observed cold premium is **3.07s**, but it is not yet safe to attribute all of that premium to one subsystem. The **6.06s immediate-warm result is a separate warm-path floor**. Phases that remove process-cold or user-cold work share the 3.07s premium as their savings budget; getting below 6.06s requires reducing or streaming work on the warm path.

Relevant existing behavior:

- `api/main.py` warms the controller import, intent client, and coaching prompt once at process startup.
- `PersonaClient` already defaults the shared coaching core to Anthropic's **one-hour** prompt-cache TTL.
- `MiraController` already records intent/classification, coaching-call, total-turn, memory-load, and coaching-context stage timings. The missing work is to carry these into one durable per-turn record and add first-session/ambient/controller-creation timing.
- `getHumeAccessToken()` already has a 30-minute in-memory client cache, but it is first called after the orb tap.
- `LiveScreen` deliberately does not pre-connect Hume on mount.
- `MiraController.init_fsm()` already launches Tier 1, user-profile, and taste-context prewarms in background tasks. A preparation API must await/adopt those exact loaders and expose their outcomes rather than launch a second set of reads.
- The shipping frontend sends `custom_session_id` in Hume `session_settings`; the current CLM route reads Hume's forwarded body field, with regression coverage in `test_clm_session_id_source.py`. The older `session: None` finding describes the pre-fix query-only reader and must not be treated as proof that current production turns are still unidentified. Production verification remains a Phase 0 gate because identity is load-bearing.
- The live Hume controller registry is keyed by `user_id` and has **no 300-second TTL**. It is normally evicted after the last sidecar disconnect, a 10-second reconnect grace, and session distillation. Any preparation registry introduces a second lifecycle and needs explicit collision rules.

The prior T4 report measured the prompt-cache write itself at only about **350ms**. Therefore the plan begins with attribution and does not claim that prompt warming alone explains the 3.07s delta.

## Delivery sequence

### Phase 0 — Make the cold premium attributable

**Goal:** Produce a stage breakdown for every first voice turn before changing behavior.

Backend work:

1. Extend the per-controller `_pipeline_metrics` record with:
   - `controller_create_ms`
   - `first_session_ms`
   - `ambient_ms` and `ambient_outcome` (`fresh`, `cached`, `timeout`, `error`)
   - `intent_total_ms`, `classify_ms`, and `extract_ms`
   - a copy of `context_timings` from the real `_build_coaching_context` path
   - `coaching_latency_ms`, `cache_read`, `cache_write`, provider, and model
   - `controller_total_ms`
   - identity attribution: `clm_session_id_source` (`body`, `query`, `absent`) and resolved `id_source` (`token`, `session`, `borrow`, `fallback`)
   - selected knowledge entry IDs (or stable digests, not full entry text) and detected brand labels
2. Persist the above in `turn_records.payload` through the existing Hume turn record. Do not add promoted database columns.
3. Add an explicit `turn_position=1`/`controller=new|reused` marker so cold turns can be queried without inferring from timestamps.
4. Add a maintained Hume latency probe that sends typed `user_input`, records chat metadata to first audio, and uses dedicated test UUIDs so the backend record persists. It must never use a production user's identity.
5. Verify on production-like traffic that the first **real user turn** resolves through `token` or `session`, not `borrow`/`fallback`. The greeting can precede `session_settings` and is not the gate. Phase 2 is blocked if real turns are not authoritative.
6. Reconcile the stale `session: None` finding after the production trace. If the body ID is absent, fix propagation before any prepared-controller adoption work; do not add a second identity workaround inside preparation.
7. Run an end-to-end Hume streaming spike: have a test CLM emit sentence/chunk A, pause for a known interval, emit B, then `[DONE]`; record whether assistant audio begins before B/`[DONE]`. Code comments and unit tests currently assert concatenation, but the production Hume behavior is the fact that decides the architecture.

Frontend work:

1. Time orb tap through these connection stages:
   - permission result
   - Hume-token ready
   - WebSocket open
   - native recording/audio graph ready
   - Hume `chat_metadata`
2. Retain the existing end-of-speech to assistant-text to first-audio timing.
3. Log one structured line per connection and turn, with `first_turn` and `first_app_session` markers.

Measurement gate:

- Separate four conditions:
  1. cold process + cold returning user controller;
  2. warm process + cold returning user controller;
  3. warm process + warm/reused user controller;
  4. warm process + genuinely new user with legitimately empty history.
- Run at least 30 samples per repeatable warm-process condition. Report p50, p95, and failure rate. For expensive process-cold restarts, report sample count, p50, max observed, and failure rate; do not label an underpowered order statistic as p95.
- Measure `app_open`, `live_visible`, `orb_tap`, and successful voice-session ratios before choosing the full-preparation trigger.
- If `coaching_latency_ms` is more than 50% of `controller_total_ms` on warm turns **and** the Hume spike begins audio before `[DONE]`, promote a scoped first-sentence streaming design ahead of Phase 2. If Hume waits for completion, close that branch with evidence rather than continuing to call the existing word loop streaming.
- Do not move serial work or set savings claims until this split is available. T4 already demonstrated that a synthetic probe can invent savings when production is already parallel.

**Expected user-visible saving:** none. This phase prevents optimizing the wrong layer.

### Phase 1 — Keep shared provider state warm centrally

**Goal:** Prevent long low-traffic gaps from expiring shared provider state.

1. Extract the existing startup warm functions into a reusable voice warmup service.
2. Keep startup warmup exactly as it is, then schedule a guarded refresh before the one-hour coaching cache expires (initial proposal: 45–50 minutes plus jitter).
3. Refresh with the exact byte-identical coaching core used by live turns. A different prompt split does not warm the live cache.
4. Optionally refresh the intent-classifier path in the same cycle only if Phase 0 shows a repeatable first-call premium. Do not ping every 120 seconds merely to preserve an HTTP socket; the existing code measured TLS setup at about 40ms, not seconds.
5. Use one in-process single-flight lock, bounded timeouts, jitter, and failure backoff. Store a strong reference to the task and cancel it during application shutdown.
6. Gate the loop with `EURA_VOICE_WARM_KEEPALIVE`. Emit `cache_read`, `cache_write`, duration, and outcome on every refresh.

Cost control:

- This is global/provider-shared warming, never one warm call per app open.
- A refresh that hits the live one-hour cache should pay cache-read pricing rather than another full write.
- Alert if refreshes unexpectedly report repeated full cache writes or if warmup spend exceeds its daily budget.

**Expected saving:** Phase 0 will set the final number. This phase can claim only the measured **process-cold** component of the 3.07s cold premium; it cannot reduce the 6.06s warm floor.

### Phase 2 — Prepare the user without starting voice

**Goal:** Move user-specific reads off the first spoken turn while preserving button-activated voice.

Backend API:

1. Add authenticated `POST /voice/prepare` in `api/routes/voice.py`.
2. The endpoint prepares, without mutating durable user state:
   - Tier 1 memory
   - user profile/style preferences
   - taste/memory prompt block
   - first-session/distilled-session result
   - optional ambient context when fresh cached location is supplied
3. Do not call Anthropic/OpenAI, open Hume, create a sidecar, start a session boundary, or write conversation history.
4. Make preparation single-flight by `user_id` and store the result/controller in a short-lived registry separate from the live `_controllers` map. Confirm the deployment is single-process or has request affinity: an in-memory controller prepared on replica A cannot be adopted by a CLM turn routed to replica B. If that assumption is false, use a shared serializable snapshot or defer Phase 2; do not report misses as preparation success.
5. Preparation must explicitly await the same Tier 1/profile/taste/first-session loaders that the live controller uses and retain a completion manifest. Do not infer success from non-empty data: a new user legitimately has no `taste_identity`, `known_facts`, wardrobe, or distilled sessions, while `_ensure_tier1_loaded()` currently converts an exception to `{}`. Required stages must report `success`; optional ambient may report `success`, `cached`, `timeout`, or `error` without invalidating the entry.
6. Give prepared entries an initial **60–90 second TTL**, a strict maximum size, and expiry cleanup. Invalidate on in-process wardrobe/profile/taste writes. If Phase 0 shows that TTL is too short to be useful, add a cheap source-revision check before lengthening it; a 2–5 minute unversioned wardrobe snapshot is not acceptable after a Mart purchase.
7. When the first CLM turn creates a controller, atomically adopt a completed prepared entry only when:
   - the turn identity source is authoritative (`token` or `session`);
   - all required preparation stages explicitly succeeded;
   - the entry is unexpired/current; and
   - no live controller already exists.
   Log `prepare_outcome=adopted|miss|expired|stale|rejected|replica_miss` and `adopt_rejected_reason`. If preparation is still running, await only a small measured remainder; otherwise use the ordinary cold path.
8. The camera-first door and CLM door call one atomic `acquire_live_controller(user_id)` operation. Both may consume the prepared entry, but exactly one may win; the other receives the same live controller.

Controller ownership contract (write this as executable tests before endpoint code):

| State/registry | Key | Lifetime/eviction | Writer | Collision precedence |
|---|---|---|---|---|
| preparation task | `user_id` | single-flight until complete/cancelled | `/voice/prepare` | existing live controller cancels/discards preparation |
| prepared entry | `user_id` | 60–90s, bounded LRU, invalidated by relevant writes | completed preparation task | live controller always wins; prepared entry is discarded |
| live `_controllers` | `user_id` | last-sidecar disconnect + reconnect grace + distillation | atomic CLM/camera acquire | authoritative; never replaced by preparation |

Frontend startup:

1. Add `prepareVoice()` to `voice.service.ts`.
2. After auth bootstrap identifies an eligible authenticated user, call `getHumeAccessToken()` to fill its existing memory cache. This is the cheap app-open warmup and does not create a Hume session.
3. Do **not** promote full `prepareVoice()` on every app open until Phase 0 measures open-to-tap ratio and pool cost. Roll out behind a policy flag and compare candidate triggers: first post-onboarding Live arrival, recent successful voice use within a measured lookback, and ordinary Live visibility. `Live` is the navigator's initial route, so Live focus alone is not assumed to reduce calls.
4. When the selected trigger fires, start `prepareVoice()` without blocking splash dismissal or navigation. Token prefetch and eligible preparation use `Promise.allSettled` semantics.
5. Do not run full preparation for signed-out users or while authored onboarding beats are pending.
6. Do not call `connect()`, request microphone permission, start native recording, or create a Hume WebSocket.
7. Avoid letting Mart image/feed prefetch monopolize startup networking ahead of the tiny token/eligible-prepare requests; voice preparation receives higher startup priority, while visual prefetch remains fire-and-forget.

**Expected saving:** only the measured **user-cold** component of the 3.07s premium. If preparation also removes work seen in the warm-controller baseline, account for that separately as a warm-path reduction rather than counting it twice.

### Phase 3 — Remove only the measured warm-path blockers

**Goal:** Reduce the approximately 6.0s warm response rather than only hiding it.

Choose changes from the Phase 0 report, in descending measured contribution. Candidate interventions are:

1. Keep ambient correctness explicit. Today `refresh_ambient_if_stale()` runs before `controller.process_user_request()`, while intent classification happens inside the controller; the current path cannot condition the await on an intent it does not know yet. First measure it. Then choose one coherent design:
   - classify first and await current ambient only for weather/layering-sensitive intents; or
   - use a fresh cached/default snapshot immediately and refresh in background.
   Do not silently stale weather: current coaching changes layering below 65°F and cold-accessory advice below 50°F. Retain the present bounded await until an equivalence/correctness test protects the replacement.
2. Remove duplicate profile/taste reads exposed by the context timing report.
3. Ensure context tasks already launched by `init_fsm()` are adopted rather than repeated. Do not "parallelize" Tier 1 memory again; the T4 report established that it is already pre-fired.
4. Expand deterministic intent fast paths only for high-volume phrases with unambiguous routing. Do not trade latency for routing correctness.
5. If the Phase 0 spike proves Hume synthesizes partial CLM output and coaching is the dominant stage, implement a scoped first-sentence stream before lower-value warm-path tweaks. The current code awaits a completed `controller.process_user_request()` result, performs postprocessing/card decisions, and only then emits word chunks; changing that contract is real implementation work even though the feasibility spike is small. Specify how response rewriting, safety gates, conversation history, reference/shop cards, cancellation, and errors behave once sentence one has escaped. If Hume waits for `[DONE]`, do not build this path.

Each change ships separately behind a flag and must demonstrate a p50 or p95 improvement on the same probe distribution.

**Expected saving:** **0.5–1.5s** is the working target for non-streaming warm-path fixes. A viable first-sentence stream gets its own measured target; no individual change is authorized solely from an estimate.

### Phase 4 — Test a first-turn acknowledgment only after real latency is improved

**Goal:** Make residual latency feel conversational without adding LLM or Hume-TTS work.

1. Keep the acknowledgment flag default-off through internal/TestFlight evaluation. First decide whether a canned first-turn beat belongs in Eura's voice spec; at a 4–5s real-answer latency, a 1.8s gate would fire on most first turns and become a standard opener rather than an exceptional fallback.
2. Do not default to contentless hesitation such as "Mm, let me think." It conflicts with the voice spec's no-affirmation/no-filler posture and calls attention to slowness. Review candidate copy against `EURA_COACHING_VOICE_SPEC.md` and the rendered `_PHRASE_SUPPRESSION_TAIL`. If classification completes before the gate, test a small set of truthful contextual beats; otherwise prefer no line over a misleading one.
3. If copy is approved, add only signed-off prerecorded PCM takes generated through `services/hume/octave.py` with the exact `EURA_VOICE_ID` also bound to Live EVI (`5add9038-28df-40a6-900c-2f736d008ab3`). Store copy/provenance beside the assets and verify the current EVI voice binding before rendering.
4. Schedule one only when all gates hold:
   - first real user turn of the voice session
   - Eura remains `thinking` for about 1.8s
   - Hume is connected and the app is on the Live voice screen
   - onboarding beats and other audio suppression are inactive
   - no assistant text/audio has arrived
   - no acknowledgment has played this session
5. Cancel before playback when assistant text arrives. Stop/clear local playback before enqueuing Hume's first audio.
6. Never use CLM filler chunks: the current Hume integration concatenates them with the real answer.
7. Never use `assistant_input` during `thinking`: the existing gate/history documents that Hume may refuse it while a turn is closing.
8. Record `scheduled`, `played`, `cancelled`, `overlap_prevented`, actual acknowledgment onset, and whether Hume emitted any VAD/user-transcript event while the clip played.

Quality gate:

- Before gate-logic implementation, verify on a physical iPhone that the clip uses the live audio graph and does not self-trigger VAD/STT. The current code is promising: both Hume output and `NativeAudio.enqueueAudio()` use `SoundPlayer` on `AudioHub.shared`, and the device-only Hume path enables voice processing on input and output. The test is still required because voice-processing activation can fail at runtime and the simulator intentionally cannot exercise it.
- Zero audible overlaps and zero acknowledgment-caused user transcripts/barge-ins in 100 automated/manual timing trials across fast, normal, interrupted, backgrounded, onboarding, muted, speaker-volume, headphone, and failed turns.
- Founder review of the copy and repetition rate.
- Blind, on-device ack-on versus ack-off evaluation at the **post-Phase-3** latency distribution. Promote only if perceived responsiveness improves without increasing false-start, repetition, or interruption complaints.

**Expected saving to the real answer:** none.  
**Expected perceived silence:** reduced to approximately **1.8–2.0s**.

## Expected outcome by phase

| State | Real answer target | First audible response |
|---|---:|---:|
| Measured cold baseline | 9.13s | 9.13s |
| Process-cold premium removed | Phase 0 measurement; not below the user-cold/warm-process result by attribution alone | same as real answer |
| Process-cold + user-cold premiums removed | toward the measured **6.06s warm-controller floor** | same as real answer |
| After measured warm-path reduction or viable first-sentence streaming | **about 4–5s target** | same as real answer, or earlier if streaming is proven |
| Optional local acknowledgment experiment | no change | about 1.8–2.0s only in the enabled arm |

The 3.07s cold premium is the combined savings ledger for process warming and user preparation. It is not available once to each phase. Any saving below the 6.06s warm-controller floor must be demonstrated on that warm path and recorded separately.

## Files expected to change

Backend:

- `backend/api/routes/voice.py` — authenticated prepare endpoint
- `backend/api/routes/hume.py` — prepared-controller adoption and durable latency fields
- `backend/api/main.py` — warmkeeper lifecycle
- `backend/services/voice/preparation.py` — new TTL/single-flight preparation registry
- `backend/services/voice/warmkeeper.py` — new reusable startup/periodic shared warming
- `backend/controller/mira_controller.py` and/or its timing seam — per-controller timing payload
- `backend/tests/test_voice_prepare.py`
- `backend/tests/test_voice_warmkeeper.py`
- `backend/tests/test_clm_turn_latency.py`

Frontend:

- `frontend/App.tsx` or `frontend/src/services/startupWarmup.ts` — authenticated non-blocking voice preparation
- `frontend/src/services/api/voice.service.ts` — token prefetch + prepare API
- `frontend/src/hooks/useHumeEVI.ts` — connection-stage telemetry and acknowledgment cancellation signal
- `frontend/src/screens/LiveScreen.tsx` — first-turn acknowledgment orchestration
- `frontend/src/components/live/firstTurnAcknowledgment.ts` — pure gate logic
- bundled PCM assets and their existing audio manifest

## Test plan

Backend unit/integration tests:

- `/voice/prepare` requires auth and never returns tokens or prepared user data.
- Concurrent prepare calls for one user share one task.
- Entries expire, registry size is bounded, and unused entries are released.
- A CLM turn adopts at most one prepared controller; camera and CLM cannot split session state.
- Live-controller precedence, preparation cancellation, expiry, write invalidation, and replica/affinity misses follow the ownership table.
- Prepare failure and timeout fall back to the current path.
- Partial required-stage failure is rejected with a reason; legitimately empty new-user memory with successful loaders is adoptable.
- Prepare performs no LLM calls, Hume calls, durable writes, session distillation, or history mutation.
- Warmkeeper uses the byte-identical prompt prefix, respects flags/timeouts/backoff, and cancels at shutdown.
- Turn records contain complete stage timing, cache attribution, identity source, selected knowledge IDs/digests, and detected brands.
- Differential coaching-input harness: from one immutable DB/profile fixture and message, acquire one controller through the ordinary cold path and one through preparation. Assert equal normalized Tier 1/taste/profile/first-session/ambient inputs, equal selected knowledge IDs, equal detected brands, and a byte-identical rendered coaching prompt (after normalizing intentionally volatile session fields). Do not assert byte-identical LLM prose from a stochastic provider.
- Streaming spike asserts, from phone-observed events, whether first audio precedes the deliberately delayed second chunk and `[DONE]`.

Frontend tests/type checks:

- Eligible authenticated startup prefetches the token exactly once; full preparation follows the configured/cohort trigger exactly once.
- Signed-out/onboarding startup does not perform full preparation.
- Startup preparation never calls `connect`, microphone permission, or native recording.
- A failed prefetch does not block splash/navigation or prevent later orb connection.
- A cached token prevents the orb tap from making another token request.
- Acknowledgment gate covers fast response, interruption, suppression, mute, background, reconnect, and one-per-session behavior.

Device verification:

- Physical iPhone, production-like build, the four process/user conditions defined in Phase 0.
- At least 30 turns per repeatable warm-process condition; report p50/p95 tap-to-ready and end-of-input-to-first-audio. For process-cold runs, report p50 + max observed with the sample count.
- Confirm no Hume session exists before orb tap and no new microphone prompt appears at launch.
- Provisional tap-to-ready target with a warm token cache: p50 at or below **0.9s**, p95 at or below **1.5s**. Replace these with a committed target after the physical-device Phase 0 baseline if native audio setup, rather than token fetch, sets a higher irreducible floor.
- For the acknowledgment experiment, inspect Hume VAD/transcript events while local PCM plays at multiple speaker volumes and with/without headphones; audible non-overlap alone is insufficient.

## Rollout and rollback

1. Ship Phase 0 telemetry first and collect a baseline.
2. Follow the Phase 0 branch: test scoped streaming first when its gate passes. The shared warmkeeper and preparation are enabled by default from this branch; roll either back via `EURA_VOICE_WARM_KEEPALIVE=false` or `EURA_VOICE_PREPARE_ENABLED=false` (and `EXPO_PUBLIC_VOICE_PREPARE_POLICY=disabled` on the client) without a code change.
3. Ship `/voice/prepare` dark, then enable one preparation-trigger policy for internal accounts. Compare preparation hit rate, open-to-tap ratio, expiry/staleness, replica misses, and DB/threadpool pressure before 10%, 50%, and 100% rollout.
4. Promote only if cold p50/p95 improves without increased errors, controller leaks, DB pool pressure, or Hume minutes per app open.
5. Ship the local acknowledgment last under its own flag; disable independently if overlap or repetition is reported.

Success criteria:

- Cold first-turn p50 real answer at or below **5.0s** and p95 at or below **7.0s** once at least 30 production-like cold first turns are available. Until then, use p50 + max observed as the process-cold promotion evidence.
- Tap-to-ready meets the committed warm-token criterion.
- In the optional enabled arm only, first audible acknowledgment at or below **2.0s** when the real answer exceeds the threshold and the A/B quality gate passes.
- No Hume EVI session or voice-minute usage before orb tap; access-token prefetch is allowed.
- No increase in first-turn failure rate or wrong-intent rate.
- No cold-vs-prepared coaching-input differential and no acknowledgment-caused VAD/transcript event.
- No repeated cache-write storm, unbounded prepared-controller growth, or measurable DB pool regression.

## Recommended implementation order

1. Phase 0 timing persistence, authoritative-session production gate, four-condition baseline, and Hume partial-SSE spike.
2. Branch on the evidence:
   - if partial audio is real and coaching exceeds 50% of warm controller time, implement the scoped streaming increment first;
   - otherwise ship the Phase 1 shared warmkeeper first.
3. Re-measure the warm floor and cold premium.
4. Phase 2 token prefetch plus user preparation only if authoritative identity, instance affinity/shared-state strategy, coaching equivalence, and measured user-cold savings all pass.
5. Select remaining Phase 3 work strictly by measured warm-path contribution.
6. Run the default-off Phase 4 acknowledgment A/B only after the real path is acceptably fast and stable.
