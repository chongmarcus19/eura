"""
Auto-Capture Pipeline (Laundry Mode)
=====================================
Self-contained module for auto-mode photo capture.

Architecture (native snap path):
  1. Agent analyses VP8 frames for quality/dedup gating.
  2. When a new scene is STABLE (same item held up for 2+ consecutive cycles)
     and passes quality + dedup checks, publishes a tiny "auto_snap_request"
     JSON message (~70 bytes) to the frontend.
  3. Frontend receives the request and triggers a native AVCapturePhotoOutput
     capture against LiveKit's existing AVCaptureSession — no VP8 artifacts,
     no session disruption, no black screen.
  4. Frontend sends the 12MP photo through the same add pipeline as manual snap.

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

import cv2
import numpy as np
from PIL import Image
from openai import AsyncOpenAI

logger = logging.getLogger("auto_capture")

# ── Constants ────────────────────────────────────────────────────────────────

# Frame selection & dedup
VIDEO_BUFFER_MAX = 10
DEDUP_HASH_THRESHOLD = 18  # hamming distance for "already captured this item"
# VP8 compression noise + hand tremor shifts the 8x8 hash
# by 10-15 bits between frames of the same static scene;
# 10 was too tight, causing same-scene re-captures
DEDUP_EXTENDED_THRESHOLD = 22  # wider window against last captured — covers slight
# repositioning that may still be same item
MIN_FRAME_GRADE = 10.0
MIN_FRAME_BYTES = 20_000  # 180p simulcast ~5-13 KB; 1080p plain scene 30-50 KB

# Scene stability — two separate concerns, kept explicitly distinct:
#   DEDUP (above)     = "have I already captured this item?" (primary gate)
#   STABILITY (below) = "is the scene settled enough to capture?" (secondary gate)
#
# SCENE_STABILITY_THRESHOLD must be TIGHTER than DEDUP_HASH_THRESHOLD.
# If stability threshold >= dedup threshold, a repositioned item can pass dedup
# but also satisfy stability, triggering a duplicate capture.
SCENE_STABILITY_CYCLES = (
    1  # single stable frame ≈ 0.5s hold time (vision gate handles filtering)
)
SCENE_STABILITY_THRESHOLD = (
    12  # frame-to-frame motion check (< DEDUP_HASH_THRESHOLD of 18)
)

# Vision gate — GPT-4o-mini classifies whether the frame contains a clothing item.
# Runs ASYNC after snap request is sent (fire-and-forget, not blocking capture).
# If rejected, agent sends auto_snap_rejected so frontend discards the item.
# 600ms timeout, fail-open: if the call spikes, item stays in carousel.
VISION_GATE_TIMEOUT = 1.5  # seconds — fail-open on timeout
# warm latency: ~550ms standalone, ~800-1200ms under
# agent load; 0.8s was too tight (most calls timed out)
VISION_GATE_CROP_SIZE = 256  # center crop before sending to API
VISION_GATE_MODEL = "gpt-4o-mini"

_openai_client: AsyncOpenAI | None = None


def _get_openai_client() -> AsyncOpenAI:
    """Lazy singleton — avoids import-time API key requirement."""
    global _openai_client
    if _openai_client is None:
        _openai_client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    return _openai_client


def _center_crop_256(jpeg_bytes: bytes) -> bytes:
    """Center-crop frame to 256×256 JPEG for vision gate. Small payload = low latency."""
    img = Image.open(io.BytesIO(jpeg_bytes))
    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    img = img.crop((left, top, left + side, top + side))
    img = img.resize(
        (VISION_GATE_CROP_SIZE, VISION_GATE_CROP_SIZE), Image.Resampling.LANCZOS
    )
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=70)
    return buf.getvalue()


async def classify_frame(jpeg_bytes: bytes) -> bool:
    """Ask GPT-4o-mini: 'Is someone holding a clothing item, shoe, or accessory?'

    Returns True (is clothing) or False (not clothing).
    Fail-open: returns True on timeout, API error, or unparseable response.
    """
    try:
        crop = await asyncio.to_thread(_center_crop_256, jpeg_bytes)
        b64 = base64.b64encode(crop).decode("utf-8")

        client = _get_openai_client()
        resp = await asyncio.wait_for(
            client.chat.completions.create(
                model=VISION_GATE_MODEL,
                max_tokens=1,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": (
                                    "Is someone holding or displaying a clothing item, shoe, bag, "
                                    "or fashion accessory in this image? Reply with only 'yes' or 'no'."
                                ),
                            },
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/jpeg;base64,{b64}",
                                    "detail": "low",
                                },
                            },
                        ],
                    }
                ],
            ),
            timeout=VISION_GATE_TIMEOUT,
        )
        answer = resp.choices[0].message.content.strip().lower()
        is_clothing = answer.startswith("y")
        logger.info(
            f"👁️ Vision gate: '{answer}' → {'PASS' if is_clothing else 'REJECT'}"
        )
        return is_clothing
    except asyncio.TimeoutError:
        logger.info(f"👁️ Vision gate: timeout ({VISION_GATE_TIMEOUT}s) — fail-open")
        return True
    except Exception as e:
        logger.warning(f"👁️ Vision gate error: {type(e).__name__}: {e} — fail-open")
        return True


# Capture timing
CAPTURE_INTERVAL = 0.5  # check every 0.5s — vision gate handles false positives
POST_CAPTURE_COOLDOWN = 0.5  # short cooldown — no camera restart needed

# Stability (idle detection)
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
    frame_skipped_stability: bool = False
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
    """Compute a 64-bit average perceptual hash on center-cropped frame.

    Center-crops to 60% of the frame before hashing so the clothing item
    (typically held center-frame) dominates over the static background.
    """
    try:
        img = Image.open(io.BytesIO(jpeg_bytes)).convert("L")
        # Center-crop: keep 60% of frame to focus on the item, not background
        w, h = img.size
        margin_x, margin_y = int(w * 0.2), int(h * 0.2)
        img = img.crop((margin_x, margin_y, w - margin_x, h - margin_y))
        img = img.resize((8, 8), Image.Resampling.LANCZOS)
        pixels = np.array(img, dtype=np.float64)
        avg = pixels.mean()
        bits = (pixels.flatten() > avg).astype(np.uint64)
        hash_val = int(0)
        for bit in bits:
            hash_val = (hash_val << 1) | int(bit)
        return hash_val
    except Exception:
        return 0


def _hamming_distance(h1: int, h2: int) -> int:
    """Hamming distance between two 64-bit hashes."""
    return bin(h1 ^ h2).count("1")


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
        publish_reliable: async (bytes) -> None — reliable delivery (snap requests + control)
        say:              async (str) -> None   — speaks via TTS
    """

    def __init__(
        self,
        publish_reliable: Callable[[bytes], Awaitable[None]],
        say: Callable[[str], Awaitable[None]],
    ):
        self._publish_reliable = publish_reliable
        self._say = say

        # State
        self.enabled = False
        self.running = False
        self._task: asyncio.Task | None = None

        # Frame buffer
        self.frame_buffer: deque = deque(maxlen=VIDEO_BUFFER_MAX)

        # Dedup state — hashes of already-captured frames
        self._recent_frame_hashes: deque = deque(maxlen=20)
        # Last captured hash — used for extended dedup window to suppress
        # slight repositioning of the same item (dist 11-15).
        self._last_captured_hash: int | None = None

        # Scene stability — anchor-based: each new frame is compared against the
        # FIRST frame of the current stability window, not the immediately preceding
        # frame. This prevents hand tremor from resetting the counter by shifting
        # the comparison target each cycle. The anchor only updates when a frame
        # falls outside SCENE_STABILITY_THRESHOLD (genuinely new scene).
        self._stability_anchor_hash: int | None = None
        self._stability_anchor_count: int = 0

        # Photo count
        self._photo_count = 0
        self._capture_ids: list[str] = []

        # Idle detection (stability prompt)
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
        self._last_captured_hash = None
        self._stability_anchor_hash = None
        self._stability_anchor_count = 0
        self._photo_count = 0
        self._capture_ids.clear()
        self._idle_cycles = 0
        self._stability_prompted = False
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
        logger.info("🔄 Auto-capture loop started")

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
                    logger.info(f"⏭️ Frame too small ({len(frame_bytes) // 1024} KB)")
                    continue

                # Quality floor
                grade = grade_frame(frame_bytes)
                cycle_metrics.frame_grade = grade
                if grade < MIN_FRAME_GRADE:
                    cycle_metrics.frame_skipped_quality = True
                    self._session_metrics.total_frames_skipped += 1
                    logger.info(
                        f"⏭️ Frame below quality floor ({grade:.1f} < {MIN_FRAME_GRADE})"
                    )
                    continue

                # ── Gate 1: Dedup (primary) ────────────────────────────
                # "Have I already captured this item?"
                # Two thresholds:
                #   Standard (10): catches obvious re-captures of the same item.
                #   Extended (15): catches the same item slightly repositioned after
                #                  capture — prevents the stability loop from
                #                  re-triggering on dist 11-15 from last capture.
                new_hash = compute_frame_hash(frame_bytes)
                if new_hash == 0:
                    logger.info("⏭️ Hash computation failed — skipping frame")
                    continue

                min_dist = min(
                    (_hamming_distance(new_hash, h) for h in self._recent_frame_hashes),
                    default=64,
                )
                if min_dist <= DEDUP_HASH_THRESHOLD:
                    cycle_metrics.frame_skipped_scene = True
                    self._session_metrics.total_frames_skipped += 1
                    logger.info(
                        f"⏭️ Duplicate (standard, dist={min_dist}≤{DEDUP_HASH_THRESHOLD})"
                    )
                    self._idle_cycles += 1
                    if (
                        self._idle_cycles >= STABILITY_THRESHOLD
                        and not self._stability_prompted
                    ):
                        await self._notify_stability()
                    continue

                # Extended dedup: slightly repositioned same item since last capture.
                if self._last_captured_hash is not None:
                    ext_dist = _hamming_distance(new_hash, self._last_captured_hash)
                    if ext_dist <= DEDUP_EXTENDED_THRESHOLD:
                        cycle_metrics.frame_skipped_scene = True
                        self._session_metrics.total_frames_skipped += 1
                        logger.info(
                            f"⏭️ Duplicate (extended, dist={ext_dist}≤{DEDUP_EXTENDED_THRESHOLD})"
                        )
                        self._idle_cycles += 1
                        if (
                            self._idle_cycles >= STABILITY_THRESHOLD
                            and not self._stability_prompted
                        ):
                            await self._notify_stability()
                        continue

                # ── Gate 2: Stability (secondary) ─────────────────────
                # "Is the scene settled enough to capture?"
                # SCENE_STABILITY_THRESHOLD (8) is intentionally TIGHTER than DEDUP_HASH_THRESHOLD (10).
                # If stability threshold ≥ dedup threshold, a repositioned item (dist 11-12)
                # can pass dedup, then slowly re-accumulate stability for a duplicate capture.
                #
                # Anchor semantics: each frame is compared against the FIRST frame of the
                # current stability window (_stability_anchor_hash), not the preceding frame.
                # The anchor only advances when a frame falls outside SCENE_STABILITY_THRESHOLD.
                # This prevents hand tremor from resetting the counter by shifting the
                # comparison target each cycle. For CYCLES=2 the difference is minimal, but
                # the design is correct for any future increase to CYCLES.
                #
                logger.info(
                    f"📊 Frame metrics: grade={grade:.1f}, dist_from_recent={min_dist}, "
                    f"size={len(frame_bytes) // 1024}KB"
                )

                if self._stability_anchor_hash is not None:
                    dist_to_anchor = _hamming_distance(
                        new_hash, self._stability_anchor_hash
                    )
                    if dist_to_anchor <= SCENE_STABILITY_THRESHOLD:
                        # Still within the same stability window — compare against the anchor,
                        # not this frame, so hand tremor doesn't shift the reference point.
                        self._stability_anchor_count += 1
                    else:
                        # Too far from the anchor — new scene. Start a fresh window.
                        logger.info(
                            f"↩️  New scene (dist_to_anchor={dist_to_anchor}>{SCENE_STABILITY_THRESHOLD}), "
                            f"stability window reset"
                        )
                        self._stability_anchor_hash = new_hash
                        self._stability_anchor_count = 1
                else:
                    self._stability_anchor_hash = new_hash
                    self._stability_anchor_count = 1

                if self._stability_anchor_count < SCENE_STABILITY_CYCLES:
                    cycle_metrics.frame_skipped_stability = True
                    self._session_metrics.total_frames_skipped += 1
                    logger.info(
                        f"⏭️ Unstable ({self._stability_anchor_count}/{SCENE_STABILITY_CYCLES}) "
                        f"— hold item steady"
                    )
                    continue

                logger.info(
                    f"✅ Stable new scene "
                    f"(hold={self._stability_anchor_count} cycles, dist_from_recent={min_dist}, "
                    f"{len(frame_bytes) // 1024} KB, grade={grade:.1f})"
                )

                # Reset stability window before publish attempt: if publish fails we don't
                # want the same item re-accumulating stability on the next cycle.
                # Dedup state is intentionally NOT updated yet — only update after publish
                # succeeds so a timeout/failure doesn't permanently blacklist this item.
                self._stability_anchor_hash = None
                self._stability_anchor_count = 0

                # ── Send snap request ─────────────────────────────────
                capture_id = f"auto-{int(time.monotonic() * 1000)}"
                snap_request = {
                    "type": "auto_snap_request",
                    "capture_id": capture_id,
                }
                logger.info(
                    f"📤 Sending snap request (grade={grade:.1f}, {len(frame_bytes) // 1024} KB VP8 frame)"
                )
                try:
                    await asyncio.wait_for(
                        self._publish_reliable(
                            json.dumps(snap_request).encode("utf-8")
                        ),
                        timeout=2.0,
                    )
                except asyncio.TimeoutError:
                    logger.warning(
                        "⚠️ Failed to send snap request: timeout (2s) — dedup not updated, item retryable"
                    )
                    continue
                except Exception as pub_err:
                    logger.warning(
                        f"⚠️ Failed to send snap request: {type(pub_err).__name__}: {pub_err} — dedup not updated, item retryable"
                    )
                    continue

                # Publish confirmed — now mark as captured so future cycles skip this item.
                self._recent_frame_hashes.append(new_hash)
                self._last_captured_hash = new_hash

                self._photo_count += 1
                self._capture_ids.append(capture_id)
                cycle_metrics.frame_captured = True
                self._session_metrics.total_photos_captured += 1

                # Reset idle counter on new capture
                self._idle_cycles = 0
                self._stability_prompted = False

                logger.info(
                    f"📤 Snap request sent (total: {self._photo_count}), vision gate running async"
                )

                # Fire-and-forget: vision gate runs in parallel with the native capture
                # on the frontend. Sends auto_snap_confirmed or auto_snap_rejected.
                asyncio.create_task(self._run_vision_gate(capture_id, frame_bytes))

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
                "type": "auto_capture_summary",
                "total_added": self._photo_count,
                "items": [{"capture_id": cid} for cid in self._capture_ids],
            }
            try:
                await self._publish_reliable(json.dumps(summary).encode("utf-8"))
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
            "type": "auto_capture_stable",
            "item_count": self._photo_count,
        }
        try:
            await self._publish_reliable(json.dumps(payload).encode("utf-8"))
        except Exception:
            pass
        if self._photo_count > 0:
            await self._say(
                f"I see {self._photo_count} {'photo' if self._photo_count == 1 else 'photos'} so far. "
                "Want to add them to your closet?"
            )
        logger.info(f"🔔 Stability timeout: {self._photo_count} photos")

    async def _run_vision_gate(self, capture_id: str, frame_bytes: bytes):
        """Run GPT-4o-mini vision check async. Sends confirmed/rejected to frontend."""
        try:
            is_clothing = await classify_frame(frame_bytes)
            msg_type = "auto_snap_confirmed" if is_clothing else "auto_snap_rejected"
            payload = json.dumps({"type": msg_type, "capture_id": capture_id}).encode(
                "utf-8"
            )
            await asyncio.wait_for(self._publish_reliable(payload), timeout=2.0)
            logger.info(
                f"{'✅' if is_clothing else '❌'} Vision gate → {msg_type} for {capture_id}"
            )
        except Exception as e:
            # Fail-open: if we can't send the result, frontend TTL will auto-confirm
            logger.warning(
                f"⚠️ Vision gate publish failed for {capture_id}: {e} — frontend TTL will confirm"
            )
