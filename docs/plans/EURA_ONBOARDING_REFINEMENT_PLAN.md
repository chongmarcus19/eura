# Eura onboarding refinement — implementation plan

Status: implemented and tested
Branch: `codex/refine-onboarding`
Base: GitHub `main` at `35195fc4`

Implementation outcome: the shared picker adds Workwear, Tailored, and Bold Prints. Gorpcore and Avant-Garde remain deferred because the review did not support promoting them to first-run choices yet; `rugged` remains a backend-compatible legacy value but is no longer shown. The arrival, prerecorded captions, server-gated first Mart build, dedicated build screen, and output-reactive orb are implemented in the same branch.

## Executive recommendation

Treat this as one first-session polish project, but ship it in three implementation slices:

1. **Taste + first-Mart sequencing** — expand the picker with vocabulary the Mart can actually use, then prevent the first Mart build from starting before those writes land.
2. **Eura arrival + subtitles** — add a short reveal phase before the first line and caption every spoken prerecorded beat.
3. **Voice-reactive orb** — expose Eura output level from both audio paths and make the orb react to the speaker, not the microphone.

The first-Mart sequencing fix is the load-bearing part. Today `OnboardingScreen.enterBeats()` sets `hasCompletedOnboarding=true` before Beat 3, which makes `RootNavigator` call `prefetchFeed()`. That GET can start the user's one-time, ~50-second Mart build before their gender/aesthetic selections have been persisted. The new first-build screen should not be built without also fixing that race.

## 1. Add more unisex aesthetics

### What exists

- `frontend/src/components/onboarding/StyleStep.tsx` maintains three mostly duplicated arrays for womenswear, menswear, and both/fluid.
- The current vocabulary is `minimalist`, `classic`, `streetwear`, `bohemian`, `preppy`, `edgy`, `athleisure`, `rugged`, and `smart-casual`.
- The UI allows up to three chips and persists their IDs verbatim to `user_style_dna.style_preferences.aesthetic_references` through `PUT /user/style-profile`.
- The backend accepts arbitrary strings, but useful Mart behavior depends on the strings resolving into its controlled taste vocabulary. The strongest unused, already-supported gender-neutral lanes are `workwear`, `tailored`, `gorpcore`, `avant-garde`, and `print-led`.

### Recommended additions for the first pass

| Display label | Stored ID | Why add it now | Existing backend support |
|---|---|---|---|
| Workwear | `workwear` | A major utility/heritage lane and currently represented only indirectly by the men's `rugged` chip | Controlled taste tag; direct alias; product-query vocabulary |
| Gorpcore | `gorpcore` | Covers technical outdoor dressing that streetwear/athleisure do not | Dedicated tag with 7 graph brands; direct alias; garment-specific query vocabulary |
| Tailored | `tailored` | Separates construction-led dressing from generic `classic` or occasion-led `smart-casual` | Dedicated tag with 9 graph brands; maps to classic + tailored |
| Avant-Garde | `avant-garde` | Covers deconstruction and experimental silhouette, currently absent from every live picker | Dedicated tag with 6 graph brands; direct aliases |
| Bold Prints | `print-led` | Supplies the expressive counterweight to minimalist/classic without making volume or excess the definition | Dedicated tag with 11 graph brands; `maximalist`, colorful, print, and statement aliases already resolve here |

All five can be worn across gender presentations and have enough current backend depth to affect brand selection. Current fashion coverage also supports utility/workwear, gorpcore, print-led dressing, and deconstruction as durable style directions rather than sex-specific collections.

### Do not add yet

- **Romantic:** the backend's `romantic` brand tag intentionally has zero graph depth pending the women's authoring pass; the UI already removed it for insufficient inventory.
- **Scandi** and **Coastal:** each has only three graph brands today, too shallow for a primary onboarding choice.
- **Quiet Luxury / Old Money / Dark Academia:** recognized, but they heavily overlap the existing Minimalist + Classic + Preppy choices. Add only if user testing shows people look for those exact labels.
- **Vintage / Y2K:** understandable user language but not yet deterministic Mart lanes. They need alias/tag/product-vocabulary work before becoming high-confidence onboarding inputs.
- **Maximalist** as the stored canonical ID: the backend deliberately chose `print-led`; “maximalist” remains a supported user alias. “Bold Prints” is more precise UI copy.

### Implementation

1. Replace the three duplicated aesthetic arrays in `StyleStep.tsx` with one shared `AESTHETICS` list. Keep the gender selection solely for collection routing; do not gender the taste vocabulary.
2. Add the five IDs above and keep the three-pick cap. With roughly 14 choices, retain the wrapped chip layout but group/order it from broad to directional so scanning remains fast.
3. Decide whether to retain `rugged` beside `workwear`. Recommendation: keep it for now for stored-profile compatibility, but label it “Rugged / Outdoors” so it is visibly distinct from Workwear.
4. Add the new IDs to `frontend/assets/audio/eura/onboarding/COPY.md`'s chip-vocabulary record.
5. Extend backend tests around `_parse_taste`, onboarding anchor synthesis, and Mart profile projection so each picker ID proves it reaches the intended controlled tag(s).
6. Validate each lane against both menswear and womenswear brand candidates before release. No curated brand-graph edits belong on this branch; that file has a data-only review gate.

### Acceptance criteria

- Every gender choice sees the same aesthetic list.
- A user can still choose zero to three aesthetics.
- Each new ID persists unchanged in `aesthetic_references` and changes the generated onboarding taste anchor.
- Each new ID resolves to at least one intended Mart taste tag in a backend test.
- Existing stored IDs continue to render and influence taste.

## 2. Add a grand arrival before Eura's first line

### What exists

Beat 2 mounts an overlay with a large `MiraOrb`, and `useOnboardingBeats` starts `intro.mp3` immediately. The overlay fades in for 400ms, so Eura can begin speaking while the visual is still appearing. There is no reveal-complete signal.

### Recommended experience

Add a **1.8–2.2 second Eura arrival phase** before Beat 2 audio:

- the existing constellation field draws/brightens from the edges;
- a small central point blooms into the orb;
- two or three rings expand, then settle into the normal idle orb;
- only after the settle does the intro clip begin.

This should feel like Eura arriving, not a logo animation. Avoid a skip button for a two-second reveal, avoid blocking on network/native audio, and avoid another spoken line. The current 0.7s entrance cue belongs to the later onboarding-to-Live handoff and should not be reused here.

### Implementation

1. Add a focused component such as `frontend/src/components/onboarding/EuraArrival.tsx` using the existing Reanimated and SVG dependencies. Reuse the visual language from `ConstellationBackdrop`; do not add a video asset or new native animation dependency.
2. Add a reveal state/callback to `OnboardingBeats` and `useOnboardingBeats`. The Beat 2 intro effect must await `onRevealComplete` before calling `playBundled()`.
3. Add a safety timeout slightly longer than the animation so an interrupted Reanimated completion can never strand onboarding.
4. Respect iOS Reduce Motion: cross-fade the constellation and orb over a short duration, then fire the same completion callback.
5. Keep the orb mounted across reveal -> speaking so it does not jump layouts.

### Acceptance criteria

- No intro audio starts before the arrival animation settles.
- The reveal runs once per account onboarding and cannot replay on a Beat 2 re-render.
- Reduce Motion users get a short fade, not scaling/expanding rings.
- Animation failure falls through to the intro rather than hanging.
- Total added time is at most ~2.2s and time-to-first-live-exchange is remeasured on device.

## 3. Subtitle the onboarding beats

### Recommendation: subtitle every spoken beat

Captioning only the intro would make accessibility disappear halfway through the same scripted conversation. Caption all four speech clips:

- intro (Beat 2)
- reaction (Beat 3, after Continue)
- Pinterest ask (Beat 4)
- session opener (Beat 5/6 handoff)

Do not caption `entrance.mp3`; it is a non-speech chime. Live Hume speech is already rendered from `agentTranscript` after the overlay exits.

### Can the prerecorded clips support this?

Yes. The exact signed-off text and measured duration of every clip already live in `frontend/assets/audio/eura/onboarding/COPY.md`. No speech-to-text service is needed. Whole-sentence subtitles only need playback start/finish, which `useBridgeTTS` already observes. Word-by-word highlighting would need cue timing or waveform/transcript alignment and is unnecessary for this pass.

### Implementation

1. Change the onboarding asset registry from bare asset lookups to clip metadata (`asset`, `caption`, optionally `durationMs`). Keep static `require()` paths.
2. Have `useBridgeTTS.playBundled()` accept/emit clip identity or add `activeCaption` to `useOnboardingBeats`. Set the caption immediately before playback and clear it on finish, timeout, failure, cancellation, and unmount.
3. Pass `subtitle` into `OnboardingBeats` and render one shared caption surface above the bottom safe area. It must sit above Beat 3/4 controls and remain readable in both themes.
4. Use the exact clip transcript. When audio copy changes, update `COPY.md`, the clip metadata, and the existing backend first-session prompt contract together.
5. Make the subtitle an accessibility live region, but do not announce it twice when VoiceOver is already reading the underlying controls.

### Acceptance criteria

- Every spoken prerecorded clip shows its exact text for the duration of playback.
- Failed/missing audio still shows the line during the existing silent dwell, preserving a usable silent onboarding.
- Captions never survive into the next beat or the Live screen.
- Long intro text wraps without covering the orb or picker controls at supported iPhone sizes.

## 4. Give the first Mart build its own experience, then make returning loads instant

### What exists

- The backend already has the right authoritative distinction. No persisted `users.mart_state.feed` returns `building: true`, starts one background build, and polls until the drop is persisted. A stored drop is served without rebuilding.
- `MartScreen` currently renders the same `MartSkeleton` for ordinary fetches and the one-time ~50s build, with only a small “Eura is putting your drop together…” row.
- `RootNavigator` calls `prefetchFeed()` after auth/onboarding and prefetches images, but `mart.service.ts` throws away the response. Opening Mart still issues another GET and cannot paint the cached feed immediately.
- For a new user, that prefetch can start before Beat 3 taste persistence (the race described above).

### Recommended behavior

**First ever build:** show a full-screen, branded `FirstMartBuildScreen` whenever the server returns `building=true`. Use Eura's orb/hanger/constellation language and slowly rotate honest, non-percent copy such as “Reading your direction,” “Pulling pieces that fit it,” and “Building your first drop.” Do not show fake progress percentages; the backend does not expose stages.

**Returning user:** render the in-memory prefetched response immediately, including reactions and looks, then revalidate in the background. The server remains truth; do not persist the whole feed in AsyncStorage.

### Implementation

1. Add `FirstMartBuildScreen.tsx` (or a component under `components/mart/`) and render it instead of `MartSkeleton` only when `isBuilding && !showSaved`.
2. Let the existing `building` response be the first-time flag. Do not introduce a device-only “first Mart seen” key; a missing server drop genuinely requires the build experience again.
3. Refactor `mart.service.ts` prefetch into a small account-reset in-memory cache:
   - retain the page-1 `MartFeedResponse`, not just an `_prefetched` boolean;
   - deduplicate concurrent prefetch/screen requests with one promise;
   - expose cached data synchronously to `MartScreen`;
   - continue resetting it on logout/account change.
4. On `MartScreen` mount, hydrate from cached data synchronously. If it contains a stored drop, show it immediately and revalidate without switching back to a skeleton. If it says `building`, enter the first-build screen and keep the existing 4s poll.
5. Move the **new-user** prefetch trigger until onboarding taste writes have settled:
   - `RootNavigator` should skip prefetch while `BEATS_PENDING=true`;
   - `confirmLane` should retain a promise for the gender/style writes instead of only fire-and-forget;
   - Beat 5/finish should wait for those writes with a short upper bound, then call `prefetchFeed()`;
   - returning users with no pending beats should still prefetch immediately after login.
6. When the first drop lands, prefetch the first visible look/card images and hold the build screen only for a short bounded image-warmup before cross-fading to the feed. Never let image prefetch hang the Mart.
7. Keep the current backend failure latch and explicit retry. The first-build screen needs a matching full-screen failure/retry state after `build_failed=true`.

Pinterest scanning is asynchronous and should not block the first drop. The immediate gender/aesthetic writes should be present; Pinterest can enrich later drops when its scan finishes.

### Acceptance criteria

- A new user's first Mart build cannot start before their lane/style write has settled or its bounded retry window expires.
- `building=true` never shows a generic skeleton; it shows the dedicated Eura-building experience.
- Polling remains deduplicated and stops on unmount, success, timeout, or `build_failed`.
- A returning user with a prefetched stored drop sees content on the first Mart render, followed by a background revalidation.
- Logout/account change cannot leak a previous user's cached drop.
- A cold app open with network failure can still show the prefetched-in-this-session drop but surfaces revalidation failure non-destructively.

## 5. Make the orb pulse with Eura's voice

### What exists

- `LiveScreen` hardcodes `const audioLevel = 0`.
- `MiraOrb` has an `audioLevel` prop, but applies it only when `state === "listening"`. That would represent the user's microphone, not Eura speaking.
- `speaking` currently uses a fixed 700ms loop, so it signals activity but does not follow the voice.
- Prerecorded beats play through Expo Audio; live Eura audio arrives from Hume as base64 linear-16 PCM chunks before being queued in the native audio module.

### Recommended behavior

Use one normalized `euraOutputLevel` (0...1) for both paths. While speaking, let level affect core scale, outer-glow scale, and glow opacity with attack/release smoothing. Keep motion restrained (roughly 1.00...1.14 scale) so speech reads as living energy rather than bass visualization. Keep the existing fixed speaking pulse as a fallback when sampling is unsupported.

### Prerecorded clips

Expo Audio 55 exposes real-time `audioSampleUpdate` PCM frames on `AudioPlayer`. In `useBridgeTTS`, enable sampling when supported, compute RMS from a decimated frame set, smooth/normalize it, and expose `audioLevel` alongside `isSpeaking`. This works with the bundled MP3 clips after decode and stays aligned to actual playback.

### Live Hume voice

The live path already receives linear-16 PCM. Add a pure helper that decodes/decimates each output chunk into a short amplitude envelope. Queue those envelope frames using each chunk's sample count/duration so UI timing tracks the native playback queue; clear the queue on interruption, suppression, disconnect, and `assistant_end`. Expose `agentAudioLevel` from `useHumeEVI` and pass it to `MiraOrb`.

If receive-time envelope scheduling proves visibly ahead of native playback on device, the fallback is a small native `onAudioOutputLevel` event emitted from the actual playback node. Do not use microphone input level: that makes the orb react to the wrong person and can leak room noise into Eura's speaking animation.

### Implementation

1. Add a shared pure normalization/smoothing utility for PCM RMS -> 0...1 display level.
2. Extend `useBridgeTTS` with an audio-sample subscription and return `audioLevel`.
3. Extend `useHumeEVI` with `agentAudioLevel`, driven by output chunks/envelope timing.
4. Pass the appropriate level through `useOnboardingBeats`, `OnboardingBeats`, and `LiveScreen`.
5. Change `MiraOrb` audio reactivity to run only for `state === "speaking"`; listening keeps its semantic ripple but does not use Eura output level.
6. Clamp, smooth, and decay to zero. Avoid React state updates for every raw sample; throttle to animation-friendly updates/shared values.

### Acceptance criteria

- The orb visibly follows syllables in every prerecorded speech clip and live Eura response.
- Silence between words decays smoothly rather than snapping or continuing a fixed beat.
- User speech while Eura listens does not drive the Eura-speaking pulse.
- Interruption/stop/disconnect clears the level within one animation frame/decay window.
- Unsupported sampling falls back to the current speaking loop without breaking onboarding or voice.

## Suggested delivery order and estimates

| Slice | Work | Estimate |
|---|---|---|
| A | Picker vocabulary, persistence tests, Mart trigger race, response cache, first-build screen | 3–5 engineering days |
| B | Arrival animation, reduced-motion path, all-beat subtitles | 2–3 engineering days plus visual review |
| C | Prerecorded/live audio envelopes, orb integration, device tuning | 2–4 engineering days |
| QA | Fresh account, returning account, failed build, silent audio fallback, VoiceOver, Reduce Motion, interruption | 1–2 days |

The audio-reactive live path carries the most device-level tuning risk. The subtitle and first-Mart distinctions are low-risk because the required playback and backend state signals already exist.

## Verification matrix

Test on a physical iPhone/dev build; Expo Go is not sufficient for the native Hume audio module.

- Fresh email, Apple, and Google accounts.
- Kill/relaunch during arrival, Beat 3, Beat 5, and first Mart build.
- Zero aesthetic picks and three picks, across all three collection choices.
- Slow/offline style-profile write when leaving Beat 3.
- First Mart build success, background failure, explicit retry, and >2 minute timeout.
- Returning login with stored Mart; logout then different account.
- VoiceOver on/off and Reduce Motion on/off.
- Bundled audio unavailable (silent dwell) with subtitles still present.
- Live speech, long pauses, interruption, mute, leave Live for Mart, and return.

## Research references

- Vogue, [luxury's 2025 gorpcore/technical-outdoor direction](https://www.vogue.com/article/would-you-chop-wood-in-prada-how-luxury-is-reimaging-gorpcore)
- Vogue, [utility jackets as a 2025 workwear-led outerwear direction](https://www.vogue.com/article/how-to-style-utility-jackets)
- Vogue, [2025 deconstruction and inside-out dressing](https://www.vogue.com/article/when-in-doubt-wear-your-clothes-backwards-or-inside-out)
- Vogue, [2025 print-led dressing after a long minimalist cycle](https://www.vogue.com/article/polka-dot-print-trend)
- Expo SDK 55, [Audio API and real-time sample frames](https://docs.expo.dev/versions/v55.0.0/sdk/audio/)
