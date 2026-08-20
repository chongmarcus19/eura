# Onboarding clip copy — DRAFT, pending sign-off (decision D2)

Voice: Hume Octave, `5add9038-28df-40a6-900c-2f736d008ab3` — the same voice as
live EVI. That is what makes the Beat 5 → Beat 6 seam invisible; do not render
these with a different voice config.

Render 3–5 takes per line and pick for energy. Filenames are snake_case, matching
the `season_openers/` convention already in this tree. Register each in
`src/assets/euraAudio.ts` as it lands — a `require()` to a missing file is a
bundler error, so a clip cannot be referenced before it exists.

**15 clips total.** The beat machine runs without them (missing clip → 1.2s
dwell), so these are purely additive.

## Standing constraints

- **No capability tour** (board #775.5). Eura never lists what she can do. She
  demonstrates by doing. If capabilities surface at all it is through UI
  affordance, not her explaining herself.
- **No "I'm an AI" disclosure** in these clips. Credibility is established by the
  first real answer in Beat 6, not by claims here.
- Warm syntax, competent framing. "I'm your stylist" — not "I help with fashion",
  not "I'm a style assistant".

## Beat 2 — intro (1 clip)

| File | Line |
|---|---|
| `intro.mp3` | "Hey — I'm Eura. I'm your stylist. Before we get into it, let me see what you're drawn to." |

This is the first impression. It needs to sound like a person showed up, not like
an app loaded.

## Beat 3 — lane reactions (5 clips)

Fired on confirm, selected by `laneClusterFor()` in `src/utils/onboardingClips.ts`.

| File | Line |
|---|---|
| `reactions/clean.mp3` | "Okay, I like where this is going." |
| `reactions/rugged.mp3` | "Good taste — let's build on that." |
| `reactions/streetwear.mp3` | "Oh we're going there — let's go." |
| `reactions/classic.mp3` | "Clean classics — I can work with that all day." |
| `reactions/mixed.mp3` | "I like the range — gives me a lot to work with." |

**`mixed` is the PRIMARY, not the fallback** (board #775.1). Users pick up to 3
chips and they cross lanes, so `mixed` will be the most common cluster by some
distance. Record it as the most engaging of the five. The old "Interesting mix —
I'll figure you out" reads as a shrug; the replacement reads as appetite.

## Beat 4 — Pinterest ask (1 clip)

| File | Line |
|---|---|
| `pinterest_ask.mp3` | "If you connect Pinterest I can see what you're actually drawn to — not just what you say." |

No location ask. It was cut on review (board #775.2) — location permission ships
when weather coaching ships.

## Beat 5 — readbacks (7 clips)

Keyed by `readbackClipKeyFor()`. Keys are exhaustive: all 92 chip combinations
resolve into exactly these seven.

| File | Line |
|---|---|
| `readbacks/clean_minimal.mp3` | "So you're leaning clean and minimal — good eye. Let's put that to work." |
| `readbacks/clean_streetwear.mp3` | "Clean but streetwear — that's a range. I'll work with both." |
| `readbacks/classic_smart.mp3` | "Classic and smart casual — timeless taste. Let's sharpen it." |
| `readbacks/streetwear_relaxed.mp3` | "Streetwear with a relaxed edge — I can see it. Let's go." |
| `readbacks/rugged_street.mp3` | "Rugged with a street edge — that combination has teeth. I'm into it." |
| `readbacks/rugged_workwear.mp3` | "Rugged and workwear — you like things that feel real. I'm into it." |
| `readbacks/none.mp3` | "Alright, I'll figure you out as we go. Let's get into it." |

The readback is the aha moment — the proof she was listening, before the user has
said a word. A wrong readback here costs more than a vague one, which is why the
resolver prefers `none` over a confident bad match.

## Beat 6 — session opener (1 clip)

| File | Line |
|---|---|
| `session_opener.mp3` | "So what's on your mind — got something to wear to, or just want to get into it?" |

Revised on review (board #775.3). The earlier "What's the situation — got
something coming up?" assumed the user arrives with a task. Plenty don't, and the
old phrasing left them with nothing to say. "Or just want to get into it" gives
them permission to arrive empty-handed and lets Eura drive from there.

This is the last pre-recorded line. Everything after it is live.

## Deferred (not clips)

Suggestion chips below the mic for cold users — "I have a date this week", "Rate
what I'm wearing", "Help me find something". Tracked as follow-up (board #775.4),
not in this flow.
