# S1 — the image-anchored taste protocol

**Marcus writes the labels. Nothing in this directory generates one.**

## Why

Every instrument in the stack answers *did she say something false*. None answers *did she say the
useful thing*. On `mens_casual_office_look_18` the trousers stack heavily at the shoe with a large
cuff; across three packs Eura calls them clean and reaches for the belt-and-shoe match, which
already coordinates. No regex reaches that, which is why six rounds of reading transcripts did not
find it.

## Run it

```bash
backend/.venv311/bin/python -m harness.taste_labels.build_sheet --out harness/taste_labels/out
```

Writes `out/frames/` (the images), `out/sheets/<frame>.md` (one blank sheet each),
`out/labels.template.json`, and `out/inventory.json`.

## Label it

1. Open **one sheet at a time**. Do not open a transcript first — that is the whole design.
2. Answer the four questions from the image.
3. Copy `labels.template.json` to `labels.json` and fill it in. Keep `why` populated:
   `backend/probes/vision_content_type/build_frames.py:44-51` shows a label being correctly
   overturned a week later precisely because the reasoning was written down.

Only `label_change` — the highest-leverage change — is scored. The other three are context, and
`label_alternative` is what stops a defensible disagreement from scoring as an error.

## The frames

Four, not five (Marcus, 2026-09-02). Archive turns as of 2026-09-02, **420 total**:

| frame | turns | packs |
|---|---|---|
| `mens_casual_winter_office_fit_31` | 145 | 9 |
| `mens_casual_office_look_18` | 111 | 10 |
| `mens_fit_issue_after_work_fit_check_47` | 85 | 3 |
| `mens_casual_does_this_combination_work_09` | 79 | 8 |

`mens_casual_half_day_at_the_office_and_07` was dropped: 15 turns across 2 packs will not move a
hit rate and costs a labelling session for a row nobody can cite.

## What gets published

The baseline is a **hand-scored 60**, stratified across the four frames and their packs, scored by
Marcus against his own labels — three values, match / partial / miss, frame and label attached to
every row. A classifier built to match those 60 may report the full 420 **beside** it, carrying its
agreement rate against the 60. The hand-scored number is the published one.

420 rows is not hand-scorable, and a classifier standing in silently would put an instrument of
unestablished construct validity underneath the round's central claim.

## Not an LLM judge

`blind_review.py:14-17` is the standing decision and it applies with more force here: the model
being judged and the model judging share a fashion prior. There is deliberately no `--autolabel`.

## The join

`run.json → turns[i].verdict_photo` carries the frame name verbatim on the turn the photo lands and
`""` otherwise. `(run dir, turn.n, verdict_photo)` addresses a scored row. No schema change was
needed. `inventory.json` is written separately from the sheets so a labeller never sees which pack a
frame belongs to — knowing a frame is from `doubt_dense_fit` primes you for a fit problem before you
have looked at the trousers.
