#!/usr/bin/env python3
"""Pre-render Eura's thinking-acks — the short sounds that cover the wait while she answers.

WHY THESE EXIST. A coaching turn measured 5,171ms median / 7,530ms p90 on 2026-09-01, and
~94% of that is model time. Streaming is blocked in both directions and the classifier is at
its model's floor, so the wait cannot be shortened — only covered. A stylist doesn't answer
instantly either; they say "mm, okay" and think. Four seconds of SILENCE reads as broken.

WAV, NOT MP3, AND THAT IS NOT A PREFERENCE. These play DURING a live Hume session, and
useHumeEVI's own note says expo-audio is released before Hume takes the audio graph — so the
only thing that can make a sound mid-session is the native module, which takes raw PCM lifted
out of a WAV header. Format must match what `extractPcmFromWavBase64` and the existing
cues/session_ready.wav assume:

    16-bit signed PCM, mono, 48000 Hz

An MP3 here renders silence at the moment it is meant to cover, with no error anywhere.

THE COPY IS NOT MINE TO WRITE. Lines live in assets/audio/eura/acks/COPY.md, mirroring the
onboarding convention, because what Eura says is a taste decision. The strings below must
match that file. Anything shipped from here is PROVISIONAL until a human signs the copy off.

A NOTE ON WHAT THESE MAY SAY. An ack fires BEFORE she has thought about the answer, so it may
not commit to anything — no "good question", no "I'd go with", nothing that implies a
direction she has not chosen yet. It buys ~4 seconds and must survive being followed by any
answer at all, including a disagreement.

Usage:
    cd backend && python -m scripts.pre_render_ack_audio
    cd backend && python -m scripts.pre_render_ack_audio --force   # re-render existing

Rerun whenever COPY.md changes OR the Eura voice ID changes.
"""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BACKEND_ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_BACKEND_ROOT / ".env")

from scripts.voice_loudness import normalize_in_place  # noqa: E402
from services.hume.octave import synthesize_speech  # noqa: E402

_PROJECT_ROOT = _BACKEND_ROOT.parent
AUDIO_ROOT = _PROJECT_ROOT / "frontend" / "assets" / "audio" / "eura" / "acks"

#: Acting direction, not identity — the voice id already carries who she is. Without this
#: Octave reads a two-word line as a statement; these have to land as thought, not as an
#: announcement, or the ack sounds like the beginning of an answer that never comes.
DELIVERY = (
    "A brief, quiet thinking sound — as if considering something for a moment before "
    "answering. Low energy, unhurried, trailing slightly. Not bright, not announcing."
)

#: Keys must match ACK_SINGLES in frontend/src/assets/euraAudio.ts, and the strings must match
#: assets/audio/eura/acks/COPY.md. A mismatch is a silent null at the moment of the pause —
#: not an error — which is the same failure mode the onboarding readbacks warn about.
LINES: dict[str, str] = {
    "mm_okay": "Mm, okay.",
    "right": "Right.",
    "let_me_think": "Let me think.",
    "one_sec": "One sec.",
    "okay_so": "Okay.",
}


def _to_native_pcm_wav(src: Path, dst: Path) -> None:
    """16-bit mono 48kHz, the format the native module and session_ready.wav both assume."""
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(src),
            "-ac",
            "1",
            "-ar",
            "48000",
            "-sample_fmt",
            "s16",
            str(dst),
        ],
        check=True,
    )


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="re-render clips that already exist")
    args = ap.parse_args()

    AUDIO_ROOT.mkdir(parents=True, exist_ok=True)
    rendered, skipped = 0, 0

    for key, text in LINES.items():
        out = AUDIO_ROOT / f"{key}.wav"
        if out.exists() and not args.force:
            print(f"  skip   {out.name}  (exists; --force to re-render)")
            skipped += 1
            continue
        audio = await synthesize_speech(text, audio_format="wav", description=DELIVERY)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp.write(audio)
            raw = Path(tmp.name)
        try:
            _to_native_pcm_wav(raw, out)
        finally:
            raw.unlink(missing_ok=True)
        # Octave hands back whatever level the take came out at. Unlevelled, these
        # one-word acks shipped 7 LU below the onboarding beats — half the
        # perceived volume, in the same session. See scripts/voice_loudness.py.
        gain = normalize_in_place(out)
        print(f'  render {out.name}  {out.stat().st_size:,} bytes  ({gain:+.2f} dB)  "{text}"')
        rendered += 1

    print(f"\n{rendered} rendered, {skipped} skipped -> {AUDIO_ROOT}")
    print("Register the keys in frontend/src/assets/euraAudio.ts (ACK_SINGLES).")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
