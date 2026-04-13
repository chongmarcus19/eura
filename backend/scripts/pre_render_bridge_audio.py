#!/usr/bin/env python3
"""
Pre-render bridge audio clips with Hume Octave TTS.

Generates MP3s for every static bridge line and writes them to
frontend/assets/audio/eura/bridge/. Bundled with the app so users hear
Eura's voice instantly, with zero runtime TTS cost for scripted moments.

The only bridge line NOT pre-rendered is the per-user color insight
("Colors like olive, rust, cream are where you'll look most intentional")
— that varies per user and is synthesized at runtime via /bridge/tts.

Usage:
    cd backend && python -m scripts.pre_render_bridge_audio
    cd backend && python -m scripts.pre_render_bridge_audio --force   # overwrite existing

Keep bridge line strings in sync with:
    frontend/src/hooks/usePostOnboardingBridge.ts

Rerun this script whenever those strings change OR the Eura voice ID
changes.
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
AUDIO_ROOT = _project_root / "frontend" / "assets" / "audio" / "eura" / "bridge"

# Cap concurrent Hume API requests to avoid tripping rate limits.
# Octave TTS rate limit is tier-dependent; 4 concurrent is safe for all tiers.
MAX_CONCURRENCY = 4


# -----------------------------------------------------------------------------
# Bridge line definitions — MUST match usePostOnboardingBridge.ts
# -----------------------------------------------------------------------------

# 12 color season openers — from seasonOpeners map
SEASON_OPENERS: dict[str, str] = {
    "warm_autumn": "You have Warm Autumn coloring — rich, earthy, and grounded.",
    "cool_winter": "You have Cool Winter coloring — sharp, high-contrast, and striking.",
    "warm_spring": "You have Warm Spring coloring — fresh, bright, and energizing.",
    "cool_summer": "You have Cool Summer coloring — soft, muted, and effortlessly elegant.",
    "deep_autumn": "Deep Autumn coloring — intense warmth with real depth.",
    "deep_winter": "Deep Winter coloring — bold contrast with cool undertones.",
    "light_spring": "Light Spring coloring — delicate warmth with a fresh glow.",
    "light_summer": "Light Summer coloring — gentle cool tones, soft and refined.",
    "soft_autumn": "Soft Autumn coloring — warm and understated, nothing too loud.",
    "soft_summer": "Soft Summer coloring — muted cool tones, quietly sophisticated.",
    "bright_spring": "Bright Spring coloring — clear, warm, and full of energy.",
    "bright_winter": "Bright Winter coloring — vivid contrast that commands attention.",
}

# 9 aesthetic lines — from aestheticLines map
# Note: `edgy` and `preppy` in the hook use runtime variables ($undertone, $season).
# For bundled audio we substitute static phrasings that don't reference variables.
# When these play, the hook must use the static version; when the runtime path
# fires (variables available), it can still use the dynamic version.
AESTHETIC_LINES: dict[str, str] = {
    "minimalist": "You gravitate toward clean lines — that works with your coloring because the palette shows up in the details, not everywhere.",
    "streetwear": "Your streetwear instinct works here — neutrals keep it grounded, and your palette punches through in the right pieces.",
    "classic": "Classic sensibility, strong palette — you're the type where people notice you're well-dressed but can't pinpoint why.",
    "bohemian": "That bohemian pull makes sense — your coloring handles layered, textured looks without getting lost.",
    # Static version — original uses ${undertone}. Rephrased to keep the vibe without the variable.
    "edgy": "Edgy with your coloring is a power move — the contrast between dark neutrals and your accent colors hits hard.",
    # Static version — original uses ${season}. Rephrased.
    "preppy": "Preppy and your coloring is a natural fit — it'll feel effortless, not try-hard.",
    "athleisure": "Athletic-leaning style with purpose — your palette keeps it from reading lazy.",
    "rugged": "That rugged instinct works — your coloring handles earth tones and heavy textures naturally.",
    "smart_casual": "Smart casual with your palette is effortless — polished without looking like you tried.",
}

# Standalone bridge lines
STANDALONE_LINES: dict[tuple[str, str], str] = {
    # (relative_dir, filename_without_ext): text
    ("", "closing"): "Let me show you what I mean.",
    # HANDOFF_LINE_NO_MOCK — coaching-first default (no mock outfit)
    (
        "",
        "handoff",
    ): "I've got a sense of your style already. To really dress you, I need to see what you actually own. Want to show me a few pieces?",
    # Location permission ask — plays just before iOS system prompt fires.
    # Framed around weather-aware outfit value (see project_location_permission_flow memory).
    (
        "",
        "location_ask",
    ): "One quick thing — mind sharing your location? I'll factor in the weather so I never suggest something wrong for it.",
}


# -----------------------------------------------------------------------------
# Runner
# -----------------------------------------------------------------------------


async def render_one(text: str, out_path: Path, force: bool, sem: asyncio.Semaphore) -> bool:
    """Synthesize one line and write to disk. Returns True if written."""
    if out_path.exists() and not force:
        logger.info(f"  SKIP (exists) {out_path.relative_to(_project_root)}")
        return False

    async with sem:
        audio = await synthesize_speech(text)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(audio)
    logger.info(f"  WROTE {out_path.relative_to(_project_root)} ({len(audio):,} bytes, {len(text)} chars)")
    return True


async def main(force: bool = False) -> int:
    sem = asyncio.Semaphore(MAX_CONCURRENCY)
    logger.info(f"Output: {AUDIO_ROOT}")
    if force:
        logger.info("--force: existing files will be overwritten")

    tasks = []

    # Season openers
    logger.info(f"Queuing {len(SEASON_OPENERS)} season openers...")
    for slug, text in SEASON_OPENERS.items():
        tasks.append(render_one(text, AUDIO_ROOT / "season_openers" / f"{slug}.mp3", force, sem))

    # Aesthetic lines
    logger.info(f"Queuing {len(AESTHETIC_LINES)} aesthetic lines...")
    for slug, text in AESTHETIC_LINES.items():
        tasks.append(render_one(text, AUDIO_ROOT / "aesthetics" / f"{slug}.mp3", force, sem))

    # Standalone lines
    logger.info(f"Queuing {len(STANDALONE_LINES)} standalone lines...")
    for (subdir, name), text in STANDALONE_LINES.items():
        out = AUDIO_ROOT / subdir / f"{name}.mp3" if subdir else AUDIO_ROOT / f"{name}.mp3"
        tasks.append(render_one(text, out, force, sem))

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
    parser = argparse.ArgumentParser(description="Pre-render bridge audio with Hume Octave")
    parser.add_argument("--force", action="store_true", help="Overwrite existing MP3s")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(force=args.force)))
