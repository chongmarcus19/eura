# Plan: 3.05 — Migrate OpenAIClient to AsyncOpenAI

**Owner**: Eura
**Effort**: L (3-5 days)
**Risk**: High — cascading change across 21 files, but mechanical and testable per-phase

---

## Why

Every LLM call currently blocks a thread. The codebase works around this with `asyncio.to_thread()` wrappers and a `ThreadPoolExecutor` — but inconsistently. Some async endpoints call sync OpenAI methods directly (mira_controller.py:3176, 3199), blocking the event loop. The voice agent stutters when this happens.

Migrating to `AsyncOpenAI` eliminates the entire class of problem. No wrappers, no thread pools, no missed call sites.

---

## Current State

- **OpenAIClient** (`backend/services/llm/openai_client.py`): Fully sync. 5 public methods: `analyze_with_text`, `analyze_with_vision`, `analyze_frame_comprehensive`, `analyze_clothing_semantics`, `extract_semantics_safe`.
- **`async_call_with_retry()`**: Already exists in the same file (line 95). Expects `AsyncOpenAI` client. Used by `outfit_scorecard.py` and `style_extractor.py`.
- **Rating.py lines 1075, 1144**: Already try to access `OpenAIClient().async_client` — property doesn't exist yet. This is a latent bug that must be fully resolved (not just the AttributeError — see Phase 1c).
- **21 files** import or use `OpenAIClient`.

### Caller patterns today

| Pattern | Files | Example |
|---------|-------|---------|
| `asyncio.to_thread(client.method)` | mira_controller.py, signal_extractor.py | Correct but wasteful |
| Sync call in async context (no wrapper) | mira_controller.py:3176/3199, closet.py | **Blocks event loop** |
| `ThreadPoolExecutor.submit()` | generation.py:2037 | Works but complex |
| Already async via `async_call_with_retry` | outfit_scorecard.py, style_extractor.py | Needs correct client type |
| Pure sync context (called via `to_thread` from controller) | generation.py:1012, rating.py | Safe today because threaded, but becomes async in Phase 3 |
| Standalone scripts | populate_db_from_images.py | No event loop, stays sync |
| Per-call instantiation | intent_classifier.py | Creates/destroys connection pools per call — **must fix** |

---

## Strategy: Dual-Client, Incremental Migration

Add an `AsyncOpenAI` client alongside the existing sync client. Create async versions of each method. Migrate callers file-by-file. Remove sync methods only after all callers are migrated.

This avoids a big-bang rewrite and lets you ship each phase independently.

---

## Phase 1: Foundation — Add async client + async methods (Day 1)

**Files**: `backend/services/llm/openai_client.py`, `backend/methods/rating.py`

### 1a. Add AsyncOpenAI client to `__init__`
```python
from openai import AsyncOpenAI

class OpenAIClient:
    def __init__(self, api_key=None, model="gpt-4o"):
        self.client = openai.OpenAI(api_key=api_key or os.getenv("OPENAI_API_KEY"))
        self.async_client = AsyncOpenAI(api_key=api_key or os.getenv("OPENAI_API_KEY"))
        self.model = model
```

### 1b. Add async method variants
For each sync method, add an async counterpart:
- `async analyze_with_text_async(...)` — uses `self.async_client`
- `async analyze_with_vision_async(...)` — uses `self.async_client`
- `async analyze_frame_comprehensive_async(...)` — uses `self.async_client`
- `async analyze_clothing_semantics_async(...)` — uses `self.async_client`

Each wraps `async_call_with_retry(self.async_client, ...)` with the same parameters/parsing as the sync version. Circuit breaker checks remain identical.

### 1c. Fix rating.py latent bug — FULLY

Lines 1075 and 1144 access `OpenAIClient().async_client`. Phase 1a fixes the `AttributeError`, but that's not sufficient. **Must inspect what those lines do with the result:**
- If they call async methods on `async_client` without `await` → they'll get a coroutine object that never executes (silent failure, worse than the current AttributeError)
- If they pass `async_client` to `OutfitScorecard()` which awaits internally → correct

**Action**: Read lines 1075 and 1144. If they produce un-awaited coroutines, either:
- (a) Convert those specific callsites to properly `await` (if the calling function is already async), or
- (b) Defer to Phase 3 with an explicit `# TODO(phase3): await this` comment and a test that asserts the current behavior is documented

### 1d. Update singleton caches
```python
# generation.py — get_openai_client() stays sync for now
# rating.py — _get_openai_client() stays sync for now
# Both will have .async_client available when needed
```

### 1e. Verify circuit breaker async safety
The plan asserts `CircuitBreaker` is safe for async because it "uses simple counters." **Verify this claim**: read the circuit breaker implementation and confirm that counter mutations don't span `await` points. If the pattern is:
```python
self.failure_count += 1
await something()  # ← another coroutine could mutate failure_count here
if self.failure_count >= threshold:
```
...then it races. If it's a simple increment-check-record with no internal awaits, it's fine. Cite the relevant lines in the verification.

### 1f. Acceptance criteria for async_call_with_retry callers
`outfit_scorecard.py` and `style_extractor.py` already call `async_call_with_retry()` expecting `AsyncOpenAI` directly. After Phase 1, they should pass `client.async_client` (not the `OpenAIClient` wrapper). Verify these callsites work correctly with the new property.

**Checkpoint**: Run full test suite after Phase 1, before touching any caller files. This confirms the dual-client state is stable.

**Test**: Import check passes. Existing tests pass unchanged. New unit tests for async methods (mock AsyncOpenAI).

**Acceptance**:
- `OpenAIClient` has both `.client` (sync) and `.async_client` (async)
- All async methods return identical results to sync counterparts
- rating.py lines 1075/1144 fully resolved (no un-awaited coroutines)
- Circuit breaker verified safe for single-event-loop async (with cited lines)
- `outfit_scorecard.py` and `style_extractor.py` correctly receive `AsyncOpenAI` via `.async_client`

---

## Phase 2: Migrate controller + API routes (Day 2)

**Files**: `mira_controller.py`, `closet.py`, `conversation.py`, `bridge.py`, `intent_classifier.py`, `response_combiner.py`

### 2a. Fix intent_classifier.py per-call instantiation FIRST
`intent_classifier.py` creates `OpenAIClient()` per call. `AsyncOpenAI` uses `httpx.AsyncClient` with a connection pool internally. Per-call instantiation creates and destroys connection pools on every intent classification — more expensive than the sync equivalent. **Fix this before or during Phase 2**: use a module-level singleton like generation.py does.

```python
_intent_client = None

def _get_intent_client():
    global _intent_client
    if _intent_client is None:
        _intent_client = OpenAIClient(model=INTENT_MODEL)
    return _intent_client
```

### 2b. mira_controller.py — replace all `to_thread` wrappers + fix bare sync calls
```python
# BEFORE (line 512):
result = await asyncio.to_thread(self.llm_client.analyze_with_text, ...)

# AFTER:
result = await self.llm_client.analyze_with_text_async(...)
```

Fix bare sync calls:
```python
# BEFORE (line 3176 — blocks event loop):
result = self.llm_client.analyze_frame_comprehensive(...)

# AFTER:
result = await self.llm_client.analyze_frame_comprehensive_async(...)
```

### 2c. API routes — replace sync calls with async
- `closet.py`: `client.analyze_clothing_semantics(...)` → `await client.analyze_clothing_semantics_async(...)`
- `conversation.py`: Same pattern
- `bridge.py`: Same pattern

### 2d. Intent classifier + response combiner
- Replace sync calls with async variants (using the new singleton from 2a).

### 2e. Verification step
Run a grep for `asyncio.to_thread` calls with LLM methods in controller/API layer — assert zero results. Consider making this a CI check so it doesn't regress.

**Test**: Full backend test suite. Manual test: voice agent processes video frame without stutter.

**Acceptance**: Zero `asyncio.to_thread` calls remain for LLM operations in controller/API layer. No per-call `OpenAIClient()` instantiation in any async context.

---

## Phase 3: Migrate generation.py + rating.py — BLOCKED on cofounder's latency work

**Files**: `generation.py`, `rating.py`, `outfit_scorecard.py`

### ⚠️ HARD SEQUENCING DECISION

**Phase 3 is blocked until cofounder's generation latency work (Phase 2 items 2.11-2.14) is merged and stable.**

The cofounder's active work modifies `score_outfits_batch()`, `create_outfit()`, `create_outfit_options()`, and adds `asyncio.gather` calls and restructured candidate pipelines. Phase 3 makes these same functions async — cascading signature changes through the same file.

If both land concurrently, the merge conflict is not "mechanical" — it's a rebase against substantially modified methods with different signatures and restructured internals. This is not a coordination note; it's a sequencing blocker.

**Plan**: Ship Phases 1-2 now. Explicitly defer Phase 3 until cofounder's generation.py changes are merged. Then do Phase 3 as a clean pass on the final state.

### 3a. generation.py — replace ThreadPoolExecutor scoring

```python
# BEFORE (line 2037):
_future = _SCORING_EXECUTOR.submit(client.analyze_with_text, ...)
result = _future.result(timeout=8.0)

# AFTER:
result = await asyncio.wait_for(
    client.analyze_with_text_async(...),
    timeout=8.0
)
```

This requires the calling function to be async. Cascade:
- `score_outfits_batch()` → becomes `async score_outfits_batch()`
- `create_outfit()` → becomes `async create_outfit()`
- `create_outfit_options()` → becomes `async create_outfit_options()`
- Callers in mira_controller.py already use `await asyncio.to_thread(create_outfit, ...)` — replace with `await create_outfit(...)`

### 3b. Feature flag for dual scoring systems
Two scoring paths exist: `score_outfits_batch()` (gpt-4o-mini) and `OutfitScorecard.evaluate_batch()` (gpt-4o). If `score_outfits_batch()` becomes async, the feature flag branch that selects between them must await either branch. `OutfitScorecard.evaluate_batch()` is already async. Verify the feature flag code handles both as async.

### 3c. generation.py — target inference (line 1012)
```python
# BEFORE:
result = llm_client.analyze_with_text(...)

# AFTER:
result = await llm_client.analyze_with_text_async(...)
# infer_outfit_targets() becomes async
```

### 3d. rating.py — vision calls
- Lines 503, 662, 829: `client.analyze_with_vision(...)` → `await client.analyze_with_vision_async(...)`
- Rating functions become async. Callers in mira_controller.py already wrap with `to_thread` — replace with direct `await`.

**Note on rating.py characterization**: rating.py is described as "pure sync context" in the Phase 1 table, but that's only true because it's called via `asyncio.to_thread` from the controller. In Phase 3, when generation.py becomes async, rating.py must become async too — this is a dependency chain, not an independent decision.

### 3e. outfit_scorecard.py — already async
- Currently expects `AsyncOpenAI` directly. Update to accept `OpenAIClient` and use `.async_client` internally, OR pass `client.async_client` at construction.

**Test**: Generation and rating test suites. Perf comparison: async should be slightly faster (no thread overhead).

**Acceptance**: `_SCORING_EXECUTOR` ThreadPoolExecutor removed. All generation/rating methods are async. Feature flag for dual scoring systems works with both async paths.

---

## Phase 4: Migrate services + cleanup (Day 4-5)

**Files**: Pinterest services, CV services, reverse_search.py, scripts, tests

### 4a. Pinterest services
- `signal_extractor.py`: Remove `to_thread` wrapper, use async method directly.
- `style_extractor.py`: Already uses `async_call_with_retry` — verify it receives correct client.
- `sync.py`: Sync context is fine — keep using sync methods (these are background jobs).

### 4b. Computer vision
- `color_palette_analyzer.py`: Migrate to async if called from async context.

### 4c. reverse_search.py
- Line 398 calls `_call_with_retry()` directly (internal method). Replace with `analyze_with_text_async()`.

### 4d. Scripts
- `populate_db_from_images.py`: Keep sync (standalone script, not in event loop).

### 4e. Tests
- Update mocks to handle async methods.
- Add async test cases using `pytest-asyncio`.
- Verify pytest-asyncio mode configuration (strict vs auto) — specify `asyncio_mode` in `pytest.ini` if needed.

### 4f. Cleanup
- Remove `_SCORING_EXECUTOR` from generation.py.
- Remove all remaining `asyncio.to_thread` wrappers for LLM calls.
- Keep sync methods on OpenAIClient for standalone scripts.

**Test**: Full test suite. Import check. Manual smoke test of voice agent + REST API.

**Acceptance**: No `to_thread` wrappers for LLM calls anywhere except standalone scripts. Circuit breaker works with async client.

---

## Risks & Mitigations

| Risk | Mitigation |
|------|-----------|
| Phase 3 merge conflict with cofounder's generation.py work | **Hard block**: Phase 3 deferred until cofounder's latency changes merged. Not a coordination note — a sequencing decision. |
| Rating.py un-awaited coroutines after adding `.async_client` | Phase 1c inspects lines 1075/1144 and resolves fully — no "fix later" for silent failures. |
| Circuit breaker thread safety with async | Phase 1e verifies implementation — cite lines, don't assert safety without reading code. |
| Per-call OpenAIClient() instantiation in intent_classifier.py | Phase 2a fixes to singleton before migration. Prevents httpx connection pool churn. |
| Feature flag breaks when both scoring paths are async | Phase 3b explicitly handles dual scoring system feature flag. |
| Sync scripts break | Keep sync methods on OpenAIClient. Scripts continue using `client.analyze_with_text()`. |
| Test suite needs pytest-asyncio | Already in deps. Phase 4e specifies asyncio_mode configuration. |
| Singleton cache with two clients | One `OpenAIClient` instance holds both. No duplication of cache logic. |

---

## Coordination Note

**Phases 1-2 are independent of cofounder's work and can ship immediately.** They touch controller/API/services but not generation.py.

**Phase 3 is blocked** on cofounder's generation latency work (2.11-2.14). Ship after those changes are merged and stable.

**Phase 4** can overlap with Phase 3 for non-generation services, or follow sequentially.

---

## Definition of Done

### Phases 1-2 (ship now):
- [ ] `OpenAIClient` has `async_client` property and async method variants
- [ ] Rating.py lines 1075/1144 fully resolved (no un-awaited coroutines)
- [ ] Circuit breaker verified safe for async (implementation audited, lines cited)
- [ ] `intent_classifier.py` uses singleton client (no per-call instantiation)
- [ ] Zero `asyncio.to_thread` wrappers for LLM calls in controller/API layer
- [ ] Grep verification: no LLM-related `to_thread` calls in controller/API
- [ ] `outfit_scorecard.py` and `style_extractor.py` correctly use `.async_client`
- [ ] Existing test suite passes
- [ ] No event-loop blocking from LLM calls in voice agent path

### Phase 3 (after cofounder's generation.py changes merge):
- [ ] `ThreadPoolExecutor` for scoring removed from generation.py
- [ ] All generation/rating methods are natively async for LLM calls
- [ ] Feature flag for dual scoring systems handles both async paths
- [ ] Controller callers updated: `await create_outfit()` replaces `asyncio.to_thread(create_outfit)`

### Phase 4 (cleanup):
- [ ] Pinterest/CV services migrated to async methods
- [ ] All remaining `to_thread` wrappers removed (except standalone scripts)
- [ ] Test suite updated with async test patterns
- [ ] pytest-asyncio mode configured
