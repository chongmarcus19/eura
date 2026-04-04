# Eura Master Plan — Implementation Reference (Updated)

**Original date**: 2026-03-18
**Last audit**: 2026-04-04 (codebase cross-reference against all 58 tasks)
**Status**: 23 tasks DONE, 4 partially done, 22 remaining (stale line refs updated), 9 Phase 3 backlog

**Combined from**: Infrastructure audit (EURA_PIPELINE_AUDIT + EURA_ACTION_PLAN) and Pipeline quality roadmap
**Extends into**: EURA_CLAUDE_CODE_PLAN.md (N0–N10 tracks — new feature work)

---

## Key Codebase Changes Since Original Plan

The codebase was refactored after this plan was written. All line number references in the original were stale:

1. **`generation.py` → `generation/` directory** (9 modules, ~5,750 lines):
   - `core.py` (1,756 lines) — `create_outfit()`, `create_outfit_options()`
   - `scoring.py` (1,216 lines) — `score_outfits_batch()`, `_adaptive_blend()`, `_hard_exclude()`
   - `targets.py` (914 lines) — `infer_outfit_targets()`, `FAST_PATH_TARGETS`
   - `anchor.py` (744 lines) — `determine_anchor()`, `merge_and_score_candidates()`
   - `vibes.py` (194 lines) — `_VIBE_INCOMPATIBLE`, `_get_vibe_embeddings()`
   - `profiles.py` (400 lines), `composition.py` (153 lines), `complementary.py` (257 lines)
   - `__init__.py` (116 lines) — feature flags (`USE_SCORECARD_GENERATION`)

2. **`mira_controller.py` → 398-line router + handler mixins** (~2,775 lines in 7 files):
   - `handlers/generation_handlers.py` (819 lines) — `_handle_outfit_generation()`, `_handle_refine_outfit()`
   - `handlers/selection_handlers.py` (742 lines) — `_handle_reject_item()`
   - `handlers/closet_handlers.py` (450 lines)
   - `handlers/chat_handlers.py` (311 lines) — `_handle_fashion_question()`
   - `handlers/scheduling_handlers.py` (257 lines)
   - `handlers/rating_handlers.py` (149 lines)
   - `image_processing.py` (1,347 lines) — `add_item_from_upload()`, CV ops
   - `taste_context.py` — `_extract_signals_and_memories()` (unified)

3. **`OutfitScorecard`** lives in `backend/methods/outfit_scorecard.py` (566 lines), separate from the generation module.

**All remaining task references below use UPDATED file paths and line numbers.**

---

## Effort Key

S = 1-4 hours | M = 1-2 days | L = 3-5 days | XL = 1+ week

---

## Completed Tasks (23)

These have been verified against the codebase as of April 4, 2026.

| Task | What | Evidence |
|------|------|----------|
| 0.1 ✅ | Structured latency timers | `backend/utils/perf.py` — `PerfTimer` class (34 lines). PR #141. |
| 0.2 ✅ | Quality distribution logging | Quality logging in `generation/core.py`. PR #141. |
| 1.02 ✅ | Fix hardcoded filler intent | `agent.py:225-236` — `_FILLER_SCHEDULES` dict with per-intent timing profiles. |
| 1.03 ✅ | Add missing DB indexes | `migrations/021_add_closet_composite_indexes.sql` — both indexes present. |
| 1.04 ✅ | Wire `get_items_batch()` | `retrieval.py` has `get_items_by_ids()` as batch fetch. `closet_db.py` has `get_items_batch()`. |
| 1.05 ✅ | Replace `_get_closet_count` with SQL COUNT | `retrieval.py:128-138` — `count_active_items()` lightweight COUNT. `mart.py:64` uses it. |
| 1.06 ✅ | Wrap CV ops in `asyncio.to_thread` | `image_processing.py:323`, `generation_handlers.py:230`, `selection_handlers.py:571,610`. |
| 1.10 ✅ | Combine taste + memory extraction | Both replaced by unified `_extract_signals_and_memories()` in `taste_context.py`. |
| 1.15 ✅ | Confidence-weighted blend ratio | `_adaptive_blend()` in `scoring.py:41-61`. Tiers: ≥0.85 (0.75/0.25), ≥0.70 (0.60/0.40), <0.70 (0.45/0.55). 3 call sites in `core.py:1113,1238,1691`. |
| 1.21 ✅ | Conversational outcome prompts | `eura_persona.py:209-215` — 5 variants. No longer survey-like. |
| 1.22 ✅ | `surfaced_observations` field | `session_state.py:305-306` — `surfaced_observations: set` on `SessionState`. |
| 2.01 ✅ | OpenAI circuit breaker | `openai_client.py:35-90` — `CircuitBreaker` class. `failure_threshold=3`, `recovery_timeout=30.0`. |
| 2.02 ✅ | Intent classification eval harness | `backend/tests/eval/test_intent_classification.py` exists. |
| 2.03 ✅ | gpt-4o-mini for intent classification | `intent_classifier.py:24-26` — `INTENT_MODEL = os.getenv("INTENT_MODEL", "gpt-4o-mini")`. Default mini. |
| 2.04 ✅ | Per-handler execution timeouts | `mira_controller.py:49-71` — `_HANDLER_TIMEOUTS` dict, 19 handlers. Applied via `asyncio.wait_for()`. |
| 2.05 ✅ | Optimize DB connection health check | `closet_db.py:31-35,114-129` — `_HEALTH_CHECK_IDLE_THRESHOLD = 30.0`. Time-based, not per-checkout. |
| 2.07 ✅ | Regex intent fast path | `intent_classifier.py:52-197` — `_try_regex_fast_path()`, `_REGEX_INTENTS` with 13+ intents. Flow-aware. |
| 2.09 ✅ | Intent-specific filler timing | `agent.py:225-236` — `_FILLER_SCHEDULES` for generation, rating, addition, complementary, default. |
| 2.10 ✅ | Parallelize mart gap analysis | `mart.py:214-221` — `ThreadPoolExecutor(max_workers=5)` for parallel SerpAPI calls. |
| 2.11 ✅ | Fast-path deterministic targets | `targets.py:29-107` — `FAST_PATH_TARGETS` with 11 occasions + regex patterns at lines 111-123. |

### Partially done (4)

| Task | What | Status | What remains |
|------|------|--------|-------------|
| 1.13 | Hard-exclude incoherent outfits | `_hard_exclude()` exists in `scoring.py:64-113` | Verify sporty+formal and weather mismatch exclusions are covered |
| 1.19 | Lead with why, not what | `format_outfit_generation_response()` has verbosity model | Verify reasoning-first output vs current format |
| 2.08 | Template multi-intent combinations | `response_combiner.py` has `_try_template_combine()` (229 lines) | Verify rate+add, analyze+add, generate+schedule templates exist |
| 3.05 | AsyncOpenAI migration | Async methods exist (`analyze_with_vision_async`, etc.) | Full migration to AsyncOpenAI for all callers not complete |

---

## Remaining Tasks — Updated References

### ⚠️ Phase 0 Data Gate

Tasks 0.1 and 0.2 shipped (PR #141), but **the collected data may not have been analyzed**. The following tasks are blocked until distribution analysis is performed on the quality logs:

| Blocked Task | What data is needed | Unlock condition |
|-------------|--------------------|--------------------|
| 1.12 | LLM agreement rate | Score `score_outfits_batch()` agreement with deterministic |
| 1.18 | Palette score distribution | Average palette sub-score histogram |
| 2.13 | Composite score distribution | How often `target_composite >= 0.85` |
| 2.14 | Per-slot filter rates | Fraction surviving pre-filter |
| 2.19 | Scorecard score distribution | Set `SCORECARD_AUDIT_FLOOR` threshold |
| 2.20 | Dress vs separates win rate | Skip if dress win rates are healthy |

**Action needed:** Run Phase 0 data analysis on production logs before attempting these tasks.

---

### Remaining Phase 1 (7 tasks)

#### 1.01 · Fix Confirmation Short-Circuit in Intent Classifier
`Bug Fix` `High Impact` `S Effort`

**Issue**: `classify_chat_type()` catches confirmations ("yes", "sure") as `general_chat` before flow context is checked.
**File**: `backend/controller/intent_classifier.py` — `classify_chat_type()` at lines 478-520
**Fix**: Check `current_flow` before fast-path confirmation. Skip fast-path for confirmations during active flows.
**Note**: The regex fast path rework (2.07, done) added flow-aware logic for regex intents. But `classify_chat_type()` is a separate function that runs before regex. Verify if this specific bug persists.

#### 1.07 · Reduce Video Capture Resolution
`Infrastructure` `Medium Impact` `S Effort`

**Issue**: May still capture at 2560×2560. No downstream needs it.
**File**: `livekit/agent.py` — search for `thumbnail` call
**Fix**: `img.thumbnail((1280, 1280))` if still at 2560.
**Status**: Needs verification — line number shifted from original.

#### 1.08 · Surface CLIPSeg Failure to User
`Error Handling` `Medium Impact` `S Effort`

**Issue**: Silent failure when segmentation fails.
**File**: `backend/controller/image_processing.py` — `add_item_from_upload()`
**Fix**: Return error message to user instead of silent failure.

#### 1.09 · Add DB Insert Retry for Closet Items
`Error Handling` `Low Impact` `S Effort`

**Issue**: DB insert failure = permanent item loss.
**File**: `backend/controller/image_processing.py` — `add_item_from_upload()`
**Fix**: Single retry with 500ms backoff.

#### 1.11 · Bridge Pre-Generation Timeout Fallback
`Error Handling` `Low Impact` `S Effort`

**Issue**: Hard onboarding failure if bridge outfit Promise rejects.
**File**: `frontend/src/hooks/usePostOnboardingBridge.ts`
**Fix**: Fallback to on-demand generation if pre-gen fails.

#### 1.12 · Improve `gpt-4o-mini` Scoring Prompt ⏸️ DATA-GATED
`Quality` `High Impact` `S Effort`

**Issue**: Scoring prompt may be weak. Need Phase 0 LLM agreement rate to validate.
**File**: `backend/methods/generation/scoring.py` — `score_outfits_batch()` at ~line 1020
**Blocked on**: Phase 0 data analysis (0.2)

#### 1.14 · Anchor Quality Gate
`Quality` `Medium Impact` `S Effort`

**Issue**: Best candidate anchor not checked for occasion fit.
**File**: `backend/methods/generation/anchor.py` — `determine_anchor()` at line 404
**Fix**: Add `anchor_fits_occasion()` gate.

---

### Remaining Phase 1 Track B (4 tasks)

#### 1.16 · Expand Vibe Incompatibility Map
`Quality` `Medium Impact` `S Effort`

**Issue**: May still have only ~15 hardcoded pairs.
**File**: `backend/methods/generation/vibes.py` — `_VIBE_INCOMPATIBLE` at lines 33-93
**Action**: Count current pairs. If <50, generate and validate additional pairs.

#### 1.17 · Adaptive Token Budget for LLM Scoring
`Latency` `Medium Impact` `S Effort`

**Issue**: Fixed `max_tokens=400`, no timeout.
**File**: `backend/methods/generation/scoring.py` — `score_outfits_batch()` at ~line 1020
**Fix**: Scale token budget with candidate count, add 8s timeout with fallback.

#### 1.18 · Tighten Palette Scoring Thresholds ⏸️ DATA-GATED
`Quality` `Medium Impact` `S Effort`

**File**: `backend/methods/generation/scoring.py` — palette scoring at lines 450-495
**Blocked on**: Phase 0 palette score distribution.

#### 1.20 · Reference Anchor Explicitly
`Product` `High Impact` `S Effort`

**File**: `backend/controller/handlers/generation_handlers.py` — `_handle_outfit_generation()` at line 29
**Fix**: Name anchor explicitly in response. Distinguish hard vs soft anchor.

---

### Remaining Phase 2 Track A (1 task)

#### 2.06 · Skip Closet Context on Generic Fashion Questions
`Latency` `Low-Medium Impact` `M Effort`

**Issue**: `_handle_fashion_question` runs expensive queries for generic questions.
**File**: `backend/controller/handlers/chat_handlers.py` — `_handle_fashion_question()` at line 122
**Fix**: Keyword heuristic to skip when question doesn't reference user's wardrobe.

---

### Remaining Phase 2 Track B (10 tasks)

**⚠️ These tasks touch `scoring.py` and `core.py` — execute sequentially after N9 (dual scoring unification) is complete.**

#### 2.12 · Cache Target Inference for Session
`Latency` `Medium Impact` `S Effort`

**File**: `backend/methods/generation/targets.py` — `infer_outfit_targets()` at line 547
**Cache key**: `"{user_id}:{normalized_occasion}:{weather}:{season}:{taste_version}"`
**TTL**: 600 seconds. Depends on 2.11 (done).

#### 2.13 · Skip LLM Scoring for High-Confidence Results ⏸️ DATA-GATED
`Latency` `High Impact` `S Effort`

**Condition**: `target_composite >= 0.85 AND (top - second) > 0.15`
**File**: `backend/methods/generation/core.py` — before `score_outfits_batch()` call
**Blocked on**: Phase 0 composite distribution.

#### 2.14 · Reduce Candidates Into LLM Scoring ⏸️ DATA-GATED
`Latency` `Medium Impact` `S Effort`

**File**: `backend/methods/generation/core.py` — before `score_outfits_batch()` call
**Target**: Max 4-5 candidates.
**Blocked on**: Phase 0 per-slot filter rates.

#### 2.15 · Inject Taste Context Into Target Inference
`Quality` `High Impact` `M Effort`

**File**: `backend/methods/generation/targets.py` — `infer_outfit_targets()` at line 547
**Implementation**: `_build_taste_prior()` from taste_context data.
**Depends on**: 1.10 (done).

#### 2.16 · Outfit-Level Color Harmony Check
`Quality` `High Impact` `M Effort`

**File**: `backend/methods/generation/scoring.py` — `score_outfit_against_targets()` at line 762
**Note**: Feature flag `_ENABLE_COLOR_HARMONY_PENALTY` exists in `scoring.py:143`, suggesting partial implementation. Verify.

#### 2.17 · Wire Taste Signals into Generation Scoring
`Quality` `Medium Impact` `M Effort`

**File**: `backend/methods/generation/scoring.py` — `score_outfit_against_targets()`
**Implementation**: `taste_bonus` added to composite scoring.
**Depends on**: 1.10 (done), 2.15.

#### 2.18 · Occasion-Scoped Outcome Feedback
`Quality` `High Impact` `M Effort`

**File**: `backend/methods/generation/anchor.py` — `merge_and_score_candidates()` at line 494
**Implementation**: Group occasions into families, filter outcome_history to matching family.

#### 2.19 · Full Scorecard as Post-Selection Audit ⏸️ DATA-GATED
`Quality` `High Impact` `M Effort`

**Files**: `backend/methods/outfit_scorecard.py` (566 lines) + `backend/methods/generation/core.py`
**Implementation**: Run `OutfitScorecard.evaluate()` on final outfit only (async, don't block delivery).
**Note**: `USE_SCORECARD_GENERATION` flag exists in `generation/__init__.py:23`. May be partially wired.
**Blocked on**: Phase 0 scorecard distribution for floor threshold.

#### 2.20 · Dress Track Density Normalization ⏸️ DATA-GATED
`Quality` `Medium Impact` `S Effort`

**File**: `backend/methods/generation/core.py`
**Implementation**: `normalize_composite_by_density()` with ~3% bonus per missing slot.
**Blocked on**: Phase 0 dress vs separates win rate. Skip if rates are healthy.

#### 2.21 · Pre-Warm CLIP Vibe Embeddings
`Latency` `Medium Impact` `S Effort`

**File**: `backend/methods/generation/vibes.py` — `_get_vibe_embeddings()` at lines 101-120
**Fix**: Precompute at module load time instead of lazy population.

---

### Remaining Phase 2 Track C (3 tasks)

#### 2.23 · Refinement Responses Feel Intelligent
`Product` `High Impact` `M Effort`

**Files**: `backend/controller/handlers/generation_handlers.py` — `_handle_refine_outfit()` at line 553 | `backend/controller/handlers/selection_handlers.py` — `_handle_reject_item()` at line 94
**Fix**: Explain what changed and why when refining.
**Note**: May be partially superseded by N5 coaching prompt.

#### 2.24 · Use Target Scores to Sharpen Explanations
`Product` `Medium Impact` `S Effort`

**Files**: Response generation prompts in handler mixins.
**Fix**: Use per-dimension target_scores to make explanations specific.

#### 2.25 · Surface Taste Observations at Natural Moments
`Product` `High Impact` `M Effort`

**Files**: Handler mixins + `taste_context.py`
**Requirements**: `surfaced_observations` field exists (1.22 done). Taste extraction unified (1.10 done).
**Depends on**: 2.17 (taste in scoring).
**Note**: May be partially superseded by N5 coaching prompt escalation system.

---

## Phase 3 — Post-TestFlight Backlog

These require design decisions before implementation. See EURA_PLAN_ANALYSIS.md Section 4 Sub-Plan I for design questions.

| Task | What | Effort | Design Question |
|------|------|--------|-----------------|
| 3.01 | Stream outfit items incrementally | L | What does a partial outfit card look like? |
| 3.02 | Stream LLM scoring tokens | L | How to handle partial JSON errors? |
| 3.03 | Pre-generate daily outfits | XL | Occasion prediction, cache invalidation, cost scaling |
| 3.04 | Function calling refactor | XL | How much controller architecture changes? |
| 3.05 | AsyncOpenAI full migration | L | Partially done. Which callers still sync? |
| 3.06 | OpenAI Realtime API for voice | XL | Which intents route to Realtime? |
| 3.07 | Deterministic silhouette modeling | High | Needs fit/length field coverage audit |
| 3.08 | Material and texture coherence | Medium | Needs material field coverage audit |
| 3.09 | Log rejection reasons with extraction | Medium-High | Extraction taxonomy, migration 023 exists |
| 3.10 | Speculative candidate retrieval | High | Deprioritized. L1+L2+L3 likely suffice. |

---

## Cross-Reference: N-Plan Tracks (EURA_CLAUDE_CODE_PLAN.md)

Several remaining master plan tasks are related to or superseded by N-plan tracks:

| Master Plan Task | Related N-Track | Status |
|-----------------|-----------------|--------|
| 1.12, 2.13, 2.14, 2.16, 2.17 (scoring quality) | N9 — Dual Scoring Unification | Do N9 FIRST, then these tasks |
| 1.19, 1.20, 2.23, 2.24, 2.25 (prompt/voice) | N5 — Coaching Prompt | N5 may supersede; review after N5 ships |
| 2.06 (skip closet context) | N7 — DJ Mode | DJ mode changes how fashion questions work |
| 3.04 (function calling refactor) | N10 — Research Tools | N10 adds tool-use architecture |
| 3.05 (async migration) | N0-N2 — Infrastructure | Async patterns expanding |
| 3.06 (Realtime API) | N0.2 — Cartesia TTS | Different approach to voice quality |
