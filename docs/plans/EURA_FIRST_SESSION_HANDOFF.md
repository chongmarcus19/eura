# Eura First-Session Coaching — Handoff

**As of:** 2026-08-21 · `main` @ `016043ab`
**Board:** entries **788–803** in `planning/board.jsonl` are this thread, in order. That file is the log; this doc is the orientation.
**Predecessor:** [`EURA_ONBOARDING_HANDOFF.md`](EURA_ONBOARDING_HANDOFF.md) covers 773–788 (the beats themselves). Read its "Things that will bite you" — still accurate except where corrected below.

---

## Where things stand in one paragraph

First-session coaching is **built, merged, and shipping** across two PRs. **#635** landed the four pieces of board #788: the opener re-record, greeting suppression in `hume.py`, `is_first_session` passthrough, and the first-session prompt block. **#641** landed four of the six UX issues Wahab found on the simulator (board #793): the revised clip copy, Octave affect steering, the orb on beats 3–4, and a welcome-card fix that was later superseded (see [Corrections](#corrections-to-things-this-thread-got-wrong)). **Nothing here has been heard on a device.** Two issues remain open and both are blocked on a single simulator run.

---

## What shipped

### Backend
| Thing | Where |
|---|---|
| `is_first_session` / `session_count` on the coaching context | `MiraController._resolve_first_session`, read in `_build_coaching_context` |
| First-session prompt block (3 branches, edge cases, close, 4 few-shots) | `prompts/eura_coaching_system.py`, section key `first_session` |
| Greeting suppression on the onboarding connect | `api/routes/hume.py` — `_client_owns_opener`, fast path |
| Octave acting instructions | `services/hume/octave.py` `description=`, `scripts/pre_render_bridge_audio.py` `DIRECTION` |

### Frontend
Orb on beats 3 and 4 (`OnboardingBeats.tsx`, rendered in the shell, not inside the step components). `ONBOARDING_KEYS.GREETING_SEEN`. Two re-recorded clips.

### Clip copy, current
| Clip | Line | Length |
|---|---|---|
| `intro.mp3` (Beat 2) | "Hey — I'm Eura, your stylist. I can help you put outfits together, find new pieces, or answer pretty much anything about style. Let me see what you're drawn to." | 9.26s |
| `session_opener.mp3` (Beat 6) | "So — what do you usually throw on most days?" | 3.74s |

---

## Open work

### 1. Issues 1 and 4 — blocked on one simulator run

Nothing has been written for either, deliberately. Both are settled by **one reproduction on current main, reading the backend log for the greeting turn's `path=` value**:

| Log value | Meaning | Fix |
|---|---|---|
| `path=greeting_suppressed` | Suppression works — the text bubble is a frontend problem | Frontend |
| `path=greeting` | The `first_session` param is not arriving | Backend plumbing |
| anything else | **Candidate (d), the lead suspect** — see below | Backend |
| no line at all | Stale Railway deploy | Redeploy, retest |

**Issue 1** — the greeting *text bubble* ("Hey! What are we working on today?") still renders after the overlay unmounts, though nothing is spoken. Do not read "no audio" as evidence the backend suppression fired: since PR #628 the client drops *all* Hume audio during beats, so silence is fully explained without the backend doing anything. The bubble is `agentTranscript`, set from Hume's `assistant_message` — Hume only has that text if our CLM produced it.

**Candidate (d), unverified and most likely.** `_is_hume_greeting_instruction` prefix-matches four fixed strings (`"speak your greeting"`, `"greet the user"`, `"introduce yourself"`, `"say hello to the user"`). If Hume's actual instruction wording is none of them, the turn falls through to the full controller — and `controller/handlers/chat_handlers.py:881` returns **the identical string** as a `quick_responses["greeting"]`. The suppression sits inside the fast-path branch and would never see that turn. That produces exactly what was observed. Two candidates are already dead: `BEATS_PENDING` is cleared in `finish()` *after* the opener plays, so the flag is genuinely true when the socket URL is built; and `bdec654e` states outright that the app's query params reach the CLM (it is how `token` and `lat/lon` arrive).

**Issue 4** — "Tap the orb to connect with Eura" flashes after the beats hand off. Hypothesis, not a diagnosis: `connect()` sets `isSessionActive(true)` *after* an early return that dedupes in-flight connects, so a coalesced connect never sets the flag while the socket is genuinely up. The hook's own comment says the UI must render intent, not transport. Preferred fix is narrow — move the assignment above the early return — but confirm with the same run.

### 2. Nine clips are still undirected

`reaction.mp3`, `pinterest_ask.mp3`, and all seven `readbacks/*.mp3` were rendered before the `DIRECTION` field existed. The readback is the aha moment, so it is the worst one to leave cold, and a flow where the intro is warm and the readback is flat has exactly the inconsistency the re-roll was meant to fix. Not done here because those are takes a human already chose — replacing them is a decision, not a side effect.

`python -m scripts.pre_render_bridge_audio --only <stems> --force` when someone decides. **The script now applies `DIRECTION` to every line**, so any re-render changes character; there is a comment at the constant saying so.

### 3. The far seam — needs ears, not code

Beats 2–5 now have acting instructions. **Beat 6 is live EVI, which gets none.** Warming the clips may have fixed the seam inside onboarding and widened the one at the edge of it. If it reads as two people, the fix is carrying the same direction into the EVI config, not flattening the clip.

### 4. Deferred, each recorded on the board

- **Consultation capture is one turn; the guided flow is three.** `_capture_consultation_response_if_pending` stores a single turn at 500 chars, and that transcript is what drives the 0.85-confidence taste-identity path (`taste_context.py:718-722`) versus 0.65 for behavioral synthesis. Tracing the flow: the gate fires on turn 1, so the captured turn is **turn 2 — the Q2 style-icon answer**. Q1 and Q3 never reach the extractor's primary slot. Not lost (distillation still harvests at 0.65), but arbitrary. Deferred on purpose and kept uncoupled: it decides what Eura believes about someone for their next three sessions, so it deserves measurement before it ships.
- **Branch-distribution telemetry.** The A/B/C branch is a model-internal choice; logging it directly needs an output marker plus rewriter changes, which #788 forbids. Post-hoc classifier over `raw_session_logs` is the cheap version.

---

## Corrections to things this thread got wrong

**1. The `hasSeenMiraGreeting` fix caused a bug, and someone else fixed it by cutting the card.** PR #641 added `GREETING_SEEN` to `clearOnboardingState()` so a second account on a shared device would still get the welcome. That missed the asymmetry: `syncOnboardingFromServer()` restores the `COMPLETED` flag from the server but there is **no server-side restore for `GREETING_SEEN`** — so every logout permanently reset it and the card returned on every subsequent login. `016043ab` (another session) cut the card rather than patch the persistence gap: the mount effect no longer sets `showGreeting`, so the overlay never renders.

**Current state is half-retired and worth knowing before touching it.** The constant, the reset entry, the beats' write in `finish()`, the two other write sites, and the overlay markup all still exist; only the one line that flipped `showGreeting` true is gone. If the card ever comes back, it needs a server-side restore, not a flag.

**2. The Expo pods blocker is dead, and the fix repeated in the predecessor handoff is wrong.** `EURA_ONBOARDING_HANDOFF.md` says all 22 Expo pods are missing and to run `npx expo prebuild --clean`. `0e4caf40` disproves both: the pods were installed the whole time as **path-based development pods** in `Pods/Local Podspecs`, compiling from `node_modules`, and `prebuild --clean` "never fixed this and never could." The real cause was an `AudioModule` Swift class-name collision between `frontend/modules/audio` and `expo-audio`. Onboarding audio should be audible now — a silent-beats report after that commit is a *new* bug.

**3. "The orb is missing from beats 2–5" was wrong.** It was on Beat 2 and Beat 5 from the start; 3 and 4 were the two without it.

**4. A single-run density measurement was reported as a result and was noise.** An early commit claimed the first-session block improved density, 5 over-cap turns to 4. A rerun of the identical prompt swung 4 → 9. Measured properly at 3 runs per condition: block ON 6.3 over-cap / median 26 words, OFF 7.0 / 28 — overlapping spreads, no measurable difference. Both conditions miss the 30-word cap on ~40% of turns, which is the known generation-side problem. **Never report a prompt-behavior delta from one run.**

---

## Things that will bite you

**The clip text and the prompt are one artifact.** `prompts/eura_coaching_system.py`'s `first_session` block quotes **both** clips verbatim, because the user heard two recordings and neither is in any transcript the model can see. Drift costs something different in each: an opener that drifts makes her re-ask a question they just answered; an intro that drifts makes her re-say the capability frame, which is what `#775.5` bans. `tests/test_taste_identity.py::test_the_recorded_clips_are_quoted_verbatim` compares against the render script's `LINES` and fails the build. **Re-record and prompt edit land in the same commit.**

**Quoting a line at the model is closer to offering it than forbidding it.** The first draft of the block quoted the opener and instructed "do not re-ask" — she re-asked it verbatim three times in nine turns. What worked was moving it onto the `✗ banned / → replacement` shape `phrase_suppression` already uses, and banning the specific rewordings she actually produced.

**Two always-on prompt sections fight the first-session block.** `messy_user_resilience` tells her to ask a smaller, more concrete question when answers are one word — right for an engaged user, wrong for one who has declined twice. Branch C lost to it until the block named that guidance and overrode it for that case explicitly.

**Verify branch currency with a fetch.** `git rev-list --count HEAD..main` reads the *stale local ref* and will report 0 while you are 9 behind. Use `git fetch origin main -q && git rev-list --count HEAD..origin/main`. This thread hit it once at 9 behind with four upstream commits in the same file.

**Beat 2 is knowingly over its ~8s budget (9.26s) and the pick now decides the ≤45s criterion.** Everything outside intro + opener is ~30s, so the pair must land under ~15s. Shipped pair is 13.0s → ~43.0s. The longest takes of both would have been 15.1s and missed. **Re-measure the pair, not each clip alone.**

**Unpicked takes never enter the repo.** Render to the scratchpad, publish a page with embedded audio for whoever picks by ear, and commit only the chosen file.

---

## Verification

CI has been down repo-wide for days (every job fails in ~2s, `steps: 0`). Run gates locally.

```bash
cd backend
FILES=$(grep -rln "eura_coaching_system\|mira_controller\|routes.hume\|eura_persona\|pre_render_bridge" tests/*.py | tr '\n' ' ')
.venv311/bin/python -m pytest $FILES -q -p no:randomly     # 2,259 pass at time of writing
.venv311/bin/python -m ruff format --check . && .venv311/bin/python -m services.sysmodel.generate --check

cd ../frontend && npx tsc --noEmit && npx prettier --check "src/**/*.{ts,tsx}"
```

Baselines: `ruff check` on `hume.py` has 8 pre-existing errors identical to main; eslint is **186 problems / 19 errors / 167 warnings** — do not chase either. Do not run the ~7,400-test full suite as a routine check.

**Prompt shape without a device:**
```bash
cd backend && .venv311/bin/python -c "
from prompts.eura_coaching_system import build_coaching_prompt
on  = build_coaching_prompt({'is_first_session': True,  'transcript': 'jeans and a hoodie'})
off = build_coaching_prompt({'is_first_session': False, 'transcript': 'jeans and a hoodie'})
print('present:', 'FIRST SESSION' in on, '| absent:', 'FIRST SESSION' not in off)"
```

**Behavioral.** Drive `get_system_prompt("chat", coaching_context={...})` → `PersonaClient("persona_response")` over a scripted first session. Note two traps: history is appended by the **caller** in `eura_persona.py`, not by `build_coaching_prompt`, so a harness that calls the builder alone feeds the model no history at all; and the onboarding chips reach the prompt via `style_preferences.aesthetic_references`, **not** `aesthetic_fingerprint`. Both cost a debug cycle here. Run at least one Branch B transcript past 8 turns — the re-ask failure mode only becomes reachable once Q1 falls out of the 5-exchange history window.

**Device.** Fresh install + brand-new account; a reused Apple/Google account returns `isNewUser: false` and correctly skips the beats. Confirm `[beats] eligible=true` on launch; `navParam=false` is expected.
