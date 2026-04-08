"""
Milestone 1 — Bare Hume EVI Connection

Connects to Hume EVI via WebSocket, streams mic audio, and plays back
Hume's TTS response through your speakers. Uses Hume's default LLM
(no custom language model yet).

Setup:
  1. Copy .env.example to .env and fill in HUME_API_KEY + HUME_CONFIG_ID
  2. Create an EVI config at https://platform.hume.ai/evi/configs
     - Use Hume's default LLM (don't set a CLM URL yet)
     - Pick a voice (Octave 2 recommended for Eura)
  3. pip install -r requirements.txt
  4. On Linux: sudo apt-get install libasound2-dev libportaudio2
  5. python test_connection.py

What to expect:
  - "Connected to Hume EVI" prints
  - Speak into your mic
  - Hume transcribes your speech, responds via its default LLM, and speaks back
  - Top 3 detected emotions from your voice are printed per turn
  - Ctrl+C to stop
"""

import asyncio
import datetime
import os
import sys

from dotenv import load_dotenv


def log(text: str) -> None:
    now = datetime.datetime.now(tz=datetime.timezone.utc).strftime("%H:%M:%S")
    print(f"[{now}] {text}")


def extract_top_emotions(emotion_scores: dict, n: int = 3) -> dict:
    """Pull the top N emotions from Hume's prosody scores."""
    sorted_emotions = sorted(emotion_scores.items(), key=lambda item: item[1], reverse=True)
    return {emotion: score for emotion, score in sorted_emotions[:n]}


def format_emotions(emotions: dict) -> str:
    return " | ".join(f"{emotion} ({score:.2f})" for emotion, score in emotions.items())


async def main() -> None:
    load_dotenv()

    api_key = os.getenv("HUME_API_KEY")
    config_id = os.getenv("HUME_CONFIG_ID")

    if not api_key:
        print("ERROR: HUME_API_KEY not set in .env")
        sys.exit(1)
    if not config_id:
        print("ERROR: HUME_CONFIG_ID not set in .env")
        sys.exit(1)

    # Late imports so missing deps fail with a clear pip message, not an import trace
    try:
        from hume import MicrophoneInterface, Stream
        from hume.client import AsyncHumeClient
        from hume.empathic_voice.types import SubscribeEvent
    except ImportError:
        print("ERROR: Hume SDK not installed. Run: pip install -r requirements.txt")
        sys.exit(1)

    client = AsyncHumeClient(api_key=api_key)

    async def on_message(message: SubscribeEvent) -> None:
        """Handle incoming EVI WebSocket events."""
        msg_type = message.type

        if msg_type == "chat_metadata":
            log(f"Session started — Chat ID: {message.chat_id}")

        elif msg_type == "user_message":
            # Skip interim (partial) transcriptions
            if getattr(message, "interim", False):
                return
            role = message.message.role
            content = message.message.content
            log(f"{role}: {content}")

            # Print top emotions detected from user's voice
            prosody = getattr(message, "models", None)
            if prosody and prosody.prosody and prosody.prosody.scores:
                emotions = extract_top_emotions(dict(prosody.prosody.scores))
                log(f"  Emotions: {format_emotions(emotions)}")

        elif msg_type == "assistant_message":
            role = message.message.role
            content = message.message.content
            log(f"{role}: {content}")

        elif msg_type == "error":
            log(f"ERROR ({message.code}): {message.message}")

        elif msg_type == "audio_output":
            # Audio playback is handled by MicrophoneInterface — nothing to do here
            pass

    log("Connecting to Hume EVI...")

    stream = Stream.new()
    async with client.empathic_voice.chat.connect(config_id=config_id) as socket:
        log("Connected to Hume EVI! Speak into your mic. Ctrl+C to stop.")
        await MicrophoneInterface.start(socket, allow_user_interrupt=True, byte_stream=stream)
        async for event in socket:
            await on_message(event)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nDisconnected.")
