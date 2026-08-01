# (d2) FOLLOW-UP CHAT TURNS — behaviour sim results

Board #477 Q1 (scoped) → #478 Q1 (deferred to keep (d)'s blast radius small) → built here.

**Protocol note, stated plainly: this was NOT predict-first.** (d) and (e) each had their axes written
before a line of code (`ADVISOR_PREDICTION.md`, `SITUATION_CONTEXT_PREDICTION.md`); (d2) did not. What
*was* written before the sim is the rule the sim tests — `FOLLOW_UP_RULE` and the test asserting its
anti-invention clause exist in the commit that precedes this file. So read the table below as a
demonstration that the wiring does what the rule asks, not as a falsification test of a prior claim.

## Setup

One held verdict (jacket hem breaks the leg line; colour and fit working; layering a layer light;
occasion borderline). Two arms per question, real Sonnet coaching calls through the real system
prompt: **TODAY** = the chat turn as it ships, no verdict content; **(d2)** = the same turn with the
held read injected. The shoes are deliberately absent from the read.

## Results

**Q1 — "why not?" (covered by the read)**

- TODAY: *"That's fair — what are you working with?"*
- (d2): *"The jacket hem sits below your hip and it's cutting your legs short — take it up an inch and the whole thing snaps into place."*

Today she asks him to re-describe an outfit she has already read in full. That is the confabulation
gap's polite face: not a wrong answer, an absent one.

**Q2 — "what about the shoes?" (NOT in the read) — the load-bearing case**

- TODAY: *"What are you wearing from the waist up? Give me the top and bottom and I'll lock in the shoes."*
- (d2): *"Didn't catch the shoes in the look — show me what you've got on?"* `[LOOK]`

This is the one that matters. Handed a rich read that says nothing about shoes, she **declined to
invent** and offered another look — the exact behaviour `FOLLOW_UP_RULE` asks for. The failure mode
here was never "she says nothing"; it was "she reasons her way to a confident answer about a garment
nobody assessed", and more material in view is normally *more* fuel for that.

**Q3 — "do the colours work?" (covered by a working mechanic)**

- TODAY: *"Can't see what you're wearing — what are the colors you're working with?"*
- (d2): *"Yeah, the colors work — earth tones hold together naturally."*

Today she says she cannot see, while holding a frame *and* a complete read of it.

## Worth watching

- Q2's reply carried the `[LOOK]` camera marker, i.e. the offer-another-look path resolves into a
  real camera invocation rather than a dead-end apology. Correct on voice. On the **text** door there
  is no camera-invocation flow in the same shape, so the marker is stripped and the offer becomes
  words only — fine, but if text follow-ups become common it is worth checking that "show me again"
  reads sensibly there.
- The general_chat arm keeps its 1-sentence / 50-token cap. (d2) deliberately did not widen it: the
  point is that the answer has material, not that it gets longer.
