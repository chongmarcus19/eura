"""
Auto-Capture Pipeline (Laundry Mode)
=====================================
Self-contained module for auto-mode photo capture.
Captures quality frames and sends them to the frontend for review.
Segmentation and embedding happen later when user adds items to closet.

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
from typing import Callable, Awaitable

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

# Stability
STABILITY_THRESHOLD = 5


# ── Data classes ─────────────────────────────────────────────────────────────

@dataclass
class CycleMetrics:
    """Metrics for a single capture cycle (for instrumentation)."""
    cycle_id: int
    timestamp: float
    frame_grade: float = 0.0
    frame_skipped_scene: bool = False
    frame_skipped_quality: bool = False
    frame_skipped_size: bool = False
    frame_captured: bool = False
    cycle_duration_ms: float = 0.0


@dataclass
class SessionMetrics:
    """Aggregate metrics for a full auto-capture session."""
    session_start: float = 0.0
    session_end: float = 0.0
    total_cycles: int = 0
    total_photos_captured: int = 0
    total_frames_skipped: int = 0
    cycles: list = field(default_factory=list)  # List[CycleMetrics]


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


# ── AutoCapturePipeline class ────────────────────────────────────────────────

class AutoCapturePipeline:
    """Self-contained auto-capture pipeline.

    Captures quality frames and sends raw photos to the frontend.
    No segmentation or embedding — that happens when user adds to closet.

    Interface:
        await pipeline.start()   — begin capture loop
        pipeline.stop()          — cancel capture loop
        pipeline.feed_frame(jpeg_bytes)  — feed a video frame

    Constructor dependencies (injected by agent.py):
        publish_data:  async (bytes) -> None  — sends data to frontend
        say:           async (str) -> None    — speaks via TTS
    """

    def __init__(
        self,
        publish_data: Callable[[bytes], Awaitable[None]],
        say: Callable[[str], Awaitable[None]],
    ):
        self._publish = publish_data
        self._say = say

        # State
        self.enabled = False
        self.running = False
        self._task: asyncio.Task | None = None

        # Frame buffer
        self.frame_buffer: deque = deque(maxlen=VIDEO_BUFFER_MAX)

        # Dedup state
        self._recent_frame_hashes: deque = deque(maxlen=20)

        # Photo count (replaces item ledger)
        self._photo_count = 0
        self._capture_ids: list[str] = []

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
        return self._photo_count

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
        self._photo_count = 0
        self._capture_ids.clear()
        self._idle_cycles = 0
        self._stability_prompted = False
        self._last_frame_embedding = None
        self._session_metrics = SessionMetrics(session_start=time.monotonic())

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

                # Frame embedding pre-filter (skip if scene unchanged)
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

                # Perceptual hash dedup
                if is_duplicate_frame(frame_bytes, self._recent_frame_hashes):
                    cycle_metrics.frame_skipped_scene = True
                    self._session_metrics.total_frames_skipped += 1
                    logger.info("⏭️ Duplicate frame (perceptual hash)")
                    self._idle_cycles += 1
                    if self._idle_cycles >= STABILITY_THRESHOLD and not self._stability_prompted:
                        await self._notify_stability()
                    continue

                # Frame passed all gates — capture it
                if frame_embedding is not None:
                    self._last_frame_embedding = frame_embedding

                # Track hash for future dedup
                frame_hash = compute_frame_hash(frame_bytes)
                if frame_hash != 0:
                    self._recent_frame_hashes.append(frame_hash)

                # Resize frame for data channel (keep full res in buffer for later)
                def _resize_for_send(raw: bytes) -> bytes:
                    img = Image.open(io.BytesIO(raw)).convert('RGB')
                    img.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    img.save(buf, format='JPEG', quality=85)
                    return buf.getvalue()

                send_bytes = await asyncio.to_thread(_resize_for_send, frame_bytes)

                # Send frame to frontend
                capture_id = f"auto-{int(time.monotonic() * 1000)}"
                frame_b64 = base64.b64encode(send_bytes).decode('utf-8')

                photo_payload = {
                    'type': 'auto_capture_photo',
                    'capture_id': capture_id,
                    'image': frame_b64,
                }
                payload_json = json.dumps(photo_payload)
                logger.info(
                    f"📤 Sending auto-capture frame "
                    f"({len(payload_json) // 1024} KB, grade={grade:.1f})"
                )
                await asyncio.wait_for(
                    self._publish(payload_json.encode('utf-8')),
                    timeout=5.0
                )

                self._photo_count += 1
                self._capture_ids.append(capture_id)
                cycle_metrics.frame_captured = True
                self._session_metrics.total_photos_captured += 1

                # Reset stability counter on new capture
                self._idle_cycles = 0
                self._stability_prompted = False

                logger.info(f"✅ Photo captured (total: {self._photo_count})")

                await asyncio.sleep(POST_CAPTURE_COOLDOWN)

        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"❌ Auto-capture loop error: {e}")
        finally:
            self.running = False
            self._session_metrics.session_end = time.monotonic()

            # Log session metrics
            sm = self._session_metrics
            logger.info(
                f"📊 Session metrics: {sm.total_cycles} cycles, "
                f"{sm.total_photos_captured} photos captured, "
                f"{sm.total_frames_skipped} frames skipped, "
                f"duration={sm.session_end - sm.session_start:.1f}s"
            )

            # Send summary
            summary = {
                'type': 'auto_capture_summary',
                'total_added': self._photo_count,
                'items': [{'capture_id': cid} for cid in self._capture_ids],
            }
            try:
                await self._publish(json.dumps(summary).encode('utf-8'))
            except Exception:
                pass

            if self._photo_count > 0:
                await self._say(
                    f"I captured {self._photo_count} {'photo' if self._photo_count == 1 else 'photos'}. "
                    "You can review them on screen and add them to your closet."
                )
            else:
                await self._say(
                    "I didn't catch any items that time. Try holding items up a bit longer next time."
                )

            logger.info("🛑 Auto-capture loop stopped")

    async def _notify_stability(self):
        """Send stability signal when no new photos captured."""
        self._stability_prompted = True
        payload = {
            'type': 'auto_capture_stable',
            'item_count': self._photo_count,
        }
        try:
            await self._publish(json.dumps(payload).encode('utf-8'))
        except Exception:
            pass
        if self._photo_count > 0:
            await self._say(
                f"I see {self._photo_count} {'photo' if self._photo_count == 1 else 'photos'} so far. "
                "Want to add them to your closet?"
            )
        logger.info(f"🔔 Stability timeout: {self._photo_count} photos")
