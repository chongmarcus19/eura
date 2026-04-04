# Auto-Mode Pipeline Refactor (Laundry/Agentic Mode)

**Date:** March 11, 2026
**Status:** Implemented (pending live testing)
**Goal:** Make auto-mode reliably detect, segment, and capture multiple clothing items from flat-lay scenes (floor, bed), people, and mirrors.

---

## Problem Statement

Current auto-mode picks ONE "best" frame from a 10-frame buffer and segments everything from it. This causes:
1. Missed items — items that look bad in the chosen frame fail validation and are never detected
2. Duplicates — similar items pass dedup threshold or same item gets captured twice with slight variation
3. Wasted compute — segmentation runs on identical frames when nothing in the scene changed
4. Merged masks — multiple items of the same category (e.g., 3 shirts) may return as one mask
5. No "done" signal — user has no idea when Eura has finished scanning

---

## Changes

### Phase 1: Backend Foundation

#### 1A — Instance Splitting (Connected Components)

**File:** `backend/services/computer_vision/clothing_segmentor_fashn.py`

**What:** After FASHN returns one mask per class, run `cv2.connectedComponents` on each class mask to split spatially separated items into individual `SegmentedItem` objects.

**Details:**
- Apply to `FashnSegmentor.segment()` and `SegFormerB2Segmentor.segment()`
- Minimum area threshold: `max(1500, 0.004 * frame_area)` for clothing, `max(500, 0.002 * frame_area)` for accessories/shoes
- If two components' bounding boxes overlap > 20%, merge them back (prevents over-splitting belted dresses, etc.)
- Each component gets its own `SegmentedItem` with the same category but distinct mask and bbox

**Acceptance Criteria:**
- [ ] A flat-lay image with 3 spatially separated shirts returns 3 separate `SegmentedItem` objects, each with category `"top"`
- [ ] A single shirt returns 1 `SegmentedItem` (no false splitting)
- [ ] Two overlapping items of the same category are NOT split (overlap merge works)
- [ ] Noise fragments below minimum area are discarded
- [ ] Existing worn-on-person segmentation still works correctly (regression check)
- [ ] Unit test with flat-lay test images confirms correct item count

---

#### 1B — Per-Item Quality Scoring

**File:** `backend/services/computer_vision/clothing_segmentor_fashn.py`

**What:** New `score_item_quality()` function that scores each extracted item 0.0-1.0.

**Scoring formula:**
- Mask completeness (40%): `mask_area / bbox_area`. Penalize if mask touches frame edges (truncation).
- Crop sharpness (40%): Laplacian variance on the grayscale bbox crop. Normalize using range 10-300 → 0.0-1.0.
- Mask coherence (20%): `1.0 / num_connected_components`. Single component = 1.0, two = 0.5.

**Acceptance Criteria:**
- [ ] Function signature: `score_item_quality(mask: np.ndarray, frame_gray: np.ndarray, bbox: tuple) -> float`
- [ ] Sharp, well-framed shirt scores > 0.7
- [ ] Blurry, truncated shirt scores < 0.4
- [ ] Score range is 0.0-1.0 with no edge-case overflows
- [ ] Score is deterministic (same input → same output)

---

### Phase 2: Agent Pipeline Refactor

#### 2A — Persistent Item Ledger

**File:** `livekit/agent.py`

**What:** Replace `_captured_embeddings` list and `auto_captured_items` list with a single `LedgerItem` dataclass list that persists across scene changes within an auto-mode session.

**LedgerItem fields:**
- `item_id: str` — capture ID
- `category: str` — clothing category
- `embedding: np.ndarray` — FashionCLIP embedding (512-dim, L2-normalized)
- `quality_score: float` — from `score_item_quality()`
- `cutout_b64: str` — base64 JPEG of bbox crop
- `timestamp: float` — `time.monotonic()`

**Lifecycle:**
- Created when auto-mode starts
- Accumulates items across scene changes and camera movements
- Cleared only when auto-mode is toggled off
- Filmstrip reads from ledger

**Acceptance Criteria:**
- [ ] `LedgerItem` dataclass defined with all fields
- [ ] `_item_ledger: list[LedgerItem]` replaces both `_captured_embeddings` and `auto_captured_items`
- [ ] Ledger persists when camera moves to a different scene
- [ ] Ledger clears when auto-mode is toggled off and back on
- [ ] Filmstrip summary reads item count from ledger
- [ ] No regressions in existing auto-capture flow

---

#### 2B — Segment Every Meaningful Cycle

**File:** `livekit/agent.py`

**What:** Stop picking "best of 10 frames." Grab the latest frame, apply quality floor, segment if it passes.

**Changes:**
- Auto-capture loop grabs `video_frame_buffer[-1]` (most recent frame) instead of calling `_select_best_frame()`
- Quality floor: run `_grade_frame()` on latest frame (~25ms). If below `MIN_FRAME_GRADE` (20.0), skip cycle.
- Do NOT delete `_select_best_frame()` — it's still used in the voice conversation path
- Segment every cycle that passes the quality floor

**Acceptance Criteria:**
- [ ] Auto-capture loop no longer calls `_select_best_frame()`
- [ ] Latest frame from buffer is used directly
- [ ] Frames below `MIN_FRAME_GRADE` are rejected (cover lens → no segmentation)
- [ ] Segmentation runs every 3s cycle that passes quality floor
- [ ] `_select_best_frame()` still works for voice conversation path (not deleted)
- [ ] No increase in error rate for normal usage

---

#### 2C — FashionCLIP Frame Embedding Pre-Filter

**File:** `livekit/agent.py`

**What:** Before segmenting, embed the current frame with FashionCLIP and compare to the last segmented frame's embedding. Skip segmentation if scene hasn't changed.

**Thresholds (conservative):**
- Cosine similarity > 0.96 → skip segmentation (scene unchanged)
- Cosine similarity ≤ 0.96 → proceed with segmentation

**State:**
- `_last_segmented_frame_embedding: np.ndarray | None` — updated after each successful segmentation

**Acceptance Criteria:**
- [ ] Frame embedding computed before segmentation (~100ms)
- [ ] Similarity > 0.96 skips segmentation and logs "scene unchanged"
- [ ] Similarity ≤ 0.96 proceeds with segmentation
- [ ] `_last_segmented_frame_embedding` updates after successful segmentation
- [ ] First frame always segments (no previous embedding to compare)
- [ ] Skip rate logged for monitoring (should be > 30% when camera is stationary)
- [ ] Moving an item into/out of frame triggers segmentation on next cycle

---

#### 2D — Replace-If-Better Dedup

**File:** `livekit/agent.py`

**What:** When dedup matches an existing ledger item (cosine ≥ 0.93), compare quality scores. If the new version is meaningfully better, replace it.

**Logic:**
- Match found (cosine ≥ 0.93):
  - If `new_quality - old_quality > 0.1` → replace in ledger, send `auto_capture_replace` to frontend
  - Otherwise → skip (not enough improvement to warrant flicker)
- No match → add to ledger, send `auto_capture_photo` (existing behavior)

**New data channel message:**
```json
{
  "type": "auto_capture_replace",
  "old_item_id": "auto-top-123",
  "capture_id": "auto-top-456",
  "image": "<base64>",
  "category": "top"
}
```

**Acceptance Criteria:**
- [ ] Duplicate item with higher quality (delta > 0.1) replaces old entry in ledger
- [ ] Duplicate item with marginal improvement (delta ≤ 0.1) is skipped
- [ ] `auto_capture_replace` message sent to frontend on replacement
- [ ] Replaced item's embedding and quality score are updated in ledger
- [ ] New items (no match) still added normally
- [ ] No filmstrip flicker from rapid replacements (0.1 delta minimum)

---

#### 2E — Stability Timeout ("Done Capturing" Signal)

**File:** `livekit/agent.py`

**What:** After N consecutive cycles with no new items and no replacements, Eura prompts the user.

**Config:**
- `STABILITY_THRESHOLD = 5` (5 cycles × 3s = 15 seconds)
- Only prompt once per stability period
- Auto-mode continues running (non-blocking)

**Behavior:**
- Each cycle: if 0 new items AND 0 replacements → increment `_idle_cycles`
- Otherwise → reset `_idle_cycles` and `_stability_prompted`
- When `_idle_cycles >= STABILITY_THRESHOLD` and not `_stability_prompted`:
  - Send data channel: `{"type": "auto_capture_stable", "item_count": N}`
  - Eura speaks: "I see N items so far. Want to add them to your closet?"
  - Set `_stability_prompted = True`

**Acceptance Criteria:**
- [ ] After 15 seconds of no new items, Eura speaks the prompt
- [ ] Prompt only fires once (not every cycle after threshold)
- [ ] Counter resets when a new item or replacement occurs
- [ ] Auto-mode does NOT stop — user can keep adding items
- [ ] `auto_capture_stable` data channel message sent with correct item count
- [ ] If user adds new items after prompt, counter resets and can prompt again later

---

### Phase 3: Frontend

#### 3A — Handle New Data Channel Messages

**File:** `frontend/src/hooks/useLiveKit.ts`

**What:** Handle `auto_capture_replace` and `auto_capture_stable` messages from agent.

**Acceptance Criteria:**
- [ ] `auto_capture_replace` finds the old item in filmstrip and swaps its image + ID
- [ ] `auto_capture_stable` sets a `isAutoStable` state with `item_count`
- [ ] No crash if `old_item_id` not found (edge case: race condition)

---

#### 3B — Filmstrip UI Updates

**Files:** `frontend/src/hooks/useAddMode.ts`, `frontend/src/components/PhotoFilmstrip.tsx`

**What:**
- Add `replacePhoto(oldId, newBase64, newId)` method to `useAddMode`
- Remove or raise `MAX_PHOTOS = 10` limit for auto-mode sessions
- Show "Done scanning?" prompt in filmstrip when `isAutoStable` is true

**Acceptance Criteria:**
- [ ] `replacePhoto()` correctly swaps image URI and IDs for matched photo
- [ ] Auto-mode can capture more than 10 items
- [ ] "Done scanning?" prompt appears after stability timeout
- [ ] Tapping "Done" triggers `commitPhotos()` flow
- [ ] Prompt disappears if new items arrive after it was shown

---

## Implementation Order

```
Phase 1 (parallel — no dependencies between 1A and 1B):
  [1A] Instance splitting
  [1B] Quality scoring function

Phase 2 (sequential — 2A is foundation):
  [2A] Persistent item ledger
  [2B] Segment every cycle (depends on 2A)
  [2C] Frame embedding pre-filter (depends on 2B)
  [2D] Replace-if-better dedup (depends on 2A + 1B)
  [2E] Stability timeout (depends on 2A)

Phase 3 (depends on Phase 2):
  [3A] Data channel message handlers
  [3B] Filmstrip UI updates
```

---

## Risks

| Risk | Mitigation |
|------|-----------|
| Instance splitting over-splits (belted dress → 2 items) | Merge components with > 20% bbox overlap |
| Frame embedding adds 100ms with low skip rate | Monitor skip rate. If < 10%, remove pre-filter |
| Replace-if-better causes filmstrip flicker | Minimum quality delta of 0.1 required |
| Validation rejects small split instances | May need to lower `min_absolute_pixels` for split items |
| Stability prompt fires while user is still arranging | Prompt is non-blocking, auto-mode continues |
| FashionCLIP frame embedding gap too narrow (0.01 in testing) | Used as optimization only, not primary gate. Conservative 0.96 threshold |

---

## Test Images

Located in `/home/ubuntu/<founder>/images/`:
- `1993.png` — 3 shirts on floor (white Family, red Nike, dark Purdue), door closed
- `1994.png` — 2 shirts + sweater on door, Purdue removed, door open
- `1995.png` — Same as 1994, slight angle shift, Purdue at edge
- `1997.png` — White shirt removed, red + Purdue remain, close angle
- `1998.png` — Same as 1997, mid angle
- `2001.png` — Same as 1997, far angle

### Embedding Test Results (March 11, 2026)
- Same items, different angle: **0.942 - 0.963** cosine similarity
- Item removed: **0.891 - 0.932** cosine similarity
- Different layout: **0.807 - 0.837** cosine similarity
- Clean separation exists between same-items (min 0.942) and item-changed (max 0.932)
- Gap is narrow (0.01) — justifies conservative threshold of 0.96 for skip-only
