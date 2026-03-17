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
import io
import json
import logging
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
DEDUP_HASH_THRESHOLD = 10           # hamming distance for "already captured this item"
DEDUP_EXTENDED_THRESHOLD = 15       # wider window against last captured — covers slight
                                    # repositioning (dist 11-15) that may still be same item
MIN_FRAME_GRADE = 10.0
MIN_FRAME_BYTES = 20_000            # 180p simulcast ~5-13 KB; 1080p plain scene 30-50 KB

# Scene stability — two separate concerns, kept explicitly distinct:
#   DEDUP (above)     = "have I already captured this item?" (primary gate)
#   STABILITY (below) = "is the scene settled enough to capture?" (secondary gate)
#
# SCENE_STABILITY_THRESHOLD must be TIGHTER than DEDUP_HASH_THRESHOLD.
# If stability threshold > dedup threshold, a slightly-moved item (dist 11-12)
# can pass dedup but pass stability too, triggering a duplicate capture.
SCENE_STABILITY_CYCLES = 2          # consecutive similar frames ≈ 3s hold time
SCENE_STABILITY_THRESHOLD = 8       # tight frame-to-frame motion check (< DEDUP_HASH_THRESHOLD)

# Clothing-likelihood gating (cheap CV heuristic, not a classifier).
# Only the UPPER bound is enforced: screens/monitors have very high center
# Laplacian variance (text, icons → lots of fine edges). Clothing sits in the
# moderate range. The lower bound (blank walls) is intentionally NOT enforced:
# grade_frame's brightness check already filters near-black frames, and dark/knit
# fabrics can have surprisingly low Laplacian. Logging is always-on below so
# thresholds can be tuned empirically before hardening.
LAPLACIAN_SCREEN_THRESHOLD = 400    # > 400 → likely a screen — reset stability
                                    # NEEDS EMPIRICAL VALIDATION: log values during
                                    # laundry-mode sessions before finalising this bound.
                                    # TODO(item-detection): replace with GPT-4o-mini gate.

# Capture timing
CAPTURE_INTERVAL = 1.5              # check every 1.5s so user can scan quickly
POST_CAPTURE_COOLDOWN = 1.5         # short cooldown — no camera restart needed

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
    """Compute a 64-bit average perceptual hash on center-cropped frame.

    Center-crops to 60% of the frame before hashing so the clothing item
    (typically held center-frame) dominates over the static background.
    """
    try:
        img = Image.open(io.BytesIO(jpeg_bytes)).convert('L')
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
    return bin(h1 ^ h2).count('1')


def center_laplacian_var(jpeg_bytes: bytes) -> float:
    """Return the Laplacian variance of the center 50% crop of the frame.

    Used as a cheap clothing-likelihood proxy:
      < 20   → blank/smooth surface (wall, floor, ceiling)
      20-400 → moderate detail — fabric texture, leather, clothing
      > 400  → very high detail — screens, printed text, busy backgrounds

    Only the center crop is analysed (the region where users hold items).
    Runs on a 160×120 downsample for speed.
    """
    import cv2
    arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        return 100.0  # default: proceed
    bgr = cv2.resize(bgr, (160, 120))
    h, w = bgr.shape[:2]
    # Center 50% crop
    center = bgr[h // 4 : 3 * h // 4, w // 4 : 3 * w // 4]
    gray = cv2.cvtColor(center, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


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
                    default=64
                )
                if min_dist <= DEDUP_HASH_THRESHOLD:
                    cycle_metrics.frame_skipped_scene = True
                    self._session_metrics.total_frames_skipped += 1
                    logger.info(f"⏭️ Duplicate (standard, dist={min_dist}≤{DEDUP_HASH_THRESHOLD})")
                    self._idle_cycles += 1
                    if self._idle_cycles >= STABILITY_THRESHOLD and not self._stability_prompted:
                        await self._notify_stability()
                    continue

                # Extended dedup: slightly repositioned same item since last capture.
                if self._last_captured_hash is not None:
                    ext_dist = _hamming_distance(new_hash, self._last_captured_hash)
                    if ext_dist <= DEDUP_EXTENDED_THRESHOLD:
                        cycle_metrics.frame_skipped_scene = True
                        self._session_metrics.total_frames_skipped += 1
                        logger.info(f"⏭️ Duplicate (extended, dist={ext_dist}≤{DEDUP_EXTENDED_THRESHOLD})")
                        self._idle_cycles += 1
                        continue

                # ── Gate 2: Stability (secondary) ─────────────────────
                # "Is the scene settled enough to capture?"
                # STABILITY_THRESHOLD (8) is intentionally TIGHTER than DEDUP_HASH_THRESHOLD (10).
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
                # Clothing-likelihood pre-filter: check center Laplacian before accumulating.
                # Only the UPPER bound is enforced (screens). Lower bound is omitted —
                # dark/knit fabrics can score < 20 and blank walls are already filtered by
                # grade_frame's brightness check. Log the value every cycle for tuning.
                clap_var = center_laplacian_var(frame_bytes)
                logger.info(
                    f"📊 Frame metrics: grade={grade:.1f}, laplacian={clap_var:.0f}, "
                    f"dist_from_recent={min_dist} "
                    f"(tune LAPLACIAN_SCREEN_THRESHOLD={LAPLACIAN_SCREEN_THRESHOLD})"
                )
                if clap_var > LAPLACIAN_SCREEN_THRESHOLD:
                    self._stability_anchor_hash = None
                    self._stability_anchor_count = 0
                    logger.info(
                        f"⏭️ Laplacian={clap_var:.0f}>{LAPLACIAN_SCREEN_THRESHOLD} "
                        f"— likely screen/monitor, stability reset"
                    )
                    continue

                if self._stability_anchor_hash is not None:
                    dist_to_anchor = _hamming_distance(new_hash, self._stability_anchor_hash)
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
                    f"laplacian={clap_var:.0f}, {len(frame_bytes)//1024} KB, grade={grade:.1f})"
                )

                # Both gates passed — track hash for future dedup, reset stability window
                self._recent_frame_hashes.append(new_hash)
                self._last_captured_hash = new_hash
                self._stability_anchor_hash = None
                self._stability_anchor_count = 0

                # ── Send snap request ─────────────────────────────────
                capture_id = f"auto-{int(time.monotonic() * 1000)}"
                snap_request = {
                    'type': 'auto_snap_request',
                    'capture_id': capture_id,
                }
                logger.info(f"📤 Sending snap request (grade={grade:.1f}, {len(frame_bytes)//1024} KB VP8 frame)")
                try:
                    await asyncio.wait_for(
                        self._publish_reliable(json.dumps(snap_request).encode('utf-8')),
                        timeout=2.0
                    )
                except asyncio.TimeoutError:
                    logger.warning("⚠️ Failed to send snap request: timeout (2s)")
                    continue
                except Exception as pub_err:
                    logger.warning(f"⚠️ Failed to send snap request: {type(pub_err).__name__}: {pub_err}")
                    continue

                self._photo_count += 1
                self._capture_ids.append(capture_id)
                cycle_metrics.frame_captured = True
                self._session_metrics.total_photos_captured += 1

                # Reset idle counter on new capture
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
                await self._publish_reliable(json.dumps(summary).encode('utf-8'))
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
            await self._publish_reliable(json.dumps(payload).encode('utf-8'))
        except Exception:
            pass
        if self._photo_count > 0:
            await self._say(
                f"I see {self._photo_count} {'photo' if self._photo_count == 1 else 'photos'} so far. "
                "Want to add them to your closet?"
            )
        logger.info(f"🔔 Stability timeout: {self._photo_count} photos")
