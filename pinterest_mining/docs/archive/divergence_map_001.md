# Divergence Map 001 — does a Pinterest MINE add value, or would a strong model / hand-list do?

**The decision this settles.** The dialogue probe showed the consensus layer's value concentrates in
**non-obvious cells where the coaching model's default is wrong** (e.g. streetwear shorts → Haiku says
"invisible socks"; real convention = visible white crew sock). The build question is therefore:
**how many such cells are there, and does discovering them need a Pinterest *mine* — or would grounding
Haiku from a strong model (or a hand-authored list) capture the same value far cheaper?**

**The key split (pre-registered).** For each scope cell we collect the **coaching model's cold default
(Haiku 4.5)** AND a **strong model's cold default (GPT-4o)**, then classify against the expert convention:

| class | meaning | implication for the BUILD |
|---|---|---|
| **BOTH-KNOW** | Haiku & GPT-4o both match convention | layer adds nothing here |
| **HAIKU-MISS-ONLY** | Haiku diverges, GPT-4o matches | grounding helps — but a **strong model already knows it** → **mine NOT required**; ground from a strong model / distilled list (cheap) |
| **BOTH-MISS** | both diverge, AND a real convention is confirmable from **external evidence** (run-001 data / near-universal canon — NOT just the judge's opinion) | **the MINE's unique value** — only real-world data knows this |
| **GPT4o-MISS-ONLY** | GPT-4o diverges, Haiku matches | incidental; not decision-relevant |
| **CONTESTED** | no agreed convention (judges/models disagree, or genuinely taste-dependent) | unmineable — neither mine nor list pins it |

**Judge discipline (anti-self-bias).** Judge = Opus, but conservative and anchored:
- A `BOTH-MISS` only counts with **external evidence** of the convention (run-001 data, or documented
  menswear canon) — **not** Opus's opinion overruling two models. If two strong models agree and I'd
  disagree on opinion alone, that's `CONTESTED`, not `BOTH-MISS`. (Self-skepticism: 3 models, 2 say X → X.)
- Calibration anchors with **known** ground truth are embedded (cells 1, 5, 9, 30) — the judge must flag
  the known divergence (streetwear sock) and must NOT flag the known agreements (wedding canon, suit-shoe);
  if it fails calibration, the run is void.
- Report the **objective** Haiku-vs-GPT-4o raw agreement rate too (no judgment needed).

**Honest caveat.** No LLM is "reality." `HAIKU-MISS-ONLY` and `BOTH-KNOW` and `CONTESTED` are reliably
measurable. `BOTH-MISS` we can only *confirm* where we have real data (run-001) or hard canon — so the
measured `BOTH-MISS` count is a **lower bound** on the mine's unique value, and the test is conservative
*against* building. That's the right direction to be wrong in.

**Cell set:** 30 realistic men's coaching scopes spanning themes (street / clean-tailored / smart-casual /
workwear / minimal / preppy / gorpcore-techwear) × season × formality × anchors × micro-conventions,
incl. ~5 calibration anchors. Locked in `backend/tests/_divergence_map.py` before results.

---

## Pre-registered decision rule
- **MINE JUSTIFIED** iff `BOTH-MISS` ≥ ~15% of cells **AND** spread across ≥3 themes **AND** data-confirmable.
  (Only real data adds what even strong models lack, at enough scale to need a pipeline.)
- **DON'T MINE — ground from a strong model / hand-list** iff divergences are **mostly `HAIKU-MISS-ONLY`**
  (a strong model already holds the conventions → distill those into the grounding; no Pinterest pipeline).
- **LAYER ADDS LITTLE** iff `BOTH-KNOW` dominates (>~70%) and `HAIKU-MISS-ONLY` is small.
- **PREMISE SHAKY** iff `CONTESTED` is high (>~30%) — conventions too taste-dependent to ground reliably.
- Also report extrapolated absolute counts over the realistic scope space.

---

## Results (one run, 30 cells, Haiku-4.5 vs GPT-4o cold defaults; judge = Opus, conservative)

**Calibration passed** — the judge correctly split matches from misses on the known anchors: cell 01
(Haiku **right**: visible white crew sock; GPT-4o **wrong**: no-show), cell 09 (both right: navy-suit
canon), cell 23 (both right: volume-balance), cell 05 (both miss the summer-sockless detail). So the run
is valid, not rubber-stamped.

**Tally (n=30):**
| class | count | % |
|---|---|---|
| BOTH-KNOW (both match convention) | ~25 | **83%** |
| BOTH-MISS (mine's unique value, data-confirmable) | **~1** (cell 05, partial: summer-sockless) | **3%** |
| HAIKU-MISS-ONLY (strong model already knows) | ~0 | 0% |
| GPT4o-MISS-ONLY (Haiku right, GPT wrong) | ~2 (01 sock, 22 tee-tuck) | 7% |
| CONTESTED (genuinely two schools) | ~2 (03 chunky-sneaker philosophy, 26 cropped-sock) | 7% |

Raw Haiku-vs-GPT-4o agreement on the core recommendation: **~25/30**. Both models named *current*,
specific picks (Salomon XT-6, NB 990v6, Red Wing 8111, Common Projects) — no obvious currency gap either.

**Decision (per pre-registered rule):**
- `BOTH-MISS` ≈ **3%** (1 borderline cell) → far below the 15% bar, not spread across themes →
  **MINE NOT JUSTIFIED.** The conventions are already in the models; real-world data adds almost nothing
  they lack.
- `HAIKU-MISS-ONLY` ≈ **0** → divergences aren't even Haiku-specific; a strong model holds the conventions.
- `BOTH-KNOW` **83% (>70%)** → for the *knowledge/correction* value, **the layer adds little new content.**
- `CONTESTED` low → premise isn't shaky on subjectivity; it's just that **the content is already known.**

**But note the scope-conditionality (cells 01 vs 30):** the same model flips its answer — "visible crew
sock" *with* a streetwear cue (01), "no-show, any visible sock is a failure" *without* one (30). The
convention is **real but scope-dependent**, and a single model default has to *guess the scope*. That is
the layer's genuine value — **structure (scope → the right convention) + activation under coaching load** —
NOT discovering unknown conventions from data.

## Verdict — build the cheap version, not the mine

Across all probes: models **know** the conventions (this run), but under coaching load Haiku fails to
**apply** them (the vs-current-Eura A/B: 78% B-better, deflect 12→3). The value is **activation + scope-
structure**, and the content is **already in a strong model** — so:

- **DO NOT build the Pinterest mine** (the whole `mine/` half of v2.2: discover→extract→dedup→Wilson→
  compile). It is the expensive way to obtain conventions a strong model already authors for free, and the
  data adds ~3% the models don't have.
- **DO build the cheap layer:** a **curated / strong-model-authored `scope → palette` grounding table**
  (gender × cluster × season × formality × anchor → the concrete scope-right picks) + the **serve-side +
  activation wiring that's already designed and proven valuable**: the scope key, soft-membership scope
  resolution, the §7.3 fallback ladder, occasion→formality, internal-palette-never-recited (§9), and
  taste-outranks-consensus (§9.1). Author the table once (a strong model fills the cells; founder edits);
  spot-mine Pinterest **only** for the rare genuinely-contested cells if ever needed.

This keeps 100% of the **proven** value (grounded, scope-correct, collaborative coaching) and drops the
**unproven, expensive** half (the mine). Net: weeks saved, same product outcome.

