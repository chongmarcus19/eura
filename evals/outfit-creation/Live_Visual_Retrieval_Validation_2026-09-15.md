# Eura Outfit Visual Retrieval — Sol Review and Live Validation

Date: 2026-09-15
Branch: `codex/create-outfit-look-board`
Harness: Python calls through `eura_mcp.server.send_message` using test-prefixed users, followed by the real reference-card resolver under three feature-flag arms. The same generated response was used for every visual arm so sourcing changes were not confounded by model-response variance.

## Verdict

The local-first architecture is sound behind its default-off flags, after the corrections made during this review. It keeps retrieval out of the production voice response path, performs one normal-path local query, caps Shopify Catalog at two calls, and fails back to a strip or no image.

It is **not ready for broad Catalog-fill rollout yet**. Live Catalog fill raised coordinated-board yield to 6/9 eligible tested outfits (67%), versus 1/9 for the legacy arm and effectively 0/9 for the corrected strict local-batch arm on the current database. That is a meaningful gain, but below the 70% release gate and with one borderline color-fidelity result (a very light “cloud grey” tee for “washed grey”).

The configured database has 13,256 available product images, but migration 075 is not applied there. Therefore the local arm ran through the compatibility projection without structured material, silhouette, image-quality, or variant-bound color metadata. Its coverage is a conservative pre-migration result, not a fair measurement of the completed local index.

## What the live text says

Eura's outfit text is materially better than the old fashion-question behavior. Across nine scenarios:

- occasion fit: 0 wrong, 2 acceptable, 7 strong;
- distinctiveness: roughly 3 basic and 6 considered; none was consistently strong enough to call unequivocally stylist-grade;
- the best outputs used texture, proportion, and functional reasoning (rugged dinner, baggy going-out, cold rain, monochrome);
- the basic outputs still used familiar formulas such as trousers + crewneck + white sneakers;
- accessories appeared naturally when useful (watch, belt, bag, silver chain), but remained finishing details rather than substitutes for core pieces.

The underspecified first-date case initially reproduced the known UX problem: Eura created the outfit and only then asked how nice the venue was. The handler now asks first—“What’s the spot like: casual, drinks, or somewhere nicer?”—and creates the outfit only after the answer. A date request that already names the setting proceeds immediately.

## Live measurements

| Measure | Legacy resolver | Strict batch local | Batch + Catalog |
|---|---:|---:|---:|
| Coordinated boards | 1/9 | 0/9 on pre-075 DB | 6/9 |
| Approximate cards returned | 20 | 16–20 before final strictness fixes | 29 |
| Median visual resolution | 580 ms | 255 ms | 708 ms |
| Observed visual-tail maximum | 685 ms | 284 ms | 1,383 ms |
| External calls | 0 | 0 | capped at 2 |

Median generated-outfit response latency was 4,106 ms (baseline from the earlier handler A/B: 5,080 ms). Catalog work remained separate from that response time. These are developer-to-remote-service measurements, not co-located production p95s.

Catalog-produced boards were observed for the clarified first date, baggy going-out, business-casual dinner, cold/rain, light-accessory dinner, and refinement cases. Rugged dinner correctly stayed a strip because the user's burgundy pants were not eligible for a substitute stock image. Warm-weather and monochrome cases remained incomplete.

## Defects found and corrected during Sol review

1. The MCP/text path silently used the legacy resolver because the create-outfit handler did not pass `visual_mode="outfit"` inline. It now does, with a regression assertion.
2. Missing cache rows were treated like cached empty results, preventing Catalog calls. Missing rows now return a real cache miss.
3. Product-level color lists could select an image from the wrong variant. The sync now persists `color_image_urls`; ambiguous multi-color local rows fail closed.
4. Catalog product titles that name one concrete color can bind that concrete image, while recent-image suppression now applies to external candidates too.
5. Arbitrary merchant tags could falsely assert material. Metadata now accepts only exact or keyed tags.
6. Selection used an unbounded Cartesian search and could pick multiple garments for one rendered slot. It now uses public-slot grouping and a beam of 30.
7. A board could pass with outerwear + top + shoes while omitting the pants. Boards without a full-body garment now require top, bottom, and footwear.
8. Stale database classification allowed a knit sneaker to appear as knitwear. Local candidates are revalidated against explicit `product_type` at request time; a full resync will repair the stored row.
9. Visually defining terms such as graphic tee, turtleneck, henley, crewneck, bomber, and field jacket now require title evidence.
10. Function-critical words such as waxed, waterproof, water-resistant, and insulated now fail closed without explicit evidence.
11. Explicit monochrome language now binds uncolored extracted phrases to the stated palette, preventing a sand trouser in an all-charcoal look.
12. When a look names a primary layer over an under-layer, the primary resolved phrase wins the single public top slot; a basic tee can no longer outrank the styling-defining shirt solely because its metadata is easier to match.
13. External token-lock waiting now respects the shared deadline, cache diagnostics no longer persist free-form response text, and expired-cache cleanup is bounded to 500 rows per sync.

## Remaining limitations

- The current live database cannot demonstrate the enriched local path until migration 075 and a complete Shopify sync land.
- Shopify Catalog metadata can still be more precise than the actual visible shade. The reviewed “cloud grey” oversized graphic tee was substantially lighter than “washed grey.” A title-to-image relationship is useful evidence, not pixel-level proof.
- One public `top` slot cannot fully visualize every layered formula. The selector now favors the primary layer, but the board still cannot show both an open shirt and its tee as separately labeled top layers.
- Accessories are generated well enough for a light V1, but sourcing is sparse. They correctly do not trigger external calls and do not count toward board completeness.
- The text is generally occasion-appropriate and considered, but the model still falls back to elevated-basic formulas. Retrieval can make the result feel more coherent; it cannot by itself turn a basic recommendation into stylist-grade creative direction.

## Release recommendation

1. Deploy migration 075 with both retrieval flags off.
2. Run a complete first-party Shopify sync so variant-bound colors and structured metadata are populated and stale category rows are repaired.
3. Rerun this same live suite with Catalog off. This is the real test of the intended fast path.
4. Expand the local catalog based on measured missing core slots, especially footwear, tailored layers, and lighter warm-weather tops.
5. Canary Catalog fill only for internal/test traffic. Do not enable broadly until board yield is at least 70%, strict reviewed text-image agreement is at least 80%, and explicit-color/category contradictions are zero.
6. Keep accessories light for now. Improve core top/bottom/footwear reliability before spending external calls or UI space on accessory coverage.

## Verification

- Focused backend review suite: 161 passed, 6 skipped.
- Existing reference-card/complementary regression suite: 174 passed.
- Frontend tests: 82 passed.
- Frontend TypeScript: passed (`npx tsc --noEmit`).
- Formatting: modified files pass `ruff format --check`; `git diff --check` passes.
- Live MCP: nine scenarios, eleven real Eura turns, three resolver arms per completed outfit, plus targeted reruns for failures found during review.
