# Eura Master Plan — Analysis Output
# Generated: April 4, 2026
# Based on: EURA_MASTER_PLAN.md (tasks 0.1–3.10) cross-referenced against live codebase
# Also references: EURA_CLAUDE_CODE_PLAN.md (N0–N10 tracks)

---

## 1. Task Currency Audit

### Critical finding: Massive plan drift

The EURA_MASTER_PLAN.md (dated March 18, 2026) was written against a monolithic codebase structure. Since then, two major refactors occurred:

1. **`generation.py` was split into a directory** with 9 modules (~5,750 lines). Every line number reference to `generation.py` is now stale — functions live in `scoring.py`, `targets.py`, `anchor.py`, `vibes.py`, `core.py`, etc.

2. **`mira_controller.py` was decomposed into mixins** (398-line router + 7 handler files totaling ~2,775 lines). Every reference to `mira_controller.py` above line ~400 is actually in a handler mixin file.

Additionally, **many Phase 1 and Phase 2 tasks have been silently completed** without the plan being updated.

### Full Task Table

| Task ID | File(s) Referenced | Line Numbers Still Valid? | Current State | Notes |
|---------|-------------------|--------------------------|---------------|-------|
| **PHASE 0** | | | | |
| 0.1 | `backend/utils/perf.py` | ✅ Yes | **DONE** | `PerfTimer` class exists (34 lines). PR #141. |
| 0.2 | `backend/methods/generation.py` | ❌ Now `generation/` dir | **DONE** | Marked done PR #141. Quality logging present in `core.py`. |
| **PHASE 1 TRACK A** | | | | |
| 1.01 | `intent_classifier.py` lines 90-98 | ❌ Shifted | **STALE** | `classify_chat_type()` is at lines 478-520. Regex fast path now at lines 52-197. Flow-aware logic exists — but need to verify the specific confirmation short-circuit bug. Likely partially addressed by regex rework. |
| 1.02 | `agent.py` line 480-483 | ❌ Shifted | **DONE** | `_FILLER_SCHEDULES` dict exists (lines 225-236) with per-intent timing profiles. `_infer_filler_intent()` logic integrated into `run_with_progress()`. |
| 1.03 | New migration file | ✅ N/A (new file) | **DONE** | `021_add_closet_composite_indexes.sql` exists with both `idx_closet_items_user_category` and `idx_closet_items_user_created`. |
| 1.04 | `retrieval.py` `get_items_by_ids()` | ✅ Function exists | **DONE** | `get_items_by_ids()` exists as batch fetch. `closet_db.py` has `get_items_batch()`. N+1 pattern resolved. |
| 1.05 | `mart.py:63-65`, `closet_db.py` | ❌ Line shifted | **DONE** | `count_active_items()` exists as lightweight `SELECT COUNT(*)`. `mart.py:64` calls `db.count_active_items()` — no longer loads full closet. |
| 1.06 | `mira_controller.py:3039`, `agent.py:691-725,528-559` | ❌ Mixin, lines shifted | **DONE** | `asyncio.to_thread()` wraps exist: `image_processing.py:323` (`_decode_frame()`), `generation_handlers.py:230`, `selection_handlers.py:571,610`. |
| 1.07 | `agent.py` line 720 | ❌ Line shifted | **STALE** | File is 1,265 lines. Video capture resolution change needs re-verification — line 720 may still reference 2560 or may have been changed. Cannot confirm without exact line read. |
| 1.08 | `mira_controller.py` `add_item_from_upload()` | ❌ Wrong file | **STALE** | Function is in `image_processing.py`, not `mira_controller.py`. Bug may still exist — need to verify error surfacing in `image_processing.py`. |
| 1.09 | `mira_controller.py` `add_item_from_upload()` | ❌ Wrong file | **STALE** | Same file issue. Retry logic needs verification in `image_processing.py`. |
| 1.10 | `mira_controller.py` lines 365, 448 | ❌ Wrong file | **DONE** | Both `_extract_taste_signals()` and `_extract_memories()` replaced by unified `_extract_signals_and_memories()` in `taste_context.py`. |
| 1.11 | `frontend/src/hooks/usePostOnboardingBridge.ts` | — | **STALE** | Frontend file — not verified in this analysis. |
| **PHASE 1 TRACK B** | | | | |
| 1.12 | `generation.py` ~line 1831 | ❌ Now `scoring.py:1020` | **STALE** | `score_outfits_batch()` is now in `scoring.py` at line ~1020. Task is valid but line refs wrong. Blocked on Phase 0 data (0.2). |
| 1.13 | `generation.py` | ❌ Now `scoring.py` | **PARTIALLY_DONE** | `_hard_exclude()` exists in `scoring.py:64-113`. Gate checks exist. Need to verify if sporty+formal exclusion and weather mismatches are covered. |
| 1.14 | `generation.py` ~line 3548 | ❌ Now `anchor.py:404` | **STALE** | `determine_anchor()` is in `anchor.py:404-455`. `anchor_fits_occasion()` gate needs verification. |
| 1.15 | `generation.py` 3 locations | ❌ Now `scoring.py:41`, `core.py:1113,1238,1691` | **DONE** | `_adaptive_blend()` exists with tier-based thresholds (0.85/0.75det, 0.70/0.60bal, <0.70/0.45det+0.55llm). Three call sites confirmed. |
| 1.16 | `generation.py` line 66 | ❌ Now `vibes.py:33-93` | **STALE** | `_VIBE_INCOMPATIBLE` exists in `vibes.py:33-93`. Need to count current pairs vs plan's "only 15." If already expanded, DONE. |
| 1.17 | `generation.py` ~line 1831 | ❌ Now `scoring.py:1020` | **STALE** | `score_outfits_batch()` in `scoring.py`. Need to verify if adaptive token budget and 8s timeout added. |
| 1.18 | `generation.py` ~line 1191 | ❌ Now `scoring.py:450-495` | **STALE** | Palette scoring in `scoring.py:450-495`. Need Phase 0 data to validate threshold changes. |
| **PHASE 1 TRACK C** | | | | |
| 1.19 | `response_formatter.py` | ✅ File exists (680 lines) | **PARTIALLY_DONE** | `format_outfit_generation_response()` exists with verbosity model and reasoning-first structure. Need to verify "lead with why" vs current output. |
| 1.20 | Response prompt in `_handle_outfit_generation()` | ❌ Now handler mixin | **STALE** | `_handle_outfit_generation()` is in `generation_handlers.py:29`. Anchor reference logic needs verification. |
| 1.21 | `eura_persona.py` | ✅ Lines 209-215 | **DONE** | 5 conversational outcome variants exist. No longer survey-like "Would you wear this?" |
| 1.22 | `session_state.py` | ✅ Lines 305-306 | **DONE** | `surfaced_observations: set` field exists on `SessionState`. |
| **PHASE 2 TRACK A** | | | | |
| 2.01 | `openai_client.py` | ✅ Lines 35-90 | **DONE** | `CircuitBreaker` class exists. `failure_threshold=3`, `recovery_timeout=30.0`. Global instance at line 92. |
| 2.02 | New test file | ✅ N/A (new file) | **DONE** | `backend/tests/eval/test_intent_classification.py` exists. |
| 2.03 | `intent_classifier.py` | ✅ Lines 24-26 | **DONE** | `INTENT_MODEL = os.getenv("INTENT_MODEL", "gpt-4o-mini")` — mini is default, upgradeable via env var. |
| 2.04 | `mira_controller.py` `_execute_handler()` | ✅ Lines 49-71, 385, 389 | **DONE** | `_HANDLER_TIMEOUTS` dict with 19 handlers. Applied via `asyncio.wait_for()`. |
| 2.05 | `closet_db.py` `get_connection()` | ✅ Lines 31-35, 114-129 | **DONE** | Time-based health check: `_HEALTH_CHECK_IDLE_THRESHOLD = 30.0`. Only `SELECT 1` if idle > 30s. |
| 2.06 | `mira_controller.py` `_handle_fashion_question()` line 4760 | ❌ Now `chat_handlers.py:122` | **STALE** | Function is in `chat_handlers.py:122`. Skip-closet-context heuristic needs verification. |
| 2.07 | `intent_classifier.py` | ✅ Lines 52-197 | **DONE** | `_try_regex_fast_path()` at line 170, `_REGEX_INTENTS` with 13+ intent patterns. Flow-aware flag system. |
| 2.08 | `response_combiner.py` | ✅ File exists (229 lines) | **PARTIALLY_DONE** | `_try_template_combine()` exists. Need to verify coverage of rate+add, analyze+add, generate+schedule templates. |
| 2.09 | `agent.py` `run_with_progress()` line 222 | ✅ Lines 225-236 | **DONE** | `_FILLER_SCHEDULES` dict with generation, rating, addition, complementary, default profiles. |
| 2.10 | `mart.py` lines 249-332 | ❌ Lines shifted | **DONE** | `ThreadPoolExecutor(max_workers=5)` at lines 214-221. Parallel SerpAPI calls confirmed. |
| **PHASE 2 TRACK B** | | | | |
| 2.11 | `generation.py` `infer_outfit_targets()` line 735 | ❌ Now `targets.py:29-107,547` | **DONE** | `FAST_PATH_TARGETS` dict exists with 11 occasions. `try_fast_path_targets()` function exists. Regex pattern matching at lines 111-123. |
| 2.12 | `generation.py`, `mira_controller.py` | ❌ Now `targets.py`, handlers | **STALE** | Cache target inference for session. Need to verify if caching layer exists on `infer_outfit_targets()`. |
| 2.13 | `generation.py` before `score_outfits_batch()` | ❌ Now `scoring.py`, `core.py` | **STALE** | High-confidence skip logic needs verification. `_adaptive_blend()` exists with tiers but the full "skip LLM entirely" condition may not be implemented. Blocked on Phase 0 data. |
| 2.14 | `generation.py` before `score_outfits_batch()` | ❌ Now `core.py` | **STALE** | Candidate reduction pre-filter needs verification. Blocked on Phase 0 data. |
| 2.15 | `generation.py` `infer_outfit_targets()` line 735/828 | ❌ Now `targets.py` | **STALE** | Taste context injection into target inference needs verification. |
| 2.16 | `generation.py` `score_outfit_against_targets()` ~line 1600 | ❌ Now `scoring.py:762` | **STALE** | Inter-item color harmony check needs verification. Feature flags exist (`_ENABLE_COLOR_HARMONY_PENALTY`) suggesting partial implementation. |
| 2.17 | `generation.py` `score_outfit_against_targets()` | ❌ Now `scoring.py` | **STALE** | Taste signals in generation scoring needs verification. |
| 2.18 | `generation.py` `merge_and_score_candidates()` ~line 2869 | ❌ Now `anchor.py:494` | **STALE** | Occasion-scoped outcome feedback needs verification. |
| 2.19 | `outfit_scorecard.py`, `generation.py` | ✅ `outfit_scorecard.py` exists (566 lines) | **STALE** | `OutfitScorecard` class exists with `evaluate()`. Need to verify if it's wired as post-selection audit (async, on final outfit only). `USE_SCORECARD_GENERATION` flag exists in `generation/__init__.py:23`. |
| 2.20 | `generation.py` ~line 4107 | ❌ Now `core.py` | **STALE** | Dress track density normalization needs verification. Blocked on Phase 0 data (dress vs separates win rate). |
| 2.21 | `generation.py` `_get_vibe_embeddings()` line 89 | ❌ Now `vibes.py:101-120` | **STALE** | `_get_vibe_embeddings()` exists. Need to verify if pre-warming at module load or still lazy. |
| **PHASE 2 TRACK C** | | | | |
| 2.23 | `mira_controller.py` `_handle_refine_outfit()`, `_handle_reject_item()` | ❌ Now handler mixins | **STALE** | `_handle_refine_outfit()` in `generation_handlers.py:553`. `_handle_reject_item()` in `selection_handlers.py:94`. Explanation quality needs verification. |
| 2.24 | Response generation prompts | — | **STALE** | Target scores in explanations — need to verify if per-dimension scores surface in response prompts. |
| 2.25 | `mira_controller.py`, response prompts | ❌ Now handler mixins | **STALE** | `surfaced_observations` field exists (1.22 done). But the full taste observation surfacing logic needs verification. Depends on 1.10, 2.17. |
| **PHASE 3** | | | | |
| 3.01 | `agent.py`, `generation.py`, `useLiveKit.ts` | ❌ Files restructured | **VALID** | Post-TestFlight. Design questions remain. |
| 3.02 | `outfit_scorecard.py`, `generation.py`, `openai_client.py` | ❌ gen restructured | **VALID** | Post-TestFlight. |
| 3.03 | New scheduler infrastructure | N/A | **VALID** | Post-TestFlight. |
| 3.04 | Controller architecture | ✅ Controller exists | **VALID** | Post-TestFlight. Mixin decomposition partially addresses this. |
| 3.05 | `openai_client.py` | ✅ File exists (960 lines) | **PARTIALLY_DONE** | Async versions already exist (`analyze_with_vision_async`, etc.). Full migration to `AsyncOpenAI` may not be complete for all callers. |
| 3.06 | Voice pipeline | ✅ `agent.py` exists | **VALID** | Post-TestFlight. |
| 3.07 | `generation.py` scoring | ❌ Now `scoring.py` | **VALID** | Post-TestFlight. Needs fit/length field audit. |
| 3.08 | `generation.py` scoring | ❌ Now `scoring.py` | **VALID** | Post-TestFlight. Needs material field audit. |
| 3.09 | Schema change + extraction | N/A | **VALID** | Post-TestFlight. Migration 023 (`add_rejection_reason.sql`) exists — schema part may be done. |
| 3.10 | `generation.py` retrieval | ❌ Now module | **VALID** | Post-TestFlight. Deprioritized in plan. |

### Summary counts

| State | Count | Tasks |
|-------|-------|-------|
| **DONE** | 23 | 0.1, 0.2, 1.02, 1.03, 1.04, 1.05, 1.06, 1.10, 1.15, 1.21, 1.22, 2.01, 2.02, 2.03, 2.04, 2.05, 2.07, 2.09, 2.10, 2.11 |
| **PARTIALLY_DONE** | 4 | 1.13, 1.19, 2.08, 3.05 |
| **STALE** | 22 | 1.01, 1.07, 1.08, 1.09, 1.11, 1.12, 1.14, 1.16, 1.17, 1.18, 1.20, 2.06, 2.12, 2.13, 2.14, 2.15, 2.16, 2.17, 2.18, 2.19, 2.20, 2.21, 2.23, 2.24, 2.25 |
| **VALID** | 9 | 3.01-3.10 |

**Key insight: ~40% of the 58-task plan is already done.** The plan has not been updated to reflect this. Any execution work should start by marking completed tasks and re-verifying the stale ones.

---

## 2. Assumptions + Open Questions

### [THRESHOLD] — Numeric values needing Phase 0 data

1. **1.15 — Adaptive blend thresholds (0.85, 0.70).** Already implemented with these exact values in `_adaptive_blend()`. But the plan says "needs Phase 0 data to validate." The thresholds shipped without validation — risk of mis-calibrated blend ratios. **Status: Shipped without validation.**

2. **1.18 — Palette scoring thresholds (0.5→0.60, 0.65→0.75).** Plan says Phase 0 data needed. Changes may or may not be implemented — need to verify exact values in `scoring.py:450-495`.

3. **2.13 — LLM skip condition (target_composite >= 0.85 AND gap > 0.15).** Requires Phase 0 composite distribution data to validate. If 85th percentile is rarely hit, the skip never fires. **Blocked on: Phase 0 distribution analysis.**

4. **2.14 — Candidate reduction to 4-5.** Requires Phase 0 per-slot filter rate data to ensure adequate coverage. **Blocked on: Phase 0 filter analysis.**

5. **2.19 — Scorecard audit floor.** The `SCORECARD_AUDIT_FLOOR` value is unset. Requires Phase 0 scorecard score distribution. **Blocked on: Phase 0 distribution.**

6. **2.20 — Dress vs separates win rate.** Plan says "skip if dress win rates are healthy." Requires Phase 0 data. **Blocked on: Phase 0 dress/separates analysis.**

### [DEPENDENCY] — Task dependencies

7. **1.12 depends on 0.2** — Scoring prompt improvement needs quality distribution data. 0.2 is done but the data analysis may not have been performed.

8. **2.12 depends on 2.11** — Cache target inference builds on fast-path targets. 2.11 is done, so 2.12 is unblocked.

9. **2.13 depends on 0.2** — LLM skip needs composite distribution. Data collection done, analysis unclear.

10. **2.15 depends on 1.10** — Taste context in targets needs unified extraction. 1.10 is done, so 2.15 is unblocked.

11. **2.17 depends on 1.10 + 2.15** — Taste signals in scoring needs extraction (done) and target injection (stale).

12. **2.25 depends on 1.10 + 2.17** — Surface taste observations needs extraction (done), scoring integration (stale), and surfacing logic.

### [DESIGN_GAP] — Unresolved design questions

13. **3.01 — Streaming outfit items.** "What does a partial outfit card look like?" No design answer. Placeholder slots? Layer order or score order?

14. **N7 (DJ mode) — Camera shutter UX.** What does the camera toggle look like? Shutter icon that opens/closes? How does the UI change between DJ and camera mode?

15. **N6 (Inspo feed) — Card design.** What does an inspo card look like? Collage vs. individual items? How much Eura commentary per card?

16. **N8 Layer 3 (Dedicated scan) — Interaction pattern.** Eura-initiated speech requires a different VAD/TTS pattern. How does Eura decide when to speak vs. wait for the user to show the next item?

### [COUPLING] — File conflict risks

17. **`scoring.py` is touched by tasks 1.12, 1.13, 1.15, 1.17, 1.18, 2.13, 2.14, 2.16, 2.17.** Nine tasks modify the same 1,216-line file. Merge conflicts are near-certain if any are developed in parallel.

18. **`core.py` is touched by tasks 1.15 (blend calls), 2.12, 2.13, 2.14, 2.19, 2.20.** Six tasks in the same 1,756-line file.

19. **`agent.py` is touched by N0.2 (Cartesia), N1 (FSM), N2 (parallel CV), N7 (DJ mode), N10 (proactive context).** Five N-track tasks modify the same 1,265-line file. Must be strictly sequential.

20. **`intent_classifier.py` is touched by 1.01, N2 Step 1, N4 (research intents), N10 (requires_research flag).** Four tasks across both plans.

21. **`generation_handlers.py` is touched by 1.20, 2.23, and implicitly by 2.15, 2.17, 2.24.** Multiple quality/prompt tasks reference the same handler.

### [ASSUMPTION] — Unverified assumptions

22. **"FashionCLIP text encoder text-to-text doesn't work well."** The plan assumes image embeddings are needed for closet search. FashionCLIP has been updated since this assumption — text-to-text may now be viable for conversational wardrobe queries.

23. **"gpt-4o-mini accuracy within 5% of gpt-4o for intents."** Task 2.03 assumed this needed testing. It shipped as default (mini) — but the eval harness (2.02) exists. Has the accuracy comparison been run?

24. **"Phase 0 data collection is running."** Tasks 0.1 and 0.2 are done (instrumentation shipped), but have the logs been analyzed? Multiple Phase 2 tasks are gated on distribution analysis that may not have happened.

25. **Product library affiliate links will work at scale.** N6 assumes SerpAPI returns working affiliate URLs. SerpAPI shopping results vary — some have affiliates, some don't. No fallback for non-affiliate items.

26. **Cartesia voice cloning quality.** N0.2 assumes a 10-second clip produces a voice that "passes internal review." Voice cloning quality is unpredictable — may need multiple iterations.

### [SCOPE_UNCLEAR] — Vague acceptance criteria

27. **1.12 — "Improve gpt-4o-mini scoring prompt."** "Improve" is not measurable. What's the target? Higher agreement rate with deterministic scoring? Fewer incoherent outfits? Need a metric.

28. **1.16 — "Generate 50+ additional vibe pairs."** How are they validated? Who decides "athletic" and "bohemian" are incompatible? Need a validation method.

29. **2.06 — "Skip closet context on generic fashion questions."** What's "generic"? "What goes with navy" could be generic or closet-specific. Need a clear heuristic definition.

30. **N5 — Coaching prompt quality.** "Eura adapts register to aesthetic fingerprint" — how do you test this? Need eval scenarios.

---

## 3. Dependency Map

### Phase 0 → Phase 1/2 data gates

```
0.1 (Latency timers) — DONE
  └── Unlocks: 2.04 (handler timeouts) — DONE
  └── Unlocks: 2.05 (DB health check) — DONE
  └── Unlocks: 2.09 (filler timing) — DONE

0.2 (Quality distribution logging) — DONE
  └── Data analysis needed (may not be performed yet)
      ├── Unlocks: 1.12 (scoring prompt — needs agreement rate)
      ├── Unlocks: 1.15 (blend ratio — DONE, shipped without validation)
      ├── Unlocks: 1.18 (palette thresholds — needs palette score distribution)
      ├── Unlocks: 2.13 (LLM skip — needs composite distribution)
      ├── Unlocks: 2.14 (reduce candidates — needs filter rate data)
      ├── Unlocks: 2.19 (scorecard floor — needs score distribution)
      └── Unlocks: 2.20 (dress normalization — needs dress win rate)
```

### Phase 1 internal dependencies

```
1.01 (confirmation fix) — STALE
  └── Unlocks: 2.02 (eval harness) — DONE
      └── Unlocks: 2.03 (mini A/B test) — DONE

1.10 (unified extraction) — DONE
  └── Unlocks: 2.15 (taste in targets) — STALE
      └── Unlocks: 2.17 (taste in scoring) — STALE
          └── Unlocks: 2.25 (surface observations) — STALE

1.03 (indexes) — DONE
  └── Unlocks: 1.05 (count query) — DONE
```

### Phase 1/2 parallel tracks (no file overlap)

```
SAFE TO PARALLELIZE (no shared files):
  ├── 1.07 (video resolution — agent.py only)
  ├── 1.08, 1.09 (error handling — image_processing.py only)
  ├── 1.11 (bridge timeout — frontend only)
  ├── 1.16 (vibe pairs — vibes.py only)
  ├── 2.06 (skip closet context — chat_handlers.py only)
  └── 2.21 (pre-warm vibes — vibes.py only)

MUST BE SEQUENTIAL (shared files):
  scoring.py chain: 1.12 → 1.13 → 1.17 → 1.18 → 2.13 → 2.14 → 2.16 → 2.17
  core.py chain: 2.12 → 2.19 → 2.20
  agent.py chain (N-plan): N0.2 → N1 → N2 → N7 → N10
  intent_classifier.py chain: 1.01 → N2 Step 1 → N4 → N10
```

### EURA_CLAUDE_CODE_PLAN (N-tracks) dependencies on master plan

```
N0.1 (Modal) — Independent. No master plan dependencies.
N0.2 (Cartesia) — Independent. Touches agent.py.
N1 (FSM) — Extends session_state.py. 1.22 (surfaced_observations) must be done first — it is.
N2 (Parallel CV) — Needs N1. Touches agent.py, intent_classifier.py.
N3 (Data layer) — Independent. New tables only.
N4 (Research) — Needs N3 for data storage.
N5 (Coaching prompt) — Independent. New file.
N6 (Inspo feed) — Needs N3 for data tables.
N7 (DJ mode) — Needs N1 (FSM). Touches agent.py.
N8 (Passive learning) — Needs N2 (CV pipeline). Evolves auto_capture.py.
N9 (Dual scoring) — Independent but HIGH RISK. Touches scoring.py, core.py.
  ⚠️ CONFLICT: N9 modifies scoring.py, which master plan tasks 1.12-2.17 also touch.
  N9 should complete BEFORE any stale master plan scoring tasks are attempted.
N10 (Research tools) — Needs N4. Touches agent.py, intent_classifier.py.
```

---

## 4. Proposed Sub-Plan Decomposition

### Sub-Plan A: Mark Completed Tasks + Update Plan (Half Day)

**What:** Go through the 23 DONE tasks, verify each, update EURA_MASTER_PLAN.md status markers. Run Phase 0 data analysis if logs exist.

**Tasks:** 0.1 ✓, 0.2 ✓, 1.02 ✓, 1.03 ✓, 1.04 ✓, 1.05 ✓, 1.06 ✓, 1.10 ✓, 1.15 ✓, 1.21 ✓, 1.22 ✓, 2.01 ✓, 2.02 ✓, 2.03 ✓, 2.04 ✓, 2.05 ✓, 2.07 ✓, 2.09 ✓, 2.10 ✓, 2.11 ✓

**Also:** Analyze Phase 0 logs to unblock data-gated tasks (1.12, 1.18, 2.13, 2.14, 2.19, 2.20).

- **Entry condition:** None
- **Exit condition:** Plan updated, data-gated tasks either unblocked or explicitly blocked with "data not yet available"
- **Files it owns:** `EURA_MASTER_PLAN.md` only
- **Risk level:** Low

---

### Sub-Plan B: N0 — Infrastructure Foundation (3-5 Days)

**What:** Modal migration + Cartesia TTS. Cost savings + product identity.

**Tasks (in order):**
1. N0.1 — Modal CV pipeline (new files + env var swap)
2. N0.2 — Cartesia TTS in agent.py (separate commit, voice test)

**Cross-task file conflicts:** N0.2 touches agent.py. No other sub-plan should touch agent.py during this.

- **Entry condition:** Sub-Plan A complete (plan state is clear)
- **Exit condition:** CV routes to Modal, EC2 shut down. Cartesia voice passes review. Fallback to OpenAI works.
- **Files it owns:** `modal_app/cv_pipeline.py` (new), `agent.py` (N0.2 only)
- **Risk level:** Medium (agent.py change)

---

### Sub-Plan C: N9 — Dual Scoring Unification (2-3 Days)

**What:** Unify `score_outfits_batch()` and `OutfitScorecard.evaluate_batch()` into single path.

**Tasks (in order):**
1. Audit both scoring paths (`scoring.py`, `outfit_scorecard.py`)
2. Build eval set (20+ outfit scenarios)
3. Unify into single function with configurable model
4. Validate via eval set + existing tests

**Why this must happen before other scoring work:** 9 master plan tasks touch `scoring.py`. If they execute against a dual-path system, changes only apply to one path. Unify first.

- **Entry condition:** None (independent)
- **Exit condition:** Single scoring code path. All tests pass. No quality regression.
- **Files it owns:** `scoring.py`, `outfit_scorecard.py`, `core.py` (blend call sites), `generation/__init__.py` (feature flag)
- **Risk level:** High (core scoring logic)

---

### Sub-Plan D: N3 + N5 — Data Layer + Coaching Prompt (3-4 Days)

**What:** New database tables + Eura's coaching personality. All new files, no high-risk changes.

**Tasks (in parallel — no file overlap):**
1. N3 — 4 database migrations (conversational_entries, raw_session_logs, distilled_sessions, style_dna)
2. N3 — session_memory.py, distillation_service.py, conversational_entry_service.py
3. N5 — eura_coaching_system.py (coaching prompt)
4. Model router — model_router.py

- **Entry condition:** None (all new files)
- **Exit condition:** Tables created. Services functional. Coaching prompt written and reviewed.
- **Files it owns:** All new files — no existing file modifications
- **Risk level:** Low

---

### Sub-Plan E: N1 + N7 — FSM + DJ Mode (4-5 Days)

**What:** Extend session state with 13-state FSM. Add DJ mode as default session state.

**Tasks (sequential — agent.py dependency):**
1. N1 — fsm_session.py, intent_to_state.py (new files, safe)
2. N1 — agent.py FSM integration + camera_active flag (HIGH RISK, separate commit)
3. N1 — mira_controller.py fsm_state parameter (CRITICAL, surgical)
4. N7 — agent.py DJ mode: text input + subtitles data channel (HIGH RISK, separate commit)
5. N7 — Frontend: DJ mode UI (camera toggle, modality selector)

- **Entry condition:** Sub-Plan B complete (Cartesia in agent.py already merged — avoids conflict)
- **Exit condition:** 13 states implemented. Camera toggle works. DJ mode is default. All three modalities functional.
- **Files it owns:** `fsm_session.py` (new), `agent.py`, `mira_controller.py`, `session_state.py`, frontend files
- **Risk level:** High (agent.py, controller)

---

### Sub-Plan F: N4 + N10 + N2 — Research + Proactive Context + Parallel CV (4-5 Days)

**What:** Weather and celebrity style research. Proactive session context. CV parallel processing.

**Tasks (sequential for agent.py, parallel for new files):**
1. N4 — research_service.py (new file, safe)
2. N10 — agent_tools.py + proactive_context.py (new files, safe)
3. N2 Step 3 — cv_gate.py (new file, safe)
4. N2 Step 1 — intent_classifier.py: requires_4o + requires_research (HIGH RISK, separate commit)
5. N10 — agent.py: proactive context + research dispatch (HIGH RISK, separate commit)
6. N2 Step 2 — agent.py: parallel CV processing (HIGH RISK, separate commit)
7. Generation engine — weather + season parameter (CRITICAL, surgical)

- **Entry condition:** Sub-Plan E complete (FSM in agent.py already merged)
- **Exit condition:** Weather pre-loaded at session start. Celebrity style research works. CV fires in parallel with STT when camera active.
- **Files it owns:** `research_service.py` (new), `agent_tools.py` (new), `proactive_context.py` (new), `cv_gate.py` (new), `intent_classifier.py`, `agent.py`, generation files (surgical)
- **Risk level:** High

---

### Sub-Plan G: N6 + N8 — Inspo Feed + Passive Learning (5-7 Days)

**What:** Product library, inspo feed, and passive wardrobe learning. Medium-sized track.

**Tasks:**
1. N6 — Product library migration + seed script (new files)
2. N6 — inspo_service.py + API routes (new files)
3. N6 — Frontend: inspo tab (swipeable cards, affiliate CTAs)
4. N8 — Absorb auto_capture.py logic into CV gate pipeline
5. N8 — Layer 2: natural mention during WAITING state
6. N8 — Layer 3: dedicated scan mode (test Eura-initiated speech)

- **Entry condition:** Sub-Plans D (data layer) and F (CV pipeline) complete
- **Exit condition:** 500+ products seeded. Feed generates cards. Swipes recorded. Passive learning captures new items.
- **Files it owns:** `product_library` migration (new), `inspo_service.py` (new), `auto_capture.py` (evolves), frontend files
- **Risk level:** Medium

---

### Sub-Plan H: Remaining Master Plan Tasks (Stale, Needs Triage)

**What:** The 22 STALE master plan tasks that haven't been verified. Many may be partially done or superseded by N-track work.

**Before starting:** Each task needs re-verification against the modularized codebase. Line number references must be updated.

**Group 1 — Quick verification + potential completion (1-2 days):**
- 1.01 (confirmation short-circuit — may be fixed by regex rework)
- 1.07 (video resolution — one-line change if still needed)
- 1.08, 1.09 (error handling in image_processing.py)
- 1.16 (vibe pairs expansion — count current pairs)
- 1.17 (adaptive token budget)
- 2.06 (skip closet context)
- 2.21 (pre-warm vibe embeddings)

**Group 2 — Data-gated (blocked until Phase 0 analysis):**
- 1.12 (scoring prompt — needs agreement rate data)
- 1.18 (palette thresholds — needs distribution)
- 2.13 (LLM skip — needs composite distribution)
- 2.14 (reduce candidates — needs filter rates)
- 2.19 (scorecard floor — needs distribution)
- 2.20 (dress normalization — needs win rate)

**Group 3 — Quality + prompt work (after N5 coaching prompt ships):**
- 1.19, 1.20 (response formatting — may be superseded by N5)
- 2.23, 2.24 (refinement explanations)
- 2.25 (surface taste observations)

**Group 4 — Pipeline quality (after N9 scoring unification):**
- 1.13 (hard exclude expansion)
- 1.14 (anchor quality gate)
- 2.12 (cache targets)
- 2.15 (taste in targets)
- 2.16 (color harmony)
- 2.17 (taste in scoring)
- 2.18 (occasion-scoped outcomes)

- **Entry condition:** Sub-Plans A, C, D complete. Phase 0 data analyzed.
- **Exit condition:** All stale tasks either completed, deferred with reason, or marked superseded.
- **Files it owns:** Various — primarily `scoring.py`, `core.py`, handler mixins
- **Risk level:** Medium-High (many tasks in same files)

---

### Sub-Plan I: Phase 3 — Post-TestFlight Backlog

**Design question that must be answered before each task begins:**

| Task | Design Question |
|------|----------------|
| 3.01 Streaming items | What does a partial outfit card look like? Placeholder slots? |
| 3.02 Streaming LLM | How to handle partial JSON parsing errors? |
| 3.03 Pre-generate daily | What occasions to predict? How to handle calendar integration? |
| 3.04 Function calling refactor | How much controller architecture changes? Mixin compatibility? |
| 3.05 AsyncOpenAI migration | Which callers are still sync? What breaks? |
| 3.06 Realtime API | Which intents route to Realtime vs existing pipeline? |
| 3.07 Silhouette modeling | What's the fit/length field coverage in current closets? |
| 3.08 Material coherence | What's the material field coverage in current closets? |
| 3.09 Rejection reason extraction | What's the extraction prompt? What taxonomy? |
| 3.10 Speculative retrieval | What's the hit rate assumption? |

- **Entry condition:** TestFlight feedback collected. Product direction validated.
- **Exit condition:** Per-task acceptance criteria from plan.
- **Risk level:** High (architectural changes)

---

## 5. Clarifying Questions for Marcus

**Q1: Phase 0 data analysis**
Context: Tasks 0.1 and 0.2 shipped (PR #141), but 7 Phase 2 tasks are blocked on analyzing the collected data (composite distributions, agreement rates, filter rates, dress win rates). Has this analysis been run?
Options: (a) Data has been analyzed — share results to unblock tasks. (b) Logging is running but nobody's looked at it — needs a half-day analysis sprint. (c) Logging was added but may not be running in production — needs verification.
Blocking: Sub-Plan H Group 2 (6 tasks).

**Q2: N-plan vs master plan priority**
Context: 22 stale master plan tasks remain (pipeline quality improvements). The N-plan adds 10 new feature tracks (DJ mode, inspo feed, research, etc.). With limited engineering time, which takes priority?
Options: (a) N-plan first — features for TestFlight validation. Master plan tasks deferred. (b) Critical master plan tasks first (scoring, quality) — outfits must be good before features. (c) Interleave — N9 (scoring unification) + critical quality tasks, then N-plan features.
Blocking: All sub-plan ordering.

**Q3: Scoring unification (N9) scope**
Context: Two scoring paths exist: `score_outfits_batch()` (mini, configurable) in `scoring.py` and `OutfitScorecard.evaluate_batch()` (gpt-4o, hardcoded) in `outfit_scorecard.py`. A feature flag `USE_SCORECARD_GENERATION` toggles between them. Which path is currently active in production? Which produces better results?
Options: (a) Scorecard is better — unify around it. (b) Batch scoring is better — deprecate scorecard. (c) Unknown — need eval comparison.
Blocking: Sub-Plan C.

**Q4: Master plan task 1.01 — is the confirmation bug still present?**
Context: The regex fast path was reworked since the plan was written (flow-aware patterns exist). The original bug was that "yes/sure/ok" hit `general_chat` before flow context was checked. Has the regex rework fixed this?
Blocking: Sub-Plan H Group 1.

**Q5: Video capture resolution (task 1.07)**
Context: Plan says 2560×2560 thumbnail, recommends 1280×1280. Line number is stale. Is this still at 2560, or has it been changed?
Blocking: Sub-Plan H Group 1.

**Q6: Inspo feed card design**
Context: N6 requires a swipeable card UI for the frontend. No design spec exists for what a card looks like — collage vs. item grid, Eura commentary placement, affiliate CTA style, "in your closet" badge.
Blocking: Sub-Plan G frontend work.

**Q7: DJ mode default modality**
Context: Three modalities ship (voice-voice, voice-text, text-text). Which is the default for a new user? Does the app remember the user's preference?
Blocking: Sub-Plan E frontend work.

**Q8: Eura voice reference clip**
Context: N0.2 requires a 10-second reference audio clip for Cartesia voice cloning. Who records this? What tone are we targeting? Has any voice exploration been done?
Blocking: Sub-Plan B (N0.2).

**Q9: Product library sourcing beyond SerpAPI**
Context: N6 seeds ~500 products via SerpAPI shopping search. SerpAPI results vary in quality — some have no images, broken links, or no affiliate URLs. Is there a fallback sourcing strategy? Manual curation? Partner API?
Blocking: Sub-Plan G product quality.

**Q10: Auto-capture → passive learning migration risk**
Context: N8 absorbs `auto_capture.py` (598 lines) into the CV gate pipeline. Is auto-capture currently used in production? If users are actively using "Laundry Mode," we need a clean migration path, not a delete-and-rebuild.
Blocking: Sub-Plan G (N8).

---

## 6. Recommended Starting Point

**Start with Sub-Plan A (half day) immediately.** The plan is 40% done and doesn't know it. Mark the 23 completed tasks, update line number references for the modularized codebase, and run the Phase 0 data analysis if logs are available. This costs half a day and clears the fog — every subsequent decision becomes better because you know what's actually left vs. what's already built.

**Then run Sub-Plans B, C, and D in parallel.** These three have zero file overlap:
- **B (Modal + Cartesia)** touches `modal_app/` (new) and `agent.py`
- **C (Scoring unification)** touches `scoring.py`, `outfit_scorecard.py`, `core.py`
- **D (Data layer + Coaching prompt)** touches only new files

This parallelization gets infrastructure savings (Modal), scoring foundation (N9), data tables, and the coaching prompt all done in the same ~5-day window. After that, Sub-Plan E (FSM + DJ mode) becomes the critical path because everything else — research, parallel CV, inspo feed, passive learning — depends on the FSM being in agent.py.

**The key risk is agent.py.** Five N-tracks modify it (N0.2, N1, N2, N7, N10). These MUST be sequential — each one merges and stabilizes before the next starts. The sub-plan ordering enforces this: B → E → F, with each owning agent.py for its duration. Do not attempt to parallelize agent.py changes across sub-plans.

**On the master plan vs N-plan priority question (Q2):** I'd recommend option (c) — interleave. Do N9 (scoring unification) first to fix the foundation, then N-plan features for TestFlight validation. The remaining master plan quality tasks (1.12, 2.13, 2.15-2.18) are improvements to a scoring system that N9 will have just unified — they'll be easier and safer to implement after unification. But they're optimizations, not blockers for TestFlight. Ship the coaching experience (N5 + N7 + N0.2) first, then come back for scoring refinements once you have real user feedback telling you where quality actually falls short.
