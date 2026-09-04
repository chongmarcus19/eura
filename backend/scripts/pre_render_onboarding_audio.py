#!/usr/bin/env python3
"""Render Eura's onboarding questions to MP3, and publish them.

    cd backend && python -m scripts.pre_render_onboarding_audio            # render locally
    cd backend && python -m scripts.pre_render_onboarding_audio --upload   # ...and push to S3
    cd backend && python -m scripts.pre_render_onboarding_audio --manifest # just print the plan

WHAT MAKES THIS DIFFERENT FROM THE BRIDGE SCRIPT it's modelled on: the text lives
in ONE place. `pre_render_bridge_audio.py` keeps its own copy of every line and a
comment asking you to keep it in sync with a TypeScript hook by hand. This reads
`services/onboarding/voice/prompts.py`, which is the same module the endpoint
serves from, so a re-worded question cannot get a stale clip.

CONTENT-ADDRESSED FILENAMES. Each clip is `<prompt_id>.<sha8>.mp3` where the hash
covers the text AND the voice id. Consequences worth understanding before you run
this with --force:
  - Re-running after no change re-renders nothing: same hash, file exists.
  - Re-wording a prompt produces a NEW filename. The old object stays. A user
    mid-conversation keeps resolving the clip their run was pinned to.
  - Changing EURA_VOICE_ID re-renders everything under new names, and the manifest
    version moves with it.
So: never delete objects from the bucket, and never use --force to "fix" a clip
you re-worded — bump the prompt's version in prompts.py and let the hash move.

Requires HUME_API_KEY. --upload additionally requires AWS credentials and
AWS_S3_BUCKET (or an IAM role), the same config `utils/s3_uploader` uses.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_backend_root / ".env")

from scripts.voice_loudness import normalize_in_place  # noqa: E402
from services.hume.octave import EURA_VOICE_ID, synthesize_speech  # noqa: E402
from services.onboarding.voice.manifest import (  # noqa: E402
    AUDIO_PREFIX,
    audio_manifest_version,
    build_manifest,
    reask_audio_key,
)
from services.onboarding.voice.prompts import (  # noqa: E402
    PROMPT_SEQUENCE,
    PROMPT_SET_VERSION,
    REASK_PROMPT_TEXT,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("pre_render_onboarding")

# TRACKED, not build/. The clips are committed and served by the backend, so a
# re-worded question and its new clip land in the same commit and can never drift
# apart. `--upload` still exists for putting a CDN in front later; it is an
# optimisation, not a prerequisite.
OUT_DIR = _backend_root / "assets" / "onboarding_audio" / f"v{PROMPT_SET_VERSION}"

# Octave's rate limit is tier-dependent; 4 concurrent is safe on all of them.
MAX_CONCURRENCY = 4


def _clips() -> list[tuple[str, str]]:
    """(filename, text) for everything the flow can play, including the apology."""
    clips = [(p.audio_key, p.text) for p in PROMPT_SEQUENCE]
    clips.append((reask_audio_key(), REASK_PROMPT_TEXT))
    return clips


async def _render_one(audio_key: str, text: str, force: bool, sem: asyncio.Semaphore) -> tuple[str, bool]:
    out_path = OUT_DIR / audio_key
    if out_path.exists() and not force:
        logger.info(f"  SKIP (exists) {audio_key}")
        return audio_key, False

    async with sem:
        audio = await synthesize_speech(text)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(audio)
    # These play back to back inside one flow, so an unlevelled set is heard as
    # Eura getting quieter question by question — the raw takes spanned 6 LU. The
    # filename hashes the prompt text and the voice id, not the bytes, so
    # levelling does not and must not move it. See scripts/voice_loudness.py.
    gain = normalize_in_place(out_path)
    logger.info(f"  WROTE {audio_key} ({out_path.stat().st_size:,} bytes, {len(text)} chars, {gain:+.2f} dB)")
    return audio_key, True


def _upload(audio_key: str) -> str:
    """Put one clip in the bucket, immutable and cached forever.

    `max-age=31536000, immutable` is safe precisely BECAUSE the name is a content
    hash: the bytes behind a given URL can never change, so there is nothing to
    invalidate — a re-record is a different URL, not a new version of this one.
    """
    from utils.s3_uploader import S3Uploader

    uploader = S3Uploader()
    key = f"{AUDIO_PREFIX}/{audio_key}"
    uploader.s3_client.put_object(
        Bucket=uploader.bucket_name,
        Key=key,
        Body=(OUT_DIR / audio_key).read_bytes(),
        ContentType="audio/mpeg",
        CacheControl="public, max-age=31536000, immutable",
    )
    return f"s3://{uploader.bucket_name}/{key}"


async def main(force: bool = False, upload: bool = False, manifest_only: bool = False) -> int:
    clips = _clips()
    version = audio_manifest_version()

    logger.info(f"prompt set v{PROMPT_SET_VERSION} | manifest {version} | voice {EURA_VOICE_ID}")
    logger.info(f"output {OUT_DIR}")

    if manifest_only:
        print(json.dumps(build_manifest(), indent=2))
        return 0

    sem = asyncio.Semaphore(MAX_CONCURRENCY)
    results = await asyncio.gather(
        *(_render_one(key, text, force, sem) for key, text in clips),
        return_exceptions=True,
    )

    written, skipped, failed = 0, 0, 0
    for result in results:
        if isinstance(result, Exception):
            failed += 1
            logger.error(f"  FAILED: {result}")
        elif result[1]:
            written += 1
        else:
            skipped += 1
    logger.info(f"render: {written} written, {skipped} skipped, {failed} failed")

    if failed:
        # Deliberately refuse to upload a partial set. A manifest that promises
        # seven clips and a bucket that has six is a user stuck at whichever
        # question didn't render.
        logger.error("not uploading — some clips failed to render")
        return 1

    if upload:
        for audio_key, _ in clips:
            logger.info(f"  UPLOADED {_upload(audio_key)}")
        # The manifest goes up alongside the clips as a record of what this set was.
        # The SERVER still builds the manifest it serves from `prompts.py` — this
        # copy is for humans working out which generation a client was pinned to.
        from utils.s3_uploader import S3Uploader

        uploader = S3Uploader()
        uploader.s3_client.put_object(
            Bucket=uploader.bucket_name,
            Key=f"{AUDIO_PREFIX}/manifest.{version}.json",
            Body=json.dumps(build_manifest(), indent=2).encode(),
            ContentType="application/json",
            CacheControl="public, max-age=31536000, immutable",
        )
        logger.info(f"  UPLOADED manifest.{version}.json")

    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pre-render onboarding audio with Hume Octave")
    parser.add_argument("--force", action="store_true", help="re-render clips that already exist locally")
    parser.add_argument("--upload", action="store_true", help="push the rendered set to S3")
    parser.add_argument("--manifest", action="store_true", help="print the manifest and exit (no API calls)")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(force=args.force, upload=args.upload, manifest_only=args.manifest)))
