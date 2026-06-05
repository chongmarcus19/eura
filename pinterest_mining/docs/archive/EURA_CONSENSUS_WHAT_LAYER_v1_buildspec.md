# Eura — Consensus WHAT-Layer (v1 build spec for Claude Code)

> **For:** Claude Code. **Supersedes:** `eura_consensus_mining_and_representation_v0_spec.md` for this
> workstream. **Build from this body.** Where this doc and v0 disagree, **this doc wins** — v0's
> contrast/driver half is cut (see §0.2). The v0 Decision Log is still useful as *why* context, but do
> not build from it.
>
> **What this is:** an **internal, founder-side knowledge layer** that tells Eura *what is commonly worn
> with what*, scoped by gender + aesthetic + occasion, so the coaching model can assemble **taste-relative
> outfits at turn time**. It is the **WHAT floor** — grounding the model reasons over, never a script the
> model recites. The file is **never shown to the user and never spoken verbatim.**
>
> **The two hard invariants:**
> 1. **Support is counted in distinct support units (deduped images), never pins.** Hedge ceiling is
>    **"usually," never "almost always"** in v1 (no source-independence signal yet — §5.3).
> 2. **The compiled artifact is internal palette, not output.** The coaching model uses it to ground
>    assembly; it is never quoted to the user (§9, hard requirement).

---

## 0. Scope — what to build, what to cut, what to leave dark

### 0.1 BUILD (this spec)
The full **mine → compile → store → serve** path for **marginal consensus**: per-scope and per-anchor
slot-frequency distributions, multi-source, internal JSONL artifact, boot-loaded into an in-memory dict,
served via **depth-1 lookup** (one hop: an anchor/scope → its per-slot ranked subtypes).

### 0.2 CUT — do **NOT** build (these were v0's driver half; all moot now)
- **Driver-ID / delta attribution** (v0 §1.4) — entirely.
- **`contrast_group` / `contrast_axis`** as a required mining mechanism.
- **Aesthetic-matching across contrast cells**, and the **Wilson interval-overlap gate**.
  - Keep the **Wilson *lower bound*** — but only as the **hedge-tier input** (§5.2), not as a driver gate.
- **The §1.0 driver-ID precondition** (the "raise unless every obs has a contrast `cell_id`" guard).
- **Decision-Log items D8–D11** from the contrast-run-001 memo — they only fix driver-ID, which is gone.
- **Walking / multi-hop traversal / outfit assembly** — the pipeline never chains hops or stores
  combinations. Coherent full looks are assembled **by the coaching model at turn time** (§9), not here.
- **Conjunction rows** — never mine or store frequencies of multi-item combinations
  (`{jacket + tee} → bottom`). Sparsity wall; not mineable. Single-anchor + scope only.

### 0.3 BUILD-BUT-DARK (build + unit-test, behind a flag, NOT wired into a live turn)
- **Hot-block assembly** (§8): build it, test it, but do not call it from the live coaching path.
  Wiring happens *after* the baseline is stable (separate commit, by Marcus).
- **WHY-gate** (v0 Part 3): **stub only.** It consumes baseline coaching behavior that isn't ready.
  Build the WHAT path first; leave a clearly-marked stub.

### 0.4 DO-NOT-TOUCH (ownership / high-risk — see §10)
- `backend/prompts/eura_coaching_system.py` — **Marcus is sole owner. Claude Code must not edit it.**
  Build the consensus section as a **standalone module**; Marcus adds the one-line interpolation himself.
- `backend/controller/mira_controller.py` — **no controller surgery.** Hook via the parallel-channel
  pattern only.
- `backend/scripts/schema.sql` — **not involved at all.** This layer is file-based; no migration, no table.

---

## 0.5 Assumptions (flagged — confirm or correct before/while building)
1. New submodule root: **`backend/services/fashion/consensus/`**, split into `mine/` (offline) and
   `serve/` (in-process). **No shared runtime** (§3).
2. v1 ships **Pinterest-confirmed**; the provenance schema is designed for **N sources** from day one.
   **Reddit** is a stretch adapter, pending Kimi WebBridge reachability (§2.2).
3. **Stage A is callable standalone** on a fetched image (URL or bytes) and returns the confirmed
   observation shape (§2.3). If it is not currently standalone-callable, expose a thin wrapper — do not
   reimplement Stage A.

---

## PART 1 — Cells (marginal-shaped)

### 1.1 `cells.csv` — structured, marginal, gender + occasion scoped
Replace the v0 contrast columns with **scope columns**. Every cell is a **marginal** (frequency only).

```csv
cell_id,gender,aesthetic,occasion,anchor_slot,anchor_subtype,query_string
m001,men,streetwear,casual,outer,leather_jacket,"men streetwear leather jacket outfit"
m002,men,old-money,wedding_guest,,,"men old money wedding guest outfit"
m003,men,smart-casual,office,outer,leather_jacket,"men smart casual leather jacket office outfit"
```

**Column rules:**
- **`gender` is mandatory on every cell** (`men | women`). v1 mines **`men` only** (men-first launch);
  schema and serve path must already filter by gender so women's is *just more rows later*, no new code.
- **`aesthetic`** ∈ controlled vocab: `{minimal, old-money, coastal, smart-casual, classic-tailored,
  streetwear, workwear-utility, athleisure, preppy, y2k, techwear, bohemian, other/unsure}`.
- **`occasion`** is a **scope dimension, NOT a confound.** (This inverts v0 §1.5, which rejected occasion
  tokens.) Controlled vocab — start: `{casual, office, smart-casual-event, wedding_guest, date_night,
  interview, funeral, going_out, weekend, travel}`. Extend as needed; log unmapped values.
- **`anchor_slot` + `anchor_subtype`** are **optional and paired** (both empty, or both filled):
  - **Both empty → scope-marginal cell.** Produces "how is this scope generally worn" rows.
  - **Both filled → anchor cell.** Every observation contains the anchor; produces "what's in play with
    this anchor" rows. `anchor_slot` ∈ slot enum (§4.1); `anchor_subtype` is canonical (§4).
- **`query_string`** is generated and **must encode exactly the cell's scope** — gender + aesthetic +
  (occasion if present) + (anchor if present). Nothing else.

### 1.2 Anchor set (v1, founder-listed — scope the mine backward from the harness)
Anchor cells are mined **only for a bounded, founder-supplied anchor set** (the items the MCP harness
scenarios actually exercise), NOT every garment. v1 starter list (Marcus confirms/edits):

```
outer:   leather_jacket, denim_jacket, overshirt, blazer, bomber
top:     white_tee, oxford_shirt, henley, knit_polo, hoodie
bottom:  straight_denim, slim_denim, wide_trouser, chino, cargo
```

Each anchor × the aesthetics/occasions it plausibly appears in = the v1 anchor cell list. Keep it small;
coverage of harness scenarios beats breadth.

### 1.3 Query-confound lint (kept, narrowed)
Lint `query_string` for tokens that imply a scope **not** declared in the cell's columns, from a
maintained stop-list. **Occasion tokens are now ALLOWED** when they match the `occasion` column. Flag only
genuinely unscoped leakage (e.g. a season word with no corresponding column).

### 1.4 Mine the wider scopes too (required — feeds the §7.3 fallback ladder)
Because occasion is filled mid-session and anchors are momentary, most turns resolve at a **partial** key
and fall back through the §7.3 ladder. The ladder only works if the wider scopes were compiled. So for
each anchor/aesthetic, **mine the occasion-empty cell as well as the occasion-specific ones**, and mine
**scope-marginal cells** (no anchor) per `(gender, aesthetic)`. These are not optional — they are the
rungs the lookup falls back to. Concretely, for a given `(men, streetwear, leather_jacket)`:
- mine `men streetwear leather jacket outfit` (occasion-empty anchor cell — the common early-turn match),
- mine occasion-specific variants only where the harness exercises them,
- and ensure a `(men, streetwear)` scope-marginal cell exists (drop-anchor and aesthetic-only rungs).

---

## PART 2 — Mining run (per cell)

### 2.1 Flow
1. For each cell, run `query_string` through the **source adapter** → image results.
2. **Stage A (existing)** → one **observation** per image.
3. Tag every observation with its **`cell_id`** (→ full scope) **and its `source`** (§2.2).
4. Persist raw observations to the **cold store** (§3.2).

### 2.2 Multi-source + provenance (the day-1 schema, v1 populates Pinterest)
- Add a **`source`** field to every observation: `{ "provider": "pinterest" | "reddit" | "<other>",
  "fetched_via": "kimi_webbridge", "source_url": "<original url>", "source_domain": "<domain>" }`.
- v1 runs the **Pinterest adapter (Kimi WebBridge)**. The adapter interface must accept a `provider`
  param so additional providers slot in without changing the pipeline.
- **Reddit** (`r/malefashionadvice`, `r/streetwear`, `r/rawdenim`, `r/frugalmalefashion`) is a **stretch
  adapter** — build the seam, gate the adapter behind reachability of Kimi WebBridge for those domains.
  Do **not** block v1 on it.
- **Why provenance matters now even with one source:** when a combo recurs across *different domains*, that
  is genuine source-independence — the thing that later re-enables the "almost always" tier (§5.3). Capture
  it from the start so the upgrade is data-ready, not a re-mine.

### 2.3 Stage A observation shape (confirmed fields — do not rename)
`garments[] { role, type, fit, color, pattern, details }`, `proportion`, `color_palette`,
`footwear_summary`, `aesthetic_tags`, `extraction_confidence`, `source { item_id, item_url, image_url,
image_content_hash, captured_at }`.
- `board_id` exists in `source` but is **always null** in search mode — **do not use it.**
- Exclude `extraction_confidence: low` from **support counts** (may still inform candidate logging).

### 2.4 Dedup — exact-hash → pHash, **across sources**
- A **support unit** = one image after dedup collapse: exact `image_content_hash` **then** pHash near-dup
  collapse.
- **Dedup runs across ALL observations in a scope, not within a single source/cell.** The same shoot
  appears on Pinterest *and* a blog; collapse it once. pHash Hamming threshold ~6/64 (tunable).
- **Never** use CLIP/semantic embeddings for dedup — they'd collapse genuinely different similar outfits
  and destroy real evidence.

### 2.5 Yield target
`PINS_PER_CELL_TARGET` ≈ **25–30 raw** per cell → **≥ 10–12 post-dedup**. Handle Pinterest throttling
(paced scrolls / multiple sessions / cooldown). A cell below **`MIN_UNITS_PER_CELL` = 6** post-dedup
**compiles nothing for that scope** (logged as thin — do not emit low-support rows).

---

## PART 3 — Module layout & deployment (read before writing any file)

### 3.1 Two modules, **no shared runtime**
```
backend/services/fashion/consensus/
  mine/        # OFFLINE ONLY. Heavy deps (image fetch, pHash, Stage A calls). Founder-run. NEVER imported by the API.
    adapters/  # source adapters (pinterest v1; reddit stretch)
    stage_a.py # thin wrapper over existing Stage A (do NOT reimplement)
    dedup.py
    canonicalize.py   # §4 — SHARED LOGIC, but imported into serve as a pure module (no heavy deps)
    compile.py        # §5
    run_mine.py        # CLI entrypoint: cells.csv -> cold store -> consensus.jsonl
  serve/       # IN-PROCESS. Zero network, zero image deps. Loaded by the API at boot.
    loader.py  # boot-load consensus.jsonl -> in-memory dict
    lookup.py  # depth-1 lookup (§7)
    hot_block.py      # §8 — built, DARK, flag-gated
  consensus.jsonl     # the compiled artifact (in-repo, checked in) — §6
```
- **Hard rule:** nothing under `mine/` may be imported on the API boot path. If a serve module needs
  canonicalization, `canonicalize.py` must be **pure** (controlled-vocab dict + fallback, no image/network
  deps) so it can live in both worlds without dragging mining deps into the API container.

### 3.2 Where data physically lives
- **Cold store (raw observations):** founder-side only. JSONL on disk is fine; **SQLite/DuckDB optional**
  if you want to query coverage ("how many units in old-money × wedding_guest"). **Never ships to the
  runtime. Never touches Postgres or `schema.sql`.**
- **Compiled artifact (`consensus.jsonl`):** **checked into the repo**, baked into the Railway build
  image, **boot-loaded into memory** by `serve/loader.py`. This is the only consensus data the runtime
  sees. Small (low thousands of rows); in-repo = guaranteed present in TestFlight, no boot-time network,
  versions with the parser that reads it.
- **The mine is an offline batch job** (founder cadence, ~biweekly), run from Marcus's machine or a
  **scheduled job separate from the API service** — **never** in the request path, **never** on the API
  container. **EC2 is not involved** (that was the dormant closet CV box).

---

## PART 4 — Subtype canonicalizer (first-class; own test)

Every slot subtype is free-text-derived (`footwear_summary` → "retro sneaker" / "retro sneakers" /
"vintage runner"; `bottom_type` derived from garment `type`). Without canonicalization, `support_frac`
fragments and rows mis-hedge or drop.

### 4.1 Slot/role enum (confirmed — do not change)
`base_layer | mid_layer | outer | top | bottom | footwear | headwear | accessory`

### 4.2 Build
- **One** canonicalization layer over **all** slot subtypes: a controlled vocab map + a **fallback bucket**
  for unmappable terms (**logged, never silently merged**).
- `bottom_type` is **derived** from the `role:bottom` garment's free-text `type` (e.g. "cargo
  shorts"/"jorts" → `shorts`; "wide trousers" → `trouser`).
- Pure module, no heavy deps (so `serve/` can import it — §3.1).

---

## PART 5 — Compile (offline batch: observations → hedged rows)

Deterministic; re-run on every mine.

### 5.1 What to compute (per scope, and per anchor-within-scope)
For each cell's scope, for each **slot** (canonical), over the cell's support units:
- `support_count` = support units in the scope.
- For each canonical `subtype` in that slot: `support_frac = (units showing subtype) / support_count`,
  and `wilson_low` = Wilson 95% **lower bound** on that fraction.
- **Anchor cells:** **exclude the anchor's own slot** from emitted distributions (it's pinned by
  construction — emitting it is the tautology lesson from v0 D8, repurposed). Emit distributions for the
  **other** slots only.

### 5.2 Hedge ladder (n-gated; tier lookup uses `wilson_low`, NOT the point estimate)
| `wilson_low` | units ≥ 8 | units 4–7 | units 2–3 |
|---|---|---|---|
| ≥ 0.80 | **usually** *(capped — §5.3)* | usually | usually (thin) |
| 0.55–0.79 | usually | usually | sometimes |
| 0.35–0.54 | often | sometimes | sometimes |
| 0.15–0.34 | sometimes | sometimes | — (drop) |
| < 0.15 | rarely | — (drop) | — (drop) |
| < 2 units | — drop entirely — |

### 5.3 v1 hard cap
**"almost always" is DISABLED in v1.** The top tier ceilings at **"usually"** regardless of count —
a support unit is a distinct *photo*, not a distinct *source*, so high certainty isn't earned yet.
Re-enabled only once cross-source-domain independence (§2.2) is captured and counted.

### 5.4 Facts-only lint (enforced, not a guideline)
A compiled row's rendered tokens may contain only {scope tokens, slot names, subtype/color tokens, hedge
words, connectors `+ , ;`}. **Reject any row containing mechanism/causal vocabulary:** `because, elongates,
flatters, signals, originated, pops, slimming, popularized, …`. The *why* never lives in the WHAT layer.

---

## PART 6 — Compiled artifact format (`consensus.jsonl`)

One row per `(scope [, anchor], slot)`. **Two row types, one schema** — anchor is optional. `gender` is
**mandatory** in scope.

**Scope-marginal row** (no anchor):
```json
{"scope": {"gender": "men", "aesthetic": "old-money", "occasion": "wedding_guest"},
 "anchor": null,
 "slot": "footwear",
 "distribution": [
   {"subtype": "loafer", "hedge": "usually", "support_frac": 0.78, "support_count": 18, "wilson_low": 0.71}],
 "sources": ["pinterest"]}
```

**Anchor row** (anchor pinned; anchor's own slot excluded):
```json
{"scope": {"gender": "men", "aesthetic": "streetwear", "occasion": "casual"},
 "anchor": {"slot": "outer", "subtype": "leather_jacket"},
 "slot": "bottom",
 "distribution": [
   {"subtype": "straight_denim", "hedge": "usually", "support_frac": 0.64, "support_count": 14, "wilson_low": 0.62},
   {"subtype": "slim_denim",     "hedge": "often",   "support_frac": 0.41, "support_count": 9,  "wilson_low": 0.41}],
 "sources": ["pinterest", "reddit"]}
```

- `distribution` is **ranked** (highest `support_frac` first), already hedged, already lint-passed.
- This is **internal** structured data — see §9. It is **not** a sentence to speak.

---

## PART 7 — Serve (in-process, depth-1 only)

### 7.1 Boot
`serve/loader.py` loads `consensus.jsonl` once at API boot into an **in-memory dict** keyed by
`(gender, aesthetic, occasion, anchor_slot|None, anchor_subtype|None, slot)`. No DB, no network.

### 7.2 Lookup (depth-1 — one hop, filter + sort, no traversal)
`serve/lookup.py` resolves the **in-play scope** for a turn (gender + detected aesthetic + occasion +
any present anchor item) and returns the **per-slot ranked menus** for that scope.
- **`gender` filter is mandatory** — never return a row whose `gender` ≠ the user's. (No women's-heels
  edge served to a men's user because a row wasn't gender-tagged.)
- **Depth-1 means:** look up the anchor/scope, return its direct per-slot distributions, **stop.** Never
  re-query using a returned subtype. Never chain. No assembly here.
- Returns a typed structure: `{ slot: [ranked subtypes with hedges] }` — a **palette**, not a sentence.

### 7.3 Scope-specificity fallback ladder (REQUIRED — partial scope is the normal case)
Scope is assembled at turn time from signals on **different timescales**, so a turn frequently has only
*part* of the full key:
- **Aesthetic** — durable: onboarding seed + taste identity, refined as the user talks. Usually present.
- **Occasion** — ephemeral: filled **in-session** as the user says where they're going. **Often absent
  early in a session.**
- **Anchor** — momentary: the item in play this turn ("my leather jacket"). Present only when named/seen.

If lookup requires an **exact** match on the full `(gender, aesthetic, occasion, anchor, slot)` key, it
returns **nothing** until occasion is known — so the layer silently does nothing for the first half of
most conversations. That is the failure mode to design against.

**`serve/lookup.py` must walk a fallback ladder**, most-specific first, and return the **best available
match** with a `specificity` tag. `gender` is **never** dropped (hard filter, §7.2). Drop optional scope
dimensions in this order:

1. `(gender, aesthetic, occasion, anchor, slot)` — full.
2. `(gender, aesthetic, **anchor**, slot)` — drop **occasion** (anchor is more coaching-relevant than
   occasion when both can't match).
3. `(gender, aesthetic, **occasion**, slot)` — drop **anchor** (no anchor named this turn).
4. `(gender, aesthetic, slot)` — scope-marginal.
5. **Miss** → return empty for that slot (the model proceeds on taste/baseline alone; never fabricate).

- **Return the widest successful tier and tag it** (`specificity: "full" | "anchor" | "occasion" |
  "aesthetic"`) so the hot block (§8) can rank specific over generic, and so the prompt contract can lean
  harder on a `full` match than an `aesthetic`-only one.
- **Occasion sharpens, it does not gate.** "Leather jacket + streetwear + (no occasion yet)" must still
  return the streetwear-leather-jacket menu via tier 2; when the user later says "going out," the next
  turn resolves at tier 1 and tightens.
- **Dependency:** this ladder only has rungs to fall back *to* if the wider scopes were compiled — so the
  scope-marginal and occasion-empty cells (§1.1) are **required mining inputs, not optional** (§1.4).

---

## PART 8 — Hot-block assembly (BUILD, but DARK)

`serve/hot_block.py`. Build and unit-test; **flag-gated OFF**; **not** called from the live turn.
- Resolve scope → lookup (§7) → select **top `K` = 3** per-slot menus by `support_count × scope
  specificity` → render into an **internal** `consensus_block` string for the prompt.
- **Latency budget (hard):** assembly < **15 ms**, **no DB I/O**, no network. Memory reads only.
- The wiring into the coaching prompt is **Marcus's** (§10), in a separate commit, after baseline.

---

## PART 9 — Prompt contract (internal palette, NOT script) — HARD REQUIREMENT

The consensus block is **grounding the model reasons over to assemble a coherent, taste-relative look —
never lines to repeat.** This is the seam that prevents the recitation failure seen in MCP testing.

- The section instruction (authored by Marcus when he wires it) must frame the block as: *"what is
  commonly in play for this scope/anchor — use it as a palette to assemble one or two coherent looks for
  THIS person, given their taste and occasion. Do not list or quote these; voice them as Eura's coaching."*
- **The model assembles the full look** (coherent across all slots, with a point of view) at turn time,
  using palette + taste identity + occasion. The pipeline never assembles or stores looks.
- Coaching model of record = **Claude Haiku 4.5** — budget and test against it.

---

## PART 10 — Ownership & integration boundary (do not cross)

- **Build:** everything under `backend/services/fashion/consensus/` and `consensus.jsonl`.
- **`eura_coaching_system.py` (Marcus, sole owner — DO NOT EDIT):** build the consensus section as a
  standalone module mirroring the **`brand_graph` parallel-channel pattern** (its own detector →
  `render_consensus_section_body` → its own `CONSENSUS_SECTION_TEMPLATE`, with its **own selector** so it
  does **not** compete for editorial `select_knowledge` slots). **Marcus** adds the single interpolation
  line himself, alongside `fashion_knowledge_block + brand_graph_block + sourced_block`. Locate that site
  by those adjacent blocks (it was `:1064` in v0; **line numbers drift — match the blocks, not the
  number**). **Claude Code must not modify this file.**
- **`mira_controller.py` (DO NOT EDIT):** hook only via the parallel-channel pattern. No controller
  surgery.
- **`schema.sql` (NOT INVOLVED):** no table, no migration. File-based artifact only.

---

## PART 11 — Build order
1. **§4 canonicalizer** (pure module + test) — on the critical path of compile and serve.
2. **§1 cells.csv schema + §1.3 lint.**
3. **§2 mining** (Pinterest adapter w/ provenance param; Stage A wrapper; §2.4 cross-source dedup).
4. **§3.2 cold store** (raw observations; SQLite optional for analysis).
5. **§5 compile** (hedge ladder, facts-only lint) → emit **§6 `consensus.jsonl`**.
6. **§7 serve** (loader + depth-1 lookup, gender-filtered, **§7.3 fallback ladder**).
7. **§8 hot block** — build, test, **leave DARK (flag off).**
8. **WHY-gate** — **stub only** (§0.3).
9. *(Marcus, later, separate commit, post-baseline: wire the section into `eura_coaching_system.py` and
   flip the hot-block flag.)*

---

## PART 12 — Acceptance tests (simulated harness; no real users)
1. **Canonicalizer:** "retro sneaker" / "retro sneakers" / "vintage runner" → one subtype; an unmappable
   term lands in the fallback bucket (logged), not silently merged.
2. **Cross-source dedup:** a shoot duplicated across two providers collapses to one support unit;
   `support_count` reflects distinct photos, not raw results.
3. **Gender scope:** a women's row is **never** returned to a men's-scope lookup. Lookup filters on gender.
4. **Occasion as scope (not confound):** a cell with `occasion=wedding_guest` mines and compiles
   successfully; the lint does **not** flag the occasion token.
5. **Anchor-slot exclusion:** an anchor cell for `outer:leather_jacket` emits `bottom`/`top`/`footwear`
   rows but **no `outer:leather_jacket` row** (no tautology).
6. **Hedge cap:** a subtype at `wilson_low ≥ 0.80`, 9 units compiles to **"usually" — never "almost
   always"** (tier disabled). Same ratio at 3 units → "usually (thin)"; < 2 units → drop.
7. **Facts-only lint:** a compiled row rendering "because/elongates/popularized" is rejected.
8. **Depth-1 only:** lookup returns one hop (anchor/scope → per-slot menus) and performs **no** chained
   re-query. (Assert no second lookup keyed on a returned subtype.)
9. **Hot-block latency + isolation:** assembly returns ≤ 3 per-slot menus, < 15 ms, **no DB I/O**; and the
   API boot path imports **nothing** from `consensus/mine/`.
10. **Artifact load:** API boots and loads `consensus.jsonl` from the repo with **no network call**.
11. **Scope fallback ladder:** a lookup with `(men, streetwear, leather_jacket)` and **no occasion**
    returns the tier-2 (occasion-dropped) anchor menu, tagged `specificity: "anchor"` — not empty. A
    lookup with no anchor and no occasion returns the tier-4 `(men, streetwear)` scope-marginal, tagged
    `specificity: "aesthetic"`. **`gender` is never dropped** (a men's lookup never falls back into a
    women's row). A total miss returns empty (no fabrication).

---

## PART 13 — Tunable constants (resolve at build; defaults given)
`MIN_UNITS_PER_CELL` (6) · hot-block `K` (3) · support-unit n-gates (8 / 4 / 2) ·
`PINS_PER_CELL_TARGET` (25–30 raw → ≥ 10–12 post-dedup) · pHash Hamming threshold (~6/64, tune) ·
latency budget (< 15 ms). **Dropped from v0:** `DELTA_MIN` and the Wilson-overlap gate (driver-only).
Wilson **lower bound** retained for hedge-tier lookup only.

---

## Appendix — what changed from the v0 spec (traceability)
- **Cut the entire contrast/driver apparatus** (v0 §1.0 precondition, §1.4 driver-ID, contrast
  groups/axes, aesthetic-matched cells, Wilson-overlap gate, D8–D11). Reason: the coaching use case runs
  on **marginals**; real drivers are conjunctions, intractable at this data scale, and belong to the
  turn-time loop, not an offline table.
- **`cells.csv`** re-shaped from contrast columns to **scope columns** (`gender, aesthetic, occasion,
  anchor_slot, anchor_subtype`).
- **Occasion** promoted from **confound (v0 §1.5 rejected it)** to **scope dimension**.
- **Gender** made a **mandatory scope key**; lookup filters on it. Men-first populate; women's = more rows.
- **Anchor rows** added (depth-1 "what's in play with this item"), scoped to a **founder anchor set**.
- **Multi-source + per-source provenance** added day-1 (Pinterest live, N-source schema, Reddit stretch);
  **dedup runs cross-source.**
- **Internal-palette prompt contract** made explicit (§9): the block grounds **model-assembled,
  taste-relative looks**; it is never recited. Walking/assembly stays out of the pipeline.
- **Storage clarified:** compiled artifact = **JSONL in-repo, boot-loaded**; cold store = founder-side
  (SQLite optional); **EC2 / Postgres / `schema.sql` not involved.**
- **Build-dark:** hot-block built but flag-off; WHY-gate stubbed — both wired post-baseline by Marcus.
