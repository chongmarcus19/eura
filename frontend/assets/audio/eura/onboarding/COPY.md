# Onboarding clip copy — SIGNED OFF (D2 closed, board #779)

Recording artifact. Wahab renders from this.

Voice: Hume Octave, `5add9038-28df-40a6-900c-2f736d008ab3` — the same voice as
live EVI. That is what makes the Beat 5 → Beat 6 seam invisible; do not render
these with a different voice config.

Render 3–5 takes per line and pick for energy. Filenames are snake_case. Register
each in `src/assets/euraAudio.ts` as it lands — a `require()` to a missing file is
a bundler error, so a clip cannot be referenced before it exists.

After picking, regenerate the clip's `ONBOARDING_TIMELINES` entry with
`cd backend && python -m scripts.clip_timeline <clip.mp3> --phrases "..."`. The
envelope and captions must come from the MP3 that actually ships: a replaced take
left with its predecessor's envelope pulses the orb against silence.

**RENDERED** (board #781; intro + opener re-rendered at #789; reaction re-picked
and Pinterest ask rewritten + entrance cue added at first-session-coaching #6-7;
Beat 5's readback removed the same round), registered in `src/assets/euraAudio.ts`.
Measured durations below.

A single user now hears Eura across a shorter flow: a 3.3s Precision Lock cue +
intro 10.0s + reaction 1.7s + location ask 1.1s + Pinterest ask 1.3s + opener 4.4s

- a 0.7s entrance cue on the handoff. No readback — Beat 5 was cut rather
  than rewritten.

**Time-to-first-live-exchange:** the ≤45s criterion predates the Beat 5 cut and
this round's picks — worth a real device timing pass
rather than computing it from clip durations alone, since the criterion also
counted StyleStep/Pinterest interaction time this doc never measured.

⚠️ **Beat 2 is over its ~8s budget again, knowingly.** The capability frame costs
about five and a half seconds and is not compressible by re-rolling. The selected
take keeps the delivery connected while adding a brighter, more enthusiastic
first impression, without manufacturing breathy pauses. It was trimmed under that
budget at #789 for a real
reason (nothing has happened yet and the user cannot act) and the frame was moved
back onto it at #799 for a different real reason (she should introduce herself and
what she does in one breath, not hand out a menu at the moment she should be
asking). Accepted with the number visible. If it has to come down, the frame gets
shorter — the take pool does not.

⚠️ **The pick now decides the criterion.** Everything outside these two clips is
~30s, so intro + opener has to land around 15s. The shipped pair is 14.4s. Longer
takes of both could miss. Re-measure the pair, not each
clip alone, after any re-record.

| #   | File                 | Beat            | Rendered |
| --- | -------------------- | --------------- | -------- |
| 1   | `intro.mp3`          | 2               | 10.0s    |
| 1   | `reaction.mp3`       | 3               | 1.7s     |
| 1   | `location_ask.mp3`   | 3.5             | 1.1s     |
| 1   | `pinterest_ask.mp3`  | 4               | 1.3s     |
| 1   | `session_opener.wav` | 6               | 4.4s     |
| 1   | `entrance.mp3`       | 6 (handoff cue) | 0.7s     |
| 1   | `precision_lock.mp3` | Before Beat 2   | 3.3s     |

Beat 5 (readback) removed — no file, no row.

`precision_lock.mp3` is the in-house **Warm Bloom** sound design selected for
the Precision Lock arrival: one continuous A-major expansion with an A5 reveal
at exactly 2.05s, aligned to the animation's lock frame. It contains no samples
or third-party audio. Reproduce it with
`frontend/scripts/generate-precision-lock-audio.js` and the ffmpeg command in
that file.

## Standing constraints

- **No capability tour** (#775.5). Eura never lists what she can do — she
  demonstrates by doing. If capabilities surface it is through UI affordance, not
  her explaining herself. Note this governs the intro clip _and_ any line added
  later.
  - **One scoped exception, deliberate: the Beat 2 intro.** She names what she does
    in the same breath as introducing herself, once. Added at #788 on the Beat 6
    opener and moved here at #799 — it reads as introduction next to her name, and
    as a menu next to a question. This is not a licence to relax the constraint
    anywhere else: the first-session coaching prompt
    (`prompts/eura_coaching_system.py`, `first_session` section) is explicitly told
    that the introduction was the only time capabilities are ever named and that it
    must never repeat or elaborate on it.
- **No "I'm an AI" disclosure.** Credibility comes from the first real answer in
  Beat 6, not from claims here.
- Warm syntax, competent framing. "I'm your stylist" — not "I help with fashion",
  not "I'm a style assistant".
- Natural, not AI-coded. If a line reads like a product describing itself, it's
  wrong.

## Beat 2 — intro

| File        | Line                                                                                                                                                               |
| ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `intro.mp3` | "Hey — I'm Eura, your stylist. I can help you put outfits together, find new pieces, or answer pretty much anything about style. Let me see what you're drawn to." |

The first impression. It needs to sound like a person showed up, not like an app
loaded — and since #799 it is also where she says what she does, in the same breath
as her name.

**10.0s** (smooth, enthusiastic-direction take with no post-render tempo adjustment). See the Beat 2 budget note above: this is knowingly over
the ~8s guideline, and the frame is what costs it.

**The coaching prompt quotes this line verbatim** as one of the two things the user
has already heard, so it never gets re-said in the live session. Re-record it and
the prompt changes in the same commit — a test enforces it.

## Beat 3 — reaction

| File           | Line                          |
| -------------- | ----------------------------- |
| `reaction.mp3` | "Okay, I can work with that." |

**One clip, not five** (#779). The five lane-specific reactions were dropped: with
up to 3 chips across 11 options, selections cross lanes constantly, so the
lane-matched version was firing its catch-all variant most of the time anyway.
One warm line that works regardless of selection is both truer and simpler.

Short, confident, moves forward. This clip is what makes Beat 3 feel like a
conversation instead of a form — it should not sound like an acknowledgement
receipt.

**1.7s (take 4 of four, trailing silence trimmed)** — picked at first-session-coaching #6/#7 from the
energy-direction re-render batch, replacing the original take.

## Beat 3.5 — location ask

| File               | Line                   |
| ------------------ | ---------------------- |
| `location_ask.mp3` | "Where are you based?" |

The settings city picker (`WeatherLocationRow`), moved into onboarding so weather
is available from session one rather than from whenever someone goes looking
through Profile. Same search-and-pick over the static city index, same server
write, no permission prompt anywhere — the search, debounce and save now live in
`src/hooks/useCityPicker.ts`, shared by both surfaces so they cannot drift.

**Numbered 3.5, deliberately.** Beats 4-6 are quoted by number in this file, in
`prompts/eura_coaching_system.py`, and across the board. Renumbering would have
made every one of those references silently wrong.

Placed after the aesthetic picker, not before: by then the user is already
choosing things about themselves, so a second choice reads as continuation
rather than as a form.

Kept as short as the Pinterest ask, for the same reason — the step itself carries
the why, so the line only has to name the thing.

**On-screen copy** (heading repeats the spoken line verbatim, so caption and
screen agree):

> **Where are you based?**
> Eura builds your outfits around your actual weather — what to layer, what
> fabrics work, what to leave at home. She never asks your device where you are,
> only what you pick here.

The body says what the answer CHANGES, not what it is used for. The settings row
can afford the abstract version ("Eura factors the weather into what she
suggests") because whoever is reading it went looking for a location setting.
Here nobody asked, so the sentence has to earn the question — layers and fabrics
are the outfit decisions weather actually moves, and naming them is the
difference between a reason and a rationale. Re-record the line and this heading
changes with it.

**1.1s (candidate A, `curious` direction, take 1 of nine, trailing silence
trimmed).** Signed off on listen. Seven candidate lines were rendered across two
rounds, then the chosen line got a nine-take tone pass across three directions.
All takes are kept in `_takes/location_ask/` (untracked).

| Candidate | Line                                                        | Takes       |
| --------- | ----------------------------------------------------------- | ----------- |
| **A** ✅  | "Where are you based?"                                      | 1.6s / 2.9s |
| B         | "Where am I styling you from? Weather changes what works."  | ~3.5s       |
| C         | "One more — where do you live? Weather does half the work." | ~3.5s       |
| D         | "What city are you in?"                                     | 1.3s / 1.4s |
| E         | "Where are you dressing for?"                               | 1.9s / 2.4s |
| F         | "Which city am I dressing you for?"                         | 1.8s / 2.0s |
| G         | "Where are you based? I'll dress you for your weather."     | 2.5s / 3.1s |

**The register that matters is what the question is ABOUT.** "Where are you?"
and C's "where do you live" point at a body or an address, which is why they
read as surveillance. "Based" (A) asks a life fact the way one professional asks
another. E and F go further and are grammatically about the OUTFIT, which cannot
read as tracking at all — but E's "dressing for" is also how you say "dressing
for a wedding", so some users would answer with an occasion. G is A plus the
reason spoken aloud, which the on-screen copy already carries.

**Tone pass** (`_takes/location_ask/tone/`). Three directions, three takes each,
rather than nine rolls of one:

- `base` — the direction `reaction.mp3` and `pinterest_ask.mp3` use. Matches the
  neighbours by construction.
- `bright` — `intro.mp3`'s direction. **Rejected on level, not performance:**
  these came back 5–9 dB hotter than every clip around them (mean −22 to −26 dB
  against the flow's −30 to −32 dB), which reads as her raising her voice for one
  line. Worth re-rendering at the neighbours' level if this delivery is ever
  wanted.
- `curious` ✅ — written for this line and kept as `LOCATION_ASK_DIRECTION` in
  `backend/scripts/pre_render_bridge_audio.py`. Four words and a question mark is
  not enough material for the house direction to shape; the undirected reads came
  back clipped or survey-flat. The two things that carry it are the rising lift
  and which word takes the weight — stress "you" and she sounds like she is
  checking a record, stress "based" and she sounds interested.

**A re-render without `LOCATION_ASK_DIRECTION` will not sound like the shipped
take.** `--only location_ask` picks it up automatically.

Skippable, like Pinterest. Everything past here is identical either way — she
coaches without weather, which is what she does today.

## Beat 4 — Pinterest ask

| File                | Line             |
| ------------------- | ---------------- |
| `pinterest_ask.mp3` | "Got Pinterest?" |

Cut further at first-session-coaching #6/#7 — the trailing "Connect it, helps me
get you faster" (itself a #779 rewrite of a stiffer original: "If you connect
Pinterest I can see what you're actually drawn to — not just what you say") was
dropped. The UI already carries the ask (a connect button on the same screen);
the line only needs to name the thing, not sell it.

**1.3s (take 1 of three)** — picked at first-session-coaching #7 from a fresh
render of the shortened line.

The location ask is its own beat now (3.5, below) and is NOT what #775.2 cut.
That was a GPS **permission prompt**; expo-location was removed outright in
audit F2 and nothing in the app asks the device where it is.

## Beat 5 — removed (first-session-coaching #6)

Used to be a personalized readback keyed off the Beat 3 chips (7 variants,
exhaustive over all 92 chip combinations, via `readbackClipKeyFor()` in
`src/utils/onboardingClips.ts`). Cut, not rewritten: none of the seven lines
landed on listen, and re-energizing the same copy didn't fix that the copy
itself was the problem. The call was to drop the beat entirely rather than
find replacement lines — it also removes the awkward "screen after the
screen" feeling between the readback and the live handoff.

Removed along with the copy: `src/utils/onboardingClips.ts` (the whole
module — chip→readback resolution had no other consumer), the `readbacks/`
clip directory, and `EURA_AUDIO.onboarding.readbackFor`. Beat 5 still exists
as a state in `useOnboardingBeats` — Hume still needs to pre-connect somewhere,
and the orb still needs a moment on screen while that happens — it just no
longer says anything of its own before the session opener.

If a personalized "I heard you" moment comes back later, it should be a new
decision (what she says, whether it's still voice), not an un-delete of this.

## Beat 6 — session opener

| File                 | Line                                                                                    |
| -------------------- | --------------------------------------------------------------------------------------- |
| `session_opener.wav` | "Let's get to know your style a little better. What do you usually throw on most days?" |

A short transition into **Q1 of the guided first-session flow**. Nothing else.

Three versions deep: #779 offered a three-way fork ("want to put an outfit
together, find something new, or just pick my brain?"), #788 replaced the fork with
a capability frame plus the question, and #799 moved the frame to the intro and left
this as the question alone. Each step removed something the user had to decide about
before they could answer.

"Let's get to know your style a little better" gives the question a reason to
arrive. Without it, the dedicated first-session stage opened directly on a
personal question and felt like an interview starting mid-sentence.

**4.4s** (EVI 4-mini take 1, with the final breath and excess tail removed using
a short fade; “most days” is intentionally unstressed). The coaching model picks up from the
user's answer: it is told never to re-ask this and never to repeat the capability
sentence from the intro. **Re-record this line and the prompt block changes in the
same commit** — it quotes this string verbatim, and a test fails the build if the
two drift.

This is the last pre-recorded line. Everything after it is live.

## Beat 6 → Live handoff — entrance cue

| File           | Type                                               |
| -------------- | -------------------------------------------------- |
| `entrance.mp3` | Sound design, not a voice line — no Octave render. |

Board #3 (first-session-coaching): plays as `OnboardingBeats` exits and the orb
settles into the live screen, closing the abrupt cut described in board #1
issue 3. Brief was explicit about what this is _not_ — no woosh, riser, or logo
stinger; that reads as brand/product arrival, and Eura is a person, not a
launch. What shipped is a soft, warm bell/chime, understated, meant to play
under the visual rather than announce itself — someone walking into a room.

**Source:** Freesound.org, "Soft-Notifications - Bell - HighDing" by LegitCheese
(https://freesound.org/people/LegitCheese/sounds/571512/), sound ID 571512.
**License: CC0 (public domain)** — no attribution required, commercial use
explicitly permitted. Downloaded from the public preview CDN
(`cdn.freesound.org/previews/571/571512_2226836-hq.mp3`); original was 0.696s,
44.1kHz. Re-encoded to match this directory's other clips (mono, 48kHz, 128kbps
mp3), with a 10ms fade-in, an 90ms fade-out on the tail, and −5dB gain to stay
understated rather than alert-like. Registered in `src/assets/euraAudio.ts` as
`EURA_AUDIO.onboarding.entrance`.

CD's call, not a locked-in pick: "Wahab will swap it if it does not land." If
replacing this file, keep the mono/48kHz/128kbps convention and record the new
source + license here.

## Deferred

Suggestion chips below the mic for cold users — "I have a date this week", "Rate
what I'm wearing", "Help me find something" (#775.4). Not in this flow.

## Chip vocabulary (D1, closed)

Unchanged: `minimalist`, `classic`, `streetwear`, `bohemian`, `preppy`, `edgy`,
`athleisure`, `smart-casual`, `workwear`, `tailored`, `print-led`. These land in
`style_dna.aesthetic_references`, which mart + coaching read — that's still
true post-Beat-5-removal. The only consumer that's gone is the readback
resolver, which existed purely to turn these chips into a clip key.

Candidate additions proposed at first-session-coaching #2/#5 (gorpcore,
coastal, tailored, plus a flag on previously-removed romantic/avant-garde) are
unaffected by the Beat 5 cut — that's a separate, still-open decision.
