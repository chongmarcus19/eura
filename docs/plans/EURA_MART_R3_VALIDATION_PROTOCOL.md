# R3 validation protocol — how any Mart feed change is accepted

**Status:** protocol fixed 2026-07-31, *before* the measuring runs execute. Board #6 Problem 9.
**Applies to:** every acceptance criterion in the R3 Feed Evolution spec. Problems 3, 4, 5 and 15
are explicitly gated on it.

---

## Why this exists

Richard's weakest feed (wk7 — Old Navy, Abercrombie, Kohls, Walmart) and strongest feed (wk8 —
Taylor Stitch ×2, Quince ×2, Flint and Tinder, J Crew) were **consecutive pure drops with
byte-identical state**. Nothing changed between them except the SerpAPI pull. Dev's quality peak
(BEAMS JAPAN via END) also landed on a pure drop.

If run-to-run variance is the size of a real signal's effect, then every single-run acceptance
criterion in the spec is unreadable — a passing run and a failing run may differ only in which
search results came back that minute.

**This protocol does not assume that is true.** Three single-pass observations are thin evidence.
The protocol exists to test the claim and to fix, in advance, what would count as an answer.

---

## 0. Run conditions — read this before any multi-run work

### Pinning decay: `EURA_MART_DISABLE_SCORE_DECAY=1`

The mart score ledger fades at read time (`decay_score`, `mart.py`), so an unpinned run is a
function of the wall clock and two runs minutes apart differ by a hair. Set
**`EURA_MART_DISABLE_SCORE_DECAY=1`** in the environment the MCP servers run under, and **restart
both servers** — Python does not hot-reload and a long-lived MCP server holds stale config.

**`OFFLINE_DISABLE_DECAY` is NOT the variable, and citing it has been the standing instruction
since R3 began.** It is a *reasoner* constant — hardcoded `True` at `services/reasoner/config.py`,
consumed by `retriever.py` for heard-item confidence — it is not read from the environment, and it
never touches the mart ledger. Every pass that cited it ran with mart score decay live. The
consequence was small (harness runs take minutes; a full 11-drop arc accumulated ~0.0003 of fade)
but the instruction was wrong, and it is corrected here rather than in a board thread that rotates.

### What decay actually does, so nobody designs it twice

`score * 0.5 ** (days / 56.0)`, applied at read time, with faded magnitudes below
`SCORE_EPSILON = 0.25` dropped rather than asymptoting toward zero forever. A genuine 56-day
half-life on **wall-clock days**. A −6.0 suppression reads about −3.0 at eight weeks and falls under
the epsilon at roughly 25 weeks. It is live today and does not need building — see DESIGN_LOG E11.

### Compressed time — the gap this protocol does not currently close

The harness fires N drops in minutes. Production fires them a week apart. Decay is a function of
days, so **every persistence result this protocol has produced was measured with decay effectively
switched off by the clock, not by the mechanism.** Pinning the flag makes runs reproducible; it does
not make them realistic, and the two are different problems.

Worked example, Marcus's arc: he pivots at wk4, wk10 is 42 days later, `0.5 ** (42/56) ≈ 0.60`, so a
−5.0 suppression reads about −3.0 by wk10. Still a demote, still far above the epsilon — so a
"suppression held" finding is expected to survive, but "held at −5.0 across four pure drops" is not
what a real user experiences.

Closing it needs an injectable clock threaded through a drop. The seam is **half** present today:
`decay_score(entry, *, now=None)` and `Mart.score_for(kind, key, *, now=None)` already accept one,
but `Mart.mart_scores()` — the method the gate and the rerank actually read — takes no `now` and
calls the default, and the write side stamps through `_utc_now_iso()` with no seam at all. So the
read primitive is injectable and the path that uses it is not.

**Until that exists, no claim of signal persistence is validated for production — only for the
harness.** State it that way in any result that spans more than one drop.

---

## 1. The measurement design

### Frozen snapshots, never week replay

The intuitive design — "run persona P to week 3, five times" — **does not hold state constant**.
Gestures are scripted by feed *position* (`_ref_for_action` → `card_index`), so on each replay they
land on whatever item occupies that slot in *that* run's feed. Five "week 3" runs end in five
different ledgers. The result would be SerpAPI variance **+** gesture-landing variance **+** state
divergence, with the sum attributed to SerpAPI.

Instead: build each arm's state **once**, `Mart.snapshot()` it, then `Mart.load_state()` and fire
N pure drops from that identical seed. The only thing varying across reps is the live search.

Verified: `snapshot()` → JSON → `load_state()` round-trips `toward` / `away` / `disliked` / `turn`
/ `feed` exactly, at ~22 KB per seed. Harness: `backend/scripts/mart_variance_probe.py`.

### Arms

| Arm | Seed | Reps | Purpose |
|---|---|---|---|
| `variance` | Richard, fixed state | 5 | run-to-run spread with **no** signal change |
| `comparator_lo` | Dev, **empty ledger** | 5 | pre-signal baseline, **with its own spread** |
| `comparator_hi` | the *same* seed + Dev's verbatim wk4 string | 5 | post-signal, with its own spread |

> The comparator seed must carry **no prior signal**. The first run built it with
> `DEFAULT_SCRIPT`, which had already applied the same pivot the `hi` arm then re-applied —
> turning a signal-vs-no-signal contrast into "pivot weight 1 → 2". Verify the `lo` seed's
> ledger is empty before firing reps; the probe prints it.

**15 live runs, not 10.** The Dev comparator is a *delta*, so both ends need a spread. Sourcing
wk3/wk4 from the original Phase 1 single-pass run would validate a variance claim against exactly
the kind of single-run observation whose reliability is in question.

`comparator_hi` is derived from the `comparator_lo` snapshot with `regen_now=False`, so the
feedback lands in the **ledger only**. Regenerating at seed time would bake one search result into
the seed and every rep would inherit that single pull — the confound in miniature.

> **Richard is an inline profile, not a roster persona.** The roster is marcus / dev / theo / cole
> / ava. This is why his Phase 1 run left no `mart_sim_richard_*.jsonl` and why his reports are
> indistinguishable among 33 `feed_report_blend_inline_*.html` files. His profile was recovered
> from `evals/shopify_sweep/sweep_10persona.py::INLINE["richard"]`. See Problem 18 — the reporting
> gap destroyed the evidence needed to re-derive this baseline.

---

## 2. The metrics

### Whole-feed proxies, not delta-scoped ones

`lane_alignment` and `tag_coverage` measure only the items that are **new** this week. That is
right for a convergence read and wrong for a variance study: they move with how *much* churned as
well as how good it is, so a week with 2 new items and a week with 9 are not comparable readings.

The three P9 proxies describe **what the feed is**, independent of what changed
(`mart_sim.feed_quality_proxies`):

| Metric | Definition |
|---|---|
| `onlane_brand_share` | share of standalone items whose graph taste_directions intersect the user's established **style** direction |
| `graph_brand_share` | share of standalone items whose brand resolves in the curated graph at all (vs open-web / keyword-only) |
| `tier_share_<tier>` | source-tier mix, one scalar per tier, via `domains.classify_source` — the same authoritative tier the sourcing stage acts on (CD #240) |

Shares are over **standalone items only**. Looks rotate deterministically on taste (P1-A) and would
damp the exact wobble being measured.

`onlane_brand_share` is `None`, never `0.0`, when no style direction has been expressed. A colour
term ("earth tones") is not a style direction (CD #223). Reporting `0.0` there would read as a
catastrophically off-lane feed on week 1 of every run and would drag any averaged criterion with it.

**`nonstyle_toward` carries terms that DO steer the feed — this is by design, not a miss (R3 Pass G).**
The lane gauges resolve through `mart_sim._style_terms`, which keeps only terms that resolve to a graph
taste tag, because these metrics measure alignment to a **graph lane** and a lane you cannot name in the
tag vocabulary is a lane you cannot score against. Since Pass G, `need_generator` uses a *different*
and deliberately wider rule: a term that resolves to nothing at all (`tailored`, `refined`) now counts as
a style signal and reaches the generation prompt. So a Pass G-era drop can report
`nonstyle_toward: ["tailored", "refined"]` on a feed those same two terms shaped. **Do not read that as a
resolution failure and do not "fix" `_style_terms` to match** — the two definitions answer different
questions, and collapsing them would either re-admit colour terms to the lane gauge (breaking CD #223)
or re-silence unresolved positives in generation (re-opening R3 Problem 3).

### Dispersion: SD, not range

`average_logs` reports `mean` / `sd` / `n` / `min` / `max` / `values` per metric per week.

**Range is not used as the statistic.** It grows with N and is set by whichever single run was most
extreme, so it is not comparable between a 3-run and a 5-run arm. `sd` is the **sample** standard
deviation (n−1); the population form would understate dispersion at N=5, which is the direction
that flatters a variance claim. With n < 2, `sd` is `None` — never `0.0`, which would read as
"perfectly stable" in the case we know least about.

Raw `values` are retained so effect sizes and the MDE can be recomputed without re-reading logs.

---

## 3. The decision rule — fixed before the runs

1. Report **mean ± SD** per proxy per arm.
2. Express the Dev wk3→wk4 delta as an **effect size against pooled SD**:
   `pooled_sd = sqrt(((n_lo−1)·sd_lo² + (n_hi−1)·sd_hi²) / (n_lo + n_hi − 2))`
3. Compare `|delta|` against the **minimum detectable effect**.

### Minimum detectable effect at N=5

Two independent arms of n=5 → df = 8. Two-sided α = .05, power = .80:

```
MDE = (t_.975,8 + t_.80,8) · pooled_sd · sqrt(2/n)
    = (2.306 + 0.889) · pooled_sd · sqrt(2/5)
    = 2.02 · pooled_sd
```

**At N=5 this design can only detect an effect roughly twice the run-to-run noise** (Cohen's
d ≈ 2.0). That number is the actual deliverable of Problem 9. Without it, every downstream pass
inherits an acceptance criterion nobody can evaluate.

### Reading the outcome

| Result | Conclusion |
|---|---|
| `\|delta\| ≥ MDE` | signal effect clears the noise floor. **Single-run criteria may stand.** |
| `\|delta\| < MDE` | **underpowered — not "no effect".** Report as inconclusive at N=5 and state the N required. Never report a null here as evidence that variance dominates. |
| variance SD small **and** delta large | the variance hypothesis is **disproved**. Per board rule 2: say so on the board and stop. Do not adapt the fix. |

The SD estimate itself is uncertain at n=5 — its 95% CI spans roughly 0.6× to 2.9× the point
estimate. Any "variance is dominant" conclusion drawn from these 15 runs carries that uncertainty
and must be stated with it.

---

## 3b. Results — 15 live runs, 2026-07-31

### Run-to-run spread on byte-identical state (`variance` arm, Richard, n=5)

| Metric | mean | SD | values |
|---|---|---|---|
| `graph_brand_share` | 0.7952 | **0.1611** | 1.0, 0.857, 0.714, 0.833, 0.571 |
| `feed_coherence` | 0.8075 | **0.0208** | 0.829, 0.813, 0.822, 0.777, 0.798 |
| `change_rate` | 1.9714 | 0.0639 | — |
| source-tier mix | — | stable | `ok` dominant, `curated_resale` in 4/5 |

**The answer is metric-dependent, not a flat yes.**

- `graph_brand_share` swings **43 points** on identical state. Any acceptance criterion on brand
  provenance is unreadable at N=5. This vindicates the original observation: Richard's wk7
  (Old Navy / Abercrombie / Kohls / Walmart) vs wk8 (Taylor Stitch / Quince / Flint and Tinder)
  *is* a `graph_brand_share` swing.
- `feed_coherence` (SD 0.021) and `change_rate` (SD 0.064) are stable enough to gate on.
- **The source-tier gate is stable.** Old Navy, Kohls and Walmart all classify into an allowed
  tier, so the quality collapse is invisible to the tier gate and visible only to graph brand
  share. That is a Pass B/C finding, not a Pass A one.

### Signal effect — ❌ **INVALIDATED, DO NOT CITE. Re-run pending.**

> **The first comparator run measured the wrong experiment. Its numbers are struck.**
>
> Caught on board #8 by CD, then confirmed and found to be worse. Three faults:
>
> 1. **Wrong string.** The arm applied `"less streetwear, more old-money"`, which is
>    `DEFAULT_SCRIPT[0]` — the generic pivot script's *week-1* string — not Dev's wk4 feedback
>    (`"more Japanese streetwear influence, less athletic brands"`). It was labelled "the wk4
>    typed feedback" without verification.
> 2. **Wrong direction.** That string applied to a streetwear persona is a *contradicting*
>    pivot — the Marcus pattern, which visibly failed. Dev wk4 *reinforced* his lane, which is
>    the whole reason it was the known-good comparator. A contradicting pivot showing no effect
>    is a far weaker claim, and may be the expected result.
> 3. **Not a signal-vs-no-signal contrast at all.** Because the wk3 build also used
>    `DEFAULT_SCRIPT`, the *lo* seed already carried that pivot
>    (`toward {'old-money': 1}`, `away {'streetwear': 1}`). The *hi* arm applied the same string
>    a second time (`old-money: 2`, `streetwear: 2`). The measured contrast was "pivot weight
>    1 → 2", which alone explains `graph_brand_share delta = +0.0000`.
>
> Struck figures, retained only so they are not re-derived and mistaken for evidence:
> `graph_brand_share` +0.0000 · `onlane_brand_share` −0.1143 · `feed_coherence` −0.0577.
> The MDE *method* stands; the effect estimates do not.

**Corrected design (Marcus's call, board #9): clean base, no prior signals.** Dev's persona at
an empty ledger → 5 pure drops (`lo`), then the same seed plus Dev's verbatim wk4 string → 5
pure drops (`hi`). An unambiguous signal-vs-no-signal contrast that borrows no historical
script. It is not literally "wk3 state" — reproducing that needs Dev's actual wk1–wk3 actions,
which are not recoverable from disk (see the evidence-base caveat below).

### Corrected signal effect — 10 live runs, 2026-07-31

| Arm | `graph_brand_share` | `onlane_brand_share` | `feed_coherence` |
|---|---|---|---|
| `comparator_lo` (empty ledger) | 1.0 ± 0.000 | **unmeasurable** | 0.7364 ± 0.0521 |
| `comparator_hi` (+ Dev wk4) | 0.9428 ± 0.0783 | **0.8857 ± 0.0639** | 0.6533 ± 0.0915 |

| Metric | delta | pooled SD | MDE @ n=5 | verdict | n needed |
|---|---|---|---|---|---|
| `graph_brand_share` | −0.0572 | 0.0554 | 0.1119 | below MDE | ~15/arm |
| `feed_coherence` | −0.0831 | 0.0745 | 0.1504 | below MDE | ~13/arm |

**Three findings, and the third is a design flaw in this arm — not a result.**

1. **Required N is ~13–15 per arm, not ~32.** The corrected arms are far tighter than the struck
   ones, so the spec's criteria are more affordable than the invalidated run implied. Still not
   payable at N=5.
2. **Both contrastable proxies move slightly *down*** and neither clears the MDE. `lo` sits at a
   `graph_brand_share` **ceiling of 1.0** — Dev's base persona with no signals already produces
   an all-graph-brand feed — so there is no headroom for a signal to improve it, only room to
   fall off. An SD of 0.000 here is a ceiling artifact on top of the quantization one.
3. **`onlane_brand_share` cannot be contrasted on this design, and that is the metric that
   matters.** An empty ledger has no style direction, so on-lane is undefined on `lo` and the
   lo/hi contrast does not exist. Taken alone, `hi` looks strong — 0.886 ± 0.064, i.e. ~89% of
   the feed on-lane after the signal, tight across reps — but with no baseline that is a level,
   not an effect. **Removing the double-application confound cost the headline proxy its
   contrast.** Answering "does the signal steer the lane?" needs a baseline that already carries
   a style direction — i.e. the true-wk3 arm, which needs Dev's actual wk1–wk3 actions.

### Noise is persona-dependent — do not inherit one SD globally

`graph_brand_share` SD: **0.161** (Richard) · **0.078** (Dev + signal) · **0.000** (Dev, no
signal, at ceiling). The variance figure that motivates this whole protocol is *Richard's*, and
he is the noisiest of the three arms measured. A downstream pass that adopts SD 0.161 as a
universal noise floor will over-demand on quieter personas; one that adopts Dev's will
under-demand on Richard. State the arm the SD came from whenever a criterion cites one.

### ⚠️ Evidence-base caveat on the `evals/mart_sim_dev_*.jsonl` logs

Those 60 logs are **not** Phase 1 evolution runs. Every one is a 3-line smoke run (weeks 0–2)
whose typed feedback is the literal placeholder `'x'`, and more are written continuously (4
appeared during the 2026-07-31 session alone). Any finding derived from them characterises
smoke traffic, not Phase 1. This weakens two figures reported to the board on 2026-07-31:

- the ledger-pollution scan (74 keys, zero HTML entities, the 54-char look palette);
- **the case (ii) reachability figure — "0 of 188 standalone item keys missing a title or
  source"** — which CD cited when ruling "record nothing".

The case (ii) ruling may still be correct on its own reasoning (consistency with case (i),
don't build a path for a case that has never fired, add a counter so a first occurrence is
visible). But it was made against evidence presented as stronger than it is.

### Caveats that bound these numbers

1. **Quantization.** With 7 standalone items a share metric only takes multiples of 1/7 (0.1429).
   An SD from 5 such draws is coarse, and `comparator_lo`'s SD of exactly 0.0 on
   `graph_brand_share` is a quantization artifact, not a deterministic arm (its tier mixes differ
   run to run, so the feeds genuinely differ). It makes pooled SD — and the MDE — **optimistic**.
   Every "below MDE" above is a conservative reading; the true bar is higher.
2. **Single-drop contrast.** This measures the wk4 feedback applied to a wk3 snapshot across
   **one** drop. Phase 1's "visibly worked" may have referred to a cumulative effect over
   following weeks, which a one-drop contrast cannot capture. This is the cleanest causal read
   available, not a complete one.
3. **SD uncertainty at n=5.** The 95% CI on an SD estimate from 5 observations spans roughly
   0.6× to 2.9× the point estimate. Required-N figures are order-of-magnitude, not guarantees.
4. `onlane_brand_share` is unmeasurable on the `variance` arm — Richard's seed carries no `toward`
   terms, so there is no style direction to be on-lane with.

---

## 3c. Ratified decisions — Marcus, board #12

These are the operative rules. Everything in §3 and §3b is the measurement that produced them.

### On-lane brand share stays UNMEASURED

No true-wk3 arm. No additional runs. The clean-base design cannot contrast `onlane_brand_share`
(§3b, finding 3) and the cost of an arm that could — Dev's verbatim wk1–wk3 script plus 10 more
live runs — was judged not worth it.

**The gate for signal-persistence fixes is instead:** visual review of the combined P18 run
document, plus the stable metrics `feed_coherence` and `change_rate`. Those two are stable enough
to gate on (SD 0.021 and 0.064 on the variance arm); `graph_brand_share` is not, and on-lane is
now simply not measured.

> This makes the P18 combined report **both a deliverable and the acceptance instrument**. If the
> run-document wiring is wrong, the gate for every signal-persistence fix is wrong with it —
> which is why CD validates the wiring before Problems 3/4/5 lean on it.

### Tiered run counts — replaces the blanket 13–15/arm

| Fix class | Runs | Why |
|---|---|---|
| **Binary filter** (Problems 7, 10, 11) | **1** | The violation either appears in the feed or it does not. Averaging a boolean buys nothing. |
| **Signal persistence** (Problems 3, 4, 5) | **5, averaged** | Needs a mean to read at all, but is gated on visual review + the stable metrics rather than on clearing an MDE. |
| **Ambiguous at 5** | **escalate to 13** | The measured ~13/arm for `feed_coherence` is where this number comes from — it is the escalation tier, not the default. |

Do not apply a blanket run count. Pick the tier from what the fix actually changes.

---

## 4. What every downstream pass must do

If variance is confirmed dominant, all single-run acceptance criteria in the R3 spec are restated
as **averaged-run criteria**:

- Pick the run count from the **tier table in §3c**, not a blanket number.
- Where runs *are* averaged, they must be independent live runs from a **frozen snapshot**, never
  from a replayed week script.
- The arm's SD reported alongside the mean, **and the arm it came from** — noise is
  persona-dependent (§3b), so an SD quoted without its arm is not usable.
- Any arm that starves (empty standalone feed → unmeasurable proxies) is reported, not dropped.
- Acceptance for signal-persistence fixes is the combined run document plus `feed_coherence` and
  `change_rate` — **not** `graph_brand_share` (too noisy) and **not** `onlane_brand_share` (not
  measured).

> **Required-N figures were provisional** (CD, board #10) and were then **replaced** by the
> corrected comparator: ~15/arm for `graph_brand_share`, ~13/arm for `feed_coherence`, superseding
> the ~32 / ~8 from the struck run. **Both are now superseded again by the tiered counts below**
> (Marcus, board #12) — kept only as the measured basis for the "escalate to 13" tier.

---

## 5. Running it

```bash
cd backend
python -m scripts.mart_variance_probe build --persona richard --arm variance
python -m scripts.mart_variance_probe build --persona dev --arm comparator --weeks 3
python -m scripts.mart_variance_probe derive-hi --seed ../evals/p9_variance/seed_comparator_dev_wk3.json

python -m scripts.mart_variance_probe run --seed ../evals/p9_variance/seed_variance_richard_wk0.json --reps 5
python -m scripts.mart_variance_probe run --seed ../evals/p9_variance/seed_comparator_dev_wk3.json --reps 5
python -m scripts.mart_variance_probe run --seed ../evals/p9_variance/seed_comparator_hi_dev_wk4.json --reps 5

python -m scripts.mart_variance_probe report
```

Offline smoke (no SerpAPI spend): deterministic seams give `sd = 0.0000` across every rep — the
correct result, and proof that the freeze is real and live search is the only source of spread.
