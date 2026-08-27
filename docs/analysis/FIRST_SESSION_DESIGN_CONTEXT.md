# First Session Design — Context for Discussion

Written 2026-08-27 as a self-contained brief. Everything needed to discuss the design
is here; no repo access required. Findings from live experiments are marked as such
and separated from opinion.

---

## 1. What the product is

**Eura** is a voice-first, taste-first AI style coach for iOS. The user taps a button
to talk to her. She looks through the camera only when explicitly invited ("Eura, look
at this" / "rate me") — never passively.

Key product decisions that constrain any design here:

- **Taste-first, not closet-first.** There is no user-facing closet, no uploads, no
  inventory the user manages. Eura keeps an internal wardrobe model she never surfaces.
  Every competitor in this space is failing because users won't populate a closet.
- **The fashion knowledge layer is the center of gravity.** Stylist-level judgment about
  proportion, colour, occasion, layering, brand positioning — structured as conditional
  decision trees, not prose. This is what is supposed to make her visibly better than
  ChatGPT from session one.
- **Demonstrate taste, don't claim it.** Every output should pass "would a real stylist
  say this?"
- **Positioning:** relationship at the door, discovery inside.
- Men-first launch, under validation.

**Stack facts that matter:** the coaching LLM is Claude Sonnet 4.6. Voice transport is
Hume EVI (it handles STT/TTS/VAD). Intent classification is a separate gpt-4o-mini call
that runs *before* the coaching call. Typical voice turn latency today is ~3.5s: ~800ms
intent classification, ~2,700ms coaching call.

---

## 2. What happens before the user ever speaks

A new user goes through scripted onboarding "beats" with pre-recorded Eura audio, then
lands in a live session. Canonical copy lives in a signed-off artifact,
`frontend/assets/audio/eura/onboarding/COPY.md`. By the time they say their first word to
the live model they have already heard:

| beat | clip | line | length |
|---|---|---|---|
| before 2 | `precision_lock.mp3` | sound design, no voice — the arrival | 3.3s |
| **2** | `intro.mp3` | *"Hey — I'm Eura, your stylist. I can help you put outfits together, find new pieces, or answer pretty much anything about style. Let me see what you're drawn to."* | 10.0s |
| **3** | `reaction.mp3` | *"Okay, I can work with that."* (after they tap style chips) | 1.7s |
| **4** | `pinterest_ask.mp3` | *"Got Pinterest?"* | 1.3s |
| 5 | — | silent. Hume pre-connects while the orb sits on screen. A personalised readback used to live here and was cut. | — |
| **6** | `session_opener.wav` | *"Let's get to know your style a little better. What do you usually throw on most days?"* | 4.4s |
| 6 → live | `entrance.mp3` | soft chime on the handoff, no voice | 0.7s |

Between beats 3 and 4 they also pick a gender, tap up to 3 style chips from an
11-option vocabulary, and connect or skip Pinterest.

Then the live session begins, and **the first thing the live model sees is the user's
answer to the Beat 6 question.** This matters a lot: the conversation is already in
progress, she has already introduced herself, and she has already asked her first
question — none of which the live model has any transcript of.

### Two constraints from COPY.md that bind this design

1. **"No capability tour" is a signed-off standing constraint, not incidental prompt
   text.** In full: *"Eura never lists what she can do — she demonstrates by doing. If
   capabilities surface it is through UI affordance, not her explaining herself."* There
   is exactly one deliberate exception — the Beat 2 intro, where she names what she does
   in the same breath as her name. The documented reasoning is that it *"reads as
   introduction next to her name, and as a menu next to a question"*; it was originally
   on the Beat 6 opener and moved to the intro for that reason. The coaching prompt is
   then explicitly told the introduction was the only time capabilities are ever named.
   The "educational" goal in §7 therefore argues against a decision already made twice,
   with a written rationale. That does not make it wrong — but it should be argued
   against knowingly.

2. **A test pins the verbatim quotes.** The block quotes both recordings exactly, and
   COPY.md states: *"Re-record it and the prompt changes in the same commit — a test
   enforces it."* Any redesign that deletes those quotes from the block fails the build.
   (Run 2 in §5 did exactly that, which means the "positive rewrite" was never shippable
   as tested. It lost on the measurements regardless, so the conclusion stands — but the
   option space is narrower than that experiment implies.)

---

## 3. How "first session" is currently implemented

### The flag

A `is_first_session` boolean resolves once per session and is cached for its duration.
The logic: if the user has a stored taste identity → returning user. Otherwise count
their distilled sessions; zero means first session. It errs toward "returning" on any
error, because falsely putting a returning user through a guided first-session flow
reads as Eura having forgotten them.

**This flag works.** It resolves correctly and is re-read on every turn.

### The prompt block

The coaching system prompt is assembled from a large set of sections. Some are always
on ("core"), some are gated on context. When `is_first_session` is true, a ~7,500-character
`FIRST SESSION` block is inserted.

The block currently does roughly this:

- Quotes both recordings verbatim and declares them **spent** — she must not greet, must
  not re-introduce herself, must never list her capabilities again ("repeating it makes
  you a product describing itself"), and must never re-ask what they usually wear.
- Branches on what kind of user replied:
  - **Named a task** ("wedding next month") → drop all questions, serve them, get to
    something they can look at in 2–3 turns.
  - **Was vague** ("jeans and a hoodie") → run two remaining questions. Q1 was the
    recording. **Q2:** "Anyone whose style you'd steal?" **Q3:** "Got anything coming up
    where you want to look good?" Each turn: a short expert take on what they just said,
    then the next question. The take is stated to be "the whole point."
  - **Gave almost nothing** → stop asking, start giving.
- Explicitly overrides the general prompt's advice about asking smaller, more concrete
  questions when an answer is sparse — says that advice is wrong here.
- Counts non-answers; two sparse replies in a row and she stops asking for the session.
- Handles sideways cases (I don't know, off-topic, garbled).
- Says how to close: warm, short, she ends it herself.

### Prompt scale (important for everything below)

| | chars |
|---|---|
| Full coaching prompt, returning user | ~92,000 |
| Full coaching prompt, first session | ~99,900 |
| The FIRST SESSION block itself | ~7,500 |

The block is **~8% of the prompt**, sitting at roughly 73% of the way in, with ~20,000
characters of always-on instruction rendered after it.

---

## 4. The reported problem

> "When I talk to Eura in the first session it honestly just feels like a regular session."

A real production transcript from a brand-new user, first session, flag confirmed on:

| turn | user | Eura |
|---|---|---|
| 1 | "I just wear a shirt and shorts." | "That's a solid base. Nothing wrong with simple. What's the occasion, or are you just looking to mix it up?" |
| 2 | "That's just usually what I wear." | "Nothing wrong with that. Want to keep the formula and just sharpen it a little, or are you curious what else…" |
| 3 | "I don't know, it's my first time using this app." | "Welcome. Think of me as a friend who actually knows clothes." |
| 4 | "So what can you do?" | "Help you figure out what to wear. Outfits, quick checks before you leave, shopping if you need something…" |

Turn 1 is the block's own textbook "vague" case, which should have produced Q2. It didn't.
Turn 4 is a flat violation of the capability-listing ban.

---

## 5. Experimental findings (live model, not speculation)

Three experiments were run against the real Claude Sonnet 4.6 through the real prompt
assembly, 8 samples per cell, temperature 1.0. Two user turns were replayed from the
production transcript: the vague one ("I just wear a shirt and shorts") and the direct
one ("So what can you do?").

### Run 1 — Is the block losing on position?

Hypothesis: the block sits at 73% depth with 20k chars of always-on instruction after
it, and the prompt file's own doctrine is "insertion order is recency."

| condition | block position | asks Q2/Q3 (vague turn) |
|---|---|---|
| absent (flag off) | — | 0/8 |
| present (as shipped) | 73% | 0/8 |
| last | 89% | 0/8 |

**Hypothesis rejected.** Position changes nothing.

**But run 1 proved the block does reach the model.** Reciting the recorded intro
("friend who went to fashion school" / "you show me what you're wearing") happened 5/8
with the flag off and **0/8** with the block present. It successfully suppresses what it
forbids. It just never produces what it asks for.

### Run 2 — Is it the verbatim prohibitions backfiring?

Hypothesis: the block quotes the exact strings it bans, and the model reproduces them —
a "don't think of an elephant" effect. The block was rewritten with every quoted banned
string deleted and every rule restated as the move to make instead. Same instructions,
no new content.

| condition | re-asks the spent Q1 | asks Q2/Q3 |
|---|---|---|
| present (as shipped) | 5/8 | 0/8 |
| positive rewrite | **8/8** | 1/8 |

**Hypothesis rejected.** The positive rewrite was worse.

### Run 3 — Is it dilution?

Hypothesis: 7,500 characters cannot override 92,000. Same block text, everything else
stripped down to three lines of identity.

| condition | prompt size | asks Q2/Q3 | asks a narrowing question instead | lists capabilities |
|---|---|---|---|---|
| full (as shipped) | 99,879 chars | **0/8** | 8/8 | 5/8 |
| minimal | 3,612 chars | **7/8** | 0/8 | **0/8** |

**Hypothesis confirmed.** A complete inversion with byte-identical block text.

In the minimal condition she produces exactly the shape the block specifies:

> *"Shirt and shorts is a solid base — the whole game is just which shirt, which shorts.
> Anyone whose style you'd steal?"*

The full prompt never once produced that in 8 samples. Instead, every time:

> *"That's a solid base to work from. What kind of shirts — graphic tees, plain,
> button-downs?"*

That narrowing question is the general prompt's guidance — *when an answer is sparse, ask
something smaller and more concrete* — which the block explicitly says does not apply
here. The general guidance wins on volume.

**Caveat on the numbers:** the "re-asks Q1" detector is a regex and cannot distinguish
"What do you usually wear?" (a genuine re-ask) from "you mentioned what you usually
wear, so…" (a legitimate reference). The 8/8 in the minimal condition overstates the
real rate.

### What this establishes

1. The flag works. The block renders. The model reads it.
2. Rewriting the block's content is a dead end — tried twice, both failed.
3. The binding constraint is **prompt mass**, not wording or ordering.

---

## 6. A second finding that changes the case for the current design

The three-question flow exists to fill the taste ledger for session two. **It appears not
to be load-bearing for that.**

In a separate production session where the user said essentially nothing — the entire
transcript was "Yo" and "Yo hello" — the distillation pipeline still produced:

```
Extracted taste signals: ['color_preferences', 'dislikes_constraints', 'formality_range']
Taste identity extracted at session 1, confidence=0.40
```

Distillation runs on whatever was said, regardless of whether the survey questions fired.
So the first session is paying its largest cost — three interview questions stacked on top
of five onboarding beats and two recordings — for a benefit it would largely receive
anyway.

---

## 7. The goals this design is supposed to serve

Stated by the founder, in his words:

> She needs to drive the conversation a bit more and it has to truly feel like Eura is:
> - **welcoming**
> - **educational** (telling users how to use the app when it makes sense to mention a
>   small thing in the convo)
> - **show off** (Eura demonstrates her strengths. An aha moment.)

With a later refinement:

> The aha is maybe Eura returning images or commerce items in the interaction or shows
> fashion expertise. We don't want to necessarily force it. Maybe it will just be a nice
> interaction where Eura talks to the user and welcomes them, and Eura eventually ends
> the interaction.

### Tensions between these goals and what exists

- **Educational vs. the capability ban.** The block forbids naming what she does, in as
  many words, because doing so "makes you a product describing itself" — and per §2 this
  is a signed-off standing constraint with one deliberate exception already spent on the
  Beat 2 intro. The founder now wants her to teach app usage. These directly conflict
  unless the distinction is *narrating what she is doing* rather than *describing what
  she could do* — teaching attached to a thing she just did, rather than a menu.
- **Welcoming vs. no-greeting.** The block bans greeting because she has already said
  hello twice in recordings. A third warm opening risks reading as a chatbot. So warmth
  has to come from competence rather than from warm words.
- **Show off vs. don't force it.** There is currently no designated moment where she
  demonstrates. She is consistently decent instead of once remarkable.

---

## 8. Options on the table

**Option A — Route first sessions to a much smaller prompt.**
Largest effect (proven by run 3). Would also cut the ~2,700ms coaching latency
substantially. Cost: she loses the fashion knowledge layer and phrasing discipline in
the exact session meant to show them off. Cuts against the "show off" goal.

**Option B — Suppress only the competing guidance during first sessions.**
Keep the core sections (fashion knowledge, phrasing discipline, identity — which are also
the cached prompt prefix, so effectively free), and swap the conditional section list for
a first-session variant that omits whatever competes. Surgical, keeps everything wanted.
Requires identifying *which* sections do the drowning — currently unknown, and the
proposal is to find them by bisection with the same experimental harness rather than by
reading.

**Option C — Enforce the flow in the controller.**
Q2 becomes a directive appended on a specific turn rather than a request in the prompt.
Deterministic. Least "she decided to" of the three.

Current lean: **B**, with the bisection run first, because it is the only option that
does not trade away something explicitly wanted.

---

## 9. The actual design questions

These are the things worth arguing about, independent of implementation:

1. **Should the first session be a guided flow at all?** The survey's stated justification
   (taste collection) is weaker than it looks — see §6. But the guided version demonstrably
   produces better turns than the unguided one when it actually fires (§5, run 3). Is the
   value of the questions that they collect, or that they give her somewhere to go?

2. **What replaces "ask Q2, then Q3" as the organising principle?** One candidate: *whatever
   he says, your next line must contain something he could not have gotten from ChatGPT* —
   which reframes the questions as a way to keep moving toward that, rather than a checklist.

3. **How long should a first session run?** "Eventually ends" — five turns and she wraps, or
   she stays as long as he does and closes only when it is genuinely over? This determines
   whether teaching moments are rationed or spent freely.

4. **Where does "educational" actually fit** without reopening the failure the capability ban
   was written against? Proposal: each teachable thing attaches to a moment she just earned
   (camera invocation offered *after* a strong read, shopping *after* she names a gap he
   agrees with), never more than one per session, arriving late rather than early.

5. **Is a third onboarding layer justified at all?** The user has already sat through five
   beats and two recordings before saying a word. Is a structured first conversation the
   right thing to add on top, or is the right move to make the live session feel like a
   relief from structure?

---

## 10. Known unknowns

- Which specific prompt sections compete with the block. Not yet measured.
- Whether Option B can recover the minimal condition's behaviour, or only part of it.
- Whether the "aha" should be verbal expertise or visual/commerce output. Note that Mart
  drop builds have been measured at 40+ seconds, which constrains anything visual in the
  first minutes of a first session.
- Whether the founder's read ("feels like a regular session") is about the *questions* not
  firing, or about something else the experiments haven't isolated.
