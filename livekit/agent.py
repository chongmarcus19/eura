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
from pathlib import Path
from dotenv import load_dotenv
import base64
import json
import io
import numpy as np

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
from utils.perf import PerfTimer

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
        traces_sample_rate=float(os.getenv("SENTRY_TRACES_RATE", "0.2")),
    )

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    force=True,
)
logger = logging.getLogger(__name__)

# Reduce noise from libraries but keep important agent logs
logging.getLogger("livekit.agents").setLevel(logging.ERROR)
logging.getLogger("livekit").setLevel(logging.ERROR)
logging.getLogger("httpx").setLevel(logging.ERROR)
logging.getLogger("httpcore").setLevel(logging.ERROR)
logging.getLogger("controller.mira_controller").setLevel(logging.INFO)
logging.getLogger("services").setLevel(logging.INFO)
logging.getLogger("openai").setLevel(logging.CRITICAL)
logging.getLogger("asyncio").setLevel(logging.CRITICAL)


async def entrypoint(ctx: JobContext):
    """Voice + Camera agent entrypoint with STT, TTS, and image processing"""
    print(f"\n{'=' * 70}", flush=True)
    print(f"🚀 VOICE AGENT STARTING FOR ROOM: {ctx.room.name}", flush=True)
    print(f"{'=' * 70}\n", flush=True)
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
            print(
                f"❌ Cannot extract user_id from identity: {participant.identity}",
                flush=True,
            )
            await ctx.room.disconnect()
            return
    except Exception as e:
        logger.error(
            f"Failed to extract user_id: {e}. Cannot determine user — disconnecting."
        )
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
                samples_per_channel=4800,
            )
            await stt.recognize(buffer=[warmup_frame])
            logger.info("✅ Deepgram STT warmed up")
        except Exception as e:
            logger.warning(
                f"⚠️ STT warmup failed (will work on first real request): {e}"
            )

    # Start heavy startup work in parallel to minimize first-audio latency.
    print(f"🔧 Initializing MiraController for user: {user_id}...", flush=True)
    mira_controller_task = asyncio.create_task(
        asyncio.to_thread(MiraController, user_id=user_id, modality="voice")
    )
    vad_task = asyncio.create_task(
        asyncio.to_thread(
            silero.VAD.load,
            min_speech_duration=0.1,  # Catch very short words ("yes", "no", "ok") — 100ms minimum
            min_silence_duration=0.8,  # Wait 800ms of silence - allows for stutters/pauses
            prefix_padding_duration=0.4,  # 400ms padding to catch soft sentence starts
            activation_threshold=0.4,  # Balanced - catches soft speech but not background noise
        )
    )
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
            test_message.encode("utf-8"), reliable=True, topic="mira_data"
        )
        logger.info("📤 Test message sent to verify data channel")
    except Exception as e:
        logger.error(f"❌ Test message failed: {e}")

    # Track if agent is speaking
    is_speaking = False
    last_speech_end_time = 0  # Cooldown after TTS
    TTS_COOLDOWN_SECONDS = 0.2  # Wait 200ms after TTS before processing speech (allow faster user response)
    _state_lock = asyncio.Lock()  # Guards is_speaking, is_collecting, is_processing
    user_mic_muted = False  # Set via data channel when user toggles mic button

    # Store latest camera frame
    latest_frame = None

    # ── Auto-capture (Laundry Mode) ─────────────────────────────────
    # Pipeline is a self-contained class in auto_capture.py.
    # Agent.py creates it with dependency injection and calls start()/stop().
    from auto_capture import AutoCapturePipeline

    _cv_warmup_in_progress = False
    _fashionclip_model = None
    video_frame_buffer: deque = deque(maxlen=10)  # Shared with manual capture path

    # ── Auto-capture pipeline instance ──────────────────────────────
    # Created after say() is defined (needs say as dependency)
    auto_pipeline: AutoCapturePipeline | None = None

    async def say(text: str):
        """Speak text using TTS"""
        nonlocal is_speaking, last_speech_end_time
        async with _state_lock:
            is_speaking = True
        logger.info(f"🤖 MIRA: {text}")

        try:
            with PerfTimer("tts_synthesize", user_id=user_id):
                first_frame = True
                async for output in tts.synthesize(text):
                    frame = output.frame
                    # On first frame, log the format for debugging
                    if first_frame:
                        logger.info(
                            f"🔊 TTS frame format: {frame.sample_rate}Hz, {frame.num_channels}ch"
                        )
                        first_frame = False
                    await audio_source.capture_frame(frame)
        except Exception as e:
            logger.error(f"❌ TTS error: {e}")
        finally:
            async with _state_lock:
                is_speaking = False
                last_speech_end_time = asyncio.get_event_loop().time()

    _HARD_TIMEOUT = 90  # seconds — if process_user_request hangs past this, bail gracefully (outfit generation takes ~60s)

    # Per-intent filler timing profiles.
    # tier1: grace period before first filler message
    # tier2_wait: how long to wait after tier 1 before tier 2 filler
    # tier3_wait: how long to wait after tier 2 before tier 3 filler
    # guard: pause before speaking to avoid "starts then immediately cuts off"
    _FILLER_SCHEDULES = {
        "generation": {
            "tier1": 0.4,
            "tier2_wait": 4.0,
            "tier3_wait": 5.0,
            "guard": 1.0,
        },
        "rating": {"tier1": 0.4, "tier2_wait": 3.0, "tier3_wait": 3.0, "guard": 1.0},
        "addition": {"tier1": 0.3, "tier2_wait": 2.0, "tier3_wait": 2.0, "guard": 1.0},
        "complementary": {
            "tier1": 0.4,
            "tier2_wait": 3.0,
            "tier3_wait": 4.0,
            "guard": 1.0,
        },
        "default": {"tier1": 0.4, "tier2_wait": 3.0, "tier3_wait": 4.0, "guard": 1.0},
    }

    async def run_with_progress(coro, intent="default"):
        """
        Run a coroutine with three-tier latency-masking progress messages
        and a hard timeout (_HARD_TIMEOUT seconds).

        Timing is intent-specific via _FILLER_SCHEDULES. Faster intents
        (rating, addition) get tighter tier spacing; slower intents
        (generation) get more room before escalating.

        Each tier has a guard period before speaking to prevent the jarring
        "starts then immediately cuts off" artifact.
        """
        from controller.eura_persona import get_progress_message

        schedule = _FILLER_SCHEDULES.get(intent, _FILLER_SCHEDULES["default"])
        tier1_grace = schedule["tier1"]
        tier2_wait = schedule["tier2_wait"]
        tier3_wait = schedule["tier3_wait"]
        guard = schedule["guard"]

        done = asyncio.Event()
        result_box = {}

        async def _run():
            try:
                result_box["value"] = await asyncio.wait_for(
                    coro, timeout=_HARD_TIMEOUT
                )
            except asyncio.TimeoutError:
                logger.error(f"process_user_request timed out after {_HARD_TIMEOUT}s")
                result_box["value"] = {
                    "response": "Sorry, I'm having trouble right now — can you try that again?",
                    "data": None,
                }
            except Exception as e:
                result_box["error"] = e
            finally:
                done.set()

        async def _progress():
            # Tier 1: Grace period — let fast operations skip filler entirely
            await asyncio.sleep(tier1_grace)

            if not done.is_set():
                msg = get_progress_message(intent, extended=False)
                await say(msg)

            # Tier 2: wait after tier 1 completes (say() blocks, so tier 1
            # speech duration is already accounted for)
            try:
                await asyncio.wait_for(done.wait(), timeout=tier2_wait)
                return
            except asyncio.TimeoutError:
                pass

            # Guard: if result arrives within guard period, skip tier 2 filler
            if not done.is_set():
                try:
                    await asyncio.wait_for(done.wait(), timeout=guard)
                    return
                except asyncio.TimeoutError:
                    pass

            if not done.is_set():
                msg2 = get_progress_message(intent, extended="mid")
                await say(msg2)

            # Tier 3: wait after tier 2 completes
            try:
                await asyncio.wait_for(done.wait(), timeout=tier3_wait)
                return
            except asyncio.TimeoutError:
                pass

            # Same guard before tier 3
            if not done.is_set():
                try:
                    await asyncio.wait_for(done.wait(), timeout=guard)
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
    logger.info(
        f"🎙️ Voice engines initialized in {asyncio.get_event_loop().time() - startup_t0:.2f}s"
    )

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
        BUFFER_SIZE = (
            75  # ~750ms of frames at 100fps - generous buffer for sentence starts
        )
        frame_buffer = deque(maxlen=BUFFER_SIZE)

        # Create tasks for audio feeding and VAD processing
        async def feed_audio():
            """Feed audio frames to VAD"""
            nonlocal frame_buffer, speech_frames
            try:
                async for event in audio_stream:
                    # Skip audio processing when user has muted their mic
                    if user_mic_muted:
                        continue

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
                                logger.info(
                                    "⏭️ Skipping - already processing previous request"
                                )
                                speech_frames.clear()
                                continue

                            if is_speaking:
                                logger.info("⏭️ Skipping - agent is speaking")
                                speech_frames.clear()
                                continue

                        # Skip if we're still in cooldown period after TTS
                        current_time = asyncio.get_event_loop().time()
                        if current_time - last_speech_end_time < TTS_COOLDOWN_SECONDS:
                            logger.info(
                                f"⏭️ Skipping - TTS cooldown ({TTS_COOLDOWN_SECONDS - (current_time - last_speech_end_time):.1f}s remaining)"
                            )
                            speech_frames.clear()
                            continue

                        # Skip if no frames collected
                        if not speech_frames:
                            logger.info("⚠️ No speech frames collected")
                            continue

                        # Skip if speech duration is too short (likely noise)
                        total_duration = sum(f.duration for f in speech_frames)
                        if total_duration < 0.4:  # Less than 400ms
                            logger.info(
                                f"⏭️ Skipping - speech too short ({total_duration:.2f}s)"
                            )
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
                                total_duration = sum(
                                    f.duration for f in frames_to_process
                                )
                                logger.info(
                                    f"📝 Transcribing {len(frames_to_process)} frames..."
                                )
                                logger.info(
                                    f"   Sample rate: {first_frame.sample_rate}, Channels: {first_frame.num_channels}"
                                )
                                logger.info(f"   Total duration: {total_duration:.2f}s")

                            # Use batch recognize() - creates fresh connection each time
                            # This is more reliable than streaming for our VAD-segmented approach
                            with PerfTimer("stt_recognize", user_id=user_id):
                                result = await stt.recognize(buffer=frames_to_process)

                            # Extract text from result
                            user_text = ""
                            if (
                                result
                                and result.alternatives
                                and len(result.alternatives) > 0
                            ):
                                alt = result.alternatives[0]
                                user_text = alt.text.strip()

                                # STT Confidence Filtering - ask user to repeat if confidence is low
                                confidence = getattr(alt, "confidence", 1.0) or 1.0
                                logger.info(f"   🎯 STT confidence: {confidence:.2f}")

                                if confidence < 0.65 and user_text:
                                    logger.info(
                                        f"⚠️ Low confidence ({confidence:.2f}) - asking user to repeat"
                                    )
                                    print(
                                        f"⚠️ Low confidence ({confidence:.2f}): '{user_text}'"
                                    )
                                    await say(
                                        "Sorry, I didn't catch that clearly. Could you repeat that?"
                                    )
                                    continue

                            if not user_text:
                                logger.info("⚠️ Empty transcription")
                                continue

                            logger.info(
                                f"🎤 USER: {user_text} (confidence: {confidence:.2f})"
                            )
                            print(f"\n{'=' * 60}")
                            print(f"🎤 USER SAID: {user_text}")
                            print(f"{'=' * 60}")

                            # Process with MIRA - include best available frame
                            best_frame = (
                                await _select_best_frame()
                                if video_frame_buffer
                                else latest_frame
                            )
                            if best_frame:
                                logger.info(
                                    f"📷 Including image context ({len(best_frame) / 1024:.1f} KB, buffer={len(video_frame_buffer)} frames)"
                                )
                                print(
                                    f"📷 Including image ({len(best_frame) / 1024:.1f} KB)"
                                )
                                # Store frame in session state so methods can access it
                                mira_controller.set_frame(best_frame)

                            print("🔄 Processing with MiraController...")

                            # Lightweight pre-classification for filler message selection
                            def _infer_filler_intent(text: str) -> str:
                                t = text.lower()
                                if any(
                                    kw in t
                                    for kw in (
                                        "outfit",
                                        "wear",
                                        "put together",
                                        "dress me",
                                        "style me",
                                        "what to wear",
                                        "what should i",
                                    )
                                ):
                                    return "generation"
                                if any(
                                    kw in t
                                    for kw in (
                                        "rate",
                                        "score",
                                        "how do i look",
                                        "what do you think",
                                        "thoughts on",
                                        "does this work",
                                        "does this look",
                                    )
                                ):
                                    return "rating"
                                if any(
                                    kw in t
                                    for kw in (
                                        "add",
                                        "save to",
                                        "put in closet",
                                        "save this",
                                    )
                                ):
                                    return "addition"
                                if any(
                                    kw in t
                                    for kw in (
                                        "match",
                                        "pair",
                                        "complement",
                                        "go with",
                                        "what goes",
                                    )
                                ):
                                    return "complementary"
                                return "default"

                            filler_intent = _infer_filler_intent(user_text)
                            # Process request with latency-masking progress messages
                            with PerfTimer("process_request_voice", user_id=user_id):
                                full_result = await run_with_progress(
                                    mira_controller.process_user_request(
                                        user_text, return_full_result=True
                                    ),
                                    intent=filler_intent,
                                )
                            print("✅ MiraController response received")

                            logger.info(
                                f"📋 Result type: {type(full_result)}, keys: {full_result.keys() if isinstance(full_result, dict) else 'N/A'}"
                            )

                            # Extract text response
                            if isinstance(full_result, dict):
                                response = full_result.get("response", str(full_result))

                                # Check if items were returned (outfit generation or complementary suggestions)
                                if "data" in full_result and full_result["data"]:
                                    outfit_data = full_result["data"]

                                    # Handle multiple responses (data is a list when multiple intents)
                                    # Find the first response with outfit items
                                    if isinstance(outfit_data, list):
                                        outfit_items = []
                                        for data_item in outfit_data:
                                            if data_item and isinstance(
                                                data_item, dict
                                            ):
                                                items = data_item.get(
                                                    "items", []
                                                ) or data_item.get("suggestions", [])
                                                if items:
                                                    outfit_items = items
                                                    outfit_data = data_item  # Use this for score/reasoning
                                                    break
                                    elif (
                                        isinstance(outfit_data, dict)
                                        and "outfits" in outfit_data
                                    ):
                                        # Multi-outfit response: {'outfits': [...], 'count': N}
                                        all_outfits = outfit_data.get("outfits", [])
                                        if all_outfits:
                                            # Use first outfit for outfit_items/outfit_data (backward compat for TTS)
                                            first_outfit = all_outfits[0]
                                            outfit_items = first_outfit.get(
                                                "items", []
                                            ) or first_outfit.get("suggestions", [])
                                            outfit_data = first_outfit
                                        else:
                                            outfit_items = []
                                    else:
                                        # Single response - handle both 'items' (outfit generation) and 'suggestions' (complementary)
                                        # Also check nested 'outfit' key (from _apply_item_swap responses)
                                        all_outfits = None
                                        outfit_items = outfit_data.get(
                                            "items", []
                                        ) or outfit_data.get("suggestions", [])
                                        if (
                                            not outfit_items
                                            and "outfit" in outfit_data
                                            and isinstance(outfit_data["outfit"], dict)
                                        ):
                                            outfit_items = outfit_data["outfit"].get(
                                                "items", []
                                            )

                                    # Send outfit images via data channel
                                    if outfit_items and ctx.room.local_participant:
                                        import io
                                        from PIL import Image
                                        import base64

                                        def _compress_items(items):
                                            """Compress outfit item images for data channel."""
                                            compressed = []
                                            for item in items:
                                                if "image_base64" not in item:
                                                    continue
                                                semantic_data = item.get(
                                                    "semantic_data", {}
                                                )
                                                display_name = semantic_data.get(
                                                    "display_name",
                                                    f"{item.get('color', '')} {item.get('category', 'item')}",
                                                ).strip()
                                                description = semantic_data.get(
                                                    "description", display_name
                                                ).strip()
                                                try:
                                                    img_data = base64.b64decode(
                                                        item["image_base64"]
                                                    )
                                                    img = Image.open(
                                                        io.BytesIO(img_data)
                                                    )
                                                    max_width = 500
                                                    if img.width > max_width:
                                                        ratio = max_width / img.width
                                                        img = img.resize(
                                                            (
                                                                max_width,
                                                                int(img.height * ratio),
                                                            ),
                                                            Image.Resampling.LANCZOS,
                                                        )
                                                    buf = io.BytesIO()
                                                    img.save(
                                                        buf,
                                                        format="JPEG",
                                                        quality=80,
                                                        optimize=True,
                                                        subsampling=0,
                                                    )
                                                    compressed_b64 = base64.b64encode(
                                                        buf.getvalue()
                                                    ).decode("utf-8")
                                                    logger.info(
                                                        f"   Compressed {display_name}: {len(item['image_base64']) / 1024:.1f}KB → {len(compressed_b64) / 1024:.1f}KB"
                                                    )
                                                except Exception as e:
                                                    logger.warning(
                                                        f"   Failed to compress {display_name}: {e}"
                                                    )
                                                    compressed_b64 = item[
                                                        "image_base64"
                                                    ]
                                                compressed.append(
                                                    {
                                                        "item_id": item.get("item_id"),
                                                        "category": item.get(
                                                            "category", "item"
                                                        ),
                                                        "color": item.get(
                                                            "color", "unknown"
                                                        ),
                                                        "display_name": display_name,
                                                        "description": description,
                                                        "image": compressed_b64,
                                                    }
                                                )
                                            return compressed

                                        async def _send_outfit(
                                            compressed_items,
                                            outfit_dict,
                                            outfit_index=0,
                                            total_outfits=1,
                                            label=None,
                                        ):
                                            """Send one outfit (header + items) via data channel."""
                                            header = {
                                                "type": "outfit_header",
                                                "total_items": len(compressed_items),
                                                "score": outfit_dict.get("score", 0)
                                                if isinstance(outfit_dict, dict)
                                                else 0,
                                                "outfit_index": outfit_index,
                                                "total_outfits": total_outfits,
                                            }
                                            if label:
                                                header["label"] = label
                                                header["reasoning"] = (
                                                    outfit_dict.get("reasoning", "")
                                                    if isinstance(outfit_dict, dict)
                                                    else ""
                                                )
                                            try:
                                                await ctx.room.local_participant.publish_data(
                                                    json.dumps(header).encode("utf-8"),
                                                    reliable=True,
                                                    topic="outfit_images",
                                                )
                                                logger.info(
                                                    f"   ✓ Sent header (outfit {outfit_index + 1}/{total_outfits})"
                                                )
                                            except Exception as e:
                                                logger.warning(
                                                    f"   ⚠️ Failed to send header: {e}"
                                                )
                                            await asyncio.sleep(0.05)
                                            sent = 0
                                            for idx, item in enumerate(
                                                compressed_items
                                            ):
                                                item_payload = {
                                                    "type": "outfit_item",
                                                    "index": idx,
                                                    "total": len(compressed_items),
                                                    "item_id": item.get("item_id"),
                                                    "category": item.get(
                                                        "category", "unknown"
                                                    ),
                                                    "color": item.get(
                                                        "color", "unknown"
                                                    ),
                                                    "display_name": item.get(
                                                        "display_name", ""
                                                    ),
                                                    "description": item.get(
                                                        "description", ""
                                                    ),
                                                    "image": item["image"],
                                                    "score": outfit_dict.get("score", 0)
                                                    if isinstance(outfit_dict, dict)
                                                    else 0,
                                                    "reasoning": outfit_dict.get(
                                                        "reasoning", ""
                                                    )
                                                    if isinstance(outfit_dict, dict)
                                                    else "",
                                                    "outfit_index": outfit_index,
                                                }
                                                try:
                                                    await ctx.room.local_participant.publish_data(
                                                        json.dumps(item_payload).encode(
                                                            "utf-8"
                                                        ),
                                                        reliable=True,
                                                        topic="outfit_images",
                                                    )
                                                    sent += 1
                                                    await asyncio.sleep(0.01)
                                                except Exception as e:
                                                    logger.warning(
                                                        f"   ⚠️ Error sending item {idx + 1}: {e}"
                                                    )
                                            logger.info(
                                                f"   ✅ Sent {sent}/{len(compressed_items)} items for outfit {outfit_index + 1}"
                                            )
                                            return sent

                                        try:
                                            if all_outfits and len(all_outfits) > 1:
                                                # Multi-outfit: send each outfit sequentially
                                                labels = [
                                                    "Option A",
                                                    "Option B",
                                                    "Option C",
                                                    "Option D",
                                                    "Option E",
                                                ]
                                                total = len(all_outfits)
                                                logger.info(
                                                    f"🎨 Sending {total} outfits to client"
                                                )
                                                total_sent = 0
                                                for oi, outfit in enumerate(
                                                    all_outfits
                                                ):
                                                    items = outfit.get(
                                                        "items", []
                                                    ) or outfit.get("suggestions", [])
                                                    compressed = (
                                                        await asyncio.to_thread(
                                                            _compress_items, items
                                                        )
                                                    )
                                                    if compressed:
                                                        sent = await _send_outfit(
                                                            compressed,
                                                            outfit,
                                                            outfit_index=oi,
                                                            total_outfits=total,
                                                            label=labels[oi]
                                                            if oi < len(labels)
                                                            else f"Option {oi + 1}",
                                                        )
                                                        total_sent += sent
                                                    if oi < total - 1:
                                                        await asyncio.sleep(0.05)
                                                logger.info(
                                                    f"✅ Sent {total} outfits ({total_sent} total items) to client"
                                                )
                                            else:
                                                # Single outfit
                                                compressed = await asyncio.to_thread(
                                                    _compress_items, outfit_items
                                                )
                                                logger.info(
                                                    f"🎨 Sending outfit images to client ({len(compressed)} items)"
                                                )
                                                await _send_outfit(
                                                    compressed, outfit_data
                                                )
                                                logger.info(
                                                    f"✅ Sent {len(compressed)} items to client"
                                                )
                                        except Exception as e:
                                            logger.warning(
                                                f"⚠️ Could not send outfit images via data channel: {e}"
                                            )
                                            logger.info(
                                                "💡 Images will be available in the response data structure"
                                            )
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
            await asyncio.gather(feed_audio(), process_vad_events())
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
                            logger.info(
                                f"📐 Frame {frame_count}: Incoming resolution {width}x{height}"
                            )

                        # Get raw bytes from buffer — must happen here (buffer ref is not thread-safe)
                        rgba_raw = bytes(rgba_buffer.data)

                    except Exception as conv_error:
                        logger.error(f"❌ Frame conversion error: {conv_error}")
                        continue

                    def _convert_frame_sync(rgba_raw, width, height):
                        rgba_data = np.frombuffer(rgba_raw, dtype=np.uint8)
                        rgb_frame = rgba_data.reshape((height, width, 4))[:, :, :3]
                        img = Image.fromarray(rgb_frame.astype("uint8"), "RGB")
                        img.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
                        buf = io.BytesIO()
                        img.save(buf, format="JPEG", quality=92)
                        return buf.getvalue()

                    frame_bytes = await asyncio.to_thread(
                        _convert_frame_sync, rgba_raw, width, height
                    )

                    # Update latest frame and rolling buffer
                    latest_frame = frame_bytes
                    video_frame_buffer.append((frame_bytes, time.monotonic()))
                    # Feed auto-capture pipeline
                    auto_pipeline.feed_frame(frame_bytes)

                    # Log every 10th capture (every ~10 seconds) to avoid spam
                    if (frame_count // 30) % 10 == 0:
                        logger.info(
                            f"📸 Video frame captured ({len(frame_bytes) / 1024:.1f} KB)"
                        )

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
            logger.info(
                f"🧹 Cancelled {len(tasks)} stream task(s) for {participant.identity}"
            )
        # Stop auto-capture if running — no point processing stale frames
        if auto_pipeline.enabled:
            logger.info("🛑 Stopping auto-capture due to participant disconnect")
            auto_pipeline.stop()
        # Clear video buffer so no stale frames linger
        video_frame_buffer.clear()
        nonlocal latest_frame
        latest_frame = None

    @ctx.room.on("track_unsubscribed")
    def on_track_unsubscribed(
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ):
        if track.kind == rtc.TrackKind.KIND_VIDEO:
            logger.info(f"📹 Video track unsubscribed from {participant.identity}")
            print(f"📹 VIDEO TRACK LOST from {participant.identity}", flush=True)
        elif track.kind == rtc.TrackKind.KIND_AUDIO:
            logger.info(f"🎤 Audio track unsubscribed from {participant.identity}")
            print(f"🎤 AUDIO TRACK LOST from {participant.identity}", flush=True)

    # Handle incoming audio and video tracks
    @ctx.room.on("track_subscribed")
    def on_track_subscribed(
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ):
        print(
            f"🔍 TRACK SUBSCRIBED: {track.kind} from {participant.identity}", flush=True
        )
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
    def on_track_published(
        publication: rtc.RemoteTrackPublication, participant: rtc.RemoteParticipant
    ):
        print(
            f"📡 TRACK PUBLISHED: {publication.kind} from {participant.identity}",
            flush=True,
        )
        logger.info(
            f"📡 Track published: {publication.kind} from {participant.identity}"
        )

    @ctx.room.on("track_unpublished")
    def on_track_unpublished(
        publication: rtc.RemoteTrackPublication, participant: rtc.RemoteParticipant
    ):
        print(
            f"📡❌ TRACK UNPUBLISHED: {publication.kind} from {participant.identity}",
            flush=True,
        )
        logger.info(
            f"📡 Track unpublished: {publication.kind} from {participant.identity}"
        )

    # Check for already-subscribed tracks (if client joined before agent)
    for participant_id, remote_participant in ctx.room.remote_participants.items():
        for track_publication in remote_participant.track_publications.values():
            if track_publication.subscribed and track_publication.track:
                track = track_publication.track
                if track.kind == rtc.TrackKind.KIND_AUDIO:
                    logger.info(
                        f"🎤 Found existing audio track from {remote_participant.identity}"
                    )
                    task = asyncio.create_task(process_audio(track))
                    _participant_tasks.setdefault(
                        remote_participant.identity, []
                    ).append(task)
                elif track.kind == rtc.TrackKind.KIND_VIDEO:
                    logger.info(
                        f"📹 Found existing video track from {remote_participant.identity}"
                    )
                    task = asyncio.create_task(process_video(track))
                    _participant_tasks.setdefault(
                        remote_participant.identity, []
                    ).append(task)

    # ── Best-frame selection for voice mode ─────────────────────────
    from auto_capture import grade_frame as _grade_frame

    async def _select_best_frame() -> bytes | None:
        """Pick the best frame from the buffer for voice-mode image context."""
        if not video_frame_buffer:
            return latest_frame

        def _pick():
            now = time.monotonic()
            frames = list(video_frame_buffer)
            best, best_score = None, -1.0
            for jpeg, ts in frames:
                if now - ts > 2.0:
                    continue
                score = _grade_frame(jpeg)
                if score > best_score:
                    best_score = score
                    best = jpeg
            return best

        return await asyncio.to_thread(_pick) or latest_frame

    # ── Auto-capture pipeline setup ──────────────────────────────────
    async def _publish_data_reliable(data: bytes):
        """Publish data to frontend via LiveKit data channel."""
        await ctx.room.local_participant.publish_data(
            data, reliable=True, topic="mira_data"
        )

    async def _warmup_cv_models():
        """Pre-load FASHN segmentor + FashionCLIP so first auto-capture is fast."""
        nonlocal _cv_warmup_in_progress
        if _cv_warmup_in_progress:
            return
        _cv_warmup_in_progress = True
        try:

            def _load():
                from services.computer_vision.clothing_segmentor_fashn import (
                    FashnSegmentor,
                    SegFormerB2Segmentor,
                )
                from services.computer_vision.fashion_clip import (
                    _get_model_and_tokenizer,
                )
                from utils.config import get_cv_config

                if mira_controller.clothing_segmentor is None:
                    cv_config = get_cv_config()
                    model_name = cv_config["segmentation_model"]
                    logger.info(
                        f"🔥 Warming up {model_name} segmentor for auto mode..."
                    )
                    if model_name == "fashn":
                        mira_controller.clothing_segmentor = FashnSegmentor()
                        mira_controller.fallback_segmentor = SegFormerB2Segmentor()
                    else:
                        mira_controller.clothing_segmentor = SegFormerB2Segmentor()
                        mira_controller.fallback_segmentor = None
                if _fashionclip_model is None:
                    logger.info("🔥 Warming up FashionCLIP for semantic dedup...")
                    _get_model_and_tokenizer()

            await asyncio.to_thread(_load)
            logger.info("✅ CV models + FashionCLIP warmed up")
        except Exception as e:
            logger.warning(f"⚠️ CV model warmup failed: {e}")
        finally:
            _cv_warmup_in_progress = False

    def _get_segmentor():
        """Return (segmentor, fallback) from mira_controller."""
        return mira_controller.clothing_segmentor, mira_controller.fallback_segmentor

    auto_pipeline = AutoCapturePipeline(
        publish_reliable=_publish_data_reliable,
        say=say,
    )

    # Handle data channel messages (camera frames)
    @ctx.room.on("data_received")
    def on_data_received(data: rtc.DataPacket):
        asyncio.create_task(handle_data(data))

    async def handle_data(data: rtc.DataPacket):
        """Process incoming data (camera frames, uploads, auto-mode toggle)"""
        try:
            # Check if it's a camera frame
            topic = data.topic if hasattr(data, "topic") else None

            if topic == "camera_frame":
                nonlocal latest_frame
                frame_bytes = bytes(data.data)
                latest_frame = frame_bytes
                video_frame_buffer.append((frame_bytes, time.monotonic()))
                # Feed auto-capture pipeline
                auto_pipeline.feed_frame(frame_bytes)

            elif topic == "add_to_closet":
                # User uploaded image to add to closet
                image_bytes = bytes(data.data)
                logger.info(
                    f"👕 Received upload for closet ({len(image_bytes) / 1024:.1f} KB)"
                )

                try:
                    result = await run_with_progress(
                        mira_controller.add_item_from_upload(image_bytes),
                        intent="addition",
                    )

                    if result.get("error"):
                        await say(
                            result.get(
                                "response", "Sorry, I couldn't process that image."
                            )
                        )
                        logger.warning(f"⚠️ Upload failed: {result.get('error')}")
                    else:
                        item_name = result.get("display_name", "item")
                        item_color = result.get("color", "")
                        response = f"Perfect! I've added the {item_color} {item_name} to your closet."
                        await say(response)
                        logger.info(
                            f"✅ Added to closet: {item_name} (ID: {result['item_id']})"
                        )

                except Exception as e:
                    logger.error(f"❌ Failed to add item: {e}")
                    await say(
                        "Sorry, I had trouble processing that image. Could you try again with a clearer photo?"
                    )

            elif topic == "add_to_context":
                # User uploaded reference image for comparison/inspiration
                image_bytes = bytes(data.data)
                logger.info(
                    f"📌 Received reference image ({len(image_bytes) / 1024:.1f} KB)"
                )

                await say("Let me take a look at this...")

                try:
                    result = await mira_controller.add_reference_image(image_bytes)

                    if result["success"]:
                        # Successful classification - give smart feedback
                        message = result["message"]

                        # Add usage hints based on type
                        if result["type"] == "outfit":
                            message += " You can ask me to compare your outfit to this, or recreate a similar look."
                        elif result["type"] == "inspiration":
                            message += " Ask me to match this vibe or find similar items in your closet."
                        elif result["type"] == "location":
                            message += (
                                " I can help you plan outfits for this destination!"
                            )
                        elif result["type"] == "item":
                            message += " I can help you find similar pieces or style this with your closet."

                        await say(message)
                        logger.info(
                            f"✅ Reference added: {result['type']} - {result['description']}"
                        )
                    else:
                        # Low confidence or unknown type
                        await say(result["message"])
                        logger.warning(
                            f"⚠️ Reference not usable: {result['type']} (confidence={result['confidence']:.2f})"
                        )

                except Exception as e:
                    logger.error(f"❌ Failed to add reference: {e}")
                    await say(
                        "Sorry, I couldn't process that reference image. Try uploading an outfit photo or style inspiration."
                    )

            elif topic == "visualize_outfit":
                # User requested outfit visualization
                try:
                    payload = json.loads(data.data.decode("utf-8"))
                    item_ids = payload.get("item_ids", [])
                    mannequin_gender = payload.get("mannequin_gender", "male")

                    logger.info(
                        f"🎨 Visualization request: {len(item_ids)} items, gender={mannequin_gender}"
                    )

                    if not item_ids:
                        logger.warning("⚠️ No item IDs provided for visualization")
                        error_response = json.dumps(
                            {
                                "type": "visualization_result",
                                "success": False,
                                "error": "No items provided",
                            }
                        )
                        await ctx.room.local_participant.publish_data(
                            error_response.encode("utf-8"),
                            reliable=True,
                            topic="visualization_result",
                        )
                        return

                    # Import visualization method
                    import sys
                    from pathlib import Path

                    sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
                    from methods.visualization import visualize_outfit as viz_outfit

                    # Fetch cutout images (transparent PNGs) from database for each item
                    garment_images = []
                    for item_id in item_ids:
                        try:
                            # Fetch item metadata to get category
                            from methods.retrieval import get_item_by_id

                            item = get_item_by_id(
                                item_id, include_image=False, include_embedding=False
                            )
                            if not item:
                                logger.warning(f"⚠️ Item not found: {item_id[:8]}")
                                continue

                            # Fetch cutout image (transparent PNG) from database
                            cutout_data = mira_controller.db.get_item_image(item_id)
                            if not cutout_data:
                                logger.warning(f"⚠️ No cutout found for {item_id[:8]}")
                                continue

                            # Convert to base64
                            cutout_b64 = base64.b64encode(cutout_data).decode("utf-8")

                            garment_images.append(
                                {
                                    "image": cutout_b64,
                                    "category": item.get("category", "garment"),
                                }
                            )

                            logger.info(
                                f"   ✓ Loaded cutout for {item.get('category', 'garment')}: {len(cutout_data) / 1024:.1f}KB"
                            )
                        except Exception as e:
                            logger.warning(
                                f"   Failed to load cutout for {item_id[:8]}: {e}"
                            )
                            continue

                    if not garment_images:
                        logger.error(
                            "❌ No valid cutout images found for visualization"
                        )
                        error_response = json.dumps(
                            {
                                "type": "visualization_result",
                                "success": False,
                                "error": "No cutout images available. Items may be missing from database.",
                            }
                        )
                        await ctx.room.local_participant.publish_data(
                            error_response.encode("utf-8"),
                            reliable=True,
                            topic="visualization_result",
                        )
                        return

                    logger.info("🎨 Calling visualization service...")
                    result = viz_outfit(
                        garment_images=garment_images, mannequin_gender=mannequin_gender
                    )

                    if result["success"]:
                        original_size = len(result["image"])
                        logger.info(
                            f"✅ Visualization successful: {original_size} bytes"
                        )

                        # Compress the image for data channel (LiveKit has ~64KB limit per message)
                        # But reliable messages can be larger, so we target ~500KB max
                        try:
                            import io
                            from PIL import Image

                            # Decode base64 image
                            img_data = base64.b64decode(result["image"])
                            img = Image.open(io.BytesIO(img_data))

                            # Resize if too large (max 700px for data channel safety)
                            max_width = 700
                            if img.width > max_width:
                                ratio = max_width / img.width
                                new_size = (max_width, int(img.height * ratio))
                                img = img.resize(new_size, Image.Resampling.LANCZOS)
                                logger.info(f"   Resized: {img.width}x{img.height}")

                            # Convert to RGB if needed (for JPEG)
                            if img.mode in ("RGBA", "P"):
                                img = img.convert("RGB")

                            # Compress as JPEG with good quality
                            buffer = io.BytesIO()
                            img.save(
                                buffer,
                                format="JPEG",
                                quality=75,
                                optimize=True,
                                subsampling=0,
                            )
                            compressed_b64 = base64.b64encode(buffer.getvalue()).decode(
                                "utf-8"
                            )

                            logger.info(
                                f"   Compressed: {original_size / 1024:.1f}KB → {len(compressed_b64) / 1024:.1f}KB"
                            )

                            # Send visualization result via data channel
                            viz_response = json.dumps(
                                {
                                    "type": "visualization_result",
                                    "success": True,
                                    "image": compressed_b64,
                                }
                            )
                        except Exception as compress_error:
                            logger.warning(
                                f"   Compression failed, sending original: {compress_error}"
                            )
                            viz_response = json.dumps(
                                {
                                    "type": "visualization_result",
                                    "success": True,
                                    "image": result["image"],
                                }
                            )

                        await ctx.room.local_participant.publish_data(
                            viz_response.encode("utf-8"),
                            reliable=True,
                            topic="visualization_result",
                        )
                        logger.info("📤 Sent visualization to client")
                    else:
                        logger.error(f"❌ Visualization failed: {result.get('error')}")
                        error_response = json.dumps(
                            {
                                "type": "visualization_result",
                                "success": False,
                                "error": result.get("error", "Unknown error"),
                            }
                        )
                        await ctx.room.local_participant.publish_data(
                            error_response.encode("utf-8"),
                            reliable=True,
                            topic="visualization_result",
                        )

                except Exception as e:
                    logger.error(f"❌ Visualization error: {e}")
                    import traceback

                    traceback.print_exc()
                    error_response = json.dumps(
                        {
                            "type": "visualization_result",
                            "success": False,
                            "error": str(e),
                        }
                    )
                    await ctx.room.local_participant.publish_data(
                        error_response.encode("utf-8"),
                        reliable=True,
                        topic="visualization_result",
                    )

            elif topic == "mic_muted":
                nonlocal user_mic_muted
                try:
                    payload = json.loads(data.data.decode("utf-8"))
                    user_mic_muted = bool(payload.get("muted", False))
                    logger.info(
                        f"🎤 User mic {'muted' if user_mic_muted else 'unmuted'}"
                    )
                except Exception as e:
                    logger.warning(f"Failed to parse mic_muted payload: {e}")

            elif topic == "auto_mode":
                # Toggle auto-capture mode from frontend
                try:
                    payload = json.loads(data.data.decode("utf-8"))
                    enabled = payload.get("enabled", False)
                    logger.info(
                        f"{'🟢' if enabled else '🔴'} Auto-capture mode: {'ON' if enabled else 'OFF'}"
                    )

                    if enabled and not auto_pipeline.enabled:
                        await auto_pipeline.start()
                        # Only announce if Eura is not mid-speech — avoid interrupting
                        # an in-progress response. The UI toggle is confirmation enough
                        # when the user activates auto mode during conversation.
                        if not is_speaking:
                            asyncio.create_task(
                                say("Auto mode on. Hold up your items one at a time.")
                            )
                    elif not enabled and auto_pipeline.enabled:
                        auto_pipeline.stop()
                        # Summary is spoken by pipeline's finally block
                except Exception as e:
                    logger.error(f"❌ Auto-mode toggle error: {e}")

            else:
                # Regular text message
                message = data.data.decode("utf-8")
                logger.info(f"💬 Received text: {message}")

        except Exception as e:
            logger.error(f"❌ Data processing error: {e}")
            import traceback

            traceback.print_exc()

    logger.info("✅ Voice agent ready!")

    # Notify frontend that the agent is fully initialized and ready for data messages
    try:
        ready_signal = json.dumps({"type": "agent_ready"})
        await ctx.room.local_participant.publish_data(
            ready_signal.encode("utf-8"), reliable=True
        )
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

    print("\n" + "=" * 70, flush=True)
    print("🎙️ STARTING MIRA VOICE AGENT", flush=True)
    print(f"LiveKit URL: {os.getenv('LIVEKIT_URL')}", flush=True)
    print("=" * 70 + "\n", flush=True)

    # Verify environment variables
    required_vars = [
        "LIVEKIT_URL",
        "LIVEKIT_API_KEY",
        "LIVEKIT_API_SECRET",
        "DEEPGRAM_API_KEY",
        "OPENAI_API_KEY",
    ]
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
