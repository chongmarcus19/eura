# Eura Create Outfit + Coordinated Look Board — Implementation Plan

**Status:** Wave 1–2 baseline implemented on `codex/create-outfit-look-board` (2026-09-14); Wave 3–4 work remains
**Scope:** make outfit creation a first-class live capability and render complete recommendations as deterministic look boards
**Primary outcome:** “make me an outfit” has its own intent, handler, state, follow-up behavior, and visual artifact instead of being treated as a general fashion question
**Non-goal:** do not directly reactivate the dormant upload-era generation pipeline or add AI image generation to the default path

The implemented baseline includes the dedicated intent/handler, one-question clarification,
basic active-look regeneration, deterministic board promotion, the atomic sidecar contract,
native 4:5 rendering, fallback to the existing strip, rollback flags, and focused backend/frontend
tests. Precise locked-slot swaps, image preprocessing, catalog expansion, and the dormant-generator
audit remain later-wave work as described below.

**Live validation (2026-09-15):** the dedicated handler improved decisiveness and specificity at
effectively unchanged median response latency, but the current resolver produced only 4 usable
images for 14 recommended slots and no natural-request boards. See
[`evals/outfit-creation/Live_AB_2026-09-15.md`](../../evals/outfit-creation/Live_AB_2026-09-15.md).
Treat the board UX as structurally implemented but retrieval-coverage-blocked until a follow-up live
run clears the promotion threshold reliably.

---

## 1. Decision

Create a dedicated `create_outfit` intent and handler.

This is now the right product boundary because outfit creation is expected to be a major use case, not merely a presentation variant of fashion advice. The handler should own:

- outfit-specific clarification;
- one committed look rather than broad advice;
- active-look and iteration state;
- regeneration and directional refinement;
- the coordinated-board visual contract;
- outfit-specific telemetry and evaluation.

However, do not rebuild the visual extraction and delivery pipeline. The current reference-card system already resolves garments from the final rewritten response, applies ownership/photo/shop gates, retrieves images off the voice path, and sends a sidecar artifact. Extend that seam so a `create_outfit` turn promotes a sufficiently complete card set into one board.

The resulting architecture is:

```text
User asks for an outfit
        ↓
create_outfit intent
        ↓
dedicated create-outfit handler
        ↓
one coaching-model call produces one spoken look
        ↓
normal rewrite and safety chain
        ↓                         ↓
Hume speaks                    existing deferred visual task
                                  ↓
                         extract garments from final response
                                  ↓
                         resolve reference cards once
                                  ↓
                   3+ distinct slots? ── yes ──> look_board
                                  └──── no ────> reference_card
```

No model-generated image is required. The iOS client deterministically arranges the exact selected images into one native 4:5 composition.

---

## 2. Reviewer feedback: disposition

### Accept

**Reuse the deferred reference-card system.** `_schedule_reference_cards` already runs after the rewrite chain and `_maybe_reference_cards` already owns extraction, novelty, ownership, photographed-garment, shop-surface, gender, ordering, and local-product lookup rules. A second parser, resolver, and scheduler would drift.

**Remove the model envelope.** The coaching response is capped at 150 tokens, and Hume waits for the controller before turning the stream into one utterance. Appending hidden JSON would consume the same latency and token budget as speech, risk truncating the answer, and create a leakage path. The visual system already reads `final_response`, which is the better source.

**Resolve once and choose one surface.** The existing deferred task should decide between `look_board` and `reference_card`. Do not run two background tasks or show both artifacts for one outfit.

**Measure before estimating.** Existing `[REFCARD]` outcome and `reference_cards_deferred` logs can establish resolution latency and the frequency of three-slot card sets before behavior changes.

**Keep `outfit_header` / `outfit_item` intact.** They have a live producer and represent a different ownership/base64 contract. A stock-reference look board should use a new atomic message.

**Address frontend test gating.** New TypeScript behavior should not be accepted only on developer machines. Add a Node-20-compatible TypeScript runner such as `tsx`, or separately validate a CI Node upgrade, before relying on the new tests.

### Accept with modification

**Gender uncertainty is a release risk, but unconditional suppression is not yet justified.** The shared card path currently defaults missing `clothing_gender` to `men`, and the product is presently men-first. Wave 0 must measure how often gender is explicit and verify the production catalog configuration. The board path should use an explicit presentation policy and log whether it was known or defaulted. Before women’s rollout, unknown presentation must suppress the board or ask a natural clarification; it must never silently default to men in a mixed catalog.

**Owned pieces may lack an image, but the schema does support them.** `closet_items` has `image_data`, `display_image_data`, `image_url`, and `display_image_url`. Seen and bought items can therefore render when those fields are populated; heard-only items often cannot. V1 should support owned slots with their real image when available and a labeled text-only slot otherwise. It must never replace an owned piece with an unrelated stock image.

### Reject

**“Only promote the current strip; no dedicated handler.”** That is too narrow for the revised product decision. Promotion solves presentation but leaves outfit creation mixed with general education, without reliable clarification, active-look state, refinement semantics, or outfit-specific measurement. Reuse the strip for visuals, but create the handler for product behavior.

**Directly route to the existing `_handle_outfit_generation`.** That handler and `backend/methods/generation/` encode an older closet-upload product: a minimum closet size, fit-preference UI, multi-outfit generation, additional narration calls, and state assumptions that predate the current taste-first/internal-wardrobe design. Treat it as code to audit and selectively reuse, not as a safe live handler.

---

## 3. Product contract

### `create_outfit` owns

- “make/build/create/put together an outfit/look/fit”;
- “style me” and “dress me” when no named person is the reference;
- “what should I wear?” for an occasion or activity;
- “give me a [style] look for [occasion]”;
- “another option,” “make it bolder,” “more casual,” and “swap the shoes” when a create-outfit flow is active.

### Other intents keep ownership

- `fashion_question`: education and general styling knowledge;
- `analyze_outfit` / `rate_outfit`: feedback on what the user is wearing or showing;
- `find_complementary`: build around a specific shown or named item;
- `check_compatibility`: whether named items work together;
- `celebrity_style`: “dress me like Zendaya” and other named-person references;
- `venue_dress_code`: a named venue’s rules;
- `shop_for_item`: an explicit request to find or buy products.

### Handler behavior

The handler gives one decisive look with three to five slots. It names useful visual attributes—color, garment type, fit or silhouette, and one material/detail where relevant—and explains the relationship in one short sentence.

It does not:

- give multiple competing outfits unless the user explicitly asks for options;
- invent ownership;
- list brands unless the user asks for a brand-led look;
- include prices or shopping links;
- force a closet-upload or fit-preference questionnaire;
- ask more than one clarification before making a useful recommendation.

If occasion or constraints are missing, ask one high-value question only when the answer would materially change. Otherwise make a reasonable default and state it naturally.

---

## 4. Do not revive the dormant generator in V1

Create a new focused mixin:

- `backend/controller/handlers/outfit_creation_handlers.py`
- class `OutfitCreationHandlersMixin`
- method `_handle_create_outfit(params, user_input, context)`

The V1 handler should use the current coaching stack:

- `_build_coaching_context`;
- `_get_taste_context_block`;
- the live fashion knowledge selector;
- current occasion, ambient, item, and taste state;
- one `persona_response` call;
- the ordinary response rewrite/safety chain.

The prompt should make the output more extractable without asking for hidden structure:

- commit to one look;
- name one item per slot;
- avoid alternatives such as “jeans or chinos” unless asked;
- attach colors/modifiers directly to their garments;
- keep the response within the existing voice ceiling;
- end with at most one short reaction question.

This yields a better source for the existing `extract_garments` function while preserving natural speech.

### Dormant-generator audit gate

After V1 is working, run a separate spike against `backend/methods/generation/` to answer:

- Does it improve outfit quality over the coaching model on the same scenario set?
- How often does the internal wardrobe have enough high-confidence items?
- Does it meet a bounded latency target?
- Which scoring or refinement functions remain compatible with the current schema?
- Can useful pure functions be extracted without reactivating the old handler’s UI and state assumptions?

Only adopt components that win measured comparisons. Do not place the entire dormant package back on a live route as part of this plan.

---

## 5. Routing and state changes

Adding an intent requires changing every hardcoded taxonomy surface.

### `backend/controller/intent_classifier.py`

- move the existing build-me-an-outfit fast-path regexes from `fashion_question` to `create_outfit`;
- add `create_outfit` to both classifier prompt taxonomies;
- route generic occasion outfit requests to `create_outfit`;
- preserve named-person exclusions so “dress me like X” reaches `celebrity_style`;
- keep past-outfit recall in `fashion_question` unless the user also asks for a new look;
- add flow-aware follow-up patterns only when the current flow is generation/building.

### `backend/controller/mira_controller.py`

- compose `OutfitCreationHandlersMixin` into `MiraController`;
- add `create_outfit: self._handle_create_outfit` to `_execute_handler`;
- add an explicit handler timeout based on measurement, initially no greater than the fashion-question budget;
- audit every literal intent allowlist, including substantive/ack, rewrite, shop-promotion, state, telemetry, and knowledge gates;
- update stale comments that say Eura cannot create visual outfits;
- keep the `mira_controller.py` change in its own commit.

### `backend/controller/intent_to_state.py`

- map `create_outfit` to `EuraState.BUILDING_OUTFIT`.

### `backend/services/fashion/knowledge_selector.py`

- add `create_outfit` to `_KNOWLEDGE_INTENTS` so outfit turns retain the live fashion knowledge layer.

### `backend/controller/session_state.py`

Add a small current-product state rather than reusing the legacy generation object blindly:

```text
active_created_look:
  turn_id
  request_text
  final_response
  occasion
  direction
  slots[]
  created_at

created_look_history[]
  bounded to the last 5 looks
```

In V1, `slots` may be populated after deferred final-response extraction. In V2, it carries owned and reference provenance plus selected images. Clear it on session reset and when the user explicitly changes topic; do not clear it merely because another coaching intent runs.

Do not use the old `last_suggested_outfit` as the canonical new state. Keep it only for legacy producers until those are separately audited.

---

## 6. Clarification and follow-ups

### Initial request

Use existing occasion/taste/ambient context first. Ask one clarification only when there is no usable occasion or direction and the request is too broad to make a meaningful choice.

Good: “What are you dressing for?”
Avoid: separate occasion, fit, color, weather, and vibe questions.

Persist one pending create-outfit context so the next short answer—“dinner,” “more relaxed,” “outside”—routes back to `create_outfit` with the original request intact.

### Active-flow follow-ups

When `EuraState.BUILDING_OUTFIT` or `active_created_look` is present:

- “another option” → regenerate, penalizing the previous slot identities;
- “more casual/formal” → regenerate with adjusted formality;
- “make it bolder/simpler” → regenerate with a directional constraint;
- “keep the pants” → lock the bottom slot for the next look;
- “swap the shoes” → replace the footwear slot while preserving the rest;
- “go back to the first one” → restore from bounded look history.

Deliver the first handler and basic “another option” behavior in V1. Add precise slot locking/swapping only after `active_created_look.slots` is proven reliable. Do not silently route these phrases into the dormant refine handler.

---

## 7. Reuse the final-response visual pipeline

The handler calls `_maybe_reference_cards(response_text, user_input)` just as the fashion-question handler does. On voice, this sets the existing deferred marker and returns immediately.

Extend the marker with additive metadata:

```json
{
  "user_input": "...",
  "cards_win": false,
  "surface": "look_board",
  "turn_id": "...",
  "title": "Dinner",
  "presentation_scope": "men",
  "presentation_source": "known"
}
```

Unknown fields are internal and never sent to the phone.

Modify `_schedule_reference_cards` rather than adding a second scheduler:

1. read `final_response` after all rewrites;
2. preserve the existing shop-owns-surface ruling;
3. call `_maybe_reference_cards(..., deferred=True)` exactly once;
4. if the marker requests a board, call the pure promotion function;
5. send either `look_board` or `reference_card`, never both;
6. record the extracted slots as `active_created_look` state;
7. retain the background task in `_pending_bg_tasks` and never block speech.

This change belongs in a `mira_controller.py`-only commit.

---

## 8. Strip-to-board promotion

Add a small pure package:

- `backend/services/look_board/models.py`
- `backend/services/look_board/contract.py`
- `backend/services/look_board/promote.py`

The central function is:

```text
promote(cards, final_response, marker, owned_slots=()) -> LookBoard | None
```

It must not import the controller or query the database.

### Promotion rules

- derive each card’s slot with existing `slot_of_known` / `slot_of`;
- group alternatives by slot;
- choose at most one item per slot in V1;
- require at least three distinct garment slots across image and owned-text slots;
- require at least two confident images so the board is meaningfully visual;
- order by the existing `SLOT_ORDER`;
- cap at five slots;
- use the phrase Eura spoke as `item_name`;
- return `None` when the result is too sparse or ambiguous;
- on `None`, send the unchanged reference-card strip.

Do not promote merely because there are three cards. “Jeans or chinos” plus sneakers is three cards but only two slots.

### Owned slots

The current card resolver correctly suppresses verified-owned pieces. Before promotion, build `owned_slots` from verified-owned items that are actually named in `final_response`:

- use the real `display_image_url` or `image_url` when available;
- otherwise include a text-only slot labeled `From your wardrobe`;
- never substitute a catalog photo for an owned garment;
- exclude heard items whose identity is too uncertain to claim.

This lookup remains inside the background task. If it fails, promote only the resolved reference cards or fall back to the strip.

### Presentation/gender policy

Resolve presentation in this order:

1. explicit `clothing_gender` known fact;
2. another already-ratified user preference source, if one exists;
3. configured men-first launch default, only while the enabled catalog/cohort is intentionally men-only;
4. otherwise suppress board promotion and log `presentation_unknown`.

Do not change the shared reference-card fallback in this feature. The board makes its own stricter promotion decision.

---

## 9. Look-board wire contract

Add one atomic message:

```json
{
  "type": "look_board",
  "version": 1,
  "board_id": "turn-id",
  "title": "Dinner",
  "slots": [
    {
      "slot": "outerwear",
      "item_name": "Navy unstructured blazer",
      "image_url": "https://...",
      "display_image_url": "",
      "source": "reference"
    },
    {
      "slot": "top",
      "item_name": "Your white Oxford",
      "image_url": "",
      "display_image_url": "",
      "source": "owned"
    }
  ]
}
```

Rules:

- `version`, `board_id`, `title`, and `slots` are required;
- slots are `outerwear`, `top`, `bottom`, `full`, `feet`, or `accessory`, matching the current reference-card taxonomy rather than inventing a second one;
- source is `reference` or `owned` in V1;
- never include prices, brands, merchants, affiliate URLs, or raw model text;
- limit to five slots and one choice per slot;
- whitelist every field before sending.

Add `push_look_board(session, board)` to `backend/api/routes/hume.py` following `push_reference_cards`:

- optional session;
- one atomic send;
- returns delivery success;
- never raises into the turn;
- logs payload size and slot count.

Inject `_look_board_deliver` beside `_card_deliver` in `_new_controller`.

---

## 10. Frontend

### State and artifacts

Extend:

- `frontend/src/services/api/types.ts` with `LookBoard` and `LookBoardSlot`;
- `frontend/src/hooks/useEuraSidecar.ts` with a `look_board` message case, version guard, current state, dismissal, and deduplication;
- `frontend/src/components/live/sessionArtifacts.ts` with `kind: "look_board"`;
- `frontend/src/screens/LiveScreen.tsx` to record and activate the board artifact.

There is no loading state. The artifact is optional and arrives complete. An old client ignores the new message; a new client tolerates missing optional image fields.

### `LookBoard.tsx`

Create `frontend/src/components/live/LookBoard.tsx`.

It renders a responsive 4:5 composition using native views and exact source images:

- outerwear behind/left of the top;
- top upper center;
- bottom below the top;
- shoes at the bottom;
- accessory in side space;
- separate deterministic templates for `full` garments and layered separates;
- consistent neutral image wells until transparent-cutout coverage is high;
- visible concise labels;
- `From your wardrobe` and `Visual example` provenance;
- text-only owned slots rendered intentionally, not as broken-image placeholders;
- tap to enlarge an image and read the full label;
- accessible slot labels and theme-derived colors.

Update `LiveArtifactStage.tsx` to render the board as one composition. Keep the legacy `OutfitCard` flow intact.

Do not add a new screen, closet UI, confirmation modal, prices, or shopping actions.

---

## 11. Image quality and preprocessing

V1 uses the existing Shopify CDN image selected by the reference-card resolver and renders it in a consistent `contain` image well.

Do not perform background removal, image embedding, or image generation during the live turn.

V2 should route eligible catalog images through the existing product-library preparation capabilities:

- FashionCLIP embedding;
- multi-garment rejection;
- FASHN-first garment extraction;
- rembg fallback where appropriate;
- cutout quality checks;
- bounded mobile resolution;
- cached `display_image` delivery.

First attempt to reuse/link `product_library`. Do not add polishing columns to `local_products` until a separate schema read proves that reuse is impractical.

---

## 12. Latency budget

The create-outfit handler uses one coaching-model call. It must not add a second narration, extraction, or image-generation call.

**Voice time-to-first-word may not regress by more than 100 ms p95 versus matched fashion-question outfit turns.** Visual work remains fully deferred.

Board targets measured from controller answer-ready:

| Stage | p50 target | p95 target |
|---|---:|---:|
| Final-response extraction/gates | <15 ms | <40 ms |
| Existing slot retrieval | measure first | measure first |
| Promotion and serialization | <10 ms | <25 ms |
| Sidecar delivery | <25 ms | <75 ms |
| Complete board visible | <750 ms | <2.0 s |

Do not retain the previous 900 ms retrieval estimate as a requirement until production logs establish the current distribution. The code notes that the shared database pool may serialize apparently concurrent lookups.

Latency rules:

- never await visuals before returning speech;
- resolve the strip once;
- cap slots/candidates;
- never polish or download into Python on the live path;
- prefetch images on message receipt with `expo-image`;
- cancel or ignore a stale board superseded by a newer create-outfit turn;
- log answer-ready → board-sent and board-received → fully-rendered separately.

---

## 13. Wave plan

### Wave 0 — verify the premise, no behavior

- read production `[REFCARD]` and deferred-pipeline logs;
- measure cards per outfit request, distinct slots, resolver p50/p95, and empty reasons;
- verify Railway values for `EURA_VISUAL_CARDS_ENABLED` and required Shopify/local-product configuration;
- measure known/defaulted/unknown presentation coverage in the intended cohort;
- sample owned-item image availability by source (`seen`, `heard`, `bought`);
- establish current outfit-turn time-to-first-word;
- create a 30-scenario outfit evaluation set.

Exit: the team knows how often V1 would produce a board, why it would decline, and its actual latency.

### Wave 1 — first-class handler, text behavior only

- add `create_outfit` taxonomy, fast paths, route, state mapping, and knowledge eligibility;
- add the focused outfit-creation mixin and single-call prompt;
- add one-question clarification with original-request carry;
- add basic “another option” follow-up routing;
- ship behind `EURA_CREATE_OUTFIT_ENABLED` to internal sessions;
- do not change visual delivery yet.

Exit: outfit requests and follow-ups reliably reach the new handler, spoken quality clears the evaluation set, and voice latency does not regress.

### Wave 2 — strip-to-board promotion

- add models, pure promotion, owned-slot lookup, and presentation policy;
- extend the existing deferred scheduler to choose one surface;
- add `push_look_board` and sidecar wiring;
- add frontend state, artifact, and `LookBoard` rendering;
- ship behind `EURA_LOOK_BOARD_ENABLED` independently of the handler flag.

Exit: eligible create-outfit turns show exactly one coherent board; sparse results remain reference cards.

### Wave 3 — reliable refinement

- populate `active_created_look.slots` from the final-response extraction and selected visuals;
- add regenerate, direction adjustment, slot lock, slot swap, and history restore;
- ensure every refinement creates a new board ID and never reuses stale images;
- add `Too basic`, `Bolder`, `Simpler`, and `Swap shoes` feedback only if user research supports visible controls; voice phrases must work regardless.

Exit: refinements preserve the correct slots and visibly update the board.

### Wave 4 — image quality and generator audit

- backfill polished display assets through the existing product-library pipeline;
- add hybrid image ranking and outfit-level set checks where metrics show a need;
- run the dormant-generator audit and selectively extract winning pure components;
- evaluate broader catalog coverage by category × aesthetic × presentation × season, not raw brand count.

### Deferred — AI “see it styled”

Only test after deterministic boards clear the trust and coherence thresholds. It remains asynchronous, optional, labeled `AI visualization`, and never replaces the exact board.

---

## 14. Tests

### Routing

Replace the current assertion that build-me-an-outfit phrases route to `fashion_question`.

Required fixtures:

- make/build/create/put together an outfit;
- style me / dress me;
- what should I wear to dinner;
- brunch outfit ideas;
- dress me like a named person → `celebrity_style`;
- named venue rule request → `venue_dress_code`;
- what goes with my jeans → `find_complementary`;
- past outfit recall → `fashion_question`;
- active-flow “another option,” “more casual,” and “swap the shoes”;
- the same phrases outside an outfit flow must not hijack unrelated turns.

### Handler

- one model call only;
- no second narration call;
- knowledge and taste context included;
- no invented ownership;
- one committed 3–5-slot look;
- at most one clarification;
- pending clarification restores the original request;
- safe fallback still answers the outfit request;
- handler errors never affect other fashion intents.

### Promotion and transport

- three distinct slots promote;
- three cards across two slots do not;
- owned text slot contributes to completeness;
- owned image is real closet imagery only;
- no stock substitution for owned items;
- sparse board falls back to reference cards;
- shop owns the surface;
- photographed garment stays suppressed;
- presentation-unknown policy;
- only one resolver invocation;
- exactly one sidecar artifact;
- disconnect/send failure never affects speech;
- payload whitelist and five-slot cap.

### Frontend

- message version guard and deduplication;
- board artifact history;
- semantic slot ordering;
- full-garment and separates templates;
- text-only owned slot;
- failed image fallback;
- accessibility labels;
- legacy outfit and reference artifacts remain unchanged.

Before Wave 2 merges, make the TypeScript test suite CI-executable. Recommended first choice: add a small `tsx` dev dependency and run the existing `node:test` suites through it under CI’s Node 20. Treat a Node-version upgrade as a separate infrastructure decision.

---

## 15. Evaluation and release gates

Use at least 30 scenarios crossing:

- five aesthetics;
- casual, smart, and formal occasions;
- warm and cold weather;
- new-user, heard-only, seen, and bought wardrobe evidence;
- first look and refinement turns;
- men’s cohort now and women’s fixtures before broader launch.

Release thresholds:

- ≥95% item-label/image agreement on garment subtype, color, and function;
- zero non-garment images;
- zero presentation/gender violations;
- ≥80% reviewer preference over the current reference strip;
- average visual coherence ≥4/5;
- no hidden or machine-readable text in speech/subtitles;
- no voice time-to-first-word regression above 100 ms p95;
- complete board visible under 2.0 seconds p95 after answer-ready;
- no repeated three-slot formula within the previous five generated looks unless the known wardrobe forces it;
- 100% of low-confidence cases fall back or abstain instead of substituting a visibly wrong item.

Track:

- `create_outfit_routed`;
- `create_outfit_clarified`;
- `create_outfit_answer_ready`;
- `look_board_candidate`;
- `look_board_promoted` / suppression reason;
- slot and image counts;
- presentation source (`known`, `launch_default`, `unknown`);
- owned slot image availability;
- resolver and delivery latency;
- board render completion;
- regeneration/refinement direction;
- wrong-image, too-basic, and dismiss feedback.

Do not log raw wardrobe imagery or full private transcripts in feature telemetry.

---

## 16. Commit boundaries

1. `test:` new create-outfit routing fixtures, failing first;
2. `backend:` add `create_outfit` classifier taxonomy and fast paths;
3. `backend:` add `OutfitCreationHandlersMixin` and handler tests;
4. `backend:` wire handler/state/knowledge surfaces — `mira_controller.py` alone for its commit;
5. `test:` strip-to-board promotion and one-surface fixtures;
6. `backend:` add pure look-board models and promotion;
7. `backend:` extend deferred scheduler — `mira_controller.py` alone;
8. `backend:` add `push_look_board` — `hume.py` alone;
9. `frontend tooling:` make TypeScript tests executable in CI;
10. `frontend:` types, sidecar state, and artifact model;
11. `frontend:` deterministic `LookBoard` component and stage integration;
12. `observability:` outcome and latency telemetry;
13. `pipeline:` display-image coverage/backfill, separate from the live feature.

Do not combine `mira_controller.py`, `chat_handlers.py`, `hume.py`, migration, or curated-fashion-data changes. The new handler should not require changes to `chat_handlers.py`; shared card behavior should be reused through the existing mixin method.

---

## 17. Rollback

Use two independent flags:

- `EURA_CREATE_OUTFIT_ENABLED`: when off, preserve the current `fashion_question` routing behavior;
- `EURA_LOOK_BOARD_ENABLED`: when off, the create handler still works but visuals remain ordinary reference cards.

Flags must be evaluated at routing/promotion time, not at module import. A rollback must require no database change and must leave fashion questions, shopping, camera coaching, legacy outfit artifacts, and ordinary reference cards intact.

---

## 18. Definition of done

The feature is complete when:

- outfit requests route to a dedicated handler and general fashion questions do not;
- the handler produces one specific, useful outfit with one model call;
- follow-up “another option” works without losing the original occasion/direction;
- the final rewritten response remains the sole source for reference-image extraction;
- the existing resolver runs once and delivers either a board or a strip;
- the board contains at least three distinct slots and is rendered deterministically from exact images;
- owned pieces use real internal-wardrobe imagery or intentional text-only slots;
- presentation uncertainty follows the explicit launch policy and is measured;
- visuals never block speech;
- routing, handler, promotion, transport, frontend, and regression suites pass in CI;
- real-device and human-evaluation release thresholds are met;
- both the handler and board can be disabled independently without a migration rollback.
