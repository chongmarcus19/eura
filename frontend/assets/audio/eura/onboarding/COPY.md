# Onboarding clip copy — SIGNED OFF (D2 closed, board #779)

Recording artifact. Wahab renders from this.

Voice: Hume Octave, `5add9038-28df-40a6-900c-2f736d008ab3` — the same voice as
live EVI. That is what makes the Beat 5 → Beat 6 seam invisible; do not render
these with a different voice config.

Render 3–5 takes per line and pick for energy. Filenames are snake_case. Register
each in `src/assets/euraAudio.ts` as it lands — a `require()` to a missing file is
a bundler error, so a clip cannot be referenced before it exists.

**11 clips total — RENDERED** (board #781), 868 KB, registered in
`src/assets/euraAudio.ts`. Measured durations below.

A single user hears **26.0s** of Eura across the flow: intro 10.3s + reaction
2.0s + Pinterest ask 3.6s + one readback (3.7–5.4s) + opener 5.5s.

⚠️ **The intro is 10.3s against the spec's ~8s Beat 2 budget.** Every other clip
is inside its beat's budget. That overage plus the 5.5s opener puts time-to-first-
live-exchange at roughly 45.8s against the ≤45s success criterion — i.e. it misses
by about a second, entirely on this one line. Trimming the intro is the cheapest
fix; see "Beat 2" below.

| # | File | Beat | Rendered |
|---|---|---|---|
| 1 | `intro.mp3` | 2 | 10.3s |
| 1 | `reaction.mp3` | 3 | 2.0s |
| 1 | `pinterest_ask.mp3` | 4 | 3.6s |
| 7 | `readbacks/*.mp3` | 5 | 3.7–5.4s |
| 1 | `session_opener.mp3` | 6 | 5.5s |

## Standing constraints

- **No capability tour** (#775.5). Eura never lists what she can do — she
  demonstrates by doing. If capabilities surface it is through UI affordance, not
  her explaining herself. Note this governs the intro clip *and* any line added
  later.
- **No "I'm an AI" disclosure.** Credibility comes from the first real answer in
  Beat 6, not from claims here.
- Warm syntax, competent framing. "I'm your stylist" — not "I help with fashion",
  not "I'm a style assistant".
- Natural, not AI-coded. If a line reads like a product describing itself, it's
  wrong.

## Beat 2 — intro

| File | Line |
|---|---|
| `intro.mp3` | "Hey — I'm Eura. I'm your stylist. Before we get into it, let me see what you're drawn to." |

The first impression. It needs to sound like a person showed up, not like an app
loaded.

**Rendered at 10.3s against a ~8s budget** — the only clip over. It is also the
one clip where length is least forgivable: nothing has happened yet and the user
cannot act. If we want the ≤45s criterion, cut this line, e.g. "Hey — I'm Eura,
your stylist. Let me see what you're drawn to." Re-render and re-measure before
assuming a rewrite lands under budget.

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
| `session_opener.mp3` | "So — want to put an outfit together, find something new, or just pick my brain?" |

Final (#779), superseding both the original spec line and the #775 revision.

Three paths, each landing on a surface with real payoff: outfit building (returns
directions with images), commerce (returns product cards), and fashion questions
(demonstrates the knowledge layer). The original assumed the user arrives with a
task; this version gives an empty-handed user three concrete things to say.

This is the last pre-recorded line. Everything after it is live.

## Deferred

Suggestion chips below the mic for cold users — "I have a date this week", "Rate
what I'm wearing", "Help me find something" (#775.4). Not in this flow.

## Chip vocabulary (D1, closed)

Unchanged: `minimalist`, `classic`, `streetwear`, `bohemian`, `preppy`, `edgy`,
`athleisure`, `rugged`, `smart-casual`. These are what already land in
`style_dna.aesthetic_references` and what mart + coaching read, so nothing is
orphaned and the readback resolver needs no migration map.
