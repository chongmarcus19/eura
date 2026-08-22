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

import asyncio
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

# Retry config for transient errors (429 rate limits, 5xx)
_MAX_RETRIES = 4
_BACKOFF_BASE_SECONDS = 1.0
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


async def synthesize_speech(
    text: str,
    voice_id: str = EURA_VOICE_ID,
    audio_format: str = "mp3",
    description: str | None = None,
) -> bytes:
    """
    Synthesize speech via Hume Octave TTS.

    Args:
        text: What to say. Max ~2000 chars.
        voice_id: Hume voice ID. Defaults to Eura's voice.
        audio_format: "mp3" (default) or "wav" or "pcm".
        description: Acting instructions for THIS utterance — how to say it, not who
            is saying it. Alongside a voice id Octave reads this as direction, so the
            timbre stays Eura and only the delivery moves. Optional and unset by
            default: runtime callers (bridge TTS) get exactly the behaviour they had
            before, and only deliberate pre-renders opt in.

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

    utterance: dict = {
        "text": clean,
        "voice": {"id": voice_id, "provider": "HUME_AI"},
    }
    if description:
        utterance["description"] = description.strip()
    payload = {
        "utterances": [utterance],
        "format": {"type": audio_format},
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        last_exc: Exception | None = None
        for attempt in range(_MAX_RETRIES):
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
                return resp.content
            except httpx.HTTPStatusError as e:
                last_exc = e
                status_code = e.response.status_code
                if status_code in _RETRYABLE_STATUS and attempt < _MAX_RETRIES - 1:
                    wait = _BACKOFF_BASE_SECONDS * (2**attempt)
                    logger.warning(
                        f"Hume Octave {status_code} (attempt {attempt + 1}/{_MAX_RETRIES}), retrying in {wait:.1f}s"
                    )
                    await asyncio.sleep(wait)
                    continue
                logger.error(f"Hume Octave error {status_code}: {e.response.text[:500]}")
                raise

    # Should be unreachable — all paths return or raise. Defensive fallback.
    if last_exc:
        raise last_exc
    raise RuntimeError("Hume Octave: retries exhausted without response")
