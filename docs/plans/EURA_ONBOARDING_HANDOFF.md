# Eura Onboarding — Handoff

**As of:** 2026-08-20 · `main` @ `ff2d01e2`
**Board:** entries **773–788** in `planning/board.jsonl` are this whole thread, in order. That file is the authoritative log; this doc is the orientation.
**Source spec:** `EURA_ONBOARDING_DESIGN_SPEC.md` (2026-08-19, Wahab + CD).

---

## Where things stand in one paragraph

The 6-beat onboarding is **built, merged, and shipping**. Auth is Beat 1 on `OnboardingScreen`; Beats 2–5 run as an overlay inside `LiveScreen`; Beat 6 hands off to a live voice session whose Hume socket is already connected. Eleven pre-recorded clips are bundled. Chips now actually persist (they never did before). Five PRs landed: **#623** (the flow), **#624**, **#626**, **#627** (three bug fixes found during device testing), **#628** (first-session signal, frontend half).

**Nothing has been verified on a device yet**, because the local iOS build is missing its pods — see [Blockers](#blockers). The beats *fire* correctly; nobody has heard them.

The next task is already queued as board **#788**: full first-session coaching behavior. It is **plan-first — do not implement before posting a plan to the board.**

---

## What exists

### The flow

```
OnboardingScreen  = Beat 1 (auth) only
      ↓ enterBeats(): write BEATS_PENDING, then replace("Main",{screen:"Live"})
LiveScreen  — mounts useHumeEVI ONCE
  └─ <OnboardingBeats/> overlay
       Beat 2  intro clip
       Beat 3  gender + chips → reaction clip → persist (retried)
       Beat 4  Pinterest (skippable, prominent)
       Beat 5  setMicPaused(true) → connectVoice() → readback → session opener
       ↓ overlay unmounts, mic unpauses, audio suppression lifts
  Beat 6  same live socket, zero reconnect
```

### Files

| File | Role |
|---|---|
| [`hooks/useOnboardingBeats.ts`](../../frontend/src/hooks/useOnboardingBeats.ts) | The beat state machine. Owns gender/chips, sequences clips, pre-connects Hume, persists. |
| [`components/onboarding/OnboardingBeats.tsx`](../../frontend/src/components/onboarding/OnboardingBeats.tsx) | Full-bleed overlay shell hosting Beats 2–5. |
| [`utils/onboardingClips.ts`](../../frontend/src/utils/onboardingClips.ts) | `readbackClipKeyFor(chips)` — declarative rule table, order-independent. |
| [`utils/persistWithRetry.ts`](../../frontend/src/utils/persistWithRetry.ts) | Bounded background retry. Used for both Beat 3 writes. |
| [`assets/euraAudio.ts`](../../frontend/src/assets/euraAudio.ts) | Clip registry + a `__DEV__` parity guard. |
| [`components/onboarding/StyleStep.tsx`](../../frontend/src/components/onboarding/StyleStep.tsx) | Beat 3 UI. **Reused**, converted to controlled. |
| [`components/onboarding/PinterestStep.tsx`](../../frontend/src/components/onboarding/PinterestStep.tsx) | Beat 4. **Reused**, OAuth logic untouched. |
| [`assets/audio/eura/onboarding/COPY.md`](../../frontend/assets/audio/eura/onboarding/COPY.md) | Signed-off clip copy. **The recording artifact** — render from this. |
| `backend/scripts/pre_render_bridge_audio.py` | Renders the clips. Name is a misnomer (see below). |

### Deleted

`usePostOnboardingBridge.ts`, five `Bridge*` components, and 24 orphaned MP3s. `ColorPaletteStep`/`ColorPaletteResult` **still exist** — `ColorPaletteScreen` uses them standalone; they just left the onboarding flow.

---

## Things that will bite you

These cost real debugging time. Read before touching anything.

**1. `frontend/modules/audio/` cannot play clips.** It's a raw-PCM sink — int16/48kHz/mono, no decoder, no file input, and **no playback-finished event**, which is the signal every beat transition waits on. An MP3 fed to it comes out as noise. Use `useBridgeTTS` (expo-audio). Do not "optimize" onto the native module.

**2. Nav params do not reach `LiveScreen` through the nested tab navigator.** `replace("Main", { screen: "Live", params })` does not deliver to `useRoute()`. Eligibility is gated on **AsyncStorage** (`BEATS_PENDING`), not the param. The param survives only as a fast path. This burned an entire debug cycle — the old bridge read the same param and nobody noticed, because a bridge that stays `inactive` looks like one with nothing to say.

**3. Onboarding storage flags are device-scoped, not user-scoped.** All three live in `ONBOARDING_KEYS` (`services/api/config.ts`) and are cleared together by `AuthContext.clearOnboardingState()`. **If you add a fourth, wire it into that helper.** Shipping a flag without a reset is exactly how the beats stopped firing for every new user on a used device.

**4. `pre_render_bridge_audio.py` is misnamed.** It renders the *onboarding* clips now. `pre_render_onboarding_audio.py` is a **different** script for the server-side voice-onboarding prompts in `backend/assets/onboarding_audio/`. Easy to confuse; the docstring says so.

**5. Readback keys ↔ MP3 filenames have no compile-time guard.** A mismatch is a silent 1.2s pause at the aha moment. A `__DEV__` assertion in `euraAudio.ts` catches it on launch. There is no frontend test runner, which is why it's an assertion and not a test.

**6. Hume connects at Beat 5, not Beat 4.** Beat 4 is Pinterest, Pinterest OAuth backgrounds the app, and `useHumeEVI`'s AppState handler disconnects on background — connecting at Beat 4 tears itself down for exactly the users who accept.

---

## Blockers

### 1. ~~The iOS build is missing all its pods~~ — RESOLVED, AND THIS DIAGNOSIS WAS WRONG

> **Superseded by `0e4caf40` (2026-08-20).** The pods were never missing. They are **path-based
> development pods** living in `Pods/Local Podspecs` (119 of them, `ExpoAudio.podspec.json` among
> them) that compile straight from `node_modules` — a fresh build linked 1,121 ExpoAudio symbols
> and the error still fired. `npx expo prebuild --clean` **never fixed this and never could**;
> do not run it for this symptom and do not pass that instruction on. The real cause was a Swift
> class-name collision: `frontend/modules/audio` and `expo-audio` both declared `AudioModule`, so
> autolinking registered the bare name twice. Fixed on `main`. Onboarding audio should now be
> audible — a silent-beats report after that commit is a **new** bug, not this one.

Still true and still useful: `metro.config.js` sets `resetCache = false`, so use
`npx expo start --clear` when JS changes seem not to land.

Since #627 a missing audio module degrades gracefully: beats run **silent but correctly paced** instead of blowing past in one frame.

### 2. T0 — audio-session contention, still untested

From Beat 5, two engines share one `AVAudioSession`: `expo-audio` and Hume's `AudioHub` at `.playAndRecord` with AEC. **They have never overlapped in this codebase.** The Simulator does not reproduce it. Needs a physical device. If the readback sounds ducked, quiet, or routes oddly, that's this. Fallback: move `connectVoice()` later in Beat 5.

### 3. CI is down repo-wide

Every job fails in ~2s with `steps: 0` — runners never allocate. **Not caused by this work**; `main` has been failing this way for days, including merged PRs #620/#622. Needs someone with repo admin to check the Actions billing/spending limit. Until then, run the gates locally:

```bash
cd frontend && npx tsc --noEmit && npx prettier --check "src/**/*.{ts,tsx}"
cd backend && .venv311/bin/python -m ruff format --check . && \
  .venv311/bin/python -m services.sysmodel.generate --check
```

Baselines: eslint **20 errors on `main`** (don't chase them). Backend suite: **7,261 pass / 6 fail**, and 5 of those 6 fail identically on `main` — the 6th (`test_selector_p99_under_10ms`) is a load-sensitive perf assertion that passes in isolation.

---

## Testing the flow

The reliable repro is **fresh install + brand-new account**. Both halves matter:

- **Delete and reinstall.** Devices that ran the flow before the #624 fix still hold a stale `onboardingBeatsCompleted`.
- **Use a genuinely new account.** Reusing an Apple/Google account returns `isNewUser: false` and the server says `onboarding_completed: true`, so `skipToLive()` runs and you correctly get no beats.

On launch you'll see the decision logged:

```
[beats] eligible=true (pending=true played=false navParam=false)
```

`navParam=false` is expected and fine — see trap #2.

---

## Known gaps (product decisions, not bugs)

- **≤45s criterion misses by ~1s**, entirely on `intro.mp3` at **10.34s** against an ~8s budget. Measured, not estimated. Every other clip is inside its beat's budget. Either trim the line (a suggested trim sits unrendered in `COPY.md`) or drop the criterion — the spec picked 8s before anyone had heard the line.
- **Pinterest skip rate is a `console.log`, not telemetry.** There is no general-purpose analytics sink — the only `trackEvent` is mart-scoped (`product_id` required, posts to `/mart/events/batch`). Spec criterion #3 gates a real product decision (>70% skip → move Pinterest to a post-session-1 deepener) on a number nobody can currently read.
- **Chips land in `style_dna.aesthetic_references`**, via `PUT /user/style-profile` with empty colour arrays. That's the pragmatic home, not the right one. A dedicated `users.aesthetic_chips` column is the clean target for `aesthetic_fingerprint` prompt seeding.
- **`EURA_ONBOARDING_ARC_SPEC.md` does not exist** — not in the repo, not in git history. The "O0/O1/O2/O4" labels in the design spec point at a companion doc that was never committed. Don't go looking for it.

---

> **Continued in [`EURA_FIRST_SESSION_HANDOFF.md`](EURA_FIRST_SESSION_HANDOFF.md)** — board 788–803,
> covering first-session coaching (PR #635) and the post-merge UX pass (PR #641). Two issues from
> Wahab's simulator test are still open there, both blocked on one reproduction.

## Next task — board #788

**Plan-first. Do not implement before posting a plan to the board.**

Full first-session coaching behavior, four pieces: re-record `session_opener.mp3` (the current one offers a fork; Eura should lead), greeting suppression in `hume.py`, `is_first_session` passthrough, and the first-session prompt block with three adaptive branches. **Full permission to edit `hume.py`, `mira_controller.py`, `eura_coaching_system.py`** for that work — the earlier ownership split is lifted. Read #788 in full; it carries the behavioral spec.

### Three corrections to #788's premises

Verified against the tree — worth knowing before you start:

1. **The frontend WS param landed in PR #628, not #623.** It's `&first_session=1`, appended in `useHumeEVI.connect()`, sourced from `ONBOARDING_KEYS.BEATS_PENDING`. Treat it as a **hint, not a fact** — it's client-asserted and a reinstall resets it. It exists only because the greeting fast path returns before `user_id` is resolved. The backend should stay authoritative.
2. **The beats already merged in five PRs, not two** — #623, #624, #626, #627, #628.
3. **The client already drops all Hume audio during the beats** (`setAudioOutputSuppressed`, PR #628). So if the backend greeting fires today it's *inaudible*, not merely quiet. Suppressing it server-side is still worth doing to save the turn, but the collision is already contained on the client.

### Load-bearing facts for that work

- **The greeting fast path returns at `hume.py:757`; `user_id` is resolved at `:778`.** A session-1-aware greeting needs that ordering changed. The comment there calls this path "the first thing a user ever waits on" — it is deliberately free of DB work. PR #625 hardened `_resolve_turn_user_id` for SEC-1; tread carefully.
- **The consultation gate already exists** — `mira_controller.py:1450-1495`, fires on `count_distilled_sessions == 0 AND taste_identity IS NULL`, injects the block at `eura_coaching_system.py:837-860` (gated at `:1206`), captures the reply, feeds it into taste-identity extraction at raised confidence. #788 says expand it, not replace it. Agreed — do that.
- **It is strictly one-shot**, not the 3-turn window the design spec describes. `_consultation_active_this_turn` is set on the firing turn and cleared on the next.
- **`_build_coaching_context` (`mira_controller.py:2020-2110`) carries no session count.** `session_turn_count` is turns *within* this session. This is the actual gap behind "Eura should know it's their first session."
- **Onboarding must never write a `distilled_sessions` row.** `finalize.py:14-19` explains why — it would consume one of the three taste-identity formation slots. There are permanent tests asserting the count stays 0.

---

## Practice notes

- **Verify the branch is current immediately before merging** (`git rev-list --count HEAD..main`). PR #628 merged 2 commits behind and landed on top of #625, which touched the *same two frontend files*. It came out clean by luck of non-overlapping line ranges, not by checking.
- **Never `git add -A`** — ~430 untracked eval/probe/draft artifacts will be swept in. Stage explicit paths.
- **`planning/` is gitignored.** The board is local-only and does not sync via git.
- Board ids were set manually from **773** because the file was truncated to 0 bytes; the helper's auto-increment would restart at 1 and collide with ids cited throughout the codebase. Use `author: "code"` — the historical `"cli"` value is now rejected by `_VALID_AUTHORS`.
