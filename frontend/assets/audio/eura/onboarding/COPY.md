# Onboarding clip copy — SIGNED OFF (D2 closed, board #779)

Recording artifact. Wahab renders from this.

Voice: Hume Octave, `5add9038-28df-40a6-900c-2f736d008ab3` — the same voice as
live EVI. That is what makes the Beat 5 → Beat 6 seam invisible; do not render
these with a different voice config.

Render 3–5 takes per line and pick for energy. Filenames are snake_case. Register
each in `src/assets/euraAudio.ts` as it lands — a `require()` to a missing file is
a bundler error, so a clip cannot be referenced before it exists.

**11 clips total — RENDERED** (board #781; intro + opener re-rendered at #789),
registered in `src/assets/euraAudio.ts`. Measured durations below.

A single user hears **22.3–24.0s** of Eura across the flow: intro 9.3s + reaction
2.0s + Pinterest ask 3.6s + one readback (3.7–5.4s) + opener 3.7s.

**Time-to-first-live-exchange lands around 43.0s against the ≤45s criterion.**
The weight moved rather than grew: #799 put the capability frame in the intro and
cut the opener down to its question, so Beat 2 went 4.2s → 9.3s and Beat 6 went
8.5s → 3.7s. Net across the two is roughly a wash against what preceded it.

⚠️ **Beat 2 is over its ~8s budget again, knowingly.** The capability frame costs
about five and a half seconds and is not compressible by re-rolling — 9.3s is the
line's length, not a slow take. It was trimmed under that budget at #789 for a real
reason (nothing has happened yet and the user cannot act) and the frame was moved
back onto it at #799 for a different real reason (she should introduce herself and
what she does in one breath, not hand out a menu at the moment she should be
asking). Accepted with the number visible. If it has to come down, the frame gets
shorter — the take pool does not.

⚠️ **The pick now decides the criterion.** Everything outside these two clips is
~30s, so intro + opener has to land under ~15s. The shipped pair is 13.0s. Longer
takes of both would have totalled 15.1s and missed. Re-measure the pair, not each
clip alone, after any re-record.

| # | File | Beat | Rendered |
|---|---|---|---|
| 1 | `intro.mp3` | 2 | 9.3s |
| 1 | `reaction.mp3` | 3 | 2.0s |
| 1 | `pinterest_ask.mp3` | 4 | 3.6s |
| 7 | `readbacks/*.mp3` | 5 | 3.7–5.4s |
| 1 | `session_opener.mp3` | 6 | 3.7s |

## Standing constraints

- **No capability tour** (#775.5). Eura never lists what she can do — she
  demonstrates by doing. If capabilities surface it is through UI affordance, not
  her explaining herself. Note this governs the intro clip *and* any line added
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

| File | Line |
|---|---|
| `intro.mp3` | "Hey — I'm Eura, your stylist. I can help you put outfits together, find new pieces, or answer pretty much anything about style. Let me see what you're drawn to." |

The first impression. It needs to sound like a person showed up, not like an app
loaded — and since #799 it is also where she says what she does, in the same breath
as her name.

**9.3s** (take 5 of five). See the Beat 2 budget note above: this is knowingly over
the ~8s guideline, and the frame is what costs it.

**The coaching prompt quotes this line verbatim** as one of the two things the user
has already heard, so it never gets re-said in the live session. Re-record it and
the prompt changes in the same commit — a test enforces it.

## Beat 3 — reaction

| File | Line |
|---|---|
| `reaction.mp3` | "Okay, I can work with that." |

**One clip, not five** (#779). The five lane-specific reactions were dropped: with
up to 3 chips across 9 options, selections cross lanes constantly, so the
lane-matched version was firing its catch-all variant most of the time anyway.
One warm line that works regardless of selection is both truer and simpler.

Short, confident, moves forward. This clip is what makes Beat 3 feel like a
conversation instead of a form — it should not sound like an acknowledgement
receipt.

## Beat 4 — Pinterest ask

| File | Line |
|---|---|
| `pinterest_ask.mp3` | "Got Pinterest? Connect it — helps me get you faster." |

Rewritten (#779); the previous line ("If you connect Pinterest I can see what
you're actually drawn to — not just what you say") was stiff.

No location ask — cut at #775.2. Location permission ships when weather coaching
ships.

## Beat 5 — readbacks

Keyed by `readbackClipKeyFor()` in `src/utils/onboardingClips.ts`. **Exhaustive,
not a sample:** all 92 chip combinations resolve into exactly these seven, so
there is no long tail to record later.

| File | Line |
|---|---|
| `readbacks/clean_minimal.mp3` | "So you're leaning clean and minimal — good eye. Let's put that to work." |
| `readbacks/clean_streetwear.mp3` | "Clean but streetwear — that's a range. I'll work with both." |
| `readbacks/classic_smart.mp3` | "Classic and smart casual — timeless taste. Let's sharpen it." |
| `readbacks/streetwear_relaxed.mp3` | "Streetwear with a relaxed edge — I can see it. Let's go." |
| `readbacks/rugged_street.mp3` | "Rugged with a street edge — that combination has teeth. I'm into it." |
| `readbacks/rugged_workwear.mp3` | "Rugged and workwear — you like things that feel real. I'm into it." |
| `readbacks/none.mp3` | "Alright, I'll figure you out as we go. Let's get into it." |

The readback is the aha moment — proof she was listening, before the user has said
a word. A wrong readback costs more than a vague one, which is why the resolver
prefers `none` over a confident bad match.

## Beat 6 — session opener

| File | Line |
|---|---|
| `session_opener.mp3` | "So — what do you usually throw on most days?" |

A transition word and **Q1 of the guided first-session flow**. Nothing else.

Three versions deep: #779 offered a three-way fork ("want to put an outfit
together, find something new, or just pick my brain?"), #788 replaced the fork with
a capability frame plus the question, and #799 moved the frame to the intro and left
this as the question alone. Each step removed something the user had to decide about
before they could answer.

The readback immediately before it already ends on a forward beat ("let's put that
to work"), so "So —" is the entire bridge this needs — without it the seam sounded
like two recordings spliced together.

**3.7s** (take 4 of five), down from 8.5s. The coaching model picks up from the
user's answer: it is told never to re-ask this and never to repeat the capability
sentence from the intro. **Re-record this line and the prompt block changes in the
same commit** — it quotes this string verbatim, and a test fails the build if the
two drift.

This is the last pre-recorded line. Everything after it is live.

## Deferred

Suggestion chips below the mic for cold users — "I have a date this week", "Rate
what I'm wearing", "Help me find something" (#775.4). Not in this flow.

## Chip vocabulary (D1, closed)

Unchanged: `minimalist`, `classic`, `streetwear`, `bohemian`, `preppy`, `edgy`,
`athleisure`, `rugged`, `smart-casual`. These are what already land in
`style_dna.aesthetic_references` and what mart + coaching read, so nothing is
orphaned and the readback resolver needs no migration map.
