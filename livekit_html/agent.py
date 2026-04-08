#!/usr/bin/env python3
"""
MIRA Voice Agent with Deepgram STT and OpenAI TTS
Based on working text-only agent
"""

import os
import sys
import asyncio
import logging
import warnings
import threading
from pathlib import Path
from dotenv import load_dotenv
import base64
import json
import io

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
    print(f"🚀 NEW SESSION - Room: {ctx.room.name}", flush=True)
    print(f"{'=' * 70}\n", flush=True)

    # Connect to the room (subscribe to both audio and video)
    await ctx.connect(auto_subscribe=AutoSubscribe.SUBSCRIBE_ALL)

    # Wait for the first participant
    print("⏳ Waiting for participant to join...", flush=True)
    participant = await ctx.wait_for_participant()

    print(f"\n{'=' * 70}", flush=True)
    print(f"✅ CONNECTED! User: {participant.identity}", flush=True)
    print(f"{'=' * 70}\n", flush=True)

    # Extract user_id from participant identity (format: "user-{uuid}")
    try:
        if participant.identity.startswith("user-"):
            user_id = participant.identity.split("user-", 1)[1]
            print(f"✓ Extracted user_id: {user_id}", flush=True)
            logger.info(f"✓ Extracted user_id from participant: {user_id}")
        else:
            # Fallback for unexpected identity format
            logger.warning(
                f"Unexpected participant identity format: {participant.identity}. "
                "Using test user as fallback."
            )
            user_id = "e3434a00-7195-4a88-b7d0-4ca6874431c9"
            print(f"⚠️  Using fallback user_id: {user_id}", flush=True)
    except Exception as e:
        logger.error(f"Failed to extract user_id: {e}. Using test user as fallback.")
        user_id = "e3434a00-7195-4a88-b7d0-4ca6874431c9"
        print(f"⚠️  Error extracting user_id, using fallback: {user_id}", flush=True)

    # Initialize MIRA controller for this specific user
    print(f"🔧 Initializing MiraController for user: {user_id}...", flush=True)
    mira_controller = MiraController(user_id=user_id)
    print("✅ MiraController initialized", flush=True)
    logger.info(f"✅ MiraController initialized for user: {user_id}")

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
    # Tune VAD like Siri/ChatGPT voice mode:
    # - Sensitive enough to catch short words ("thanks", "bye", "yes")
    # - But waits long enough for natural pauses/stutters before processing
    vad = silero.VAD.load(
        min_speech_duration=0.55,  # 550ms - filters noise but keeps "yes"/"no"
        min_silence_duration=0.8,  # Wait 800ms of silence - allows for stutters/pauses
        prefix_padding_duration=0.4,  # 400ms padding to catch soft sentence starts
        activation_threshold=0.4,  # Balanced - catches soft speech but not background noise
    )
    logger.info("🎙️ Voice engines initialized")

    # Warm up Deepgram STT connection to avoid cold start delay
    # This pre-establishes the connection so first real transcription is fast
    logger.info("🔥 Warming up Deepgram STT connection...")
    try:
        # Create a minimal silent audio frame for warmup
        import numpy as np

        warmup_samples = np.zeros(4800, dtype=np.int16)  # 100ms of silence at 48kHz
        warmup_frame = rtc.AudioFrame(
            data=warmup_samples.tobytes(),
            sample_rate=48000,
            num_channels=1,
            samples_per_channel=4800,
        )
        await stt.recognize(buffer=[warmup_frame])
        logger.info("✅ Deepgram STT warmed up")
    except Exception as e:
        logger.warning(f"⚠️ STT warmup failed (will work on first real request): {e}")

    # Create audio source for TTS output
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
    TTS_COOLDOWN_SECONDS = 0.8  # Wait 800ms after TTS before processing speech

    # Store latest camera frame
    latest_frame = None

    async def say(text: str):
        """Speak text using TTS"""
        nonlocal is_speaking, last_speech_end_time
        is_speaking = True
        logger.info(f"🤖 MIRA: {text}")

        try:
            async for output in tts.synthesize(text):
                await audio_source.capture_frame(output.frame)
        except Exception as e:
            logger.error(f"❌ TTS error: {e}")
        finally:
            is_speaking = False
            last_speech_end_time = asyncio.get_event_loop().time()

    # Send greeting
    await say(
        "Hi! I'm MIRA, your personal fashion assistant. You can speak to me or capture an image for visual analysis!"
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
        frame_buffer = []
        BUFFER_SIZE = (
            75  # ~750ms of frames at 100fps - generous buffer for sentence starts
        )

        # Create tasks for audio feeding and VAD processing
        async def feed_audio():
            """Feed audio frames to VAD"""
            nonlocal frame_buffer, speech_frames
            try:
                async for event in audio_stream:
                    vad_stream.push_frame(event.frame)

                    # Always keep a rolling buffer of recent frames
                    frame_buffer.append(event.frame)
                    if len(frame_buffer) > BUFFER_SIZE:
                        frame_buffer.pop(0)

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
                        is_collecting = True
                        # Prepend buffered frames to capture speech onset
                        speech_frames.clear()
                        speech_frames.extend(frame_buffer.copy())
                        logger.info(f"   📦 Pre-buffered {len(frame_buffer)} frames")

                    elif event.type == agents_vad.VADEventType.END_OF_SPEECH:
                        logger.info("🛑 Speech ended")

                        if not is_collecting:
                            continue

                        is_collecting = False

                        # Skip if already processing a previous request (prevents duplicates)
                        if is_processing:
                            logger.info(
                                "⏭️ Skipping - already processing previous request"
                            )
                            speech_frames.clear()
                            continue

                        # Skip if agent is currently speaking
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
                            stt_start = asyncio.get_event_loop().time()
                            result = await stt.recognize(buffer=frames_to_process)
                            stt_duration = asyncio.get_event_loop().time() - stt_start
                            logger.info(f"   ⏱️ Deepgram STT took {stt_duration:.2f}s")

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

                            # Process with MIRA - include latest frame if available
                            if latest_frame:
                                logger.info(
                                    f"📷 Including image context ({len(latest_frame) / 1024:.1f} KB)"
                                )
                                print(
                                    f"📷 Including image ({len(latest_frame) / 1024:.1f} KB)"
                                )
                                # Store frame in session state so methods can access it
                                mira_controller.set_frame(latest_frame)

                            print("🔄 Processing with MiraController...")
                            # Process request with 30s hard timeout
                            try:
                                full_result = await asyncio.wait_for(
                                    mira_controller.process_user_request(
                                        user_text, return_full_result=True
                                    ),
                                    timeout=30,
                                )
                            except asyncio.TimeoutError:
                                logger.error("process_user_request timed out after 30s")
                                full_result = {
                                    "response": "Sorry, I'm having trouble right now — can you try that again?",
                                    "data": None,
                                }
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
                                    else:
                                        # Single response - handle both 'items' (outfit generation) and 'suggestions' (complementary)
                                        outfit_items = outfit_data.get(
                                            "items", []
                                        ) or outfit_data.get("suggestions", [])

                                    # Send outfit images to HTML via data channel
                                    if outfit_items:
                                        logger.info(
                                            f"🎨 Preparing to send {len(outfit_items)} items to client"
                                        )

                                        try:
                                            if not ctx.room.local_participant:
                                                logger.warning(
                                                    "⚠️ No local participant - skipping"
                                                )
                                                continue

                                            # Log layer structure for diagnostics
                                            layer_summary = [
                                                {
                                                    "category": it.get("category"),
                                                    "layer_position": it.get(
                                                        "layer_position"
                                                    )
                                                    or it.get("layerPosition"),
                                                    "layer_role": it.get("layer_role")
                                                    or it.get("layerRole"),
                                                }
                                                for it in outfit_items
                                            ]
                                            logger.info(
                                                f"🗂️ Outfit layer structure: {layer_summary}"
                                            )
                                            gaps = (
                                                outfit_data.get("gapsDetected", [])
                                                or outfit_data.get("gaps_detected", [])
                                                if isinstance(outfit_data, dict)
                                                else []
                                            )
                                            if gaps:
                                                logger.info(f"⚠️ Gap signals: {gaps}")

                                            # Send header notification first
                                            notification = {
                                                "type": "outfit_ready",
                                                "item_count": len(outfit_items),
                                                "score": outfit_data.get("score", 0)
                                                if isinstance(outfit_data, dict)
                                                else 0,
                                                "layer_roles": outfit_data.get(
                                                    "layerRoles", {}
                                                )
                                                if isinstance(outfit_data, dict)
                                                else {},
                                                "gaps_detected": gaps,
                                            }

                                            try:
                                                await asyncio.wait_for(
                                                    ctx.room.local_participant.publish_data(
                                                        json.dumps(notification).encode(
                                                            "utf-8"
                                                        ),
                                                        reliable=True,
                                                        topic="outfit_notification",
                                                    ),
                                                    timeout=2.0,
                                                )
                                                logger.info(
                                                    f"✓ Sent header for {len(outfit_items)} items"
                                                )
                                            except Exception as e:
                                                logger.warning(f"⚠️ Header failed: {e}")

                                            # Send images one at a time with compression and delays
                                            for idx, item in enumerate(outfit_items):
                                                try:
                                                    # Compress image
                                                    import io
                                                    from PIL import Image
                                                    import base64

                                                    # Try inline base64 first; fall back to DB fetch
                                                    if (
                                                        "image_base64" in item
                                                        and item["image_base64"]
                                                    ):
                                                        img_data = base64.b64decode(
                                                            item["image_base64"]
                                                        )
                                                    else:
                                                        item_id = item.get(
                                                            "item_id"
                                                        ) or item.get("id")
                                                        if not item_id:
                                                            logger.warning(
                                                                f"   ⚠️ Item {idx + 1} has no item_id, skipping"
                                                            )
                                                            continue
                                                        db_img = mira_controller.db.get_item_image(
                                                            item_id
                                                        )
                                                        if not db_img:
                                                            logger.warning(
                                                                f"   ⚠️ No image in DB for item {str(item_id)[:8]}, skipping"
                                                            )
                                                            continue
                                                        img_data = db_img
                                                        logger.info(
                                                            f"   📥 Fetched image from DB for item {str(item_id)[:8]} ({len(img_data) / 1024:.1f} KB)"
                                                        )

                                                    if not img_data:
                                                        continue
                                                    img = Image.open(
                                                        io.BytesIO(img_data)
                                                    )

                                                    # AGGRESSIVE resize for testing: 150px width
                                                    max_width = 150
                                                    if img.width > max_width:
                                                        ratio = max_width / img.width
                                                        new_size = (
                                                            max_width,
                                                            int(img.height * ratio),
                                                        )
                                                        img = img.resize(
                                                            new_size,
                                                            Image.Resampling.LANCZOS,
                                                        )

                                                    # Convert RGBA to RGB for JPEG compatibility
                                                    if img.mode in ("RGBA", "P", "LA"):
                                                        # Convert to RGBA first if needed
                                                        if img.mode != "RGBA":
                                                            img = img.convert("RGBA")

                                                        # Extract and scale alpha channel (0-1 range to 0-255)
                                                        import numpy as np

                                                        arr = np.array(img)
                                                        alpha = arr[:, :, 3]

                                                        # Scale alpha if it's in 0-1 range (not 0-255)
                                                        if alpha.max() <= 1:
                                                            alpha = (
                                                                alpha * 255
                                                            ).astype(np.uint8)
                                                            arr[:, :, 3] = alpha
                                                            img = Image.fromarray(
                                                                arr, "RGBA"
                                                            )

                                                        # Create white background and composite
                                                        background = Image.new(
                                                            "RGB",
                                                            img.size,
                                                            (255, 255, 255),
                                                        )
                                                        background.paste(
                                                            img, (0, 0), img
                                                        )
                                                        img = background

                                                    buffer = io.BytesIO()
                                                    # AGGRESSIVE quality for testing: 35
                                                    img.save(
                                                        buffer,
                                                        format="JPEG",
                                                        quality=35,
                                                        optimize=True,
                                                    )
                                                    compressed_b64 = base64.b64encode(
                                                        buffer.getvalue()
                                                    ).decode("utf-8")

                                                    semantic = item.get(
                                                        "semantic_data", {}
                                                    )
                                                    image_msg = {
                                                        "type": "outfit_image",
                                                        "index": idx,
                                                        "total": len(outfit_items),
                                                        "item_id": item.get("item_id")
                                                        or item.get("id"),
                                                        "category": item.get(
                                                            "category", "unknown"
                                                        ),
                                                        "display_name": semantic.get(
                                                            "display_name", ""
                                                        )
                                                        or item.get("name", ""),
                                                        "layer_position": item.get(
                                                            "layer_position"
                                                        )
                                                        or item.get("layerPosition"),
                                                        "layer_role": item.get(
                                                            "layer_role"
                                                        )
                                                        or item.get("layerRole"),
                                                        "image": compressed_b64,
                                                    }
                                                    logger.info(
                                                        f"   📤 Item {idx + 1}: {image_msg['category']} | layer={image_msg['layer_position']} | role={image_msg['layer_role']}"
                                                    )

                                                    # Send with reliable mode and longer timeout
                                                    try:
                                                        await asyncio.wait_for(
                                                            ctx.room.local_participant.publish_data(
                                                                json.dumps(
                                                                    image_msg
                                                                ).encode("utf-8"),
                                                                reliable=True,
                                                                topic="outfit_notification",
                                                            ),
                                                            timeout=5.0,
                                                        )
                                                        logger.info(
                                                            f"   ✓ Sent image {idx + 1}/{len(outfit_items)}"
                                                        )
                                                    except Exception as send_err:
                                                        logger.warning(
                                                            f"   ⚠️ Image {idx + 1} failed: {send_err}"
                                                        )

                                                    # Delay between sends to avoid overwhelming connection
                                                    await asyncio.sleep(0.15)

                                                except Exception as proc_err:
                                                    logger.warning(
                                                        f"   ⚠️ Failed to process image {idx + 1}: {proc_err}"
                                                    )

                                            logger.info(
                                                "✅ Completed sending outfit images"
                                            )

                                        except Exception as e:
                                            logger.warning(f"⚠️ Outfit send error: {e}")
                                            logger.info(
                                                "💡 User can still hear outfit description"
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
                    img = Image.fromarray(rgb_frame.astype("uint8"), "RGB")

                    # Resize to reduce size (max 640x480)
                    img.thumbnail((640, 480), Image.Resampling.LANCZOS)

                    # Encode as JPEG
                    buffer = io.BytesIO()
                    img.save(buffer, format="JPEG", quality=85)
                    frame_bytes = buffer.getvalue()

                    # Update latest frame
                    latest_frame = frame_bytes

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

    @ctx.room.on("participant_disconnected")
    def on_participant_disconnected(participant: rtc.RemoteParticipant):
        logger.info(f"👤 Participant disconnected: {participant.identity}")
        print(f"👤 PARTICIPANT DISCONNECTED: {participant.identity}", flush=True)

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
            asyncio.create_task(process_audio(track))
        elif track.kind == rtc.TrackKind.KIND_VIDEO:
            logger.info(f"📹 Video track subscribed from {participant.identity}")
            print(f"📹 VIDEO TRACK SUBSCRIBED from {participant.identity}", flush=True)
            asyncio.create_task(process_video(track))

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
                    asyncio.create_task(process_audio(track))
                elif track.kind == rtc.TrackKind.KIND_VIDEO:
                    logger.info(
                        f"📹 Found existing video track from {remote_participant.identity}"
                    )
                    asyncio.create_task(process_video(track))

    # Handle data channel messages (camera frames)
    @ctx.room.on("data_received")
    def on_data_received(data: rtc.DataPacket):
        asyncio.create_task(handle_data(data))

    async def handle_data(data: rtc.DataPacket):
        """Process incoming data (camera frames and uploads)"""
        try:
            # Check if it's a camera frame
            topic = data.topic if hasattr(data, "topic") else None

            if topic == "camera_frame":
                nonlocal latest_frame
                latest_frame = bytes(data.data)

                # Silent update - frame logs suppressed
                # logger.debug(f"📸 Frame updated ({len(latest_frame) / 1024:.1f} KB)")

            elif topic == "add_to_closet":
                # User uploaded image to add to closet
                image_bytes = bytes(data.data)
                logger.info(
                    f"👕 Received upload for closet ({len(image_bytes) / 1024:.1f} KB)"
                )

                await say("Got it! Processing your item... this might take a moment.")

                try:
                    result = await mira_controller.add_item_from_upload(image_bytes)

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

                    sys.path.insert(0, "/home/ubuntu/Mira/backend")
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

            else:
                # Regular text message
                message = data.data.decode("utf-8")
                logger.info(f"💬 Received text: {message}")

        except Exception as e:
            logger.error(f"❌ Data processing error: {e}")
            import traceback

            traceback.print_exc()

    logger.info("✅ Voice agent ready!")

    # Keep agent running
    await asyncio.Event().wait()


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

    # Show clear ready message after agent has time to register with LiveKit Cloud
    def show_ready_message():
        import time

        time.sleep(15)  # Wait for agent to fully register with LiveKit Cloud
        print("\n" + "=" * 70, flush=True)
        print("✅ AGENT READY - You can now connect from the HTML client!", flush=True)
        print("=" * 70 + "\n", flush=True)
        sys.stdout.flush()

    threading.Thread(target=show_ready_message, daemon=True).start()

    # Start the agent in single-process mode for better logging visibility
    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
            job_executor_type=JobExecutorType.THREAD,
            initialize_process_timeout=120,
        )
    )
