# Plan: 3.09 — Log Rejection Reasons with Extraction

**Owner**: Eura
**Effort**: L (3-5 days, includes eval)
**Risk**: Medium — new extraction prompt needs tuning, but schema/wiring is straightforward

---

## Why

When a user rejects an outfit ("too formal", "not my color", "pass"), the system records the outcome as `rejected` but throws away the *reason*. This is the highest-value taste signal Eura can learn from — and it's currently discarded.

The `notes` field in `outfit_outcomes` exists but is never analyzed. The voice flow captures "pass" but not "too formal for me." The taste ledger (`user_style_dna`) has a `dislikes_constraints` field with `stated_reasons` — but nothing feeds into it from rejections.

Closing this loop means: user rejects → system extracts why → taste ledger updates → future outfits avoid the same mistake.

---

## Current State

### Outcome recording (two paths)

**Voice** (`mira_controller.py:581-640`):
- `_check_outcome_signal()` detects keywords ("pass", "skip it", "not for me") → returns `Optional[str]` (e.g. `'rejected'`)
- `_log_voice_outcome()` stores outcome in DB. No reason text captured.
- The user's full input (e.g., "that's way too formal") is available but not passed to logging.

**REST API** (`api/routes/outfits.py:805-883`):
- `OutcomeRequest` accepts `{outcome, notes}`.
- `notes` is stored in `outfit_outcomes.notes` but never analyzed.
- After storing: rebuilds outcomes summary, updates co-occurrence graph.

### Taste ledger schema (`user_style_dna`)
Already has the right structure for rejection signals:
```json
{
  "dislikes_constraints": {
    "items": ["cargo pants"],
    "attributes": ["showing arms"],
    "stated_reasons": {"cargo pants": "too bulky"}
  },
  "color_preferences": {
    "avoids": ["neon", "pastels"]
  },
  "style_preferences": {
    "formality_range": {"low": "casual", "high": "smart_casual"}
  }
}
```

### Taste extraction (`_extract_signals_and_memories`)
Runs every 3 turns on conversation history. Explicitly conservative — only extracts what the user *stated*. Does not run on outcome events.

### JSONB merge behavior (`upsert_taste_extraction`)
**Must verify before implementation**: confirm that `upsert_taste_extraction()` *appends* to list fields (`dislikes_constraints.items`, `color_preferences.avoids`) and *merges* dict fields (`stated_reasons`). A naïve `jsonb_set` or Python dict update on array fields will *replace* the entire array — meaning only the most recent rejection's items survive. This is silent data loss on the most important Taste Ledger fields. If the existing method doesn't append correctly, fix it as a prerequisite.

---

## Implementation

### Phase 1: Schema + DB layer (Day 1, morning)

**Migration**: `backend/migrations/022_add_rejection_reason.sql`
```sql
ALTER TABLE outfit_outcomes
    ADD COLUMN IF NOT EXISTS rejection_reason JSONB;

COMMENT ON COLUMN outfit_outcomes.rejection_reason IS
    'Structured extraction from rejection: {categories, reasoning, taste_signals, confidence}';
```

**DB methods**: Add to `closet_db.py`
- Update `insert_outcome()` to accept optional `rejection_reason` parameter
- Add `update_outcome_rejection_reason()` for async backfill after extraction completes

**Register migration** in `api/main.py` migration_files list.

**Prerequisite check**: Read `upsert_taste_extraction()` and confirm it appends to list fields. If it replaces, fix the merge semantics first.

**Test**: Migration applies cleanly. `insert_outcome` with rejection_reason round-trips correctly. List-append merge behavior verified with test case.

---

### Phase 2: Extraction prompt + method (Day 1, afternoon – Day 2)

**New file**: `backend/methods/rejection_extractor.py`

This is the core of the task — a focused module that:
1. Takes rejection context (user text, outfit metadata, existing taste)
2. Calls GPT-4o-mini to extract structured rejection reasons
3. **Post-processes output** to enforce structural safety before returning
4. Returns signals ready for taste ledger upsert

```python
REJECTION_CATEGORIES = [
    "formality",    # "too formal", "too casual"
    "color",        # "colors don't work", "not my colors"
    "silhouette",   # "too baggy", "too tight", "wrong proportions"
    "fit",          # "wouldn't fit right", "too short/long"
    "pattern",      # "too busy", "don't like stripes"
    "material",     # "looks cheap", "too heavy for summer"
    "style",        # "not my vibe", "too trendy", "too basic"
    "occasion",     # "wouldn't work for X"
    "other"         # catch-all
]

# Structural enforcement: only these fields may be written from rejection extraction.
# Prevents the LLM from inferring positive preferences from negative statements.
_ALLOWED_TASTE_SIGNAL_KEYS = {
    "dislikes_constraints.items",
    "dislikes_constraints.attributes",
    "dislikes_constraints.stated_reasons",
    "color_preferences.avoids",
}

async def extract_rejection_reason(
    llm_client,
    user_input: str,
    outfit_context: dict,       # items, occasion, score
    existing_taste: dict = None  # current taste ledger for context
) -> dict:
    """
    Returns:
    {
        "categories": ["formality", "color"],
        "reasoning": "User finds the combination too dressy for their usual style",
        "taste_signals": {
            "dislikes_constraints": {"attributes": ["formal suits for casual occasions"]},
        },
        "confidence": 0.85
    }
    """
    # 1. Call LLM
    raw = await _call_extraction_llm(llm_client, user_input, outfit_context, existing_taste)

    # 2. Post-process: strip any taste_signals keys not in _ALLOWED_TASTE_SIGNAL_KEYS
    raw["taste_signals"] = _enforce_allowlist(raw.get("taste_signals", {}))

    return raw
```

**Post-processing allowlist** (`_enforce_allowlist`):
The prompt says "never infer the opposite preference," but LLMs don't always follow instructions. Structural enforcement ensures that even if GPT-4o-mini returns `style_preferences.formality_range.high: casual` from a "too formal" rejection, it's stripped before storage. Only negative/dislike fields are writable from rejection extraction.

**Extraction prompt design principles** (from CLAUDE.md):
- Conservative: only extract what the user explicitly stated
- Never infer positive preferences from rejections ("didn't like X" ≠ "likes opposite of X")
- If user just says "pass" with no reason → `confidence: 0.0`, empty signals
- If contradicting existing taste → flag as update, not error

**Prompt template**:
```
You are analyzing why a user rejected an outfit suggestion.

User said: "{user_input}"
Outfit contained: {outfit_items_summary}
Occasion: {occasion}
User's known preferences: {taste_summary}

Extract:
1. categories: Which dimensions triggered rejection? Pick from: [formality, color, silhouette, fit, pattern, material, style, occasion, other]
2. reasoning: One sentence — why was it rejected?
3. taste_signals: What should we remember to AVOID? Structure as:
   - dislikes_constraints.items: specific items to avoid
   - dislikes_constraints.attributes: general attributes to avoid
   - dislikes_constraints.stated_reasons: {item/attribute: reason}
   - color_preferences.avoids: colors to avoid
   IMPORTANT: Only output fields from the list above. Do NOT output style_preferences, formality_range, or any positive preference fields. We only extract what the user wants to AVOID.
4. confidence: 0.0-1.0 (0.0 if user gave no reason, 1.0 if explicit and clear)

Rules:
- Only extract what the user EXPLICITLY stated or clearly implied
- "pass" alone = confidence 0.0, no signals
- Never infer the opposite preference (rejecting formal ≠ preferring casual)
- If the rejection contradicts known preferences, still extract it (preferences evolve)

Return JSON only.
```

**Model**: GPT-4o-mini (cost-efficient, this is a simple extraction task)

**Confidence threshold**: Default to **0.6** (conservative). This will be calibrated downward only if eval shows unacceptable recall at 0.6. The master plan's "explicitly conservative" principle means we should err toward missing some signals rather than polluting the taste ledger.

**Hard rule**: Below 0.5 = no Taste Ledger write, only DB storage for auditing. This prevents "meh" (low-signal input) from producing taste updates.

**Test**: Unit tests with fixture cases:
1. "too formal" → categories: ["formality"], confidence: 0.8+
2. "colors don't work" → categories: ["color"], confidence: 0.8+
3. "pass" → confidence: 0.0, empty signals
4. "too baggy and the colors are off" → categories: ["silhouette", "color"]
5. "meh" → confidence: 0.1-0.3, **no taste ledger write** (below 0.5 threshold)
6. "love the top but hate the pants" → partial rejection, specific item signals
7. Post-processing test: LLM returns `style_preferences.formality_range` → stripped by allowlist

---

### Phase 3: Wire into voice flow (Day 3)

**File**: `backend/controller/mira_controller.py`

**IMPORTANT**: Do NOT change the return type of `_check_outcome_signal()`. It returns `Optional[str]` and every caller pattern-matches on the string (e.g., `if outcome == 'rejected'`). Changing it to `Optional[dict]` would silently break all callers — `{"outcome": "rejected"} == 'rejected'` is always `False`.

Instead, add a separate method to get rejection context:

```python
def _get_rejection_context(self, user_input: str) -> dict:
    """Get outfit context for rejection extraction without changing outcome signal API."""
    context = {"raw_input": user_input}

    # Use session state for generated outfit context (most voice outfits are generated)
    if hasattr(self, 'last_generated_outfit') and self.last_generated_outfit:
        context["outfit_items"] = self.last_generated_outfit.get("items", [])
        context["occasion"] = self.last_generated_outfit.get("occasion", "")
    elif hasattr(self, 'current_session_context'):
        context["occasion"] = self.current_session_context.get("occasion", "")

    return context
```

Update `_log_voice_outcome()` — cache invalidation happens **synchronously**, extraction is fire-and-forget:

```python
async def _log_voice_outcome(self, outfit_id: str, outcome: str, user_input: str = ""):
    # Invalidate cache IMMEDIATELY (synchronous) — before any async work.
    # This ensures the next generation won't use stale pre-rejection taste data,
    # even if extraction hasn't completed yet.
    self._taste_context_cache = None

    # Existing outcome logging (unchanged)
    self.db.insert_outcome(self.user_id, outfit_id, outcome)
    self.db.rebuild_outcomes_summary(self.user_id)

    # Fire-and-forget extraction for rejections with reason text
    if outcome == 'rejected' and user_input and user_input.lower().strip() not in ('pass', 'no', 'nah', 'skip'):
        rejection_context = self._get_rejection_context(user_input)
        asyncio.create_task(self._extract_and_store_rejection(
            outfit_id, user_input, rejection_context
        ))

async def _extract_and_store_rejection(self, outfit_id, user_input, rejection_context):
    """Fire-and-forget extraction — runs after response is sent."""
    try:
        taste = self.db.get_taste_context(self.user_id)

        rejection_data = await extract_rejection_reason(
            self.llm_client, user_input,
            outfit_context=rejection_context, existing_taste=taste
        )

        if rejection_data and rejection_data.get("confidence", 0) >= 0.6:
            # Store structured rejection reason
            self.db.update_outcome_rejection_reason(
                self.user_id, outfit_id, rejection_data
            )
            # Upsert taste signals (only allowed fields, enforced by allowlist)
            if rejection_data.get("taste_signals"):
                self.db.upsert_taste_extraction(
                    self.user_id, rejection_data["taste_signals"]
                )
                # Invalidate again after new data lands
                self._taste_context_cache = None
        elif rejection_data:
            # Below confidence threshold: store for auditing only, no taste write
            self.db.update_outcome_rejection_reason(
                self.user_id, outfit_id, rejection_data
            )
    except Exception as e:
        logger.warning(f"Rejection extraction failed (non-fatal): {e}")
```

**Regression test**: Assert `_check_outcome_signal("pass")` returns `Optional[str]`, not dict. Assert all existing callers still work.

**Test**: Mock LLM, verify:
- Rejection with reason triggers extraction
- Rejection with bare "pass" skips extraction entirely (no LLM call)
- Cache invalidated immediately (synchronous), before fire-and-forget starts
- Extraction failure doesn't break outcome logging
- Taste ledger updates only when confidence >= 0.6
- Below-threshold extractions stored in rejection_reason column but don't write to taste ledger

---

### Phase 4: Wire into REST API (Day 3-4)

**File**: `backend/api/routes/outfits.py`

Update `record_outfit_outcome()`:
```python
@router.post("/{outfit_id}/outcome")
async def record_outfit_outcome(outfit_id, request: OutcomeRequest, ...):
    # Existing outcome logging (unchanged)
    db.insert_outcome(user_id, outfit_id, request.outcome, request.notes)

    # NEW: Extract rejection reasons if applicable
    if request.outcome == 'rejected' and request.notes:
        try:
            outfit = db.get_outfit(outfit_id)
            taste = db.get_taste_context(user_id)
            rejection_data = await extract_rejection_reason(
                llm_client, request.notes,
                outfit_context={"outfit_items": outfit.get("items", []) if outfit else [],
                                "occasion": outfit.get("occasion", "") if outfit else ""},
                existing_taste=taste
            )
            if rejection_data:
                db.update_outcome_rejection_reason(user_id, outfit_id, rejection_data)
                if rejection_data.get("confidence", 0) >= 0.6 and rejection_data.get("taste_signals"):
                    db.upsert_taste_extraction(user_id, rejection_data["taste_signals"])
        except Exception as e:
            logger.warning(f"Rejection extraction failed: {e}")

    # Rest of existing logic (rebuild summary, co-occurrence, etc.)
    ...
```

**Note**: REST path is blocking (caller waits) since the endpoint already does multiple DB ops. Extra ~200ms for GPT-4o-mini is acceptable. REST path always has outfit context from DB (unlike voice path).

**Test**: Integration test via API:
- POST /outfits/{id}/outcome with `{outcome: "rejected", notes: "too formal"}`
- Verify rejection_reason column populated
- Verify taste ledger updated only when confidence >= 0.6

---

### Phase 5: Eval + tuning (Day 4-5)

**New file**: `backend/tests/eval/test_rejection_extraction.py`

Build a fixture set of 30+ rejection scenarios:

| Input | Expected Categories | Expected Confidence | Taste Ledger Write? |
|-------|-------------------|-------------------|-------------------|
| "pass" | [] | 0.0 | No (skipped entirely) |
| "nah" | [] | 0.0-0.1 | No |
| "meh" | [] | 0.1-0.3 | No (below 0.5) |
| "not really my style" | ["style"] | 0.4-0.6 | Only if >= 0.6 |
| "too formal" | ["formality"] | 0.8+ | Yes |
| "those colors are awful together" | ["color"] | 0.9+ | Yes |
| "love the top but the pants are too baggy" | ["silhouette", "fit"] | 0.7+ | Yes |
| "wouldn't work for brunch" | ["occasion"] | 0.7+ | Yes |
| "it's fine but I'd never actually wear that" | ["style"] | 0.4-0.6 | Borderline |

**Eval metrics**:
- Category precision/recall per category
- Confidence calibration (high confidence → correct extraction?)
- False positive rate on "pass" / "nah" (should be ~0)
- **Allowlist enforcement**: no eval case should produce taste_signals outside allowed keys
- **Negative inference check**: no eval case should produce positive preference fields

**Critical eval: Include outfit context in fixtures.** Test with both full outfit context (REST path) and minimal/empty context (voice path with no session state). Measure accuracy delta — if voice-path accuracy is significantly lower, revisit how much context is available from session state.

**Integration test (full loop)**:
Validate the complete feedback flywheel:
1. Record rejection with reason text
2. Verify extraction runs and signals stored in `user_style_dna`
3. Trigger a new generation for the same user
4. Verify `get_taste_context()` returns the updated dislikes
5. *(If taste signals are wired into generation scoring)* Verify rejected attribute is suppressed

**Note on downstream impact**: The master plan notes that taste signals aren't yet fully wired into generation scoring (Phase 2 items 2.15, 2.17). This means extraction accuracy alone doesn't guarantee recommendation impact. The integration test should verify at minimum that `get_taste_context()` reflects the new signals — the generation wiring is a separate task.

**Tune prompt** based on eval results. Adjust confidence threshold down from 0.6 only if recall is unacceptably low at that level.

---

## Files Changed

| File | Change |
|------|--------|
| `backend/migrations/022_add_rejection_reason.sql` | **New** — schema migration |
| `backend/api/main.py` | Add migration to list (~line 94) |
| `backend/methods/rejection_extractor.py` | **New** — extraction logic + prompt + post-processing allowlist |
| `backend/services/storage/closet_db.py` | Add `update_outcome_rejection_reason()`. Verify/fix list-append merge in `upsert_taste_extraction()`. |
| `backend/controller/mira_controller.py` | Add `_get_rejection_context()`, `_extract_and_store_rejection()`. Update `_log_voice_outcome()` to pass user_input + invalidate cache synchronously. **Do NOT change `_check_outcome_signal()` return type.** |
| `backend/api/routes/outfits.py` | Update `record_outfit_outcome()` |
| `backend/tests/eval/test_rejection_extraction.py` | **New** — eval harness |
| `backend/tests/test_rejection_extraction.py` | **New** — unit tests + integration test for full loop |

---

## Risks & Mitigations

| Risk | Mitigation |
|------|-----------|
| Extraction hallucinates positive preferences from negative statements | Post-processing allowlist strips any keys outside `dislikes_constraints.*` and `color_preferences.avoids`. Structural enforcement, not just prompt instructions. |
| JSONB merge replaces arrays instead of appending | Verify `upsert_taste_extraction()` merge behavior in Phase 1 as prerequisite. Fix if needed. |
| Low-confidence extractions pollute taste ledger | Confidence threshold 0.6 (conservative). Below 0.5 = DB storage only, no taste write. Calibrate via eval. |
| Voice path has no outfit context for generated outfits | Use `last_generated_outfit` from session state, or at minimum pass occasion. Eval measures accuracy with/without context. |
| Contradicts existing taste | Treat as preference evolution. JSONB merge appends new dislikes, doesn't erase old ones. |
| LLM cost | GPT-4o-mini at ~$0.001 per extraction. Only fires on rejections with reason text. |
| Latency on voice path | Fire-and-forget `asyncio.create_task`. Cache invalidated synchronously before task fires. |
| mira_controller.py is high-risk file | Changes are additive. `_check_outcome_signal()` return type is NOT changed. New methods + one update to `_log_voice_outcome()`. |
| Extracted signals don't influence recommendations | Integration test verifies `get_taste_context()` reflects new signals. Full generation impact depends on Phase 2 items 2.15/2.17 being completed separately. |

---

## Coordination Note

This task is independent of the generation latency work. The only shared file is `mira_controller.py`, and changes are in different methods (outcome handling vs. generation flow). Low conflict risk.

---

## Definition of Done

- [ ] Migration adds `rejection_reason` JSONB column to `outfit_outcomes`
- [ ] `upsert_taste_extraction()` correctly appends to list fields (verified, not assumed)
- [ ] Post-processing allowlist enforced: only `dislikes_constraints.*` and `color_preferences.avoids` writable
- [ ] Voice rejections with reasons trigger async extraction; cache invalidated synchronously
- [ ] Voice path passes outfit context from session state (not None for generated outfits)
- [ ] REST rejections with notes trigger extraction
- [ ] Confidence >= 0.6 → taste ledger write. Below 0.5 → DB only, no taste write.
- [ ] `_check_outcome_signal()` return type unchanged (`Optional[str]`), regression test added
- [ ] Eval harness with 30+ cases, >80% category accuracy, 0% false positives on "pass"/"nah"
- [ ] Integration test validates: rejection → extraction → taste ledger → `get_taste_context()` reflects update
- [ ] Extraction failure never blocks outcome logging
- [ ] Existing tests pass
