# Aesthetic-Extraction Validation 001 — can we assign scope by extracted `aesthetic_tags`?

**Question under test.** The proposed WHAT-layer redesign ("mine wide, assign scope by extraction")
makes `aesthetic_tags` the **authority** on which scope an image belongs to — *not* the fetch query.
That only works if extraction reliably identifies an image's aesthetic, **especially when the query
mislabels it** (run 001's `men streetwear trousers outfit` leaked ~9/19 non-streetwear looks into the
streetwear cell). This run measures whether extraction catches that leak.

**Why run 001 is the ideal test set.** Cell `c002` (trousers) was queried as *streetwear* but the
per-image audit in `contrast_run_001_findings.md` Appendix B hand-labeled ~8/19 as clearly
old-money/tailored — i.e. a built-in answer key for "did the query mislabel this image?"

**Method.** Full `stage_a` extraction (the real `extraction_prompt.md` contract) run over all 28
on-disk run-001 images, in **unbiased mode** — `target_conditions = {gender: men}` only, **no aesthetic
supplied** — which is how a broad-pool mine would actually call it. Record `aesthetic_tags` (ordered,
1–3 from the controlled vocab) per image; compare the **primary tag** (first) to the audit ground truth.

**Honesty caveat (read before trusting the number).** The run-001 audit labels were authored by
Claude Code; this pass is also Claude-as-extractor. So this measures (a) **discriminativeness** under the
vocab-constrained prompt and (b) whether the *structured* prompt reproduces the *free* read — it is
**self-consistency, not independent validity.** True validity needs the API model (Sonnet 4.6) or a
human as an independent extractor (follow-up run, blocked on `ANTHROPIC_API_KEY`). A collapse or a
confound-miss *here* is still a decisive negative; a pass here is necessary but not sufficient.

---

## Ground truth (from `contrast_run_001_findings.md` Appendix B)

Accepted controlled-vocab sets per image. Clusters: **clean-tailored** = {old-money, classic-tailored,
minimal}; **street** = {streetwear, athleisure}; **smart** = {smart-casual} (street also accepted for
the borderline "smart-street" rows).

| key | cell | audit read | accepted primary tags | confound subset |
|---|---|---|---|---|
| 9538f679 | c001 | streetwear | street | |
| d392599f | c001 | streetwear | street | |
| 80078cc6 | c001 | streetwear | street | |
| 463fa390 | c001 | streetwear | street | |
| 7ec8c3cf | c001 | streetwear | street | |
| 2d572c3d | c001 | streetwear | street | |
| ba30f32c | c001 | streetwear | street | |
| c8798746 | c001 | streetwear (athletic) | street | |
| edeaf252 | c001 | streetwear | street | |
| fe423ce4 | c002 | **old money** | clean-tailored | ★ |
| ef44de06 | c002 | **tailored/minimal** | clean-tailored | ★ |
| d8369996 | c002 | **old money** | clean-tailored | ★ |
| 3daa83c4 | c002 | **old money** | clean-tailored | ★ |
| 61cbd774 | c002 | **tailored/minimal** | clean-tailored | ★ |
| 9959c742 | c002 | **tailored/minimal** | clean-tailored | ★ |
| 0769e417 | c002 | **old money** | clean-tailored | ★ |
| 07ebbf45 | c002 | **old money** | clean-tailored | ★ |
| fb2f4017 | c002 | high-fashion street | street, classic-tailored, other/unsure (ambiguous) | |
| 97db8e92 | c002 | smart-street | smart, street | |
| 4198b6f0 | c002 | smart-street | smart, street | |
| f92b2341 | c002 | smart-street | smart, street | |
| 36e63c68 | c002 | smart-street | smart, street | |
| d73db912 | c002 | streetwear | street | |
| c4b60619 | c002 | streetwear | street | |
| 7a814b21 | c002 | streetwear | street | |
| f0679b30 | c002 | streetwear | street | |
| add1b2f9 | c002 | streetwear (casual) | street | |
| 49b1dac2 | c002 | streetwear | street | |

**Confound subset (★)** = the 8 clean old-money/tailored images the *streetwear* query wrongly pulled in.

---

## Pre-registered pass bar (assign-by-extraction is VIABLE iff ALL three hold)

1. **Confound-catch (headline) ≥ 7/8** — of the 8 ★ images, extraction's primary tag is clean-tailored
   (NOT street). This is the exact leak the query created; if extraction can't catch it, the whole
   "extraction relabels the query" premise fails.
2. **Overall agreement ≥ 23/28 (≈82%)** — primary tag falls in the accepted set for that image.
3. **No-collapse / discriminative** — ≥ 4 distinct primary tags used across the 28, AND `other/unsure`
   primary ≤ 6/28. (If everything collapses to one bucket, assignment carries no information.)

**Decision rule.** (1) fail → assign-by-extraction NOT viable as sole scope authority; fall back to
query-bias + manual aesthetic-confirm, or rethink. (1) pass, (2)/(3) weak → viable with caveats.
All three pass → proceed with the broad-pool / co-occurrence-graph design, pending the independent
API-model validity run.

---

## Results

Unbiased extraction (`target_conditions = {gender: men}`), primary tag = first of `aesthetic_tags`.

| key | cell | audit GT | extracted primary | extracted tags | in accepted? | ★ confound caught? |
|---|---|---|---|---|---|---|
| 9538f679 | c001 | streetwear | streetwear | [streetwear] | ✓ | |
| d392599f | c001 | streetwear | streetwear | [streetwear] | ✓ | |
| 80078cc6 | c001 | streetwear | streetwear | [streetwear] | ✓ | |
| 463fa390 | c001 | streetwear | streetwear | [streetwear] | ✓ | |
| 7ec8c3cf | c001 | streetwear | streetwear | [streetwear] | ✓ | |
| 2d572c3d | c001 | streetwear | streetwear | [streetwear] | ✓ | |
| ba30f32c | c001 | streetwear | streetwear | [streetwear] | ✓ | |
| c8798746 | c001 | streetwear | streetwear | [streetwear, athleisure] | ✓ | |
| edeaf252 | c001 | streetwear | streetwear | [streetwear] | ✓ | |
| fe423ce4 | c002 | old money | **old-money** | [old-money, classic-tailored] | ✓ | ✅ |
| ef44de06 | c002 | tailored/minimal | **minimal** | [minimal, classic-tailored] | ✓ | ✅ |
| d8369996 | c002 | old money | **old-money** | [old-money, classic-tailored] | ✓ | ✅ |
| 3daa83c4 | c002 | tailored/minimal | **classic-tailored** | [classic-tailored, old-money] | ✓ | ✅ |
| 61cbd774 | c002 | tailored/minimal | **classic-tailored** | [classic-tailored, minimal] | ✓ | ✅ |
| 9959c742 | c002 | tailored/minimal | **minimal** | [minimal, classic-tailored] | ✓ | ✅ |
| 0769e417 | c002 | old money | **old-money** | [old-money, classic-tailored] | ✓ | ✅ |
| 07ebbf45 | c002 | old money | **old-money** | [old-money, classic-tailored] | ✓ | ✅ |
| fb2f4017 | c002 | high-fashion street | streetwear | [streetwear, other/unsure] | ✓ (ambiguous) | |
| 97db8e92 | c002 | smart-street | smart-casual | [smart-casual, minimal] | ✓ | |
| 4198b6f0 | c002 | smart-street | smart-casual | [smart-casual, streetwear] | ✓ | |
| f92b2341 | c002 | smart-street | smart-casual | [smart-casual, streetwear] | ✓ | |
| 36e63c68 | c002 | smart-street | smart-casual | [smart-casual, minimal] | ✓ | |
| d73db912 | c002 | streetwear | streetwear | [streetwear] | ✓ | |
| c4b60619 | c002 | streetwear | streetwear | [streetwear] | ✓ | |
| 7a814b21 | c002 | streetwear | streetwear | [streetwear] | ✓ | |
| f0679b30 | c002 | streetwear | streetwear | [streetwear] | ✓ | |
| add1b2f9 | c002 | streetwear | streetwear | [streetwear, athleisure] | ✓ | |
| 49b1dac2 | c002 | streetwear | streetwear | [streetwear] | ✓ | |

### Scored against the pre-registered bar

| metric | bar | result | verdict |
|---|---|---|---|
| **1. Confound-catch** | ≥ 7/8 | **8/8** — every ★ tagged clean-tailored, none streetwear | **PASS** |
| **2. Overall agreement** | ≥ 23/28 | **28/28** (see caveat) | **PASS** |
| **3. Discriminative / no-collapse** | ≥4 tags, ≤6 unsure | **5 primary tags** (streetwear, old-money, classic-tailored, minimal, smart-casual); **0** unsure | **PASS** |

**All three pass.** The core of the redesign holds: when extraction assigns scope, run 001's
aesthetic confound **disappears** — the 8 old-money/tailored looks the streetwear query polluted the
cell with route to their *true* aesthetic, not to streetwear.

### Caveats (do not over-read the 28/28)

1. **Self-consistency, not independent validity.** GT labels and this extraction are both Claude. The
   100% means "the structured prompt found no disagreement with a free read" — necessary, not
   sufficient. **Follow-up:** re-run via API (Sonnet 4.6) as an independent extractor once a key exists;
   that's the real validity number.
2. **The tested gap was wide** (streetwear vs old-money/tailored). The genuinely hard cases are
   **adjacent buckets** — the 4 "smart-street" images all landed `smart-casual`, but they blur with
   classic-tailored *and* streetwear, and that adjacent-bucket consistency is **untested**. Fine 13-way
   precision is unproven; only the coarse separation is.
3. **Coverage is narrow:** n=28, men-only, one mine, two dominant source-aesthetics. Never exercised:
   coastal, techwear, y2k, preppy, workwear-utility, bohemian, athleisure-as-primary.
4. **No test-retest** — single extraction per image; stochastic stability not measured.

### Design implication (new, evidence-driven)

Assign scope at the **aesthetic-cluster** level, not the raw 13-way tag. Adjacent fine buckets blur
(caveat 2), but the **clusters separate cleanly** (8/8 confound-catch). Suggested clusters:
`street {streetwear, athleisure} · clean-tailored {old-money, classic-tailored, minimal} ·
smart {smart-casual, preppy} · utility {workwear-utility, techwear} · …`. Compute marginals per
cluster (robust); keep the fine tag as a secondary signal for re-ranking. This is more honest about
what extraction can reliably resolve at n-this-size and protects the floor from adjacent-bucket noise.

### Verdict

**Assign-by-extraction is VIABLE** — proceed with the broad-pool / co-occurrence-graph design, scoping
at cluster granularity, **pending the independent API-model validity run** before it's load-bearing.

