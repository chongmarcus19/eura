#!/usr/bin/env python3
"""
MIRA Voice Agent with Deepgram STT and OpenAI TTS
Based on working text-only agent
"""

import os
import sys
import asyncio
import logging
import signal
import time
import warnings
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv
import base64
import json
from datetime import datetime
import io
import numpy as np
from PIL import Image

# Suppress warnings
warnings.filterwarnings("ignore")
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["ORT_LOGGING_LEVEL"] = "3"

# Add backend to path
backend_path = Path(__file__).parent.parent / "backend"
sys.path.insert(0, str(backend_path))

from livekit import rtc
from livekit.agents import (
    AutoSubscribe,
    JobContext,
    WorkerOptions,
    JobExecutorType,
    cli,
    vad as agents_vad,  # Import VAD types from agents
)
from livekit.plugins import deepgram, openai, silero

from controller import MiraController

# Load environment variables
load_dotenv()

# Initialize Sentry (before logging so errors during setup are captured)
import sentry_sdk
_sentry_dsn = os.getenv("SENTRY_DSN", "")
if _sentry_dsn:
    sentry_sdk.init(
        dsn=_sentry_dsn,
        environment=os.getenv("SENTRY_ENVIRONMENT", "production"),
        traces_sample_rate=0.2,
    )

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    force=True
)
logger = logging.getLogger(__name__)

# Reduce noise from libraries but keep important agent logs
logging.getLogger('livekit.agents').setLevel(logging.ERROR)
logging.getLogger('livekit').setLevel(logging.ERROR)
logging.getLogger('httpx').setLevel(logging.ERROR)
logging.getLogger('httpcore').setLevel(logging.ERROR)
logging.getLogger('controller.mira_controller').setLevel(logging.INFO)
logging.getLogger('services').setLevel(logging.INFO)
logging.getLogger('openai').setLevel(logging.CRITICAL)
logging.getLogger('asyncio').setLevel(logging.CRITICAL)


async def entrypoint(ctx: JobContext):
    """Voice + Camera agent entrypoint with STT, TTS, and image processing"""
    print(f"\n{'='*70}", flush=True)
    print(f"🚀 VOICE AGENT STARTING FOR ROOM: {ctx.room.name}", flush=True)
    print(f"{'='*70}\n", flush=True)
    logger.info(f"🚀 Voice agent starting for room: {ctx.room.name}")
    
    # Connect to the room (subscribe to both audio and video)
    await ctx.connect(auto_subscribe=AutoSubscribe.SUBSCRIBE_ALL)
    
    # Wait for the first participant
    print("⏳ Waiting for participant...", flush=True)
    participant = await ctx.wait_for_participant()
    print(f"👤 PARTICIPANT JOINED: {participant.identity}", flush=True)
    logger.info(f"👤 Participant joined: {participant.identity}")
    
    # Extract user_id from participant identity (format: "user-{uuid}")
    try:
        if participant.identity.startswith("user-"):
            user_id = participant.identity.split("user-", 1)[1]
            print(f"✓ Extracted user_id: {user_id}", flush=True)
            logger.info(f"✓ Extracted user_id from participant: {user_id}")
        else:
            logger.error(
                f"Unexpected participant identity format: {participant.identity}. "
                "Cannot determine user — disconnecting."
            )
            print(f"❌ Cannot extract user_id from identity: {participant.identity}", flush=True)
            await ctx.room.disconnect()
            return
    except Exception as e:
        logger.error(f"Failed to extract user_id: {e}. Cannot determine user — disconnecting.")
        print(f"❌ Error extracting user_id: {e}", flush=True)
        await ctx.room.disconnect()
        return
    
    startup_t0 = asyncio.get_event_loop().time()

    # Initialize voice engines
    # Use nova-2 for better accuracy with streaming
    stt = deepgram.STT(
        model="nova-2",
        language="en-US",
        punctuate=True,
        smart_format=True,
        interim_results=False,  # Only get final results
    )
    tts = openai.TTS(voice="nova")

    async def warmup_stt_connection():
        """Pre-establish Deepgram connection so first transcription is faster."""
        logger.info("🔥 Warming up Deepgram STT connection...")
        try:
            warmup_samples = np.zeros(4800, dtype=np.int16)  # 100ms of silence at 48kHz
            warmup_frame = rtc.AudioFrame(
                data=warmup_samples.tobytes(),
                sample_rate=48000,  # Must match audio source
                num_channels=1,
                samples_per_channel=4800
            )
            await stt.recognize(buffer=[warmup_frame])
            logger.info("✅ Deepgram STT warmed up")
        except Exception as e:
            logger.warning(f"⚠️ STT warmup failed (will work on first real request): {e}")

    # Start heavy startup work in parallel to minimize first-audio latency.
    print(f"🔧 Initializing MiraController for user: {user_id}...", flush=True)
    mira_controller_task = asyncio.create_task(
        asyncio.to_thread(MiraController, user_id=user_id, modality="voice")
    )
    vad_task = asyncio.create_task(asyncio.to_thread(
        silero.VAD.load,
        min_speech_duration=0.1,      # Catch very short words (100ms)
        min_silence_duration=0.8,     # Wait 800ms of silence - allows for stutters/pauses
        prefix_padding_duration=0.4,  # 400ms padding to catch soft sentence starts
        activation_threshold=0.4,     # Balanced - catches soft speech but not background noise
    ))
    stt_warmup_task = asyncio.create_task(warmup_stt_connection())
    
    # Create audio source for TTS output (must match OpenAI TTS: 24kHz mono)
    audio_source = rtc.AudioSource(24000, 1)  # 24kHz mono
    audio_track = rtc.LocalAudioTrack.create_audio_track("mira-voice", audio_source)
    await ctx.room.local_participant.publish_track(audio_track)
    logger.info("🔊 Audio track published")
    
    # Test data channel immediately
    try:
        test_message = json.dumps({"type": "test", "message": "Hello from agent!"})
        await ctx.room.local_participant.publish_data(
            test_message.encode('utf-8'),
            reliable=True,
            topic="mira_data"
        )
        logger.info("📤 Test message sent to verify data channel")
    except Exception as e:
        logger.error(f"❌ Test message failed: {e}")
    
    # Track if agent is speaking
    is_speaking = False
    last_speech_end_time = 0  # Cooldown after TTS
    TTS_COOLDOWN_SECONDS = 0.8  # Wait 800ms after TTS before processing speech
    _state_lock = asyncio.Lock()  # Guards is_speaking, is_collecting, is_processing

    # Store latest camera frame
    latest_frame = None

    # ── Auto-capture (Laundry Mode) state ──────────────────────────────
    auto_mode_enabled = False          # Toggled by frontend via data channel
    auto_capture_running = False       # True while the auto-capture loop is active
    # Rolling buffer of recent video frames for best-frame selection.
    # Each entry: (jpeg_bytes, timestamp)
    VIDEO_BUFFER_MAX = 10              # Keep last ~10 seconds (1 fps capture)
    video_frame_buffer: deque = deque(maxlen=10)
    auto_captured_items: list = []     # Items added during this auto-capture session (legacy, kept for summary payloads)
    _auto_capture_task: asyncio.Task | None = None
    # Perceptual hashes of recently captured frames for dedup
    _recent_frame_hashes: deque = deque(maxlen=20)
    DEDUP_HASH_THRESHOLD = 12  # Max Hamming distance to consider frames "same item"
    # Semantic dedup: FashionCLIP embeddings of items already captured in this session
    _captured_embeddings: list = []  # List of (np.ndarray, str) — (embedding, category)
    SEMANTIC_DEDUP_THRESHOLD = 0.82  # Cosine sim above this = duplicate (lowered from 0.93 — bbox crops vary significantly across angles/distances; same-item range is 0.70-0.87 in testing)
    _fashionclip_model = None  # Lazy-loaded FashionCLIP model
    _cv_warmup_in_progress = False  # Guard against concurrent warmup calls

    # ── Persistent Item Ledger (Phase 2A) ────────────────────────────
    # Source of truth for captured items. Survives scene changes within a session.
    # Cleared only when auto-mode is toggled off.
    @dataclass
    class LedgerItem:
        item_id: str              # capture_id (e.g., "auto-top-1234567890")
        category: str             # "top", "pants", "shoes", etc.
        embedding: np.ndarray     # FashionCLIP embedding (512-dim, L2-normalized)
        quality_score: float      # from score_item_quality (0.0-1.0)
        cutout_b64: str           # base64 JPEG of bbox crop
        timestamp: float          # time.monotonic()

    _item_ledger: list = []  # List[LedgerItem]

    # ── Frame embedding pre-filter (Phase 2C) ────────────────────────
    _last_segmented_frame_embedding: np.ndarray | None = None
    FRAME_SKIP_THRESHOLD = 0.96  # Cosine sim above this = scene unchanged, skip segmentation

    # ── Stability timeout (Phase 2E) ─────────────────────────────────
    _idle_cycles = 0
    STABILITY_THRESHOLD = 5  # 5 cycles × 3s = 15 seconds of no new items
    MIN_ITEM_QUALITY = 0.30  # Low floor — replace-if-better handles convergence to best crop
    MIN_BBOX_AREA_PCT = 0.10  # Reject items whose bbox is < 10% of frame area (peripheral fragments)
    _stability_prompted = False

    # Minimum grade score (0-100) to consider a frame usable for auto-capture.
    # Uses the same blur + lighting metrics as the photo grading service.
    # Lowered from 20 to 10: WebRTC video frames score 12-17 even under good
    # conditions due to compression artifacts.  The per-item quality gate
    # (MIN_ITEM_QUALITY) is the real filter — this just blocks truly unusable frames.
    MIN_FRAME_GRADE = 10.0

    def _grade_frame(jpeg_bytes: bytes) -> float:
        """Grade a single frame using the photo grading service's blur + lighting metrics.
        Returns a combined score 0-100 (same scale as PhotoGrader)."""
        import cv2
        img_array = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        bgr = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
        if bgr is None:
            return 0.0

        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

        # Blur score (from services/photo_grading/metrics/blur.py)
        laplacian_var = cv2.Laplacian(gray, cv2.CV_64F).var()
        if laplacian_var < 10:
            blur_score = 0.0
        elif laplacian_var < 20:
            blur_score = 20 + (laplacian_var - 10) * 2  # 20-40
        else:
            blur_score = min(100, 40 + (laplacian_var / 300) * 60)

        # Lighting score (from services/photo_grading/metrics/lighting.py)
        mean_brightness = float(np.mean(gray))
        std_dev = float(np.std(gray))

        if mean_brightness < 15 or mean_brightness > 250:
            brightness_score = 0.0
        else:
            distance = abs(mean_brightness - 120)  # optimal = 120
            brightness_score = max(0, 100 - (distance / 1.3))

        contrast_score = min(100, (std_dev / 60) * 100) if std_dev >= 10 else 0.0
        lighting_score = brightness_score * 0.7 + contrast_score * 0.3

        # Combined score using same weights as GradingConfig (blur 50%, lighting 30%, skip resolution 20%)
        # Renormalize to blur 62.5%, lighting 37.5% since we skip resolution
        combined = blur_score * 0.625 + lighting_score * 0.375
        return max(0, min(100, combined))

    def _select_best_frame_sync() -> bytes | None:
        """Pick the highest-quality frame from the video buffer using PhotoGrader metrics.
        Returns JPEG bytes of the best frame, or None if all frames fail quality gate.
        NOTE: This is CPU-bound. Call via asyncio.to_thread()."""
        if not video_frame_buffer:
            return latest_frame  # Fallback to single latest frame

        now = time.monotonic()
        MAX_FRAME_AGE = 2.0  # Reject frames older than 2s — they're stale

        # Snapshot the buffer to avoid mutation during iteration
        frames = list(video_frame_buffer)
        best_frame = None
        best_score = -1.0
        fresh_count = 0

        for jpeg_bytes, ts in frames:
            if now - ts > MAX_FRAME_AGE:
                continue  # Skip stale frames
            fresh_count += 1
            try:
                score = _grade_frame(jpeg_bytes)
                if score > best_score:
                    best_score = score
                    best_frame = jpeg_bytes
            except Exception:
                continue

        if fresh_count == 0:
            logger.info("⏭️ No fresh frames in buffer (all older than 2s), waiting...")
            return None

        # Reject if best frame doesn't pass the quality gate
        if best_score < MIN_FRAME_GRADE:
            logger.info(f"⏭️ Best frame too low quality (grade={best_score:.1f}/100, min={MIN_FRAME_GRADE}), waiting...")
            return None

        logger.info(f"📷 Selected best frame (grade={best_score:.1f}/100)")
        return best_frame

    async def _select_best_frame() -> bytes | None:
        """Async wrapper — runs frame scoring off the event loop."""
        if not video_frame_buffer:
            return latest_frame
        return await asyncio.to_thread(_select_best_frame_sync)

    def _compute_frame_hash(jpeg_bytes: bytes) -> int:
        """Compute a 64-bit average perceptual hash for dedup.
        Fast (~1ms) and good enough to detect the same item held still."""
        try:
            img = Image.open(io.BytesIO(jpeg_bytes)).convert('L').resize((8, 8), Image.Resampling.LANCZOS)
            pixels = np.array(img, dtype=np.float64)
            avg = pixels.mean()
            # Each bit: 1 if pixel > average, 0 otherwise
            bits = (pixels.flatten() > avg).astype(np.uint64)
            hash_val = int(0)
            for bit in bits:
                hash_val = (hash_val << 1) | int(bit)
            return hash_val
        except Exception:
            return 0  # 0 = won't match anything meaningful

    def _is_duplicate_frame(jpeg_bytes: bytes) -> bool:
        """Check if this frame is perceptually similar to a recently captured one."""
        new_hash = _compute_frame_hash(jpeg_bytes)
        if new_hash == 0:
            return False  # Couldn't hash, let it through
        for prev_hash in _recent_frame_hashes:
            # Hamming distance: count differing bits
            xor = new_hash ^ prev_hash
            dist = bin(xor).count('1')
            if dist <= DEDUP_HASH_THRESHOLD:
                return True
        return False

    async def say(text: str):
        """Speak text using TTS"""
        nonlocal is_speaking, last_speech_end_time
        async with _state_lock:
            is_speaking = True
        logger.info(f"🤖 MIRA: {text}")
        
        try:
            first_frame = True
            async for output in tts.synthesize(text):
                frame = output.frame
                # On first frame, log the format for debugging
                if first_frame:
                    logger.info(f"🔊 TTS frame format: {frame.sample_rate}Hz, {frame.num_channels}ch")
                    first_frame = False
                await audio_source.capture_frame(frame)
        except Exception as e:
            logger.error(f"❌ TTS error: {e}")
        finally:
            async with _state_lock:
                is_speaking = False
                last_speech_end_time = asyncio.get_event_loop().time()
    
    async def run_with_progress(coro, intent="default"):
        """
        Run a coroutine with three-tier latency-masking progress messages.
        Tier 1: fires at 400ms (grace period).
        Tier 2: fires ~5.4s (4s wait + 1s guard).
        Tier 3: fires ~10.4s (4s wait + 1s guard).
        Each tier has a 1s guard before speaking to prevent the jarring
        "starts then immediately cuts off" artifact.
        """
        from controller.eura_persona import get_progress_message

        done = asyncio.Event()
        result_box = {}

        async def _run():
            try:
                result_box["value"] = await coro
            except Exception as e:
                result_box["error"] = e
            finally:
                done.set()

        async def _progress():
            # Tier 1: Grace period (400ms) — let fast operations skip filler
            await asyncio.sleep(0.4)

            if not done.is_set():
                msg = get_progress_message(intent, extended=False)
                await say(msg)

            # Tier 2: wait 3s after tier 1 completes (say() blocks, so tier 1
            # speech duration is already accounted for). Shorter than 4s to ensure
            # tier 2 finishes speaking (~2s) before the ~8s result arrives.
            try:
                await asyncio.wait_for(done.wait(), timeout=3.0)
                return
            except asyncio.TimeoutError:
                pass

            # 1s guard: if result arrives within 1s, skip tier 2 filler
            # (prevents jarring "starts speaking then immediately cuts off")
            if not done.is_set():
                try:
                    await asyncio.wait_for(done.wait(), timeout=1.0)
                    return
                except asyncio.TimeoutError:
                    pass

            if not done.is_set():
                msg2 = get_progress_message(intent, extended="mid")
                await say(msg2)

            # Tier 3: wait 3s after tier 2 completes
            try:
                await asyncio.wait_for(done.wait(), timeout=3.0)
                return
            except asyncio.TimeoutError:
                pass

            # Same 1s guard before tier 3
            if not done.is_set():
                try:
                    await asyncio.wait_for(done.wait(), timeout=1.0)
                    return
                except asyncio.TimeoutError:
                    pass

            if not done.is_set():
                msg3 = get_progress_message(intent, extended=True)
                await say(msg3)

            await done.wait()

        await asyncio.gather(
            asyncio.create_task(_run()),
            asyncio.create_task(_progress()),
        )

        if "error" in result_box:
            raise result_box["error"]
        return result_box["value"]

    # Send greeting
    from controller.eura_persona import get_voice_greeting
    await say(get_voice_greeting())

    # Ensure processing components are fully ready before consuming user media.
    mira_controller, vad, _ = await asyncio.gather(
        mira_controller_task,
        vad_task,
        stt_warmup_task,
    )
    print("✅ MiraController initialized", flush=True)
    logger.info(f"✅ MiraController initialized for user: {user_id}")
    logger.info(f"🎙️ Voice engines initialized in {asyncio.get_event_loop().time() - startup_t0:.2f}s")
    
    # Define audio processing function BEFORE it's used
    async def process_audio(track: rtc.RemoteAudioTrack):
        """Process audio with VAD and batch STT (fresh recognize() per utterance)"""
        logger.info("🎧 Starting audio processing pipeline")
        
        audio_stream = rtc.AudioStream(track)
        vad_stream = vad.stream()
        
        # Track speech state
        speech_frames = []
        is_collecting = False
        is_processing = False  # Lock to prevent concurrent request processing
        # Buffer recent frames to capture speech that started just before VAD detected it
        BUFFER_SIZE = 75  # ~750ms of frames at 100fps - generous buffer for sentence starts
        frame_buffer = deque(maxlen=BUFFER_SIZE)
        
        # Create tasks for audio feeding and VAD processing
        async def feed_audio():
            """Feed audio frames to VAD"""
            nonlocal frame_buffer, speech_frames
            try:
                async for event in audio_stream:
                    vad_stream.push_frame(event.frame)
                    
                    # Always keep a rolling buffer of recent frames
                    frame_buffer.append(event.frame)
                    
                    # Collect frames during speech
                    if is_collecting:
                        speech_frames.append(event.frame)
            except Exception as e:
                logger.error(f"❌ Audio feed error: {e}")
                import traceback
                traceback.print_exc()
            finally:
                await vad_stream.aclose()
        
        async def process_vad_events():
            """Process VAD events from the stream"""
            nonlocal is_collecting, frame_buffer, speech_frames, is_processing
            
            try:
                async for event in vad_stream:
                    if event.type == agents_vad.VADEventType.START_OF_SPEECH:
                        logger.info("🗣️ Speech started")
                        async with _state_lock:
                            is_collecting = True
                        # Prepend buffered frames to capture speech onset
                        speech_frames.clear()
                        speech_frames.extend(frame_buffer.copy())
                        logger.info(f"   📦 Pre-buffered {len(frame_buffer)} frames")
                    
                    elif event.type == agents_vad.VADEventType.END_OF_SPEECH:
                        logger.info("🛑 Speech ended")

                        # Atomically check and update state flags
                        async with _state_lock:
                            if not is_collecting:
                                continue
                            is_collecting = False

                            if is_processing:
                                logger.info("⏭️ Skipping - already processing previous request")
                                speech_frames.clear()
                                continue

                            if is_speaking:
                                logger.info("⏭️ Skipping - agent is speaking")
                                speech_frames.clear()
                                continue

                        # Skip if we're still in cooldown period after TTS
                        current_time = asyncio.get_event_loop().time()
                        if current_time - last_speech_end_time < TTS_COOLDOWN_SECONDS:
                            logger.info(f"⏭️ Skipping - TTS cooldown ({TTS_COOLDOWN_SECONDS - (current_time - last_speech_end_time):.1f}s remaining)")
                            speech_frames.clear()
                            continue

                        # Skip if no frames collected
                        if not speech_frames:
                            logger.info("⚠️ No speech frames collected")
                            continue

                        # Skip if speech duration is too short (likely noise)
                        total_duration = sum(f.duration for f in speech_frames)
                        if total_duration < 0.4:  # Less than 400ms
                            logger.info(f"⏭️ Skipping - speech too short ({total_duration:.2f}s)")
                            speech_frames.clear()
                            continue

                        # Mark as processing to prevent concurrent requests
                        async with _state_lock:
                            is_processing = True
                        
                        # Make a copy of frames for processing
                        frames_to_process = speech_frames.copy()
                        speech_frames.clear()
                        
                        try:
                            # Log frame details
                            if frames_to_process:
                                first_frame = frames_to_process[0]
                                total_duration = sum(f.duration for f in frames_to_process)
                                logger.info(f"📝 Transcribing {len(frames_to_process)} frames...")
                                logger.info(f"   Sample rate: {first_frame.sample_rate}, Channels: {first_frame.num_channels}")
                                logger.info(f"   Total duration: {total_duration:.2f}s")
                            
                            # Use batch recognize() - creates fresh connection each time
                            # This is more reliable than streaming for our VAD-segmented approach
                            stt_start = asyncio.get_event_loop().time()
                            result = await stt.recognize(buffer=frames_to_process)
                            stt_duration = asyncio.get_event_loop().time() - stt_start
                            logger.info(f"   ⏱️ Deepgram STT took {stt_duration:.2f}s")
                            
                            # Extract text from result
                            user_text = ""
                            if result and result.alternatives and len(result.alternatives) > 0:
                                alt = result.alternatives[0]
                                user_text = alt.text.strip()
                                
                                # STT Confidence Filtering - ask user to repeat if confidence is low
                                confidence = getattr(alt, 'confidence', 1.0) or 1.0
                                logger.info(f"   🎯 STT confidence: {confidence:.2f}")
                                
                                if confidence < 0.8 and user_text:
                                    logger.info(f"⚠️ Low confidence ({confidence:.2f}) - asking user to repeat")
                                    print(f"⚠️ Low confidence ({confidence:.2f}): '{user_text}'")
                                    await say("Sorry, I didn't catch that clearly. Could you repeat that?")
                                    continue
                            
                            if not user_text:
                                logger.info(f"⚠️ Empty transcription")
                                continue
                            
                            logger.info(f"🎤 USER: {user_text} (confidence: {confidence:.2f})")
                            print(f"\n{'='*60}")
                            print(f"🎤 USER SAID: {user_text}")
                            print(f"{'='*60}")
                            
                            # Process with MIRA - include best available frame
                            best_frame = await _select_best_frame() if video_frame_buffer else latest_frame
                            if best_frame:
                                logger.info(f"📷 Including image context ({len(best_frame) / 1024:.1f} KB, buffer={len(video_frame_buffer)} frames)")
                                print(f"📷 Including image ({len(best_frame) / 1024:.1f} KB)")
                                # Store frame in session state so methods can access it
                                mira_controller.set_frame(best_frame)
                            
                            print("🔄 Processing with MiraController...")
                            # Process request with latency-masking progress messages
                            full_result = await run_with_progress(
                                mira_controller.process_user_request(user_text, return_full_result=True),
                                intent="generation",
                            )
                            print(f"✅ MiraController response received")
                            
                            logger.info(f"📋 Result type: {type(full_result)}, keys: {full_result.keys() if isinstance(full_result, dict) else 'N/A'}")
                            
                            # Extract text response
                            if isinstance(full_result, dict):
                                response = full_result.get('response', str(full_result))
                                
                                # Check if items were returned (outfit generation or complementary suggestions)
                                if 'data' in full_result and full_result['data']:
                                    outfit_data = full_result['data']
                                    
                                    # Handle multiple responses (data is a list when multiple intents)
                                    # Find the first response with outfit items
                                    if isinstance(outfit_data, list):
                                        outfit_items = []
                                        for data_item in outfit_data:
                                            if data_item and isinstance(data_item, dict):
                                                items = data_item.get('items', []) or data_item.get('suggestions', [])
                                                if items:
                                                    outfit_items = items
                                                    outfit_data = data_item  # Use this for score/reasoning
                                                    break
                                    elif isinstance(outfit_data, dict) and 'outfits' in outfit_data:
                                        # Multi-outfit response: {'outfits': [...], 'count': N}
                                        all_outfits = outfit_data.get('outfits', [])
                                        if all_outfits:
                                            # Use first outfit for outfit_items/outfit_data (backward compat for TTS)
                                            first_outfit = all_outfits[0]
                                            outfit_items = first_outfit.get('items', []) or first_outfit.get('suggestions', [])
                                            outfit_data = first_outfit
                                        else:
                                            outfit_items = []
                                    else:
                                        # Single response - handle both 'items' (outfit generation) and 'suggestions' (complementary)
                                        all_outfits = None
                                        outfit_items = outfit_data.get('items', []) or outfit_data.get('suggestions', [])

                                    # Send outfit images via data channel
                                    if outfit_items and ctx.room.local_participant:
                                        import io
                                        from PIL import Image
                                        import base64

                                        def _compress_items(items):
                                            """Compress outfit item images for data channel."""
                                            compressed = []
                                            for item in items:
                                                if 'image_base64' not in item:
                                                    continue
                                                semantic_data = item.get('semantic_data', {})
                                                display_name = semantic_data.get('display_name', f"{item.get('color', '')} {item.get('category', 'item')}").strip()
                                                description = semantic_data.get('description', display_name).strip()
                                                try:
                                                    img_data = base64.b64decode(item['image_base64'])
                                                    img = Image.open(io.BytesIO(img_data))
                                                    max_width = 500
                                                    if img.width > max_width:
                                                        ratio = max_width / img.width
                                                        img = img.resize((max_width, int(img.height * ratio)), Image.Resampling.LANCZOS)
                                                    buf = io.BytesIO()
                                                    img.save(buf, format='JPEG', quality=80, optimize=True, subsampling=0)
                                                    compressed_b64 = base64.b64encode(buf.getvalue()).decode('utf-8')
                                                    logger.info(f"   Compressed {display_name}: {len(item['image_base64'])/1024:.1f}KB → {len(compressed_b64)/1024:.1f}KB")
                                                except Exception as e:
                                                    logger.warning(f"   Failed to compress {display_name}: {e}")
                                                    compressed_b64 = item['image_base64']
                                                compressed.append({
                                                    'item_id': item.get('item_id'),
                                                    'category': item.get('category', 'item'),
                                                    'color': item.get('color', 'unknown'),
                                                    'display_name': display_name,
                                                    'description': description,
                                                    'image': compressed_b64,
                                                })
                                            return compressed

                                        async def _send_outfit(compressed_items, outfit_dict, outfit_index=0, total_outfits=1, label=None):
                                            """Send one outfit (header + items) via data channel."""
                                            header = {
                                                'type': 'outfit_header',
                                                'total_items': len(compressed_items),
                                                'score': outfit_dict.get('score', 0) if isinstance(outfit_dict, dict) else 0,
                                                'outfit_index': outfit_index,
                                                'total_outfits': total_outfits,
                                            }
                                            if label:
                                                header['label'] = label
                                                header['reasoning'] = outfit_dict.get('reasoning', '') if isinstance(outfit_dict, dict) else ''
                                            try:
                                                await ctx.room.local_participant.publish_data(
                                                    json.dumps(header).encode('utf-8'), reliable=True, topic="outfit_images")
                                                logger.info(f"   ✓ Sent header (outfit {outfit_index+1}/{total_outfits})")
                                            except Exception as e:
                                                logger.warning(f"   ⚠️ Failed to send header: {e}")
                                            await asyncio.sleep(0.05)
                                            sent = 0
                                            for idx, item in enumerate(compressed_items):
                                                item_payload = {
                                                    'type': 'outfit_item',
                                                    'index': idx,
                                                    'total': len(compressed_items),
                                                    'item_id': item.get('item_id'),
                                                    'category': item.get('category', 'unknown'),
                                                    'color': item.get('color', 'unknown'),
                                                    'display_name': item.get('display_name', ''),
                                                    'description': item.get('description', ''),
                                                    'image': item['image'],
                                                    'score': outfit_dict.get('score', 0) if isinstance(outfit_dict, dict) else 0,
                                                    'reasoning': outfit_dict.get('reasoning', '') if isinstance(outfit_dict, dict) else '',
                                                    'outfit_index': outfit_index,
                                                }
                                                try:
                                                    await ctx.room.local_participant.publish_data(
                                                        json.dumps(item_payload).encode('utf-8'), reliable=True, topic="outfit_images")
                                                    sent += 1
                                                    await asyncio.sleep(0.01)
                                                except Exception as e:
                                                    logger.warning(f"   ⚠️ Error sending item {idx+1}: {e}")
                                            logger.info(f"   ✅ Sent {sent}/{len(compressed_items)} items for outfit {outfit_index+1}")
                                            return sent

                                        try:
                                            if all_outfits and len(all_outfits) > 1:
                                                # Multi-outfit: send each outfit sequentially
                                                labels = ['Option A', 'Option B', 'Option C', 'Option D', 'Option E']
                                                total = len(all_outfits)
                                                logger.info(f"🎨 Sending {total} outfits to client")
                                                total_sent = 0
                                                for oi, outfit in enumerate(all_outfits):
                                                    items = outfit.get('items', []) or outfit.get('suggestions', [])
                                                    compressed = _compress_items(items)
                                                    if compressed:
                                                        sent = await _send_outfit(
                                                            compressed, outfit,
                                                            outfit_index=oi, total_outfits=total,
                                                            label=labels[oi] if oi < len(labels) else f"Option {oi+1}")
                                                        total_sent += sent
                                                    if oi < total - 1:
                                                        await asyncio.sleep(0.05)
                                                logger.info(f"✅ Sent {total} outfits ({total_sent} total items) to client")
                                            else:
                                                # Single outfit
                                                compressed = _compress_items(outfit_items)
                                                logger.info(f"🎨 Sending outfit images to client ({len(compressed)} items)")
                                                await _send_outfit(compressed, outfit_data)
                                                logger.info(f"✅ Sent {len(compressed)} items to client")
                                        except Exception as e:
                                            logger.warning(f"⚠️ Could not send outfit images via data channel: {e}")
                                            logger.info(f"💡 Images will be available in the response data structure")
                            else:
                                response = str(full_result)
                            
                            # Speak response
                            await say(response)
                            
                        except Exception as e:
                            logger.error(f"❌ STT/Processing error: {e}")
                            import traceback
                            traceback.print_exc()
                        finally:
                            # Always reset processing lock
                            async with _state_lock:
                                is_processing = False
            
            except Exception as e:
                logger.error(f"❌ VAD processing error: {e}")
                import traceback
                traceback.print_exc()
        
        # Run both tasks concurrently
        try:
            await asyncio.gather(
                feed_audio(),
                process_vad_events()
            )
        except Exception as e:
            logger.error(f"❌ Audio processing error: {e}")
            import traceback
            traceback.print_exc()
    
    async def process_video(track: rtc.RemoteVideoTrack):
        """Process video frames from LiveKit video track - capture every 1 second"""
        logger.info("📹 Starting video processing pipeline")
        
        nonlocal latest_frame
        
        try:
            video_stream = rtc.VideoStream(track)
            frame_count = 0
            
            async for event in video_stream:
                frame_count += 1
                
                # Capture every ~30 frames (assuming ~30fps = ~1 second)
                # Adjust if needed based on actual frame rate
                if frame_count % 30 != 0:
                    continue
                
                try:
                    # Get the video frame
                    frame = event.frame
                    
                    # Convert to RGB numpy array using correct LiveKit API
                    import numpy as np
                    from PIL import Image
                    
                    try:
                        # Convert frame to RGBA buffer first
                        rgba_buffer = frame.convert(rtc.VideoBufferType.RGBA)
                        
                        # Convert to numpy array - use data property
                        width = frame.width
                        height = frame.height

                        # Log incoming frame resolution on first capture and periodically
                        if frame_count <= 60 or frame_count % 300 == 0:
                            logger.info(f"📐 Frame {frame_count}: Incoming resolution {width}x{height}")

                        # Get raw bytes from buffer
                        rgba_data = np.frombuffer(rgba_buffer.data, dtype=np.uint8)
                        
                        # Reshape to image dimensions (height, width, 4 channels)
                        rgb_frame = rgba_data.reshape((height, width, 4))
                        
                        # Convert RGBA to RGB (remove alpha channel)
                        rgb_frame = rgb_frame[:, :, :3]
                        
                    except Exception as conv_error:
                        logger.error(f"❌ Frame conversion error: {conv_error}")
                        continue
                    
                    # Convert to PIL Image
                    img = Image.fromarray(rgb_frame.astype('uint8'), 'RGB')
                    
                    # Resize to reduce size (max 1440p in any orientation)
                    img.thumbnail((2560, 2560), Image.Resampling.LANCZOS)

                    # Encode as JPEG with high quality
                    buffer = io.BytesIO()
                    img.save(buffer, format='JPEG', quality=92)
                    frame_bytes = buffer.getvalue()
                    
                    # Update latest frame and rolling buffer
                    latest_frame = frame_bytes
                    video_frame_buffer.append((frame_bytes, time.monotonic()))

                    # Log every 10th capture (every ~10 seconds) to avoid spam
                    if (frame_count // 30) % 10 == 0:
                        logger.info(f"📸 Video frame captured ({len(frame_bytes) / 1024:.1f} KB)")
                    
                except Exception as e:
                    logger.error(f"❌ Error processing video frame: {e}")
                    import traceback
                    traceback.print_exc()
                    
        except Exception as e:
            logger.error(f"❌ Video stream error: {e}")
            import traceback
            traceback.print_exc()
    
    # Track active stream tasks per participant for cleanup
    _participant_tasks: dict[str, list[asyncio.Task]] = {}

    @ctx.room.on("participant_disconnected")
    def on_participant_disconnected(participant: rtc.RemoteParticipant):
        logger.info(f"👤 Participant disconnected: {participant.identity}")
        # Cancel all stream tasks for this participant
        tasks = _participant_tasks.pop(participant.identity, [])
        for task in tasks:
            task.cancel()
        if tasks:
            logger.info(f"🧹 Cancelled {len(tasks)} stream task(s) for {participant.identity}")
        # Stop auto-capture if running — no point processing stale frames
        if auto_mode_enabled:
            logger.info("🛑 Stopping auto-capture due to participant disconnect")
            _stop_auto_capture()
        # Clear video buffer so no stale frames linger
        video_frame_buffer.clear()
        nonlocal latest_frame
        latest_frame = None

    @ctx.room.on("track_unsubscribed")
    def on_track_unsubscribed(track: rtc.Track, publication: rtc.RemoteTrackPublication, participant: rtc.RemoteParticipant):
        if track.kind == rtc.TrackKind.KIND_VIDEO:
            logger.info(f"📹 Video track unsubscribed from {participant.identity}")
            print(f"📹 VIDEO TRACK LOST from {participant.identity}", flush=True)
        elif track.kind == rtc.TrackKind.KIND_AUDIO:
            logger.info(f"🎤 Audio track unsubscribed from {participant.identity}")
            print(f"🎤 AUDIO TRACK LOST from {participant.identity}", flush=True)

    # Handle incoming audio and video tracks
    @ctx.room.on("track_subscribed")
    def on_track_subscribed(track: rtc.Track, publication: rtc.RemoteTrackPublication, participant: rtc.RemoteParticipant):
        print(f"🔍 TRACK SUBSCRIBED: {track.kind} from {participant.identity}", flush=True)
        logger.info(f"🔍 Track subscribed: {track.kind} from {participant.identity}")
        
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            logger.info(f"🎤 Audio track subscribed from {participant.identity}")
            task = asyncio.create_task(process_audio(track))
            _participant_tasks.setdefault(participant.identity, []).append(task)
        elif track.kind == rtc.TrackKind.KIND_VIDEO:
            logger.info(f"📹 Video track subscribed from {participant.identity}")
            task = asyncio.create_task(process_video(track))
            _participant_tasks.setdefault(participant.identity, []).append(task)

    @ctx.room.on("track_published")
    def on_track_published(publication: rtc.RemoteTrackPublication, participant: rtc.RemoteParticipant):
        print(f"📡 TRACK PUBLISHED: {publication.kind} from {participant.identity}", flush=True)
        logger.info(f"📡 Track published: {publication.kind} from {participant.identity}")

    @ctx.room.on("track_unpublished") 
    def on_track_unpublished(publication: rtc.RemoteTrackPublication, participant: rtc.RemoteParticipant):
        print(f"📡❌ TRACK UNPUBLISHED: {publication.kind} from {participant.identity}", flush=True)
        logger.info(f"📡 Track unpublished: {publication.kind} from {participant.identity}")
    
    # Check for already-subscribed tracks (if client joined before agent)
    for participant_id, remote_participant in ctx.room.remote_participants.items():
        for track_publication in remote_participant.track_publications.values():
            if track_publication.subscribed and track_publication.track:
                track = track_publication.track
                if track.kind == rtc.TrackKind.KIND_AUDIO:
                    logger.info(f"🎤 Found existing audio track from {remote_participant.identity}")
                    task = asyncio.create_task(process_audio(track))
                    _participant_tasks.setdefault(remote_participant.identity, []).append(task)
                elif track.kind == rtc.TrackKind.KIND_VIDEO:
                    logger.info(f"📹 Found existing video track from {remote_participant.identity}")
                    task = asyncio.create_task(process_video(track))
                    _participant_tasks.setdefault(remote_participant.identity, []).append(task)
    
    # ── Auto-capture loop ─────────────────────────────────────────────
    async def _auto_capture_loop():
        """Runs while auto_mode_enabled is True.
        Segments the latest frame each cycle (with quality floor + frame embedding pre-filter),
        accumulates items in the persistent ledger, and publishes results to the frontend."""
        nonlocal auto_capture_running, _idle_cycles, _stability_prompted, _last_segmented_frame_embedding
        auto_capture_running = True
        _idle_cycles = 0
        _stability_prompted = False
        _last_segmented_frame_embedding = None
        logger.info("🔄 Auto-capture loop started")

        CAPTURE_INTERVAL = 3.0  # seconds between capture attempts
        POST_CAPTURE_COOLDOWN = 1.0  # brief cooldown after a successful capture
        MAX_CONCURRENT = 2      # max items processing at once
        _pending: list[asyncio.Task] = []
        first_attempt = True    # Skip initial sleep for instant first capture

        from services.computer_vision.fashion_clip import generate_image_embedding as _clip_embed
        def _embed_frame(raw: bytes):
            img = Image.open(io.BytesIO(raw)).convert('RGB')
            img.thumbnail((512, 512), Image.Resampling.LANCZOS)
            return _clip_embed(img)

        try:
            while auto_mode_enabled:
                if first_attempt:
                    first_attempt = False
                    await asyncio.sleep(0.5)
                else:
                    await asyncio.sleep(CAPTURE_INTERVAL)

                if not auto_mode_enabled:
                    break

                # Clean up finished tasks
                _pending = [t for t in _pending if not t.done()]

                if len(_pending) >= MAX_CONCURRENT:
                    logger.info("⏭️ Auto-capture: max concurrent reached, skipping")
                    continue

                # 2B: Grab latest frame directly instead of best-of-buffer
                if not video_frame_buffer:
                    continue
                frame_bytes, _ = video_frame_buffer[-1]

                # Skip low-res frames — WebRTC starts at 180x320 before
                # scaling up to 1080x1920.  Segmenting tiny frames wastes
                # CPU and produces grainy crops.
                if len(frame_bytes) < 50_000:  # ~50KB = roughly 450x800+
                    logger.info(f"⏭️ Auto-capture: frame too small ({len(frame_bytes)//1024} KB), waiting for full-res")
                    continue

                # Quality floor (~25ms) — reject garbage frames
                grade = _grade_frame(frame_bytes)
                if grade < MIN_FRAME_GRADE:
                    logger.info(f"⏭️ Auto-capture: frame below quality floor ({grade:.1f} < {MIN_FRAME_GRADE})")
                    continue

                # 2C: Frame embedding pre-filter — skip if scene unchanged
                frame_embedding = await asyncio.to_thread(_embed_frame, frame_bytes)
                if frame_embedding is not None and _last_segmented_frame_embedding is not None:
                    cos_sim = float(np.dot(frame_embedding, _last_segmented_frame_embedding))
                    if cos_sim > FRAME_SKIP_THRESHOLD:
                        logger.info(f"⏭️ Auto-capture: scene unchanged (cosine={cos_sim:.3f}), skipping segmentation")
                        # Still count as idle for stability timeout
                        _idle_cycles += 1
                        if _idle_cycles >= STABILITY_THRESHOLD and not _stability_prompted:
                            await _notify_stability()
                        continue

                # Launch background capture task
                task = asyncio.create_task(_auto_capture_frame(frame_bytes, frame_embedding))
                _pending.append(task)

                await asyncio.sleep(POST_CAPTURE_COOLDOWN)

        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"❌ Auto-capture loop error: {e}")
        finally:
            if _pending:
                logger.info(f"⏳ Waiting for {len(_pending)} pending auto-capture tasks...")
                await asyncio.gather(*_pending, return_exceptions=True)
            auto_capture_running = False
            logger.info("🛑 Auto-capture loop stopped")

            # Send summary from ledger
            ledger_count = len(_item_ledger)
            summary = {
                'type': 'auto_capture_summary',
                'total_added': ledger_count,
                'items': [{'capture_id': li.item_id, 'category': li.category} for li in _item_ledger],
            }
            try:
                await ctx.room.local_participant.publish_data(
                    json.dumps(summary).encode('utf-8'),
                    reliable=True)
            except Exception:
                pass

            if ledger_count > 0:
                await say(f"I captured {ledger_count} {'item' if ledger_count == 1 else 'items'}. You can review them on screen and add them to your closet.")
            else:
                await say("I didn't catch any items that time. Try holding items up a bit longer next time.")

    async def _notify_stability():
        """Send stability signal when no new items detected for STABILITY_THRESHOLD cycles."""
        nonlocal _stability_prompted
        _stability_prompted = True
        ledger_count = len(_item_ledger)
        stable_payload = {
            'type': 'auto_capture_stable',
            'item_count': ledger_count,
        }
        try:
            await ctx.room.local_participant.publish_data(
                json.dumps(stable_payload).encode('utf-8'),
                reliable=True)
        except Exception:
            pass
        if ledger_count > 0:
            await say(f"I see {ledger_count} {'item' if ledger_count == 1 else 'items'} so far. Want to add them to your closet?")
        logger.info(f"🔔 Stability timeout: {ledger_count} items, prompted user")

    # ── Debug image logging ─────────────────────────────────────────
    AUTO_CAPTURE_DEBUG_DIR = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        'images', 'auto_captures'
    )
    os.makedirs(AUTO_CAPTURE_DEBUG_DIR, exist_ok=True)
    _debug_cycle_counter = 0

    def _save_debug_images(cycle_id: int, pil_img, seg_items, item_results, cv2_mod):
        """Save annotated frame + individual crops to disk for debugging.
        item_results: list of dicts with keys: category, quality, action, bbox, capture_id"""
        import datetime as _dt
        ts = _dt.datetime.now().strftime('%H%M%S')
        prefix = f"{AUTO_CAPTURE_DEBUG_DIR}/cycle{cycle_id:04d}_{ts}"

        # 1) Save raw input frame
        pil_img.save(f"{prefix}_frame.jpg", quality=90)

        # 2) Save annotated frame with bboxes + labels
        frame_np = np.array(pil_img).copy()
        colors = {
            'new': (0, 200, 0),       # green
            'replaced': (0, 140, 255), # orange
            'skipped': (180, 180, 180),# gray
            'duplicate': (255, 80, 80),# red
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

        # 3) Save individual item crops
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
            cat = seg_item.category
            crop.save(f"{prefix}_item{i}_{cat}_{action}.jpg", quality=90)

        # 4) Save manifest JSON
        manifest = {
            'cycle': cycle_id,
            'timestamp': ts,
            'frame_size': [pil_img.width, pil_img.height],
            'num_segmented': len(seg_items),
            'items': item_results,
            'ledger_size': len(_item_ledger),
        }
        with open(f"{prefix}_manifest.json", 'w') as f:
            json.dump(manifest, f, indent=2, default=str)

        logger.info(f"📷 Debug images saved: {prefix}_*.jpg ({len(seg_items)} items)")

    async def _auto_capture_frame(frame_bytes: bytes, frame_embedding: np.ndarray | None = None):
        """Segment frame to detect clothing, bbox crop for preview, dedup via FashionCLIP.
        Uses persistent item ledger with replace-if-better logic."""
        nonlocal _last_segmented_frame_embedding, _idle_cycles, _stability_prompted, _debug_cycle_counter
        from services.computer_vision.clothing_segmentor_fashn import segment_with_fallback, score_item_quality
        from services.computer_vision.fashion_clip import generate_image_embedding
        import cv2 as _cv2

        _debug_cycle_counter += 1
        _current_cycle = _debug_cycle_counter

        try:
            # Step 1: Segment the frame
            def _segment_frame(raw: bytes):
                img = Image.open(io.BytesIO(raw)).convert('RGB')
                img.thumbnail((800, 800), Image.Resampling.LANCZOS)
                segmentor = mira_controller.clothing_segmentor
                fallback = mira_controller.fallback_segmentor
                if segmentor is None:
                    logger.warning("Segmentor not loaded, skipping frame")
                    return None, None, None
                # Relax truncation for auto-mode: camera is moving so items
                # are often partially in frame. Default 0.30 is too strict.
                auto_mode_validation = {'truncation_score_threshold': 0.55}
                items, metadata = segment_with_fallback(
                    img, segmentor, fallback, validation_config=auto_mode_validation
                )
                # Also compute grayscale for quality scoring
                frame_gray = _cv2.cvtColor(np.array(img), _cv2.COLOR_RGB2GRAY)
                return items, img, frame_gray

            seg_items, pil_img, frame_gray = await asyncio.to_thread(_segment_frame, frame_bytes)
            if not seg_items:
                logger.info("⏭️ Auto-capture: no clothing items segmented in frame")
                _idle_cycles += 1
                if _idle_cycles >= STABILITY_THRESHOLD and not _stability_prompted:
                    await _notify_stability()
                return

            # Update frame embedding after successful segmentation
            if frame_embedding is not None:
                _last_segmented_frame_embedding = frame_embedding

            logger.info(f"🔍 Auto-capture: segmented {len(seg_items)} items: {[i.category for i in seg_items]}")
            frame_shape = frame_gray.shape[:2]

            # Step 2: For each item, bbox crop → quality score → embed → dedup/replace → send
            new_items_sent = 0
            replacements = 0
            QUALITY_REPLACE_DELTA = 0.1  # Minimum improvement to replace existing item
            _debug_item_results = []  # Collect per-item results for debug logging

            for seg_item in seg_items:
                try:
                    # Area gate — skip tiny peripheral detections before expensive embedding
                    x1, y1, x2, y2 = seg_item.bbox
                    bbox_area = (x2 - x1) * (y2 - y1)
                    frame_area = frame_shape[0] * frame_shape[1]
                    if frame_area > 0 and bbox_area / frame_area < MIN_BBOX_AREA_PCT:
                        _debug_item_results.append({
                            'category': seg_item.category, 'quality': 0.0,
                            'action': 'rejected_too_small', 'capture_id': None,
                            'bbox': list(seg_item.bbox), 'cosine': 0.0,
                        })
                        logger.info(
                            f"⏭️ Rejecting {seg_item.category} — bbox {bbox_area/(frame_area)*100:.1f}% of frame < {MIN_BBOX_AREA_PCT*100:.0f}%"
                        )
                        continue

                    def _crop_embed_score(item, img, gray, shape):
                        x1, y1, x2, y2 = item.bbox
                        # Add 10% padding around bbox for context
                        w, h = x2 - x1, y2 - y1
                        pad_x, pad_y = int(w * 0.1), int(h * 0.1)
                        x1p = max(0, x1 - pad_x)
                        y1p = max(0, y1 - pad_y)
                        x2p = min(img.width, x2 + pad_x)
                        y2p = min(img.height, y2 + pad_y)
                        crop = img.crop((x1p, y1p, x2p, y2p))
                        # Generate CLIP embedding from bbox crop
                        embedding = generate_image_embedding(crop)
                        # Quality score
                        quality = score_item_quality(item.mask, gray, item.bbox, shape)
                        # Encode crop as JPEG for frontend preview
                        preview = crop.copy()
                        preview.thumbnail((512, 512), Image.Resampling.LANCZOS)
                        buf = io.BytesIO()
                        preview.save(buf, format='JPEG', quality=80)
                        crop_b64 = base64.b64encode(buf.getvalue()).decode('utf-8')
                        return embedding, crop_b64, quality

                    embedding, cutout_b64, quality = await asyncio.to_thread(
                        _crop_embed_score, seg_item, pil_img, frame_gray, frame_shape
                    )

                    # Quality gate — reject garbage crops (truncated, dark, blurry)
                    if quality < MIN_ITEM_QUALITY:
                        _debug_item_results.append({
                            'category': seg_item.category, 'quality': quality,
                            'action': 'rejected_quality', 'capture_id': None,
                            'bbox': list(seg_item.bbox), 'cosine': 0.0,
                        })
                        logger.info(
                            f"⏭️ Rejecting {seg_item.category} — quality {quality:.2f} < {MIN_ITEM_QUALITY}"
                        )
                        continue

                    # Aspect-ratio heuristic: flat items called "dress" are likely tops
                    # (dresses are tall, tops laid flat are ~square or wider)
                    x1, y1, x2, y2 = seg_item.bbox
                    item_w, item_h = x2 - x1, y2 - y1
                    if seg_item.category == 'dress' and item_h > 0 and item_w / item_h >= 0.75:
                        logger.info(f"🔄 Reclassifying 'dress' → 'top' (aspect ratio {item_w/item_h:.2f})")
                        seg_item.category = 'top'

                    # Step 3: Dedup against ledger with replace-if-better
                    matched_idx = None
                    best_cos_sim = 0.0
                    best_cos_any = 0.0  # Track highest cosine regardless of threshold (for debug)
                    for idx, ledger_item in enumerate(_item_ledger):
                        cos_sim = float(np.dot(embedding, ledger_item.embedding))
                        if cos_sim > best_cos_any:
                            best_cos_any = cos_sim
                        if cos_sim >= SEMANTIC_DEDUP_THRESHOLD and cos_sim > best_cos_sim:
                            best_cos_sim = cos_sim
                            matched_idx = idx

                    if matched_idx is not None:
                        # Existing item — check if this version is meaningfully better
                        old_item = _item_ledger[matched_idx]
                        if quality - old_item.quality_score > QUALITY_REPLACE_DELTA:
                            # Replace with better version
                            new_id = f"auto-{seg_item.category}-{int(time.monotonic() * 1000)}"
                            old_id = old_item.item_id

                            _item_ledger[matched_idx] = LedgerItem(
                                item_id=new_id,
                                category=seg_item.category,
                                embedding=embedding,
                                quality_score=quality,
                                cutout_b64=cutout_b64,
                                timestamp=time.monotonic(),
                            )
                            # Also update legacy embeddings list
                            for ei, (prev_emb, prev_cat) in enumerate(_captured_embeddings):
                                if float(np.dot(embedding, prev_emb)) >= SEMANTIC_DEDUP_THRESHOLD:
                                    _captured_embeddings[ei] = (embedding, seg_item.category)
                                    break

                            # Notify frontend to replace
                            replace_payload = {
                                'type': 'auto_capture_replace',
                                'old_item_id': old_id,
                                'capture_id': new_id,
                                'image': cutout_b64,
                                'category': seg_item.category,
                                'embedding': embedding.tolist(),
                                'quality': float(quality),
                            }
                            await asyncio.wait_for(
                                ctx.room.local_participant.publish_data(
                                    json.dumps(replace_payload).encode('utf-8'), reliable=True),
                                timeout=5.0
                            )
                            replacements += 1
                            _debug_item_results.append({
                                'category': seg_item.category, 'quality': quality,
                                'action': 'replaced', 'capture_id': new_id,
                                'bbox': list(seg_item.bbox), 'cosine': best_cos_sim,
                            })
                            logger.info(
                                f"🔄 Replaced {seg_item.category} in ledger "
                                f"(quality {old_item.quality_score:.2f} → {quality:.2f})"
                            )
                        else:
                            _debug_item_results.append({
                                'category': seg_item.category, 'quality': quality,
                                'action': 'duplicate', 'capture_id': None,
                                'bbox': list(seg_item.bbox), 'cosine': best_cos_sim,
                            })
                            logger.info(
                                f"⏭️ Skipping duplicate {seg_item.category} "
                                f"(cosine={best_cos_sim:.3f}, quality delta={quality - old_item.quality_score:.2f})"
                            )
                        continue

                    # Step 4: New item — add to ledger and send to frontend
                    capture_id = f"auto-{seg_item.category}-{int(time.monotonic() * 1000)}"

                    _item_ledger.append(LedgerItem(
                        item_id=capture_id,
                        category=seg_item.category,
                        embedding=embedding,
                        quality_score=quality,
                        cutout_b64=cutout_b64,
                        timestamp=time.monotonic(),
                    ))
                    _captured_embeddings.append((embedding, seg_item.category))

                    photo_payload = {
                        'type': 'auto_capture_photo',
                        'capture_id': capture_id,
                        'image': cutout_b64,
                        'category': seg_item.category,
                        'embedding': embedding.tolist(),
                        'quality': float(quality),
                    }
                    auto_captured_items.append(photo_payload)

                    payload_json = json.dumps(photo_payload)
                    logger.info(
                        f"📤 Sending segmented {seg_item.category} cutout to frontend "
                        f"({len(payload_json) // 1024} KB, quality={quality:.2f})"
                    )
                    await asyncio.wait_for(
                        ctx.room.local_participant.publish_data(
                            payload_json.encode('utf-8'), reliable=True),
                        timeout=5.0
                    )

                    new_items_sent += 1
                    _debug_item_results.append({
                        'category': seg_item.category, 'quality': quality,
                        'action': 'new', 'capture_id': capture_id,
                        'bbox': list(seg_item.bbox), 'cosine': 0.0,
                        'best_cos_any': round(best_cos_any, 4),
                    })
                    logger.info(f"✅ Sent {seg_item.category} cutout to frontend (ledger: {len(_item_ledger)} items)")

                except Exception as e:
                    _debug_item_results.append({
                        'category': seg_item.category, 'quality': 0.0,
                        'action': 'error', 'error': str(e),
                        'bbox': list(seg_item.bbox), 'cosine': 0.0,
                    })
                    logger.error(f"❌ Failed to process segmented item {seg_item.category}: {e}")

            # Save debug images to disk
            try:
                await asyncio.to_thread(
                    _save_debug_images, _current_cycle, pil_img, seg_items, _debug_item_results, _cv2
                )
            except Exception as de:
                logger.warning(f"⚠️ Debug image save failed: {de}")

            # Update stability tracking
            if new_items_sent > 0 or replacements > 0:
                _idle_cycles = 0
                _stability_prompted = False
                logger.info(f"📸 Auto-capture: {new_items_sent} new, {replacements} replaced from this frame")
            else:
                _idle_cycles += 1
                if _idle_cycles >= STABILITY_THRESHOLD and not _stability_prompted:
                    await _notify_stability()

        except Exception as e:
            logger.error(f"❌ Auto-capture frame failed: {e}")

    async def _warmup_cv_models():
        """Pre-load FASHN segmentor + FashionCLIP so first auto-capture is fast."""
        nonlocal _cv_warmup_in_progress
        if _cv_warmup_in_progress:
            logger.info("⏭️ CV warmup already in progress, skipping")
            return
        _cv_warmup_in_progress = True
        try:
            def _load():
                from services.computer_vision.clothing_segmentor_fashn import FashnSegmentor, SegFormerB2Segmentor
                from services.computer_vision.fashion_clip import _get_model_and_tokenizer
                from utils.config import get_cv_config
                # Load segmentation models
                if mira_controller.clothing_segmentor is None:
                    cv_config = get_cv_config()
                    model_name = cv_config['segmentation_model']
                    logger.info(f"🔥 Warming up {model_name} segmentor for auto mode...")
                    if model_name == 'fashn':
                        mira_controller.clothing_segmentor = FashnSegmentor()
                        mira_controller.fallback_segmentor = SegFormerB2Segmentor()
                    else:
                        mira_controller.clothing_segmentor = SegFormerB2Segmentor()
                        mira_controller.fallback_segmentor = None
                # Load FashionCLIP for semantic dedup — use _get_model_and_tokenizer
                # to properly set the module-level singleton, not just load_fashionclip_model
                # which returns but doesn't cache.
                if _fashionclip_model is None:
                    logger.info("🔥 Warming up FashionCLIP for semantic dedup...")
                    _get_model_and_tokenizer()  # Sets _singleton_model so generate_image_embedding reuses it
            await asyncio.to_thread(_load)
            logger.info("✅ CV models + FashionCLIP warmed up for auto mode")
        except Exception as e:
            logger.warning(f"⚠️ CV model warmup failed (will load on first capture): {e}")
        finally:
            _cv_warmup_in_progress = False

    async def _start_auto_capture():
        """Start the auto-capture loop if not already running."""
        nonlocal _auto_capture_task, _idle_cycles, _stability_prompted
        # If a previous task is still winding down (cancelled but not done),
        # wait for it to finish before starting a new one.
        if _auto_capture_task and not _auto_capture_task.done():
            if auto_mode_enabled:
                return  # Already running normally
            # Previous task is being cancelled — wait for cleanup
            try:
                await asyncio.wait_for(_auto_capture_task, timeout=5.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        auto_captured_items.clear()
        _recent_frame_hashes.clear()
        _captured_embeddings.clear()
        _item_ledger.clear()
        _idle_cycles = 0
        _stability_prompted = False

        # Seed ledger with existing closet embeddings for cross-session dedup
        try:
            existing_items = mira_controller.db.get_user_items(
                user_id=user_id,
                lifecycle_states=["ACTIVE"],
                include_embeddings=True,
            )
            seeded = 0
            for item in existing_items:
                emb = item.get('image_embedding')
                if emb is not None:
                    emb_arr = np.array(emb, dtype=np.float32)
                    _captured_embeddings.append((emb_arr, item.get('category', '')))
                    seeded += 1
            logger.info(f"🌱 Seeded dedup ledger with {seeded} existing closet embeddings")
        except Exception as e:
            logger.warning(f"Failed to seed closet embeddings: {e}")
        # Models should already be pre-warmed at agent startup.
        # Wait for in-progress warmup, or trigger if it never started.
        if _cv_warmup_in_progress:
            logger.info("⏳ Waiting for CV warmup to finish...")
            while _cv_warmup_in_progress:
                await asyncio.sleep(0.2)
        elif mira_controller.clothing_segmentor is None:
            await _warmup_cv_models()
        _auto_capture_task = asyncio.create_task(_auto_capture_loop())

    def _stop_auto_capture():
        """Stop the auto-capture loop."""
        nonlocal auto_mode_enabled
        auto_mode_enabled = False
        if _auto_capture_task and not _auto_capture_task.done():
            _auto_capture_task.cancel()

    # Handle data channel messages (camera frames)
    @ctx.room.on("data_received")
    def on_data_received(data: rtc.DataPacket):
        asyncio.create_task(handle_data(data))

    async def handle_data(data: rtc.DataPacket):
        """Process incoming data (camera frames, uploads, auto-mode toggle)"""
        try:
            # Check if it's a camera frame
            topic = data.topic if hasattr(data, 'topic') else None

            if topic == 'camera_frame':
                nonlocal latest_frame
                frame_bytes = bytes(data.data)
                latest_frame = frame_bytes
                # Also feed the rolling buffer used by best-frame selection + auto-capture
                video_frame_buffer.append((frame_bytes, time.monotonic()))

            elif topic == 'add_to_closet':
                # User uploaded image to add to closet
                image_bytes = bytes(data.data)
                logger.info(f"👕 Received upload for closet ({len(image_bytes) / 1024:.1f} KB)")
                
                try:
                    result = await run_with_progress(
                        mira_controller.add_item_from_upload(image_bytes),
                        intent="addition",
                    )
                    
                    item_name = result.get('display_name', 'item')
                    item_color = result.get('color', '')
                    
                    response = f"Perfect! I've added the {item_color} {item_name} to your closet."
                    await say(response)
                    logger.info(f"✅ Added to closet: {item_name} (ID: {result['item_id']})")
                    
                except Exception as e:
                    logger.error(f"❌ Failed to add item: {e}")
                    await say("Sorry, I had trouble processing that image. Could you try again with a clearer photo?")
            
            elif topic == 'add_to_context':
                # User uploaded reference image for comparison/inspiration
                image_bytes = bytes(data.data)
                logger.info(f"📌 Received reference image ({len(image_bytes) / 1024:.1f} KB)")
                
                await say("Let me take a look at this...")
                
                try:
                    result = await mira_controller.add_reference_image(image_bytes)
                    
                    if result['success']:
                        # Successful classification - give smart feedback
                        message = result['message']
                        
                        # Add usage hints based on type
                        if result['type'] == 'outfit':
                            message += " You can ask me to compare your outfit to this, or recreate a similar look."
                        elif result['type'] == 'inspiration':
                            message += " Ask me to match this vibe or find similar items in your closet."
                        elif result['type'] == 'location':
                            message += " I can help you plan outfits for this destination!"
                        elif result['type'] == 'item':
                            message += " I can help you find similar pieces or style this with your closet."
                        
                        await say(message)
                        logger.info(f"✅ Reference added: {result['type']} - {result['description']}")
                    else:
                        # Low confidence or unknown type
                        await say(result['message'])
                        logger.warning(f"⚠️ Reference not usable: {result['type']} (confidence={result['confidence']:.2f})")
                    
                except Exception as e:
                    logger.error(f"❌ Failed to add reference: {e}")
                    await say("Sorry, I couldn't process that reference image. Try uploading an outfit photo or style inspiration.")
            
            elif topic == 'visualize_outfit':
                # User requested outfit visualization
                try:
                    payload = json.loads(data.data.decode('utf-8'))
                    item_ids = payload.get('item_ids', [])
                    mannequin_gender = payload.get('mannequin_gender', 'male')
                    
                    logger.info(f"🎨 Visualization request: {len(item_ids)} items, gender={mannequin_gender}")
                    
                    if not item_ids:
                        logger.warning("⚠️ No item IDs provided for visualization")
                        error_response = json.dumps({
                            'type': 'visualization_result',
                            'success': False,
                            'error': 'No items provided'
                        })
                        await ctx.room.local_participant.publish_data(
                            error_response.encode('utf-8'),
                            reliable=True,
                            topic="visualization_result"
                        )
                        return
                    
                    # Import visualization method
                    import sys
                    from pathlib import Path
                    sys.path.insert(0, str(Path(__file__).parent.parent / 'backend'))
                    from methods.visualization import visualize_outfit as viz_outfit
                    
                    # Fetch cutout images (transparent PNGs) from database for each item
                    garment_images = []
                    for item_id in item_ids:
                        try:
                            # Fetch item metadata to get category
                            from methods.retrieval import get_item_by_id
                            item = get_item_by_id(item_id, include_image=False, include_embedding=False)
                            if not item:
                                logger.warning(f"⚠️ Item not found: {item_id[:8]}")
                                continue
                            
                            # Fetch cutout image (transparent PNG) from database
                            cutout_data = mira_controller.db.get_item_image(item_id)
                            if not cutout_data:
                                logger.warning(f"⚠️ No cutout found for {item_id[:8]}")
                                continue
                            
                            # Convert to base64
                            cutout_b64 = base64.b64encode(cutout_data).decode('utf-8')
                            
                            garment_images.append({
                                'image': cutout_b64,
                                'category': item.get('category', 'garment')
                            })
                            
                            logger.info(f"   ✓ Loaded cutout for {item.get('category', 'garment')}: {len(cutout_data)/1024:.1f}KB")
                        except Exception as e:
                            logger.warning(f"   Failed to load cutout for {item_id[:8]}: {e}")
                            continue
                    
                    if not garment_images:
                        logger.error("❌ No valid cutout images found for visualization")
                        error_response = json.dumps({
                            'type': 'visualization_result',
                            'success': False,
                            'error': 'No cutout images available. Items may be missing from database.'
                        })
                        await ctx.room.local_participant.publish_data(
                            error_response.encode('utf-8'),
                            reliable=True,
                            topic="visualization_result"
                        )
                        return
                    
                    logger.info(f"🎨 Calling visualization service...")
                    result = viz_outfit(
                        garment_images=garment_images,
                        mannequin_gender=mannequin_gender
                    )
                    
                    if result['success']:
                        original_size = len(result['image'])
                        logger.info(f"✅ Visualization successful: {original_size} bytes")
                        
                        # Compress the image for data channel (LiveKit has ~64KB limit per message)
                        # But reliable messages can be larger, so we target ~500KB max
                        try:
                            import io
                            from PIL import Image
                            
                            # Decode base64 image
                            img_data = base64.b64decode(result['image'])
                            img = Image.open(io.BytesIO(img_data))
                            
                            # Resize if too large (max 700px for data channel safety)
                            max_width = 700
                            if img.width > max_width:
                                ratio = max_width / img.width
                                new_size = (max_width, int(img.height * ratio))
                                img = img.resize(new_size, Image.Resampling.LANCZOS)
                                logger.info(f"   Resized: {img.width}x{img.height}")
                            
                            # Convert to RGB if needed (for JPEG)
                            if img.mode in ('RGBA', 'P'):
                                img = img.convert('RGB')
                            
                            # Compress as JPEG with good quality
                            buffer = io.BytesIO()
                            img.save(buffer, format='JPEG', quality=75, optimize=True, subsampling=0)
                            compressed_b64 = base64.b64encode(buffer.getvalue()).decode('utf-8')
                            
                            logger.info(f"   Compressed: {original_size/1024:.1f}KB → {len(compressed_b64)/1024:.1f}KB")
                            
                            # Send visualization result via data channel
                            viz_response = json.dumps({
                                'type': 'visualization_result',
                                'success': True,
                                'image': compressed_b64
                            })
                        except Exception as compress_error:
                            logger.warning(f"   Compression failed, sending original: {compress_error}")
                            viz_response = json.dumps({
                                'type': 'visualization_result',
                                'success': True,
                                'image': result['image']
                            })
                        
                        await ctx.room.local_participant.publish_data(
                            viz_response.encode('utf-8'),
                            reliable=True,
                            topic="visualization_result"
                        )
                        logger.info("📤 Sent visualization to client")
                    else:
                        logger.error(f"❌ Visualization failed: {result.get('error')}")
                        error_response = json.dumps({
                            'type': 'visualization_result',
                            'success': False,
                            'error': result.get('error', 'Unknown error')
                        })
                        await ctx.room.local_participant.publish_data(
                            error_response.encode('utf-8'),
                            reliable=True,
                            topic="visualization_result"
                        )
                        
                except Exception as e:
                    logger.error(f"❌ Visualization error: {e}")
                    import traceback
                    traceback.print_exc()
                    error_response = json.dumps({
                        'type': 'visualization_result',
                        'success': False,
                        'error': str(e)
                    })
                    await ctx.room.local_participant.publish_data(
                        error_response.encode('utf-8'),
                        reliable=True,
                        topic="visualization_result"
                    )
                
            elif topic == 'auto_mode':
                # Toggle auto-capture mode from frontend
                nonlocal auto_mode_enabled
                try:
                    payload = json.loads(data.data.decode('utf-8'))
                    enabled = payload.get('enabled', False)
                    logger.info(f"{'🟢' if enabled else '🔴'} Auto-capture mode: {'ON' if enabled else 'OFF'}")

                    if enabled and not auto_mode_enabled:
                        auto_mode_enabled = True
                        # Start capture loop BEFORE TTS — don't waste time talking
                        await _start_auto_capture()
                        # Fire-and-forget TTS so it doesn't block the capture loop
                        asyncio.create_task(say("Auto mode is on. Show me your items and I'll capture them for you."))
                    elif not enabled and auto_mode_enabled:
                        _stop_auto_capture()
                        # Summary is spoken by _auto_capture_loop's finally block
                except Exception as e:
                    logger.error(f"❌ Auto-mode toggle error: {e}")

            else:
                # Regular text message
                message = data.data.decode('utf-8')
                logger.info(f"💬 Received text: {message}")

        except Exception as e:
            logger.error(f"❌ Data processing error: {e}")
            import traceback
            traceback.print_exc()
    
    logger.info("✅ Voice agent ready!")

    # Notify frontend that the agent is fully initialized and ready for data messages
    try:
        ready_signal = json.dumps({'type': 'agent_ready'})
        await ctx.room.local_participant.publish_data(
            ready_signal.encode('utf-8'),
            reliable=True)
        logger.info("📤 Sent agent_ready signal to frontend")
    except Exception as e:
        logger.warning(f"Failed to send agent_ready signal: {e}")

    # Pre-warm CV models in background so auto mode toggle is instant
    asyncio.create_task(_warmup_cv_models())

    # Keep agent running until shutdown signal
    shutdown_event = asyncio.Event()

    def _signal_handler():
        logger.info("Shutdown signal received")
        shutdown_event.set()

    loop = asyncio.get_running_loop()
    try:
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, _signal_handler)
    except (RuntimeError, NotImplementedError):
        # add_signal_handler and signal.signal both fail in non-main threads.
        # In THREAD executor mode, cli.run_app manages the process lifecycle
        # and will cancel tasks on shutdown — no custom signal handling needed.
        logger.info("Running in worker thread — relying on framework for shutdown")

    try:
        await asyncio.wait_for(shutdown_event.wait(), timeout=86400)  # 24h max
    except asyncio.TimeoutError:
        logger.warning("Voice agent reached 24h timeout — shutting down")
    except asyncio.CancelledError:
        logger.info("Entrypoint cancelled by framework — shutting down")
    logger.info("Voice agent shutting down")


if __name__ == "__main__":
    """Run the voice agent"""
    
    # Force unbuffered output
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
    
    print("\n" + "="*70, flush=True)
    print("🎙️ STARTING MIRA VOICE AGENT", flush=True)
    print(f"LiveKit URL: {os.getenv('LIVEKIT_URL')}", flush=True)
    print("="*70 + "\n", flush=True)
    
    # Verify environment variables
    required_vars = ["LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "DEEPGRAM_API_KEY", "OPENAI_API_KEY"]
    missing_vars = [var for var in required_vars if not os.getenv(var)]
    
    if missing_vars:
        logger.error(f"❌ Missing environment variables: {', '.join(missing_vars)}")
        sys.exit(1)
    
    logger.info("�️ Starting MIRA Voice Agent")
    logger.info(f"LiveKit URL: {os.getenv('LIVEKIT_URL')}")
    
    # Start the agent in single-process mode for better logging visibility
    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
            job_executor_type=JobExecutorType.THREAD,  # Run in same process, not subprocess
            initialize_process_timeout=120,  # Increase timeout for model loading
        )
    )
