# Contrast Run 001 — Findings & Proposed Spec Deltas

**Companion to** `eura_consensus_mining_and_representation_v0_spec.md`. This is a **results memo**, not a
spec rewrite. The proposed changes are written as Decision-Log entries (**D8–D11**) to fold back into the
spec body *after* review. Build from the spec body; treat this as "what the first real mine taught us."

**How to use this doc with Claude Desktop:** the section **"Open questions for review"** is the part to
paste. Each is framed as *question → where Claude Code lands → tradeoffs*. The rest is context.

---

## TL;DR — and a recommendation on sequencing

We ran the first real contrast mine (`g_bottom_01`: streetwear **shorts** vs **trousers**). The pipeline
worked end-to-end. It produced **three fired "drivers" — and all three are artifacts, not styling
insight.** Every *genuinely* interesting signal landed in the **near-miss** bucket: the conservative gate
correctly refused to over-claim on thin, confounded data.

**Recommendation: feed these results to Desktop now, before any rerun.** The three lessons below
(exclude the axis slot, visibility-gate slots, aesthetic-match the cells) are **methodological, not
statistical** — more data won't change them. A rerun's only job is converting near-misses to drivers, and
that is **gated on first fixing the query/aesthetic-matching design.** Re-mining before that fix just
collects more contaminated data. Correct order: **results → method critique → fix design → re-mine.**

---

## Run 001 — setup

| | shorts cell (`c001`) | trousers cell (`c002`) |
|---|---|---|
| query | `men streetwear shorts outfit` | `men streetwear trousers outfit` |
| pins discovered | 9 *(Pinterest throttled — sparse grid)* | 19 *(throttled)* |
| kept (single-subject, on-body, male) | 9/9 | 19/19 |
| support units after dedup | 9 | 19 |

Throttling capped yield well under the `limit=30` target — the shorts cell came in at the **bare floor**.

---

## Results

**Drivers fired (3) — all artifacts:**

| Driver | shorts | trousers | Why it is NOT real |
|---|---|---|---|
| `bottom/shorts` ↑ shorts | 9/9 `[0.70,1.0]` | 0/9 `[0,0.30]` | **Tautology** — it *is* the contrast axis. Comparing the axis slot to itself is circular. |
| `bottom/trousers` ↑ trousers | 0/9 `[0,0.30]` | 18/19 `[0.75,0.99]` | Same tautology, other direction. |
| `white_crew_sock` ↑ shorts | 9/9 `[0.70,1.0]` | 0/19 `[0,0.17]` | **Visibility confound** — trousers cover the ankle, so socks are *unobservable*, not absent. Hemline drives visibility, not a styling choice. |

**Near-miss (high point-delta, Wilson-overlapping → correctly suppressed) — the real conversation:**

| Slot/subtype | shorts | trousers | point Δ |
|---|---|---|---|
| `footwear/loafer` | 0/9 `[0,0.30]` | 7/19 `[0.19,0.59]` | 0.37 |
| `footwear/retro_sneaker` | 4/9 `[0.19,0.73]` | 1/19 `[0.01,0.25]` | 0.39 |
| `top/tee` | 7/9 `[0.45,0.94]` | 7/19 `[0.19,0.59]` | 0.41 |

---

## Interpretation

1. **The pipeline works.** discover → download → pHash → extract → dedup → Wilson-gate → report ran clean
   on real Pinterest noise. The §1.0 precondition and the gate behaved exactly as specified.
2. **The gate is honestly conservative.** It fired *only* on statistically airtight separations — which
   here happened to be the two tautologies and one visibility artifact. It suppressed every thin-but-
   plausible signal. That is the correct failure mode (refuse to fabricate), but it means **Run 001
   yielded zero real, publishable drivers.**
3. **Two of the three artifacts are fixable in code** (D8, D9 below). They are not data problems.
4. **The cells are not aesthetic-matched — this is the headline.** The shorts cell is **9/9 uniformly
   streetwear.** The trousers cell is **~13/19 tailored / old-money / minimalist** (wide pleated trousers,
   knit polos, loafers) and only **~6/19 actually streetwear** (cargo pants, baggy jeans, sneakers). So
   `bottom_type` is **confounded with aesthetic.** The `loafer ↔ trousers` near-miss is really "*old-money*
   looks wear loafers," not "trousers wear loafers." The query `men streetwear trousers outfit` leaked
   non-streetwear in. **A loose query cannot hold aesthetic constant** — and an isolated axis is the whole
   premise of contrast mining (§1.2).
5. **Don't throw out the baby:** `shorts → white crew socks, 9/9` is a *legitimate marginal frequency*
   (a single-cell distribution fact, §2.2). It is only the *contrast attribution* of it that's bogus. The
   marginal fact is mineable and useful; the driver framing mislabels it.

---

## Proposed Decision-Log additions (D8–D11) — to pressure-test, then fold into the spec

- **D8 — Exclude the contrast-axis slot from driver-ID.** Comparing `bottom/*` across a `bottom_type`
  axis is circular by construction and manufactures guaranteed "drivers." Driver-ID must skip the slot
  named by `contrast_axis`. *(Anti-tautology. Small, clearly-correct change to `attribute_drivers`.)*
- **D9 — Visibility-gating: a slot is comparable only where observable in BOTH cells.** "Occluded"
  (socks behind trousers; footwear cropped out of frame) ≠ "absent." Set a per-slot observability flag at
  extraction; a slot's denominator = units where that slot is *observable*, not all units. Without this,
  garment *length/framing* masquerades as a styling driver. *(Fixes the white-sock artifact at the
  measurement layer, not by special-casing socks.)*
- **D10 — Cells must hold aesthetic constant (queries don't).** A contrast cell pair may differ on the
  axis and *only* the axis. Loose queries contaminate. Candidate mechanisms in "Open questions" Q1.
  *(This is the most important fix — it's what makes the near-misses interpretable.)*
- **D11 — Yield/throttle target.** Aim for **≥~20 clean units/cell** (so near-misses can resolve), and
  handle Pinterest throttling (paced scrolls / multiple sessions / cooldown). Run 001's shorts cell at 9
  is below the threshold where any near-miss *can* separate. *(Operational, not methodological.)*

---

## Open questions for review  *(← paste this section to Desktop)*

**Q1 — How do we hold aesthetic constant across a contrast pair?**
- *Options:* (a) tighter, more literal queries; (b) tag `aesthetic` in Stage A extraction (controlled
  vocab) and require the two cells be *matched* on it, comparing only within-aesthetic; (c) drop
  off-aesthetic images at the keep-gate by hand.
- *Where Claude Code lands:* **(b).** Queries are leaky (Run 001 proves it), and hand-dropping (c) injects
  my subjective aesthetic read into the sample — a bias the whole pipeline exists to avoid. Tagging at
  extraction makes aesthetic an explicit, auditable variable we can stratify on.
- *Tradeoffs:* needs a reliable `aesthetic` controlled vocab and inter-rater consistency; shrinks usable
  n per mine (you can only compare within a matched aesthetic); adds an extraction field.

**Q2 — How do we represent "occluded" vs "absent" (D9)?**
- *Options:* (a) per-slot `observable: true/false` flag at extraction, denominator per slot; (b) keep
  image-level n and accept the dilution; (c) drop images where a key slot is occluded.
- *Where Claude Code lands:* **(a).** It's the honest model — missing-because-hidden is missing data, and
  a per-slot denominator is the statistically correct fix. (c) throws away valid axis observations.
- *Tradeoffs:* per-slot n now diverges from image n (more bookkeeping in the report); extractor must judge
  observability, which is itself occasionally ambiguous (e.g. partial crops).

**Q3 — Is the v0 gate (≥6/cell + non-overlapping Wilson + Δ≥0.4) too strict for *discovery*?**
- *Context:* it fired 0 real drivers on Run 001. That's correct for *publishing facts*, but it gives no
  forward signal about *where to dig*.
- *Where Claude Code lands:* **keep the strict gate for published/shippable facts, but add a separate
  "candidate signal" tier** (the near-miss log) that drives *further mining* and is **never shipped to
  users.** Two tiers: `confirmed` (gate-passing) vs `candidate` (point-delta worth more data).
- *Tradeoffs:* two tiers to track; real risk someone treats a `candidate` as a fact — needs a hard
  code/representation boundary so candidates can't leak into the consensus channel (§2.4).

**Q4 — Sequencing: feed results now, or rerun first?**
- *Where Claude Code lands:* **feed now.** D8–D10 are methodological; a rerun can't validate or refute
  them and would reproduce the aesthetic confound. Fix the design (esp. D10), *then* spend a mine.
- *Tradeoffs:* feeding now means reviewing on a single thin run (n=9/19) — but the conclusions don't rest
  on the counts, they rest on *what kind* of signal showed up.

---

## Appendix — raw run output
```
===== g_bottom_01 (axis = bottom_type) =====
  cell 'shorts':   9 obs  -> 9 support units after dedup
  cell 'trousers': 19 obs -> 19 support units after dedup

  DRIVERS FIRED: 3
    • accessory/white_crew_sock -> bottom_type (higher in 'shorts')
        shorts   9/9  wilson=[0.701, 1.0]      trousers 0/19  wilson=[0.0, 0.168]
    • bottom/shorts            -> bottom_type (higher in 'shorts')
        shorts   9/9  wilson=[0.701, 1.0]      trousers 0/9   wilson=[0.0, 0.299]
    • bottom/trousers          -> bottom_type (higher in 'trousers')
        shorts   0/9  wilson=[0.0, 0.299]      trousers 18/19 wilson=[0.754, 0.991]

  NEAR-MISS:
    • footwear/loafer:        shorts 0/9 [0,0.299]   | trousers 7/19 [0.191,0.59]   Δ=0.37
    • footwear/retro_sneaker: shorts 4/9 [0.189,0.733]| trousers 1/19 [0.009,0.246] Δ=0.39
    • top/tee:                shorts 7/9 [0.453,0.937]| trousers 7/19 [0.191,0.59]   Δ=0.41
```
*Images stay gitignored; 28 extractions are on disk under `stage_a/runs/contrast/<cell>/to_extract/`.*

---

## Appendix B — Per-image audit (Run 001)

> **Why this is here:** the aesthetic-confound claim (§Interpretation #4) rests on Claude Code's visual
> read of 28 images Desktop cannot see. This table makes that read **auditable** — Desktop can re-judge
> the `aesthetic` column from the garment descriptions and decide whether the confound claim holds. Row
> key = on-disk image-hash (filename); full pin id is in each `to_extract/<pin>.json`.

### `c001` — shorts cell (9 units) — *uniformly streetwear; white crew socks visible in all 9*

| img | top | bottom | footwear | socks visible | aesthetic (CC read) |
|---|---|---|---|---|---|
| 9538f679 | washed tee, charcoal | denim shorts, charcoal | low sneaker, white | ✅ white crew | streetwear |
| d392599f | graphic tee, cream | denim shorts, lt blue | retro sneaker (Samba), green | ✅ white crew | streetwear |
| 80078cc6 | graphic tee, sage | denim shorts, lt blue | low sneaker, navy | ✅ white crew | streetwear |
| 463fa390 | graphic tee, white | baggy denim shorts, black | retro sneaker (Jordan), white | ✅ white crew | streetwear |
| 7ec8c3cf | tee, white | camo shorts, green | clog, taupe | ✅ white crew | streetwear (casual) |
| 2d572c3d | sweatshirt, white | workwear shorts, black | high-top sneaker (Converse), black | ✅ white crew | streetwear |
| ba30f32c | graphic tee, red | denim shorts, lt blue | retro sneaker (Samba), white | ✅ white crew | streetwear |
| c8798746 | tee, white | athletic shorts, grey | retro sneaker (Jordan hi), grey | ✅ white crew | streetwear (athletic) |
| edeaf252 | camp shirt, black | baggy denim shorts, dk blue | chunky sneaker, white | ✅ white crew | streetwear |

### `c002` — trousers cell (19 units) — *mixed aesthetic; no crew socks visible in any (ankle covered)*

| img | top | bottom | footwear | socks visible | aesthetic (CC read) |
|---|---|---|---|---|---|
| fe423ce4 | knit polo, cream | wide trousers, olive | loafer, brown | ❌ (covered) | **old money** |
| ef44de06 | tee, navy | wide trousers, beige | leather boot, black | ❌ | **tailored/minimalist** |
| d8369996 | button shirt, navy | pleated trousers, cream | loafer, brown | ❌ | **old money** |
| 3daa83c4 | button shirt, white | wide trousers, black | sandal, brown | ❌ | **old money** |
| 61cbd774 | tee, black | pinstripe trousers, charcoal | loafer, black | ❌ | **tailored/minimalist** |
| 97db8e92 | sweatshirt, navy | wide trousers, cream | loafer, black | ❌ | smart-street |
| 9959c742 | tee, black | wide trousers, camel | loafer, black | ❌ | **tailored/minimalist** |
| d73db912 | tee, white | baggy jeans, indigo | leather boot (Timb), wheat | ❌ | streetwear |
| c4b60619 | sweatshirt, grey | cargo pants, olive | low sneaker, black | ❌ | streetwear |
| 7a814b21 | hoodie + plaid overshirt | cargo pants, black | high-top sneaker (Jordan), black | ❌ | streetwear |
| 4198b6f0 | camp shirt over tank, cream | wide trousers, black | retro sneaker (Samba), white | ❌ | smart-street |
| fb2f4017 | shirt+tie + denim jacket | very wide trousers, black | leather boot, black | ❌ | high-fashion street |
| f0679b30 | graphic tee, black | cargo pants, black | low sneaker (Vans), black | ❌ | streetwear |
| f92b2341 | tee, black | pinstripe trousers, navy | loafer, brown | ❌ | smart-street |
| add1b2f9 | cardigan over tee, grey | sweatpants, grey | low sneaker, white | ❌ | streetwear (casual) |
| 0769e417 | knit polo, white | wide trousers, taupe | *(cropped out)* | ❌ | **old money** |
| 36e63c68 | camp shirt over tank, black | wide trousers, cream linen | low sneaker, white | ❌ | smart-street |
| 07ebbf45 | button shirt + knit, navy | wide trousers, grey | loafer, black | ❌ | **old money** |
| 49b1dac2 | graphic tee over LS, olive | cargo pants, olive | low sneaker, white | ❌ | streetwear |

**Aesthetic tally (`c002`):** clearly streetwear **6** (d73db912, c4b60619, 7a814b21, f0679b30, add1b2f9,
49b1dac2) · smart-street (borderline) **4** · **not streetwear — old-money / tailored / high-fashion 9**
(bold rows). So at most **~10/19 streetwear-adjacent, ~9/19 not** — vs the shorts cell at **9/9 streetwear.**
That asymmetry is the confound: `bottom_type` and `aesthetic` move together, so the `loafer ↔ trousers`
and `retro-sneaker ↔ shorts` near-misses can't be cleanly attributed to hemline alone.

> **Note on the loafer signal:** 6 of the 7 trouser-loafer pairings (fe423ce4, d8369996, 61cbd774,
> 9959c742, f92b2341, 07ebbf45) are in **not-streetwear / smart-street** looks. So "trousers → loafers" is
> very plausibly "**tailored looks → loafers**" — the cleanest illustration of why D10 (aesthetic-matched
> cells) is the load-bearing fix.
