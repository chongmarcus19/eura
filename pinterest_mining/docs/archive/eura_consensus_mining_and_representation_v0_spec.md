# Eura — Consensus Mining + Representation (v0 build spec)

> **For:** Claude Code. **Scope:** two pieces only — (1) **contrast-query mining** that lets us
> read what's actually *conditional* on what, and (2) the **consensus representation** (the "WHAT
> block") that feeds Eura at coaching time. Founder-side pipeline + runtime data, not a user feature.
>
> **Status:** the repo `«confirm»` pass is DONE — **facts are applied inline below; build directly
> from the body.** A human-facing **Decision Log** at the end explains *why* (do not build from it).
> Do not invent field names; the real ones are stated inline.
>
> **The two invariants a builder must not violate:** (1) **support is counted in *distinct support
> units* (deduped images), never pins, never boards** — and the hedge ceiling is **"usually," never
> "almost always," in v0** (§1.3, §2.3). (2) **Consensus is always voiced as the pushable-against
> common move, never the answer** (§2.5, hard requirement).

---

## 0. Why this exists (one paragraph)

Consensus is Eura's **floor** (the *WHAT* — how things are actually worn), not its moat. It must be
(a) **conditioned on the real driver**, not on whatever was baked into a search query, and (b) voiced
as a **frequency/default**, never a hard rule or a verdict. Positive-only mining (settled) cannot
tell us what a condition *changes* from a single cell — so we mine **contrast pairs** and read the
**delta**. The output is a compact, hedged, facts-only block the runtime can drop into Haiku's prompt
cheaply.

**Explicitly out of scope / deferred (do not build):** the item-item compatibility graph; any outfit
*assembly* or multi-hop traversal; the Taste Ledger write/read path; a full rewrite of the knowledge
selector; outbound-source-link capture (the deferred independence upgrade — see Decision Log D1).
This spec *depends on* the consensus channel existing (see §4) but does not implement it.

---

## PART 1 — Contrast-query mining

### 1.0 Step 0 — fresh contrast re-mine (HARD PRECONDITION — blocking, code-enforced)

**This is a blocking precondition, not context** — it's the one error that fails *silently*. The
**legacy 29 observations are a single, non-contrast query** (`men streetwear summer outfit`); neither
cell of any contrast group exists in them, so running driver-ID against them yields a
**green-looking result that means nothing.** → **Enforce in code:** driver-ID (§1.4) **raises** unless
every input observation is tagged with a `cell_id` belonging to a real `contrast_group` mined under
§1.2 — attribution on legacy/single-cell data must be *impossible*, not merely discouraged (it does
**not** return an empty pass). **All cells in §1.2 must be mined fresh.** Target
**`PINS_PER_CELL_TARGET` ≈ 25–30 raw pins per cell** so that, after exact-hash + pHash dedup (§1.3),
each cell still clears the **≥ 6 distinct support units** floor that driver-ID requires (§1.4). v0
driver-ID **fires rarely by design** — that's the safe error, not a bug.

### 1.1 The problem this fixes

We mined *"streetwear → finish with retro sneakers + visible white socks"* from one query. But the
query was `men streetwear summer outfit` — **"summer" pre-loaded shorts into the result.** The real
condition is `streetwear + shorts` (bare ankle → visible sock); with trousers the sock disappears. A
single positive cell cannot reveal this. **Contrast pairs can.**

### 1.2 `cells.csv` becomes structured, not free-text

Replace natural-language seed strings with **structured cells** where each condition is an explicit
column, plus a generated query. This makes confounds visible and contrast pairs declarable.

```csv
cell_id,contrast_group,contrast_axis,aesthetic,bottom_type,gender,query_string
c001,g_bottom_01,bottom_type,streetwear,shorts,men,"men streetwear shorts outfit"
c002,g_bottom_01,bottom_type,streetwear,trousers,men,"men streetwear trousers outfit"
c010,,,business_casual,,men,"men business casual outfit"
```

Rules for cell construction:

- **A `contrast_group` is a set of cells identical on every condition EXCEPT `contrast_axis`.** The
  delta in observed attributes across the group is **axis-conditional-on-the-query-population** — the
  contrast controls the query *token*, not the whole population each query induces, so it *reduces*
  confounds, it does not eliminate them (the founder-vetting sample, §1.5, over-weights non-mechanical
  attributions, which is where residual confounding bites).
- **`query_string` must not contain words that imply a held or varied condition.** `summer` implies
  shorts; `going out` implies eveningwear. Lint for this (§1.5).
- **Empty condition column = unconstrained on that axis → a MARGINAL cell** (collect frequency only;
  it **cannot** attribute drivers — nothing varies). A natural query like "leather jacket with jeans"
  is a marginal cell: great for "how is this combo worn," useless for driver-ID. Keep this explicit.
- **Driver-ID requires a contrast group** (≥2 cells varying exactly one axis), not a marginal cell.

**Canonical condition vocab (confirmed against Stage A):**
- `aesthetic` ∈ `{minimal, old-money, coastal, smart-casual, classic-tailored, streetwear,
  workwear-utility, athleisure, preppy, y2k, techwear, bohemian, other/unsure}`.
- `bottom_type` is **derived** (not a Stage A field) from the `role:bottom` garment's free-text `type`
  via the canonicalizer (§2.2.1): e.g. "cargo shorts"/"jorts" → `shorts`; "wide trousers" → `trousers`.

### 1.3 Mining run (per cell)

1. For each cell, run `query_string` through the Pinterest adapter (Kimi WebBridge) → pins.
2. Stage A (existing) → one **observation** per pin. Real fields (confirmed): `garments[] {role, type,
   fit, color, pattern, details}`, `proportion`, `color_palette`, `footwear_summary`, `aesthetic_tags`,
   `extraction_confidence`, `source {item_id, item_url, image_url, image_content_hash, captured_at}`.
   (`board_id` exists in `source` but is **always null** in search mode — do not use it.)
3. Tag every observation with its `cell_id` (and therefore its conditions). Persist raw.
4. **Support is counted in distinct SUPPORT UNITS — never pins, never boards.** A **support unit** =
   one image after **dedup collapse**: exact `image_content_hash` **then** **pHash** near-dup collapse
   (§2.2). Exclude `extraction_confidence: low` from support counts (may still inform candidates).
   *(Honest limit: a support unit is still "one distinct photo," not "one distinct source" — a single
   campaign with 9 different shots survives as 9 units. That's why the hedge ceiling is capped at
   "usually" in v0; see §2.3 and Decision Log D1.)*

### 1.4 Delta reading (driver attribution) — the core new logic

For each `contrast_group`, for each (slot, canonical-subtype) observed in any cell of the group:

- `support_frac = (support units in the cell showing the subtype) / (support units in the cell)`.
- **Gate (both must hold) before any attribution:**
  - **Both cells have ≥ 6 distinct support units.** Below that, downgrade the group to marginal cells
    (frequency only, no driver-ID).
  - **The two cells' Wilson 95% intervals on `support_frac` do NOT overlap.** `DELTA_MIN` operates on
    **interval bounds**, not point estimates — a 5/9-vs-1/9 point split (Δ=0.44) whose Wilson
    intervals overlap is **noise, not a driver.**
- If gated-in: **attribute = driven by `contrast_axis`** (record direction). Otherwise: **stable** (if
  present in both with overlapping intervals) or **insufficient** (if a cell is under-supported).

Worked check (must reproduce on a **fresh** §1.0 re-mine): in `g_bottom_01`, `visible_white_crew_sock`
shows high `support_frac` in `c001 (shorts)`, low in `c002 (trousers)`, both cells ≥6 units, and
non-overlapping Wilson intervals → **driver = bottom_type = shorts.** (Acceptance test §5.1.)

Output per attribute: a derived `driver` (axis + direction) or `driver: none`, with contrast evidence
(both `support_frac`, both Wilson intervals, both support-unit counts) attached.

### 1.5 Guards

- **Query-confound lint:** reject/flag any `query_string` containing tokens not in the cell's condition
  columns, from a maintained stop-list (`summer, winter, going out, beach, gym, …`).
- **Sampled vetting (not a gate):** per batch, surface a **random `N` (default 15)** induced
  attributions for founder review → running **misattribution rate**. **Over-weight non-mechanical
  attributions** in the sample (mechanical ones like bare-ankle→sock self-justify; the rest are where
  residual confounding hides). A spiking rate is the early warning that driver-ID is drifting.
- **Positive-only holds:** a contrast cell is a *different positive query*, not a negative-edge miner.
  We never store "X doesn't go with Y"; we read absence-in-the-other-cell as a frequency delta.

---

## PART 2 — Consensus representation (the WHAT block)

### 2.1 Three layers (only the third ever enters the prompt)

| Layer | Contents | Form | Touches Haiku? |
|---|---|---|---|
| **Cold store** | raw observations + induced distributions + contrast evidence | JSON / relational | **No** |
| **Warm index** | consensus lines keyed by `(aesthetic, slot, [driver conditions])` | **precomputed, in-memory** | No (lookup only) |
| **Hot block** | ≤3 compiled, hedged, facts-only lines for the in-play scope | NL text | **Yes** |

JSON is correct for the cold store and **forbidden in the prompt** — token cost + parse burden + it
reads as data, not knowledge.

### 2.2 Consensus data model (cold store)

Shape consensus as **(scope × slot → subtype frequency)**, where **scope = aesthetic + any proven
driver conditions** (§1.4), and each row carries the **co-occurring slots** that define it (per the
brown-slacks point: business-casual-ness lives in slot *relationships*, not one garment's attributes).

```json
{
  "scope": { "aesthetic": "streetwear", "drivers": { "bottom_type": "shorts" } },
  "slot": "footwear",
  "distribution": [
    { "subtype": "retro_sneaker", "support_frac": 1.0, "support_count": 9,
      "wilson_low": 0.70 }
  ],
  "co_occurring": ["shorts", "visible_white_crew_sock"],
  "support_units": 9,
  "source_units": ["<image_content_hash>", "..."]
}
```

Slot/role enum (confirmed): `base_layer | mid_layer | outer | top | bottom | footwear | headwear |
accessory`.

#### 2.2.1 Subtype canonicalizer (first-class component — has its own acceptance test)
Every slot subtype is free-text-derived (`footwear_summary` → "retro sneaker" / "retro sneakers" /
"vintage runner"; `bottom_type` from garment `type`). **Without canonicalization, `support_frac`
fragments and attributes mis-hedge or drop.** Build **one** canonicalization layer over **all** slot
subtypes: a controlled vocab + a fallback bucket for unmappable terms (logged, never silently merged).
This sits on the critical path of §1.4 and §2.3 — acceptance test §5.7.

### 2.3 Compile step (offline batch: distribution → hot line)

Deterministic function, re-run on every re-mine. **Maps frequency → a hedge word, gated by support
count, using the Wilson lower bound (not the raw point estimate) for the tier lookup.**

```
compile_line(scope, slot, distribution, support_count) -> str
```

**Hedge ladder (n-gated; tier lookup uses `wilson_low`):**

| `wilson_low` | units ≥ 8 | units 4–7 | units 2–3 |
|---|---|---|---|
| ≥ 0.80 | **usually** *(capped — see note)* | usually | usually (thin) |
| 0.55–0.79 | usually | usually | sometimes |
| 0.35–0.54 | often | sometimes | sometimes |
| 0.15–0.34 | sometimes | sometimes | — (drop) |
| < 0.15 | rarely | — (drop) | — (drop) |
| < 2 units | — drop entirely — |

> **v0 hard cap (Decision Log D1):** **"almost always" is DISABLED in v0** — the top tier ceilings at
> **"usually"** regardless of count, because a "support unit" is a distinct photo, not a distinct
> *source*, so high certainty isn't earned. "almost always" is re-enabled only once outbound
> source-domain independence is captured (deferred).

Compiled line format — `scope [units · hedge]: slot subtype(s)`:

```
streetwear + shorts [9 · usually]: footwear retro sneaker, visible white crew sock
business casual [22 · usually]: bottom dark jeans, chinos, slacks
```

**Facts-only invariant (enforced by a lint, not a guideline):** a compiled line may contain only
{scope tokens, slot names, subtype/color tokens, hedge words, connectors `+ , ;`}. **Reject any line
containing mechanism/causal vocabulary** — `because, elongates, flatters, signals, originated, pops,
slimming, popularized, …`. The *why* never lives in the WHAT block (see §3).

### 2.4 Hot-block assembly (runtime)

At a coaching turn:

1. Resolve scope: detected aesthetic + in-play items/slots + any driver conditions present in the turn.
2. Fetch candidate lines from the **warm index — a precomputed in-memory lookup, NOT a query-time DB
   round-trip** (Postgres per turn is a TTFT regression).
3. **Rank by `support_count × scope-specificity`; take top `K` (default 3).** The cap is a
   **salience/latency** budget, not just tokens — more co-equal grounding lines flatten Haiku toward
   generic output and grow TTFT.
4. Render into `consensus_block` by **copying the `brand_graph` parallel-channel pattern**
   (confirmed): a detector → `render_*_section_body` → its own `CONSENSUS_SECTION_TEMPLATE`,
   interpolated at **`prompts/eura_coaching_system.py:1064`** alongside `fashion_knowledge_block +
   brand_graph_block + sourced_block`. It has its **own selector**, so it does **NOT** compete for the
   editorial `select_knowledge` slots.

**Latency budget (hard):** consensus assembly (steps 1–4) must add **< 15 ms** to the turn and perform
**no DB I/O on the hot path.** Coaching model of record = **Claude Haiku 4.5** — budget against it.

### 2.5 Voicing contract — HARD REQUIREMENT

Consensus is presented as **the common move the user can push against, never the answer.** A "how
everyone wears it" channel structurally pulls toward the **conformity the taste-first moat is built
against** — this framing is the single thing keeping the floor aligned with the moat, so it is a
**hard requirement, enforced, not a guideline.**

> "Most streetwear-with-shorts looks finish with retro sneakers and a visible white sock — want to
> lean into that, or go cleaner?"

(A user's "no, cleaner" is the first Taste-Ledger signal — but the Ledger itself is out of scope here.)

---

## PART 3 — The WHY gate (governs how the represented data is used)

The block carries WHAT. The WHY is generated at turn-time and must be gated into **three lanes**:

- **Entailed / visual → generate freely.** Follows from the WHAT already in context ("with shorts you
  see the sock"). Restating co-occurrence.
- **World-fact → ground or stay silent.** Origin, lineage, designer/era attribution, anatomical
  claims ("elongates the torso"), cultural history. Falsifiable; the model can be confidently wrong.
  Must map to a retrieved **editorial knowledge-layer** entry, else **suppressed.** (Eura's
  streetwear-cultural entries already fire well — extend that path, don't generate around it.)
- **Aesthetic judgment → voice as owned opinion.** "I think this reads sharper." Neither fact nor
  connective; spoken as Eura's taste, not asserted as truth.

**Discriminator** (use this, not "logical vs cultural"): *could a knowledgeable human catch this as
wrong without looking at the pins?* Yes → world-fact lane (ground or drop). No → entailed lane.

**Runtime gating:** WHAT block always; grounded-WHY retrieved iff a backing entry exists; if absent,
the turn is **capped at WHAT + entailed connective.** **Eval rule:** any world-fact claim not backed
by a stored editorial entry = **turn-level fail.**

---

## PART 4 — Dependencies & ordering

- **Depends on** the consensus channel existing as its **own section with its own selector** (the
  `brand_graph` pattern, §2.4). **It does not exist yet — that is a prerequisite**, not part of this
  spec.
- **Do NOT reuse `services/compatibility.py`** (confirmed): it's the per-user, closet item-instance
  `item_compatibility` table — a different model from this population-level subtype-frequency store. A
  separate consensus store is correct.
- **Sequencing:** this is the **floor**; the Phase-1 baseline put **F1 (Taste Ledger learning — the
  moat)** and **F3 (selector audit)** ahead of it. This work can be built in parallel, but **must not
  reach users (value-test/ship) before F3** (clean baseline), and **§2.5 is non-negotiable.**
- Build order within this spec: **1.0 re-mine → 1.2–1.4 (mining) → 2.2 (+2.2.1 canonicalizer) → 2.3
  (compile) → 2.4 (hot block) → 3 (WHY gate).** §1.5 guards land with §1.

---

## PART 5 — Acceptance tests (run on the simulated harness; no real users needed)

1. **Driver-ID (mining):** on a **fresh** `g_bottom_01` re-mine (§1.0), `visible_white_crew_sock`
   attributes to `bottom_type=shorts` — both cells ≥6 support units, non-overlapping Wilson intervals.
   Pass = correct driver + evidence stored. (Expect driver-ID to fire **rarely**; that's by design.)
2. **Confound lint:** a seed containing `summer` (not a cell condition) is flagged.
3. **Hedge gating + cap:** a high-frequency subtype at 9 support units compiles to **"usually" — and
   NEVER "almost always"** (the tier is disabled in v0); the same ratio at 3 units → "usually (thin)";
   < 2 units drops. *(This and test 7 assert the same invariant from two directions.)*
4. **Facts-only lint:** a compiled line containing "because/elongates/popularized" is rejected.
5. **Hot-block cap + latency:** assembly returns ≤ 3 lines and performs no DB I/O on the hot path.
6. **WHY gate:** a planted world-fact with no editorial backing is suppressed; an entailed connective
   is allowed; eval flags the unsupported world-fact as a turn fail.
7. **Independence cap (the photoshoot test):** feed one repeated photoshoot (N near-dup + same-shoot
   variants); after exact-hash + pHash collapse it must **NOT** compile to "almost always" (the tier is
   disabled) and the near-dups must collapse so support_count reflects distinct photos, not raw pins.
8. **Canonicalizer:** "retro sneaker" / "retro sneakers" / "vintage runner" collapse to one subtype;
   an unmappable term lands in the fallback bucket (logged), not silently merged.

---

## PART 6 — Tunable constants (resolve at build; defaults given)

`DELTA_MIN` (0.4, **on Wilson interval bounds**) · `MIN_UNITS_PER_CELL` (6) · vetting `N` (15) ·
hot-block `K` (3) · support-unit n-gates (8 / 4 / 2) · `PINS_PER_CELL_TARGET` (25–30 raw → ≥10–12
post-dedup) · pHash Hamming threshold (tune; start ~6/64) · latency budget (< 15 ms).

---
---

## Decision Log (human-facing — the body above is authoritative; this is *why*)

> Build from the body, not from here. These record the reasoning so future edits don't relitigate.

- **D1 — support unit = distinct deduped image; "almost always" disabled in v0.** `board_id` is
  0/29 (search mode never captures it) and `item_url`/`image_url` are single-domain
  (`pinterest.com` / `i.pinimg.com`) — so there is **no source-independence signal** available. A
  byte/pHash-deduped image is "one distinct photo," not "one distinct source"; one campaign of 9 shots
  survives as 9 units. So the hedge ceiling is capped at **"usually."** **Deferred upgrade:** capture
  the pin's **outbound source link → distinct source domain** (the correct independence unit — better
  than `board_id`, which wouldn't catch one-campaign-many-photos; ~same adapter cost). That upgrade
  re-enables "almost always." **`board_id` is explicitly not pursued.**
- **D2 — dedup is exact-hash → pHash (in v0), never CLIP/semantic embeddings.** pHash collapses
  re-encodes/re-crops of the same photo; CLIP at ~0.9–0.95 would collapse *genuinely different* similar
  outfits and destroy real evidence. (Semantic embeddings are a separate "cluster similar looks"
  feature; pgvector exists if wanted.)
- **D3 — driver-ID is interval-gated (Wilson + ≥6/cell), not point-estimate.** Point deltas at n≈9 are
  noise; v0 driver-ID fires rarely by design.
- **D4 — `compatibility.py` is a different (per-user, closet) model — separate consensus store is
  correct.** Aside: it's closet-based, and Eura is taste-first/no-closet — its own live value is a
  separate question for Marcus.
- **D5 — the consensus channel mirrors `brand_graph`** (own detector + section at
  `eura_coaching_system.py:1064`), so it doesn't compete for the editorial `select_knowledge` slots.
- **D6 — §2.5 (pushable-against voicing) is the moat-alignment guard** and is therefore a hard
  requirement, not decorative.
- **D7 — sequencing:** floor sits behind F1 (moat) + F3 (selector); parallel build OK, but no
  user-facing value-test before F3.
