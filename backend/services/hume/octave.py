"""
Hume Octave TTS client.

One-shot synthesis: text → MP3 bytes via POST /v0/tts/file.
Used for:
  - Runtime bridge TTS (backend/api/routes/bridge.py /bridge/tts endpoint)
  - Pre-rendering bundled audio assets (scripts/pre_render_audio.py — future)

Voice consistency: EURA_VOICE_ID is used here AND in Hume EVI Live mode
(bound via HUME_CONFIG_ID on the Hume dashboard). Same voice everywhere.
"""

from __future__ import annotations

import logging
import os

import httpx

logger = logging.getLogger(__name__)

HUME_API_KEY = os.getenv("HUME_API_KEY", "")
HUME_TTS_URL = "https://api.hume.ai/v0/tts/file"

# Eura's voice on Hume (as of 2026-04-12). "English Casual Conversationalist".
# Changing this requires regenerating all pre-rendered audio assets.
EURA_VOICE_ID = "5add9038-28df-40a6-900c-2f736d008ab3"

# Reasonable cap — Octave handles long text fine but bridge lines are short.
MAX_TEXT_LENGTH = 2000


async def synthesize_speech(
    text: str,
    voice_id: str = EURA_VOICE_ID,
    audio_format: str = "mp3",
) -> bytes:
    """
    Synthesize speech via Hume Octave TTS.

    Args:
        text: What to say. Max ~2000 chars.
        voice_id: Hume voice ID. Defaults to Eura's voice.
        audio_format: "mp3" (default) or "wav" or "pcm".

    Returns:
        Raw audio bytes (MP3 by default).

    Raises:
        ValueError: If HUME_API_KEY not set or text invalid.
        httpx.HTTPStatusError: On non-2xx API response (with full detail logged).
    """
    if not HUME_API_KEY:
        raise ValueError("HUME_API_KEY not set — cannot synthesize speech")

    clean = text.strip()
    if not clean:
        raise ValueError("text must not be empty or whitespace-only")
    if len(clean) > MAX_TEXT_LENGTH:
        raise ValueError(f"text too long: {len(clean)} chars (max {MAX_TEXT_LENGTH})")

    payload = {
        "utterances": [
            {
                "text": clean,
                "voice": {"id": voice_id, "provider": "HUME_AI"},
            }
        ],
        "format": {"type": audio_format},
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            resp = await client.post(
                HUME_TTS_URL,
                headers={
                    "X-Hume-Api-Key": HUME_API_KEY,
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            logger.error(f"Hume Octave error {e.response.status_code}: {e.response.text[:500]}")
            raise

    return resp.content
