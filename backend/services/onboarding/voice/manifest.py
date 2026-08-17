"""Which audio file the client plays for each prompt, and how that survives a re-record.

The client is never told a filename it has to construct, and never holds a URL
across a release. It asks the server, gets a full URL, plays it. That's what keeps
the sequence server-owned (`sequencing.py`) all the way through to the sound.

TWO VERSIONS, MOVING INDEPENDENTLY (board #137 §5 Q6):
  - `PROMPT_SET_VERSION` — the questions and their order. Pinned per run.
  - `audio_manifest_version()` — the CLIPS. Derived from the clip filenames, which
    are themselves content-addressed on (text, voice id). Re-record on a new voice
    model and every filename changes, so the version changes, so a run that pinned
    the old one keeps resolving old files that were never overwritten.

Nothing is ever deleted from the bucket and every object is immutable. That's the
whole trick: a mid-conversation user finishes on the clips their run started with,
and everyone else gets the new voice, with no cache invalidation anywhere.
"""

from __future__ import annotations

import hashlib
import logging
import os
from typing import Any

from services.onboarding.voice.prompts import (
    MAX_ANSWER_MS,
    PROMPT_SEQUENCE,
    PROMPT_SET_VERSION,
    REASK_AUDIO_ID,
    REASK_PROMPT_TEXT,
)

# Where the pre-rendered clips live. Set in Railway; empty locally, which is fine —
# the manifest still resolves relative keys and the CLI driver doesn't need audio.
AUDIO_BASE_URL = os.getenv("ONBOARDING_AUDIO_BASE_URL", "").rstrip("/")

# Prefix inside the bucket. Includes the prompt-set version so a set change lands
# in its own directory rather than mixing generations in one listing.
AUDIO_PREFIX = f"onboarding/audio/v{PROMPT_SET_VERSION}"


logger = logging.getLogger(__name__)

_warned_no_base_url = False


def _warn_no_base_url_once() -> None:
    """Say it once, loudly. Serving relative keys is correct locally and silently
    broken in prod — the client gets something that isn't a URL, plays nothing,
    and the failure surfaces as "the audio doesn't work" with nothing in the logs
    pointing at a missing environment variable."""
    global _warned_no_base_url
    if not _warned_no_base_url:
        _warned_no_base_url = True
        logger.warning(
            "[ONB] ONBOARDING_AUDIO_BASE_URL is not set — serving relative audio keys. "
            "Expected locally; in a deployed environment nothing will play."
        )


def reask_audio_key() -> str:
    """The apology clip, content-addressed the same way the questions are."""
    from services.hume.octave import EURA_VOICE_ID

    digest = hashlib.sha256(f"{REASK_PROMPT_TEXT}|{EURA_VOICE_ID}".encode()).hexdigest()[:8]
    return f"{REASK_AUDIO_ID}.{digest}.mp3"


def audio_url(audio_key: str) -> str:
    """Full URL for a clip, or the bare key when no CDN is configured.

    Returning the key rather than raising keeps local development and the CLI
    driver working without an S3 bucket — the only thing that can't happen without
    the base URL is playback, which is the client's problem, not the server's.
    """
    if not AUDIO_BASE_URL:
        _warn_no_base_url_once()
        return f"{AUDIO_PREFIX}/{audio_key}"
    return f"{AUDIO_BASE_URL}/{AUDIO_PREFIX}/{audio_key}"


def audio_manifest_version() -> str:
    """A stable id for THIS set of clips.

    Derived from the filenames, so it changes exactly when a clip does — re-record
    the voice and it moves; edit a comment and it doesn't. Stored on the run at
    start, which is what a resumed run is measured against.
    """
    keys = "|".join(p.audio_key for p in PROMPT_SEQUENCE) + f"|{reask_audio_key()}"
    return f"v{PROMPT_SET_VERSION}-{hashlib.sha256(keys.encode()).hexdigest()[:8]}"


def clip_entry(prompt_id: str, version: int, text: str, audio_key: str) -> dict[str, Any]:
    return {
        "prompt_id": prompt_id,
        "version": version,
        # The text ships alongside the audio so the client can caption it. Captions
        # aren't decoration here: onboarding is the first thing a user does, and
        # some of them are in a quiet carriage with no headphones.
        "text": text,
        "audio_key": audio_key,
        "audio_url": audio_url(audio_key),
    }


def build_manifest() -> dict[str, Any]:
    """Everything the client needs to play the whole flow."""
    return {
        "prompt_set_version": PROMPT_SET_VERSION,
        "audio_manifest_version": audio_manifest_version(),
        "max_answer_ms": MAX_ANSWER_MS,
        "clips": [clip_entry(p.prompt_id, p.version, p.text, p.audio_key) for p in PROMPT_SEQUENCE],
        "reask": clip_entry(REASK_AUDIO_ID, PROMPT_SET_VERSION, REASK_PROMPT_TEXT, reask_audio_key()),
    }
