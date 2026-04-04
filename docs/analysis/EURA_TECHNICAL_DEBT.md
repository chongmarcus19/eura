# Eura Technical Debt Analysis

**Companion to**: `EURA_ACTION_PLAN.md`
**Date**: 2026-03-18
**Purpose**: Comprehensive inventory of what's wrong, why it's wrong, and how it ended up this way. Organized for architectural review, not task execution (see Action Plan for implementation details).

---

## 1. Latency Bottlenecks

### LB-01: Outfit Generation Takes 30-35s End-to-End

**Current behavior**: A "create outfit" request from voice takes 30-35s (VAD → STT → intent classification → generation → TTS). The user hears 3 tiers of filler messages before seeing results. In text/API mode, there's no progress feedback — the request hangs.

**Why it's wrong**: 30 seconds is not a conversation — it's a loading screen. The filler system masks this in voice mode, but the fundamental latency makes rapid iteration impossible. "That's too formal, try again" becomes a 60-second round-trip.

**Root cause**: The generation pipeline has three sequential blocking phases that can't be overlapped:
1. **Target inference** (GPT-4o, 1.5-2.5s) — must complete before candidate retrieval
2. **CPU-bound candidate ranking** (5-15s) — vectorization, graph matching, itertools combination across the full closet. This scales with closet size and is why "7s" from code comments doesn't match reality for non-trivial closets.
3. **Batch scoring** (LLM, 2-4s) — must wait for candidates

The pipeline was designed when closets were small (10-20 items). At 50-200 items, combinatorial explosion in candidate ranking dominates.

**Severity**: High — the single biggest UX issue
**Blast radius**: Every outfit generation request, every user
**Cross-references**: LB-02 (target inference cacheable), LB-03 (scoring model), AD-01 (sync/async prevents streaming)

---

### LB-02: Target Inference Not Cached

**Current behavior**: Every outfit request triggers a GPT-4o call (1.5-2.5s) to parse the occasion into structured targets, even for common occasions like "casual" or "work outfit."

**Why it's wrong**: ~40% of requests are common occasions producing near-identical targets. Each cache miss costs the most expensive single LLM call.

**Root cause**: `infer_outfit_targets()` in `generation.py:735` takes free-text input and always calls GPT-4o. No normalization layer maps similar prompts to canonical cache keys. Caching was a known future optimization.

**Severity**: Medium-High
**Blast radius**: Every outfit generation with a common occasion

---

### LB-03: Two Separate Scoring Paths with Different Models

**Current behavior**: `score_outfits_batch()` in `generation.py` uses `OUTFIT_SCORING_MODEL` (defaults to GPT-4o-mini). `OutfitScorecard.evaluate_batch()` in `outfit_scorecard.py:345` uses hardcoded GPT-4o. Which executes depends on a feature flag.

**Why it's wrong**: Creates 2-4x cost difference and noticeable latency difference depending on active path. Neither path documents why it uses its model.

**Root cause**: The scorecard was built as a more sophisticated replacement (gates → penalties → LLM evaluation). Both paths kept during gradual migration. The model choice in the scorecard was never updated to match the env-var-configurable approach.

**Evidence in code**:
```python
# outfit_scorecard.py:342-350 — hardcoded gpt-4o:
response = await async_call_with_retry(
    self.client,
    model="gpt-4o",  # NOT configurable via env var
    messages=[...],
)

# generation.py:167 — configurable:
OUTFIT_SCORING_MODEL = os.getenv('OUTFIT_SCORING_MODEL', 'gpt-4o-mini')
```

**Severity**: Medium
**Blast radius**: Every outfit generation (cost + latency)

---

### LB-04: Intent Classification Uses GPT-4o at 600-800ms Per Turn

**Current behavior**: Every voice turn (except regex-matched greetings/thanks) makes a GPT-4o call for intent classification.

**Why it's wrong**: This is the tax on every interaction. For a 10-message conversation: 6-8 seconds of cumulative classification overhead.

**Root cause**: The prompt is 152+ lines with nuanced edge cases. GPT-4o was chosen for accuracy on ambiguous inputs. No evaluation harness exists to validate whether a smaller model would maintain accuracy.

**Evidence in code**:
```python
# intent_classifier.py:214 — new client per call, default model gpt-4o:
client = OpenAIClient()  # OpenAIClient defaults to model="gpt-4o"
response = client.analyze_with_text(
    prompt=prompt,      # 152+ lines of intent taxonomy
    max_tokens=250,
    temperature=0.2,
)
```

**Severity**: Medium
**Blast radius**: Every voice and text interaction not regex-matched
**Cross-references**: UX-01 (confirmation bug bypasses classifier), CQ-03 (no eval harness)

---

### LB-05: Mart Cold Start Fetches All Items to Count Them

**Current behavior**: `mart.py:63-65` calls `db.get_user_items(user_id)` — loads every closet item row (embeddings, image bytes, semantic data) into memory — then calls `len()`.

**Why it's wrong**: For 200 items, loads megabytes of data for a single integer comparison. The first operation in the Mart feed, gating starter vs gap mode.

**Root cause**: `_get_closet_count` was the simplest implementation (`len(items)`) and never revisited. The `get_user_items` function existed; nobody noticed it loads full rows.

**Evidence in code**:
```python
# mart.py:63-65
def _get_closet_count(user_id: str) -> int:
    items = db.get_user_items(user_id)  # Loads ALL columns including embeddings, images
    return len(items)                    # Just to get this number
```

**Severity**: Medium-High
**Blast radius**: Every Mart page view, every user

---

### LB-06: DB Connection Health Check Fires on Every Checkout

**Current behavior**: `closet_db.py:101-111` runs `SELECT 1` + `COMMIT` on every connection checkout from the pool.

**Why it's wrong**: 5-15ms per query × 10-20 queries per generation = 50-300ms overhead.

**Root cause**: Railway's proxy kills idle connections after ~120-300s. Without checks, the app gets `OperationalError`. Health check on every checkout was the safe-but-expensive fix. A time-based check (only if idle >30s) would maintain safety at 10% of the cost.

**Evidence in code**:
```python
# closet_db.py:101-111
conn = self._getconn_with_timeout(pool, timeout=5.0)
try:
    if conn.closed:
        pool.putconn(conn, close=True)
        conn = pool.getconn()
    else:
        try:
            conn.cursor().execute("SELECT 1")  # FIRES EVERY TIME
            conn.commit()
        except Exception:
            pool.putconn(conn, close=True)
            conn = pool.getconn()
```

**Severity**: Low-Medium
**Blast radius**: Every DB query in every pipeline

---

### LB-07: Fashion Question Handler Runs Expensive Graph Queries Unconditionally

**Current behavior**: `_handle_fashion_question` in `mira_controller.py:4760-4796` calls `get_connectivity_stats`, `get_orphan_items`, and `get_items_batch` for every fashion question, including "what colors go with navy?"

**Why it's wrong**: Generic fashion knowledge questions don't benefit from closet context. 3-4 DB queries + CPU aggregation wasted.

**Root cause**: The handler was designed to be closet-aware as a differentiator. No heuristic exists to skip context for generic questions.

**Evidence in code**:
```python
# mira_controller.py:4763-4786 — always runs:
items = get_closet_items(self.user_id)           # DB call #1
stats = get_connectivity_stats(...)               # DB call #2
orphan_ids = get_orphan_items(...)                # DB call #3
orphan_items = self.db.get_items_batch(orphan_ids) # DB call #4
```

**Severity**: Low-Medium (200-400ms per fashion question)
**Blast radius**: ~10-15% of voice turns

---

## 2. Architecture & Design Issues

### AD-01: Sync/Async Tension Across the Codebase

**Current behavior**: `OpenAIClient` is synchronous (`openai.OpenAI`). `MiraController.process_user_request` is async. Generation methods in `generation.py` are synchronous. The voice agent runs on an asyncio event loop. Many call sites individually wrap sync calls in `asyncio.to_thread()`.

**Why it's wrong**: Creates a "wrapper tax" where every call site must remember to use `asyncio.to_thread()`. When someone forgets, they silently block the event loop. Three known locations currently block (cv2, PIL, image compression) and there may be more.

**Root cause**: The backend was built synchronous (standard for FastAPI + sync DB). The voice agent added an asyncio event loop. `asyncio.to_thread()` was the pragmatic bridge for shipping. Correct decision at the time, but creates ongoing risk.

**Evidence in code**:
```python
# agent.py:147 — init wrapped correctly:
mira_controller_task = asyncio.create_task(
    asyncio.to_thread(MiraController, user_id=user_id, modality="voice"))

# mira_controller.py:417 — LLM call wrapped correctly:
result = await asyncio.to_thread(self.llm_client.analyze_with_text, ...)

# agent.py:691-725 — process_video() NOT wrapped (BUG):
rgb_frame = rgba_data.reshape((height, width, 4))  # blocks event loop
img = Image.fromarray(rgb_frame.astype('uint8'), 'RGB')  # blocks event loop
img.save(buffer, format='JPEG', quality=92)  # blocks event loop
```

**Severity**: Medium
**Blast radius**: Voice pipeline (text/API users unaffected — FastAPI runs each request in a thread)

---

### AD-02: The Controller Monolith (4856 Lines)

**Current behavior**: `mira_controller.py` handles intent routing, 19+ handlers, taste extraction, memory extraction, closet ingestion, CV initialization, session state, outcome logging, and frame management — all in one file.

**Why it's wrong**: Every feature touches this file. Merge conflicts, hard code review, difficult testing. The file is larger than some entire projects.

**Root cause**: Organic growth. The controller started as a simple router and accumulated everything. Each addition was small ("just add a handler here").

**Severity**: Low (no user impact) — increasingly slows development velocity
**Blast radius**: Developer productivity

**Recommended decomposition** (post-TestFlight):
- `controller/routing.py` — dispatch + response combining
- `controller/handlers/generation.py`, `handlers/rating.py`, `handlers/closet.py`, `handlers/chat.py`
- `controller/extraction.py` — taste and memory
- `controller/ingestion.py` — photo processing

---

### AD-03: Two Scoring Systems with Overlapping Responsibility

**Current behavior**: `score_outfits_batch()` in `generation.py` and `OutfitScorecard.evaluate_batch()` in `outfit_scorecard.py` both score outfit candidates with different models, prompts, and output formats.

**Why it's wrong**: Ambiguity about which is authoritative. Feature flag controls active path. Bug fixes to one don't apply to the other.

**Root cause**: The scorecard was built as a more sophisticated replacement. Gradual migration left both paths. Feature flag was intended to be temporary.

**Severity**: Low-Medium
**Blast radius**: Outfit quality, developer cognitive load
**Cross-references**: LB-03

---

### AD-04: Uncoordinated Async Extractions

**Current behavior**: Taste extraction (every 3 turns) and memory extraction (every 2 turns) fire as independent `asyncio.create_task` calls. On turn 6, both fire simultaneously on the same conversation window.

**Why it's wrong**: Two parallel GPT-4o-mini calls processing identical text.

**Root cause**: Built as separate features at different times. Overlap not noticed because each individually works correctly.

**Evidence in code**:
```python
# mira_controller.py:282-290
asyncio.create_task(self._extract_taste_signals(...))  # every 3 turns
asyncio.create_task(self._extract_memories(...))        # every 2 turns
# Both process: self.state.conversation_history[-3:]
# Both call: GPT-4o-mini
```

**Severity**: Low — wastes one LLM call every 6 turns
**Blast radius**: Cost (~$0.002/call)

---

## 3. Error Handling Gaps

### EH-01: No Circuit Breaker on OpenAI Calls

**Current behavior**: Retries 3x with exponential backoff (1s, 2s, 4s). No circuit breaker.

**Why it's wrong**: During sustained outage, every request in every pipeline burns 7s of retries before failing. With 2-3 LLM calls per generation: 14-21s of futile retrying. Meanwhile, retries amplify load on a struggling API.

**Root cause**: Retry logic handles transient failures (common with OpenAI). Nobody added the complementary circuit breaker because sustained outages are rare. But when they happen, UX is terrible.

**Evidence in code**:
```python
# openai_client.py:85-109
for attempt in range(_MAX_RETRIES):  # 3 attempts
    try:
        return self.client.chat.completions.create(**kwargs)
    except (RateLimitError, InternalServerError, ...) as e:
        wait = _BACKOFF_BASE * (2 ** attempt)  # 1s, 2s, 4s
        time.sleep(wait)  # Note: sync sleep — also blocks in async context
raise last_exc
# No breaker state. No fail-fast after consecutive failures.
```

**Severity**: High during outages, zero during normal operation
**Blast radius**: Every LLM-dependent pipeline (all of them)

---

### EH-02: Silent Item Loss on DB Insert Failure

**Current behavior**: DB insert failure during closet ingestion = item permanently lost. No retry, no user notification.

**Why it's wrong**: User tapped "add", saw no error, item never appears. The expensive computation (LLM, segmentation, embeddings) is discarded.

**Root cause**: DB insert is the last pipeline step. Failure throws an exception caught by a generic handler that logs but doesn't surface to the user as retriable. Every other expensive step has retry logic — this was an oversight.

**Severity**: Low frequency, high impact per occurrence
**Blast radius**: Any closet addition during transient DB issues

---

### EH-03: CLIPSeg Fallback Fails Silently

**Current behavior**: When FASHN + CLIPSeg + rembg all fail, item is never saved. No error shown.

**Why it's wrong**: User sees no feedback. The distinction between "photo contains no clothing" and "extraction crashed" is lost.

**Root cause**: Fallback chain designed for graceful degradation. "No items extracted" treated as "nothing to save" rather than "extraction failed."

**Severity**: Medium
**Blast radius**: ~5% of uploads

---

### EH-04: No Per-Handler Timeout

**Current behavior**: 90s global timeout on `process_user_request`. Individual handlers have no timeout.

**Why it's wrong**: If one handler's LLM hangs on retry cycle, user waits up to 90s before the global timeout fires.

**Root cause**: Per-handler timeouts weren't added because execution times vary widely (10ms-35s). Nobody established appropriate values per handler.

**Evidence in code**:
```python
# mira_controller.py:212 — single 90s window for everything:
async with async_timeout.timeout(90):
    intents = await classify_intents(...)
    # ... ALL handler execution happens inside this single timeout ...
```

**Severity**: Medium
**Blast radius**: Any interaction where a handler hangs

---

## 4. UX-Impacting Issues

### UX-01: Confirmation Short-Circuit Breaks Conversation Flow

**Current behavior**: `classify_chat_type()` catches "yes", "sure", "ok", "sounds good", "perfect" as `general_chat` via regex at `intent_classifier.py:91-98`. Runs before flow context is checked. When Eura asks "Want me to put together a few looks?" and user says "yes", it's classified as generic chat.

**Why it's wrong**: Eura doesn't follow her own conversational thread. The user answered Eura's question. Eura ignores it.

**Root cause**: `classify_chat_type` was a cost-saving fast path for trivial inputs. Confirmation words added because they're short and common. Problem: confirmations are *context-dependent* — "yes" in isolation is trivial, "yes" after a question is an answer. The fast path doesn't check context.

The flow system (`current_flow`, `ConversationFlow` enum) was built to handle exactly this, but the fast path short-circuits before it's consulted:

```python
# intent_classifier.py — execution order:
# Line 78-88: Check pending_clarification ← handles explicit clarification
# Line 91-98: classify_chat_type ← catches confirmations BEFORE flow check (BUG)
# Line 100-120: Build flow context ← never reached for "yes"/"ok"/"sure"
# Line 125-210: LLM prompt with flow-aware rules ← never reached
```

**Severity**: High — functional bug breaking the core conversation contract
**Blast radius**: Every confirmation during active flows (~15-25% of voice turns during generation/rating flows)

---

### UX-02: Wrong Filler Messages for Non-Generation Intents

**Current behavior**: `agent.py:482` hardcodes `intent="generation"` for all `run_with_progress` calls. Filler messages are always generation-themed. The persona module has 5 intent categories of progress messages — only 2 are ever delivered.

**Why it's wrong**: "How do I look?" → "Digging through your closet..." signals Eura is doing the wrong thing. Wrong context actively undermines trust.

**Root cause**: Chicken-and-egg: intent classification happens inside `process_user_request`, but `run_with_progress` wraps the entire call. The intent isn't known at call time. "generation" was hardcoded as the most common heavy intent — expedient but incorrect for ~60% of requests.

**Evidence in code**:
```python
# agent.py:480-483
full_result = await run_with_progress(
    mira_controller.process_user_request(user_text, return_full_result=True),
    intent="generation",  # ← always "generation"
)

# eura_persona.py — these message banks exist but are never delivered:
_PROGRESS_MESSAGES = {
    "generation": [10 messages],     # ← used
    "rating": [6 messages],          # ← NEVER USED for voice rating
    "addition": [4 messages],        # ← only used for closet upload path
    "complementary": [4 messages],   # ← NEVER USED
    "default": [10 messages],        # ← used as fallback
}
# Plus _MID_PROGRESS_MESSAGES and _EXTENDED_PROGRESS_MESSAGES — same pattern
```

**Severity**: Medium-High
**Blast radius**: Every voice turn that isn't generation or closet addition (~60%)

---

### UX-03: No Progress Feedback in Text/API Mode

**Current behavior**: The three-tier filler system only works in voice mode (via TTS). Text API users get no progress indication during 30-35s outfit generation.

**Why it's wrong**: A 30-second HTTP request with no feedback feels broken.

**Root cause**: Filler system designed for voice. No SSE/WebSocket streaming implemented for text path.

**Severity**: Medium (small text API population currently)
**Blast radius**: All text/API interactions with heavy processing

---

### UX-04: Taste Signals Extracted But Not Consumed

**Current behavior**: Taste Ledger extracts preferences every 3 turns, populating `user_style_dna`. This data is injected into prompt context for general responses but NOT used in outfit generation scoring.

**Why it's wrong**: User says "I love earth tones" → Taste Ledger captures it → next outfit ignores it. The personalization promise ("she knows me") has a broken link.

**Root cause**: Intentional deferral. Extraction built first, scoring integration scoped for post-TestFlight. Sound reasoning (validate extraction quality first), but TestFlight users won't experience the personalization loop.

**Severity**: Medium — undermines core differentiator
**Blast radius**: Every outfit for users who've expressed preferences
**Cross-references**: AD-04 (extraction efficiency)

---

## 5. Code Quality & Consistency

### CQ-01: Inconsistent OpenAI Client Instantiation

**Current behavior**: Controller holds persistent `self.llm_client = OpenAIClient()`. Intent classifier creates `client = OpenAIClient()` per call.

**Why it's wrong**: Inconsistency. Per-call pattern means retry state, rate limit counters, and future client-level caching aren't shared.

**Root cause**: Classifier written as standalone module predating the controller's centralized client pattern. Works fine; never refactored.

**Evidence**:
```python
# mira_controller.py:113 — persistent:
self.llm_client = OpenAIClient()

# intent_classifier.py:214 — per-call:
client = OpenAIClient()
```

**Severity**: Low
**Blast radius**: Code maintainability

---

### CQ-02: `_COMPAT_DB` Singleton Race Condition

**Current behavior**: `generation.py:37-44` uses check-then-set lazy init without a thread lock. Two concurrent requests could create two instances.

**Why it's wrong**: Benign today (instances share the pool), but a pattern that becomes a bug if `__init__` gains side effects.

**Evidence**:
```python
# generation.py:37-44
_COMPAT_DB = None
def _get_compat_db():
    global _COMPAT_DB
    if _COMPAT_DB is None:          # Thread A reads None
        _COMPAT_DB = ClosetDatabase()  # Thread B also reads None before A writes
    return _COMPAT_DB
```

**Severity**: Low
**Blast radius**: None currently

---

### CQ-03: No Evaluation Harness for Model Changes

**Current behavior**: No automated test suite validates intent classification accuracy, outfit scoring quality, or taste extraction correctness.

**Why it's wrong**: Switching intent classifier from GPT-4o to GPT-4o-mini is a leap of faith. Changes to scoring prompts can't be validated at scale. The simulation tests (110/110 passing) validate state machines, not LLM output quality.

**Root cause**: Codebase grew from prototype to product with manual testing. Eval infrastructure always planned, never prioritized over features.

**Severity**: Medium — blocks confident model changes and prompt improvements
**Blast radius**: Every LLM-dependent feature

---

### CQ-04: Hardcoded Vibe Incompatibility Map

**Current behavior**: `generation.py:66-82` hardcodes 15 vibe pairs as incompatible with scores from a specific analysis (`vibe_embedding_analysis_2026_03_16.md`).

**Why it's wrong**: Derived from a specific FashionCLIP model version. If model updates, scores change and map may become incorrect. No automated test validates these pairs against the current model.

**Evidence**:
```python
# generation.py:66-82
_VIBE_INCOMPATIBLE = {
    frozenset({'casual', 'dressy'}),       # 0.895 — point-in-time score
    frozenset({'casual', 'formal'}),       # conceptual opposites
    frozenset({'loungy', 'dressy'}),       # 0.829
    # ... 11 more pairs with specific scores that may drift
}
```

**Severity**: Low — correct today, maintenance trap
**Blast radius**: Outfit quality if model changes

---

### CQ-05: Progress Messages Authored But Never Delivered

**Current behavior**: `eura_persona.py` defines progress messages for 5 intent categories × 3 tiers. Only `generation` and `default` are delivered by the main voice path.

**Why it's wrong**: Well-written, intent-specific messages ("Let me take a closer look at what you've got on" for rating) exist but are wasted. The persona module is correct; the delivery mechanism is broken.

**Severity**: Low — wasted effort, missed UX opportunity
**Blast radius**: None negative. Fixing UX-02 immediately activates all this content.
**Cross-references**: UX-02 (the delivery bug)

---

### CQ-06: Inconsistent Error Response Patterns

**Current behavior**: Handlers return errors in multiple formats:
- `{'response': error_msg, 'data': None}` — most handlers
- Raised exceptions caught by outer try/catch — some handlers
- Safe defaults returned silently — LLM parsing failures
- `format_error_response('api_error')` — scattered utility calls

**Why it's wrong**: No consistent protocol for error propagation, user messaging, or logging.

**Root cause**: Each handler written independently with its own error style. No error handling protocol established early on.

**Severity**: Low — inconsistent but functional
**Blast radius**: User experience during errors, developer debugging

---

## Summary: Debt by Category

| Category | Critical Items | Total | Highest Priority |
|----------|---------------|-------|-----------------|
| Latency Bottlenecks | LB-01 (generation), LB-05 (mart count) | 7 | LB-01 is the UX ceiling |
| Architecture & Design | AD-01 (sync/async) | 4 | AD-01 causes event loop blocking |
| Error Handling | EH-01 (circuit breaker) | 4 | EH-01 creates 21s errors during outages |
| UX-Impacting | UX-01 (confirmation bug), UX-02 (wrong fillers) | 4 | UX-01 is a functional bug shipping today |
| Code Quality | CQ-03 (no eval harness) | 6 | CQ-03 blocks all model improvements |

**The three items that should make you uncomfortable**:

1. **UX-01** — Eura is actively ignoring user answers right now. Every "yes" during a generation flow gets swallowed.
2. **EH-01** — The next OpenAI outage will cause 21+ second errors for every user. No graceful degradation exists.
3. **CQ-03** — You can't safely improve any LLM call (intent classification, scoring, extraction) without an eval harness. You're flying blind on quality.

---

*Document generated 2026-03-18. All code references verified against source files provided at time of audit.*
