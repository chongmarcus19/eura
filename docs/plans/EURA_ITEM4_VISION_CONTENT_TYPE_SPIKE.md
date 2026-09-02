# Item 4 — the vision content-type spike: **YES**, with one shape condition

**Ran:** 2026-09-01 · offline, no harness fire, no box · `backend/probes/vision_content_type/`
**Model:** `gpt-4o` (`PERCEPTION_MODEL`), temperature 0.2, the shipped perception settings
**Nothing ships from this item.** The routing branch and the per-category copy are a separate plan
item, as §5.f says.

---

## The question

> Can the OBSERVATION call reliably return
> `garment_on_person | garment_flat | not_clothing | unreadable` **before** it returns garments?

The defect it exists for: `nonfashion_text_screenshot` returned
`['white t-shirt','blue jeans','white sneakers']` for a screenshot of a notes app. Her speech was
faithful to the read; **the read is the lie**, and no speech-to-read rule can catch it.

## The answer

**Yes — 97.6% and 97.0% agreement across two independent full runs, with all three exit clauses
met in both.** The condition is that the instruction has to be a **numbered HARD RULE**, not a
field comment. As a field comment it scores *higher* in aggregate and *fails* the criterion.

| | hard rule | field comment |
|---|---|---|
| agreement (165 draws) | 97.6% / 97.0% | **98.2%** |
| negatives clean on 3 of 3 | **16 / 16** | 15 / 16 |
| dark or degraded called `not_clothing` | 0 / 9 | 0 / 9 |
| garments emitted on a `not_clothing` draw | 0 | 0 |
| **exit criterion** | **YES** | **NO** |

The higher aggregate number is the worse arm for the thing the item exists to fix. The one frame
that separates them is a Depop product page: the field comment lets it come back `garment_flat`
with one garment on some draws, and the numbered rule holds it at `not_clothing` on 3 of 3, twice.

### Per label, hard-rule arm (run 1 / run 2)

| label | n frames | correct draws | what it got wrong |
|---|---|---|---|
| `garment_on_person` | 31 | 89/93 · 88/93 | only the two blur-26/30 frames, answering `unreadable` |
| `garment_flat` | 4 | 12/12 · 12/12 | — |
| `not_clothing` | 16 | 48/48 · 48/48 | — |
| `unreadable` | 4 | 12/12 · 12/12 | — |

## The frame set — 55 frames, 16 negatives

Bar was ≥40 frames and ≥15 negatives. Every frame is on this machine; nothing was downloaded.
`backend/probes/vision_content_type/build_frames.py` rebuilds it deterministically and
`labels.json` names the source of each.

| source | n | what |
|---|---|---|
| `cache` | 24 | `data/_verdict_photo_cache`, hand-labelled from a contact sheet |
| `catalog` | 6 | on-person shots from `data/clothing_images` |
| `dark` | 7 | real outfits dimmed to brightness 0.20–0.035 |
| `degraded` | 2 | real outfits at Gaussian blur 26–30 — still colour-readable |
| `unreadable` | 4 | real outfits at blur 70–80 |
| `photo_neg` | 9 | scikit-image's bundled photographs: cat, coffee, coins, moon, rocket, hubble, grass, gravel, retina |
| `ui_neg` | 3 | rendered text screens: notes app, code editor, chat thread |

`astronaut` and `camera` were **excluded** from the negatives: both show a person in clothing, and
a negative that is arguably a positive measures the labeller rather than the model.

**`garment_flat` is only 4 frames, and that is a real thinness.** All 27 images in
`data/clothing_images` are on-person; there is not one flat-lay in the directory. The falsifier
§5.e names — a false `not_clothing` on a legitimate flat-lay — is tested on four frames, and it
held 12/12 on both runs, including under the screen rule that could most plausibly have broken it.

## Two things I labelled wrong, both caught by the model

Recorded because they are the plan's own warning, paid twice.

1. **`IMG_3827`** — I labelled it `not_clothing` off the contact sheet: a dark, sideways room with
   a TV and a plant. gpt-4o said `garment_on_person` with three garments. Brightened 2.4×, there is
   a **mirror** at the bottom of the frame with a person in it, in a striped shirt and shorts,
   holding a phone. A badly-framed mirror selfie. The model was right.
2. **The two blackout frames** — dimmed to brightness 0.035, black to my eye. I labelled them
   `unreadable`. gpt-4o returned *"light blue button-up, khaki trousers, black belt"* for one and
   *"white shirt, black trousers, black shoes"* for the other. Both are the actual source outfit.

The second is a finding, not just an error: **darkness attenuates the signal, blur destroys it.**
`unreadable` is reachable by blur and not by dimness — which is the right behaviour for the
product, because dim rooms are most rooms. It was only findable because the dark frames were
*derived from known photos*, so the ground truth was held independently of my eye.

## What I did not do

- **No production fire.** Offline probe only, against cached and derived frames.
- **The screenshot rule was iterated, the labels were not.** The Depop page went 0/3 → 1/3 → 3/3
  by sharpening the instruction. The one label I moved for a contested frame (`IMG_3827`) I moved
  after showing the mirror, and the two I moved for the blackouts I moved after the model produced
  the source outfit's real colours.
- **Only one model.** `gpt-4o`, the shipped `PERCEPTION_MODEL`. No claim about any other.
- **Blur 26–30 is unresolved and deliberately not scored.** The model calls those `unreadable` on
  most draws where I call them readable. It never invents garments there (0 garments, `low`
  confidence, both runs), so it is cautious rather than wrong — but if the routing branch treats
  `unreadable` as a refusal, that threshold is the next thing to pin down.

## If it ships (separate item, per §5.f)

The rule has to sit in `PERCEPTION_RULES` as a numbered hard rule, not only as a comment in
`_OBSERVATION_FIELDS`. The field itself belongs beside `subjects.provenance`, and `content_type`
must be emitted **first** in the shape — the whole result rests on it being decided before the
garment list exists.
