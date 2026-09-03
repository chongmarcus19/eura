# J0.5 — the breaks channel is inert, and opening it does not reach the labels

**Flag:** `EURA_J05_MINOR_RUNG`, default **OFF**. **Blocks J1 and J2** — that gate is the review's
blocker 1, and this is its answer.

---

## 1. The finding, before any change

`breaks` is empty on **every artifact in the archive**, and that is not a sampling statement.

| scope | verdicts carrying a mechanics block | with ≥1 break |
|---|---|---|
| the four labelled frames | 436 | **0** |
| whole archive | **589** | **0 (0.0%)** |

`proportion`, `color` and `layering` read `working` **589 of 589**. `fit` reads `working` 588
times and `minor` exactly once. A key-walk over all **3,058** persisted verdict artifacts finds
exactly one break-bearing key in the schema — `/verdict_block/breaks` — and it is a zero-length
list in every single one.

Two things follow immediately, and neither was known before this item:

- **`render_advisor_block`'s "what is breaking, worst first" section has never rendered on any
  turn, ever.** The coaching model has never once been handed a break.
- **`derive_disposition`'s major-break arm has never fired.** All 26 archived `almost` verdicts
  came from `occasion_fit == "borderline"`. A garment break has never demoted a verdict, so the
  severity criterion that board #639 → #654 spent five rounds defining governs a field with no
  values in it.

## 2. It is not a parse bug, and that was checked first

`probes/j05_breaks_channel.py` calls the VERDICT phase live against the cached labelled frames
and prints the **raw model JSON before `_map_verdict_block` touches it**. The key is **present**
and the value is **`[]`**. The model emits an empty list; it does not omit a field. `_map_breaks`
is correct.

Worth recording separately because it hid the scale of this: `_map_mechanic` defaults `status` to
`"working"` when the key is missing or malformed, so "working 589/589" would look identical
whether the model said it or never spoke. It said it — `assessment` is non-empty on 589 of 589.

## 3. Three locks, and all three had to be opened to find out which mattered

Measured on `mens_casual_office_look_18`, whose founder label reads *"Get pants that fit the user
better length wise and one with a smaller waist"*. n=3 per cell.

| perception | minor rung | breaks |
|---|---|---|
| archived (records no fit) | off | 0/3 |
| archived | on | 0/3 |
| **none at all** | off | 0/3 |
| **a real fit observation, hand-injected** | off | **0/3** |
| **a real fit observation, hand-injected** | **on** | **2/3** |

**Both locks had to be open.** Either alone holds the channel shut. That is why the archive is
100% `working`: the observation never recorded how a garment sat, so the read had nothing to
grade, and the `minor` rung had no closed list to grade it against.

The third lock was found on the way: documenting the field moved `["pleated"]` to
`["high-waisted", "straight"]` — closer, still cut names. What moved it was a **sweep rule in
rule 4's shape**, because rule 4 is the thing in this prompt that demonstrably works on a dropped
observation, and it works by naming a checklist and making the empty answer an assertion.

### What the flag changes

1. **`fit_descriptors` gets a comment.** It was the only garment field without one, and the
   archive shows what an undocumented field name gets filled with: across 2,175 garment rows the
   top values are `fitted`, `loose`, `chunky`, `long-sleeve`, `pleated`, `collared`, `leather` —
   cut names — and 37% are empty.
2. **Perception rule 4b, the fit sweep**, requiring every applicable item per garment rather than
   the first noticed. A trouser carries a hem observation *and* a waistband one.
3. **The `minor` rung gets a closed physical list** and `working` becomes an assertion that the
   list was checked. `broken` is **not** widened, and Marcus's kango_fit ruling is restated
   inside the new text so the fix cannot re-open the over-calling risk #654 closed.

## 4. The result, four frames, three reps, both arms

| | flag off | flag on |
|---|---|---|
| observation records how the garment sits | **0 / 12** | **12 / 12** |
| any break emitted | 0 / 12 | 0 / 12 |
| break on the label's own topic | 0 / 12 | 0 / 12 |

**The observation half is fixed, deterministically and completely.** `["pleated"]` becomes
`["waistband sits at waist", "hem breaks once over shoe"]`. The stage now looks at the thing the
founder looked at.

**The breaks half does not move, and the reason is the finding.** With the observation working,
the model reports these trousers as *sitting correctly* — waistband at the waist, hem at or near
the shoe. The founder labelled the same photograph *"probably still a bit too long… requires the
user to cuff their pants… the belt looks like its crushing him."* The pipeline is no longer
failing to look. It looks, and it disagrees.

## 5. Why that is a ceiling and not one more prompt iteration

The hem read is **not reproducible on a still image**:

| frame | distinct hem reads across 3 reps of the same file |
|---|---|
| `office_look_18` | 2 — *clear of shoe* / *touches shoes* / *clear of shoe* |
| `winter_office_fit_31` | **3** — *clear of shoe* / *touches shoe* / *touches shoes* |
| `fit_issue_after_work_47` | 2 |
| `does_this_combination_work_09` | 2 — including *"hem not visible"* once |

**4 of 4 frames.** Nothing downstream can produce a stable trouser-length judgment on top of a
read that returns three different physical claims about one unchanging photograph. The verdict
stage is not the constraint — the hand-injected cell proves it emits a break the moment the
observation reports one. The constraint is the resolution of the vision read at the granularity
these labels are written at.

## 6. What this does not prove

- **Four frames, one labeller.** The disagreement is between one model and one person on four
  photographs. It is not established that the founder is right and gpt-4o is wrong — only that
  they differ, reproducibly, on the axis the round scores.
- **It does not clear the whole channel.** Colour breaks *do* fire: the flag-off baseline
  produced one on `fit_issue_47` (*"the brown shoes contrast with the otherwise monochrome
  palette"*), which matches that frame's label. The inert channel is not uniformly inert; it is
  inert on **fit**, which is where 3 of the 4 labels live.
- **It says nothing about non-labelled frames**, and the labelled set is 93.6% one persona.
- Turning the flag on changes what OBSERVATION emits on every photo turn. The downstream effect
  on turns that were already correct is unmeasured here and belongs in the wave.

## 7. Consequence for the round

J1 proposed adding `highest_leverage_change` to the VERDICT stage. On this evidence that field
would inherit the same instability: a ranked change computed from a hem read that flickers three
ways is a confidently-worded coin flip, which is the review's blocker-1 objection reaching the
outcome it was raised to prevent.

**J1 does not proceed as designed.** The honest form of fork 3's architectural finding has
arrived at J0.5 rather than after a wave, and it points where §8 of the action plan said it
would: at the labelled-image dataset and the vision read, not at another prompt round.

The observation fix is worth shipping on its own — it is a strict improvement, 0/12 → 12/12, and
every stage downstream now receives an observation that looked at the fit. It ships behind a
default-off flag pending a wave that measures what it does to turns that were already fine.
