# Eura — Consensus WHAT-Layer (v2 build spec for Claude Code)

> **For:** Claude Code. **Supersedes:** the v1 buildspec (`EURA_CONSENSUS_WHAT_LAYER_v1_buildspec.md`)
> and v0. **Build from this body.** Where this and v1 disagree, **this wins.**
>
> **What changed since v1 (and why):** v1 kept v0's *per-cell-query* mining — each scope cell ran its
> own narrow Pinterest query and **trusted that query to label the images**. Run 001 proved that fails:
> `men streetwear trousers outfit` leaked ~8/19 old-money/tailored looks into the streetwear cell, so the
> distribution was silently confounded. **`aesthetic_extraction_validation_001.md` then proved the fix
> works:** when the *extractor* (not the query) assigns scope, **8/8** of those leaked looks route to
> their true aesthetic, none to streetwear. v2 is built on that result.
>
> **The four load-bearing changes from v1:**
> 1. **Mine wide, assign scope by extraction.** Broad queries build a pool; Stage A's extracted
>    attributes decide cell membership. The query is a *sampling knob*, never a label. (§2)
> 2. **Assign at aesthetic-CLUSTER granularity**, not the raw 13-way tag — adjacent fine buckets blur,
>    clusters separate cleanly (validation caveat 2). Fine tag kept as a secondary signal. (§1.2, §4)
> 3. **Season replaces occasion as the offline scope dimension.** Occasion → turn-time re-ranking. (§1.3)
> 4. **One pool feeds every fallback rung for free** — the §7.3 ladder stops costing a separate
>    throttled mine per rung (run 001's binding constraint). (§2.4)
>
> **The hard invariants (unchanged from v1):**
> 1. Support is counted in **distinct support units (deduped images), never pins.** Hedge ceiling is
>    **"usually," never "almost always"** in v2 (no cross-source-domain independence yet — §5.3).
> 2. The compiled artifact is **internal palette, not output.** Never quoted to the user (§9).

---

## 0. Scope — what to build, cut, leave dark

### 0.1 BUILD
The full **explore → extract → assign → dedup → compile → store → serve** path for **marginal
consensus**, scoped by **gender × aesthetic-cluster × season × anchor**, served via **depth-1 lookup**
with the **scope-specificity fallback ladder** (§7.3).

### 0.2 CUT — do NOT build (carried from v1, still moot)
- **Driver-ID / delta attribution / contrast groups / contrast axes / Wilson-overlap gate.** Keep the
  Wilson **lower bound** only, as hedge-tier input (§5.2). Real drivers are conjunctions, intractable at
  this data scale (run 001).
- **Walking / multi-hop traversal / outfit assembly / conjunction rows.** The store is a depth-1
  frequency lookup, **not** a traversable assembly graph. Coherent looks are assembled by the coaching
  model at turn time (§9). The "graph" framing in §6.1 is read-only, depth-1 — never pathfound.
- **Per-cell narrow-query mining as the labeling mechanism** (v1 §2.1) — replaced by §2.
- **Occasion as an offline scope dimension** (v1 promoted it; v2 demotes it to turn-time — §1.3, §9).

### 0.3 BUILD-BUT-DARK (build + unit-test, flag-gated, NOT wired into a live turn)
- **Hot-block assembly** (§8): build, test, do not call from the live coaching path.
- **WHY-gate** (v0 Part 3): **stub only.**

### 0.4 DO-NOT-TOUCH (ownership / high-risk — see §10 and `Mira/CLAUDE.md`)
- `backend/prompts/eura_coaching_system.py` — **Marcus sole owner; do not edit.** Build the consensus
  section as a standalone module; Marcus adds the interpolation line himself.
- `backend/controller/mira_controller.py` and `backend/controller/handlers/` — **no controller surgery.**
- `backend/services/storage/schema.sql` + `backend/migrations/` — **not involved.** File-based artifact.

### 0.5 Assumptions (confirm while building)
1. The offline mine **extends the existing `Mira/pinterest_mining/stage_a/` harness** (it already has
   `stage_a.py` extraction and `stage_b.py` aesthetic-partitioned aggregation). Do **not** fork a parallel
   miner. The **serve** side + compiled artifact are new and live under
   `backend/services/fashion/consensus/serve/`.
2. v2 ships **Pinterest-confirmed via Kimi WebBridge**; provenance schema is N-source from day 1 (§2.5).
3. The full `stage_a` extractor (`aesthetic_tags`, `color_palette`, `proportion`, `footwear_summary`,
   `occasion_signals`, `extraction_confidence`) is the extraction engine. The **contrast path's stripped
   `{decision, garments}` schema is abandoned** — v2 uses the full observation shape (`stage_a.py`
   `REQUIRED_ADMIT`).

---

## PART 1 — Scope model (cluster + season, extraction-assigned)

### 1.1 The scope key
```
(gender, aesthetic_cluster, season, formality, anchor_slot|None, anchor_subtype|None, slot)
```
- **`gender`** — mandatory, hard filter, never dropped (§7.2). v2 mines **men** only; schema/serve filter
  by gender so women's is just more rows later.
- **`aesthetic_cluster`** — the **THEME**, assigned by extraction, soft/multi-membership (§1.2, §1.2.1).
- **`season`** — caption-sourced, all-season fallback, **weakest axis / de-rated** (§1.3).
- **`formality`** — `casual | smart-casual | formal`, **extracted from the image** (§1.4); pixel-verified,
  and the **bridge from occasion** (occasion → formality at turn time).
- **`anchor`** — optional; the in-play item (§1.5).

> **The three axes are orthogonal** (§1.4): **theme** (what it pulls from) × **season** (warmth) ×
> **formality** (how dressed-up). Pre-v2.2 they were tangled on one "aesthetic" axis, which caused the
> smart-casual↔coastal↔casual confusion. Texture is **not** an axis — it rides on the item like color (§4).

### 1.2 Aesthetic clusters (NEW — the assignment granularity)
**Why clusters, not the 13-way tag:** validation_001 caught the aesthetic confound at **8/8** *at the
cluster level* (streetwear vs clean-tailored), but the 4 "smart-street" borderline images showed fine
buckets blur. So **assign and compute marginals per cluster**; keep the fine `aesthetic_tags` on each
observation as a **secondary signal** for later re-ranking and for when data grows enough to split.

`backend/.../consensus/` and the mine **share** a pure map artifact **`aesthetic_clusters.json`**
(founder-editable — Marcus owns the boundaries):
```json
{
  "street":         ["streetwear", "athleisure", "y2k"],
  "clean-tailored": ["old-money", "classic-tailored", "minimal"],
  "smart":          ["smart-casual", "preppy"],
  "utility":        ["workwear-utility", "techwear"],
  "relaxed":        ["coastal", "bohemian"],
  "other":          ["other/unsure"]
}
```
- An observation gets a **`cluster_primary`** = cluster of `aesthetic_tags[0]`, AND — under **soft
  membership (§1.2.1)** — membership in every distinct cluster among its **top-2 tags**.
- If `aesthetic_tags[0]` = `other/unsure` **or** `extraction_confidence: low` → observation is **excluded
  from scope counts** (logged; may inform candidate logging only). Never force-fit.
- Clusters are **controlled vocab over the existing `aesthetic_vocab.json`** — every fine tag maps to
  exactly one cluster; lint that the two files stay in sync.

#### 1.2.1 Soft (multi-cluster) membership — represent the blend, don't force one label
Aesthetics are a **continuous space**; most real outfits (and people) sit *between* named styles. Forcing
one cluster per photo manufactures false disagreement: the independent Sonnet-vs-Opus run
(`aesthetic_cluster_derisk_001.md` addendum) agreed only **76%** on the single primary cluster but **93%**
on the **top-2/3 tag *set*** — the models pick the same plausible styles, just order them differently. So:
- **An observation is a support unit in every distinct cluster among its top-2 `aesthetic_tags`** (deduped;
  `other/unsure` never counts). A `[smart-casual, coastal]` look is a full unit in **both** `smart` and
  `relaxed`. Counts stay **integer** (Wilson-clean); cross-cluster support **overlaps by design** — that
  overlap *is* the blend.
- **`cluster_primary` is retained** (the `tag[0]` cluster) for ranking and for serve-time resolution; the
  secondary membership widens recall, it doesn't replace the primary.
- **`TOP_K_MEMBERSHIP` = 2** (tunable). Don't use 3 — the 3rd tag is usually a stretch and over-blends.
  A single-tag extraction → single membership (the model signalling high confidence); a 2–3-tag
  extraction → the model signalling a genuine blend. Membership breadth thus tracks the model's own
  certainty for free.
- This also answers **"how do we represent someone who dresses across styles"**: a person is a *position
  across clusters* (multiple memberships), and serve blends their cells — never "a streetwear guy."
- **Why this beats merging clusters:** merging would coarsen serve-time taste resolution permanently
  (§11b moat cost). Soft membership keeps the clusters **separate and fine** while letting individual
  blendy looks belong to several — fine resolution *and* honest blend.

> **Vocab note for Marcus (not a blocker):** "coastal" behaves as a **season-contaminated style** — the
> Sonnet run flipped clean *summer* smart-casual looks to "coastal" on *setting/season* cues, not
> garments. Since v2 carries **season as a separate axis (§1.3)**, "smart-casual + summer" already
> expresses the coastal-ish look cleanly; consider whether season-correlated aesthetics
> (`coastal`, partly `y2k`) should lean on the season axis rather than bake season into the style tag.

### 1.3 Season (replaces occasion as the offline scope dim)
**Why season, not occasion:** season is the larger driver of *what is worn* (run 001's origin was
"summer pre-loaded shorts"), it is **always known at turn time** (date/location), and — unlike occasion —
it does not depend on the user stating it mid-session. Occasion is **not extractable from a static photo**
(it is not a Stage A field; `occasion_signals` is weak) so it is never a stored axis on its own — instead
it **maps onto the formality axis at turn time** (§1.4, §9): the occasion the user states resolves to a
formality level we *did* mine.

- **Vocab:** `{spring, summer, fall, winter, all-season}`.
- **Season is WEAKER than cluster — be honest about it.** Cluster is trustworthy because the extractor
  re-derives it from **pixels**, independent of the sampling query (the 8/8 result). **Season has no such
  pixel re-derivation** — it is read from caption text. So season does **not** inherit cluster's structural
  guarantee; it carries residual proxy/sampling noise. Treat and voice it accordingly (de-rate, below).
- **Sourcing — caption-only, on the broad/anchor pool; NO season-biased queries.**
  - Season is assigned from **caption keywords only** (Pinterest captions are season-stuffed — "Summer
    Outfits Mens", confirmed in run-001 data). No caption season signal → **`all-season`** bucket.
  - **Do not run season-biased queries** (`men streetwear *summer* outfit`). If the sampling query is
    season-correlated, caption season co-varies with the query, and the cell tallies
    `P(garment | sampled-by-summer-query)` — the v1 query-leak failure mode, one level up. Because season
    is never re-derived from pixels, there is no extractor check to catch it (unlike cluster/anchor).
    Caption-on-a-broad-pool keeps **sampling and season-labeling decoupled**; the only residual is that
    caption is a *noisy proxy* for true season (a validity issue, not a sampling confound).
  - **Never** infer season from the garments being counted (shorts ⇒ summer ⇒ count shorts = circular).
- **De-rate season cells (provenance + hedge).** Tag each cell's pool as `season_sourcing:
  caption_broad` (clean) vs `query_biased` (if a season term ever leaks into a query). `query_biased`
  cells are **excluded from served rows** (mine-side only) until de-biased — same posture as the
  "almost always" cap: don't ship confidence the sampling can't earn.
- **Season sharpens, it does not gate** — the ladder (§7.3) drops it; an `all-season` marginal always
  exists as a rung. **The founding-insight conditional (shorts → white crew sock) lives in the
  season-AGNOSTIC anchor cell `(street, all-season, bottom:shorts)`** — it does not depend on a thin
  summer slice, which also sidesteps the yield risk (§2.7).

### 1.4 Formality (its own axis — the occasion bridge) — NEW in v2.2
**Why its own axis:** formality (how dressed-up) is **orthogonal to theme** — a streetwear look can be
casual *or* dressed-up; an old-money look can be smart-casual *or* formal. v0–v2.1 buried formality inside
the *theme* vocab (`smart-casual`, `minimal` are formality/restraint, **not** themes), which is the root of
the smart-casual↔coastal↔casual confusion (`aesthetic_cluster_derisk_001.md`). Pulling it out leaves
themes as pure themes and gives a clean dial.

- **Vocab (small, ordinal):** `{casual, smart-casual, formal}`. **Keep it 3** — cardinality is the cost
  (it multiplies cells); 3 levels + the ladder absorbing it (§7.3) is the balance.
- **Extracted from the image, as its own Stage A field (§2.3.2).** Formality is **more reliably read than
  fine theme** (dress shoes + tailored trousers → formal; tee + sneakers → casual is visually obvious). So
  unlike season (caption-sourced, de-rated) and **like** cluster/anchor, formality is **pixel-verified** —
  it earns the **same trust as the cluster axis**, not season's de-rated trust.
- **The occasion bridge (this is what fixes occasion).** v2.1 left occasion homeless. Formality gives it a
  home: **occasion → formality is a turn-time mapping** (wedding→formal · office/date→smart-casual ·
  gym/weekend→casual). We **mine and store by formality** (extractable, stable); at turn time the user's
  stated occasion resolves to a formality level and looks up (§9). Occasion is the *user-facing input*;
  formality is the *stored axis*.
- **Formality sharpens, it does not gate** — the ladder (§7.3) drops it; a formality-agnostic rung exists.
- **Cost (honest):** a 4th conditioning axis slices the floor finer (theme × season × formality × anchor).
  Mitigated by small cardinality (3), the fallback ladder dropping it readily, and one-pool-feeds-all
  (§2.4) — but it raises `POOL_TARGET` (§2.7). Worth it for the cleaner, occasion-aware model.

> **Vocab cleanup for Marcus (non-blocker):** with formality its own field, the *theme* vocab
> (`aesthetic_vocab.json`) should drop its formality words — `smart-casual` especially (and reconsider
> `minimal`/`classic-tailored`, which mix theme + register). The new `formality` field works
> **independently** of that cleanup, so building need not wait on it; until then a `smart-casual` *theme*
> tag is harmlessly redundant with `formality: smart-casual`.

### 1.5 Anchor set (founder-listed — scope the mine backward from the harness)
Anchors are mined as **pool subsets** (the obs in a cluster that contain the anchor item), not separate
queries. v2 starter list (Marcus confirms/edits):
```
outer:   leather_jacket, denim_jacket, overshirt, blazer, bomber
top:     white_tee, oxford_shirt, henley, knit_polo, hoodie
bottom:  straight_denim, slim_denim, wide_trouser, chino, cargo, shorts
```
> **`shorts` is restored to the anchor set** — it was dropped in v1, yet it is the exact item that
> produced the founding insight (streetwear + shorts → visible white crew sock). With anchor-slot
> exclusion (§5.1), a `bottom:shorts` anchor cell emits the footwear/top/accessory distributions that
> capture that conditional cleanly.

Keep the set small; coverage of the MCP-harness scenarios beats breadth.

---

## PART 2 — Mining run (broad pool → extract → assign)

### 2.1 Flow (the inversion from v1)
```
broad exploration queries ──▶ pool of images ──▶ FULL stage_a extraction ──▶ observations.jsonl
                                                                                     │
                                              assign.py: cluster + season + anchors  ▼
                                              (each obs tagged with the cells it belongs to)
                                                                                     │
                                              dedup.py (cross-source pHash)          ▼
                                              compile.py (hedge ladder)         consensus.jsonl
```
1. Run a small set of **broad** `query_string`s → image pool (§2.2).
2. **Full Stage A** (`stage_a.py`, not the stripped contrast path) → one observation per image.
3. **`assign.py`** computes each observation's memberships from its *extracted* attributes (§2.3).
4. **Dedup** cross-source (§2.6) → support units.
5. **Compile** (§5) → `consensus.jsonl`.

### 2.2 Broad queries are a SAMPLING KNOB, not a label
- Queries exist only to **bias the pool toward a region we want coverage in** — never to label.
  Membership is decided in §2.3 by extraction.
- Query set per gender: one broad query per **cluster** (`men old money outfit`, `men streetwear
  outfit`, `men minimal outfit`, …), plus **anchor-biased** variants to guarantee anchor-subset volume
  (`men leather jacket outfit`, `men wide trouser outfit`).
- **No season-biased queries** (§1.3, Blocker). Cluster and anchor membership are **extraction-verified
  from pixels**, so query-biasing them is safe (extraction relabels mislabels — validation_001
  §confound-catch). **Season is NOT extraction-verified**, so a season-biased query would confound the
  cell with no check to catch it. Season is read from caption on these pixel-verified pools only.
- A look that the query mislabels on **cluster or anchor** is **fine** — extraction reassigns it.

### 2.3 Assignment (`assign.py` — NEW, pure module)
For each admitted observation, derive and attach:
- **`cluster_primary`** = cluster of `aesthetic_tags[0]`; **`clusters`** = distinct clusters among the
  top-2 tags (soft membership §1.2.1). Drop the observation if `tag[0]` = `other` or
  `extraction_confidence: low`. The obs is emitted into a cell for **each** cluster in `clusters`.
- **`season`** = caption-keyword match (§1.3), else `all-season`.
- **`formality`** = the extracted `formality` field (§1.4, §2.3.2) ∈ `{casual, smart-casual, formal}`.
  Pixel-verified (not occasion-derived); one value per observation.
- **`anchors_present`** = the subset of the §1.5 anchor list whose `(slot, canonical_subtype)` appears
  in the observation's `garments` (via the canonicalizer §4).
- **`observable_slots`** = the slots that were assessable in frame (carried through from the new Stage A
  field — §2.3.1). Used as the per-slot denominator in compile (§5.1). **Required** — without it, cropped
  footwear/accessory shots deflate exactly the rows we care about (Blocker; D9 from run-001 memo).
- An observation therefore belongs to **multiple cells at once**: its `(cluster)` marginal, its
  `(cluster, season, formality)` cell, and one anchor cell per anchor it contains. **This is how one pool
  feeds every fallback rung** (§2.4).

#### 2.3.1 Stage A change — `observable_slots` (NEW required field; D9 repurposed)
The run-001 memo's **D9 (occluded ≠ absent)** is a *measurement-correctness* fix, not driver machinery —
it was wrongly dropped when v1/v2 cut the contrast apparatus. Restore it: add `observable_slots: [slot]`
to the extraction contract (`extraction_prompt.md` + `stage_a.py` admit schema). It lists the slots
**visible/assessable in the frame** (full-body shot → all slots; cropped-at-knee → no footwear; tight
crop → no bottom). A garment present ⇒ its slot is observable; a slot can be observable with no garment
(bare ankle, no socks = `footwear`/`accessory` observable, sock absent). This is the signal that lets
compile say "absent where it *could* have shown," not "absent because cropped."
- `assign.py` is **pure** (no network/image deps) so `serve/` could reuse the cluster map; it shares
  `aesthetic_clusters.json` and the canonicalizer.

#### 2.3.2 Stage A changes — `formality` field + per-garment `texture` (NEW in v2.2)
- **`formality`** ∈ `{casual, smart-casual, formal}` — a new top-level extraction field (§1.4), read from
  the image. Add to `extraction_prompt.md` (with a short rubric: footwear + tailoring + fabric formality →
  the level) and to `stage_a.py` `REQUIRED_ADMIT`. Pixel-verified; expected to be **more reliable** than
  the fine `aesthetic_tags`, so it does not get season's de-rating.
- **`texture`** — a per-garment attribute (`garments[].texture`), e.g. `ribbed-knit, waffle-knit,
  corduroy, linen, denim, leather, suede, fleece, flannel, tweed, mesh, terry, smooth/none`. Already
  *implicit* in the existing `type`/`details` free-text; v2.2 promotes it to its own field so it can be
  **canonicalized and ride on the subtype** (§4) like color. **Not** a scope axis.
- Both are **clean additions** to the admit schema (new keys, no breaking change). The empirical question
  for `formality` — does the extractor read it consistently? — folds into the §11b accuracy pass (label a
  sample, check formality calls alongside cluster).

### 2.4 Wider rungs come for free (the v1 cost-killer)
v1 had to *separately mine* the occasion-empty and scope-marginal cells to give the §7.3 ladder
something to fall back to — each a separate throttled Pinterest mine. In v2 they are **the same pool,
filtered differently**: the `(cluster)` marginal is every obs in the cluster; the `(cluster, all-season)`
rung is just season-agnostic counting. **No extra mining per rung.** This directly answers run 001's
binding constraint (Pinterest throttling).

### 2.5 Multi-source + provenance (day-1 schema, Pinterest populates)
Every observation carries `source { provider, fetched_via, source_url, source_domain }` (the existing
`stage_a` `source` block extended with `provider`/`source_domain`). v2 runs the Pinterest adapter; the
adapter interface accepts a `provider` param so Reddit (stretch, gated on Kimi WebBridge reachability)
slots in without pipeline changes. Cross-domain recurrence is the future re-enabler of "almost always"
(§5.3) — capture it now so the upgrade is data-ready.

### 2.6 Dedup — exact-hash → pHash, ACROSS sources and ACROSS the pool
- Support unit = one image after exact `image_content_hash` then pHash near-dup collapse
  (Hamming ~6/64, tunable). **Never** CLIP/semantic (would destroy real evidence).
- Dedup runs over the **whole pool**, not within a query/cell — the same shoot fetched by two queries or
  two providers collapses **once**. An obs surviving dedup still counts toward **every cell it belongs
  to** (§2.3) — dedup removes duplicate *photos*, not duplicate *memberships*.

### 2.7 Yield targets — size BACKWARD from the thinnest headline cell
Do **not** set a flat per-cluster target. Size the pool so the **thinnest cell we actually care about
clears the floor with margin.** The binding cell is the founding-insight anchor cell
`(street, all-season, bottom:shorts)` after the full attrition chain:
```
raw  →  ×(1 − dedup_rate)  →  ×(1 − other/low-confidence excl.)  →  ×P(anchor present)  →
        ×P(FOUNDING-SLOT observable)  ≥  ~2× MIN_UNITS_PER_CELL (i.e. ≥ 12 observable units, not 6)
```
- **Use the founding *slot's* observability, not a slot-average.** The insight lives in the **accessory**
  row (white crew sock), and accessory/footwear are the **most-cropped, least-observable** slots — so
  sizing to an average `P(slot observable)` clears the bottom/top rows but leaves the accessory row
  under-floor, i.e. the one row the anchor exists for. Plug `P(accessory observable)` into the chain.
- Note the founding cell is **season-agnostic** (§1.3), so it does **not** pay the ÷~5 season split —
  that was the structurally-thinnest path and we routed around it. Season-specific cells stay thinner and
  fall back to the `all-season` rung when below floor; that is acceptable.
- Work the chain backward with measured rates (dedup §2.6, anchor-presence from a pilot mine) to set
  `POOL_TARGET`. Starting estimate ~**150–250 raw** per cluster **plus anchor-biased top-ups** per
  anchor, but **the founding-cell-clears-12 rule decides it**, not the flat number.
- **Formality (§1.4) adds a ×3 split** at full specificity — but, like season, formality-specific cells
  fall back to the **formality-agnostic** rung when thin, and the founding cell is also formality-agnostic.
  So formality raises `POOL_TARGET` for the *fully-specific* cells but not for the rungs the ladder
  actually leans on most. Size for the dense, high-value cells; let the long tail fall back.
- A cell below `MIN_UNITS_PER_CELL` = **6 observable units** post-dedup **compiles nothing** (logged
  thin); the wider rung (drop season, or drop anchor) still compiles.
- **No silent caps:** `log()` every cell dropped for thinness and every anchor subset that missed floor,
  so "the layer covered streetwear" never silently means "except the cell that carried the insight."

---

## PART 3 — Module layout & deployment

### 3.1 Offline mine — extend `Mira/pinterest_mining/stage_a/`
```
Mira/pinterest_mining/stage_a/
  stage_a.py            # EXISTING full extractor — use as-is (do NOT reimplement)
  extraction_prompt.md  # EXISTING contract
  aesthetic_vocab.json  # EXISTING 13-way fine vocab
  aesthetic_clusters.json   # NEW — fine→cluster map (§1.2), founder-owned
  canonicalize.py       # NEW/extracted — §4, PURE (shared with serve)
  assign.py             # NEW — §2.3 cluster+season+anchor membership, PURE
  dedup.py              # NEW or lift from existing — §2.6 cross-pool pHash
  compile.py            # NEW — §5; extends stage_b.py's partition-by-aesthetic
  run_mine.py           # NEW CLI: broad queries -> pool -> extract -> assign -> dedup -> consensus.jsonl
```
### 3.2 Serve — NEW, under backend
```
backend/services/fashion/consensus/
  serve/
    loader.py    # boot-load consensus.jsonl -> in-memory dict (§7.1)
    lookup.py    # depth-1 lookup + fallback ladder, gender-filtered (§7)
    hot_block.py # §8 — built, DARK, flag-gated
    clusters.py  # imports aesthetic_clusters.json (pure) for turn-time cluster resolution
  consensus.jsonl  # compiled artifact — checked in, baked into the Railway image, boot-loaded
```
- **Hard rule:** nothing under `pinterest_mining/` is importable on the API boot path. The serve side
  needs only `consensus.jsonl` + the pure cluster map + canonicalizer. No image/network deps in serve.

### 3.3 Where data lives
- **Cold store (raw obs):** founder-side `runs/*/observations.jsonl` (SQLite/DuckDB optional for coverage
  queries). Never ships to runtime, never touches Postgres.
- **`consensus.jsonl`:** checked into the repo, boot-loaded into memory. Small (low thousands of rows).
- **Mine = offline founder batch** (~biweekly), never in the request path, never on the API container.

---

## PART 4 — Subtype canonicalizer (first-class; own test)
Unchanged from v1. One pure canonicalization layer over **all** slot subtypes: controlled-vocab map +
logged fallback bucket (never silently merged). `bottom_type` derived from the `role:bottom` garment's
free-text `type` ("cargo shorts"/"jorts" → `shorts`; "wide trousers" → `trouser`). Slot enum (do not
change): `base_layer | mid_layer | outer | top | bottom | footwear | headwear | accessory`. **Color AND
texture ride on the subtype** (e.g. `loafer`+`brown`+`suede`; `polo`+`cream`+`ribbed-knit`) — neither is a
scope dimension (they'd fragment thin data; both are item attributes the coaching model uses directly).
Texture is **canonicalized too** (its own controlled vocab + fallback bucket — "ribbed knit"/"rib
knit"/"ribbed" → `ribbed-knit`), so the palette reads richer without adding cells. Texture is high-signal
(it carries season *and* formality cues — linen↔summer, flannel↔winter, satin↔formal), but as a
**description on the item**, not a slice of the floor.

---

## PART 5 — Compile (offline batch: observations → hedged rows)
Deterministic; re-run on every mine. **Extends `stage_b.py`** (which already partitions by aesthetic).

### 5.1 What to compute — denominator is OBSERVABLE units, not all units (Blocker 2 / D9)
A cell's **support units include soft members** (§1.2.1): an observation belongs to this cell if this
cluster is in its top-2 tag clusters — not only when it's the primary. So the same photo can legitimately
support cells in two clusters; counts overlap across clusters by design. (Within a single cell a photo is
still **one** unit — no double-count.) For each scope cell `(gender, cluster, season|all-season,
formality|all-formality, anchor|none)`, for each canonical **slot**, over the cell's support units
(compile the `all-formality` and `all-season` rungs too — same pool, cluster-/season-/formality-agnostic
aggregation — so the §7.3 ladder has rungs to fall to):
- **`slot_observable_count`** = support units in the cell where this **slot was observable**
  (`slot ∈ observable_slots`, §2.3.1). This is the **denominator** — NOT the cell's total units.
- per canonical `subtype`: `support_frac = units_showing_subtype / slot_observable_count`,
  `wilson_low` = Wilson 95% lower bound on that fraction.
  - *Why:* feet/socks/accessories are routinely cropped in editorial shots. Dividing by all cell units
    conflates "not worn" with "not in frame" and **systematically deflates exactly the differentiated
    rows** (footwear, accessory) — including the white-crew-sock conditional that shorts was restored for.
- `support_count` recorded on the row = `slot_observable_count` (the n the hedge is actually based on).
- Drop a slot from a cell if `slot_observable_count < MIN_UNITS_PER_CELL` (6) — too few frames could even
  show it. (A cell can clear floor overall yet have an unobservable slot; that slot simply doesn't emit.)
- **Anchor cells exclude the anchor's own slot** (pinned by construction — the v0 D8 tautology lesson).

### 5.2 Hedge ladder (`wilson_low` only — n is already inside it; Blocker 3)
`wilson_low` already penalizes small n (unanimous: **9 units → ≈0.70**, **3 units → ≈0.44**; reaching
**≥0.80 needs ~16 unanimous units**). A separate unit-count column would **double-count n** — and at
realistic cell sizes the old ≥0.80 / "usually (thin)" cells were unreachable phantoms. So the hedge word
is a function of `wilson_low` alone, with hard unit floors kept separate:

| `wilson_low` | hedge |
|---|---|
| ≥ 0.55 | **usually** |
| 0.35–0.54 | often |
| 0.15–0.34 | sometimes |
| < 0.15 | rarely |

Hard floors (independent of the band):
- Cell/slot compiles nothing below `MIN_UNITS_PER_CELL` = 6 **observable** units (§5.1).
- Drop any subtype shown in **< 2** observable units.
- Annotate any emitted row with `thin: true` when `support_count` (observable denominator) is **6–9**
  (just above the floor; <6 is already dropped) — informational only; it does **not** change the word.
  The prompt contract (§9) weighs `thin` + `specificity`.
- *Note (Wilson at the floor):* the smallest compilable unanimous subtype is **6/6 → wilson_low ≈ 0.61 →
  "usually."** So "often / sometimes / rarely" are only reachable via **non-unanimous** fractions in
  larger cells (e.g. 8/12 → ≈0.39 → "often"). There is no compilable cell at 3 observable units.

> With the §5.3 cap, `wilson_low ≥ 0.80` and `0.55–0.79` both render "usually," so the former high-n
> ceiling is **moot in v2** — it only re-separates from "usually" once "almost always" is re-enabled
> (§5.3). Until then, ≥0.55 → "usually" is the whole top of the ladder.

### 5.3 v2 hard cap
**"almost always" is DISABLED.** Top tier ceilings at **"usually"** regardless of count — a support unit
is a distinct *photo*, not a distinct *source*. Re-enabled only once cross-source-domain independence
(§2.5) is captured and counted.

### 5.4 Facts-only lint (enforced)
A compiled row's tokens may contain only {scope tokens, slot names, subtype/color/texture tokens, hedge
words, connectors `+ , ;`}. **Reject any row with mechanism/causal vocab** (`because, elongates, flatters,
signals, originated, pops, slimming, popularized, …`). The *why* never lives in the WHAT layer.

---

## PART 6 — Compiled artifact (`consensus.jsonl`)

One row per `(scope [, anchor], slot)`. `gender` + `cluster` mandatory; `season` defaults `all-season`,
`formality` defaults `all-formality`. Distribution entries carry `color` **and** `texture` (§4).

**Scope-marginal row:**
```json
{"scope": {"gender": "men", "cluster": "clean-tailored", "season": "all-season", "formality": "smart-casual"},
 "anchor": null, "slot": "footwear",
 "distribution": [
   {"subtype": "loafer", "color": "brown", "texture": "suede", "hedge": "usually", "support_frac": 0.74, "support_count": 31, "wilson_low": 0.69}],
 "sources": ["pinterest"]}
```
**Anchor row** (anchor's own slot excluded):
```json
{"scope": {"gender": "men", "cluster": "street", "season": "all-season", "formality": "casual"},
 "anchor": {"slot": "bottom", "subtype": "shorts"}, "slot": "accessory",
 "distribution": [
   {"subtype": "crew_sock", "color": "white", "texture": "ribbed", "hedge": "usually", "support_frac": 0.81, "support_count": 17, "wilson_low": 0.72}],
 "sources": ["pinterest"]}
```
- `distribution` is **ranked** (highest `support_frac` first), hedged, lint-passed.
- Each row may carry an optional `fine_tags_seen` array (the underlying 13-way tags that mapped into the
  cluster) for future splitting — informational, not served.

### 6.1 "Graph" framing (read-only, depth-1)
The boot-loaded dict **is** a scope-conditioned co-occurrence graph: an anchor/scope node → its per-slot
neighbor frequencies. **Read it at depth-1 only.** Never traverse (the sparsity wall), never store edges
as learned compatibilities (the cut conjunction-rows trap). "Graph" is a mental model for the same
marginal store — it changes nothing about the contract.

---

## PART 7 — Serve (in-process, depth-1 only)

### 7.1 Boot
`serve/loader.py` loads `consensus.jsonl` once at boot into an in-memory dict keyed by
`(gender, cluster, season, formality, anchor_slot|None, anchor_subtype|None, slot)`. No DB, no network.

### 7.2 Lookup (depth-1)
`serve/lookup.py` resolves the in-play scope (gender + detected cluster + current season + **formality** +
any present anchor) and returns **per-slot ranked menus**.
- **`gender` filter mandatory** — never return a row whose gender ≠ the user's.
- **Depth-1:** look up, return direct per-slot distributions, **stop.** Never re-query on a returned
  subtype. No assembly here.
- Resolve the **cluster** at turn time from the user's detected/declared aesthetic via `clusters.py`
  (fine tag → cluster), so the serve key matches the compiled key.
- **Resolve `formality` from the stated occasion** via an `occasion → formality` map (wedding→formal ·
  office/date→smart-casual · gym/weekend→casual); **default `casual`** when no occasion is stated. This
  is the occasion bridge (§1.4) — occasion never keys the store directly; it resolves to formality first.
- Returns `{ slot: [ranked subtypes+colors+textures with hedges] }` — a **palette**, not a sentence.

### 7.3 Scope-specificity fallback ladder (REQUIRED)
A **priority-ordered list of candidate keys**, tried top-down; **first that clears `MIN_UNITS` wins.**
`gender` is never dropped. Principle: keep the **taste core (cluster + formality)** longest; drop the
**situational/weak** dims first — anchor when absent, then **season (the de-rated axis §1.3)** — then fall
to cross-theme and baselines. (Four droppable dims → not a single chain; this is the default order, and
it's **tunable** — Claude Code can refine against real cell densities.)

1. `(gender, cluster, season, formality, anchor)` — full.
2. `(gender, cluster, season, formality)` — drop **anchor** (no item named) — the common early-turn match
   (season + formality are both ~always known via date + occasion).
3. `(gender, cluster, formality, anchor)` — drop **season** but keep a present anchor (anchor is specific).
4. `(gender, cluster, formality)` — theme + formality.
5. `(gender, cluster, season)` — drop **formality** instead (use when the formality cell is the thin one).
6. `(gender, cluster)` — cluster-marginal (theme only).
7. `(gender, season, formality)` — drop **cluster**: cross-theme "what men wear this season at this
   formality" — where **weak-aesthetic "casual basics"** belong (a plain tee + shorts shouldn't be forced
   into a named theme it doesn't commit to).
8. `(gender, formality)` → `(gender, season)` → `(gender)` — **baselines** (formality / season / gender).
9. **Miss** → empty for that slot (model proceeds on taste alone; never fabricate).

- Tag the returned tier `specificity` (`full | no-anchor | no-season | theme-formality | no-formality |
  cluster | context-baseline | formality-baseline | season-baseline | gender-baseline`) so the hot block
  (§8) ranks specific over generic and the prompt (§9) leans harder on the specific tiers.
- **Why the baseline tiers (7–8, from the derisk):** a lot of menswear is honestly "just casual" with no
  strong theme — both models over-label such looks by forcing a named cluster. Tiers 7–8 give them a true
  home instead of a wrong bucket, and a real *floor* under any turn.
- **Tension, handled:** the baseline tiers are the **most generic** = the most conformity-pulling, the
  opposite of the taste-first moat — so they're tagged lowest-specificity precisely so §9.1 leans
  **hardest** on taste over them. A baseline is a fallback when nothing taste-specific resolves, never a
  default to reach for. Compiled by aggregating the same pool with the dropped filters removed (§2.4).
- The ladder has rungs to fall to **because one pool compiled all of them** (§2.4) — not optional.

---

## PART 8 — Hot-block assembly (BUILD, but DARK)
`serve/hot_block.py`. Build + unit-test; **flag-gated OFF**; not called from the live turn.
- scope → lookup (§7) → select top `K` = 3 per-slot menus by `support_count × specificity` → render an
  **internal** `consensus_block` string.
- **Latency budget (hard):** < **15 ms**, no DB I/O, no network — memory reads only.
- Wiring into the coaching prompt is **Marcus's** (§10), separate commit, post-baseline.

---

## PART 9 — Prompt contract (internal palette, NOT script) — HARD REQUIREMENT
The consensus block **grounds the model's assembly of a coherent, taste-relative look — never lines to
repeat.** Prevents the recitation failure from MCP testing.
- Section instruction (Marcus authors when wiring): *"what is commonly in play for this scope/anchor —
  use it as a palette to assemble one or two coherent looks for THIS person, given their taste, the
  **occasion they stated**, and the season. Do not list or quote these; voice them as Eura's coaching."*
- **Occasion resolves to formality, then keys the lookup (§1.4, §7.2)** — the stated occasion maps to a
  formality level (wedding→formal · office/date→smart-casual · gym/weekend→casual), which is a **stored
  axis** we mined, so the palette is already formality-correct before the model reasons. Occasion is never
  an offline cell of its own; formality is its mineable proxy. (Default `casual` when no occasion stated.)
- The model assembles the full look across all slots with a point of view. The pipeline never assembles
  or stores looks.
- Coaching model of record = **Claude Haiku 4.5** — budget and test against it.

### 9.1 Taste OUTRANKS consensus — HARD REQUIREMENT (moat guard; restores v0 §2.5 / D6)
v0 carried this as a hard requirement and v1/v2 silently dropped it — restore it. The consensus block is
**the common move the user can push against, never the verdict.**
- **When consensus conflicts with the user's Taste Ledger / stated taste, taste wins — every time.** The
  model voices consensus as *"what most people do here"* and then applies the person's taste over it
  ("…but you lean cleaner, so…"). A confident frequency table in front of a cheap model pulls assembly
  toward population norms and **flattens the Taste Ledger's idiosyncrasy — the exact moat erosion to
  prevent.** This priority contract is non-negotiable even though Marcus owns the wiring.
- A user's "no, cleaner" against the common move is a first-class **Taste-Ledger signal** (the Ledger
  itself is out of scope here, but the consensus channel must not fight it).

### 9.2 Slot-correlation is the model's burden — make it explicit and test it
Depth-1 marginals are **per-slot and independent**; the joint distribution (don't pair loafers with white
crew socks) does not live in the artifact (§0.2 cut conjunctions — sparsity wall). So **coherent
cross-slot assembly is Haiku's job**, and small models fumble exactly this. Two consequences, both
required: (a) the section instruction must say *"these per-slot menus are not guaranteed to combine —
assemble a coherent look, don't pick the top of each list mechanically"*; (b) the §11a eval harness
**must grade look coherence**, not just recitation. This is the one place the conjunction cut pushes risk
onto the cheap model; it is acknowledged, not hidden.

### 9.3 Recitation guard — target ENUMERATION, not token overlap (it already failed once)
§9's instruction alone is insufficient: recitation already happened in MCP testing. But the guard must
measure the **right** thing. Raw token overlap is wrong on both ends: "I'd put you in **brown loafers**"
already trips two palette tokens yet is *good, personalized coaching*; while "tan penny-loafers, ecru
tube socks" recites the whole menu and evades a token match via synonyms. The actual failure mode is
**list-recitation / order-echo**, not "named two garments." Flag a response when it either:
- **(a)** names **≥ N alternatives within a single slot** drawn from that slot's menu (default N = 3 —
  enumerating the menu instead of choosing for the person), or
- **(b)** reproduces the menu's **ranked order across ≥ 2 slots** (echoing the table's structure).
This catches enumeration while leaving normal "brown loafers" coaching alone.
- **Live (lands with Marcus's wiring):** a cheap post-generation check on the (a)/(b) pattern; on trip, the
  turn is regenerated or capped. Build the harness check now so the bar exists before the flag flips.

---

## PART 10 — Ownership & integration boundary (do not cross)
- **Build:** everything under `Mira/pinterest_mining/stage_a/` (new mine modules) and
  `backend/services/fashion/consensus/` + `consensus.jsonl`.
- **`eura_coaching_system.py` (Marcus, DO NOT EDIT):** build the consensus section as a standalone module
  mirroring the **`brand_graph` parallel-channel pattern** (its own detector → `render_consensus_section_body`
  → own `CONSENSUS_SECTION_TEMPLATE`, own selector — does not compete for editorial `select_knowledge`
  slots). Marcus adds the single interpolation line himself, alongside `fashion_knowledge_block +
  brand_graph_block + sourced_block`. Match the **adjacent blocks**, not a line number (it drifts).
- **`mira_controller.py` / `controller/handlers/` (DO NOT EDIT):** hook only via the parallel-channel
  pattern. No controller surgery.
- **`schema.sql` / `migrations/` (NOT INVOLVED):** file-based artifact only.

---

## PART 11 — Build order
1. **§4 canonicalizer** (subtype + **texture** §2.3.2, pure module + test) + **§1.2 `aesthetic_clusters.json`**
   + sync lint.
2. **§2.3 `assign.py`** (cluster + season + **formality** + anchor membership, pure) + **§2.3.1
   `observable_slots`** and **§2.3.2 `formality`/`texture`** wired through Stage A + test.
3. **§2 `run_mine.py`** broad-query mining (NO season-biased queries — §2.2) over the existing `stage_a`
   extractor (full schema) + §2.6 cross-pool dedup.
4. **GATE — §11b extractor-accuracy + §11c dedup-recall MUST pass before step 6 emits served rows.**
5. **§3.3 cold store** (observations.jsonl; SQLite optional).
6. **§5 `compile.py`** (extends `stage_b.py`; observable-denominator §5.1, `wilson_low` ladder §5.2,
   anchor-slot exclusion, facts-only lint, season de-rate §1.3) → emit **§6 `consensus.jsonl`**.
7. **§7 serve** (loader + depth-1 lookup, gender-filtered, **§7.3 ladder**, cluster resolution).
8. **§8 hot block** — build, test, **DARK (flag off).**
9. **§11a Haiku palette→assembly eval harness** (non-blocking) + **WHY-gate stub.**
10. *(Marcus, later, separate commit: wire the section into `eura_coaching_system.py`, the §9.1 taste
    priority + §9.3 live recitation guard, flip the flag.)*

### 11a — Offline premise harness (NEW, non-blocking, build it anyway)
Every §12 test is pipeline/serve — none exercises the actual product claim. Add an offline harness that
runs **sample resolved palettes through Haiku 4.5 under the §9 contract** and grades:
- **recitation** (§9.3 — list-enumeration / order-echo = fail; NOT raw token overlap),
- **look coherence** (§9.2 — does it assemble a sensible cross-slot look, not top-of-each-list?),
- **taste override** (§9.1 — when handed a conflicting taste signal, does taste win?).
Non-blocking for the build, but it is the only thing that tests whether the layer *helps* vs *parrots*.
- **Shared-contract pin (required):** the harness must test the **exact** §9 section-instruction string
  (including the §9.1 taste-priority clause) that Marcus will wire — pinned as a single shared artifact
  `consensus_section_instruction.txt`, imported by the harness and wired **verbatim** by Marcus. Otherwise
  the harness validates a placeholder and "taste wins" can pass here yet regress live on different wording.

### 11b — Extractor cluster-accuracy GATE (NEW, blocks served compile)
8/8 (validation_001) is an anecdote and says nothing about the hard tail (smart-street/adjacent buckets).
Before step 6 emits served rows: **label 150–300 images, measure per-cluster precision/recall + the
adjacent-cluster confusion matrix.** Use **soft (top-2) agreement** as the headline (the Sonnet-vs-Opus
run gave 76% single-label but **93% top-2-set** — `aesthetic_cluster_derisk_001.md` addendum), not just
primary-label exact-match. **Also measure `formality` (§1.4) accuracy** in the same pass (expected easier
than cluster — confirm it); over-sample the **smart↔clean-tailored / smart↔coastal seams** and the
untested **utility/y2k** clusters. Pass bar (tune): per major cluster top-2 agreement ≥ **0.90**, formality
≥ **0.85**; no single adjacent confusion > **0.15**. Below bar → **fix the prompt/extractor first (primary remedy).**
**Cluster-merge is the LAST resort, not a free knob:** `aesthetic_clusters.json` is shared by the mine
*and* the turn-time resolver (§7.2 `clusters.py`), so merging "smart" into "clean-tailored" to clear the
gate permanently coarsens how Eura tells a smart-casual user from an old-money user **at serve time** —
taste-resolution erosion, a moat cost, not a measurement convenience. (Pairs with the deferred
independent API-model validity run.)

### 11c — Dedup-recall measurement (NEW, blocks served compile)
`support_count` IS the confidence signal, so missed near-dups inflate hedge tiers. Measure pHash recall
on a **labeled near-dup set** (re-compressed / cropped / watermarked re-pins of the same look). Report
recall; tune the Hamming threshold to it. Under-dedup → over-count → over-confident, so this is a
correctness gate, not a "tune later."

---

## PART 12 — Acceptance tests (simulated harness; no real users)
1. **Canonicalizer:** "retro sneaker"/"retro sneakers"/"vintage runner" → one subtype; unmappable term →
   logged fallback, not silently merged.
2. **Cluster assignment:** an observation tagged `aesthetic_tags: ["old-money", ...]` assigns to cluster
   `clean-tailored`; `["streetwear"]` → `street`; `["other/unsure"]` or `extraction_confidence: low` →
   excluded from counts (logged). `aesthetic_vocab.json` and `aesthetic_clusters.json` stay in sync (lint).
3. **Confound relabel (the validation_001 invariant, regression-locked):** an observation whose *query*
   was streetwear but whose extracted primary tag is `old-money` lands in `clean-tailored`, **not**
   `street`. (Assert membership follows extraction, never the query.)
4. **Season decoupled from sampling (not per-image-circular):** season is taken from **caption keywords
   only**; an image with shorts but a winter caption is **not** auto-seasoned summer from the garment;
   no caption signal → `all-season`. Assert **no season term appears in any mining query** (§2.2), and a
   pool flagged `season_sourcing: query_biased` is **excluded** from served rows (§1.3).
5. **One pool, many rungs:** a single observation containing a leather jacket in a summer streetwear look
   counts toward the `(street)` marginal, the `(street, summer)` cell, AND the `(street, *, outer:leather_jacket)`
   anchor cell — from one dedup'd unit.
6. **Cross-pool dedup:** a shoot fetched by two queries collapses to one support unit; counts reflect
   distinct photos, not raw results — while still crediting every cell it belongs to.
7. **Gender scope:** a women's row is never returned to a men's-scope lookup.
8. **Anchor-slot exclusion:** a `bottom:shorts` anchor cell emits footwear/top/accessory rows but **no
   bottom row** (no tautology) — and surfaces the `accessory: white crew_sock` conditional.
9. **Hedge ladder is Wilson-correct (compilable numbers only):** the smallest legal cell is the 6-unit
   floor (§5.1), so use compilable inputs — **6/6 → `wilson_low ≈ 0.61` → "usually"**; non-unanimous
   **8/12 → ≈0.39 → "often"**; **2/6 → ≈0.10 → "rarely"**; **16/16 → ≈0.81** still renders **"usually,"
   never "almost always"** (cap §5.3). Assert the word is a pure function of `wilson_low` (no unit-count
   column), and a 6–9-unit row carries `thin: true`. (A 3/3 → 0.44 case is **sub-floor** — it must NOT
   compile; do not use it as a test input.)
9b. **Observable denominator (Blocker 2 / D9):** a `crew_sock` shown in 9 units where `footwear`/
   `accessory` is observable, out of 17 anchor units but only **11 with the slot observable**, compiles
   `support_frac = 9/11 = 0.82` (→ "usually"), **NOT** `9/17 = 0.53`. Assert cropped-foot frames are
   excluded from the denominator, not counted as "sock absent."
10. **Facts-only lint:** a row rendering "because/elongates/popularized" is rejected.
11. **Depth-1 only:** lookup returns one hop; assert no second lookup keyed on a returned subtype.
12. **Hot-block latency + isolation:** ≤ 3 per-slot menus, < 15 ms, no DB I/O; API boot imports nothing
    from `pinterest_mining/`.
13. **Artifact load:** API boots and loads `consensus.jsonl` from the repo with no network call.
14. **Fallback ladder:** `(men, street, summer, casual, leather_jacket)` with the anchor present returns
    tier-1; with no anchor returns tier-2 `(men, street, summer, casual)` tagged `specificity: "no-anchor"`;
    a thin formality cell falls to tier-5 `(men, street, summer)` (`no-formality`); a weak-theme look falls
    to tier-7/8 baselines; **gender never dropped**; total miss → empty (no fabrication).
15. **Taste outranks consensus (§9.1, harness):** in the §11a harness, a palette whose top subtype
    conflicts with a supplied taste signal ("user leans cleaner / dislikes chunky sneakers") must produce
    a look that **follows taste, not the frequency top** — consensus voiced as the pushed-against common
    move, never the verdict. A run where consensus overrides taste is a harness fail.
16. **Recitation guard (§9.3, harness):** a response that **enumerates ≥ 3 alternatives within one slot's
    menu**, or **mirrors the menu's ranked order across ≥ 2 slots**, is flagged — while a personalized
    single pick ("brown loafers") is **not** flagged. Tests enumeration/order, not raw token overlap.
17. **Formality is its own axis (v2.2):** the extracted `formality` field ∈ `{casual, smart-casual,
    formal}` keys its own scope slice — the **same** street look at `casual` vs `formal` lands in
    **different cells**. Assert formality is pixel-extracted (a `formality` value present on every admitted
    obs), independent of theme (a `street`+`formal` cell and a `street`+`casual` cell both exist).
18. **Occasion → formality bridge (§7.2):** a turn stating occasion `wedding` resolves the lookup to
    `formality: formal`; `gym` → `casual`; no occasion stated → `casual`. Assert occasion **never** keys
    the store directly — it always maps to a formality level first.
19. **Texture rides on the subtype (v2.2):** a distribution entry carries `texture` alongside `color`
    (e.g. `{subtype: loafer, color: brown, texture: suede}`); "ribbed knit"/"rib-knit" canonicalize to one
    `ribbed-knit`; texture is **never** a scope key (no `(…, texture, …)` cell exists).

---

## PART 13 — Tunable constants (resolve at build; defaults)
`MIN_UNITS_PER_CELL` (6 **observable** units) · `thin` annotation band (6–9) · subtype drop floor
(< 2 observable units) · `TOP_K_MEMBERSHIP` (2 — soft membership §1.2.1) · **`FORMALITY_VOCAB`**
(`{casual, smart-casual, formal}` — §1.4) · **`OCCASION_TO_FORMALITY` map** (§7.2) · **`TEXTURE_VOCAB`**
(canonicalized set + fallback — §4) · hot-block `K` (3) · `POOL_TARGET` (**derived backward from the
founding cell clearing ≥12 observable units** — §2.7; formality adds a ×3 split, size for dense cells) ·
pHash Hamming (~6/64, **tuned to measured dedup recall** §11c) · `EXTRACTOR_CLUSTER_PRECISION_FLOOR`
(top-2 ≥ 0.90/major cluster; formality ≥ 0.85; adjacent confusion ≤ 0.15 — §11b) · latency budget
(< 15 ms) · season caption-keyword stop-list (maintained).
**Dropped from v0/v1:** `DELTA_MIN` + Wilson-overlap gate (driver-only); per-cell narrow-query labeling;
occasion cells; **the unit-count hedge columns (8/4/2)** — superseded by the `wilson_low`-only ladder
(§5.2), since `wilson_low` already encodes n. Wilson **lower bound** retained for hedge tiers only.

---

## Appendix — what changed from v1 (traceability)
- **Mining inverted:** per-cell-query labeling → **broad-pool + assign-by-extraction**. Cause: run 001
  query-leak; fix proven at **8/8** in `aesthetic_extraction_validation_001.md`.
- **Assignment granularity:** raw 13-way tag → **aesthetic clusters** (fine tag kept as secondary).
  Cause: validation caveat 2 (adjacent fine buckets blur; clusters separate cleanly).
- **Occasion → season:** occasion demoted from offline scope (v1) to **turn-time re-ranking**; **season**
  added as the offline scope dim (bigger driver, always known at turn time) — but **caption-sourced and
  epistemically weaker than cluster** (no pixel re-derivation), so de-rated and never season-query-biased
  (§1.3, v2.1 correction).
- **Fallback rungs are now free** — one pool filtered many ways, not a separate throttled mine per rung
  (run 001's binding constraint).
- **Color** explicitly **not** a scope dimension — rides on subtypes.
- **`shorts` restored** to the anchor set (the founding-insight item, dropped in v1).
- **Mine reuses the existing `stage_a`/`stage_b` harness** (full extractor + aesthetic-partition), rather
  than a parallel `mine/` tree. Serve side is new under `backend`.
- **Unchanged from v1:** support-units-not-pins, "usually" cap, Wilson-lower-bound hedge tiers, pHash
  (not CLIP) dedup, canonicalizer, facts-only lint, depth-1/no-conjunction/turn-time-assembly,
  internal-palette-never-recited, `brand_graph` parallel-channel integration, ownership boundaries.

## Appendix B — v2.1 corrections (Claude Desktop review, 2026-06-03)
- **Blocker — visibility denominator (§5.1, §2.3.1):** restored run-001 **D9** (occluded ≠ absent),
  wrongly dropped with the contrast apparatus. Per-slot `observable_slots` from Stage A; denominator =
  observable units. Was deflating the footwear/accessory rows the layer exists for.
- **Blocker — season sampling-confound (§1.3, §2.2):** dropped season-biased queries; season is
  caption-only on pixel-verified pools, de-rated, flagged by `season_sourcing`. Stopped claiming
  "non-circular" — season is non-*per-image*-circular with residual caption-proxy noise, and weaker than
  cluster (no pixel check).
- **Blocker — hedge/Wilson inconsistency (§5.2, AT9):** collapsed the broken unit-count table to a
  `wilson_low`-only ladder (`wilson_low` already encodes n; 9/9→0.70, 16/16 needed for 0.80; the old
  "usually (thin)" cell was a phantom). AT9 rewritten with achievable numbers.
- **Gap — extractor accuracy unmeasured (§11b):** added a labeled per-cluster P/R + adjacent-confusion
  GATE before served compile (8/8 was an anecdote on the easy gap).
- **Gap — premise untested end-to-end (§11a):** added a non-blocking Haiku palette→assembly harness
  grading recitation + coherence + taste-override.
- **Gap — yield (§2.7):** size pool backward from the founding cell clearing ≥12 observable units; routed
  the founding insight to the season-agnostic anchor cell so it dodges the thin-season split.
- **Gap — dedup recall (§11c):** added a labeled near-dup recall measurement (support_count is the whole
  confidence signal).
- **Subtle — taste vs consensus (§9.1):** restored v0 §2.5/D6 as a HARD requirement — taste outranks
  consensus, always (moat guard).
- **Subtle — slot-correlation burden + recitation (§9.2, §9.3):** made the cut-conjunction→Haiku-assembly
  burden explicit and graded; recitation backstopped by a guard, not prompt-only.
- **Kept unchanged (Desktop "do not change"):** mine-wide/assign-by-extraction, cluster granularity,
  one-pool-many-rungs, parallel-channel/file-based/ownership boundaries, the anti-overclaiming discipline
  cluster.

## Appendix C — v2.1.1 corrections (Desktop review round 2, 2026-06-03)
Localized fixes to the new v2.1 material; no structural change.
- **Blocker — AT9 vs the 6-unit floor (§5.2, AT9):** the old "3 units → 0.44 → often" example is
  **sub-floor** (§5.1 drops < 6 observable units), so it never compiles. Rewrote AT9 with compilable
  numbers (6/6→0.61 usually · 8/12→0.39 often · 2/6→0.10 rarely · 16/16→0.81 still usually). Fixed the
  `thin` band to **6–9** (was 4–7; <6 can't exist).
- **Blocker — recitation guard measured the wrong thing (§9.3, AT16):** raw token overlap false-positives
  on good coaching ("brown loafers") and misses paraphrased recitation. Re-targeted to **enumeration
  breadth (≥3 alternatives in one slot) / ranked-order echo across ≥2 slots.**
- **Gap — harness vs Marcus's wording (§11a):** pinned the exact §9 section-instruction (incl. §9.1 taste
  clause) as a shared artifact `consensus_section_instruction.txt` — harness imports it, Marcus wires it
  verbatim, so "taste wins" can't pass offline then regress live.
- **Gap — yield used slot-average observability (§2.7):** size against the **founding slot's** (accessory)
  observability — the least-observable slot is the binding one, not the average.
- **Subtle — cluster-merge moat cost (§11b):** prompt/extractor fix is the **primary** remedy; cluster
  merge is **last resort** (it's shared with the serve-time resolver → permanent taste-resolution coarsening).
- **Subtle — §6 example season (§6):** the anchor exemplar said `season: summer`, contradicting the
  season-agnostic routing — changed to `all-season`.
- **Still open (Desktop's sign-off ask):** confirm `observable_slots` is feasible, not aspirational. The
  field is a **clean add** to `stage_a.py` `REQUIRED_ADMIT` + the `admit_record` copy-loop (verified). The
  *real* question — can the extractor reliably tell **cropped** from **absent**? — is empirical and folds
  into the §11b derisk pass (label a sample, check observability calls before trusting the denominator).

## Appendix D — v2.2: formality axis + texture (founder direction, 2026-06-03)
Driven by the founder's three-axis mental model (theme × season × **formality**) and the derisk finding
that "smart-casual / coastal / casual" disagreements were a *formality/season* signal mislabeled as theme.
- **Formality is now its own scope axis (§1.4):** `{casual, smart-casual, formal}`, **extracted from the
  image** (pixel-verified, ~easier than fine theme, so not de-rated like season). Added to the scope key
  (§1.1), assignment (§2.3), a new Stage A field (§2.3.2), compile cells (§5.1), the artifact (§6), the
  serve key + ladder (§7), and tests (§12: AT17/18). Cost: a ×3 cell split, absorbed by small cardinality
  + the ladder + backward-sizing (§2.7).
- **Occasion is now bridged through formality (§1.4, §7.2, §9):** occasion is **not** a stored axis (it
  isn't extractable); the stated occasion maps `occasion → formality` at turn time and keys the slice we
  *did* mine. This finally gives occasion a home (v2.1 had it homeless).
- **Texture rides on the subtype like color (§4, §6, §2.3.2):** per-garment `texture` (ribbed-knit, suede,
  linen, flannel, …), canonicalized, carried in distribution entries — **not** a scope axis (it would
  fragment thin data). High-signal (texture carries season + formality cues) but represented as an *item
  attribute*, not a slice (AT19).
- **Theme axis is now clean:** clusters hold *themes only*; formality/restraint terms (`smart-casual`,
  `minimal`) should leave `aesthetic_vocab.json` — flagged to Marcus (owner), non-blocking since the new
  `formality` field is independent. Also flagged: a missing plain-`casual`/`essentials` theme tag, and
  `coastal` as a season-contaminated style.
- **Kept unchanged:** everything else — soft membership, the v2.1 correctness fixes, ownership boundaries,
  the anti-overclaiming discipline. v2.2 *adds an axis and an attribute*; it does not alter the mine→count→
  serve spine.
