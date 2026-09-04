#!/usr/bin/env python3
"""
Pre-render Eura's onboarding beat clips with Hume Octave TTS.

Generates MP3s for every scripted line in Beats 2-6 and writes them to
frontend/assets/audio/eura/onboarding/. Bundled with the app so users hear
Eura's voice instantly, with zero runtime TTS cost and no network dependency
before the first live exchange.

NOT the same as `pre_render_onboarding_audio.py`, which renders the prompts for
the server-owned voice onboarding in backend/assets/onboarding_audio/. That flow
is a different product surface and is disabled by default. This script renders
the clips the iOS beat machine plays.

The filename still says "bridge" for historical reasons: this script was written
for usePostOnboardingBridge, which was deleted along with its 24 clips when the
onboarding beats replaced it. Worth renaming; kept for now so the references in
frontend/assets/audio/eura/README.md and euraAudio.ts stay valid.

Usage:
    cd backend && python -m scripts.pre_render_bridge_audio
    cd backend && python -m scripts.pre_render_bridge_audio --force   # overwrite existing

Line strings MUST match the signed-off copy in:
    frontend/assets/audio/eura/onboarding/COPY.md

The readback filenames must also match the keys returned by
readbackClipKeyFor() in frontend/src/utils/onboardingClips.ts — a mismatch is a
silent null at the aha moment, not an error.

Rerun whenever COPY.md changes OR the Eura voice ID changes.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

# Add backend to path for standalone script execution
_backend_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_backend_root / ".env")

from scripts.voice_loudness import normalize_in_place  # noqa: E402
from services.hume.octave import synthesize_speech  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("pre_render")


# -----------------------------------------------------------------------------
# Output path
# -----------------------------------------------------------------------------

_project_root = _backend_root.parent
AUDIO_ROOT = _project_root / "frontend" / "assets" / "audio" / "eura" / "onboarding"

# Cap concurrent Hume API requests to avoid tripping rate limits.
# Octave TTS rate limit is tier-dependent; 4 concurrent is safe for all tiers.
MAX_CONCURRENCY = 4


# -----------------------------------------------------------------------------
# Delivery direction — HOW she says these, not who is saying them
# -----------------------------------------------------------------------------

# Octave takes acting instructions alongside a voice id: the timbre stays Eura and
# only the performance moves. Round one shipped without this field entirely, so every
# clip was read cold — the note back was "flat and unenthusiastic", which is what an
# undirected read sounds like (board #797).
#
# Both halves earn their place. "Warm / lift / glad to be here" is the fix; "never
# performed, salesy, or overly enthusiastic" is the guardrail, because the failure
# mode on the far side of flat is an advert, and that is worse.
#
# NOTE: this applies to every line below, including clips rendered before it existed.
# Re-running this script re-renders them WITH direction, so they will not sound like
# the files they replace. That is intended — a flow where the intro is warm and the
# readback is flat is worse than either — but it makes a re-render a deliberate act
# rather than a refresh.
DIRECTION = (
    "Warm and genuinely glad to be here — a real person who is pleased to meet you. "
    "Relaxed confidence, a little lift and brightness in the voice, easy forward momentum. "
    "Never flat or recited, and never performed, salesy, or overly enthusiastic."
)

INTRO_DIRECTION = (
    "Bright, warm, and genuinely enthusiastic to meet someone new. Keep the delivery smooth "
    "and connected at an easy conversational pace, with subtle sentence breaks. Energetic and "
    "inviting, but concise and natural rather than theatrical or breathy."
)

# The location ask is four words and a question mark, which is not enough material
# for the default direction to shape — the undirected reads came back either
# clipped or survey-flat. This names the two things that carry it: the rising
# lift, and which word takes the weight. Stress "you" and she sounds like she is
# checking a record; stress "based" and she sounds interested.
LOCATION_ASK_DIRECTION = (
    "Bright and genuinely curious — she actually wants to know, the way a friend asks. "
    "Warm rising lift on the question, easy and quick, no pause before it. Light emphasis "
    "on 'based', none on 'you'. Never flat, never clipped, never salesy."
)


SESSION_OPENER_DIRECTION = (
    "Bright, warm, and genuinely excited to get started together. Give the opening statement "
    "an enthusiastic lift, then ask the question with lively curiosity. Say 'most days' as an "
    "easy, unstressed conversational tail — do not punch or emphasize the word 'most'. Put the "
    "gentle emphasis on 'usually throw on' instead. Confident, never salesy or overperformed."
)


# -----------------------------------------------------------------------------
# Onboarding beat lines — MUST match frontend/assets/audio/eura/onboarding/COPY.md
# -----------------------------------------------------------------------------

# (relative_dir, filename_without_ext): text
LINES: dict[tuple[str, str], str] = {
    # Beat 2 — the first impression, and now the only place capabilities are ever
    # named (board #799). She introduces herself and what she does in one breath,
    # which is why the Beat 6 opener below is just a question.
    #
    # This costs about five and a half seconds and puts Beat 2 back near the ~8s
    # budget it was trimmed under at #789. Measured and accepted deliberately: the
    # frame has to live somewhere, and it reads as introduction here rather than as
    # a menu at the moment she should be asking.
    (
        "",
        "intro",
    ): (
        "Hey — I'm Eura, your stylist. I can help you put outfits together, find new "
        "pieces, or answer pretty much anything about style. Let me see what you're drawn to."
    ),
    # Beat 3 — one reaction for every selection. Chips cross lanes constantly, so
    # a lane-matched set was firing its catch-all most of the time anyway.
    ("", "reaction"): "Okay, I can work with that.",
    # Beat 3.5 — the location ask, added when the settings city picker moved into
    # onboarding. Kept as short as the Pinterest ask for the same reason: the step
    # itself already explains why she wants it and says she never asks the device.
    #
    # Signed off after seven candidates across two rounds; see COPY.md's Beat 3.5
    # section for the ones that lost and why. Rendered with LOCATION_ASK_DIRECTION,
    # not the house default — a re-render without it will not sound like the take
    # that shipped.
    ("", "location_ask"): "Where are you based?",
    # Beat 4 — the Pinterest ask.
    ("", "pinterest_ask"): "Got Pinterest? Connect it — helps me get you faster.",
    # Beat 6 — the last pre-recorded line: a short contextual bridge and Q1 of
    # the guided flow. The first-session stage now has a reason to begin asking.
    #
    # COUPLED TO THE COACHING PROMPT. prompts/eura_coaching_system.py quotes this
    # string verbatim as the thing the user has already heard; if the two drift she
    # re-asks a question they just answered. A test compares them — see
    # tests/test_taste_identity.py::test_the_recorded_clips_are_quoted_verbatim.
    (
        "",
        "session_opener",
    ): "Let's get to know your style a little better. What do you usually throw on most days?",
    # Beat 5 — readbacks. Exhaustive: all 92 chip combinations resolve into these
    # seven. Filenames match readbackClipKeyFor()'s return values exactly.
    (
        "readbacks",
        "clean_minimal",
    ): "So you're leaning clean and minimal — good eye. Let's put that to work.",
    (
        "readbacks",
        "clean_streetwear",
    ): "Clean but streetwear — that's a range. I'll work with both.",
    (
        "readbacks",
        "classic_smart",
    ): "Classic and smart casual — timeless taste. Let's sharpen it.",
    (
        "readbacks",
        "streetwear_relaxed",
    ): "Streetwear with a relaxed edge — I can see it. Let's go.",
    (
        "readbacks",
        "rugged_street",
    ): "Rugged with a street edge — that combination has teeth. I'm into it.",
    (
        "readbacks",
        "rugged_workwear",
    ): "Rugged and workwear — you like things that feel real. I'm into it.",
    ("readbacks", "none"): "Alright, I'll figure you out as we go. Let's get into it.",
}


# Clips whose delivery is not the house default. Everything absent from this map
# is rendered with DIRECTION.
PER_CLIP_DIRECTION: dict[str, str] = {
    "intro": INTRO_DIRECTION,
    "location_ask": LOCATION_ASK_DIRECTION,
    "session_opener": SESSION_OPENER_DIRECTION,
}


# -----------------------------------------------------------------------------
# Runner
# -----------------------------------------------------------------------------


async def render_one(
    text: str,
    out_path: Path,
    force: bool,
    sem: asyncio.Semaphore,
    direction: str = DIRECTION,
) -> bool:
    """Synthesize one line and write to disk. Returns True if written."""
    if out_path.exists() and not force:
        logger.info(f"  SKIP (exists) {out_path.relative_to(_project_root)}")
        return False

    async with sem:
        audio = await synthesize_speech(text, description=direction)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(audio)
    # Level before anyone auditions the take. Octave's output level varies take to
    # take, so without this the choice between two takes is partly a choice
    # between two volumes. See scripts/voice_loudness.py.
    gain = normalize_in_place(out_path)
    logger.info(
        f"  WROTE {out_path.relative_to(_project_root)} "
        f"({out_path.stat().st_size:,} bytes, {len(text)} chars, {gain:+.2f} dB)"
    )
    return True


async def main(force: bool = False, only: list[str] | None = None) -> int:
    sem = asyncio.Semaphore(MAX_CONCURRENCY)
    logger.info(f"Output: {AUDIO_ROOT}")
    if force:
        logger.info("--force: existing files will be overwritten")

    # --only exists because re-rendering ONE line otherwise means --force, which
    # re-rolls all eleven takes — and COPY.md's process is to render several takes
    # per line and pick for energy, so a blanket re-roll silently replaces takes
    # that were already chosen. Names are the filename stems ("intro",
    # "clean_minimal"), not paths.
    selected = LINES
    if only:
        wanted = set(only)
        unknown = wanted - {k[1] for k in LINES}
        if unknown:
            logger.error(f"Unknown clip name(s): {', '.join(sorted(unknown))}")
            return 1
        selected = {k: v for k, v in LINES.items() if k[1] in wanted}
        logger.info(f"--only: {', '.join(sorted(wanted))}")

    tasks = []

    logger.info(f"Queuing {len(selected)} onboarding clips...")
    for (subdir, name), text in selected.items():
        out = AUDIO_ROOT / subdir / f"{name}.mp3" if subdir else AUDIO_ROOT / f"{name}.mp3"
        direction = PER_CLIP_DIRECTION.get(name, DIRECTION)
        tasks.append(render_one(text, out, force, sem, direction))

    logger.info(f"Rendering {len(tasks)} clips in parallel...")
    results = await asyncio.gather(*tasks, return_exceptions=True)

    written = 0
    skipped = 0
    failed = 0
    for r in results:
        if isinstance(r, Exception):
            failed += 1
            logger.error(f"  FAILED: {r}")
        elif r:
            written += 1
        else:
            skipped += 1

    logger.info(f"Done: {written} written, {skipped} skipped, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pre-render onboarding beat audio with Hume Octave")
    parser.add_argument("--force", action="store_true", help="Overwrite existing MP3s")
    parser.add_argument(
        "--only",
        nargs="+",
        metavar="NAME",
        help="Render only these clips, by filename stem (e.g. --only intro session_opener)",
    )
    args = parser.parse_args()
    sys.exit(asyncio.run(main(force=args.force, only=args.only)))
