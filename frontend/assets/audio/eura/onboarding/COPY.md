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

A single user hears **22.0–23.6s** of Eura across the flow: intro 4.2s + reaction
2.0s + Pinterest ask 3.6s + one readback (3.7–5.4s) + opener 8.5s.

✅ **Every clip is now inside its beat's budget.** The intro was 10.3s against a
~8s budget — the only clip over — and the trim below took it to 4.2s. That 6.2s
saving more than paid for the longer Beat 6 opener (+3.0s), so time-to-first-live-
exchange lands around **42.7s against the ≤45s criterion** instead of missing it
by a second. Re-measure before assuming any future rewrite still fits.

| # | File | Beat | Rendered |
|---|---|---|---|
| 1 | `intro.mp3` | 2 | 4.2s |
| 1 | `reaction.mp3` | 3 | 2.0s |
| 1 | `pinterest_ask.mp3` | 4 | 3.6s |
| 7 | `readbacks/*.mp3` | 5 | 3.7–5.4s |
| 1 | `session_opener.mp3` | 6 | 8.5s |

## Standing constraints

- **No capability tour** (#775.5). Eura never lists what she can do — she
  demonstrates by doing. If capabilities surface it is through UI affordance, not
  her explaining herself. Note this governs the intro clip *and* any line added
  later.
  - **One scoped exception, added deliberately at #788: the Beat 6 opener.** It
    opens on a single capability sentence and spends it immediately on a question.
    This is not a licence to relax the constraint anywhere else — the first-session
    coaching prompt (`prompts/eura_coaching_system.py`, `first_session` section) is
    explicitly instructed that this sentence is the only place capabilities are
    ever named, and that it must never repeat or elaborate on it. If you change
    the opener, change that instruction with it.
- **No "I'm an AI" disclosure.** Credibility comes from the first real answer in
  Beat 6, not from claims here.
- Warm syntax, competent framing. "I'm your stylist" — not "I help with fashion",
  not "I'm a style assistant".
- Natural, not AI-coded. If a line reads like a product describing itself, it's
  wrong.

## Beat 2 — intro

| File | Line |
|---|---|
| `intro.mp3` | "Hey — I'm Eura, your stylist. Let me see what you're drawn to." |

The first impression. It needs to sound like a person showed up, not like an app
loaded.

**Trimmed at #789 and re-rendered: 10.3s → 4.2s.** The original ("Hey — I'm Eura.
I'm your stylist. Before we get into it, let me see what you're drawn to.") was
the only clip over its budget, and the one where length was least forgivable —
nothing has happened yet and the user cannot act. Losing "Before we get into it"
loses nothing: the next thing on screen already *is* the thing we're getting into.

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
| `session_opener.mp3` | "I can help you put outfits together, find new pieces, or answer pretty much anything about style. What do you usually throw on most days?" |

Rewritten at #788, superseding the #779 line ("So — want to put an outfit
together, find something new, or just pick my brain?").

**The old line offered a fork; Eura leads.** Handing a user three options is a
menu, and a menu is what every other app does. This version keeps the same three
surfaces — outfit building, commerce, the knowledge layer — but states them once,
as capability rather than as choice, and then spends the turn on a question the
user can actually answer without deciding anything: *what do you usually throw on
most days?*

That question is **Q1 of the guided first-session flow**, not small talk. The
coaching model picks up from the answer — it is instructed never to re-ask it and
never to repeat the capability sentence (see the `first_session` section in
`backend/prompts/eura_coaching_system.py`). The two are a matched pair: **if you
re-record this line, update that prompt block in the same commit**, because the
block quotes it verbatim as the thing the user has already heard.

8.5s, the longest clip in the flow, and deliberately so — it carries a frame and
a question. The Beat 2 trim pays for it.

This is the last pre-recorded line. Everything after it is live.

## Deferred

Suggestion chips below the mic for cold users — "I have a date this week", "Rate
what I'm wearing", "Help me find something" (#775.4). Not in this flow.

## Chip vocabulary (D1, closed)

Unchanged: `minimalist`, `classic`, `streetwear`, `bohemian`, `preppy`, `edgy`,
`athleisure`, `rugged`, `smart-casual`. These are what already land in
`style_dna.aesthetic_references` and what mart + coaching read, so nothing is
orphaned and the readback resolver needs no migration map.
