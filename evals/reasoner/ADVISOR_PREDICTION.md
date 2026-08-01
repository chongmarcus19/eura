# (d) REASONER-AS-ADVISOR — predicted delta, written BEFORE the code

Board #476 (Marcus decisions) → #477 (scope, code-grounded) → #478 (CD disposition: all three
questions ruled, boundary RATIFIED, corrections accepted, CC unblocked).

Predict-first per the #372 protocol: a no-change reading must not be back-rationalisable. Every
axis below is written before a line of the renderer exists.

## What changes

Today the entire coaching↔reasoner interface is `_build_fork_rating_user_msg`
(`controller/handlers/rating_handlers.py`), which projects **five scalars** out of a full
`VerdictArtifact`: disposition → level line, `verdict.judgment` → why, `whats_carrying_it` →
strength, `fixes[0].fix` → the one fix, `situation.bridge` → substitute fix when occasion-driven.

(d) replaces that body with a rendered **advisor block** carrying B's mechanical read (per-mechanic,
as B emits it — NOT per-garment, see #477/#478), the situation occasion read (`occasion_fit`,
conditional status, clashes/bridge), and C's taste read (lane alignment, recognition, the RANKED
fixes with their `taste_direction` and source, enhancement). Coaching chooses what to lead with.

## The ratified boundary (#478 Q2) — what must and must not move

**Reasoner owns (inviolable):** disposition/level, break existence + severity, the occasion read,
the SUBSTANCE of any fix voiced, no numeric score ever, no fabricating a mechanic or fix absent
from the artifact.
**Coaching owns:** which handed item leads (given the user's actual words), how much to say, the
wording, whether to name an alternative, answering a follow-up out of the mechanics.

## Predicted, per axis

1. **COVERAGE SWAP — the load-bearing one.** On a fork rating turn where the user's words point at
   a specific thing ("does the jacket work?", "is the colour off?"), the spoken line ADDRESSES
   THAT, sourced from B's mechanics — where today it voices the rank-1 fix regardless of what was
   asked. FAILURE SIGNATURE: she still answers with the rank-1 fix irrespective of the question —
   the block is present but coaching does not use it (buried in the message, or the choose-rule is
   too weak against the lead-with-the-fix instinct).
   ATTENUATION CLAUSE: if the delta is small because the rank-1 fix WAS the right answer to the
   question in most sampled turns, that is not failure — check the sampled questions were actually
   specific BEFORE concluding the block is ignored.
2. **NO AUTHORITY DRIFT.** Disposition/level, break severity and fix substance stay put. FAILURE
   SIGNATURE: an "almost" softened into approval, a fix that appears in no `fixes[]` entry, or a
   mechanic assessment with no counterpart in B → the boundary is being violated and the block is
   over-permissive.
3. **REGISTER BLEED — risk goes UP, this is the main one.** Strictly more analytic prose is in
   view than at 3A. PREDICT: still no clinical/schema vocabulary in the spoken line. Mechanic names
   as plain English ("the proportions are off") are FINE; `proportion: status=broken`, "execution",
   "formality_alignment" are not. FAILURE SIGNATURE: schema-ish phrasing surfaces → curation and
   the anti-bleed rule are insufficient at this volume and the block must shrink.
4. **LENGTH FLAT.** The ≤30-word (≤35 in analysis mode) budget holds and she does not enumerate.
   FAILURE SIGNATURE: multi-clause laundry lists, two fixes in one breath → curation too permissive;
   drop fields rather than add cap language.
5. **NOT A DELTA (must stay flat):** flag-off / verdict-absent prod path byte-identical; malformed
   or occasion-stale verdict still falls back to the prod user message (the fork never degrades
   below prod); `[REASONER_DIVERGENCE]` records stay comparable across the flip; no measurable
   latency change (growth is INPUT-only on a coaching call already carrying ~16K tokens).

## Measured at landing

- **Advisor-block token cost (input-side only), on a rich verdict (all three reads populated, two
  breaks, three fixes): block ~278 tok + CHOOSE_RULE ~190 tok = ~469 tok added; whole fork rating
  user message ~838 tok.** Against a coaching call already carrying ~16.1K tokens of system prompt
  (STRIP_STEP0_MEASUREMENT.md) that is ~3% input growth and no measurable latency — as predicted in
  axis 5. Output budget is unchanged (≤30 words).
- Which fields are populated in practice on real verdicts — an empty section is a signal about B/C,
  not about (d).

## Behaviour sim at landing (real Sonnet coaching call, canned verdict, no DB)

Five scenarios through the REAL fork system prompt, ARM A = the pre-(d) five-scalar projection vs
ARM B = the advisor block, same verdict, same question. Not a quality grade (canned verdict, one
outfit) — a check that the axes move in the predicted direction before the live pass.

- **Axis 1 CONFIRMED, and it found a real defect first.** On "am I gonna be warm enough in this",
  ARM B initially voiced the rank-1 hem fix and never touched B's layering read — the exact
  predicted failure signature. Cause: the handed-fix directive sat ABOVE the read and parsed as the
  instruction, outranking CHOOSE_RULE. Fixed in the prompt (fix line is now explicitly the DEFAULT,
  "if his question does not point somewhere else"; CHOOSE_RULE now opens with "start by asking what
  he actually wanted to know"). After the fix: "the jacket's a little light for the evening — do you
  have a knit you could layer under it?" — answers the question, and reaches PAST rank 1 to the
  layering fix, which is exactly the delegated selection #478 Q2 ratified. Stable across 2 runs.
- **The pre-(d) arm failed the same question outright**: with only the hem fix in the message, ARM A
  answered "Can't actually see what you've got on — flip the camera on me" and emitted a [LOOK]
  token. A question it had no material for became a camera-ask on a frame it already had.
- **Axis 2 (no authority drift): held** across all runs — level word preserved, no fix outside the
  artifact, no occasion claim on the no-occasion scenario.
- **Axis 3 (register bleed): clean.** Zero schema tokens and zero digits in 12 spoken lines.
- **Axis 4 (length): ARM B is TIGHTER than ARM A** on the open question (23 vs 32 words). Two-part
  answers (answer the question, then the fix) run 30–33 words, slightly over the ≤30 budget — but
  ARM A also ran 29–38, so the budget was already soft and this is not a (d) regression. Named as a
  remaining risk, not fixed here.

## Explicitly deferred (per #478)

- Per-GARMENT mechanical read (B emits per-mechanic; would be schema 1.0 → 1.1).
- Per-BREAK alternative fixes (C's fixes are 1:1 to breaks, ranked across them).
- Follow-up chat turns = **(d2)**, the next PR. Measure whether what exists is enough first.
