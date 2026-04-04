# Auto Mode Architecture Report

**Date:** 2026-03-17
**Status:** In development — dedup and carousel integration have known issues

---

## Overview

Auto mode allows hands-free clothing item capture during a live session. When toggled on, the agent periodically grabs video frames, applies quality gates and dedup, and sends qualifying frames to the frontend filmstrip. The user reviews captured photos and commits them to their closet, at which point the normal analyze pipeline (FASHN segmentation, FashionCLIP embedding, GPT-4V enrichment) runs.

**Design principle:** No heavy ML processing happens during capture. The agent is a "smart camera" — segmentation and analysis are deferred to add time.

---

## System Diagram

```
┌─────────────────────────────────────────────────────────────────────┐
│  iOS App (React Native)                                             │
│                                                                     │
│  LiveScreen.tsx                                                     │
│    ├── Auto mode toggle button                                      │
│    │     └── calls useLiveKit.toggleAutoMode()                      │
│    │           └── publishes {enabled: true} on topic "auto_mode"   │
│    │                                                                │
│    ├── Bridge effect (useEffect)                                    │
│    │     └── autoCapturedItems → addMode.addPhotoFromBase64()       │
│    │           └── saves base64 to temp file → filmstrip            │
│    │                                                                │
│    └── Commit (user taps "Add to closet")                           │
│          └── useAddMode.commitPhotos()                              │
│                └── analyzeAndAddItems(resizedUri)                   │
│                      └── POST /closet/items/analyze                 │
│                            └── Full pipeline: FASHN + CLIP + GPT-4V │
│                                                                     │
│  useLiveKit.ts                                                      │
│    ├── DataReceived handler                                         │
│    │     ├── auto_capture_photo → setAutoCapturedItems(append)      │
│    │     ├── auto_capture_stable → setIsAutoStable(true)            │
│    │     └── auto_capture_summary → setIsAutoMode(false)            │
│    └── State: autoCapturedItems: AutoCaptureItem[]                  │
│              isAutoMode, isAutoStable, autoStableCount              │
│                                                                     │
│  useAddMode.ts                                                      │
│    ├── addPhotoFromBase64(image, undefined, captureId)              │
│    │     └── Skips grading (captureId present)                      │
│    │     └── No embedding/autoCategory → routes to analyze pipeline │
│    └── commitPhotos()                                               │
│          └── photo.embedding && photo.autoCategory ? directAdd      │
│              : analyzeAndAddItems  ← auto mode items go HERE        │
└─────────────────────────────────────────────────────────────────────┘
                           │                    ▲
                    LiveKit Data Channel        │
                    topic: "auto_mode"          │ auto_capture_photo
                           │                    │ auto_capture_stable
                           ▼                    │ auto_capture_summary
┌─────────────────────────────────────────────────────────────────────┐
│  EC2: LiveKit Agent (agent.py + auto_capture.py)                    │
│                                                                     │
│  agent.py                                                           │
│    ├── process_video()                                              │
│    │     └── Decodes LiveKit video track frames                     │
│    │     └── JPEG encode (2560x2560 max, quality 92)                │
│    │     └── Feeds auto_pipeline.feed_frame(frame_bytes)            │
│    │                                                                │
│    ├── handle_data() → topic "auto_mode"                            │
│    │     └── auto_pipeline.start() or stop()                        │
│    │                                                                │
│    └── AutoCapturePipeline (from auto_capture.py)                   │
│          └── See detailed breakdown below                           │
│                                                                     │
└─────────────────────────────────────────────────────────────────────┘
                                                │
                                                │ POST /closet/items/analyze
                                                ▼
┌─────────────────────────────────────────────────────────────────────┐
│  Railway: FastAPI Backend                                           │
│                                                                     │
│  /closet/items/analyze                                              │
│    1. Person detection + segmentation (FASHN Human Parser)          │
│    2. Clothing item segmentation (FASHN / SegFormer B2 fallback)    │
│    3. FashionCLIP embedding per item                                │
│    4. Duplicate check: check_duplicate_item() (threshold 0.94)      │
│    5. GPT-4V semantic enrichment (color, material, style)           │
│    6. Store in closet_items table                                   │
│    7. Compute compatibility edges                                   │
│                                                                     │
└─────────────────────────────────────────────────────────────────────┘
```

---

## Component Details

### 1. AutoCapturePipeline (`livekit/auto_capture.py`)

**Constructor dependencies** (injected by agent.py):
- `publish_data: async (bytes) -> None` — sends JSON over LiveKit data channel
- `say: async (str) -> None` — speaks via TTS

**Public interface:**
| Method | Description |
|--------|-------------|
| `feed_frame(jpeg_bytes)` | Feed a video frame into the rolling buffer |
| `await start()` | Begin capture loop (resets all state) |
| `stop()` | Cancel capture loop |
| `ledger_count` | Number of photos captured this session |
| `get_session_metrics()` | Return SessionMetrics for instrumentation |

**Capture loop (`_capture_loop`)** — runs every 3 seconds:

```
┌──────────────┐
│ Grab latest   │
│ frame from    │
│ buffer        │
└──────┬───────┘
       │
       ▼
┌──────────────┐     < 50 KB
│ Size gate     ├──────────────→ SKIP (low-res simulcast frame)
│ MIN_FRAME_    │
│ BYTES=50000   │
└──────┬───────┘
       │ ≥ 50 KB
       ▼
┌──────────────┐     < 10.0
│ Quality gate  ├──────────────→ SKIP (blurry or poorly lit)
│ grade_frame() │
│ MIN=10.0      │
└──────┬───────┘
       │ ≥ 10.0
       ▼
┌──────────────┐     Hamming ≤ 12
│ Perceptual    ├──────────────→ SKIP (duplicate frame)
│ hash dedup    │                idle_cycles++
│ 8x8 avg hash │                → stability check
│ threshold=12  │
└──────┬───────┘
       │ unique
       ▼
┌──────────────┐
│ Resize to     │
│ 1024x1024     │
│ JPEG q=85     │
└──────┬───────┘
       │
       ▼
┌──────────────┐     timeout/error
│ Publish via   ├──────────────→ WARN + continue
│ data channel  │
│ timeout=5s    │
└──────┬───────┘
       │ success
       ▼
┌──────────────┐
│ photo_count++ │
│ reset idle    │
│ log success   │
└──────────────┘
```

**Constants:**

| Constant | Value | Purpose |
|----------|-------|---------|
| `CAPTURE_INTERVAL` | 3.0s | Time between capture cycles |
| `POST_CAPTURE_COOLDOWN` | 1.0s | Extra wait after successful capture |
| `MIN_FRAME_BYTES` | 50,000 | Skip frames under ~50KB (low-res) |
| `MIN_FRAME_GRADE` | 10.0 | Minimum blur+lighting score (0-100) |
| `DEDUP_HASH_THRESHOLD` | 8 | Max Hamming distance for duplicate (out of 64 bits) |
| `VIDEO_BUFFER_MAX` | 10 | Rolling frame buffer size |
| `STABILITY_THRESHOLD` | 5 | Idle cycles before prompting user |

**Quality grading (`grade_frame`):**
- Blur score: Laplacian variance of grayscale frame
- Lighting score: brightness proximity to 120 + contrast (std dev)
- Combined: 62.5% blur + 37.5% lighting → 0-100 scale

**Perceptual hash dedup (`is_duplicate_frame`):**
- Center-crop to 60% of frame (removes static background, focuses on held item)
- Resize crop to 8x8 grayscale
- Compute average brightness → 64-bit hash (each bit = pixel above/below average)
- Hamming distance between hashes (XOR + popcount)
- Threshold: ≤ 8 bits different = duplicate

**Messages published to frontend:**

| Type | Fields | When |
|------|--------|------|
| `auto_capture_photo` | `capture_id`, `image` (base64 JPEG) | New frame passes all gates |
| `auto_capture_stable` | `item_count` | 5 consecutive idle cycles |
| `auto_capture_summary` | `total_added`, `items[]` | Loop ends (stop or disconnect) |

**Session lifecycle:**
1. Frontend sends `{enabled: true}` on topic `auto_mode`
2. `agent.py` calls `auto_pipeline.start()` → resets state, starts `_capture_loop` task
3. Loop runs every 3s, publishing qualifying frames
4. Frontend sends `{enabled: false}` or user disconnects
5. `auto_pipeline.stop()` → cancels task → `finally` block sends summary + TTS

---

### 2. Frame Source (`livekit/agent.py` — `process_video()`)

- Subscribes to user's LiveKit video track (camera)
- Decodes each frame: YUV→RGB→PIL Image
- Resizes to max 2560x2560, encodes as JPEG quality 92
- Feeds to `auto_pipeline.feed_frame(frame_bytes)` on every frame (~30fps)
- Also populates `video_frame_buffer` for voice-mode best-frame selection

**Key detail:** The video track starts at low resolution (180x320, ~13KB) due to LiveKit simulcast, then ramps up to full 1080x1920 (~150-300KB) after a few seconds. The `MIN_FRAME_BYTES` gate handles this transition.

---

### 3. Frontend Data Flow

**useLiveKit.ts:**
- `AutoCaptureItem` interface: `{ item_id: string, image: string }` (base64 JPEG)
- `DataReceived` handler parses JSON, dispatches by `data.type`
- State: `autoCapturedItems` (array), `isAutoMode`, `isAutoStable`, `autoStableCount`
- `toggleAutoMode()`: publishes `{enabled}` on topic `auto_mode`, resets items on enable

**LiveScreen.tsx — Bridge effect:**
- Watches `autoCapturedItems` state
- For each new item, calls `addMode.addPhotoFromBase64(item.image, undefined, item.item_id)`
- Tracks bridged IDs in a ref to avoid duplicating

**useAddMode.ts — `addPhotoFromBase64()`:**
- Saves base64 to temp file on disk
- Creates `CapturedPhoto` with `captureId` set (identifies as auto-captured)
- Skips grading (`shouldGrade = false` when `captureId` present)
- Does NOT set `embedding` or `autoCategory` (no metadata passed)

**useAddMode.ts — `commitPhotos()`:**
- Branching gate: `if (photo.embedding && photo.autoCategory)` → direct add (skips segmentation)
- Since auto-captured photos have neither, they route to `analyzeAndAddItems(resizedUri)`
- This calls `POST /closet/items/analyze` — the full FASHN + CLIP + GPT-4V pipeline
- Same path as manual photos

---

### 4. Backend Analyze Pipeline (`/closet/items/analyze`)

Accepts multipart form-data (file URI) or JSON base64. Runs:
1. Person detection + FASHN segmentation
2. Per-item: FashionCLIP embedding, `check_duplicate_item()` (cosine ≥ 0.94)
3. GPT-4V semantic enrichment (color, material, style, display name)
4. Store in `closet_items` table with embedding
5. Compute compatibility edges in background

---

## Known Issues

### 1. Perceptual Hash False Positives — FIXED

**Problem:** The original 8x8 perceptual hash operated on the full frame. Background dominated the hash, causing different items to be rejected as duplicates.

**Fix applied:** Center-crop hash (60% of frame) + lowered threshold from 12 to 8. Validated with synthetic tests: different items against same background produce Hamming distance ~50 (correctly unique), while same item with noise produces distance ~8 (correctly duplicate).

### 2. LiveKit Publisher Connection Timeouts

**Problem:** After the first successful publish, subsequent `publish_data` calls timeout (5s) with empty error messages. The LiveKit error log shows: `connection error: could not establish publisher connection: timeout`.

**Impact:** Only the first captured photo reaches the frontend. All subsequent photos fail silently (logged as warnings, loop continues).

**Possible causes:**
- Data channel congestion from 90-120KB base64 payloads on reliable SCTP
- EC2 network latency to LiveKit Cloud
- LiveKit SDK reconnection issues after data channel stress

**Possible fixes:**
- Reduce payload size further (lower JPEG quality, smaller resize target)
- Use unreliable delivery for photos (tolerate occasional drops)
- Add retry logic with backoff for publish failures
- Investigate LiveKit SDK version and connection health

### 3. Carousel Not Showing Items (Frontend)

**Problem:** Even when the agent successfully publishes a photo, it may not appear in the filmstrip carousel on the frontend.

**Status:** Frontend changes (simplified `AutoCaptureItem` interface, bridge effect, removed replacement/original handlers) have been committed but need to be pulled and rebuilt on the dev machine. The old frontend may have issues with the simplified payload format.

---

## File Map

| File | Role | Lines of interest |
|------|------|-------------------|
| `livekit/auto_capture.py` | Capture loop, quality gates, dedup, publish | Full file (~394 lines) |
| `livekit/agent.py:870-873` | Pipeline instantiation | `AutoCapturePipeline(publish_data, say)` |
| `livekit/agent.py:712-716` | Frame feeding | `auto_pipeline.feed_frame(frame_bytes)` |
| `livekit/agent.py:1111-1125` | Auto mode toggle handler | `auto_pipeline.start()` / `stop()` |
| `frontend/src/hooks/useLiveKit.ts:46-49` | `AutoCaptureItem` interface | `{ item_id, image }` |
| `frontend/src/hooks/useLiveKit.ts:473-493` | DataReceived handlers | `auto_capture_photo`, `stable`, `summary` |
| `frontend/src/hooks/useLiveKit.ts:672-695` | `toggleAutoMode()` | Publishes on topic `auto_mode` |
| `frontend/src/screens/LiveScreen.tsx:129-147` | Bridge effect | `autoCapturedItems → addPhotoFromBase64` |
| `frontend/src/hooks/useAddMode.ts:164-237` | `addPhotoFromBase64()` | Saves to temp file, skips grading |
| `frontend/src/hooks/useAddMode.ts:396-409` | `commitPhotos()` branching | No embedding → `analyzeAndAddItems` |
| `backend/api/routes/closet.py:1316-1395` | `/closet/items/analyze` | Full segmentation pipeline |
| `backend/methods/retrieval.py:319-357` | `check_duplicate_item()` | Closet-level dedup (cosine 0.94) |

---

## Dedup Strategy (Current)

| Layer | Method | When | Threshold |
|-------|--------|------|-----------|
| Frame capture | Center-crop perceptual hash (60% crop → 8x8 avg) | Every cycle | Hamming ≤ 8 / 64 bits |
| Closet add | `check_duplicate_item()` | At analyze time | Cosine ≥ 0.94 |

**Gap:** No within-session item-level dedup. If the user shows the same shirt in two frames with different backgrounds (or different angles), both frames will be captured and both will attempt to add. The analyze pipeline's `check_duplicate_item()` will catch same-item duplicates at add time, but the user will see redundant photos in the filmstrip.

---

## Comparison: Auto Mode vs Manual Capture

| Aspect | Auto Mode | Manual Capture |
|--------|-----------|----------------|
| **Image source** | LiveKit video track frame (agent-side) | Native camera snapshot (`takePictureAsync`) |
| **Resolution** | 1024x1024 max (resized for data channel) | Full device resolution (12-16MP) |
| **Quality** | JPEG 85 | JPEG 85 (`quality: 0.85`) |
| **Grading** | Skipped (agent quality-gates frames) | `gradePhoto()` API call |
| **Segmentation** | Deferred to add time | Deferred to add time |
| **Add pipeline** | `POST /closet/items/analyze` | `POST /closet/items/analyze` |
| **Dedup during capture** | Perceptual hash (problematic) | None (user controls when to snap) |
| **Dedup at add time** | `check_duplicate_item()` cosine 0.94 | `check_duplicate_item()` cosine 0.94 |

---

## Historical Context

The auto-capture pipeline was originally built with full FASHN segmentation + FashionCLIP embedding running during capture (commit `06a0402`). This was intentionally simplified on 2026-03-17 to defer all ML processing to add time, matching the manual photo path. The reasons:

1. **Consistency:** Auto and manual photos go through the same closet pipeline
2. **Simplicity:** No need for the agent to run segmentation, embedding, cutout extraction, item-level dedup, quality scoring, and replacement logic during live capture
3. **Reliability:** Removing FashionCLIP frame embedding eliminated a ~3-4 second CPU-bound operation per cycle that was degrading the LiveKit connection

The tradeoff is that frame-level dedup (perceptual hash) is less effective than item-level dedup (FashionCLIP cosine similarity on segmented items) for preventing redundant captures.
