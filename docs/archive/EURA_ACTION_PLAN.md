# Eura Action Plan

**Derived from**: `EURA_PIPELINE_AUDIT.md` (2026-03-18 revision) + code-level review
**Status**: Ready for implementation
**Total items**: 31 tasks across 3 phases

---

## How to Use This Document

Each task includes everything needed to implement it: exact files and functions, the problem being solved, a concrete implementation approach, dependencies, effort estimate, and acceptance criteria. Tasks within each phase are ordered by recommended execution sequence.

**Effort key**: S = 1-4 hours | M = 1-2 days | L = 3-5 days | XL = 1+ week

---

## Phase 1: Ship in 1-2 Days (S-effort, no architectural changes)

Bugs, missing plumbing, and trivial wraps. No design decisions needed. Each is independently shippable.

---

### P1-01: Fix Confirmation Short-Circuit in Intent Classifier

**What**: `classify_chat_type()` catches "yes", "sure", "ok", "sounds good", "perfect" as `general_chat` before conversation flow context is checked. When Eura asks a question and the user confirms, the confirmation is swallowed.

**Why**: Breaks the core conversation contract. User says "yes" to "Want me to put together looks for the wedding?" and gets a generic chat response instead of triggering generation. This is a functional bug — the flow system (`current_flow`, `ConversationFlow` enum) was built specifically to handle this, but the fast path runs before the flow context is consulted.

**Files**: `backend/controller/intent_classifier.py` — lines 90-98

**Current code** (line 90-98):
```python
chat_type = classify_chat_type(user_input)
if chat_type != 'unknown':
    logger.info(f"Fast-path classification: {chat_type}")
    return [{'intent': 'general_chat', 'params': {'chat_type': chat_type}, 'priority': 1}]
```

**Implementation**: Add a guard that skips the confirmation fast-path when in an active flow:
```python
chat_type = classify_chat_type(user_input)
if chat_type != 'unknown':
    # Don't fast-path confirmations during active flows — they need LLM context
    # to understand what the user is confirming (e.g., "yes" to "want me to make an outfit?")
    if chat_type == 'confirmation' and current_flow and current_flow != 'idle':
        logger.info(f"Skipping fast-path for '{chat_type}' in active flow '{current_flow}'")
    else:
        logger.info(f"Fast-path classification: {chat_type}")
        return [{'intent': 'general_chat', 'params': {'chat_type': chat_type}, 'priority': 1}]
```

**Dependencies**: None
**Effort**: S (30 minutes)
**Acceptance criteria**: User inputs matching confirmation patterns during active flows (`generation`, `rating`, `addition`, `search`) fall through to the LLM classifier. When `current_flow` is `idle`, behavior is unchanged.

---

### P1-02: Fix Hardcoded Filler Intent in `run_with_progress`

**What**: `agent.py:482` hardcodes `intent="generation"` for all requests. Every filler message is generation-themed ("Digging through your closet...") regardless of what the user actually asked.

**Why**: When the user says "how do I look?" and hears "Let me pull some pieces together for you", it signals Eura isn't paying attention. Wrong context is worse than no context — it actively undermines trust. The persona module (`eura_persona.py`) already has intent-specific message banks for rating, addition, and complementary — they're just never delivered.

**Files**: `livekit/agent.py` — line 480-483 (the `run_with_progress` call in `process_vad_events`)

**Current code**:
```python
full_result = await run_with_progress(
    mira_controller.process_user_request(user_text, return_full_result=True),
    intent="generation",  # HARDCODED
)
```

**Implementation** (keyword heuristic — no LLM call added to hot path):
```python
def _infer_filler_intent(text: str) -> str:
    """Lightweight pre-classification for filler message selection.
    Doesn't need to be perfect — just needs to avoid generation fillers
    for clearly non-generation requests."""
    t = text.lower()
    if any(kw in t for kw in ('outfit', 'wear', 'put together', 'dress me',
                               'style me', 'what to wear', 'what should i')):
        return 'generation'
    if any(kw in t for kw in ('rate', 'score', 'how do i look', 'what do you think',
                               'thoughts on', 'does this work', 'does this look')):
        return 'rating'
    if any(kw in t for kw in ('add', 'save to', 'put in closet', 'save this')):
        return 'addition'
    if any(kw in t for kw in ('match', 'pair', 'complement', 'go with', 'what goes')):
        return 'complementary'
    return 'default'

# Replace the hardcoded call:
filler_intent = _infer_filler_intent(user_text)
full_result = await run_with_progress(
    mira_controller.process_user_request(user_text, return_full_result=True),
    intent=filler_intent,
)
```

**Dependencies**: None. (A cleaner Option B — splitting `classify_intents` out of `process_user_request` so the agent calls it first — is a Phase 2 refactor.)
**Effort**: S (1 hour)
**Acceptance criteria**: Rating requests get rating-themed fillers ("Let me take a closer look at what you've got on"). Fashion questions and chat get default fillers ("Let me think about this for a sec"). Generation requests still get generation fillers. No LLM call is added to the hot path.

---

### P1-03: Add Missing Database Indexes

**What**: Closet queries lack composite indexes on common filter/sort columns, causing suboptimal query plans.

**Why**: Queries filtering by `(user_id, category)` or sorting by `(user_id, created_at)` can't use existing single-column indexes efficiently. Impact compounds across 10-20 queries per generation.

**Existing indexes** (already in migrations):
- `idx_closet_items_lifecycle` on `(user_id, lifecycle_state)` — migration 007 ✅
- `idx_closet_image_embedding` HNSW on `image_embedding` — migration 017 ✅
- `idx_closet_text_embedding` HNSW on `text_embedding` — migration 017 ✅

**Missing indexes**:
```sql
CREATE INDEX IF NOT EXISTS idx_closet_items_user_category
    ON closet_items(user_id, category);
CREATE INDEX IF NOT EXISTS idx_closet_items_user_created
    ON closet_items(user_id, created_at DESC);
```

**Files**: New migration file `backend/migrations/021_add_closet_composite_indexes.sql`

**Dependencies**: None. Safe on running DB (CREATE INDEX IF NOT EXISTS is non-blocking for B-tree).
**Effort**: S (30 minutes)
**Acceptance criteria**: `EXPLAIN ANALYZE` on `SELECT * FROM closet_items WHERE user_id = X AND category = Y` shows Index Scan, not Seq Scan.

---

### P1-04: Wire `get_items_batch()` into Retrieval Path

**What**: `get_items_by_ids()` in `retrieval.py:396` loops `get_item_by_id()` per item — N+1 pattern. `closet_db.py` already has `get_items_batch()` that does `SELECT ... WHERE item_id IN (...)`.

**Why**: For a 20-item candidate set, 20 DB round-trips instead of 1. Saves 50-100ms per generation.

**Files**: `backend/methods/retrieval.py` — `get_items_by_ids()`

**Implementation**:
```python
# BEFORE (N+1):
def get_items_by_ids(item_ids, user_id=None):
    items = []
    for item_id in item_ids:
        item = get_item_by_id(item_id, user_id=user_id)
        if item:
            items.append(item)
    return items

# AFTER (single query):
def get_items_by_ids(item_ids, user_id=None):
    if not item_ids:
        return []
    db = _get_db()
    batch = db.get_items_batch(item_ids)
    return [batch[iid] for iid in item_ids if iid in batch]
```

**Dependencies**: None
**Effort**: S (30 minutes)
**Acceptance criteria**: Generation pipeline makes 1 DB call for item retrieval instead of N.

---

### P1-05: Replace `_get_closet_count` with SQL COUNT

**What**: `mart.py:63-65` calls `db.get_user_items(user_id)` which loads every row (embeddings, image data, semantic data) into memory, then calls `len()`.

**Why**: For 200 items, loads megabytes of data for a single integer. This is the single most wasteful operation per byte-of-data-moved in the codebase.

**Files**: `backend/api/routes/mart.py` — lines 63-65 | `backend/services/storage/closet_db.py` — add method

**Implementation**: Add to `closet_db.py`:
```python
def count_active_items(self, user_id: str) -> int:
    """Count active closet items without loading rows."""
    with self.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT COUNT(*) AS cnt FROM closet_items "
            "WHERE user_id = %s AND lifecycle_state = 'ACTIVE'", (user_id,))
        return cursor.fetchone()['cnt'] or 0
```
Replace in `mart.py`:
```python
def _get_closet_count(user_id: str) -> int:
    return db.count_active_items(user_id)
```

**Dependencies**: P1-03 (the `user_id, lifecycle_state` index makes this COUNT instant)
**Effort**: S (30 minutes)
**Acceptance criteria**: Mart feed no longer loads all closet items on every request.

---

### P1-06: Wrap Synchronous CV/Image Ops in `asyncio.to_thread`

**What**: cv2 and PIL operations block the async event loop at three locations, stalling audio/video/data-channel processing.

**Why**: During blocking calls, the voice agent can't process audio frames, VAD events, or data channel messages. Causes audio stuttering and delayed response.

**Files and specific fixes**:

1. **`mira_controller.py:3039`** — `cv2.imdecode()` in `_decode_frame()`:
```python
# BEFORE:
frame = cv2.imdecode(np.frombuffer(frame_bytes, np.uint8), cv2.IMREAD_COLOR)
# AFTER:
frame = await asyncio.to_thread(
    cv2.imdecode, np.frombuffer(frame_bytes, np.uint8), cv2.IMREAD_COLOR)
```

2. **`agent.py:691-725`** — PIL + numpy frame conversion in `process_video()`:
```python
# Wrap entire conversion block in a sync helper, call via to_thread:
def _convert_frame_sync(frame, width, height):
    rgba_buffer = frame.convert(rtc.VideoBufferType.RGBA)
    rgba_data = np.frombuffer(rgba_buffer.data, dtype=np.uint8)
    rgb_frame = rgba_data.reshape((height, width, 4))[:, :, :3]
    img = Image.fromarray(rgb_frame.astype('uint8'), 'RGB')
    img.thumbnail((1280, 1280), Image.Resampling.LANCZOS)  # Also fixes P1-07
    buffer = io.BytesIO()
    img.save(buffer, format='JPEG', quality=92)
    return buffer.getvalue()

frame_bytes = await asyncio.to_thread(_convert_frame_sync, frame, width, height)
```

3. **`agent.py:528-559`** — `_compress_items()` for outfit images:
```python
# BEFORE:
compressed = _compress_items(outfit_items)
# AFTER:
compressed = await asyncio.to_thread(_compress_items, outfit_items)
```

**Dependencies**: None
**Effort**: S (1-2 hours for all three)
**Acceptance criteria**: No synchronous cv2/PIL/numpy calls on the asyncio event loop. Verify by searching for `cv2.imdecode`, `Image.open`, `Image.fromarray` outside of `asyncio.to_thread` wrappers in agent.py and mira_controller.py.

---

### P1-07: Reduce Video Capture Resolution

**What**: `agent.py:720` captures at 2560×2560. No downstream consumer needs this.

**Why**: Halves JPEG encode time and memory. Auto-capture crops to 256px; GPT-4V resizes internally; rating doesn't need 2560px.

**Files**: `livekit/agent.py` — line 720

**Implementation**: Change `img.thumbnail((2560, 2560))` to `img.thumbnail((1280, 1280))`. Also fix misleading comment on line 719 from "max 1440p" to "max 1280px".

**Dependencies**: None. Combine with P1-06 (the `_convert_frame_sync` wrapper).
**Effort**: S (10 minutes)
**Acceptance criteria**: Frame buffer entries ~150-300KB instead of ~500KB-1MB. No quality degradation in rating or auto-capture.

---

### P1-08: Surface CLIPSeg Failure to User

**What**: When all segmentation methods fail, the item is silently never saved.

**Why**: User taps "add", nothing happens, no indication to retry.

**Files**: `mira_controller.py` — `add_item_from_upload()`, after segmentation fallback path

**Implementation**: Return explicit error when no items extracted:
```python
if not extracted_items:
    logger.error(f"All segmentation methods failed for upload")
    return {
        'response': "I couldn't isolate the clothing item in that photo. "
                    "Try holding it up against a plain background, or take "
                    "the photo from a bit further back.",
        'data': None, 'error': 'segmentation_failed'
    }
```

**Dependencies**: None
**Effort**: S (30 minutes)
**Acceptance criteria**: User receives helpful error with retry guidance when segmentation fails.

---

### P1-09: Add DB Insert Retry for Closet Items

**What**: DB insert failure during ingestion = permanent item loss. No retry.

**Why**: Transient DB errors (connection reset, brief pool exhaustion) cause permanent data loss. All the expensive computation (LLM, segmentation, embeddings) is discarded.

**Files**: `mira_controller.py` — `add_item_from_upload()`, DB insert section

**Implementation**:
```python
max_retries = 2
for attempt in range(max_retries):
    try:
        saved_item = self.db.add_closet_item(user_id=self.user_id, item_data=item_data)
        break
    except Exception as e:
        if attempt < max_retries - 1:
            logger.warning(f"DB insert failed (attempt {attempt+1}), retrying: {e}")
            time.sleep(0.5)
        else:
            logger.error(f"DB insert failed after {max_retries} attempts: {e}")
            raise
```

**Dependencies**: None
**Effort**: S (30 minutes)
**Acceptance criteria**: Transient DB errors during ingestion retry once. Persistent errors still propagate.

---

### P1-10: Combine Taste + Memory Extraction into Single LLM Call

**What**: Taste extraction (every 3 turns) and memory extraction (every 2 turns) are separate GPT-4o-mini calls processing the same conversation window.

**Why**: On turn 6, both fire simultaneously — two parallel LLM calls that could be one. Saves ~$0.002 per extraction cycle and simplifies debounce logic.

**Files**: `mira_controller.py` — `_extract_taste_signals()` (line 365) and `_extract_memories()` (line 448)

**Implementation**: Create a unified `_extract_signals_and_memories()` method with a combined prompt returning `{"taste_signals": {...}, "memories": [...]}`. Unified debounce at every 3 turns (the more conservative cadence). Replace the two `asyncio.create_task` calls in `process_user_request` (lines 282-290) with a single task.

The combined prompt merges both extraction rule sets into one, with the same explicit-only extraction philosophy:
```python
extraction_prompt = (
    "Given this conversation, extract TWO categories of information:\n\n"
    "1. TASTE SIGNALS — style preferences the USER EXPLICITLY STATED...\n"
    "   [existing taste rules from _extract_taste_signals]\n\n"
    "2. MEMORIES — facts worth remembering across sessions...\n"
    "   [existing memory rules from _extract_memories]\n\n"
    f"CONVERSATION:\n{conversation_text}\n\n"
    'Return JSON: {"taste_signals": {...}, "memories": [...]}\n'
    "If none found, return empty objects/arrays."
)
```

**Dependencies**: None
**Effort**: S (2-3 hours — needs validation that combined prompt quality matches separate prompts)
**Acceptance criteria**: Single LLM call produces equivalent taste signals and memories. Extraction frequency unified to every 3 turns.

---

### P1-11: Cache Target Inference for Recurring Occasions

**What**: Common occasions like "casual" or "date night" trigger full GPT-4o calls (1.5-2.5s) for near-identical targets.

**Why**: ~40% of requests use common occasions. Caching saves the most expensive blocking LLM call.

**Files**: `backend/methods/generation.py` — `infer_outfit_targets()` (line 735)

**Implementation**: Normalize to ~20 canonical occasions, then cache:
```python
from utils.cache import LRUCacheTTL

_target_cache = LRUCacheTTL(max_items=100, ttl_seconds=600)

_CANONICAL_OCCASIONS = {
    'date night': 'date_formal', 'romantic dinner': 'date_formal',
    'dinner date': 'date_formal',
    'work': 'work_office', 'office': 'work_office', 'meeting': 'work_office',
    'casual': 'casual_everyday', 'hanging out': 'casual_everyday',
    'gym': 'athletic', 'workout': 'athletic',
    'wedding': 'event_formal', 'gala': 'event_formal',
    'interview': 'work_formal', 'job interview': 'work_formal',
    'brunch': 'social_casual', 'beach': 'outdoor_warm',
    # ~20 total canonical occasions
}

def _normalize_occasion(raw: str) -> str:
    return _CANONICAL_OCCASIONS.get(raw.lower().strip(), raw.lower().strip())

# In infer_outfit_targets():
cache_key = f"{user_id}:{_normalize_occasion(prompt)}:{weather}:{season}:{taste_version}"
cached = _target_cache.get(cache_key)
if cached is not None:
    return cached
# ... existing LLM call, then cache result ...
```

**Dependencies**: None (best after P1-03 for taste version lookup speed)
**Effort**: S (2-3 hours including canonical occasion map)
**Acceptance criteria**: Repeated common-occasion requests within 10 minutes skip LLM. Cache invalidates on taste updates. Non-canonical occasions still go to LLM.

---

### P1-12: Parallelize Mart Gap Analysis + SerpAPI

**What**: Gap analysis and SerpAPI searches run sequentially in the gap feed builder.

**Why**: SerpAPI doesn't depend on current gap analysis results. Running them in parallel saves 0.5-1s on cold load.

**Files**: `backend/api/routes/mart.py` — gap feed builder (lines 249-332)

**Implementation**: Run SerpAPI + integration scoring in parallel via `ThreadPoolExecutor`:
```python
with ThreadPoolExecutor(max_workers=8) as pool:
    search_futures = {
        pool.submit(_search_products, gap["query"], 3, serp_offset, brands): idx
        for idx, gap in enumerate(page_gaps)
    }
    score_futures = {
        pool.submit(_score_integration, gap.get("hypothetical", {}),
                    user_id, user_profile): idx
        for idx, gap in enumerate(page_gaps)
    }
    # Collect results from both future sets...
```

Note: Verify `_score_integration` is I/O-bound before parallelizing 8 instances — it calls `IntegrationScorer.score_item_integration` which may call `create_outfit` internally.

**Dependencies**: None
**Effort**: S (1-2 hours)
**Acceptance criteria**: Cold Mart feed load drops by 0.5-1s.

---

### P1-13: Bridge Pre-Generation Timeout Fallback

**What**: If the pre-generated bridge outfit Promise rejects, the bridge screen never shows.

**Why**: Creates a hard onboarding failure — new user sees nothing.

**Files**: `frontend/src/hooks/usePostOnboardingBridge.ts`

**Implementation**:
```typescript
let outfit;
try {
    outfit = await consumePreGeneratedOutfit();
} catch (e) {
    console.warn('[Bridge] Pre-gen failed, falling back to on-demand:', e);
    outfit = await generateBridgeOutfit(request);
}
```

**Dependencies**: None
**Effort**: S (30 minutes)
**Acceptance criteria**: Bridge always shows an outfit, even if pre-generation fails.

---

## Phase 2: Ship in 1 Week (M-effort, requires testing or design)

---

### P2-01: Add Structured Latency Instrumentation

**What**: No measurement infrastructure. All latency estimates come from code reading.

**Why**: Foundation for all future optimization. Without measurement: can't validate improvements, can't catch regressions, can't prioritize next fixes with data.

**Files**: New `backend/utils/perf.py` | Instrument `mira_controller.py`, `generation.py`, `agent.py`

**Implementation**: Lightweight timing context manager:
```python
# backend/utils/perf.py
import time, logging, json
perf_logger = logging.getLogger("eura.perf")

class PerfTimer:
    def __init__(self, operation: str, user_id: str = "", **meta):
        self.op = operation
        self.uid = user_id[:8] if user_id else ""
        self.meta = meta
        self._start = None
    def __enter__(self):
        self._start = time.monotonic()
        return self
    def __exit__(self, *args):
        ms = (time.monotonic() - self._start) * 1000
        perf_logger.info(json.dumps({"op": self.op, "user": self.uid,
                                      "ms": round(ms, 1), **self.meta}))
```

Instrument ~15 critical path points: intent_classification, target_inference, layer_retrieval, batch_scoring, handler_execution (per intent), stt_recognize, tts_synthesize, db_query (representative sample).

**Dependencies**: None
**Effort**: M (1 day)
**Acceptance criteria**: Structured JSON logs for all critical path operations with operation name, user_id prefix, and elapsed_ms.

---

### P2-02: Add OpenAI Circuit Breaker

**What**: No circuit breaker. During sustained outages, every request burns 7s of retries before failing. With 2-3 LLM calls per pipeline, users wait 21+ seconds for an error.

**Why**: Circuit breaker would trip after N consecutive failures and fail fast for a cooldown period.

**Files**: `backend/services/llm/openai_client.py`

**Implementation**: Thread-safe circuit breaker with 3 states (closed → open → half-open):
```python
class CircuitBreaker:
    def __init__(self, failure_threshold=3, recovery_timeout=30):
        self._failures = 0
        self._last_failure = 0
        self._state = 'closed'
        self._lock = threading.Lock()
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout

    def can_execute(self) -> bool:
        with self._lock:
            if self._state == 'closed': return True
            if self._state == 'open':
                if time.time() - self._last_failure > self.recovery_timeout:
                    self._state = 'half-open'
                    return True
                return False
            return True  # half-open: allow probe

    def record_success(self):
        with self._lock:
            self._failures = 0
            self._state = 'closed'

    def record_failure(self):
        with self._lock:
            self._failures += 1
            self._last_failure = time.time()
            if self._failures >= self.failure_threshold:
                self._state = 'open'
```

Integrate into both `_call_with_retry` and `async_call_with_retry`.

**Dependencies**: P2-01 (instrumentation validates breaker behavior)
**Effort**: M (1 day)
**Acceptance criteria**: After 3 consecutive failures, subsequent calls fail immediately for 30s. After recovery window, one probe allowed. On success, circuit closes.

---

### P2-03: Build Intent Classification Eval Harness

**What**: No automated way to test intent classification accuracy. Required before model changes.

**Why**: The intent prompt is 152+ lines with subtle edge cases. Switching to GPT-4o-mini without evaluation risks regressions on implicit outfit requests, reject_item vs refine_outfit, etc.

**Files**: New `backend/tests/test_intent_classification.py` + `fixtures/intent_test_cases.json`

**Implementation**: 50+ test cases covering all 19 intents with categories (clear, implicit, edge_case, flow_dependent). Test runner that compares actual vs expected intent for a given model:
```python
async def test_intent_accuracy(model="gpt-4o"):
    cases = json.load(open("fixtures/intent_test_cases.json"))
    results = {"pass": 0, "fail": 0, "failures": []}
    for case in cases:
        intents = await classify_intents(case["input"],
                                          current_flow=case.get("current_flow"))
        actual = intents[0]["intent"] if intents else "unclear"
        if actual == case["expected_intent"]:
            results["pass"] += 1
        else:
            results["fail"] += 1
            results["failures"].append({**case, "actual": actual})
    return results
```

**Dependencies**: P1-01 (confirmation fix affects some test cases)
**Effort**: M (1 day)
**Acceptance criteria**: 50+ test cases, baseline accuracy for GPT-4o established, can compare against GPT-4o-mini.

---

### P2-04: A/B Test GPT-4o-mini for Intent Classification

**What**: Intent classification uses GPT-4o at 600-800ms. GPT-4o-mini would be 200-400ms faster.

**Why**: Intent classification is the first blocking operation on every voice turn.

**Files**: `backend/controller/intent_classifier.py`

**Implementation**: Make model configurable via env var. Run eval harness with both models. Ship if mini accuracy is within 5% on clear/implicit cases and 10% on edge cases.

**Dependencies**: P2-03 (eval harness must exist)
**Effort**: M (1 day — running evals, analyzing failures, deciding)
**Acceptance criteria**: Documented accuracy comparison. If shipped: p50 latency below 500ms with no quality regression.

---

### P2-05: Add Per-Handler Execution Timeouts

**What**: 90s global timeout but no per-handler timeout. If one handler's LLM hangs, user waits up to 90s.

**Files**: `mira_controller.py` — `_execute_handler()`

**Implementation**:
```python
_HANDLER_TIMEOUTS = {
    'generate_outfit': 45, 'refine_outfit': 45,
    'rate_outfit': 20, 'analyze_outfit': 20,
    'find_complementary': 20, 'add_to_closet': 15,
    'fashion_question': 10, 'general_chat': 10, 'small_talk': 10,
}

async def _execute_handler(self, intent, params, user_input, context):
    handler = handlers.get(intent, self._handle_unclear_request)
    timeout = _HANDLER_TIMEOUTS.get(intent, 15)
    try:
        return await asyncio.wait_for(handler(params, user_input, context), timeout=timeout)
    except asyncio.TimeoutError:
        logger.error(f"Handler {intent} timed out after {timeout}s")
        return {'response': "Sorry, that's taking longer than expected. Want to try again?",
                'data': None}
```

**Dependencies**: P2-01 (instrumentation helps calibrate timeouts)
**Effort**: M (1 day)
**Acceptance criteria**: Each handler has explicit timeout. Timeout triggers graceful error, not 90s hang.

---

### P2-06: Wire Taste Signals into Generation Scoring

**What**: Taste signals are extracted but don't influence outfit generation scoring.

**Why**: The personalization flywheel has a broken link — Taste Ledger is populated but not consumed.

**Files**: `generation.py` — scoring functions | `mira_controller.py` — handler passes taste context

**Implementation**: Add taste-derived bonus to composite scoring:
```python
def score_outfit_against_targets(items, targets, user_profile, taste_context=None):
    # ... existing scoring ...
    if taste_context:
        taste_bonus = score_taste_alignment(items, taste_context)
        scores['composite_score'] = scores['composite_score'] * 0.85 + taste_bonus * 0.15
    return scores
```

**Dependencies**: P1-10 (ensures taste data is being populated via combined extraction)
**Effort**: M (1-2 days — needs careful weighting + simulation test validation)
**Acceptance criteria**: Outfits reflect stated preferences. Simulation tests still pass.

---

### P2-07: Optimize DB Connection Health Check

**What**: `closet_db.py` runs `SELECT 1` on every connection checkout. Adds 5-15ms per query.

**Why**: 10-20 queries per generation = 50-300ms overhead.

**Files**: `closet_db.py` — `get_connection()` (lines 92-126)

**Implementation**: Time-based check (only if idle >30s) instead of every checkout. Track `conn._last_used` timestamp.

**Dependencies**: P2-01 (validates improvement)
**Effort**: M (half day — careful testing since DB connectivity is foundational)
**Acceptance criteria**: Health check only fires for connections idle >30s. No increase in connection errors.

---

### P2-08: Skip Closet Context on Generic Fashion Questions

**What**: `_handle_fashion_question` runs 3-4 expensive DB/graph queries unconditionally, including for generic questions like "what colors go with navy?" that don't reference the user's wardrobe.

**Why**: 200-400ms wasted on ~60% of fashion questions that don't benefit from closet context.

**Files**: `backend/controller/mira_controller.py` — `_handle_fashion_question()` (line 4760)

**Implementation**: Add a keyword heuristic to skip closet context for generic questions:
```python
# Only build closet context when question references user's wardrobe
CLOSET_KEYWORDS = {'my', 'mine', 'closet', 'wardrobe', 'own', 'have', 'got'}
input_words = set(user_input.lower().split())
needs_closet_context = bool(input_words & CLOSET_KEYWORDS)

closet_context = ""
if needs_closet_context:
    try:
        from services.compatibility import get_connectivity_stats, get_orphan_items
        # ... existing expensive queries ...
    except Exception as e:
        logger.warning(f"Could not build closet context: {e}")
```

**Dependencies**: None
**Effort**: S-M (1-2 hours — simple heuristic, but needs testing to avoid false negatives)
**Acceptance criteria**: "What colors go with navy?" skips closet queries. "What should I do with my red blazer?" still includes closet context.

---

### P2-09: Verify and Switch Batch Scoring to GPT-4o-mini

**What**: `OutfitScorecard.evaluate_batch()` in `outfit_scorecard.py:345` uses hardcoded `gpt-4o`. The main generation path via `score_outfits_batch()` already uses `gpt-4o-mini` via the `OUTFIT_SCORING_MODEL` env var. If the scorecard path is active, scoring is 2-4× more expensive and slower.

**Why**: Switching the scorecard to 4o-mini would save 1-2s latency + ~70% cost reduction on scoring — but needs quality validation first.

**Files**: `backend/methods/outfit_scorecard.py` — line 345

**Implementation**:
1. Make the model configurable: `model=os.getenv('SCORECARD_MODEL', 'gpt-4o')`
2. Run the simulation test suite (110 tests) with both models
3. Compare dimension scores (context_fit, silhouette_balance, cohesion) across both
4. If 4o-mini scores are within 0.5 points on average: ship it
5. If specific dimensions regress: keep 4o for that dimension, use mini for others (or accept the tradeoff)

**Dependencies**: P2-03 (eval harness provides scoring quality baseline)
**Effort**: M (1 day — running evals + analyzing results)
**Acceptance criteria**: Documented quality comparison. If shipped: scoring latency drops by 1-2s, simulation tests still pass.

---

### P2-10: Add Regex Fast Path for High-Confidence Intents

**What**: Beyond the existing `classify_chat_type` (greetings/thanks/goodbyes), add a second regex tier for clearly-expressed intents like "make me an outfit" or "rate this."

**Why**: Would skip the 600-800ms GPT-4o call for ~20-30% of real requests. The LLM classifier remains the fallback.

**Files**: `backend/controller/intent_classifier.py` — add between `classify_chat_type` check and LLM call

**Implementation**:
```python
import re

_HIGH_CONFIDENCE_INTENTS = {
    'generate_outfit': [
        r'^(make|create|build|put together|suggest|give me)\b.*(outfit|look|ensemble)',
        r'^what should i wear',
        r'^(outfit|look) for\b',
    ],
    'rate_outfit': [
        r'^rate (my|this|the)\b',
        r'^(give me a |)(score|rating)',
    ],
    'show_closet': [
        r'^show (me )?(my )?closet',
        r'^what.s in my closet',
    ],
    'analyze_outfit': [
        r'^how do i look',
        r'^what do you think',
    ],
}

def classify_high_confidence(user_input: str) -> str | None:
    text = user_input.lower().strip()
    for intent, patterns in _HIGH_CONFIDENCE_INTENTS.items():
        if any(re.match(p, text) for p in patterns):
            return intent
    return None
```

**Important**: Must run AFTER the flow context check (unlike `classify_chat_type` which currently runs before it). Place after the `pending_clarification` and confirmation-in-flow checks.

**Dependencies**: P1-01 (confirmation fix establishes correct ordering), P2-03 (eval harness validates accuracy)
**Effort**: M (1 day — writing patterns + testing against eval harness to verify no false positives)
**Acceptance criteria**: 20-30% of common requests skip LLM classification with zero false positives on the eval test suite.

---

### P2-11: Template Common Multi-Intent Combinations

**What**: Multi-intent requests ("rate this and add to closet") trigger a GPT-4o call (400-600ms, $0.005) to combine handler outputs. Common combinations are predictable and can be templated.

**Why**: Saves 400-600ms + $0.005 on every multi-intent request that matches a template.

**Files**: `backend/controller/response_combiner.py`

**Implementation**:
```python
_COMBINATION_TEMPLATES = {
    ('rate_outfit', 'add_to_closet'): "{0} And I've saved it to your closet.",
    ('analyze_outfit', 'add_to_closet'): "{0} I've added it to your closet too.",
    ('generate_outfit', 'schedule_outfit'): "{0} I've scheduled it for {date}.",
    ('rate_outfit', 'suggest_improvements'): "{0} {1}",
}

async def combine_responses(responses, intents, original_request, conversation_history):
    intent_tuple = tuple(i['intent'] for i in intents)
    template = _COMBINATION_TEMPLATES.get(intent_tuple)
    if template:
        # Template combination — no LLM needed
        texts = [r['response'] for r in responses]
        return template.format(*texts)
    # Fallback to LLM combination for rare/unknown pairs
    return await _llm_combine(responses, intents, original_request, conversation_history)
```

**Dependencies**: None
**Effort**: M (half day — identify top 5 multi-intent pairs from logs, write templates, test)
**Acceptance criteria**: Top 3-5 multi-intent combinations use templates instead of LLM. Fallback to LLM for uncommon pairs.

---

### P2-12: Intent-Specific Filler Timing Profiles

**What**: Filler tier timings (400ms, 5.4s, 10.4s) are hardcoded and identical for all intents. Outfit generation (~30s) and rating (~10s) have very different timing profiles.

**Why**: For a 10s rating request, tier 3 fires at 10.4s — right as the result arrives, creating a "starts speaking then cuts off" artifact. For a 30s generation, tier 3 fires at 10.4s with 20s of silence afterward. Per-intent timing would improve both cases.

**Files**: `livekit/agent.py` — `run_with_progress()` (line 222)

**Implementation**: Define tier schedules per intent category:
```python
_FILLER_SCHEDULES = {
    'generation':    {'tier1': 0.4, 'tier2_wait': 4.0, 'tier3_wait': 5.0},  # longer gaps for 30s pipeline
    'rating':        {'tier1': 0.4, 'tier2_wait': 3.0, 'tier3_wait': 3.0},  # tighter for 10s pipeline
    'addition':      {'tier1': 0.3, 'tier2_wait': 2.0, 'tier3_wait': 2.0},  # fast for ingestion
    'complementary': {'tier1': 0.4, 'tier2_wait': 3.0, 'tier3_wait': 3.0},
    'default':       {'tier1': 0.4, 'tier2_wait': 3.0, 'tier3_wait': 4.0},
}
```

Then in `_progress()`, look up the schedule by intent instead of using hardcoded waits.

**Dependencies**: P1-02 (filler intent must be passed correctly first), P2-01 (instrumentation to calibrate timing values)
**Effort**: M (1 day — calibrating timings requires real latency data)
**Acceptance criteria**: Rating fillers fire at intervals calibrated to ~10s total. Generation fillers spread across ~30s. No "starts then cuts off" artifacts.

---

## Phase 3: Requires Design or Infrastructure (L/XL-effort)

---

### P3-01: Stream Outfit Items to Frontend Incrementally (L)

**What**: Outfit images wait for full generation before sending. Could show items progressively.

**Design questions**: What does a partial outfit card look like? Placeholder slots? Do items appear in layer order or score order?

**Files**: `agent.py`, `generation.py`, `useLiveKit.ts`

---

### P3-02: Stream LLM Scoring Tokens (L)

**What**: Batch scoring waits for complete JSON before parsing. Could parse incrementally.

**Challenges**: Nested JSON batch output requires incremental parser (ijson) + prompt restructuring to emit one outfit at a time + error handling for partial JSON.

**Files**: `outfit_scorecard.py`, `generation.py`, `openai_client.py`

---

### P3-03: Pre-Generate Daily Outfits (XL)

**What**: Background job generates outfits offline so first request is instant.

**Requirements**: Scheduler infrastructure, occasion prediction (needs mature Taste Ledger), cache invalidation on closet changes, multi-user cost scaling ($0.02/gen × users × daily).

---

### P3-04: Function Calling Refactor — Collapse Intent + Handler (XL)

**What**: OpenAI function calling could combine intent classification and handler execution into a single LLM round-trip, eliminating 600-800ms of classification overhead entirely.

**Risk**: Changes core controller architecture. Requires extensive testing. Already scoped as post-TestFlight.

---

### P3-05: Migrate OpenAIClient to AsyncOpenAI (L)

**What**: `OpenAIClient` uses synchronous `openai.OpenAI`. Every call from async contexts requires `asyncio.to_thread()` wrapping. Multiple call sites forget this wrapper, blocking the event loop.

**Why**: Eliminates the wrapper tax. Makes blocking-the-event-loop impossible for LLM calls. Removes a class of bugs where someone forgets `to_thread`.

**Files**: `backend/services/llm/openai_client.py` — replace `OpenAI` with `AsyncOpenAI` throughout

**Implementation**:
1. Replace `self.client = OpenAI(...)` with `self.client = AsyncOpenAI(...)`
2. Convert `_call_with_retry` to async (already has async variant `async_call_with_retry` — unify them)
3. Make `analyze_with_text`, `analyze_with_vision`, `extract_clothing_semantics` all async
4. Remove all `asyncio.to_thread` wrappers at call sites in `mira_controller.py`, `intent_classifier.py`, `generation.py`
5. Generation methods in `generation.py` that call the client will need to become async (cascading change)

**Dependencies**: P1-06 (immediate `to_thread` fixes for TestFlight), P2-01 (instrumentation validates no regressions)
**Effort**: L (3-5 days — cascading async changes through generation.py and all callers)
**Acceptance criteria**: No `asyncio.to_thread` wrappers for LLM calls anywhere. All LLM calls are natively async. Voice pipeline never blocks on LLM calls.

---

### P3-06: OpenAI Realtime API for Voice Conversation Layer (XL)

**What**: Replace the current STT → Controller → TTS pipeline with OpenAI's Realtime API for the conversational layer, enabling sub-second voice-to-voice latency for chat and fashion questions.

**Why**: The current pipeline adds ~3.5s of overhead (STT 1-2s + TTS 1.5-2s) to every voice turn. The Realtime API handles audio-in → audio-out natively, eliminating STT/TTS as separate steps. For simple interactions (chat, fashion questions), this could reduce total latency from ~5s to <1s.

**Scope**: Voice conversation layer only — NOT the ingestion pipeline, NOT outfit generation (those still need structured controller logic). The Realtime API handles the "fast path" (chat, fashion questions, confirmations); heavy operations (generation, rating) still go through the existing pipeline.

**Requirements**:
- Design the handoff between Realtime API (fast path) and existing controller (heavy path)
- Maintain Eura's personality and teaching style in the Realtime API system prompt
- Preserve Taste Ledger extraction from conversations handled by the Realtime API
- Handle mode switching (user starts chatting, then asks for an outfit — seamless transition)

**Dependencies**: Already deferred to post-TestFlight. Requires stable controller architecture first.
**Effort**: XL (1-2 weeks — new integration + handoff design + personality preservation)

---

*Document generated 2026-03-18. All file paths and line numbers reference the codebase at time of audit.*
