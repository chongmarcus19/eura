# Mira Outfit Generation Pipeline — Technical Reference

> Generated 2026-03-18. Self-contained reference for the complete outfit generation pipeline.
> All file paths relative to `/home/ubuntu/<founder>/Mira/`.

---

## 1. Entry Points

### 1.1 Text Chat (Conversation Route)

- **File**: `backend/api/routes/conversation.py`
- **Endpoint**: `POST /conversation/{conversation_id}/message` (line 350)
- **Function**: `send_message()`
- **Parameters**: `conversation_id` (path), `SendMessageRequest` body with `content: str`, optional `attachments` (image base64)
- **Auth**: JWT via `Depends(get_current_user)`
- **Rate limit**: 100 requests/minute per user
- **Flow to generation**:
  1. Retrieves or creates `MiraController` via `get_or_create_controller()` (line 397). Controllers are cached in a `TTLCache(maxsize=100, ttl=900)` (line 37).
  2. If image attachments exist, decodes base64 and calls `controller.set_frame(image_bytes)` (line 413).
  3. Prepends `[User attached a photo]` to content if image present (line 425).
  4. Calls `await controller.process_user_request(content, return_full_result=True)` (line 429).
  5. `process_user_request` routes through intent classification to `_handle_outfit_generation`.
  6. Post-processes response: extracts outfit payload, backfills missing images from DB, handles multi-outfit responses.
- **Preprocessing specifics**: Hydrates conversation history from DB on controller creation (up to 10 recent exchanges, line 81). Touches session activity to prevent state wipe (line 404).

### 1.2 Voice (LiveKit Agent)

- **File**: `livekit/agent.py`
- **Entry**: LiveKit `JobContext` event loop, processes speech via Deepgram STT
- **Flow to generation**:
  1. Creates `MiraController(user_id=...)` per room session.
  2. Transcribes user speech with Deepgram.
  3. Calls `mira_controller.process_user_request(user_text, return_full_result=True)` (line 476).
  4. Has a hard timeout of 30 seconds (line 220); if exceeded, returns error message.
  5. Uses `run_with_progress()` wrapper that sends progress messages while awaiting generation.
  6. Results sent to frontend via `publish_data()` as JSON with types: `transcript`, `agent_state`, `outfit_header`, `outfit_item`, `fit_preference_prompt`.
- **Preprocessing specifics**: No image attachment support (voice-only). Same `MiraController` interface as text chat.

### 1.3 Bridge (Post-Onboarding Demo)

- **File**: `backend/api/routes/bridge.py`
- **Endpoint**: `POST /bridge/generate-outfit` (line 256)
- **Function**: `generate_bridge_outfit()`
- **Parameters**: `BridgeOutfitRequest` body:
  - `colorPalette`: `{season, undertone, bestColors[], avoidColors[], depth?, chroma?}`
  - `gender`: `"menswear" | "womenswear" | "both-fluid"`
  - `aestheticPicks`: `List[str]` (e.g., `["minimalist", "streetwear"]`)
  - `occasion`: `str` (default `"casual"`)
  - `pinterestKeywords`: `Optional[List[str]]`
- **Rate limit**: 10 requests/minute
- **Flow to generation**:
  1. Builds a natural-language prompt via `_build_generation_prompt()` (line 107) incorporating gender, aesthetics, palette, and occasion. Always appends "for cool weather" to trigger layered outfits.
  2. Constructs `user_profile` from onboarding data (line 290).
  3. Computes excluded item IDs: first by gender (`_get_excluded_ids_for_gender`, line 147), then by aesthetics mismatch (`_get_aesthetic_excluded_ids`, line 167).
  4. Calls `create_outfit(user_id=MOCK_CLOSET_USER_ID, ...)` with the mock closet user (`53aecb24-...`, line 27).
  5. Post-processes: removes leaked excluded items, deduplicates, ensures at least one accessory via `_ensure_accessory()` (line 215).
- **Preprocessing specifics**: Uses a shared mock closet (not the user's own items). Gender filtering is bridge-specific.

### 1.4 Direct API (Outfits Route)

- **File**: `backend/api/routes/outfits.py`
- **Endpoint**: `POST /outfits/generate` (line 886)
- **Function**: `generate_outfit()`
- **Parameters**: `GenerateOutfitRequest` body:
  - `occasion`: `Optional[str]`
  - `weather`: `Optional[str]`
  - `count`: `int` (number of outfits, max 5)
  - `preferences`: `Optional` with `style`, `color_palette`, `exclude_item_ids`, `include_item_ids`
- **Rate limit**: 20 requests/minute
- **Flow to generation**:
  1. Fetches active closet items. Returns 400 if empty.
  2. Builds `user_prompt` from occasion/style/season/weather parts (line 969-979). Defaults to `"casual outfit"`.
  3. Loads styling profile via `load_styling_profile()` if `USE_STYLING_PROFILE` is enabled (line 953).
  4. Loops `count` times, calling `create_outfit()` in thread pool executor (line 984).
  5. Each call uses the user's real `user_id` and their full `base_profile`.

---

## 2. Intent Classification

- **File**: `backend/controller/intent_classifier.py`
- **Function**: `classify_intents()` (line 23)

### Signature

```python
async def classify_intents(
    user_input: str,
    conversation_history: Optional[List[Dict]] = None,
    pending_clarification: Optional[str] = None,
    current_flow: Optional[str] = None
) -> List[Dict]
```

### Fast-Path Shortcuts (No LLM Call)

- If `pending_clarification` is set, immediately returns `clarification_response` intent (line 79).
- `classify_chat_type()` (line 278) checks for exact-match greetings, thanks, goodbyes, confirmations. Returns immediately if matched, saving an API call.

### LLM Classification

- **Model**: Uses `OpenAIClient.analyze_with_text()` with `temperature=0.2`, `max_tokens=250` (line 215-219).
- **System message**: Loaded from `controller/eura_persona.py::get_system_prompt("intent_classifier")` (line 123).
- **Prompt structure**: Includes recent conversation context (last 2 exchanges), flow context descriptions, full intent taxonomy with parameters, and critical disambiguation rules.

### Intents That Trigger Outfit Generation

| Intent | Trigger | Description |
|--------|---------|-------------|
| `generate_outfit` | "make me an outfit", "what should I wear" | Explicit or implicit outfit request |
| `refine_outfit` | "something different", "more casual" | Modifies last suggestion |
| `reject_item` | "change the top" | Replaces specific item |

### Parameters Extracted for Generation

From the prompt (lines 151-164):
- `occasion`: Event type (date, work, casual, formal, party)
- `weather`: Weather mentioned (rainy, cold, hot)
- `season`: Season mentioned (winter, summer, fall, spring)
- `color`: Color preference for target items
- `style`: Style preference (casual, formal, streetwear, cozy)
- `seed_item`: Specific item being referenced
- `seed_category`: Expected category of seed item
- `formality_adjustment`: "more_casual" or "more_formal" (for refine)

---

## 3. Controller Layer (MiraController)

- **File**: `backend/controller/mira_controller.py`
- **Function**: `_handle_outfit_generation()` (line 1143)

### Signature

```python
async def _handle_outfit_generation(
    self,
    params: Dict,
    user_input: str,
    context: Dict
) -> Dict
```

### Clarification Flow

1. **Pending fit preference** (line 1165): If `self.state.pending_clarification == 'fit_preference'`, routes to `_handle_fit_preference_response()`.
2. **Other pending clarification** (line 1167): Routes to `_handle_clarification_response()`.
3. **Vague request check** (line 1171): `_needs_clarification()` (line 2387) checks:
   - Skip phrases ("just", "any", "surprise me", etc.) bypass clarification.
   - Detects occasion from keywords (gym, work, date, party, formal, outdoor, travel).
   - Detects weather from keywords.
   - If no clear context, asks clarifying question via `_ask_clarifying_question()`.

### Fit Preference Deferred Onboarding (line 1236-1257)

If `user_profile.style_preferences.fit_preference` is `None`, the controller pauses generation, saves state, and returns a fit preference prompt with 4 options: Fitted, Relaxed, Oversized, Depends. Generation resumes after the user responds.

### Seed Item Resolution (line 1179-1202)

If `params['seed_item']` is set, the controller searches the closet by category/color and fuzzy-matches the name. The matched item's ID is added to `seed_items`.

### Reference Image Handling (line 1204-1220)

If the user says "like this" / "similar to" / "inspired by" and reference images exist in session state, they are passed to `create_outfit()`.

### User Profile Construction (line 1222-1233)

Fetches full user profile from DB (`self.db.get_user()`) and enriches with style preferences from `user_style_dna` table.

### Multi-Outfit Detection (line 1259-1295)

`_detect_multi_outfit_count()` parses phrases like "give me 3 options", "a few looks". If detected, calls `_generate_multiple_outfits()` which pre-selects N different anchor items and runs N `create_outfit` calls concurrently for perceptual distinctness.

### Single Outfit Path (line 1297-1368)

Calls `create_outfit()` via `asyncio.to_thread()`, then:
- Fetches display images for each item (line 1318-1327).
- Formats response via `format_outfit_generation_response()`.
- Stores in `self.state.last_suggested_outfit` and generation history.
- Sets conversation flow to `GENERATION`.
- On first generation, adds proactive hint and "Would you wear this one?" outcome prompt.

---

## 4. Target Inference (LLM Call #1)

- **File**: `backend/methods/generation.py`
- **Function**: `infer_outfit_targets()` (line 735)

### Signature

```python
def infer_outfit_targets(
    user_profile: Dict,
    request_text: str,
    context: Dict,
    llm_client: Any
) -> Dict
```

### Inputs

- `user_profile`: Currently NOT passed to the LLM prompt (line 828 comment: "TEMPORARILY: Don't pass user_profile to avoid it overriding explicit requests"). Only `request_text` and `context` are encoded via `toon_encode()`.
- `context`: May include `reference_images` with type/description.

### LLM Call Details

- **Model**: `OUTFIT_TARGET_MODEL` = `gpt-4o` (line 204, env-configurable)
- **Temperature**: 0.3 (line 898)
- **Max tokens**: 300 (line 897)

### System Prompt (line 788-818)

Detailed fashion planner prompt with 6 critical rules:
1. Explicit color requests go first in `target_palette`
2. Weather/temperature mapping
3. Occasion/formality mapping with exact ranges
4. Gym/athletic must have sporty vibes
5. Date must have romantic/elegant vibes
6. Vague requests use neutral defaults

### Output Schema (line 833-847)

```json
{
  "target_formality": "<int 1-10>",
  "target_vibes": ["<2-4 aesthetic descriptors>"],
  "target_palette": ["<2-4 colors>"],
  "risk_tolerance": "<float 0.0-1.0>",
  "occasion": "<string>",
  "season": "<Spring/Summer/Fall/Winter/All seasons>",
  "weather": "<Hot/Warm/Mild/Cool/Cold>",
  "anchor_category": "<'top' | 'pants' | null>",
  "anchor_confidence": "<float 0.0-1.0>",
  "anchor_reason": "<string>",
  "explicit_color_requested": "<bool>"
}
```

### Post-Processing (lines 934-1009)

- Validates all fields with type checks and range clamping.
- Derives `layers` dict from `WEATHER_LAYER_RULES` (not LLM-controlled). Maps weather tier to required/suggested/optional/excluded layer slots.
- Extracts `anchor_category` and `anchor_confidence` for Tier 2 anchor determination.

### Post-Inference Adjustments in `create_outfit()` (lines 3438-3478)

- **Style dial adjustment**: If `USE_STYLING_PROFILE` and user has `style_dials`, calls `adjust_targets_with_dials()` to modify formality, vibes, palette.
- **User color preference merge**: If not an explicit color request, interleaves user's `best_colors` from color preferences into `target_palette` (capped at 6).

---

## 5. Anchor System

- **File**: `backend/methods/generation.py`

### `determine_anchor()` (line 2737)

Three-tier hybrid approach:

**Tier 1: Explicit Keywords** (highest priority, confidence=1.0)
- `_check_explicit_keywords()` (line 2621) uses regex patterns:
  - `PANTS_PATTERN` (line 2272): jeans, pants, trousers, chinos, shorts, etc.
  - `UPPER_PATTERN` (line 2277): shirts, sweaters, jackets, blazers, hoodies, etc.
- If both mentioned, anchors whichever appears first in the text.

**Tier 2: LLM Suggestion** (from `infer_outfit_targets`)
- Uses `anchor_confidence` and `anchor_category` from targets.
- **Threshold**: `ANCHOR_CONFIDENCE_THRESHOLD = 0.6` (line 2295).
- Only accepted if confidence >= 0.6 and category is "top" or "pants".

**Tier 3: Deterministic Fallback** (`_fallback_policy()`, line 2677)
- Activity occasions (gym, hiking, errands, travel) -> anchor pants (confidence=0.5).
- Social occasions (date, dinner, meeting, wedding) -> anchor top (confidence=0.5).
- Formality >= 6 -> anchor top; formality <= 4 -> anchor pants; else -> anchor top.

### Anchor Directions

`determine_anchor_direction()` (line 2546):

| Direction | When | Effect |
|-----------|------|--------|
| **Safe** | formality >= 8, statement+low risk, identity anchor, risk < 0.3 | Only items with boldness <= 0.3 |
| **Elevated** | base anchor + moderate risk (0.3-0.7) | Base items + up to 3 bold items |
| **Experimental** | risk_tolerance > 0.7 | Tension score added as 25% bonus |

### Anchor Type Classification

`classify_anchor_type()` (line 2309):
- **Identity**: Worn in >= 15% of outfits (requires 5+ outfit history).
- **Statement**: Bold colors (red, yellow, pink, purple), bold patterns (floral, geometric, animal print), or bold vibes (dramatic, eye-catching).
- **Base**: Neutral colors (black, white, gray, navy) AND solid/plain pattern.

### Preferred Anchor Type

`_infer_preferred_anchor_type()` (line 2814):
- Formality >= 8 -> prefer base.
- Risk < 0.3 -> prefer base.
- Risk > 0.7 AND formality <= 4 -> prefer statement.
- Minimalist/classic user style -> prefer base.
- Bold/eclectic user style -> prefer statement.
- Default: None (no preference).

### How Anchors Constrain Candidate Selection

In `create_outfit()` (line 3548 onward):
- **Hard anchor** (type=item): Fetches specific item, locks it into its layer slot.
- **Soft anchor** (type=category): Fetches top 15 CLIP candidates + semantic candidates, classifies anchor types, scores against targets, applies graph connectivity boost (10% weight), then picks the best. Locks top 3 candidates into the slot.
- Direction-based filtering applied to non-anchor slots during `_fetch_and_score_slot()` (line 3838):
  - Safe: Only items with boldness <= 0.3 kept.
  - Elevated: Base items + up to 3 bold items in different dimensions from anchor.
  - Experimental: Tension score added as 25% bonus to composite_score.

---

## 6. Candidate Selection & Scoring

### Fetching Items from Closet

`get_candidates_for_layer()` (line 2926):
- **Dual retrieval**: Runs CLIP embedding search (`get_matching_items_by_layer`) and semantic soft-filter (`get_semantic_candidates_by_layer`) in parallel.
- CLIP uses `reference_embedding` (text-generated or seed-item embedding).
- Semantic uses occasion-preferred styles, target vibes, and formality range (target +/- 2).
- Merged via `merge_and_score_candidates()` (line 2869): CLIP candidates keep similarity scores; semantic-only candidates get median CLIP similarity.

### Parallel Slot Fetching

All layer slots are fetched concurrently using `ThreadPoolExecutor(max_workers=min(len(slots), 5))` (line 3915).

### `score_item_against_targets()` (line 1020)

Pure deterministic scoring, no LLM call. Returns 6 sub-scores:

#### 6.1 Formality Score (line 1044-1076)

- Uses explicit `semantic_data.formality` or infers via `infer_formality_from_semantics()`.
- `formality_score = max(0.0, 1.0 - (diff / scale))`
- Scale: 3.0 for athletic occasions (tight), 5.0 for normal (lenient).
- Shoes in formal/date occasions: `formality_score ** 1.5` (sharpening).

#### 6.2 Vibe Score (line 1078-1189)

- **Primary**: FashionCLIP embedding similarity between item vibes and target vibes.
  - `VIBE_MATCH_THRESHOLD = 0.85` (line 1121).
  - Uses `vibe_embedding_similarity()` which checks `_VIBE_INCOMPATIBLE` override map first (14 known-incompatible pairs return 0.0), then computes cosine similarity.
  - Non-canonical vibes cached on-the-fly (capped at 200, `_VIBE_EXTRAS_MAX`).
  - Generic vibes stripped: `{'versatile', 'practical', 'simple', 'modern', 'clean'}` (line 87).
- **Fallback**: Synonym expansion with hardcoded synonym sets.
- **Penalty**: Sporty items for romantic/formal occasions get -0.5.
- Implied vibes added from `base_type` (e.g., hoodie adds {cozy, casual, sporty}).

#### 6.3 Palette Score (line 1191-1244)

- Primary target color (first in palette) matched first:
  - Exact substring match: 1.0
  - Perceptual similarity >= 0.85: 0.9
  - Perceptual similarity >= 0.65: 0.7
  - Perceptual similarity >= 0.5: 0.4
- Secondary palette colors: max 0.6 for exact, 0.55 for perceptual >= 0.7.
- Multicolor items score 1.0 if palette has 3+ colors.
- Secondary color bonus: +0.2 (capped at 1.0).

#### 6.4 Color Palette Score — Biological (line 1247-1251)

- Only when `USE_STYLING_PROFILE` and user has `color_palette` (from selfie analysis).
- Calls `score_personal_color_palette()` from `services/styling_profile/scoring.py`.
- Weight: 0.15 when active (reduces other weights proportionally).

#### 6.5 Profile Score (line 1253-1338)

- Checks: preferred style match, vibe overlap, color preference match, fit preference match, warm/cool tone preference.
- Score = bonuses / checks (0.0 to 1.0).
- Supports both original and Pinterest-derived preference formats.

#### 6.6 Weather Score (line 1340-1375)

- Uses `warmth_rating` from semantic_data (1-10) or estimates from keywords.
- Target warmth mapping: `{Cold: 8, Cool: 6, Mild: 5, Warm: 3, Hot: 1}` (line 1368).
- `weather_score = max(0.05, 1.0 - warmth_distance / 8.0)` (line 1375).

### Composite Score Computation (line 1377-1539)

**Step 1: Base weights** from occasion-aware profiles (line 220-226):

| Profile | Formality | Vibe | Palette | Weather | Profile |
|---------|-----------|------|---------|---------|---------|
| athletic | 0.20 | 0.40 | 0.10 | 0.15 | 0.15 |
| formal | 0.40 | 0.20 | 0.15 | 0.10 | 0.15 |
| date | 0.30 | 0.30 | 0.15 | 0.10 | 0.15 |
| outdoor | 0.15 | 0.30 | 0.15 | 0.25 | 0.15 |
| default | 0.30 | 0.30 | 0.20 | 0.10 | 0.10 |

**Step 2: Modifier stacking**:
- Anchor type modulation overrides weights for statement/identity items.
- Explicit color request: palette weight boosted to 0.30.
- Weights normalized to sum to 1.0.

**Step 3**: `base_composite = sum(weight_i * score_i)`

**Step 4: Primary color multiplier**: For explicit non-neutral color requests, items matching primary color get 1.2x boost, non-matching get 0.8x penalty.

**Step 5: Styling profile multipliers** (stacking):
- Fit preference: `score_fit_preference()` -> 0.3 to 1.0
- Dial alignment: `score_dial_alignment()` -> 0.85 to 1.15
- Taste alignment: `score_taste_alignment()` -> 0.85 to 1.15

**Step 6: Weather multiplier** (for non-Mild weather): `0.3 + (0.7 * weather_score)` -> range 0.3 to 1.0.

**Step 7**: Final clamped to [0.0, 1.0].

### `merge_and_score_candidates()` (line 2869)

Combines CLIP + semantic candidates:
- `composite_score = (0.2 * similarity) + (0.8 * target_composite_score)`
- Outcome feedback adjustment applied (wore = boost, rejected = penalty).

### Compatibility Graph Boost (line 3002-3048)

Applied in `get_candidates_for_layer()` when anchor items are locked:
- Fetches edge data from compatibility graph DB.
- Only activates when `>= MIN_GRAPH_EDGES_FOR_BOOST` candidates have edges.
- Soft pre-filter: drops candidates with `_graph_boost < 0.15`.
- Blends into composite_score: `0.85 * original + 0.15 * graph_boost`.

### Variability & Recency (line 3870-3884)

Applied per-slot in `_fetch_and_score_slot()`:
- Computes adaptive half-life via `compute_adaptive_half_life()` (line 372): daily users get ~2 days, weekly users get ~5-7 days, clamped [1.5, 7.0].
- `calculate_item_recency_penalty()` (line 413): `max_penalty * exp(-ln(2) * days_since / half_life)`, max_penalty=0.15.
- Penalty subtracted from `composite_score`.

### Weighted Sampling (line 3901-3910)

For variability, top-7 candidates sampled via `weighted_sample(pool[:7], k=3)`:
- Softmax with temperature (default 0.5).
- At temperature 0.5, top item wins ~50% of the time.
- Accent slot exempt from sampling (deterministic top-3).

---

## 7. Outfit Composition

### Weather Layer Rules

Defined in `backend/services/clothing_taxonomy.py` (line 499):

| Weather | Required | Pick One | Suggested | Optional | Excluded |
|---------|----------|----------|-----------|----------|----------|
| Hot | bottom, feet | under, base | accent | -- | mid, outer |
| Warm | base, bottom, feet | -- | accent | mid | outer |
| Mild | base, bottom, feet | -- | accent | under, mid, outer | -- |
| Cool | base, bottom, feet, outer | -- | accent | under, mid | -- |
| Cold | base, bottom, feet, outer | -- | mid, accent | under | -- |

### Phase 1: Cross-Product (line 3136)

`cross_product_required()`:
- Enumerates all combinations across required slots.
- `max_per_slot=3` -> at most 3^N combinations (e.g., 3 required slots = 27 combos).
- Each combo scored via `score_outfit_against_targets()`.
- Results sorted by composite_score descending.
- Top 10 cores kept for Phase 2.

### Phase 2: Greedy Attach (line 4002-4097)

For each core, iteratively attaches suggested then optional slot items:
- **Accent slot**: Uses absolute-floor inclusion. `ACCENT_INCLUSION_FLOOR = 0.4`. Item must score above floor AND not drop outfit score by more than `ACCENT_DIP_TOLERANCE = 0.02`.
- **Other slots**: Uses delta-improvement threshold. `PHASE2_ATTACH_MIN_DELTA = 0.03`. Suggested slots use lower delta (0.01) since weather rules already vetted them.
- Category-specific deltas: accent=0.08, feet/mid/outer=0.05, base/bottom=0.06, under=0.04.
- Tracks occupied layer positions to prevent flex duplicates.
- Re-scores complete outfit after all attachments.

### Full-Body Track (line 4107-4176)

Parallel composition track for dresses/jumpsuits:
- Each dress item combined with optional outer layer, tights (cool/cold weather), feet (required), accent (floor-gated).
- Competes with separates track on same composite_score axis.

### Pick-One Resolution (line 3930-3949)

For mutually exclusive slots (e.g., Hot weather: under vs. base):
- `resolve_pick_one()` (line 3053): selects slot whose top candidate has highest composite_score.
- Winner promoted to required; losers dropped.

### Gap Recovery (line 3894-3899)

If a required slot has no candidates:
- `get_flex_candidates()` (line 3200): finds items from adjacent layer positions that can flex into the target slot.
- Adjacent slots determined by `LAYER_ORDER = ['under', 'base', 'mid', 'outer']`.
- Flex penalty: 0.10 subtracted from composite_score.
- Items in `NO_FLEX` set are excluded.

### Small Wardrobe Guard

- **Threshold**: `SMALL_WARDROBE_THRESHOLD = 10` (line 3723).
- Below threshold: variability/recency system disabled entirely.
- Scorecard thresholds relaxed: `min_gate_cap=2.5, max_penalty=5.0` (line 4207).

---

## 8. Outfit Scoring (LLM Call #2)

### `score_outfits_batch()` (line 1831)

- **Model**: `OUTFIT_SCORING_MODEL = gpt-4o-mini` (line 207, env-configurable)
- **Temperature**: 0.3 (line 1890)
- **Max tokens**: 400 (line 1890)

### Prompt Structure

- Items encoded via `format_outfit_candidates_toon()` for token efficiency.
- LLM evaluates: occasion fit, color harmony, style coherence.
- Returns per-outfit: score (0-10), reasoning (1-2 sentences), strengths (2 phrases).

### Score Combination (line 4228-4291)

**Step 1: Scorecard pre-filter** (line 4202-4226): If `USE_SCORECARD_GENERATION` enabled, runs `filter_candidates_with_scorecard()` before LLM scoring. Gate cap and penalty adjustments applied to LLM scores post-hoc (line 4252-4270): `final_score = max(0, min(gate_cap, raw_llm_score - total_penalty))`.

**Step 2: Final ranking blend** (line 4286-4291):
```
target_composite = target_scores.composite_score  (0-1 scale)
llm_score = openai_score / 10.0  (normalize to 0-1)
final_score = (0.6 * target_composite) + (0.4 * llm_score)
```

### Final Selection (line 4311-4318)

- **With variability**: Top 3 outfits by final_score -> `weighted_sample(top_3, k=1)`.
- **Without variability**: Deterministic `max(final_score)`.

### Composite Floor Swap (line 4320-4387)

If best outfit's target composite < `COMPOSITE_FLOOR` (default 0.55):
- Finds weakest non-anchor item.
- Tries swapping with next-best candidate from that layer's pool.
- Keeps swap only if it improves the score.

---

## 9. Scorecard (Optional LLM Call #3)

### `OutfitScorecard` Class

- **File**: `backend/methods/outfit_scorecard.py`

### When It Runs

The full `OutfitScorecard.evaluate()` is not called in the main generation pipeline. Instead, the pipeline uses a lightweight deterministic subset:

1. **`filter_candidates_with_scorecard()`** (generation.py line 500): Called pre-LLM to prune candidates. Uses `ScorecardGates.check_all_gates()` and `ScorecardPenalties.check_all_penalties()` only (no LLM). Zero LLM cost.

2. **Full `evaluate()` flow** (outfit_scorecard.py line 50): Gates -> Penalties -> LLM evaluation -> adjusted dimensions -> overall score. Uses `gpt-4o` with `temperature=0.3` and JSON response format.

### Gate Checks

| Gate | Cap | Trigger |
|------|-----|---------|
| Formality Spread | 3.0 | Item formality spread > 3 levels |
| Weather Mismatch | varies | Items don't match weather target |
| Sporty + Formal | 3.0 | Sporty items mixed with formal context |
| Occasion Formality Floor | varies | Items underdressed for occasion |
| Occasion Formality Ceiling | varies | Items overdressed for occasion |

### Penalty Checks

| Penalty | Value | Trigger |
|---------|-------|---------|
| Color Overload | -1.0 per color | Beyond 4 non-neutral colors |
| Tone Mixing | varies | Mixing warm/cool tones |
| Pattern Clash | varies | Multiple patterns |
| Footwear Mismatch | varies | Wrong shoe formality |
| Data Quality | varies | Missing semantic data |
| Recent Item Usage | varies | Reusing recent items |

### Scorecard Dimensions (LLM-Evaluated)

- `context_fit` (35%): Occasion, formality, weather match.
- `silhouette_balance` (30%): Proportions and fit balance.
- `cohesion` (35%): Style consistency.

### Overall Score Calculation

```
overall = min(gate_cap, weighted_sum_of_adjusted_dimensions)
adjusted_dimension = max(0, raw_dimension_score - total_penalty)
```

---

## 10. Key Constants & Thresholds

| Constant | Value | Location | Description |
|----------|-------|----------|-------------|
| `MIN_CLOSET_SIZE` | 3 | gen:3399 | Minimum items to generate outfits |
| `SMALL_WARDROBE_THRESHOLD` | 10 | gen:3723 | Below this, variability disabled |
| `VARIABILITY_LOOKBACK_DAYS` | 7 | gen:171 | Days to look back for recency |
| `VARIABILITY_TEMPERATURE` | 0.5 | gen:172 | Softmax temperature for sampling |
| `VIBE_MATCH_THRESHOLD` | 0.85 | gen:1121 | FashionCLIP vibe similarity threshold |
| `ANCHOR_CONFIDENCE_THRESHOLD` | 0.6 | gen:2295 | LLM anchor acceptance threshold |
| `ACCENT_INCLUSION_FLOOR` | 0.4 | gen:189 | Minimum score for accessory inclusion |
| `ACCENT_DIP_TOLERANCE` | 0.02 | gen:190 | Max score drop when adding accessory |
| `PHASE2_ATTACH_MIN_DELTA` | 0.03 | gen:176 | Min improvement for optional item |
| `MAX_TOP_K` | 30 | gen:194 | Cap on retrieval top_k inflation |
| `COMPOSITE_FLOOR` | 0.55 | gen:4322 | Minimum quality, triggers swap |
| `OUTFIT_TARGET_MODEL` | gpt-4o | gen:204 | LLM for target inference |
| `OUTFIT_SCORING_MODEL` | gpt-4o-mini | gen:207 | LLM for batch scoring |
| `USE_SCORECARD_GENERATION` | true | gen:167 | Scorecard pre-filter enabled |
| `USE_OUTFIT_VARIABILITY` | true | gen:170 | Recency/sampling enabled |
| `USE_STYLING_PROFILE` | true | gen:210 | Style dials/palette/fit scoring |
| `_VIBE_EXTRAS_MAX` | 200 | gen:58 | Cap on non-canonical vibe cache |
| Recency `max_penalty` | 0.15 | gen:417 | Max item recency penalty |
| Recency `half_life` | adaptive [1.5, 7.0] | gen:409 | Decay half-life in days |
| Coherence: formality spread > 3 | -0.3 | gen:1656 | Penalty for formality mismatch |
| Coherence: 2+ patterns | -0.5 | gen:1687 | Penalty for pattern clash |
| Coherence: 2+ bold colors | -0.3 | gen:1702 | Penalty for color clash |
| Coherence: oversized top+bottom | -0.25 | gen:1727 | Silhouette imbalance penalty |
| Final blend | 60% target / 40% LLM | gen:4291 | How scores are combined |
| Outfit composition | 70% item avg / 30% coherence | gen:1752 | How outfit score is composed |
| Controller TTL cache | 900s, max 100 | conv:37 | MiraController session cache |

---

## 11. Context Flow Diagram

```
USER INPUT
    |
    +---> [Text Chat] POST /conversation/{id}/message
    |         \-- MiraController.process_user_request()
    +---> [Voice] LiveKit agent.py
    |         \-- MiraController.process_user_request()
    +---> [Bridge] POST /bridge/generate-outfit
    |         \-- create_outfit(MOCK_CLOSET_USER_ID, ...)
    +---> [Direct] POST /outfits/generate
              \-- create_outfit(user_id, ...)
                |
    +-----------+
    |
    v
INTENT CLASSIFICATION (classify_intents)
    |  Input: user_text, conversation_history, current_flow
    |  Output: [{intent: "generate_outfit", params: {occasion, weather, style, ...}}]
    |
    v
CONTROLLER: _handle_outfit_generation
    |  +-- Clarification check (fit_preference, vague request)
    |  +-- Seed item resolution (closet search by name/category)
    |  +-- Reference image collection (session state)
    |  +-- User profile loading (DB + style_dna)
    |  \-- Multi-outfit detection
    |
    v
create_outfit()
    |
    +---> STEP 1: infer_outfit_targets()  [LLM CALL #1: gpt-4o]
    |     Input: request_text, context
    |     Output: {target_formality, target_vibes, target_palette,
    |              risk_tolerance, weather, layers, anchor_*}
    |     +-- Style dial adjustment (adjust_targets_with_dials)
    |     \-- User color preference merge (non-explicit requests)
    |
    +---> STEP 1.5: determine_anchor()
    |     Input: user_prompt, targets, user_profile
    |     Tiers: keyword regex -> LLM confidence -> fallback policy
    |     Output: {category, confidence, source, preferred_type, direction}
    |
    +---> STEP 2: FashionCLIP reference embedding
    |     Input: seed_item OR target vibes+occasion+palette text
    |     Output: 512-dim embedding vector
    |
    +---> STEP 3: Anchor resolution
    |     +-- Hard anchor: lock specific item
    |     \-- Soft anchor: CLIP+semantic retrieval -> classify -> score -> pick best
    |         (graph connectivity boost 10%)
    |
    +---> STEP 4: Per-slot candidate retrieval (PARALLEL)
    |     For each layer slot (base, bottom, feet, outer, accent, ...):
    |     +-- CLIP embedding retrieval (get_matching_items_by_layer)
    |     +-- Semantic soft-filter retrieval (get_semantic_candidates_by_layer)
    |     +-- merge_and_score_candidates() -> composite_score
    |     +-- Compatibility graph boost (15% weight, if edges available)
    |     +-- Direction-based filtering (safe/elevated/experimental)
    |     +-- Formality hard gate (formal occasions exclude athletic)
    |     +-- Recency penalty (adaptive half-life, max 0.15)
    |     +-- Weather-appropriate accessory filtering
    |     +-- Gap recovery via flex candidates
    |     \-- Weighted sampling (top-7 -> keep 3, except accent)
    |
    +---> STEP 5: 2-Phase Composition
    |     Phase 1: cross_product_required (max 3^N combos) -> top 10 cores
    |     Phase 2: greedy attach suggested/optional (delta thresholds)
    |     + Full-body dress/jumpsuit track (parallel)
    |
    +---> STEP 5.5: Scorecard pre-filter (gates + penalties, NO LLM)
    |     Threshold tuning: min_gate_cap=3.5, max_penalty=4.0
    |     Fallback if < 3 candidates survive
    |
    +---> STEP 6: score_outfits_batch()  [LLM CALL #2: gpt-4o-mini]
    |     Input: top N candidates (TOON-encoded), occasion, weather
    |     Output: per-outfit {score 0-10, reasoning, strengths}
    |     + Scorecard adjustments (cap + penalty applied to LLM scores)
    |
    +---> STEP 7: Final ranking
    |     final_score = 0.6 * target_composite + 0.4 * (llm_score/10)
    |     Selection: weighted_sample(top 3) OR deterministic max
    |     + Composite floor swap if below 0.55
    |
    \---> OUTPUT: best_outfit
          {outfit_id, items[], score, reasoning, strengths, improvements,
           targets, target_scores, anchor_used, auto_anchor, match_quality,
           gaps_detected[], layer_roles}
```

---

## 12. Known Limitations & Edge Cases

### Empty Wardrobe
- `count_active_items()` check at line 3398. Returns error if < 3 active items: "You need at least 3 active items in your closet to generate outfits."

### Single-Category Wardrobe
- If all items are tops and no bottoms exist, `cross_product_required()` returns empty list for `bottom` slot.
- Fallback at line 3985: builds degenerate core from whatever single slot has items.
- Gap signals emitted for missing required slots.

### Conflicting Constraints
- Sporty vibe + formal occasion: vibe_score gets -0.5 penalty (line 1187), formality gate in scorecard may cap score at 3.0.
- Explicit color request + user color preferences: explicit request takes priority (palette weight boosted to 0.30, user colors not merged when `explicit_color_requested=True`).

### All Candidates Filtered
- If scorecard filters ALL candidates (line 4218): falls back to top N by embedding score, bypassing scorecard.
- If filter_rate > 70%: logged as warning for threshold tuning (line 519-520).

### No Compatible Combinations
- Returns `{'error': 'No compatible outfit combinations found', 'targets': targets, 'gap_slots': [...]}`

### Mock Closet Leakage (Bridge)
- Bridge post-processes outfit to remove any excluded items that "leaked through the pipeline" (line 341-345).

### Variability Disabled for Small Wardrobes
- Below 10 items, recency penalties and weighted sampling are both disabled to prevent over-constraining the small item pool.

### LLM Timeout / Failure
- `infer_outfit_targets()`: Returns sensible defaults on failure (formality=5, vibes=["versatile", "put-together"], palette=["navy", "white", "gray"]).
- `score_outfits_batch()`: Falls back to individual `score_outfit_from_items()` calls if batch fails (line 1961).
- Voice agent: 30-second hard timeout on `process_user_request()`.

### Fit Preference Not Set
- Generation pauses entirely until user responds to fit preference prompt. State is saved in `pending_clarification` and `clarification_context`. The original request is replayed after the response.

### Anchor Category Mismatch
- If `anchor['category']` returns no items in the user's closet (line 3696), falls back to normal generation with no anchor.
- Anchor's graph connectivity boost is non-blocking (line 3654): exceptions are caught and logged.

### Flex Rules
- Items in `NO_FLEX` set (from `services/clothing_taxonomy.py`) cannot flex between slots. This prevents, e.g., a dress from flexing into a mid-layer slot.

### Pattern/Boldness Inference
- When `pattern` field is empty in semantic_data, both `score_outfit_against_targets()` (line 1670-1684) and `calculate_item_boldness()` (line 2422-2437) attempt to infer pattern from description text using keyword matching. Best-effort heuristic.

### Concurrent Target Inference + History Fetch
- `infer_outfit_targets()` and `get_user_outfits()` run concurrently in a `ThreadPoolExecutor(max_workers=2)` (line 3424). If either fails, the other's result is still available.

### Toon Encoding
- All LLM prompts in the generation pipeline use `toon_encode()` (from `utils/toon_encoder.py`) for token-efficient item encoding, reducing API costs.
