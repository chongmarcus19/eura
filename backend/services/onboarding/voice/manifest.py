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
from pathlib import Path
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

# Where the committed clips live. Tracked, not `build/` — they ship with the code.
AUDIO_DIR = Path(__file__).resolve().parents[3] / "assets" / "onboarding_audio" / f"v{PROMPT_SET_VERSION}"


def known_audio_keys() -> set[str]:
    """Every filename the server will serve. The audio route matches against THIS
    rather than joining a request path onto a directory — a key arrives in a URL,
    and `../../.env` is a filename too."""
    return {p.audio_key for p in PROMPT_SEQUENCE} | {reask_audio_key()}


def audio_path(audio_key: str) -> Path | None:
    """On-disk path for a clip, or None if it isn't one of ours."""
    if audio_key not in known_audio_keys():
        return None
    path = AUDIO_DIR / audio_key
    return path if path.is_file() else None


def reask_audio_key() -> str:
    """The apology clip, content-addressed the same way the questions are."""
    from services.hume.octave import EURA_VOICE_ID

    digest = hashlib.sha256(f"{REASK_PROMPT_TEXT}|{EURA_VOICE_ID}".encode()).hexdigest()[:8]
    return f"{REASK_AUDIO_ID}.{digest}.mp3"


def audio_url(audio_key: str) -> str:
    """Where the client fetches this clip.

    TWO SOURCES, and the fallback is the one that ships. The clips live in the
    REPO (`backend/assets/onboarding_audio/`) and are served by the backend, so
    onboarding works the moment main is deployed — no bucket, no upload step, no
    CDN to stand up first, and no way for the audio to drift from the prompts that
    generated it, because a re-worded question and its new clip land in the same
    commit.

    That is deliberately not the database. The whole set is 780KB — small enough
    that git barely notices — and the DB-blob path in `bridge.py` is explicitly
    the LEGACY one this codebase already migrated away from. A blob table would
    add a migration, an upload script and an endpoint to serve bytes that a static
    file already serves.

    `ONBOARDING_AUDIO_BASE_URL` still wins when set, so putting a CDN in front is
    a config change later rather than a rewrite.
    """
    if AUDIO_BASE_URL:
        return f"{AUDIO_BASE_URL}/{AUDIO_PREFIX}/{audio_key}"
    return f"/onboarding/audio/{audio_key}"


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
