# Aesthetic-Cluster Derisk 001 — is the 6-cluster scheme clean enough to build on?

**Question.** v2 assigns scope at **aesthetic-cluster** granularity (`aesthetic_clusters.json`). Before we
build the pipeline on that, two things must hold: (a) the clusters are **discriminable** from photos, and
(b) where they fail, the failure is **bounded and predictable** (not wild). This is the design-derisk; the
full per-cluster precision/recall **gate (§11b)** still needs an *independent* labeler (Claude API — no
key yet) and stays deferred.

**Method.** The early-corpus runs carry `aesthetic_tags` from a **prior** extraction pass. We mapped those
to clusters (`aesthetic_clusters.json`), then did a **fresh** read of the same 29 images and assigned a
cluster independently. Cross-pass agreement = a (Claude-on-Claude) consistency signal; the **structure of
the disagreements** is the part that's robust regardless of who labels.

**Honesty caveats.**
- **Cross-pass consistency, not independent validity.** Both passes are Claude. The number is an *upper
  bound* on real accuracy — a true number needs the API model or a human (deferred §11b).
- **Fresh read was NOT blind** to the prior labels (they were in context). So agreement may be inflated by
  anchoring. The **load-bearing finding is therefore the *confusion structure*, not the headline %** —
  even anchored toward agreement, where I diverged tells us the real fault line.
- n=29, men-only, 4 of 6 clusters exercised (see coverage gap).

---

## Result: 25/29 cross-pass agreement (86%), and every miss is in one neighborhood

| # | run | prior→cluster | fresh→cluster | agree |
|---|---|---|---|---|
| 1 | dad | clean-tailored | clean-tailored | ✓ |
| 2 | dad | smart | smart | ✓ |
| 3 | dad | relaxed | relaxed | ✓ |
| 4 | dad | street | street | ✓ |
| 5 | dad | smart | **clean-tailored** | ✗ |
| 6 | dad | smart | smart | ✓ |
| 7 | dad | smart | smart | ✓ |
| 8 | dad | smart | smart | ✓ |
| 9 | dad | smart | smart | ✓ |
| 10 | leather | street | street | ✓ |
| 11 | leather | clean-tailored | clean-tailored | ✓ |
| 12 | leather | street | street | ✓ |
| 13 | leather | clean-tailored | clean-tailored | ✓ |
| 14 | leather | clean-tailored | clean-tailored | ✓ |
| 15 | leather | street | street | ✓ |
| 16 | leather | clean-tailored | **street** | ✗ |
| 17 | leather | street | **clean-tailored** | ✗ |
| 18 | leather | smart | **clean-tailored** | ✗ |
| 19 | leather | street | street | ✓ |
| 20 | oldmoney | clean-tailored | clean-tailored | ✓ |
| 21–23, 25–29 | streetwear | street | street | ✓ (×8) |
| 24 | streetwear | smart | smart | ✓ (3-way ambiguous: smart/coastal/street) |

(Image 23 = `7ec8c3cf` also carried "streetwear" in the **contrast run** → triple-consistent across 3 passes.)

### The four disagreements — all inside {street · smart · clean-tailored}
| # | the look | confusion |
|---|---|---|
| 5 | navy knit tee + camel tailored trousers + horsebit loafers | smart ↔ clean-tailored |
| 18 | brown leather + grey knit + black jeans + suede boots | smart ↔ clean-tailored |
| 16 | black leather + white tee + baggy light jeans | clean-tailored ↔ street |
| 17 | all-black leather + wide pleated trousers + loafers | street ↔ clean-tailored |

**Zero disagreements** touched `relaxed`, `utility`, `other`, or crossed the menswear core into a far
cluster. The confusion is **entirely localized** to the smart/clean-tailored/street triangle — the
"menswear core" where these aesthetics genuinely blend.

**3 of the 4 misses are in the leather-jacket set.** That's a real, expected finding: a leather jacket is
worn across street *and* clean-tailored *and* smart, so the anchor produces the most boundary-ambiguous
mid-spectrum looks. (It doesn't break the design — the anchor cell is scoped *by* cluster, so those looks
split into the right cells *if* the cluster is right; the splitting just rides on the ~14% noisy call.)

### Coverage (what we could NOT test)
street 14 · smart 7 · clean-tailored 6 · relaxed 1 · **utility 0 · y2k 0 · bohemian 0**. So the
`utility {workwear, techwear}` and `relaxed`/`y2k` boundaries are **unexercised** — we can say nothing
about them yet. The broad-pool mine and the §11b gate must explicitly cover them.

---

## Verdict: GREEN-LIGHT to build, with one required fix

1. **The scheme holds at the outer boundaries.** 86% cross-pass agreement and **all errors local** —
   street/relaxed/tailored-world don't get wildly confused. The 6 clusters are discriminable.
2. **The weak seam is `smart ↔ clean-tailored`** (and the `street ↔ clean-tailored` edge for ambiguous
   mid-looks). ~14% boundary noise, exactly the blur validation_001 predicted.
3. **Required fix before the real gate:** sharpen the **extraction prompt** with explicit cluster
   definitions + a `smart`-vs-`clean-tailored` tie-breaker (e.g. "tailored trousers + leather dress
   shoes → clean-tailored; knit/casual top + chinos/sneakers → smart"). This is the **primary** remedy.
4. **Do NOT merge `smart` into `clean-tailored`** to make the seam disappear — `aesthetic_clusters.json`
   is shared with the serve-time resolver, so merging permanently coarsens how Eura tells a smart-casual
   user from an old-money one (§11b moat cost). Merge is last resort, not this.
5. **Tolerable residual:** the looks that waver are *genuinely* between styles; the serve-side fallback
   ladder + the §9.1 taste-override absorb the noise. ~14% local boundary noise does not block building.

**Still owed before served compile (unchanged):** the independent API-model accuracy run (§11b) — now
with a clear hypothesis (the seam is smart↔clean-tailored, and utility/relaxed/y2k are untested), so that
run should over-sample those.

### Net
The cluster design survived contact with a harder, more diverse image set than validation_001. It's
sound enough to build on; the one concrete action is a prompt tie-breaker for the smart↔clean-tailored
boundary, not a structural change.

---

## Addendum — INDEPENDENT validity run (Sonnet 4.6 API vs Opus), retires the self-consistency caveat

Ran the **production extractor (`claude-sonnet-4-6`)** over the same 29 images (unbiased,
`target_conditions={gender:men}`, no caption) and compared its **primary-tag cluster** to Claude Code's
(Opus) derisk labels. This is a **genuinely independent** check — different model, clean invocation — so
it replaces the "both passes are Claude / not blind" caveat with a real number.

**Single-label agreement: 22/29 = 76%.** Disagreements (CC → Sonnet):
`smart→relaxed ×3 · clean-tailored→smart ×1 · street→smart ×1 · clean-tailored→relaxed ×1 · smart→street ×1`.

Two things matter more than the 76%:

1. **Every disagreement is in the "soft-casual middle"** (smart-casual ~ coastal/relaxed ~ clean-tailored
   ~ light-street). **All 9 hard-streetwear and hard-tailored/old-money images agreed.** No wild miss.
   New finding vs my prediction: the biggest single seam is **smart-casual ↔ coastal/relaxed** (×3) —
   Sonnet reads clean *summer* looks as coastal where I read smart-casual — not the smart↔clean-tailored
   seam I expected. The fuzzy zone is the whole soft-casual neighborhood, not one edge.

2. **At the TAG-SET level the models barely disagree.** Counting CC's cluster as a match if it appears in
   Sonnet's **top-3 tags**, agreement is **27/29 = 93%.** In 5 of 7 disagreements the two models share the
   cluster in their top-3 — they pick the same *set* of plausible styles, just order the primary
   differently. Only **2 images** (#16 baggy-light-jeans+leather, #24 knit-polo+cargo-shorts) genuinely
   disagree even as a set — and both were pre-flagged here as maximally ambiguous.

### What this changes

- **The single-label frame overstates the problem.** Forcing one cluster per photo manufactures ~24%
  "disagreement" out of looks both models agree are *between* styles. The honest fix is the design idea
  already on the table: **soft / multi-cluster membership** — count a photo toward the clusters in its
  **top-K tags** (the extractor already emits 1–3). That represents the blend (the original question),
  lifts effective agreement to ~93%, and makes the labeler choice low-stakes.
- **Labeler choice is now low-stakes.** Opus and Sonnet sit in the same defensible band — neither is
  systematically better; the gaps are all genuine borderline calls. So: continue with Claude Code labeling
  where convenient, OR run the mine on the Sonnet API extractor (the production path anyway). Either is
  "good enough."
- **Coverage still open:** `utility` and `y2k` appear only as *secondary* tags here, never primary — their
  primary behavior remains untested. A real mine must surface them.

**Revised verdict:** GREEN-LIGHT, and the highest-value change is **soft multi-cluster membership** (not the
single-label tie-breaker, though that still helps the primary). The cluster *boundaries* are sound; the
*single-label requirement* was the thing adding noise.
