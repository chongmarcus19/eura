"""
Auto-Capture Pipeline (Laundry Mode)
=====================================
Self-contained module for auto-mode clothing detection, dedup, and ledger management.
Agent.py orchestrates this via AutoCapturePipeline.start() / stop() / properties.

Dependencies injected via constructor — no direct LiveKit or voice agent imports.
"""
import asyncio
import base64
import io
import json
import logging
import os
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Awaitable, Any

import numpy as np
from PIL import Image

logger = logging.getLogger("auto_capture")

# ── Constants ────────────────────────────────────────────────────────────────

# Frame selection & dedup
VIDEO_BUFFER_MAX = 10
DEDUP_HASH_THRESHOLD = 12
FRAME_SKIP_THRESHOLD = 0.96
MIN_FRAME_GRADE = 10.0
MIN_FRAME_BYTES = 50_000

# Capture timing
CAPTURE_INTERVAL = 3.0
POST_CAPTURE_COOLDOWN = 1.0
MAX_CONCURRENT = 2

# Item quality & dedup
SEMANTIC_DEDUP_THRESHOLD = 0.82
QUALITY_REPLACE_DELTA = 0.1
MIN_ITEM_QUALITY = 0.30
MIN_BBOX_AREA_PCT = 0.10

# Stability
STABILITY_THRESHOLD = 5

# Debug output
AUTO_CAPTURE_DEBUG_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'images', 'auto_captures'
)


# ── Data classes ─────────────────────────────────────────────────────────────

@dataclass
class LedgerItem:
    item_id: str
    category: str
    embedding: np.ndarray
    quality_score: float
    cutout_b64: str
    timestamp: float


@dataclass
class CycleMetrics:
    """Metrics for a single capture cycle (for instrumentation)."""
    cycle_id: int
    timestamp: float
    frame_grade: float = 0.0
    items_segmented: int = 0
    items_new: int = 0
    items_replaced: int = 0
    items_duplicate: int = 0
    items_rejected_quality: int = 0
    items_rejected_area: int = 0
    frame_skipped_scene: bool = False
    frame_skipped_quality: bool = False
    frame_skipped_size: bool = False
    cycle_duration_ms: float = 0.0


@dataclass
class SessionMetrics:
    """Aggregate metrics for a full auto-capture session."""
    session_start: float = 0.0
    session_end: float = 0.0
    total_cycles: int = 0
    total_items_captured: int = 0
    total_replacements: int = 0
    total_frames_skipped: int = 0
    cycles: list = field(default_factory=list)  # List[CycleMetrics]


# ── Category-aware dedup thresholds ──────────────────────────────────────────

# Same-category items are more likely to be duplicates at lower cosine similarity
# Cross-category comparisons need higher threshold to avoid false matches
SAME_CATEGORY_DEDUP_THRESHOLD = 0.78
CROSS_CATEGORY_DEDUP_THRESHOLD = 0.88


def _get_dedup_threshold(category_a: str, category_b: str) -> float:
    """Return the cosine similarity threshold for dedup between two categories."""
    if category_a == category_b:
        return SAME_CATEGORY_DEDUP_THRESHOLD
    return CROSS_CATEGORY_DEDUP_THRESHOLD


# ── Pure helper functions ────────────────────────────────────────────────────

def grade_frame(jpeg_bytes: bytes) -> float:
    """Grade a frame using blur + lighting metrics. Returns 0-100."""
    import cv2
    img_array = np.frombuffer(jpeg_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
    if bgr is None:
        return 0.0

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    # Blur score
    laplacian_var = cv2.Laplacian(gray, cv2.CV_64F).var()
    if laplacian_var < 10:
        blur_score = 0.0
    elif laplacian_var < 20:
        blur_score = 20 + (laplacian_var - 10) * 2
    else:
        blur_score = min(100, 40 + (laplacian_var / 300) * 60)

    # Lighting score
    mean_brightness = float(np.mean(gray))
    std_dev = float(np.std(gray))

    if mean_brightness < 15 or mean_brightness > 250:
        brightness_score = 0.0
    else:
        distance = abs(mean_brightness - 120)
        brightness_score = max(0, 100 - (distance / 1.3))

    contrast_score = min(100, (std_dev / 60) * 100) if std_dev >= 10 else 0.0
    lighting_score = brightness_score * 0.7 + contrast_score * 0.3

    combined = blur_score * 0.625 + lighting_score * 0.375
    return max(0, min(100, combined))


def compute_frame_hash(jpeg_bytes: bytes) -> int:
    """Compute a 64-bit average perceptual hash for dedup."""
    try:
        img = Image.open(io.BytesIO(jpeg_bytes)).convert('L').resize((8, 8), Image.Resampling.LANCZOS)
        pixels = np.array(img, dtype=np.float64)
        avg = pixels.mean()
        bits = (pixels.flatten() > avg).astype(np.uint64)
        hash_val = int(0)
        for bit in bits:
            hash_val = (hash_val << 1) | int(bit)
        return hash_val
    except Exception:
        return 0


def is_duplicate_frame(jpeg_bytes: bytes, recent_hashes: deque) -> bool:
    """Check if this frame is perceptually similar to a recently captured one."""
    new_hash = compute_frame_hash(jpeg_bytes)
    if new_hash == 0:
        return False
    for prev_hash in recent_hashes:
        xor = new_hash ^ prev_hash
        dist = bin(xor).count('1')
        if dist <= DEDUP_HASH_THRESHOLD:
            return True
    return False


def save_debug_images(debug_dir: str, cycle_id: int, pil_img, seg_items, item_results, cv2_mod):
    """Save annotated frame + individual crops to disk for debugging."""
    import datetime as _dt
    os.makedirs(debug_dir, exist_ok=True)
    ts = _dt.datetime.now().strftime('%H%M%S')
    prefix = f"{debug_dir}/cycle{cycle_id:04d}_{ts}"

    pil_img.save(f"{prefix}_frame.jpg", quality=90)

    frame_np = np.array(pil_img).copy()
    colors = {
        'new': (0, 200, 0),
        'replaced': (0, 140, 255),
        'skipped': (180, 180, 180),
        'duplicate': (255, 80, 80),
        'rejected_quality': (255, 165, 0),
        'rejected_too_small': (128, 128, 128),
    }
    for i, seg_item in enumerate(seg_items):
        x1, y1, x2, y2 = seg_item.bbox
        result = item_results[i] if i < len(item_results) else {}
        action = result.get('action', 'unknown')
        quality = result.get('quality', 0.0)
        color = colors.get(action, (255, 255, 255))
        cv2_mod.rectangle(frame_np, (x1, y1), (x2, y2), color, 2)
        label = f"{seg_item.category} q={quality:.2f} [{action}]"
        cv2_mod.putText(frame_np, label, (x1, max(y1 - 6, 12)),
                        cv2_mod.FONT_HERSHEY_SIMPLEX, 0.45, color, 1)

    annotated = Image.fromarray(frame_np)
    annotated.save(f"{prefix}_annotated.jpg", quality=90)

    for i, seg_item in enumerate(seg_items):
        x1, y1, x2, y2 = seg_item.bbox
        w, h = x2 - x1, y2 - y1
        pad_x, pad_y = int(w * 0.1), int(h * 0.1)
        x1p = max(0, x1 - pad_x)
        y1p = max(0, y1 - pad_y)
        x2p = min(pil_img.width, x2 + pad_x)
        y2p = min(pil_img.height, y2 + pad_y)
        crop = pil_img.crop((x1p, y1p, x2p, y2p))
        result = item_results[i] if i < len(item_results) else {}
        action = result.get('action', 'unknown')
        crop.save(f"{prefix}_item{i}_{seg_item.category}_{action}.jpg", quality=90)

    manifest = {
        'cycle': cycle_id,
        'timestamp': ts,
        'frame_size': [pil_img.width, pil_img.height],
        'num_segmented': len(seg_items),
        'items': item_results,
    }
    with open(f"{prefix}_manifest.json", 'w') as f:
        json.dump(manifest, f, indent=2, default=str)

    logger.info(f"📷 Debug images saved: {prefix}_*.jpg ({len(seg_items)} items)")


# ── AutoCapturePipeline class ────────────────────────────────────────────────

class AutoCapturePipeline:
    """Self-contained auto-capture pipeline.

    Interface:
        await pipeline.start()   — begin capture loop
        pipeline.stop()          — cancel capture loop
        pipeline.feed_frame(jpeg_bytes)  — feed a video frame

    Constructor dependencies (injected by agent.py):
        publish_data:  async (bytes) -> None  — sends data to frontend
        say:           async (str) -> None    — speaks via TTS
        get_segmentor: () -> (segmentor, fallback) — returns loaded CV models
        get_user_items: async () -> list[dict] — fetches existing closet for cross-session dedup
    """

    def __init__(
        self,
        publish_data: Callable[[bytes], Awaitable[None]],
        say: Callable[[str], Awaitable[None]],
        get_segmentor: Callable[[], tuple],
        get_user_items: Callable[[], Awaitable[list[dict]]],
        warmup_models: Callable[[], Awaitable[None]],
    ):
        self._publish = publish_data
        self._say = say
        self._get_segmentor = get_segmentor
        self._get_user_items = get_user_items
        self._warmup_models = warmup_models

        # State
        self.enabled = False
        self.running = False
        self._task: asyncio.Task | None = None

        # Frame buffer
        self.frame_buffer: deque = deque(maxlen=VIDEO_BUFFER_MAX)

        # Dedup state
        self._recent_frame_hashes: deque = deque(maxlen=20)
        self._captured_embeddings: list = []  # (np.ndarray, str)

        # Item ledger
        self.item_ledger: list[LedgerItem] = []

        # Frame embedding pre-filter
        self._last_frame_embedding: np.ndarray | None = None

        # Stability
        self._idle_cycles = 0
        self._stability_prompted = False

        # Debug
        self._cycle_counter = 0

        # Session metrics
        self._session_metrics = SessionMetrics()

    @property
    def ledger_count(self) -> int:
        return len(self.item_ledger)

    def feed_frame(self, jpeg_bytes: bytes):
        """Feed a video frame into the buffer. Called by agent.py on each camera frame."""
        self.frame_buffer.append((jpeg_bytes, time.monotonic()))

    async def start(self):
        """Start the auto-capture loop."""
        if self._task and not self._task.done():
            if self.enabled:
                return  # Already running
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass

        # Reset state
        self._recent_frame_hashes.clear()
        self._captured_embeddings.clear()
        self.item_ledger.clear()
        self._idle_cycles = 0
        self._stability_prompted = False
        self._last_frame_embedding = None
        self._session_metrics = SessionMetrics(session_start=time.monotonic())

        # Seed with existing closet embeddings for cross-session dedup
        try:
            existing_items = await self._get_user_items()
            seeded = 0
            for item in existing_items:
                emb = item.get('image_embedding')
                if emb is not None:
                    emb_arr = np.array(emb, dtype=np.float32)
                    self._captured_embeddings.append((emb_arr, item.get('category', '')))
                    seeded += 1
            logger.info(f"🌱 Seeded dedup with {seeded} existing closet embeddings")
        except Exception as e:
            logger.warning(f"Failed to seed closet embeddings: {e}")

        # Ensure models are loaded
        await self._warmup_models()

        self.enabled = True
        self._task = asyncio.create_task(self._capture_loop())

    def stop(self):
        """Stop the auto-capture loop."""
        self.enabled = False
        if self._task and not self._task.done():
            self._task.cancel()

    def get_session_metrics(self) -> SessionMetrics:
        """Return metrics for the current/last session."""
        return self._session_metrics

    # ── Internal: capture loop ───────────────────────────────────────────

    async def _capture_loop(self):
        """Main capture cycle. Runs while self.enabled is True."""
        self.running = True
        self._idle_cycles = 0
        self._stability_prompted = False
        self._last_frame_embedding = None
        logger.info("🔄 Auto-capture loop started")

        from services.computer_vision.fashion_clip import generate_image_embedding as _clip_embed

        def _embed_frame(raw: bytes):
            img = Image.open(io.BytesIO(raw)).convert('RGB')
            img.thumbnail((512, 512), Image.Resampling.LANCZOS)
            return _clip_embed(img)

        pending: list[asyncio.Task] = []
        first_attempt = True

        try:
            while self.enabled:
                if first_attempt:
                    first_attempt = False
                    await asyncio.sleep(0.5)
                else:
                    await asyncio.sleep(CAPTURE_INTERVAL)

                if not self.enabled:
                    break

                self._session_metrics.total_cycles += 1
                cycle_start = time.monotonic()
                cycle_metrics = CycleMetrics(
                    cycle_id=self._session_metrics.total_cycles,
                    timestamp=cycle_start,
                )

                # Clean up finished tasks
                pending = [t for t in pending if not t.done()]
                if len(pending) >= MAX_CONCURRENT:
                    logger.info("⏭️ Auto-capture: max concurrent reached, skipping")
                    continue

                # Grab latest frame
                if not self.frame_buffer:
                    continue
                frame_bytes, _ = self.frame_buffer[-1]

                # Skip low-res frames
                if len(frame_bytes) < MIN_FRAME_BYTES:
                    cycle_metrics.frame_skipped_size = True
                    self._session_metrics.total_frames_skipped += 1
                    logger.info(f"⏭️ Frame too small ({len(frame_bytes)//1024} KB)")
                    continue

                # Quality floor
                grade = grade_frame(frame_bytes)
                cycle_metrics.frame_grade = grade
                if grade < MIN_FRAME_GRADE:
                    cycle_metrics.frame_skipped_quality = True
                    self._session_metrics.total_frames_skipped += 1
                    logger.info(f"⏭️ Frame below quality floor ({grade:.1f} < {MIN_FRAME_GRADE})")
                    continue

                # Frame embedding pre-filter
                frame_embedding = await asyncio.to_thread(_embed_frame, frame_bytes)
                if frame_embedding is not None and self._last_frame_embedding is not None:
                    cos_sim = float(np.dot(frame_embedding, self._last_frame_embedding))
                    if cos_sim > FRAME_SKIP_THRESHOLD:
                        cycle_metrics.frame_skipped_scene = True
                        self._session_metrics.total_frames_skipped += 1
                        logger.info(f"⏭️ Scene unchanged (cosine={cos_sim:.3f})")
                        self._idle_cycles += 1
                        if self._idle_cycles >= STABILITY_THRESHOLD and not self._stability_prompted:
                            await self._notify_stability()
                        continue

                # Launch capture task
                task = asyncio.create_task(
                    self._process_frame(frame_bytes, frame_embedding, cycle_metrics)
                )
                pending.append(task)
                await asyncio.sleep(POST_CAPTURE_COOLDOWN)

        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"❌ Auto-capture loop error: {e}")
        finally:
            if pending:
                logger.info(f"⏳ Waiting for {len(pending)} pending tasks...")
                await asyncio.gather(*pending, return_exceptions=True)
            self.running = False
            self._session_metrics.session_end = time.monotonic()

            # Log session metrics
            sm = self._session_metrics
            logger.info(
                f"📊 Session metrics: {sm.total_cycles} cycles, "
                f"{sm.total_items_captured} items, {sm.total_replacements} replacements, "
                f"{sm.total_frames_skipped} frames skipped, "
                f"duration={sm.session_end - sm.session_start:.1f}s"
            )

            # Send summary
            ledger_count = len(self.item_ledger)
            summary = {
                'type': 'auto_capture_summary',
                'total_added': ledger_count,
                'items': [{'capture_id': li.item_id, 'category': li.category} for li in self.item_ledger],
            }
            try:
                await self._publish(json.dumps(summary).encode('utf-8'))
            except Exception:
                pass

            if ledger_count > 0:
                await self._say(
                    f"I captured {ledger_count} {'item' if ledger_count == 1 else 'items'}. "
                    "You can review them on screen and add them to your closet."
                )
            else:
                await self._say(
                    "I didn't catch any items that time. Try holding items up a bit longer next time."
                )

            logger.info("🛑 Auto-capture loop stopped")

    # ── Internal: frame processing ───────────────────────────────────────

    async def _process_frame(
        self,
        frame_bytes: bytes,
        frame_embedding: np.ndarray | None,
        cycle_metrics: CycleMetrics,
    ):
        """Segment frame, detect items, dedup, update ledger, publish to frontend."""
        from services.computer_vision.clothing_segmentor_fashn import segment_with_fallback, score_item_quality
        from services.computer_vision.fashion_clip import generate_image_embedding
        import cv2 as _cv2

        self._cycle_counter += 1
        current_cycle = self._cycle_counter

        try:
            # Step 1: Segment
            def _segment(raw: bytes):
                img = Image.open(io.BytesIO(raw)).convert('RGB')
                img.thumbnail((800, 800), Image.Resampling.LANCZOS)
                segmentor, fallback = self._get_segmentor()
                if segmentor is None:
                    logger.warning("Segmentor not loaded, skipping frame")
                    return None, None, None
                auto_mode_validation = {'truncation_score_threshold': 0.55}
                items, metadata = segment_with_fallback(
                    img, segmentor, fallback, validation_config=auto_mode_validation
                )
                frame_gray = _cv2.cvtColor(np.array(img), _cv2.COLOR_RGB2GRAY)
                return items, img, frame_gray

            seg_items, pil_img, frame_gray = await asyncio.to_thread(_segment, frame_bytes)
            if not seg_items:
                logger.info("⏭️ No clothing items segmented in frame")
                self._idle_cycles += 1
                if self._idle_cycles >= STABILITY_THRESHOLD and not self._stability_prompted:
                    await self._notify_stability()
                return

            if frame_embedding is not None:
                self._last_frame_embedding = frame_embedding

            cycle_metrics.items_segmented = len(seg_items)
            logger.info(f"🔍 Segmented {len(seg_items)} items: {[i.category for i in seg_items]}")
            frame_shape = frame_gray.shape[:2]

            # Step 2: Process each item
            new_items = 0
            replacements = 0
            debug_results = []

            for seg_item in seg_items:
                try:
                    result = await self._process_item(
                        seg_item, pil_img, frame_gray, frame_shape,
                        generate_image_embedding, score_item_quality
                    )
                    debug_results.append(result)

                    if result['action'] == 'new':
                        new_items += 1
                    elif result['action'] == 'replaced':
                        replacements += 1
                    elif result['action'] == 'rejected_quality':
                        cycle_metrics.items_rejected_quality += 1
                    elif result['action'] == 'rejected_too_small':
                        cycle_metrics.items_rejected_area += 1
                    elif result['action'] == 'duplicate':
                        cycle_metrics.items_duplicate += 1

                except Exception as e:
                    debug_results.append({
                        'category': seg_item.category, 'quality': 0.0,
                        'action': 'error', 'error': str(e),
                        'bbox': list(seg_item.bbox), 'cosine': 0.0,
                    })
                    logger.error(f"❌ Failed to process {seg_item.category}: {e}")

            # Update metrics
            cycle_metrics.items_new = new_items
            cycle_metrics.items_replaced = replacements
            cycle_metrics.cycle_duration_ms = (time.monotonic() - cycle_metrics.timestamp) * 1000
            self._session_metrics.total_items_captured += new_items
            self._session_metrics.total_replacements += replacements
            self._session_metrics.cycles.append(cycle_metrics)

            # Save debug images
            try:
                await asyncio.to_thread(
                    save_debug_images, AUTO_CAPTURE_DEBUG_DIR,
                    current_cycle, pil_img, seg_items, debug_results, _cv2
                )
            except Exception as de:
                logger.warning(f"⚠️ Debug image save failed: {de}")

            # Update stability
            if new_items > 0 or replacements > 0:
                self._idle_cycles = 0
                self._stability_prompted = False
                logger.info(f"📸 {new_items} new, {replacements} replaced")
            else:
                self._idle_cycles += 1
                if self._idle_cycles >= STABILITY_THRESHOLD and not self._stability_prompted:
                    await self._notify_stability()

        except Exception as e:
            logger.error(f"❌ Auto-capture frame failed: {e}")

    async def _process_item(
        self, seg_item, pil_img, frame_gray, frame_shape,
        generate_image_embedding, score_item_quality,
    ) -> dict:
        """Process a single segmented item: area gate, embed, quality, dedup, ledger."""

        # Area gate
        x1, y1, x2, y2 = seg_item.bbox
        bbox_area = (x2 - x1) * (y2 - y1)
        frame_area = frame_shape[0] * frame_shape[1]
        if frame_area > 0 and bbox_area / frame_area < MIN_BBOX_AREA_PCT:
            logger.info(
                f"⏭️ Rejecting {seg_item.category} — "
                f"bbox {bbox_area / frame_area * 100:.1f}% < {MIN_BBOX_AREA_PCT * 100:.0f}%"
            )
            return {
                'category': seg_item.category, 'quality': 0.0,
                'action': 'rejected_too_small', 'capture_id': None,
                'bbox': list(seg_item.bbox), 'cosine': 0.0,
            }

        # Crop, embed, score (CPU-bound)
        def _crop_embed_score(item, img, gray, shape):
            x1, y1, x2, y2 = item.bbox
            w, h = x2 - x1, y2 - y1
            pad_x, pad_y = int(w * 0.1), int(h * 0.1)
            x1p = max(0, x1 - pad_x)
            y1p = max(0, y1 - pad_y)
            x2p = min(img.width, x2 + pad_x)
            y2p = min(img.height, y2 + pad_y)
            crop = img.crop((x1p, y1p, x2p, y2p))
            embedding = generate_image_embedding(crop)
            quality = score_item_quality(item.mask, gray, item.bbox, shape)
            preview = crop.copy()
            preview.thumbnail((512, 512), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            preview.save(buf, format='JPEG', quality=80)
            crop_b64 = base64.b64encode(buf.getvalue()).decode('utf-8')
            return embedding, crop_b64, quality

        embedding, cutout_b64, quality = await asyncio.to_thread(
            _crop_embed_score, seg_item, pil_img, frame_gray, frame_shape
        )

        # Quality gate
        if quality < MIN_ITEM_QUALITY:
            logger.info(f"⏭️ Rejecting {seg_item.category} — quality {quality:.2f} < {MIN_ITEM_QUALITY}")
            return {
                'category': seg_item.category, 'quality': quality,
                'action': 'rejected_quality', 'capture_id': None,
                'bbox': list(seg_item.bbox), 'cosine': 0.0,
            }

        # Aspect ratio heuristic
        x1, y1, x2, y2 = seg_item.bbox
        item_w, item_h = x2 - x1, y2 - y1
        if seg_item.category == 'dress' and item_h > 0 and item_w / item_h >= 0.75:
            logger.info(f"🔄 Reclassifying 'dress' → 'top' (aspect ratio {item_w / item_h:.2f})")
            seg_item.category = 'top'

        # Dedup against ledger (category-aware thresholds)
        matched_idx = None
        best_cos_sim = 0.0
        best_cos_any = 0.0
        for idx, ledger_item in enumerate(self.item_ledger):
            cos_sim = float(np.dot(embedding, ledger_item.embedding))
            if cos_sim > best_cos_any:
                best_cos_any = cos_sim
            threshold = _get_dedup_threshold(seg_item.category, ledger_item.category)
            if cos_sim >= threshold and cos_sim > best_cos_sim:
                best_cos_sim = cos_sim
                matched_idx = idx

        # Also check against seeded closet embeddings (cross-session dedup)
        for prev_emb, prev_cat in self._captured_embeddings:
            cos_sim = float(np.dot(embedding, prev_emb))
            if cos_sim > best_cos_any:
                best_cos_any = cos_sim
            threshold = _get_dedup_threshold(seg_item.category, prev_cat)
            if cos_sim >= threshold and cos_sim > best_cos_sim:
                best_cos_sim = cos_sim
                # Mark as duplicate but don't try to replace (it's in closet already)
                if matched_idx is None:
                    matched_idx = -1  # Sentinel: closet duplicate, not ledger

        if matched_idx is not None:
            if matched_idx == -1:
                # Already in closet
                logger.info(
                    f"⏭️ Skipping {seg_item.category} — already in closet "
                    f"(cosine={best_cos_sim:.3f})"
                )
                return {
                    'category': seg_item.category, 'quality': quality,
                    'action': 'duplicate', 'capture_id': None,
                    'bbox': list(seg_item.bbox), 'cosine': best_cos_sim,
                }

            # Existing ledger item — check replace-if-better
            old_item = self.item_ledger[matched_idx]
            if quality - old_item.quality_score > QUALITY_REPLACE_DELTA:
                new_id = f"auto-{seg_item.category}-{int(time.monotonic() * 1000)}"
                old_id = old_item.item_id

                self.item_ledger[matched_idx] = LedgerItem(
                    item_id=new_id, category=seg_item.category,
                    embedding=embedding, quality_score=quality,
                    cutout_b64=cutout_b64, timestamp=time.monotonic(),
                )
                # Update legacy embeddings
                for ei, (prev_emb, prev_cat) in enumerate(self._captured_embeddings):
                    if float(np.dot(embedding, prev_emb)) >= SEMANTIC_DEDUP_THRESHOLD:
                        self._captured_embeddings[ei] = (embedding, seg_item.category)
                        break

                # Notify frontend
                replace_payload = {
                    'type': 'auto_capture_replace',
                    'old_item_id': old_id, 'capture_id': new_id,
                    'image': cutout_b64, 'category': seg_item.category,
                    'embedding': embedding.tolist(), 'quality': float(quality),
                }
                await asyncio.wait_for(
                    self._publish(json.dumps(replace_payload).encode('utf-8')),
                    timeout=5.0
                )
                logger.info(
                    f"🔄 Replaced {seg_item.category} "
                    f"(quality {old_item.quality_score:.2f} → {quality:.2f})"
                )
                return {
                    'category': seg_item.category, 'quality': quality,
                    'action': 'replaced', 'capture_id': new_id,
                    'bbox': list(seg_item.bbox), 'cosine': best_cos_sim,
                }
            else:
                logger.info(
                    f"⏭️ Skipping duplicate {seg_item.category} "
                    f"(cosine={best_cos_sim:.3f}, delta={quality - old_item.quality_score:.2f})"
                )
                return {
                    'category': seg_item.category, 'quality': quality,
                    'action': 'duplicate', 'capture_id': None,
                    'bbox': list(seg_item.bbox), 'cosine': best_cos_sim,
                }

        # New item
        capture_id = f"auto-{seg_item.category}-{int(time.monotonic() * 1000)}"
        self.item_ledger.append(LedgerItem(
            item_id=capture_id, category=seg_item.category,
            embedding=embedding, quality_score=quality,
            cutout_b64=cutout_b64, timestamp=time.monotonic(),
        ))
        self._captured_embeddings.append((embedding, seg_item.category))

        photo_payload = {
            'type': 'auto_capture_photo',
            'capture_id': capture_id, 'image': cutout_b64,
            'category': seg_item.category,
            'embedding': embedding.tolist(), 'quality': float(quality),
        }
        payload_json = json.dumps(photo_payload)
        logger.info(
            f"📤 Sending {seg_item.category} cutout "
            f"({len(payload_json) // 1024} KB, quality={quality:.2f})"
        )
        await asyncio.wait_for(
            self._publish(payload_json.encode('utf-8')),
            timeout=5.0
        )
        logger.info(f"✅ {seg_item.category} added (ledger: {len(self.item_ledger)} items)")
        return {
            'category': seg_item.category, 'quality': quality,
            'action': 'new', 'capture_id': capture_id,
            'bbox': list(seg_item.bbox), 'cosine': 0.0,
            'best_cos_any': round(best_cos_any, 4),
        }

    async def _notify_stability(self):
        """Send stability signal when no new items detected."""
        self._stability_prompted = True
        ledger_count = len(self.item_ledger)
        payload = {
            'type': 'auto_capture_stable',
            'item_count': ledger_count,
        }
        try:
            await self._publish(json.dumps(payload).encode('utf-8'))
        except Exception:
            pass
        if ledger_count > 0:
            await self._say(
                f"I see {ledger_count} {'item' if ledger_count == 1 else 'items'} so far. "
                "Want to add them to your closet?"
            )
        logger.info(f"🔔 Stability timeout: {ledger_count} items")
