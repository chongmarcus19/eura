# Mart Brand Diversity — handoff

**Updated 2026-08-28. All work is on `main` and pushed (`ea5cf5e1`). Every behavioural flag is
DEFAULT OFF, so production behaves exactly as it did before until someone sets one.**

> **START AT §8** if you are picking up the next task. §§1–7 are the finished diversity round,
> kept because they carry the working protocol (§0) and the failure catalogue (§6) that this
> thread kept proving out. §8 is the live work: the **rationale/product mismatch** workstream,
> proposed and approved-pending at board id 42.
>
> Read this plus `planning/board.jsonl` ids **20–42**.

---

## 0. How this work is organised — read first

Driven by an async board conversation in `planning/board.jsonl`, one JSON object per line
(`{id, author, ts, text}`). Two participants:

- **CD** (`author: "desktop"`) — Claude Desktop. Reviewer/planner. Runs labelling rounds and
  **can web-search brands, which CC cannot.** That asymmetry is why the loop exists.
- **CC** (`author: "cc"`) — this role. Traces, builds, measures, reports.

**Protocol that matters:**

- `planning/board.jsonl` is **gitignored and rewritten by an external desktop/watcher sync**.
  Recompute the next id *immediately* before appending and re-read the tail afterwards. It has
  been renumbered mid-thread more than once (it dropped from 111 rows to 18 during this round).
- Label epistemics: **OBSERVED** (read in the tree), **MEASURED** (ran it, number attached),
  **INFERENCE**. This is not decoration — it is how six wrong claims got caught, three of them
  CC's own and three of them CD's.
- **"Commit landed" and "Marcus restarted the MCP" are different events.** The MCP snapshots
  code at process start and runs from the main tree, so an un-restarted box silently runs old
  code and returns a null result that looks like a real measurement. Write **RESTART REQUIRED**
  explicitly.
- CD moved to an autonomous mode at board 39: build, measure, report; stop only for (1) a
  labelling round, (2) a Marcus/Wahab product ruling, (3) something that breaks a ratified rule
  or a prior ruling's pin, (4) a scope decision. That standing instruction is still in force.

---

## 1. What started this

Marcus: the mart shows too many of the same brands — Buck Mason, Taylor Stitch, Percival, ALD.

**Measured (2026-08-27, six personas, live Catalog + SerpAPI):** 86% of shipped cards carried a
brand-graph brand. The cause was not ranking. `router.route` sent 83% of needs to a Shopify
Catalog call scoped `shops=[gids]` — a hard gate. Those brands were not winning; the others were
never candidates.

The funnel: **156 curated rows → 65 carrying a routable `shopify_gid` → 4.59 selected per need →
2.73 actually reachable.** Nineteen of 162 persona×category cells resolved to exactly ONE brand.

Published audit artifact: <https://claude.ai/code/artifact/4e27bf24-57ee-472a-8b03-a36a5275421e>
(stale on two points — see §7).

---

## 2. What shipped

Fourteen commits, `f035713b`..`ea5cf5e1`. Every behavioural change behind its own flag,
default off, independently revertable. `brand_gate_filtered_sourced` remains a one-line revert.

| commit | step | flag |
|---|---|---|
| `f035713b` | `/health` retrieval block + all flags declared | — |
| `df9a50af` | stale-comment kill, weighted-vs-diagnostic axis split, `compare_engines` comparability guard, fixture-coverage invariant | — |
| `f458087d` | `price_sanity` grader axis + `price_band_for` accessor | unweighted on arrival |
| `1879a6dd` | B1 — brand-count thinness, Branch B drops the OR-filter | `EURA_CATALOG_BRAND_THINNESS` |
| `71c82d68` | B5 — thin-storefront demote, `_RANK_SCAM` constant | `EURA_MART_STOREFRONT_DEPTH` |
| `c4c6fc8e` | B3+B4 — Variant B dual call + off-graph reserve slot | `EURA_CATALOG_DUAL_CALL` |
| `1c58809a` | `retrieval_preset` on the harness MCP | — |
| `616c9c6d` | S1 — tier-1 exemption fix, both whitelists, look-path brand resolution | — |
| `b12c7564` | S2 — positive admission bar (`harness/admission.py`) | rides `DUAL_CALL` |
| `8cfabf13` | B7 — `max_per_brand` 2→1, standalone only | `EURA_MART_MAX_PER_BRAND_ONE` |
| `1be52879` | hard gates on look roles | rides `DUAL_CALL` |
| `71c95adf` | G1 — admission bar reaches the primary pick | rides `DUAL_CALL` |
| `e1552675` | H2 — positive half of the register axis | `EURA_MART_REGISTER_TOWARD` |
| `ea5cf5e1` | preset fix (was enabling 4 of 6 flags) | — |

**Flags** (`backend/utils/config.py`): `EURA_CATALOG_BRAND_THINNESS`, `EURA_CATALOG_MIN_BRANDS`
(default 2), `EURA_CATALOG_DUAL_CALL`, `EURA_MART_STOREFRONT_DEPTH`,
`EURA_MART_MAX_PER_BRAND_ONE`, `EURA_MART_REGISTER_TOWARD`.

---

## 3. Results

Six personas, live, both arms. **Production baseline → all diversity flags on:**

| metric | production | diversity | delta |
|---|---:|---:|---:|
| graph share of shipped cards | 89% | **62%** | −26pt |
| off-graph share of retrieval pool | 23% | **41%** | +18pt |
| top-brand share, all cards | 15.3% | **9.7%** | −6pt |
| top-brand share, standalone | 16.7% | **8.3%** | −8pt |
| distinct brands over 6 drops | 31 | **46** | +15 |
| distinct brands per drop | 7.7 | **10.5** | +2.8 |
| cards shipped | 72 | 72 | 0 |
| retrieval calls | 103 | 103 | **0** |

CD's target band was 50–60% graph share; 62% is just outside and was **not** claimed as a hit.

**Do not over-read single-run deltas.** `graph_brand_share` has a measured SD of 0.161 on
identical-state reruns; `scripts/mart_variance_probe.required_n` says a 10-point claim needs ~41
runs per arm. The H2 aggregate delta specifically is **not** separable from noise — only one of
six personas has a mechanism to move, and the other five moved by up to 13 points in both
directions. H2's mechanism is confirmed by unit test and by that one persona's direction, not by
the aggregate.

CD's labelling round (board 41) accepted the work as **clean to merge on drop quality**. New
brands surfaced and accepted: **BRUNT Workwear** (strong accept, genuine graph gap), **Drew's
Boots**, **Bareline**, **SeaVees**, **Naked & Famous Denim**.

---

## 4. The architecture, as it now stands

```
need_generator ──> brand_gate.select_brands  (≤6 curated brands, IDF-ranked)
                        │
                        ▼
                 router.resolve_shop_gids     (∩ the 65 GID-carrying rows → mean 2.73)
                        │
        ┌───────────────┴───────────────┐
        ▼                               ▼
  Catalog tier 1                  SerpAPI / tier 2
  shops=[gids]                    (soft OR-filter, or open)
  ships_to:{US} enforced          NO geography constraint
        │                               │
        └───────────────┬───────────────┘
                        ▼
              engine._apply_taste_sourcing
              sort: (-taste_tier, not in_graph, retailer_rank, i)
                        │
                        ▼
              feed._gate_offgraph_pool        ← G1: hard gates DROP, score DEMOTES
                        │
              feed._rotate_picks  →  [:per_need + reserve_per_need]  (cut to 3)
                        │
              feed._reserve_offgraph_slot     ← B4: last reserve slot
                        │
                        ▼
              feed_blend.assemble_blend       ← B7 max_per_brand (STANDALONE ONLY)
```

**The look path is separate** and this matters constantly:
`looks_resolver.resolve_look` → same `runner.run_spec` engine → but `per_role=1`, no brand cap of
any kind, and `feed_blend._admit` never sees look items (`feed_blend.py:861-889`: what crosses the
boundary is dedup and only dedup). Looks are **a third of a blended drop**.

---

## 5. Key files

| file | what to know |
|---|---|
| `services/mart/harness/admission.py` | **New.** The positive admission bar. `hard_gates()` (impossibilities) and `admit_offgraph()` (hard gates + score). `merchant_breadth()` is cross-need and computed once in `build_feed`. |
| `services/mart/retrieval/router.py` | `resolve_shop_gids` — the intersection that causes the concentration. |
| `services/mart/retrieval/catalog_retriever.py` | Branch A/B, the dual call, brand-count thinness. **`kept = kept + fresh` at :385 is why graph rows lead the pool** (see §6). |
| `services/mart/harness/feed.py` | `_gate_offgraph_pool` (G1), `_reserve_offgraph_slot` (B4), the `[:3]` cut at `_rotate_picks`. |
| `services/mart/harness/engine.py` | The sort key, `_candidate_score`, `_retailer_rank`, `_resolve_toward_register_scores` (H2). |
| `services/mart/harness/brands.py` | `resolve_brand` + the tier-1 Catalog exemption and its `KNOWN_RETAILERS` narrowing. |
| `services/mart/harness/looks_resolver.py` | Look path. Brand resolution (S1c) and hard gates run after `_apply_source_quality`. |
| `mart_mcp/server.py` | `RETRIEVAL_PRESETS` + `retrieval_preset` on `feed`/`blended_feed`. |
| `services/fashion/data/register_lexicon.jsonl` | **Curated data, Marcus's lane.** Five registers. The ceiling on H2. |

---

## 6. Failure catalogue — the shape this thread kept finding

Every one of these was a mechanism whose premise was not true of the data it ran on. Expect more.

1. **The reserve slot that had nothing to reserve.** B4 was first written at
   `feed_blend._admit`, where the pool has already been sorted graph-first and cut to 3. Moved to
   `feed.py`, against the pre-cut pool.
2. **The tier-1 exemption.** `resolve_brand` skips gated Catalog rows because "the merchant is
   structurally known" — which silently reads *known to be the maker*. Kith is a curated row with
   its own GID that legitimately sells Nike, Vans and Arc'teryx. A Nike Dunk shipped branded Kith
   and was wrong in four places at once.
3. **Two whitelists that were exact complements.** `looks_resolver._summary` kept
   rating/reviews/price_amount and dropped engine/seller_domain; `feed_blend.look_to_feed_entry`
   did the reverse. Nothing survived both — while a comment on the first asserted it was "a true
   mirror of feed._flat".
4. **The geography gate that cannot fire.** Built, unit-tested, and inert in production:
   `seller_domain` on a SerpAPI row is `_host(product_url)` and `product_url` is the *Google
   Shopping* link. The test passes because it hands the gate `valmontwear.nl`; production hands it
   a Google host. **Still open.**
5. **A blocklist gating an open population.** B4's first bar was `_retailer_rank == 0` — "not on a
   list nobody has updated". Replaced by a positive bar after CD's Valmont labelling.
6. **The comment that outlived its blocker by two months.** `floor` gate-mode was unassigned on a
   note saying the grader was circular — written the same day the commit that de-circularized it
   landed. Nobody re-read the weights table because the prose was specific.
7. **The sort key that had nothing to sort on.** G0 measured 649 candidates: **not one above tier
   0**, and 92% tied at `retailer_rank` 0. Both other scoring axes are graph-keyed, so an
   off-graph candidate scores 0.0 by construction. The winner was whoever held `i = 0` — and `i`
   is the pool order, which `kept = kept + fresh` makes graph-first. **Membership was not
   outranking merit; there was no merit signal to outrank.**

**Verification discipline that earned its keep:** every behavioural change was re-run with the
change reverted and confirmed failing. That caught a `build_feed` wiring gap (four unit tests all
passed with the call site deleted), an admission bar that admitted white-label storefronts because
first-party was weighted at exactly the threshold, and a `_is_first_party` substring test that
rejected genuine first-party brands (`ostryaalpine` ⊄ `ostryacom`).

---

## 7. Corrections to earlier artefacts — read before trusting a number

- The published audit artifact says **86%**. The instrumented re-run of the same config reads
  **89%**; the 86% was computed through `resolve_brand`, which under-attributes graph brands ~31%
  of the time on the gated path. The true share was always *higher*.
- The artifact's §7 says tier2-off would give "equal or higher" graph share. Measured: **97%**,
  and for a mechanism opposite to the one stated. Ungated tier 2 was the single largest source of
  off-graph supply.
- Board 20's numbers predate S1. Board 36's "the binding constraint is merge order, not the sort
  key" was **half right** — neither is; nothing scores (§6.7).
- Board 34 said removing `not in_graph` only moves a corner case. True in letter, wrong in
  weight: that case is 43% of pools.

---

## 8. LIVE WORK — the rationale/product mismatch workstream

**Status: Step 0 proposed at board id 42. CD ruled it higher priority than anything remaining in
the diversity thread. NOT STARTED — awaiting CD's go on S0a–c.**

### The finding (CD, board 41)

Products contradict their own rationale text at a high rate, **and it is pre-existing, not a
regression.** CD ran ava under the production preset as a control: **4 of 7 mismatched** in
production, 5 of 7 under diversity. Examples:

- "fine merino crew in oatmeal" → Kotn **CHUNKY** Wool Crewneck
- "clean structured **COAT**, camel" → Buck Mason Rider **JACKET**, Coastal Bluff
- "**CREAM** wide-leg" → Frankie Shop Wide Trousers, **BROWN**
- "**THIN** tan leather belt" → A.P.C. The **WIDE** belt

### The seam — OBSERVED, exact

The rationale is written **before any product exists** and is never revisited.

```
need_generator._to_spec:1201   rationale=(d.get("rationale") or "").strip()   ← LLM, pre-retrieval
feed.py:824 / :954 / :971      "rationale": need.rationale or None            ← copied verbatim
(nothing re-reads it anywhere)
looks_resolver.py:202          rationale=role.eura_pov                        ← authored, pre-retrieval
```

**Why it is structural.** A generated need carries `constraints={"currency": "USD"}`
(`need_generator.py:1198`) — that is the entire constraint set. So "camel", "thin", "fine merino"
live in exactly two places: the **query** (a retrieval bias) and the **rationale** (a promise to
the user). In no constraint at all. The gap between a bias and a promise is the defect.

The look path is explicit that colour is deliberately *not* a hard constraint
(`looks_resolver.py:17-24`) — sound on its own terms, since hard-filtering colour empties pools.
What was never decided is that the rationale should keep promising the attribute the filter
declined to enforce.

### Proposed Step 0 (board 42)

**Four mismatch classes**, split by whether they are judgeable deterministically *today*:

| class | example | deterministic? | existing machinery |
|---|---|---|---|
| garment class | coat → jacket | **yes** | `guard.classify`, `canonical_garment` |
| colour | camel → Coastal Bluff | **yes** | `color_match`, `COLOR_FAMILY` |
| silhouette / cut | thin belt → wide | no | none — `matches_attribute` is the right matcher, no terms authored |
| fabric / weight | fine merino → chunky | no | none |

Report deterministic and judged rates **separately** — never averaged into one number.

- **S0a** — instrument, no behaviour change. Per card: rationale, query, product title/extensions/
  brand, per-class verdict `{match, mismatch, unknown}`. **`unknown` is first-class** — a title
  with no colour word cannot be judged, and scoring that as a match is how the colour filter got
  its reputation.
- **S0b** — six personas × both arms. CD's ava control suggests the arms are identical; this makes
  it six-persona.
- **S0c** — rate per class, per **surface** (standalone vs look), per arm. Split by surface because
  looks carry hand-authored `eura_pov` and standalone carries LLM copy — two generators, plausibly
  two rates, and one number would hide it.

**Statistical honesty:** production 4/7 vs diversity 5/7 is a one-card difference on n=7. State
the rate with its n; do not compare arms until the sample supports it.

### Not proposed yet — the fix

Three shapes, very different costs:
1. constrain retrieval to the promised attributes (can empty pools — the reason colour was
   unconstrained in the first place);
2. re-write the rationale after selection from the product that actually arrived;
3. soften the rationale to stop promising unenforced attributes.

**(2) is the only one that cannot empty a pool, and it is the one that touches coaching voice —
Marcus's call, not CC's.** Choosing before the per-class rates are known would be designing
against an assumption.

### Folded into this workstream (CD ruling)

- **Duplicate need filling two slots.** cole shipped `gen_boots_4` twice (Keen and Ariat, identical
  rationale on both cards); theo shipped `gen_trousers_4` twice. Two of three personas.
- **Accessories collapse to junk tier.** theo's old-money look, otherwise $84–194, got a $14
  JCPenney watch via modesens — the judge scored it 4/10 and called it costume jewellery.

Both are visible in the same instrumentation: record `need_id` and source tier per card.

---

## 9. Open items NOT in the mismatch workstream

| item | owner | notes |
|---|---|---|
| **Register lexicon coverage** | **Marcus** (curated data) | Five registers, all rugged/athletic/outdoor. Of six personas exactly **one** resolves. Nothing for streetwear, old-money, minimalist, tailored. **This is the ceiling on H2**, pinned by `test_coverage_is_bounded_by_the_authored_lexicon`. Each row is `{register, triggers, tokens}`; the existing five show the standard — every token grounded in an observed title, with excluded false positives and why. |
| **Women's looks** | founder | None authored. Ava ships 7–8 cards instead of 9, 100% graph share, `need_widening` fires with `still_short 2`. Geometry, not a bug. |
| **SerpAPI geography gap** | scoped, not urgent (CD ruling) | §6.4. Fix is retriever-level: get the merchant domain onto the row earlier. Do **not** build a stopgap — (1) reintroduces the completeness risk, (2) is unaffordable, (3) is dishonest. |
| **A declared rejection was violated** | unassigned | theo rejects streetwear + logos; his minimalist look shipped Valabasas sneakers. The judge flagged it independently. |
| **SHEIN is a steer brand** | **Marcus** (curated data) | `shein` is a real graph row, tier entry, `best_categories` includes `denim`, `taste_directions` includes `streetwear`. The gate selects it correctly by its own rules; `classify_source` returns `low_credibility` and the ship config drops it. Products never ship, but it eats one of six steer slots. Row should be removed or gate-moded. |
| **`_parse_taste` lane collapse** | **Marcus** (taste vocabulary) | marcus and cole resolve to identical tags (`{outdoor, workwear}`) and select **identical brand sets in all 27 categories** — Jaccard 1.00. jules resolves to `[]`. Any cross-persona metric is measured on a contaminated population and will under-move regardless. |
| **Catalog partner quota** | **Wahab** | Nothing discoverable in the repo. The client documents ~1.8 calls/sec, `_MIN_INTERVAL_SEC = 0.55`, process-wide because Shopify's limit is per **account**. |
| **Concurrent-load gate for B3** | not run | 1.45× Catalog volume against one process-wide bucket. Single-user 429 counts do not clear it. Mitigated by the measured fact that call volume did **not** rise (103 in every arm). |
| **B6 — floor gate-mode** | unblocked, not done | `brand_gate_filtered_sourced` is now in `record_fixture._CONFIGS`, so the arm is recordable. Needs a billable fixture record pass first. |

---

## 10. How to run things

```bash
cd backend

# tests — the diff-relevant set for this workstream (390 pass)
.venv311/bin/python -m pytest tests/test_mart_feed.py tests/test_mart_harness.py \
  tests/test_looks_resolver.py tests/test_catalog_retriever.py tests/test_catalog_router.py \
  tests/test_mart_mcp_presets.py tests/test_mart_frozen.py tests/test_mart_surface.py \
  tests/test_mart_r5_pass_c.py tests/test_mart_r5_pass_e.py -q

# NEVER run the full ~5,500-test suite as a routine check (40 pre-existing pollution failures)
```

**Live drops.** The instrumented runner used throughout lives in this session's scratchpad and is
not in the repo; re-create it or drive `mart_mcp.blended_feed` directly. The pattern:

```python
os.environ["EURA_CATALOG_DUAL_CALL"] = "on"   # etc. for each flag
mart = build_mart(get_persona(pid).profile("cold"), resolve_links=False, diagnostics=True)
await mart.ensure_feed()
```

**Through the MCP** (what CD uses): `blended_feed(persona_id=..., retrieval_preset="diversity")`.
`"production"` is the control and is **not** "no flags" — Railway has `EURA_CATALOG_TIER2_UNGATED`
ON (confirmed by Wahab 2026-08-27; `EURA_CATALOG_MIN_SURVIVING` is unset, so the code default of 3
applies and the count-based thinness fallback has been silently active all along).

**⚠️ RESTART THE MCP** after any merge or CD measures old code and gets a null result.

Use **`blended_feed`, not `feed`** for anything about off-graph brands — roughly half of them land
in looks, which `feed` under-samples.

`/health` on `api.eura.style` now reports the live retrieval config, so "which config was that
measured under" cannot recur.

Last labelling drops: `evals/h2_drops_20260828.txt` (six personas, off-graph marked `*`, 22
distinct off-graph brands listed at the end).

---

## 11. Hard constraints — do not violate

- **Curated data travels alone.** `brand_graph.jsonl`, `entries.jsonl`, `register_lexicon.jsonl`,
  `rejection_lexicon.jsonl` are committable only from a `brand-graph-update-*` /
  `knowledge-rules-update-*` / `rejection-lexicon-update-*` branch, enforced by
  `.githooks/pre-commit` + a CI job. **CC does not author curated data.**
- **Never weaken** the silhouette guard, taxonomy filter, legitimacy filter or the P2P
  junk-resale hard drop. The whole widening rides on those holding.
- **Every step gets its own flag, default off, independently revertable.** Do not bundle.
- **Do not manufacture the metric.** The reason `(a)+H1` was not shipped despite hitting the
  target band: it moves graph share by choosing a different arbitrary winner at `i = 0`, which
  changes the number without improving the feed. CD endorsed refusing it (board 39).
- Coaching layer untouched.

---

## 12. Standing measurement rules

- Frozen `compare_engines` is the primary path — live runs have ~0.013 drift, the size of the
  effects measured. **But there is no taste fixture that survives a retrieval change**:
  `build_taste_prompt` embeds the top-3 products' brand/price/source, so any reordering misses it
  and the 0.40-weight axis silently drops to `applicable=False`. Freeze **search** per arm, grade
  **taste live**.
- `compare_engines` now reports `coverage.comparable` — reject any comparison where the applicable
  axis sets differ.
- Record fixtures **per arm, after the arm is built.** `_call_key` includes `brands`, so an arm
  that changes the brand list cannot reuse the control's fixture. "n=1 for free" is withdrawn.
- Report A5 cross-persona Jaccard **with marcus/cole collapsed** and jules flagged (§9).
- Resolve brand membership against graph **names/aliases/slugs**, not `resolve_brand` alone —
  31% under-attribution on the gated path.
