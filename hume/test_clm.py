"""
Milestone 2 — Test EVI with Custom Language Model

Same as test_connection.py, but expects Hume to route through YOUR CLM
server instead of its default LLM. Verifies the full loop:

  Your mic → Hume STT → Hume calls your CLM endpoint → CLM responds →
  Hume TTS → Your speakers

Prerequisites:
  1. clm_server.py is running (python clm_server.py)
  2. clm_server.py is publicly accessible (ngrok http 8100)
  3. Your Hume EVI config has the CLM URL set to:
     https://<ngrok-id>.ngrok.io/chat/completions
  4. HUME_CONFIG_ID in .env points to that CLM-enabled config

What to expect:
  - Speak into your mic
  - clm_server.py terminal shows the incoming request + your transcription
  - Hume speaks back the echo-bot response
  - If you hear "I heard you say: <your words>..." — the CLM pipeline works!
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

    try:
        from hume import MicrophoneInterface, Stream
        from hume.client import AsyncHumeClient
        from hume.empathic_voice.types import SubscribeEvent
    except ImportError:
        print("ERROR: Hume SDK not installed. Run: pip install -r requirements.txt")
        sys.exit(1)

    client = AsyncHumeClient(api_key=api_key)

    async def on_message(message: SubscribeEvent) -> None:
        msg_type = message.type

        if msg_type == "chat_metadata":
            log(f"Session started — Chat ID: {message.chat_id}")
            log("CLM mode — responses come from YOUR server, not Hume's LLM")

        elif msg_type == "user_message":
            if getattr(message, "interim", False):
                return
            content = message.message.content
            log(f"You said: {content}")

            prosody = getattr(message, "models", None)
            if prosody and prosody.prosody and prosody.prosody.scores:
                emotions = extract_top_emotions(dict(prosody.prosody.scores))
                log(f"  Emotions: {format_emotions(emotions)}")

        elif msg_type == "assistant_message":
            content = message.message.content
            log(f"Eura (via CLM): {content}")

            # Verify the echo-bot signature to confirm CLM is working
            if "echo mode" in content.lower() or "i heard you say" in content.lower():
                log("  CLM VERIFIED - response came from your server!")

        elif msg_type == "error":
            log(f"ERROR ({message.code}): {message.message}")
            if "CLM" in str(getattr(message, "message", "")) or "custom" in str(
                getattr(message, "message", "")
            ).lower():
                log("  This might be a CLM configuration issue. Check:")
                log("  - Is clm_server.py running?")
                log("  - Is ngrok forwarding to port 8100?")
                log("  - Does the Hume config CLM URL match your ngrok URL?")

    log("Connecting to Hume EVI (CLM mode)...")
    log("Make sure clm_server.py is running and exposed via ngrok!")

    stream = Stream.new()
    async with client.empathic_voice.chat.connect(config_id=config_id) as socket:
        log("Connected! Speak into your mic. Ctrl+C to stop.")
        await MicrophoneInterface.start(socket, allow_user_interrupt=True, byte_stream=stream)
        async for event in socket:
            await on_message(event)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nDisconnected.")
