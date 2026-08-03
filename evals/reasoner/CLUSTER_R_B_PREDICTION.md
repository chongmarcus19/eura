# Cluster R, Commit B — the strip. Prediction written BEFORE the code (#372)

Spec: board #377 §3 (bisect), #520 (ordered), #522 (Marcus's ruling on what steer means).
Commit A (PR #498) landed the emission. B removes the three sites that improvise a reason, now that
the real one exists.

## The contradiction this removes

On **every fork rating turn today**, the assembled prompt contains BOTH:

- `reasoning_moments`: *"Generate your own reason from the actual pieces in front of you."*
- `CHOOSE_RULE`: *"What you may NOT do: … say a fix, a fault or a strength that is not in the read
  above."*

One tells her to invent the why; the other forbids inventing anything. That is the confabulation
risk Cluster R exists to close, and it is live in production right now.

## The design decision, and why it is NOT an unconditional strip

`reasoning_moments` fires on three occasions: a **camera verdict**, a **pick between two things the
user offered**, and **pushback**. Only the first has a reasoner verdict behind it. On a text turn —
*"the rust sweater or the grey one?"* — there is no artifact, so inventing a reason is not
confabulation, it is the only thing she can do and it is correct.

So an unconditional strip would delete real behaviour on turns the emission does not cover. Instead:

**`reasoning_moments` and `disagreement_register` move from `_CORE_SECTIONS` to
`_CONDITIONAL_SECTIONS`, gated on the ABSENCE of a structured read this turn.**

- Reasoned turn → the advisor block supplies the real reason; both blocks are OMITTED. The
  contradiction disappears and the prompt gets shorter.
- Unreasoned turn → byte-identical to today.

This satisfies #370's constraint structurally rather than by sequencing discipline.

## Plumbing, and the one risky part

`_narrate_rating_coaching` builds the system prompt BEFORE it knows whether the fork message will be
used. The gate needs that answer first, so the fork-message computation moves ABOVE
`get_system_prompt` and sets `coaching_ctx["reasoned_read"]`.

`_build_fork_rating_user_msg` is a pure module-level function — no `self`, no state writes — so
moving the call is safe. `self._last_narration_used_fork` and the `[REASONER_DIVERGENCE]` logging
stay at the USE site, not the computation site. **This is the part most likely to break something**,
because `rating_handlers.py` is a CRITICAL file and the reorder touches the live voice path.

## What the coaching layer now consumes

- `mechanical_why` → the MECHANICAL READ section, as the causal line.
- `taste_why` → the TASTE READ section.
- `register` → an explicit stance line, glossed to English (never the raw enum), carrying Marcus's
  #522 ruling: `agree` on an off-lane outfit means acknowledge the departure and coach the execution,
  NEVER redirect him back to his lane.

## Predictions

**P1 — An unreasoned turn is byte-identical.** Same context minus a verdict → the assembled prompt
matches today exactly, both blocks present. *Killed by:* any diff on a no-verdict turn.

**P2 — A reasoned turn drops both blocks.** `reasoning_moments` and `disagreement_register` absent;
prompt strictly shorter. *Killed by:* either string surviving in a reasoned prompt.

**P3 — The real reason reaches the prompt.** `mechanical_why` and `taste_why` appear in the advisor
block when present. *Killed by:* a populated field that does not render.

**P4 — The reorder changes no behaviour.** Same fork message chosen, `_last_narration_used_fork` set
in exactly the same cases, divergence logging unchanged. *Killed by:* any test in the fork suite
flipping, or the flag being set on a turn it previously was not.

**P5 — No raw enum reaches the model.** `register` renders as English. *Killed by:* "steer"/"agree"
appearing as a bare token — the most quotable register bleed in the block, and `_taste_lines`
already documents this exact failure for `on_lane`.

**P6 — `_OPINION_HOLD_22` stops firing on reasoned turns.** Its mandate — *"state why your original
pick was stronger"* — is the third improvised reason. *Killed by:* it appearing alongside a
`taste_why`.

## What I expect to go wrong

The reorder (P4). It moves a computation across a call boundary in the file that has broken most
often this session, and the fork-vs-prod selection is the exact seam the Fable review found four
criticals in. If any fork test flips, I stop and re-derive rather than adjusting the test.

Second: P6's scope. `_OPINION_HOLD_22` fires on PUSHBACK turns, which are chat/follow-up turns
handled by different handlers than the rating path. The `reasoned_read` flag has to reach those
contexts too, and if it cannot be done cleanly I will land the rating-turn strip and report
`_OPINION_HOLD_22` as deferred rather than half-wire it.
