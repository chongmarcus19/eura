# Eura Observation Record — v0.3 (gold-set-hardened, review-reconciled)

> The **Observation** is the Stage A output and the unit stored in the notes corpus (one JSON
> object per pin image). It is the contract between "what we find" (vision over images) and
> "rules we get" (Stage B induction). This doc supersedes the Observation block in
> `eura_style_rule_pipeline_v0_spec.md` §6. The **Rule** schema is unchanged and lives in the
> main spec — Stage B is not yet validated, so we don't touch it here.
>
> **Storage:** one Observation per line, JSONL (`observations.jsonl`), append-only. Move to SQLite
> only when Stage B needs the `rule_sources` joins / board-count queries — not before.
>
> **Validation behind this doc:** two 5-image gold-set rounds against real Pinterest pins (round A
> on-body, round B flatlay), plus an external design review reconciled in §9.
>
> **Change log (revised in place; still v0.3 — live draft):**
> 1. `garments[].role` → footwear & layers always categorized/findable.
> 2. `layering` → Stage B can induce layering rules.
> 3. `subject_count` + **groups dropped for v0** (see §4; revised from "extract primary").
> 4. `image_provenance` → synthetic/illustration gated out.
> 5. `image_type` admission gate → on-body outfit photos only.
> 6. `source.target_conditions` → the query stamps conditions; vision never infers identity.
> 7. **Record versioning (`schema_version`/`prompt_version`/`gate_version`)** — corpus is
>    append-only; every record must say which gate/prompt produced it. (Review #3.)
> 8. **Identity-condition handling — GENERALIZED (founder direction, §5).** Originally bound to
>    curated boards only (Review #1). Superseded: reframing identity as a *coloring attribute the
>    query names directly* (depth/undertone, not race) makes it **just another query slice** under
>    one mechanism. Boards no longer required; quality = query precision + spot-check + provisional
>    confidence. See §5 + §9-R3.
> 9. **`source_authority: mined_default`** — encodes the "base layer, Taste Ledger overrides"
>    subordination in data, not just prose. (Review.)
> 10. **`image_content_hash`** (hash only — NOT cached bytes; §9 IP boundary) for **integrity +
>     dedup**. (NOT reproducibility — bytes aren't kept, so a rotated URL is unrecoverable.)
> 11. **`aesthetic_confirmed`** — reconciles aesthetic's dual role (query condition vs. vision
>     partition key). Tri-state incl. `null`/N-A (no aesthetic in target to confirm against).
> 12. **Versioned drop log (`drops.jsonl`)** + `false_drop_rate` — measures RECALL, not just
>     precision. Irreversible-if-skipped (admits-only corpus can't reconstruct drops). (Review-R2 #1.)
> 13. **`matches_target` moved to the audited bucket** — it's as fuzzy as provenance on aesthetic
>     targets, not an "easy call." (Review-R2.)

---

## 1. The record

```json
{
  "observation_id": "uuid",

  // ---- provenance of the PIPELINE that made this record (Review #3; irreversible if skipped) ----
  "schema_version": "0.3",
  "prompt_version": "string",        // hash/tag of the exact extraction prompt used
  "gate_version": "string",          // hash/tag of the image_type/provenance gate logic used

  "source": {
    "platform": "pinterest",
    "discovery_mode": "board|search",
    "query": "string|null",          // search query OR board name that surfaced this pin
    "board_id": "string|null",       // null for search; REQUIRED when identity conditions set (§5)
    "source_authority": "mined_default",  // intended: runtime ranks below personal-context signal.
                                         // NECESSARY not sufficient — the ranking runtime is unbuilt;
                                         // the field only makes the subordination possible (§9-R2).

    // Conditions this slice was DELIBERATELY chosen to populate. Propagate into the rule's
    // `conditions`. Vision does NOT infer them. CONSTRAINT (§5): coloring/region may be non-null
    // ONLY when discovery_mode == "board" (a curator vouched for the population).
    "target_conditions": {
      "aesthetic": "string|null",
      "occasion":  "string|null",
      "coloring":  "string|null",    // board-sourced ONLY
      "region":    "string|null"     // board-sourced ONLY
    },

    "item_id": "string",
    "item_url": "string",
    "image_url": "string",           // the i.pinimg.com URL sent to vision (record size used)
    "image_content_hash": "sha256",  // of fetched bytes — INTEGRITY + DEDUP only (NOT reproducibility;
                                     // bytes aren't kept, so a rotated/expired URL is unrecoverable).
                                     // Bytes NOT persisted (main spec §9 transient-media boundary).
    "captured_at": "iso8601"
  },

  // ---- admission + trust (all self-reported by vision; audited per §4) ----
  "image_type": "outfit_on_body",    // ONLY admitted value; everything else dropped (§4)
  "image_provenance": "photo|likely_synthetic|illustration|uncertain",
  "subject_count": 1,                // MUST be 1 to be admitted (groups dropped for v0, §4)
  "matches_target": true,            // relevance filter: does the OUTFIT fit the target? (not a
                                     // person-classifier). Identity truth comes from board curation.
                                     // AUDITED (fuzzy on aesthetic targets) — see §4. Broader gate
                                     // than aesthetic_confirmed (also covers occasion fit).

  // ---- the outfit ----
  "garments": [
    {
      "role": "base_layer|mid_layer|outer|top|bottom|footwear|headwear|accessory",
      "type": "string",
      "fit": "string|null",          // "relaxed","oversized","tailored","baggy","cropped"
      "color": "string|null",
      "pattern": "string|null",      // "solid","gingham","striped","textured" (null if plain)
      "details": ["string"]
    }
  ],

  // ---- cross-garment principles — only trustworthy ON A BODY ----
  "layering": "string|null",
  "silhouette": "string",
  "proportion": "string",            // HIGHEST-VALUE field
  "color_palette": ["string"],
  "footwear_summary": "string|null",

  // ---- context / scope ----
  "occasion_signals": ["string"],
  "aesthetic_tags": ["string"],      // CONTROLLED VOCAB ONLY (main spec §5); may be ["other/unsure"]
  "aesthetic_confirmed": true,       // true|false|null. Did vision's aesthetic agree with
                                     // target_conditions.aesthetic? null = no aesthetic in target to
                                     // confirm against. false → excluded from identity-sensitive
                                     // partitions; null → partition by vision tag, no exclusion (§5/§6).

  // ---- trust ----
  "raw_caption": "string|null",      // WEAK signal, never ground truth (§3)
  "extractor_notes": "string|null",
  "extraction_confidence": "high|med|low"
}
```

---

## 2. What changed and why (each tied to evidence or review)

**Gold-set fixes (1–6) — see §8 for the full round-A/B decision log.**
- `garments[].role`, `layering`, `pattern` — round A (footwear/layers were unfindable; layering had
  no field). `image_type` gate — round B (flatlays break `proportion`, tempt hallucinated fit;
  on-body is a superset). `target_conditions` — the query IS the condition (no sensitive inference).

**Review-driven fixes (7–11) — see §9 for full reconciliation incl. what was rejected.**
- **7. Record versioning.** Append-only corpus + in-place schema edits = records you can't trust
  without knowing which gate made them. Nearly free now; un-recoverable later.
- **8. Identity-condition binding.** The original fix 6 let a search stamp `coloring: deep/warm`
  on every pin while forbidding any check the person matches — an *unfalsifiable* condition Stage B
  would inherit into a rule whose support set may not exhibit it. Resolved by sourcing identity
  conditions from **curated boards only**: the curator's selection carries the truth, so we still
  never run a skin-tone classifier. (This *tempers* the "just search black-men-europe" workflow —
  search is fine for discovery, but identity-conditioned *rules* need boards.)
- **9. `source_authority`.** "Base layer, not the voice" was prose; now it's a field the runtime
  ranks strictly below personal context.
- **10. `image_content_hash`.** Pinterest URLs rotate/expire → corpus non-reproducible. Store a
  hash (dedup + integrity), NOT the bytes (that would break the spec's transient-media IP rule).
- **11. `aesthetic_confirmed`.** Aesthetic was both a query condition and a vision partition key
  with no tie-breaker. Now: partition by the vision tag; if it disagrees with the query, flag and
  exclude from identity-sensitive partitions.

---

## 3. Confirmed-as-designed (don't re-litigate)
- **`raw_caption` is weak** — gold-set captions were SEO stuffing; one even described outfits the
  image didn't show. Vision primary; caption context only.
- **`proportion` is the highest-value field** — carried both on-body rules; only trustworthy on a
  body (hence the gate).
- **`aesthetic_tags` must be controlled vocab** — old-money/coastal/minimal/smart-casual overlap on
  a single search; free text fragments buckets and dilutes support.

---

## 4. `image_type` admission gate + audit
Stage A classifies each image, then **admits only `outfit_on_body` with `subject_count == 1`**.
Everything else is logged and dropped:

| image_type / condition | Action | Why |
|---|---|---|
| `outfit_on_body`, 1 subject | **ADMIT** | the only source showing fit/proportion on a person |
| `flatlay` / `product` | drop | no body → breaks `proportion`, tempts hallucination |
| `subject_count > 1` (group) | **drop (v0)** | isolating one outfit from a multi-person frame invites the same color-bleed/occlusion contamination we reject flatlays for. Consistent risk posture; revisit cropping later. |
| `illustration` / `graphic` | drop | not real styling |
| `likely_synthetic` | drop from support (configurable) | AI-imagined, not human-styled |

**Trust model (Review #2 + R2, calibrated):** these fields are vision self-reports.
- **Easy call → self-report OK:** `image_type` (flatlay vs. on-body).
- **Hard/fuzzy calls → AUDITED:** `image_provenance` (synthetic vs. staged-real, §7) **and
  `matches_target`** (fuzzy on aesthetic targets — same overlap §3 concedes; R2 corrected its
  earlier "easy" classification). Human spot-audit at a fixed cadence (e.g. N% of admits per query
  cell), tracking **`false_admit_rate`**. Until that number exists, every rule clearing support is
  **provisional**. (We did NOT adopt a separate-model pass for all four filters — overkill for the
  easy ones; see §9.)

**Drop log + recall (Review-R2 #1 — irreversible tier, do before run one):** the gate's precision
(`false_admit_rate`) has no meaning without its **recall** partner. An over-aggressive gate trims
hardest on the thin identity/aesthetic cells §5 flags as board-starved — invisible if you only
watch admits. So:
- Write a **versioned drop log** `drops.jsonl` from run one: `{item_id, image_content_hash,
  gate_decision, gate_version, query/cell}`. (No media — §9-safe.) The **log is irreversible** (an
  admits-only corpus can't reconstruct drops later); the **recall audit is operational** — sample
  drops on identity/aesthetic cells (not exhaustively across obvious flatlays) to produce a
  **`false_drop_rate`** beside `false_admit_rate`. Note: group-drops (`subject_count > 1`) skew
  against editorial/event/street pins → track them here, as they tighten cell starvation.

---

## 5. Query-driven targeting — one mechanism, quality = what you look up

**Guiding principle (founder direction — supersedes the boards-only identity carve-out):**
> The **source is the vehicle; the conditional "why" is the product.** A muse/board/query is just
> where examples come from — swappable. What we keep is the *transferable, conditional pattern*:
> not "wear what Rocky wore," but "a loud print works when everything else stays quiet — *in this
> context*," which then applies to anyone. Mine the **why-it-works-and-when**, from any high-quality
> source.

`discover()` input is a set of **targeted queries/boards**, each tagged with the `target_conditions`
it's meant to populate; those flow into the rule's `conditions` with provenance back to the source.
There is **one** targeting mechanism for **every** kind of slice — there is no special category:

| Query dimension | Examples | Notes |
|---|---|---|
| aesthetic | "old money", "streetwear", "quiet luxury" | the partition key |
| persona | "40-year-old dad style", "first job business casual" | maps to Eura's actual customers — high product value |
| occasion | "summer wedding guest", "beach vacation" | |
| coloring | "warm-toned summer menswear", "high-contrast cool palette" | color-theory vocab (depth/**undertone**/contrast), NOT race-proxy terms ("dark-skinned" = race-entangled + depth-only — avoid). Gated: see "coloring is special after all" below |
| muse / tastemaker | "A$AP Rocky outfits", "Jacquemus men" | high-coherence, injects **taste/edge** the median can't — but one muse = one source (see cautions); **muse identity stays internal**, never surfaced to users |

**The query IS the condition, and the only real lever is query quality.** Every query returns
Pinterest's *notion* of the phrase, with some mismatch — that's true of "old money" as much as
"dark-skinned men." So they all get the **same quality discipline**, no special-casing:
- **Precise query** → tighter corpus. Vague query → provisional rules.
- **Coherence spot-check** — eyeball a few pins per query/board for gross mismatch before trusting
  it as a condition source (no per-person classifier; just "does this lane look right").
- **Drop/recall log** (§4) catches over-filtering of thin cells.
- **Provisional confidence** — when a query is loose or person-attribute-based, mark its rules
  lower-confidence rather than forbidding the source. (This *trades* the old boards-only rule for
  one mechanism — see §9-R3 for what the trade costs.)

**Coloring — do it right, then it's a normal slice (third-review, calibrated — NOT the heavy
quarantine the review proposed).** Three things, in order:
1. **Vocabulary, not race (load-bearing).** Query depth/**undertone**/contrast ("warm-toned",
   "high-contrast cool"), never race-proxy terms ("dark-skinned"). This is the fix that matters —
   it makes coloring a color-theory variable, not a racial proxy. Most of the review's safety
   concern lives or dies here.
2. **Runtime consumption = self-report.** Applying "warm coloring → X" needs the user's coloring:
   get it via **self-reported color analysis** (on-brand, how stylists work), **never selfie
   inference** (that re-adds the classification we removed from mining). A decision to make before
   coloring rules go user-facing — but the answer is clear, so it's a decision, not a true blocker.
3. **Provisional confidence handles the rest.** You can't verify per-pin coloring without
   classifying the person (forbidden), so coloring rules have weaker *binding* than aesthetic ones —
   a **quality** residual (noisier support), not a safety one. Mark them provisional; that's
   sufficient. We do **NOT** quarantine color-theory coloring rules from users — that full held-out
   gate is only warranted for race-proxy queries, which step 1 already forbids. (Calibration: the
   review conflated the safety residual, fixed by step 1, with the quality residual, fixed here.)

Aesthetic/persona/occasion/muse cells are unaffected.

**Aesthetic precedence:** partition by `aesthetic_tags` (vision). If it disagrees with
`target_conditions.aesthetic`, set `aesthetic_confirmed: false` and exclude from identity-sensitive
partitions. No aesthetic in target → `aesthetic_confirmed: null`, partition normally.

**Coverage is a matrix** (aesthetic × persona × occasion × coloring × muse). v0 picks a deliberate
few cells. **Run a per-cell feasibility pass FIRST:** the most specific cells are the ones starved
of support — decide breadth-vs-depth against real availability, not in the abstract.

**Two cautions to hold (the "approach with eyes open" part):**
1. **The "why" is *narrated*, not *measured*.** The pipeline reliably extracts "these things work
   together, in this context"; the deeper principle (volume balance, color harmony) is the model
   *articulating* a plausible reason. Useful — that's how a stylist reasons — but a grounded
   hypothesis, not proven causation.
2. **One source ≠ an earned rule.** A single muse/board is high-coherence but low-*independence*.
   Use it to *define/discover* a pattern; corroborate across multiple sources before it earns a
   rule (the board-independence floor, main spec §5). One muse alone = *their signature*, which is
   a different — also useful — thing to know.

**`matches_target`** is an outfit-relevance yes/no, never a person-classifier.

---

## 6. How Stage B reads these fields (reference; not built yet)
- **Partition key:** `aesthetic_tags` (controlled vocab; `other/unsure` and `aesthetic_confirmed:
  false` held out of identity-sensitive partitions; `aesthetic_confirmed: null` partitions normally).
- **Conditions on a rule:** inherited from `source.target_conditions`, set by the query/board for
  any slice (aesthetic/persona/occasion/coloring/muse, §5). Coloring is a styling attribute named
  by the query, never vision-classified; loose/person-attribute queries yield provisional-confidence
  rules, not excluded ones.
- **Excluded from support:** `extraction_confidence: low`, `image_provenance ∈ {synthetic,
  illustration}`, `matches_target: false`, any non-`outfit_on_body`/group (filtered at §4).
- **Support unit:** distinct `source.board_id`. Search pins (null board) can inform a candidate but
  the board-independence floor (main spec §5) governs what earns a rule.
- **Authority:** every mined rule carries `source_authority: mined_default` → runtime ranks it
  below personal-context signal.

---

## 7. Still open
- **Runtime-coloring fork (decide before mining any coloring cell).** Self-report color analysis
  (clean, on-brand) vs. selfie inference (forbidden — re-adds classification). Determines whether
  coloring cells are worth mining at all (§5).
- **`source_authority` / provisional-confidence are unconsumed** — both only protect once Stage B /
  runtime actually honors them. Until then, hold gated cells (§5) out of user-facing paths.
- **`image_provenance` mechanism** — the §4 spot-audit gives a measured `false_admit_rate`, but the
  per-image synthetic check itself may still need a dedicated prompt/model. Decide before scaling.
  **Muse sources (editorial/runway) load this + the flatlay/product gate hardest → route extra audit
  budget there.** (Copyright is already minimized by §9 no-image-persistence; the residual is
  audit-load + the surfacing risk, not new exposure.)
- **Coverage-matrix sizing** — which cells are worth v0 given per-cell board cost (§5).
- **Non-menswear** — vocab/garment types unverified beyond men's summerwear.
- **The real gate is still main-spec §10** — does feeding these rules improve Eura's output? Proven
  so far: rules are *inducible and plausible*. Not yet: that they *help*.

---

## 8. Session decision log — 2026-05-29

**Tooling — Kimi WebBridge, validated end-to-end:**
- Navigate + infinite-scroll + collect works logged-out on Pinterest (8 → 31 pins, no login wall at
  that depth). `discover()` + `fetch()` viable (pin id, image URL, alt caption). Riskiest component
  passed; §7-fallback not needed. Runs in throwaway `mira_research` profile (spec §8).
- API: `POST http://127.0.0.1:10086/command` `{action, args, session}`.
- **Telemetry:** daemon sends analytics to ByteDance (`gator.volces.com`, `mcs.tobsnssdk.com`,
  `mcs.ctobsnssdk.com`), not disableable. Verified `webbridge_command_call` sends **only
  `{tool, session}` — not URLs/content**. Session name IS sent → use bland labels (`s1`). See §9
  for why we pin the version instead of blocking.

**Schema — two gold-set rounds (5 images each):**
- **Round A (on-body):** inducibility PASSED — real conditional, generative rules fell out; the
  streetwear pin was the counter-example proving rules must be aesthetic-conditional. Earned 1–4.
- **Round B (flatlay):** flatlays invert the schema (clean garments, broken fit) → **exclude
  flatlays**; on-body is a superset → `image_type` gate.
- **Identity conditions:** don't classify — **query for the slice** and stamp via
  `target_conditions` (later bound to boards-only, §9 / Review #1).

**Strategic posture (carry forward):** mined rules are a **base layer the personal Taste Ledger
overrides** — they inform, personal context decides; guard against the corpus becoming Eura's
*voice*. "Common in curated content ≠ good" → competent defaults, not taste/edge.

---

## 9. External review reconciliation — what we accepted, calibrated, and REJECTED (with why)

A design review (Claude Desktop) pressure-tested this doc. Recorded here so the disagreements keep
their reasoning. Net: ~75% accepted, two calibrated, two rejected as written.

**Accepted (folded into the record above):**
- **Condition→evidence binding (#1)** — the genuine structural flaw, in our own fix 6. → fix 8.
- **Record versioning (#3)** — best catch; irreversible if skipped. → fix 7.
- **Aesthetic dual-role**, **authority tier**, **per-cell feasibility**, **image hash** → fixes 11,
  9, §5, 10.

**Calibrated (accepted the concern, not the prescription):**
- **"Gate grades its own homework" (#2).** True in principle, over-general in practice.
  `image_type` (flatlay vs. on-body) is an easy call — self-report is fine. Only `image_provenance`
  is hard. So we adopt a **human spot-audit + tracked `false_admit_rate`** (the valuable part), NOT
  a separate-model pass for all four filters (over-engineering the easy ones).
- **Group extraction.** Agreed it's inconsistent to reject flatlays but keep groups. Cheaper
  resolution than the proposed crop-pass: **drop `subject_count > 1` entirely for v0.** Zero new
  machinery; revisit cropping only if too much is lost.

**Rejected as written (with reasons):**
- **"Cache the image bytes."** Rejected — directly contradicts main spec §9 (media is transient;
  do not persist source media), the IP/retention boundary the whole plan protects. We keep the
  *hash* (reproducibility/dedup) but never the bytes. The review missed this conflict.
- **"Block the ByteDance telemetry anyway — costs ~zero."** Rejected as stated. Not zero-cost (needs
  admin/UAC; was actually stopped by the permission layer), and the data is innocuous
  (`{tool, session}`). The review's *real* concern — a closed binary that could silently change on
  update — is valid, but the precise fix is to **pin the daemon version** (`KIMI_WEBBRIDGE_VERSION`,
  no auto-upgrade) so verified behavior can't drift, not a system-wide network block.

**Corrected:**
- **"Pinterest ToS unmentioned."** The review only saw this schema doc — the **main spec §8 already
  states it** ("automated access can violate ToS… we accept a low, contained risk"). Add a pointer
  line here, but it is not unaddressed.

**Severity reframe:** the review labels these "blockers — not shippable to Stage B." Recalibrated:
none block *Stage A*. They are **cheap-now/expensive-later** hardening items to land before the
first real *collection run*. Only **#1 (condition binding)** and **#3 (versioning)** are truly
"do-before-you-touch-anything" because both are irreversible if skipped.

---

### §9-R2 — Second review pass (audit of the revision)

The reviewer re-audited the reconciled doc. This round was tight; **all of it accepted or
calibrated, none rejected.** It also conceded the round-1 disagreements in our favor.

**Accepted & folded in:**
- **Drop log + recall (R2 #1) — joins the irreversible tier.** Precision (`false_admit_rate`)
  without recall is blind exactly where it matters (thin identity cells). → fix 12, §4. *Our split:*
  the **log** is irreversible (do run-one); the **recall audit** is operational (sample
  identity/aesthetic cells, not every flatlay drop).
- **Fix 8 "closes" → "mitigates + monitor."** Board-sourcing is a population claim applied
  per-record; board drift stamps the off-target remainder and can shift the induced rule. Added a
  **board-coherence spot-check**. → §5, changelog #8.
- **`matches_target` → audited bucket.** As fuzzy as provenance on aesthetic targets. → fix 13, §4.
  *Our note:* it overlaps `aesthetic_confirmed` — the latter is the partition tiebreak, the former
  the broader relevance gate (also covers occasion). Tune them as one concern, not two.
- **`aesthetic_confirmed` N/A state** — tri-state `true|false|null`; null = nothing to confirm. →
  record, §5, §6.
- **`image_content_hash` relabeled** integrity/dedup, not reproducibility (lost bytes can't be
  re-fetched). → record, changelog #10.
- **`source_authority` is necessary-not-sufficient** — the ranking runtime is unbuilt; the field
  only makes subordination possible. → record comment.

**Telemetry calibration (accepted; doesn't change the don't-block call):**
- "Verified behavior can't drift" is slightly strong — we only observed the code paths we
  *exercised*; error/retry/other-action payloads are unverified even on a pinned binary.
- A stable session label + `{tool}` stream is still a server-side **usage fingerprint**; bland
  labels reduce but don't neutralize it. Low-severity; noted, not blocking.

**Conceded by the reviewer (round-1 disagreements resolved our way):** group-drop over crop-pass;
hash-only over caching bytes; version-pin over network-block; the severity reframe.

---

### §9-R3 — Founder direction: generalize the targeting model (TRADES fix 8's boards-only rule)

After R1/R2, the founder reframed the whole identity question, and it's the right call — recorded
here with the reasoning, because it *reverses* an earlier accepted fix. **Framed as a trade, not a
clean supersede (see R3a for why).**

- **The realization:** we'd been treating "identity" (race) as a special, fraught category needing
  its own rule (boards-only). But styling doesn't care about race — it cares about **coloring**
  (depth/**undertone**/contrast), which is the variable color theory actually uses. Query that
  attribute *directly* (color-theory vocab, not race-proxy terms) and it's **just another slice**,
  no more special than "old money." The query names the variable, so no person-classification is
  needed and the racial proxy disappears.
- **What the trade buys and costs:** boards-only existed to stop a *racial-proxy* query ("black
  men") from mislabeling. Naming the *coloring attribute* closes that proxy-naming gap → identity
  collapses into the one general mechanism. **But** it does NOT close the *binding* gap review #1
  also cared about (does the support set actually exhibit the stamped coloring?) — we still never
  verify per-pin, because we forbid the per-person check; the coherence spot-check is lane-level.
  So: **traded enforceable per-record binding for no-special-casing + legitimate coloring access.**
- **What we did NOT drop:** the honesty. Every query (incl. "old money") is Pinterest's fuzzy notion
  of the phrase, so the spot-check, drop/recall log, and provisional confidence apply uniformly.
- **Bigger principle (now the head of §5, and the doc's north star):** the **source is the vehicle,
  the conditional "why" is the product**; **muses** are a first-class dimension for the taste/edge
  the median can't supply (one source defines, doesn't *earn*, a rule).

---

### §9-R3a — Third review pass (audit of the R3 reversal)

The reviewer audited the reversal itself. Accepted; R3 relabeled a *trade*, with these folds:

- **Runtime-coloring path (third-review #1) — accepted, severity downgraded.** Decide how a coloring
  condition is consumed: self-report color analysis = clean/on-brand; selfie inference = forbidden.
  But a color-theory rule also has value as general reasoning, and self-report is the obvious answer
  — so this is a *decision*, not a hard *blocker* on mining. → §5.
- **Heavy quarantine (#2) — REJECTED as over-cautious; calibrated to provisional confidence.** The
  review wanted coloring rules held out of user-facing paths as "race-correlatable." But the
  vocabulary fix (#1) already removes the safety residual; what's left is a *quality* residual
  (weaker binding) handled by provisional confidence. We don't quarantine color-theory coloring;
  full held-out applies only to race-proxy queries, which are forbidden anyway. → §5.
- **Example betrayed the principle — fixed (Major Gap 1).** "dark-skinned men" is race-proxy +
  depth-only; switched query vocab to depth/undertone/contrast. Better corpus *and* less
  race-entangled — strengthens R3 by its own quality lever.
- **"Supersede" → "trade" (Subtle #1).** Same epistemic slip as the earlier "closes the hole." The
  binding residual stays on the open list, monitored.
- **Muse provenance internal-only; muse audit-load flagged (Major Gap 2).** → §5 muse row, §7.

**My calibrations to the reviewer:** (a) this gates *coloring/person-attribute cells only*, not
Stage A or the other slices; (b) the gate tracks *vocabulary* — race-proxy queries are avoided
outright, color-theory queries just wait for the runtime decision; (c) muse copyright is already
minimized by §9 (no image persistence) — the residual is audit-load + surfacing, not new exposure.
