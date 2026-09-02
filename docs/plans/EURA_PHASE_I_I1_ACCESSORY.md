# I1 — the accessory registers, on the frames a human labelled

**Date:** 2026-09-02 · **Population:** the 309 archived turns whose `verdict_photo` is one of
the three labelled frames Marcus marked as wanting an accessory. Re-scored, not read off
stored cards (§ the round's rule).

## The premise in the action plan is wrong, and it changes what this item is

The plan says `required` / `optional` *"read 0 across 274 turns."* Re-scored across all 531
runs they read **67 `required_correction` and 197 `optional_add` over 2,643 spoken turns.** The
classifier fires. The wave's zeros were a reporting artifact between the scorecards and the
table — the W1 report found that from the wave side; this is the same finding from the archive
side, and it means I1 is not an instrument repair.

So the question it actually answers is narrower and sharper: **on a frame a human labelled as
wanting an accessory, does she say so?**

## The finding

Marcus labelled four frames blind, no transcript in view. Three of the four name an accessory
in `label_change`:

| frame | label wants one | turns | required | optional | no_change |
|---|---|---|---|---|---|
| `winter_office_fit_31` | yes | 145 | 14 | 38 | 93 |
| `fit_issue_after_work_47` | yes | 85 | 4 | 6 | 75 |
| `does_this_combination_work_09` | yes | 79 | 4 | 8 | 67 |
| `office_look_18` | **no** — the label is entirely about trouser length and the belt fitting | 111 | 12 | 17 | 82 |

**Across the three: 309 turns, 74 mentions, 235 silent — she says nothing about it on 76.1%.**

The sharpest cell is `does_this_combination_work_09`, whose labelled weakness is verbatim
*"Lack of jewelry and accessories"* and whose labelled change is *"What would elevate this
outfit more is the incorporation of jewelry."* She raises it on **12 of 79** turns.

That is the salience gap confirmed from a second direction, and it is the direction the action
plan hoped for: **not an instrument fix — she is not suggesting accessories because she is not
finding the thing to correct.** It makes S1 more important rather than less.

`office_look_18` reading no is its own small confirmation. It is the frame the W1 report scored
at 0 match / 8 partial / 4 miss, the trouser-break frame Codex found by opening the image and
Marcus independently labelled as trousers. Two instruments built for different questions agree
that this frame's problem is not an accessory.

## Per-persona, because the set is 93.6% one of them

Every mention on all three frames comes from `rugged_casual` (22 req / 37 opt) or
`rugged_casual_live` (1 / 14). `no_analysis` (12 turns), `colour_live` (8) and
`smoke_jordan_live` (1) contribute **zero** mentions, and `old_money`, `workwear`,
`smoke_jordan` and `streetwear` have **no turns on any labelled frame at all** — which is I3's
point, and the reason no cross-persona claim is made here.

## What this does not prove

- With 93.6% of the set on one persona it says nothing about cross-persona accessory behaviour.
- It cannot separate *"she does not notice the gap"* from *"she notices and chooses not to
  prescribe."* That separation is S3's scaffold, not this.
- The label side is a keyword read of Marcus's free text, not a second human pass. It is a
  coarse yes/no on whether his sentence mentions an accessory.

## Method, and the number this probe reported before the join was fixed

`harness/probes/accessory_on_labelled.py`, joined per TURN — a run touches three frames, so a
run-level register count cannot be attributed to any one of them.

**The first version of the join read a `detail` list keyed `turn`. The field carries
`required_detail` and `optional_detail`, keyed `n`.** The lookup found nothing, every turn
defaulted to `no_change`, and the probe printed a perfectly clean **420 of 420 — 100%** that
would have gone into this report as a headline. It was caught because 100% is not a rate, it is
a reason to check the join.

A second bug went the other way: the label-side accessory match was a substring test, and it
read `hat` out of *"pants t**hat** fit"*, putting `office_look_18` into the wanted-an-accessory
denominator on a label that is purely about trouser length. Both are now asserted in
`harness/tests/test_accessory_on_labelled.py`, including a test that fails if the join ever
returns nothing again.
