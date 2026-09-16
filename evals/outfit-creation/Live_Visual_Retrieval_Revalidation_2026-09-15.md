# Eura Outfit Visual Retrieval — Sol Revalidation

Date: 2026-09-15
Branch: `codex/create-outfit-look-board`
Result: **code regressions fixed, migration 075 applied, and batch retrieval/Catalog fill ship default-on**

## Operational completion and final regression pass

- Migration 075 was applied transactionally to the configured Railway database. All seven new
  `local_products` enrichment columns and the separately-provenanced `outfit_visual_cache` table
  are present.
- The authorized full catalog sync updated **19,451 products across 30 successful brands**. Needles
  had one transient TLS failure; the sync completed with exit 0 under its documented three-brand
  systemic-failure threshold. It can refresh normally on the next scheduled run.
- The post-sync coverage report is schema-ready: 13,384 available products, image-quality scores on
  13,337 rows, and material metadata on 43.6% of image-bearing rows. Silhouette, formality, and
  aesthetic metadata are currently sparse (6.6%, 3.5%, and 5.2% respectively), so those should be
  treated as positive ranking signals rather than mandatory requirements.
- The post-sync complete live suite promoted **7/9 Catalog boards (78%)**, clearing the 70% yield
  gate. It retained correct colors/categories in the formerly failing sneaker, glove/watch,
  oatmeal, monochrome, and Chelsea-boot cases. Median batch-local visual time was about 160 ms;
  Catalog boards stayed below the 2.5-second budget.
- The full rerun found that a three-piece board could omit an explicitly named outer layer. The
  resolver now uses its bounded Catalog fill for any missing primary outer layer, and promotion
  refuses a board that would omit one. It also maps overcoats to outerwear and ignores comparative
  language such as “not looking like a suit.” Targeted live reruns then returned a complete
  business-casual board (camel blazer, white oxford, navy trousers, brown loafers) and a complete
  cold/rain board including the waxed field jacket. The first-date rerun correctly produced a
  three-piece board when no outer layer was actually named.

Focused regression result after this final pass: **306 passed, 6 skipped**.

## Fix pass completed after the initial verdict

The failures below were used as regression cases rather than accepted as the final state. The
follow-up implementation now:

- lets explicit footwear product types override cross-region title words while retaining real
  footwear subtypes such as loafer and Chelsea boot;
- rejects an unconfirmed persisted category at request time, so a stale catalog row fails closed;
- recognizes `oatmeal`, carries monochrome intent from the user's request, and rejects a visible
  contradictory color;
- preserves the full Chelsea-boot phrase through outfit extraction;
- prefers merchant images labelled front/flat/product over model/editorial imagery;
- treats glove heads and watch cases/boxes as non-watch products, and lets a structured cardigan
  product type override Belstaff's ambiguous `WATCH` model name; and
- gives each live run a fresh test identity, preventing conversation/card history from contaminating
  the A/B result. The harness also supports `--scenario` for focused live regressions.

Focused backend result after all fixes: **254 passed, 6 skipped**. A read-only audit of the live
catalog's 18 stored watch rows confirms that request-time validation keeps 11 actual watches and
rejects or reclassifies all 7 false rows (two cardigans, three gloves, one watch case, one watch box).

The clean full live rerun after the first five fixes promoted **6/9 boards (67%)**, up from 5/9.
Median outfit response latency was **4,308 ms**. Median visual latency was **550 ms legacy**, **264 ms
batch-local**, and **1,348 ms batch plus Catalog**; Catalog's maximum was **1,499 ms**, inside the
2.5-second budget. That run exposed the final ambiguous `WATCH FULL ZIP` row. A subsequent focused
live MCP rerun after its fix returned a real silver watch, produced a complete four-piece accessory
board, routed to `create_outfit`, and had no controller error.

The board-yield gate is still narrowly below the 70% rollout threshold. The two truthful misses
(warm-weather and monochrome) now fail closed instead of substituting the wrong color/category; the
rugged case intentionally retains the user's burgundy pants without pretending a catalog product is
their owned item. Do not weaken those truthfulness rules to manufacture a board. Migration 075 was
applied to the configured Railway database on 2026-09-15; run a full catalog sync, inspect the coverage
report, and then run this complete suite once more before
enabling either flag.

## What passed

- All nine live prompts routed to `create_outfit` without controller errors.
- The underspecified first-date prompt asked about the venue before creating an outfit.
- Outfit text fit the requested occasions. It was generally considered, but business-casual and warm-weather looks remained familiar formulas rather than consistently stylist-grade.
- Median generated-outfit response latency was 4,806 ms across the nine final outfit turns.
- Median deferred visual time was 678 ms for legacy, 238 ms for batch-local, and 711 ms for batch plus Catalog. The observed Catalog maximum was 1,417 ms, below the 2.5-second gate.
- Focused backend validation: 157 passed, 6 skipped. Frontend: 82 passed. Targeted frontend lint: zero errors.

## Release gates that failed

| Gate | Observed |
|---|---:|
| Catalog board yield | 5/9 (56%); required at least 70% |
| Wrong-category contradictions | At least 3 promoted slots; required zero |
| Explicit-color contradictions | At least 3 returned slots/strip images; required zero |
| Strict board-slot text/image agreement | About 11/18 (61%); required at least 80% |

Legacy and batch-local promoted 0/9 boards in this rerun. Catalog fill promoted baggy-bold, business-casual, cold/rain, accessory, and refinement boards.

## Concrete failures

1. A `deep navy ribbed knit` slot showed a navy sneaker. The live row is `The Royale Knit 2.0 - Navy`, stored as category `knit`; its product type is `Men's Shoes`, which the current umbrella map does not recognize.
2. A `simple silver watch` slot showed navy gloves in two promoted boards. The live row is `WATCH GLOVES`, stored as category `watch`; `gloves` is absent from the ingestion head-noun/drop handling, so the parser lands on `watch`.
3. The monochrome charcoal case returned an oatmeal sweater and sand trousers. Monochrome locking currently inspects only Eura's response for the word `monochrome` (or two narrow equivalents), so her paraphrase `Charcoal from top to bottom` did not activate it even though the user explicitly requested monochrome.
4. An `oatmeal linen shirt` rendered as an indigo canvas work shirt. `oatmeal` is absent from the shared color vocabulary, and the pre-075 database has no material metadata with which to reject canvas for linen.
5. A `dark leather Chelsea boot` rendered as a crimson/brown lace-up boot after extraction reduced the phrase to generic `boots`.
6. Several otherwise correct images use full-model photography containing additional garments. The current image-quality score measures transport and resolution, not cutout/background consistency, so a deterministic board can still look visually incoherent.

## Architectural verdict

The local-first, deferred, bounded architecture remains appropriate. One local query, a maximum of two direct Catalog calls, independent flags, and fail-closed promotion are the right shape. The blocker is candidate truthfulness and catalog normalization, not the overall architecture or latency.

Migration 075 was subsequently applied to the configured database. A post-migration coverage report
confirms the schema is ready, but the 13,261 existing rows still have zero enriched metadata until a full
sync backfills them. The authorized full dry-run completed with 19,527 normalized products across 31
brands and zero errors, so the sync path is ready. Running it should improve metadata and color-image
binding, but it will not by itself fix the uncovered vocabulary/product-type gaps; those need deterministic
regression fixes before sync.

## Required fix order before another live run

1. Expand product-type/category normalization for real footwear labels such as `Men's Shoes`, and fail closed when request-time revalidation cannot confirm the stored category.
2. Classify or deliberately drop glove products so `WATCH GLOVES` cannot become a watch.
3. Carry monochrome intent from the user request into visual resolution and add the common neutral vocabulary needed by generated outfits, including `oatmeal`.
4. Preserve visible footwear subtype/color through extraction so Chelsea boots cannot degrade to generic boots.
5. Add an image-presentation signal for isolated product shots versus full-model/editorial photography; prefer consistent isolated images for boards.
6. Run the complete sync, generate the coverage report, then repeat this live suite before enabling either flag.
