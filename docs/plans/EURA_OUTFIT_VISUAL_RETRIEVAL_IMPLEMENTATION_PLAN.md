# Eura Outfit Visual Retrieval — Implementation Plan

**Status:** implementation, Railway migration, full catalog sync, and deterministic regression fixes complete on `codex/create-outfit-look-board`. The post-sync full live suite reached 7/9 (78%) Catalog-board yield, then targeted live reruns verified outerwear completeness and comparative-suit filtering. Batch retrieval and bounded Catalog fill ship default-on, with environment variables retained only for emergency rollback; see the revalidation report.
**Branch:** `codex/create-outfit-look-board`
**Depends on:** the dedicated `create_outfit` handler and deterministic `look_board` contract already implemented on this branch
**Primary outcome:** Eura's spoken outfit and the pictures on the coordinated board describe the same look, with materially higher three-slot board coverage and no meaningful response-latency regression
**Non-goals:** no AI-generated collage, no generative product imagery, no return to the dormant upload-era outfit generator, and no synchronous multi-store Shopify fan-out on the voice path

---

## 0. Mandatory model handoff boundary

This document is intentionally split between Terra implementation work and Sol review work.

### Terra may complete

- repository-local implementation through Phase 7;
- migrations, normalization, batch local retrieval, deterministic ranking, bounded Shopify Catalog fill, telemetry, fixtures, and deterministic tests;
- offline/local benchmarks that do not call the live Eura backend or live Shopify Catalog;
- a written implementation handoff using the checklist in Phase 7.

### Terra must stop before

1. **Architectural review.** Do not self-approve the architecture or perform the final cross-system review. Stop after all deterministic tests pass and hand the implementation back for Sol review.
2. **Live MCP validation.** Do not run `eura_mcp` against the real Eura backend, do not seed a remote database, and do not enable production-write bypasses. Live scenario testing is a separate Sol stage after the architecture is reviewed.

Terra's final message should say, in substance: **“Implementation and local tests are complete. Stopped before Sol architectural review and live MCP validation.”** If local tests cannot pass, stop earlier and report the exact blocker; do not advance to either reserved stage.

---

## 1. Why this leg exists

The first live A/B established a clean separation between two problems:

- The new `create_outfit` handler is materially better at composing one decisive outfit in text.
- The image layer is still weak. It resolved only 4 images for 14 recommended slots across the natural and controlled cases, and promoted no coordinated boards.

The board renderer is not the bottleneck. The current resolver searches each garment separately, narrows on words in the product title, and then rejects the broad fallback unless every constraint modifier also appears in the title. That protects the user from obviously wrong pictures, but sparse titles turn valid products into misses. The live controlled case showed the failure directly for a white cotton oxford, camel wool blazer, and dark brown leather loafers.

The correct response is not to weaken the honesty checks. A missing image is less damaging than an image that contradicts Eura. The work is to improve candidate supply, metadata, retrieval, and outfit-level selection while keeping the existing fail-closed behavior.

Baseline evidence: [`evals/outfit-creation/Live_AB_2026-09-15.md`](../../evals/outfit-creation/Live_AB_2026-09-15.md).

---

## 2. Architectural decision

Use a **hybrid local-first visual retrieval pipeline**:

```text
Eura finishes one spoken outfit
              |
              v
existing garment extractor + gates
              |
              v
one batched local_products query for all eligible slots
              |
              v
structured per-slot matching + deterministic outfit-level selection
              |
       complete enough for a board?
          /                    \
        yes                     no
        |                       |
        v                       v
promote immediately      bounded Shopify Catalog fill
                                |
                       complete before deadline?
                          /              \
                        yes               no
                        |                 |
                        v                 v
                 promote board       honest strip/none
```

The response remains available before image work. All retrieval stays in the existing deferred visual task, so none of this belongs on the speech-critical path.

### Why not four or five direct Shopify queries on every outfit?

- The local table is faster, stable, testable, and already refreshed daily.
- The existing Shopify Catalog transport is globally paced at roughly 1.8 calls/second. Concurrent Python tasks do not remove that account-level pacing.
- External calls introduce auth, throttling, transient failure, and tail-latency risk.
- Most turns should become local hits as catalog coverage improves; external retrieval should be an exception, not the main request path.

### Why not an image model or LLM-generated collage?

The client already renders the selected products as one native 4:5 board. A generated collage adds cost, seconds of latency, and a new fidelity problem: the model may alter the actual garments. The current failure is choosing the right source images, not arranging them. Keep composition deterministic.

### Existing systems to reuse

- `backend/services/mart/reference_card.py` for extraction, recommendation/novelty/ownership/photo gates, recent-image suppression, and the public card contract;
- `backend/services/shopify/normalize.py` for canonical product ingestion;
- `backend/scripts/sync_shopify_products.py` and the existing daily cron for catalog refresh;
- `backend/services/mart/retrieval/catalog_client.py` for Shopify Catalog auth, pacing, retry, and error semantics;
- `backend/services/mart/retrieval/taxonomy.py`, `catalog_mapper.py`, and `guard.py` for external category mapping and validation;
- `backend/services/look_board/promote.py` and the atomic frontend `look_board` renderer.

### Existing systems not to reuse directly

- Do not route outfit visuals through the complete `CatalogRetriever`. It is designed for shopping feeds and can cascade into SerpAPI with much longer timeouts. Outfit visuals require a small fixed call budget and a short deadline.
- Do not merge `product_library` into this path. It is the older Mart/inspiration FashionCLIP store with a different lifecycle and contract. `local_products` remains the canonical fast product-image index.
- Do not reactivate `backend/methods/generation/`.
- Do not add a second deferred scheduler or a second garment parser.

---

## 3. User-facing contract

The visual system must follow these rules:

1. The spoken recommendation is authoritative. Retrieval may illustrate it; it may not rewrite it.
2. One board contains one item per body slot and no alternatives.
3. Category and explicit color must agree with Eura's words.
4. A visible subtype must agree when Eura named one: loafers cannot become generic sneakers; cargos cannot become dress trousers.
5. An owned item is shown only with the user's own image. Never substitute a stock image for an owned piece.
6. Core slots are selected before accessories. An accessory may be a fourth or fifth finishing slot, but it must never displace the top, bottom/full-body piece, footwear, or necessary outerwear.
7. Missing or uncertain candidates degrade to the existing strip or no image. They do not produce a misleading board.
8. The board and reference strip remain mutually exclusive.
9. Clarification behavior remains owned by `create_outfit`; retrieval must not ask follow-up questions or delay the spoken answer.

For V1, a board remains eligible with three distinct core slots and at least two renderable images, matching the current promoter. Do not lower that threshold to manufacture coverage.

---

## 4. Data model and normalization

### 4.1 Add migration `075_enrich_local_products_for_outfits.sql`

Extend `local_products` rather than creating another primary catalog. Add only fields that can be deterministically populated from Shopify data:

```sql
materials          TEXT[] NOT NULL DEFAULT '{}'
silhouette_tags    TEXT[] NOT NULL DEFAULT '{}'
formality_tags     TEXT[] NOT NULL DEFAULT '{}'
aesthetic_tags     TEXT[] NOT NULL DEFAULT '{}'
image_quality      SMALLINT NOT NULL DEFAULT 0
metadata_version   SMALLINT NOT NULL DEFAULT 1
```

Add GIN indexes for `materials`, `silhouette_tags`, `formality_tags`, and `aesthetic_tags`. Do not add an embedding/vector column in this leg. The candidate pool is small after category and presentation filtering, and deterministic structured matching is easier to audit.

Before finalizing the migration, verify that migration 075 is still unused. Add it to the migration list in `backend/api/main.py` in numeric order.

### 4.2 Extend `backend/services/shopify/normalize.py`

Create small pure extractors for the new fields. Sources, in descending confidence:

- structured Shopify options and tags;
- `product_type`;
- word-bounded title tokens.

Do not infer unsupported facts. An empty array means unknown, not false.

Recommended initial vocabularies:

- material: cotton, linen, wool, merino, cashmere, denim, corduroy, leather, suede, canvas, silk, nylon, polyester, fleece;
- silhouette: slim, fitted, straight, relaxed, oversized, wide, cropped, tapered, boxy;
- formality: casual, smart-casual, business-casual, formal, evening, workwear, athletic;
- aesthetic: minimal, classic, preppy, rugged, streetwear, workwear, sporty, western, technical.

Keep vocabularies closed and versioned. Each extractor needs false-positive tests before a token is admitted. Reuse existing color/category/gender logic rather than duplicating it.

`image_quality` is a deterministic ingestion score, not computer vision. Suggested scoring:

- +2 for HTTPS URL;
- +2 for a Shopify product image rather than an absent/placeholder image;
- +1 when dimensions are present and at least 600 px on the short side;
- +1 when the image is the primary product image;
- clamp to a documented 0–6 range.

If `/products.json` does not expose dimensions reliably, omit that point and test the actual available fields. Do not make a network image probe part of request-time retrieval.

### 4.3 Extend the sync path

Update:

- `_UPSERT_COLUMNS` and row construction in `backend/scripts/sync_shopify_products.py`;
- the `ON CONFLICT` update list;
- normalization and database integration tests in `backend/tests/test_shopify_local_index.py`.

The sync remains idempotent and daily. Existing rows are naturally backfilled on the next successful sync. Do not perform a large external backfill inside the migration itself.

### 4.4 Preserve catalog provenance

The locally synced brand catalog is vouched, first-party supply. Do not write ungated Shopify Global Catalog results into `local_products`, because doing so would silently change the trust meaning of that table.

Add a separate cache table in the same migration:

```sql
outfit_visual_cache
  cache_key TEXT PRIMARY KEY
  query_text TEXT NOT NULL
  presentation_scope TEXT NOT NULL
  canonical_category TEXT NOT NULL
  result JSONB NOT NULL
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
  expires_at TIMESTAMPTZ NOT NULL
```

The cached `result` must already be mapped, guarded, and reduced to an internal allowlist. Default TTL: 24 hours. Cache misses and expired rows must never block local retrieval. This table is required for the first implementation; a process-local-only cache would have poor hit rates across workers and deployments.

---

## 5. Outfit-level retrieval service

Create `backend/services/look_board/retrieval.py`. Keep it independent of controller code and expose one async entry point:

```python
async def resolve_outfit_visuals(
    phrases: list[str],
    *,
    gender: str,
    style: StyleContext,
    palette: tuple[str, ...],
    seen_images: frozenset[str],
    deadline_seconds: float | None = None,
) -> OutfitVisualResult:
    ...
```

Create internal typed models in `backend/services/look_board/models.py` or a private adjacent module:

```text
OutfitSlotRequest
  index
  phrase
  public_slot
  canonical_category
  explicit_colors[]
  subtype
  materials[]
  silhouette_tags[]
  constraint_tags[]
  is_core

OutfitCandidate
  slot_index
  product identity/provenance
  category/colors/materials/silhouette/formality/aesthetic
  image URL and image quality
  match evidence
  numeric score

OutfitVisualResult
  cards[]
  slot outcomes[]
  local duration/candidate counts
  external duration/call counts/cache status
  terminal surface eligibility
```

Do not expose internal scoring or provenance fields to the phone. Conversion to `REFERENCE_CARD_FIELDS` and the existing look-board whitelist remains the final transport step.

### 5.1 Build requests from the existing extractor

`resolve_reference_cards` remains responsible for deciding which garment phrases are eligible. Refactor only after its text gates have produced `survivors`:

- retain `extract_garments`, novelty, recap, interrogative, ownership, photo, and recent-card checks;
- convert survivors to `OutfitSlotRequest` once;
- keep the current single-card behavior available behind the rollout flag;
- avoid parsing the LLM response a second time.

Extract structured requirements using existing helpers first:

- `canonical_garment`, `subtype_token`, and `detected_colors` from `garment_vocab.py`;
- `slot_of_known` from `reference_card.py`;
- the style context already resolved for the turn;
- a new small material/silhouette tokenizer shared with normalization so query and index use one vocabulary.

### 5.2 One local database round trip

Add `batch_query_local_products` to `backend/services/shopify/query.py`, or place the SQL helper in the new retrieval module if that avoids changing the feed-facing function.

Requirements:

- one `ClosetDatabase` connection and one SQL execution for all requested slots;
- use a `VALUES` CTE containing `(slot_index, canonical_category)` and join it to `local_products`;
- filter `available`, presentation/gender, non-empty image URL, and requested categories in SQL;
- return at most 40 candidates per slot with `ROW_NUMBER() OVER (PARTITION BY slot_index ...)`;
- order the SQL pre-limit by image quality, freshness, and stable product identity, never random order;
- select every structured field needed by the ranker;
- retain `query_local_products` unchanged for feed/shop callers.

The test contract must verify one `execute` call for a four-slot outfit. The existing `asyncio.gather` around per-garment queries does not meet this requirement because the shared pool serializes access.

### 5.3 Three-state constraint matching

Replace title-only `all(modifier in title)` logic for the outfit path with structured states:

```text
MATCH        metadata explicitly supports Eura's phrase
CONTRADICT   metadata explicitly conflicts with Eura's phrase
UNKNOWN      catalog lacks evidence either way
```

Eligibility policy:

| Attribute | MATCH | UNKNOWN | CONTRADICT |
|---|---|---|---|
| category | keep | reject | reject |
| presentation/gender | keep | follow existing strictness flag | reject |
| explicit color | keep | reject for board; may remain strip-ineligible | reject |
| explicit subtype | keep | reject when the subtype is visually defining | reject |
| silhouette | reward strongly | allow with penalty | reject only for direct opposites |
| material | reward | allow with penalty unless function-critical | reject direct opposites |
| formality/aesthetic | reward | neutral | penalize; reject only severe conflict |

Visually defining subtype examples: loafer, Chelsea boot, cargo, blazer, trench, polo, camp-collar shirt. Keep this set explicit and tested. Do not generalize from arbitrary adjectives.

Function-critical material examples: leather footwear when Eura explicitly says leather; insulated/waterproof outerwear in a weather-dependent recommendation. If confidence is unavailable, omit the image rather than imply performance.

This policy intentionally remains strict on color. The user's main complaint is that images do not match the words, and color is immediately visible.

### 5.4 Deterministic per-candidate score

Score only eligible candidates. Suggested weights are starting constants and must be named:

```text
+40 explicit color match
+30 exact visually defining subtype
+18 silhouette match
+14 material match
+10 formality overlap
+10 aesthetic/style-lane overlap
 +6 whole-response palette compatibility
 +4 high image-quality score
 +3 recent catalog freshness
-25 severe formality/aesthetic conflict
-15 unknown silhouette when explicitly named
-10 unknown material when explicitly named but non-critical
```

Do not let brand popularity dominate semantic fidelity. Brand/taste preference may break a near tie after category, color, subtype, and silhouette.

Every score needs a compact reason list for logs/tests, for example `color_match`, `subtype_unknown`, `style_overlap`, rather than an opaque number.

### 5.5 Outfit-level selection

Selecting the highest-scoring row independently for every slot can still create an incoherent set. Use a bounded deterministic combination search:

1. retain the top 5 candidates per core slot and top 3 for an accessory;
2. enumerate combinations when the space is at most 3,125 (`5^5`); otherwise use a beam of 30;
3. score each combination as the sum of individual scores plus pairwise compatibility;
4. choose the highest score with stable product identity as the final tie-breaker.

Initial pairwise compatibility should remain small and interpretable:

- reward shared formality tags;
- reward shared aesthetic tags;
- reward palette compatibility using a checked-in color relationship table;
- penalize duplicate products/images and contradictory formality;
- prevent more than two products from one brand unless fewer brands can fill the look honestly.

Do not ask an LLM to rerank candidate images. It adds latency and makes selection harder to reproduce. The spoken model already chose the creative direction; retrieval is an evidence-matching problem.

### 5.6 Core-slot and accessory policy

Classify `top`, `bottom`, `full`, `feet`, and occasion-required `outerwear` as core. `accessory` is optional.

- Fill and score core slots first.
- Add at most one accessory in this leg.
- Never make an external call solely for an accessory.
- Never reject an otherwise valid three-core-slot board because the accessory did not resolve.
- Never allow an accessory to consume the final slot while an extracted core piece remains unresolved.

This makes the pipeline accessory-ready without expanding the outfit-generation prompt yet. Whether Eura should mention accessories more often is a later stylist-quality decision, not a sourcing prerequisite.

---

## 6. Bounded external fill

External fill is a coverage safety net after the local batch, not the default retrieval method.

### 6.1 Reuse the narrow layers

Create `backend/services/look_board/catalog_fill.py` and reuse:

- `CatalogClient.search` for auth, token cache, global pacing, retry, and proper 429/error handling;
- `taxonomy_ids_for` for category restriction;
- `map_products` for wire normalization;
- `apply_guard` for category/presentation backstops.

Do not call `CatalogRetriever.search`, because its feed-oriented fallback can invoke SerpAPI and exceed the visual latency budget.

### 6.2 Trigger policy

Only trigger when all are true:

- `EURA_OUTFIT_CATALOG_FILL_ENABLED` is on;
- the local batch cannot produce three honest core slots or is missing a required core slot;
- Shopify Catalog credentials are configured;
- the deferred visual deadline still has time remaining.

Query at most two unresolved core slots. Prioritize, in order:

1. a missing torso/full-body slot;
2. missing bottom;
3. missing footwear;
4. occasion-required outerwear.

Accessories never trigger it.

### 6.3 Deadline and call budget

Add configuration in `backend/utils/config.py`:

```text
EURA_OUTFIT_BATCH_RETRIEVAL_ENABLED=off
EURA_OUTFIT_CATALOG_FILL_ENABLED=off
EURA_OUTFIT_CATALOG_FILL_TIMEOUT_SEC=1.8
EURA_OUTFIT_CATALOG_FILL_MAX_CALLS=2
EURA_OUTFIT_VISUAL_CACHE_TTL_SEC=86400
```

Read flags at call time, matching the current visual-card rollback pattern.

Implementation requirements:

- local retrieval is attempted first;
- cache lookups occur before external calls;
- unresolved slot calls may be scheduled concurrently, but the shared Catalog rate limiter remains authoritative and will pace them;
- wrap the whole fill operation in one `asyncio.timeout`, not an independent full timeout per slot;
- use `asyncio.to_thread` for the synchronous Catalog client;
- extend `CatalogClient.search` with optional `deadline_monotonic` and `max_attempts` parameters, preserving today's defaults for every existing caller;
- before token exchange, rate-limit acquisition, HTTP request, and retry sleep, compute the remaining budget and stop with `CatalogError` when none remains;
- cap the HTTP timeout and retry sleep to the remaining deadline;
- do not rely on cancelling `asyncio.to_thread` alone: cancellation cannot stop a request already running in a worker thread;
- cancel/ignore any late result at the async boundary as defense in depth;
- never invoke SerpAPI from this path;
- never delay or replace the spoken answer;
- a timeout/error produces the same honest strip/none behavior as today.

The 1.8-second starting deadline is a hypothesis, not a release promise. Sol must reassess it using live tail measurements in Phase 8.

### 6.4 Validate and rerank external rows identically

External rows must pass the same category, presentation, explicit-color, subtype, image, novelty, and duplicate gates as local rows. Source is not permission to relax fidelity.

Merge external candidates into the unresolved slot only, then rerun the bounded outfit-level selector. Never replace a stronger valid local match merely because an external call returned.

### 6.5 Cache behavior

Cache only successful, guarded candidate sets. Key on a normalized fingerprint:

```text
presentation | category | subtype | explicit_colors | material | silhouette
```

- TTL 24 hours initially;
- negative results are not persisted in V1;
- cache errors are fail-open;
- cache payloads contain no user ID, request text beyond the normalized query, or conversation data;
- persist through the separate `outfit_visual_cache` table from migration 075;
- bound cleanup by deleting expired entries in small batches from the existing daily Shopify sync job, after the product sync succeeds;
- if cache persistence is the only blocker to a reviewable implementation, stop and raise it at the Sol architecture gate rather than silently substituting a different cache design.

---

## 7. Integration, telemetry, and deterministic verification — Terra's final phase

### 7.1 Reference-card integration

Refactor `resolve_reference_cards` conservatively:

- preserve all pre-lookup gates and outcome semantics;
- when `EURA_OUTFIT_BATCH_RETRIEVAL_ENABLED` is on and the deferred marker requests `surface=look_board`, use `resolve_outfit_visuals` once;
- ordinary fashion-question reference cards remain on the existing lookup path for this leg;
- pass resolved cards into the existing `promote` function;
- if promotion fails, return the honest resolved cards as the reference strip;
- send only one sidecar artifact.

This limits blast radius: the new retrieval path initially serves dedicated outfit turns, while ordinary coaching cards remain byte-compatible.

If accessing `surface=look_board` from the resolver would introduce a controller/service dependency, thread an explicit `visual_mode="outfit"` argument through `_maybe_reference_cards` and the deferred marker. Do not read controller state from the service layer.

### 7.2 Logging and metrics

Emit one structured summary per outfit visual resolution:

```text
[OUTFIT_VISUAL]
  turn_id
  requested_slots
  core_slots
  local_query_ms
  local_candidates_by_slot
  local_match/miss/contradiction counts
  catalog_cache_hits
  catalog_calls
  catalog_ms
  selected_sources
  final_slots
  board_promoted
  terminal_reason
  total_visual_ms
```

Use enumerated terminal reasons:

- `board_local`
- `board_catalog_fill`
- `strip_insufficient_slots`
- `strip_missing_required_core`
- `no_honest_matches`
- `catalog_disabled`
- `catalog_unconfigured`
- `catalog_timeout`
- `catalog_error`
- `promotion_rejected`

Never log secrets, auth tokens, full catalog payloads, or user identifiers beyond the existing safe turn identifier.

Keep existing `[REFCARD]` outcomes so historical dashboards remain usable. Add structured slot detail rather than replacing them.

### 7.3 Deterministic fixture suite

Add focused files:

- `backend/tests/test_outfit_visual_retrieval.py`
- `backend/tests/test_outfit_visual_ranking.py`
- `backend/tests/test_outfit_catalog_fill.py`
- extend `backend/tests/test_shopify_local_index.py`
- extend `backend/tests/test_reference_card.py`
- extend `backend/tests/test_look_board.py`

Minimum cases:

1. four outfit slots produce one SQL execution;
2. white cotton oxford beats blue oxford and unknown-color oxford;
3. camel wool blazer never resolves to a camel overshirt;
4. leather loafer never resolves to a sneaker or boot;
5. wide black cargos do not resolve to slim dress trousers;
6. unknown non-critical material may rank below an exact match without being mislabeled;
7. function-critical material unknown is rejected;
8. direct gender contradiction is rejected;
9. repeated image is replaced by the next valid candidate;
10. duplicate images/products cannot occupy multiple slots;
11. outfit-level selection chooses a coherent second-best combination over incoherent independent winners;
12. accessory is omitted before it displaces a core slot;
13. accessory miss does not trigger Catalog;
14. local three-slot success performs zero Catalog calls;
15. Catalog fills no more than two missing core slots;
16. Catalog timeout returns local strip/none without raising;
17. Catalog 429/error is distinguishable from a genuine empty;
18. external candidates pass the same hard gates;
19. cache hit performs zero external calls;
20. feature flags off preserve the current resolver output;
21. ordinary `fashion_question` cards do not enter the new outfit batch path;
22. shop-owned surface still wins and no board is sent;
23. public board/card payloads contain no internal score, brand, price, cache, or provenance fields;
24. migration and sync remain idempotent.

Use the live A/B misses as checked-in fixtures, but use synthetic catalog rows. Deterministic tests must not need Shopify credentials, SerpAPI, Anthropic, OpenAI, Hume, or a remote database.

### 7.4 Local benchmark

Add a small benchmark or timed test harness that reports, without enforcing fragile CI timing:

- local batch query duration for 1, 3, 4, and 5 slots;
- ranking duration for top-5 candidates across 5 slots;
- number of DB executions;
- simulated Catalog deadline behavior.

Initial engineering targets:

| Measure | Target |
|---|---:|
| Local DB executions per outfit | 1 |
| Local retrieval, co-located p95 | <= 350 ms |
| In-process ranking p95 | <= 25 ms |
| External calls per outfit | 0 normally; max 2 on miss |
| External fill hard deadline | 1.8 s initially |
| Added spoken-response latency | 0 ms by architecture |

Do not fake a co-located latency claim from a developer laptop. Record environment and separate SQL execution time from network RTT.

### 7.5 Terra completion checklist

Before stopping, Terra must leave:

- all implementation changes on the current feature branch;
- `git status --short` captured in the handoff;
- exact test commands and pass/fail counts;
- any skipped integration tests identified with reasons;
- migration number and schema changes listed;
- feature flags and defaults listed;
- a short file-by-file summary;
- known risks and unresolved decisions;
- no live MCP transcript;
- no claim that the architecture or user experience is validated.

### Mandatory stop

After the deterministic suite and handoff are complete, **stop**. Do not perform Phase 8. The next active model should be Sol.

---

## 8. Sol-only architectural review and live MCP validation

This phase is deliberately not part of Terra's implementation run.

### 8.1 Architectural review

Sol should review before any live test:

- whether one batched local query truly replaced N slot queries;
- whether ordinary reference cards and shopping retrieval remain unaffected;
- whether the implementation reused `CatalogClient` without inheriting long SerpAPI fallback behavior;
- whether all external work is deferred from speech;
- whether structured matching is strict on visible contradictions and honest about unknowns;
- whether the global ranker is deterministic, bounded, and explainable;
- whether first-party `local_products` provenance remains uncontaminated;
- whether cancellation, timeout, rate limiting, and cache behavior are safe;
- whether feature flags can independently disable batch retrieval and Catalog fill;
- whether private scoring/catalog fields are stripped at transport;
- whether the new migration and sync behavior are operationally safe;
- whether the patch is too large and should be split before live testing.

Any architectural corrections should be implemented and the deterministic suite rerun before proceeding.

### 8.2 Live MCP validation

Only after architectural approval, run the Python `eura_mcp` validation suite against the real Eura backend. Preserve the production-write guard. Use safe test identities and do not bypass remote DB protections.

Run at least these scenarios:

1. smart first date, deliberately underspecified, confirming Eura asks the venue-formality question before creating the outfit;
2. smart first date after clarification;
3. rugged dinner around burgundy pants;
4. baggy bold going-out look;
5. polished business-casual dinner using the prior white oxford/camel blazer/loafer miss;
6. warm-weather casual date;
7. cold/rainy occasion with function-critical outerwear;
8. minimal monochrome look;
9. one look with a light accessory;
10. a refinement such as “make it more understated and swap the shoes.”

Run each scenario with:

- current path / batch flag off;
- batch local retrieval on, Catalog fill off;
- batch local retrieval on, Catalog fill on.

Capture:

| Metric | Required reading |
|---|---|
| Occasion fit | human rating: wrong / acceptable / strong |
| Outfit distinctiveness | basic / considered / stylist-grade |
| Text-image agreement | per slot and per outfit |
| Core slot coverage | resolved core slots / requested core slots |
| Board yield | eligible turns producing a board |
| Wrong-category rate | must remain zero in the scenario set |
| Explicit-color contradiction | must remain zero |
| Local-only board share | how often no external call was needed |
| Catalog fill rate | turns and slots using external supply |
| Catalog timeout/error rate | separate from honest empty |
| Response latency | p50/p95 and comparison to baseline |
| Deferred visual tail | p50/p95 from response ready to artifact |
| External calls | mean, p95, and maximum per outfit |

### Release gates

Do not recommend enabling Catalog fill broadly unless the live run shows:

- zero wrong-category and explicit-color contradictions in the reviewed scenario set;
- at least 70% of eligible turns produce a three-core-slot board;
- at least 80% slot-level text-image agreement under human review;
- no measurable regression in spoken response latency beyond normal run variance;
- visual-tail p95 at or below 2.5 seconds for Catalog-filled boards;
- maximum two Catalog calls per outfit;
- errors/timeouts degrade to the honest current behavior.

If quality improves but the 1.8-second fill deadline misses too often, do not simply lengthen it. First inspect cache hit rate, query breadth, and local coverage. A board arriving late enough to feel disconnected from the spoken answer is not a win.

---

## 9. Catalog expansion strategy

Do not make “number of brands” the success metric. The repo currently configures substantially more than the original eight-brand migration comment, and previous expansion work already found that category breadth matters more than depth.

Build a coverage report from `local_products` grouped by:

- presentation scope;
- canonical category and public board slot;
- explicit color coverage;
- material/silhouette metadata coverage;
- formality/aesthetic tag coverage;
- valid-image rate and image-quality distribution;
- productive distinct products after colorway dedup;
- observed outfit miss reason.

Use the report to add brands that fill measured gaps. Prioritize:

1. thin core categories, especially footwear and tailored layers;
2. women's and unisex coverage before any mixed-presentation rollout;
3. broad price/formality tiers;
4. aesthetics missing from the current heritage/prep-heavy pool;
5. reliable first-party feeds and usable product photography.

Brand additions still pass the existing brand graph/vouching policy and `/products.json` recon. Keep them in a separate, reviewable commit because curated fashion-data changes have their own repository safeguards.

Catalog expansion and smarter retrieval reinforce each other:

- metadata/ranking makes existing rows usable;
- additional brands/categories reduce external fill frequency;
- miss telemetry determines what to ingest next;
- the external fallback provides graceful coverage while the local catalog catches up.

---

## 10. Rollout order and rollback

Recommended rollout:

1. deploy migration and sync enrichment with all new request-path flags off;
2. run a full catalog sync and generate the coverage report;
3. enable `EURA_OUTFIT_BATCH_RETRIEVAL_ENABLED` only for internal/test traffic;
4. perform Sol live A/B with Catalog fill off;
5. enable Catalog fill for internal/test traffic and repeat;
6. choose thresholds/deadline from observed data;
7. canary batch retrieval, then Catalog fill separately;
8. expand catalog based on miss telemetry;
9. consider accessory-generation changes only after core board quality is stable.

Rollback is independent:

- batch retrieval off restores the current per-garment resolver;
- Catalog fill off preserves the new local ranker without external latency/cost;
- look board off restores the reference strip;
- create outfit off restores legacy routing behavior;
- schema additions remain inert and do not need destructive rollback.

Never make rollback depend on deleting catalog data or reversing the migration.

---

## 11. Suggested commit sequence

Keep commits narrow enough for Sol to review independently:

1. `catalog: add structured outfit metadata to local products`
2. `catalog: populate outfit metadata during shopify sync`
3. `look-board: add batched local visual retrieval`
4. `look-board: add deterministic outfit candidate ranking`
5. `look-board: integrate batch resolver behind flag`
6. `look-board: add bounded shopify catalog fill`
7. `evals: add outfit visual fixtures telemetry and benchmark`
8. curated brand additions, if any, in a separate data-focused commit

Do not combine controller routing changes with retrieval internals. The dedicated handler is already implemented and is not being redesigned in this leg.

---

## 12. Definition of done for this implementation leg

Terra's implementation portion is done when:

- outfit turns can resolve all eligible slots from one local DB execution;
- local ranking uses structured evidence and deterministic outfit-level cohesion;
- explicit category/color/subtype contradictions remain fail-closed;
- bounded Shopify Catalog fill exists behind an independent default-off flag;
- Catalog fill makes at most two calls and can never fall through to SerpAPI;
- all external work remains outside spoken response latency;
- accessory handling is optional and subordinate to core slots;
- transport remains one atomic board or one strip, never both;
- deterministic tests pass and flags-off behavior is preserved;
- Terra produces the Phase 7 handoff and stops.

The feature is **not** considered product-validated at that point. It becomes eligible for rollout only after Sol completes the architectural review and live MCP validation in Phase 8.
