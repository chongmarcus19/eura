# Eura Pipeline Architecture Audit

**Date**: 2026-03-18 | **Scope**: All major pipelines across Eura Live (voice/realtime) and Eura Chat (text-based)

---

## Executive Summary

### Top 5 Findings

1. **Outfit generation is ~30-35s end-to-end** (LLM calls + CPU-bound vectorization + candidate ranking). The three-tier filler system effectively masks this in voice mode, but text API users get no progress feedback.

2. **Closet ingestion is ~5s per item** (GPT-4V batched analysis at 700-1200ms + FASHN segmentation at 200-400ms). Already well-optimized — batched analysis eliminated 60-70% of previous API calls.

3. **Mart feed is 3-6s on first load** (SerpAPI searches dominate at 2-3s; gap analysis adds 0.5-1.5s). Cached after first visit, but cold start is painful.

4. **Voice pipeline adds ~3.5s overhead** on top of controller processing (STT 1-2s + intent classification 0.6-0.8s + TTS 1.5-2s). Filler messages at 400ms/5.4s/10.4s are well-timed.

5. **No clothing classification in auto-capture until vision gate** — now fixed with GPT-4o-mini async gate (fire-and-forget, 1.5s timeout, fail-open).

### Top 5 Highest-Impact Optimizations

| # | Optimization | Pipeline | Latency Saved | Effort |
|---|-------------|----------|---------------|--------|
| 1 | Add missing DB indexes: (user_id, category), (user_id, lifecycle_state) | All | 50-200ms per query | S |
| 2 | Fix N+1 `get_items_by_ids()` — use existing `get_items_batch()` | Outfit Gen | -50-100ms | S |
| 3 | Wrap cv2/PIL in `asyncio.to_thread()` + fix `run_with_progress` hardcoded intent | Voice | Unblocks event loop + correct filler messages | S |
| 4 | Cache target inference for recurring occasions (normalize to ~20 canonical occasions) | Outfit Gen | 1.5-2.5s per cache hit | S |
| 5 | Parallelize gap analysis + SerpAPI searches (start searches while LLM runs) | Mart | 0.5-1.0s | S |

---

## Pipeline Reports

---

### 1. Outfit Generation

#### Current Architecture

```
User Request (voice or text)
  → Intent Classification (GPT-4o, 600-800ms)
  → create_outfit() orchestration
    → [CONCURRENT] Target Inference (GPT-4o, 1.5-2.5s) + Fetch recent outfits (50ms)
    → Post-process: apply style dials, merge color palette, load outcome scores
    → Auto-anchor determination (occasion → category)
    → Anchor resolution: CLIP + semantic search → best anchor item
    → [CONCURRENT via ThreadPool] Layer-based candidate retrieval (8 slots)
      → Per slot: CLIP search (200ms) + semantic search (50ms) + scoring
    → Candidate combination (itertools, 50ms)
    → Batch Scoring (GPT-4o-mini, 2-4s for 3-5 outfits)
    → Deterministic gates & penalties
    → Persist outfit to DB (20ms)
    → Format response
  → TTS (voice only, 1.5-2s)
```

#### Key Code References

| Component | File | Function | Lines |
|-----------|------|----------|-------|
| Main orchestration | `backend/methods/generation.py` | `create_outfit()` | 3325-4440 |
| Target inference | `backend/methods/generation.py` | `infer_outfit_targets()` | 735-1017 |
| Layer retrieval | `backend/methods/generation.py` | `get_candidates_for_layer()` | 2926-3100 |
| Batch scoring (main path) | `backend/methods/generation.py` | `score_outfits_batch()` | 1831-1870 |
| Scorecard gates/penalties | `backend/methods/outfit_scorecard.py` | `evaluate_batch()` | 150-251 |
| Intent routing | `backend/controller/mira_controller.py` | `process_user_request()` | 141-313 |
| Voice delivery | `livekit/agent.py` | `run_with_progress()` | 222-310 |

#### LLM Usage & Costs

| Call | Model | Latency | Cost/call | Purpose |
|------|-------|---------|-----------|---------|
| Target Inference | gpt-4o | 1.5-2.5s | ~$0.005 | Parse prompt → formality, vibes, palette, layers |
| Batch Scoring (main path) | gpt-4o-mini (env: `OUTFIT_SCORING_MODEL`) | 2-4s | ~$0.003 | Score 3-5 candidate outfits via `score_outfits_batch()` |
| Scorecard gates/penalties | gpt-4o (hardcoded in `outfit_scorecard.py`) | 2-4s | ~$0.01-0.015 | Separate scoring path via `OutfitScorecard.evaluate_batch()` |
| Response Combining (multi-intent) | gpt-4o | 0.4-0.6s | ~$0.005 | Merge handler outputs (only if multi-intent) |

**Note**: Two separate scoring paths exist. `create_outfit()` calls `score_outfits_batch()` which uses `OUTFIT_SCORING_MODEL` (defaults to gpt-4o-mini). `OutfitScorecard.evaluate_batch()` uses hardcoded gpt-4o. If the scorecard path is active (feature flag), cost is significantly higher (~$0.01-0.015 per call instead of ~$0.003).

**Total per generation**: ~$0.008-0.025 (depending on scoring path)

#### Latency Profile

| Phase | Duration | Notes |
|-------|----------|-------|
| Target Inference (LLM #1) | 1.5-2.5s | GPT-4o, network-dominated |
| Concurrent data fetch + anchor | 0.4s | CLIP + semantic search |
| Layer retrieval (8 slots, parallel) | 0.4-0.5s | ThreadPoolExecutor, parallelized |
| Candidate combination + deterministic scoring | 5-15s | CPU-bound vectorization, itertools, graph matching |
| Batch Scoring (LLM #2) | 2-4s | GPT-4o-mini (or gpt-4o via scorecard path) |
| DB persist + format | 0.1s | |
| TTS (voice only) | 1.5-2s | |
| **Total** | **~30-35s** | Dominated by CPU-bound candidate ranking + LLM calls |

**Note**: The ~7s figure cited in some code comments reflects an idealized case. Real-world generation consistently takes 30-35s due to CPU-bound vectorization, candidate enumeration, and scoring across large closets.

#### Issues Found

1. **No caching of target inference** — "date night" and "romantic dinner" produce near-identical targets but each triggers a full GPT-4o call. Cacheable by (occasion, weather, season) with 10min TTL.

2. **Batch scoring is the single biggest bottleneck** (3s, 43% of total). No way to reduce without model change, but could start parsing streamed tokens to shave 0.5-1s.

3. **N+1 in `get_items_by_ids()`** (`retrieval.py:396`) — loops `get_item_by_id()` per item. For 20 items = 20 DB round-trips. `closet_db.py` already has `get_items_batch()` (line 611) — just needs to be wired in.

4. **Outcome logging is well-designed** — idempotent (one per outfit per day), async in voice mode, rebuilds denormalized summary for next generation. No issues found.

5. **Intent classifier creates new `OpenAIClient()` on every call** (`intent_classifier.py:214`). The SDK client is lightweight, but this means retry state isn't shared across calls and is inconsistent with the controller which holds a persistent `self.llm_client`. Should inject the client from the controller.

6. **`_COMPAT_DB` singleton in `generation.py` (line 37-44) is not thread-safe** — two concurrent requests could both see `_COMPAT_DB is None` and create two instances. The pool itself is thread-safe, but the lazy init has a race condition. Should use a lock or initialize at module import.

#### Recommendations

| Fix | Impact | Effort |
|-----|--------|--------|
| Cache target inference (10min TTL, normalize to ~20 canonical occasions) | -1.5-2.5s on ~40% of requests | S |
| Wire `get_items_batch()` into retrieval path | -50-100ms (already implemented, just needs plumbing) | S |
| Inject shared OpenAIClient into intent classifier | Code hygiene, shared retry state | S |
| Add thread lock to `_COMPAT_DB` init | Prevent race condition | S |
| Stream LLM #2 tokens, parse incrementally | -0.5-1.5s | L (JSON batch output requires incremental parser like ijson; prompt restructuring needed) |

---

### 2. Closet Ingestion

#### Current Architecture

```
Photo Upload (HTTP or auto-capture native snap)
  → Validation: magic bytes, 100-8000px, ≤10MB
  → Batched Analysis (GPT-4V, 700-1200ms)
    → Returns: image_type (handheld/worn/laid_flat) + items_detected + clipseg_prompt
  → Route by image_type:
    ├─ Worn → FASHN segmentation (200-400ms) → per-item cutout
    ├─ Handheld → FASHN + CLIPSeg fallback → cutout
    └─ Non-worn → rembg (u2net/isnet) → cutout
  → FashionCLIP embeddings: image (30-80ms) + text (20-50ms)
  → Display image creation (50-150ms)
  → DB INSERT: closet_items with image_data, embeddings, semantic_data (100-300ms)
```

**Auto-capture path**:
```
VP8 frame → grade_frame (50ms) → dedup hash (10ms) → stability check (5ms)
  → auto_snap_request → native 12MP capture (200-400ms)
  → [ASYNC] Vision gate (GPT-4o-mini, 256px crop, 1.5s timeout, fail-open)
  → auto_snap_confirmed/rejected → frontend pending map → carousel
  → User taps "add" → same pipeline as manual upload
```

#### Key Code References

| Component | File | Function | Lines |
|-----------|------|----------|-------|
| Upload orchestration | `backend/controller/mira_controller.py` | `add_item_from_upload()` | 711-854 |
| Batched GPT-4V analysis | `backend/services/llm/openai_client.py` | `analyze_frame_comprehensive()` | 279-454 |
| FASHN segmentation | `backend/services/computer_vision/clothing_segmentor_fashn.py` | `segment_with_fallback()` | 1199-1364 |
| FashionCLIP embeddings | `backend/services/computer_vision/fashion_clip.py` | `generate_image_embedding()` | 103-145 |
| Auto-capture pipeline | `livekit/auto_capture.py` | `AutoCapturePipeline._capture_loop()` | 269-448 |
| Vision gate | `livekit/auto_capture.py` | `classify_frame()` | 95-138 |
| Native photo module | `frontend/modules/expo-native-photo/ios/ExpoNativePhotoModule.swift` | `capturePhoto` | 54-113 |
| Frontend pending map | `frontend/src/hooks/useLiveKit.ts` | auto_snap handlers | 516-582 |

#### LLM Usage & Costs

| Call | Model | Latency | Cost/call |
|------|-------|---------|-----------|
| Batched Analysis | GPT-4V | 700-1200ms | ~$0.012-0.015 |
| Vision Gate (auto only) | GPT-4o-mini | 500-1200ms | ~$0.0002 |
| FashionCLIP (local) | Marqo-FashionCLIP | 50-130ms | $0 |

#### Latency Profile (manual upload)

| Stage | Duration |
|-------|----------|
| Validation + decode | 80-250ms |
| Batched Analysis (GPT-4V) | 700-1200ms |
| FASHN segmentation | 200-400ms |
| Cutout extraction | 20-100ms |
| FashionCLIP embeddings | 50-130ms |
| Display image creation | 50-150ms |
| DB insert | 100-300ms |
| **Total** | **~1.2-2.5s** |

#### Issues Found

1. **Silent failure when CLIPSeg fallback fails** — item never saved, user not notified. Should return explicit error.

2. **Missing composite DB indexes**: `(user_id, category)` and `(user_id, created_at DESC)`. Note: `(user_id, lifecycle_state)` already exists (migration 007). HNSW vector indexes also already exist (migration 017).

3. **cv2 operations block the event loop** — `_decode_frame()` at line 3039 is synchronous. Should wrap in `asyncio.to_thread()`.

4. **No retry logic on DB insert failure** — entire item lost. Should add single retry with backoff.

5. **"Capture delegate never fired" in native module** — appears in logs when AVCaptureSession is mid-reconfiguration. The 5s timeout handles it, but the root cause (capturing during session reconfig) should be guarded.

#### Recommendations

| Fix | Impact | Effort |
|-----|--------|--------|
| Add DB indexes for closet queries | -50-200ms per query, prevents table scans | S |
| Surface CLIPSeg failure to user | Better UX (user knows to retry) | S |
| Wrap cv2 ops in asyncio.to_thread() | Unblock event loop during segmentation | S |
| Add single retry on DB insert | Prevent silent item loss | S |

---

### 3. Conversational Flow + Voice Layer

#### Current Architecture

**Voice Pipeline (end-to-end)**:
```
Audio in (LiveKit track)
  → Frame buffering (deque, 750ms lookahead)
  → Silero VAD (local, <10ms)
    → min_speech: 100ms, min_silence: 800ms, prefix_padding: 400ms
  → START_OF_SPEECH: collect frames
  → END_OF_SPEECH: batch to STT
  → Deepgram nova-2 (batch recognize, 1-2.5s)
    → Confidence < 0.65: ask to repeat
    → Duration < 400ms: skip (noise)
  → MiraController.process_user_request()
    → Intent classification (GPT-4o, 600-800ms)
    → Handler routing (19 intents)
    → Handler execution (varies: 50ms chat → 30-35s outfit gen)
    → Response combining (if multi-intent, 400-600ms)
    → [ASYNC] Taste extraction (GPT-4o-mini, every 3 turns)
    → [ASYNC] Memory extraction (GPT-4o-mini)
  → run_with_progress() wraps processing:
    → Tier 1 filler at 400ms ("Let me think about that...")
    → Tier 2 filler at ~5.4s ("I'm pulling some pieces together...")
    → Tier 3 filler at ~10.4s ("Almost there...")
    → Hard timeout at 90s
  → TTS (OpenAI nova, 800ms-2s)
  → Audio out (LiveKit track)
  → 200ms cooldown → ready for next utterance
```

**State Machine Guards**:
```
_state_lock protects: is_speaking, is_collecting, is_processing
  → If is_processing: skip new utterance (prevent concurrent requests)
  → If is_speaking: skip (don't process self-echo)
  → TTS cooldown: 200ms after speech ends (prevent feedback loop)
```

#### Key Code References

| Component | File | Function | Lines |
|-----------|------|----------|-------|
| Audio processing | `livekit/agent.py` | `process_audio()` | 327-663 |
| VAD event handling | `livekit/agent.py` | `process_vad_events()` | 367-652 |
| Progress masking | `livekit/agent.py` | `run_with_progress()` | 222-310 |
| TTS | `livekit/agent.py` | `say()` | 197-218 |
| Video frame capture | `livekit/agent.py` | `process_video()` | 665-745 |
| Intent classification | `backend/controller/intent_classifier.py` | `classify_intents()` | 22-275 |
| Handler routing | `backend/controller/mira_controller.py` | `_execute_handler()` | 860-905 |
| Persona/prompts | `backend/controller/eura_persona.py` | `get_progress_message()` | 303-331 |
| Data channel messages | `livekit/agent.py` | `handle_data()` | 901-1168 |

#### LLM Usage Per Conversation Turn

| Call | Model | Latency | Blocking? |
|------|-------|---------|-----------|
| Intent classification | gpt-4o | 600-800ms | YES |
| Handler execution | varies by intent | 50ms-35s | YES |
| Response combining | gpt-4o | 400-600ms | YES (multi-intent only) |
| Taste extraction | gpt-4o-mini | 300-500ms | NO (async) |
| Memory extraction | gpt-4o-mini | 300-500ms | NO (async) |

#### Latency Profile (typical voice request)

| Stage | Fast path ("hi") | Medium ("rate this") | Heavy ("create outfit") |
|-------|-------------------|----------------------|------------------------|
| VAD detection | — | 800ms silence wait | 800ms silence wait |
| STT | — | 1.5s | 1.5s |
| Intent classification | 1ms (regex) | 700ms | 700ms |
| Handler execution | 10ms | 8-12s | 30-35s |
| Response combining | — | — | — |
| TTS | 2s | 2.5s | 3s |
| **Total** | **~2s** | **~13-17s** | **~36-41s** |

#### Issues Found

1. **`run_with_progress()` always passes `intent="generation"`** — hardcoded at `agent.py:482`. This means filler messages are always generation-themed ("I'm pulling some pieces together...") even for rating, fashion questions, or closet operations. The only exception is `intent="addition"` at line 919 for closet uploads. All other intents get generation fillers.

2. **Intent classification uses GPT-4o** — could use GPT-4o-mini for faster/cheaper classification. However, the intent classifier prompt is very long and nuanced (152+ lines of examples and rules) with edge cases like implicit outfit requests ("got a date on Friday") and reject_item vs refine_outfit distinction. Needs an evaluation harness before shipping. Effort is M, not S.

3. **No circuit breaker on OpenAI calls** — retry logic in `openai_client.py` (lines 85-109) retries 3× with exponential backoff (1s, 2s, 4s), but no circuit breaker. During a sustained OpenAI outage, every request burns 7s of retries before failing. With multiple LLM calls per pipeline (intent + handler + scoring), a user could wait 21+ seconds just to get an error. A circuit breaker that trips after N consecutive failures and fails fast for a cooldown period would dramatically improve degraded-state UX.

4. **No streaming of outfit data to frontend** — outfit images wait for full generation to complete before being sent via data channel. Could send items incrementally as each layer resolves.

5. **Video frame processing blocks on PIL/numpy** — `process_video()` does RGBA→RGB conversion + PIL resize + JPEG encode synchronously every 30 frames. Should be in `asyncio.to_thread()`.

6. **Video capture resolution excessive** — `process_video()` thumbnails to 2560×2560 max (`agent.py:720`). Auto-capture vision gate crops to 256×256 anyway; GPT-4V resizes internally. 1280px max would halve JPEG encode time and memory with no quality loss for any downstream consumer.

7. **Filler system is effective but rigid** — tier timings (400ms, 5.4s, 10.4s) are hardcoded. Outfit generation is predictable (~7s) but rating (~10s) has different timing needs. Compounded by issue #1 (hardcoded intent), filler messages are wrong for most intents.

8. **No per-handler timeout** — the 90s timeout is on the entire `process_user_request` (`agent.py:212`), but individual handlers have no timeout. If a single handler's LLM call retries indefinitely, the user waits up to 90s. Handler-level timeouts (e.g., 30s for generation, 15s for rating) would allow faster fallback.

9. **Taste and memory extraction are uncoordinated** — taste fires every 3 turns (`mira_controller.py:383`), memory fires every 2 turns (line 460). On turn 6, both fire simultaneously. Both serialize the same conversation window. Both call GPT-4o-mini. This is two LLM calls that could be one — a single extraction prompt returning both taste signals and memories.

10. **Intent classifier creates new `OpenAIClient()` on every call** — `intent_classifier.py:214`. Inconsistent with the controller which holds a persistent `self.llm_client`. Not a latency issue but means retry state isn't shared.

11. **Duplicate event listener warning** in logs — `An event listener wasn't added because it has been added already`. Cosmetic but noisy.

#### Recommendations

| Fix | Impact | Effort |
|-----|--------|--------|
| A/B test GPT-4o-mini for intent classification | -200-400ms per turn | S |
| Wrap process_video() PIL/numpy in to_thread() | Unblock event loop | S |
| Intent-specific filler timing profiles | Better UX per operation type | M |
| Stream outfit items to frontend incrementally | Perceived latency improvement | L |

---

### 4. Taste Ledger Extraction

#### Current Architecture

```
Conversation signals (every 3 turns)
  → [ASYNC] _extract_taste_signals() (GPT-4o-mini, 300-500ms)
    → Parses: color preferences, style leanings, formality trends
    → Updates: user_style_dna in database
  → [ASYNC] _extract_memories() (GPT-4o-mini, 300-500ms)
    → Parses: events, personal facts, explicit preferences
    → Updates: user_memories table
```

**Status**: Models and endpoints defined. Tracking tables ready. **Integration into generation scoring deferred to post-TestFlight.**

#### Key Code References

| Component | File | Lines |
|-----------|------|-------|
| Signal extraction | `backend/controller/mira_controller.py` | 417-424 |
| Tracking models | `backend/models/tracking_models.py` | 24-179 |
| Tracking routes | `backend/api/routes/tracking.py` | 57-288 |

#### Issues Found

1. **Taste signals extracted but not yet consumed** — extraction runs every 3 turns but the results don't influence outfit generation scoring. Wiring this in would improve personalization.

2. **No batch event logging from frontend** — mart interactions, outfit views, and swipes generate individual API calls. Should batch (endpoint exists: `log_mart_events_batch`, up to 100/request).

---

### 5. Post-Onboarding Bridge

#### Current Architecture

```
User completes onboarding (aesthetics, gender, color analysis)
  → [PRE-GENERATION] Module-level Promise cache fires generateBridgeOutfit()
  → usePostOnboardingBridge hook mounts

Beat 1: Style Read (4s+ min duration)
  → buildStyleRead(): template-based text (NO LLM)
  → synthesizeBridgeTTS(): OpenAI nova voice (1.5-2s)
  → User reads/listens to personalized color explanation

Beat 2: First Outfit (from mock closet, 56 items)
  → consumePreGeneratedOutfit() or on-demand generateBridgeOutfit()
  → Item swap: swapBridgeItem() → deterministic scoring (300-500ms)
  → Scenario change: re-run generation with new occasion

Beat 3: Handoff to Real Closet
  → Trigger useAddMode (camera + segmentation)
  → After 5+ items: generateOutfit() with real closet
```

#### Key Code References

| Component | File | Lines |
|-----------|------|-------|
| Backend routes | `backend/api/routes/bridge.py` | 256-782 |
| Frontend hook | `frontend/src/hooks/usePostOnboardingBridge.ts` | 85-400+ |
| Frontend service | `frontend/src/services/api/bridge.service.ts` | 63-159 |

#### Issues Found

1. **Pre-generation timeout is a hard fail** — if the Promise rejects, bridge never shows. Should fall back to on-demand generation.

2. **TTS synthesis is 1.5-2s** — unavoidable (OpenAI API latency), but could pre-synthesize common style reads during onboarding flow.

---

### 6. Shopping / Mart

#### Current Architecture

```
GET /mart/feed
  → Closet size check: fetches ALL items then len() (100-500ms+)
    ├─ < 20 items: STARTER mode (8 essential categories)
    └─ ≥ 20 items: GAP mode (targeted recommendations)

STARTER MODE:
  → get_starter_essentials() → 8 foundation categories
  → [PARALLEL, 5 workers] SerpAPI search per category (2-3s timeout)
  → Return 8-24 products

GAP MODE:
  → [SEQUENTIAL] Load user context: items, brands, dials (100-600ms)
  → [SEQUENTIAL] Gap analysis (GPT-4o, 500-1500ms, cached 1hr)
  → [PARALLEL, 8 workers] SerpAPI search per gap (2-3s)
  → Integration scoring per gap: outfit unlock count (200-500ms)
  → Return 8+ gaps with products + scores

Pagination: pages 1-4, gap cache reused
```

#### Key Code References

| Component | File | Lines |
|-----------|------|-------|
| Feed endpoint | `backend/api/routes/mart.py` | 339-386 |
| Starter feed builder | `backend/api/routes/mart.py` | 187-246 |
| Gap feed builder | `backend/api/routes/mart.py` | 249-332 |
| Search service | `backend/services/mart/search_service.py` | 46-175 |
| Gap analysis | `backend/methods/closet_analysis.py` | (varies) |

#### Latency Profile

| Operation | Latency | Notes |
|-----------|---------|-------|
| Closet size check | 100-500ms+ | **Fetches ALL rows then `len()`** — not COUNT(*). Loads embeddings, images, semantic_data for every item just to count them |
| Load user context | 100-600ms | 3 DB queries |
| Gap analysis (GPT-4o) | 500-1500ms | Cached 1hr |
| SerpAPI searches (parallel) | 2000-3000ms | 8 concurrent, 3s timeout |
| Integration scoring | 200-500ms per gap | Not parallelized |
| **Total (cold)** | **3-6s** | |
| **Total (cache hit)** | **0.5-1s** | Gap cache + SerpAPI only |

#### Issues Found

1. **Gap analysis blocks SerpAPI searches** — sequential. Could start searching on previously-cached gaps while new analysis runs.

2. **Integration scoring not parallelized** — 200-500ms per gap × 8 gaps = 1.6-4s sequential. Should parallelize.

3. **SerpAPI failure returns empty results** — gap shows with metadata but no products. Should indicate "products unavailable" rather than empty section.

4. **Closet size check fetches ALL items then `len()`** (`mart.py:64`: `items = db.get_user_items(user_id)`) — this loads every row with embeddings, image data, and semantic data into memory just to count them. For a user with 200 items, this is egregiously wasteful. Should be `SELECT COUNT(*) FROM closet_items WHERE user_id = %s AND lifecycle_state = 'ACTIVE'`.

#### Recommendations

| Fix | Impact | Effort |
|-----|--------|--------|
| Parallelize gap analysis + SerpAPI (start searches while LLM runs) | -0.5-1.0s | S |
| Parallelize integration scoring across gaps | -1.0-3.0s | S |
| Replace `_get_closet_count` with `SELECT COUNT(*)` query | -100-500ms+, eliminates loading all rows | S |
| Show "products loading" state for empty SerpAPI results | Better UX | S |

---

## Cross-Cutting Concerns

### 1. LLM Call Inventory (Per User Session)

| Call | Model | When | Blocking | Cost |
|------|-------|------|----------|------|
| Intent classification | gpt-4o | Every voice turn | Yes | $0.007 |
| Target inference | gpt-4o | Per outfit gen | Yes | $0.005 |
| Batch scoring (main path) | gpt-4o-mini (env: OUTFIT_SCORING_MODEL) | Per outfit gen | Yes | $0.003 |
| Scorecard scoring (if active) | gpt-4o (hardcoded) | Per outfit gen | Yes | $0.01-0.015 |
| Batched analysis (closet) | gpt-4v | Per item add | Yes | $0.013 |
| Vision gate (auto) | gpt-4o-mini | Per snap candidate | No (async) | $0.0002 |
| Response combining | gpt-4o | Multi-intent only | Yes | $0.005 |
| Taste extraction | gpt-4o-mini | Every 3 turns | No (async) | $0.002 |
| Memory extraction | gpt-4o-mini | Every 2 turns | No (async) | $0.002 |
| Gap analysis (mart) | gpt-4o | Per feed load (cached 1hr) | Yes | $0.01 |

**Typical 10-minute voice session cost**: ~$0.15-0.25 (2 outfits + 5 items added + 10 conversation turns)

### 2. Database Index Gaps

**Already exist** (no action needed):
- `idx_closet_items_lifecycle` on `(user_id, lifecycle_state)` — migration 007
- `idx_closet_image_embedding` HNSW on `image_embedding` — migration 017
- `idx_closet_text_embedding` HNSW on `text_embedding` — migration 017

**Missing** (should add):
```sql
CREATE INDEX IF NOT EXISTS idx_closet_items_user_category ON closet_items(user_id, category);
CREATE INDEX IF NOT EXISTS idx_closet_items_user_created ON closet_items(user_id, created_at DESC);
```

### 3. Synchronous Blocking in Async Contexts

| Location | Operation | Fix |
|----------|-----------|-----|
| `mira_controller.py:3039` | `cv2.imdecode()` | `await asyncio.to_thread(cv2.imdecode, ...)` |
| `agent.py:691-725` | PIL + numpy frame conversion | `await asyncio.to_thread(...)` |
| `auto_capture.py:98-101` | `cv2.imdecode()` in `grade_frame()` | Already in thread (capture loop is async) |

### 4. Error Handling Patterns

**Graceful (good)**:
- LLM timeout → safe defaults (targets, scores)
- SerpAPI down → mock products
- TTS failure → outfit still shown
- Vision gate timeout → fail-open (item stays)

**Silent (needs attention)**:
- CLIPSeg fallback fails → item never saved, no user error
- Empty STT transcription → silently skipped
- DB insert failure in closet → item lost permanently

**Catastrophic (rare but impactful)**:
- MiraController init failure → entire session dead
- Database pool exhaustion → 503 for all users
- OpenAI sustained outage → all LLM-dependent features down (no circuit breaker — each request burns 7s of retries before failing; with 3 LLM calls per pipeline, user waits 21+ seconds for an error)

### 5. Uncoordinated Async Extractions

Taste extraction fires every 3 turns (`mira_controller.py:383`), memory extraction fires every 2 turns (line 460). On turn 6, both fire simultaneously, both serialize the same conversation window, both call GPT-4o-mini. This is two LLM calls that could be a single combined extraction prompt.

### 6. `run_with_progress` Intent Mismatch

`agent.py:482` hardcodes `intent="generation"` for all `process_user_request` calls. Filler messages are always generation-themed regardless of what the user asked. Only closet uploads (`intent="addition"` at line 919) get correct fillers.

---

## Prioritized Optimization Roadmap

| # | Issue | Pipeline | Impact | Effort | Recommendation |
|---|-------|----------|--------|--------|----------------|
| 1 | Missing composite DB indexes | All | High (-50-200ms per query, highest certainty) | S | Add 2 missing indexes: (user_id, category) and (user_id, created_at DESC). Note: (user_id, lifecycle_state) and HNSW vector indexes already exist |
| 2 | N+1 in get_items_by_ids | Outfit Gen | Medium (-50-100ms) | S | Wire existing `get_items_batch()` from closet_db.py — already implemented, just needs plumbing |
| 3 | cv2/PIL blocking event loop | Voice, Ingestion | Medium (unblocks async) | S | Wrap in asyncio.to_thread() |
| 4 | Fix `run_with_progress` hardcoded intent | Voice | Medium (UX — wrong filler messages for every non-generation intent) | S | Pass actual intent from controller result |
| 5 | Replace `_get_closet_count` with COUNT(*) | Mart | High (eliminates loading all rows to count them) | S | `SELECT COUNT(*) WHERE user_id=%s AND lifecycle_state='ACTIVE'` |
| 6 | Combine taste + memory extraction into single LLM call | Voice | Low (saves one GPT-4o-mini call every 6 turns) | S | Single prompt returning both signals and memories |
| 7 | Cache target inference | Outfit Gen | High (-1.5-2.5s on ~40% of requests) | S | Normalize to ~20 canonical occasions first, then cache. Include taste version in key for invalidation |
| 8 | Parallelize gap analysis + SerpAPI | Mart | High (-0.5-1s cold load) | S | Start searches while gap LLM runs |
| 9 | Reduce video capture resolution | Voice | Medium (halves JPEG encode time + memory) | S | `img.thumbnail((1280, 1280))` — no downstream consumer needs 2560px |
| 10 | Add OpenAI circuit breaker | All | High (prevents 21s+ waits during outages) | M | Trip after N consecutive failures, fail fast for cooldown period |
| 11 | Intent classification model (A/B test gpt-4o-mini) | Voice | Medium (-200-400ms per turn) | M | Build eval harness first — intent prompt is 152+ lines with subtle edge cases |
| 12 | Per-handler execution timeouts | Voice | Medium (faster fallback) | M | 30s gen, 15s rating, 10s chat — prevents 90s hangs |
| 13 | CLIPSeg silent failure | Ingestion | Medium (UX) | S | Surface error to user |
| 14 | Taste signals → scoring | Outfit Gen | Medium (quality) | M | Wire extraction results into generation |
| 15 | Integration scoring parallel | Mart | High (-1-3s) | M | Verify compute vs I/O bound first — `_score_integration` calls `create_outfit` internally; parallelizing 8 may saturate CPU |
| 16 | Stream outfit items to frontend | Voice | Medium (perceived latency) | L | Needs design work: what does a partial outfit card look like? |
| 17 | Pre-generate daily outfits | Outfit Gen | High (eliminates 35s) | XL | Requires: scheduler, occasion prediction (needs mature Taste Ledger), cache invalidation on closet changes |
| 18 | Stream LLM scoring tokens | Outfit Gen | Medium (-0.5-1.5s) | L | Batch JSON output requires incremental parser (ijson) + prompt restructuring to emit one outfit at a time |
| 19 | DB insert retry in closet | Ingestion | Low (reliability) | S | Single retry with backoff |
| 20 | Bridge pre-gen timeout fallback | Bridge | Low (edge case) | S | Fall back to on-demand gen |

**Effort key**: S = hours, M = 1-2 days, L = 3+ days, XL = 1+ week

**Recommended execution order**: #1 → #2 → #3 → #4 → #5 → #6 → #7 → #8 (all S-effort, ship in 1-2 days). Then #10 → #11 → #12 (M-effort, validates before shipping). L/XL items (#16-18) require design or infrastructure work and should be scoped separately.

---

*Generated by pipeline audit on 2026-03-18. All file paths, line numbers, and latency estimates are based on code read at time of audit.*
