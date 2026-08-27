#!/usr/bin/env python3
"""
Print the ONBOARDING_TIMELINES entry for a rendered onboarding clip.

`src/assets/euraAudio.ts` carries, for every bundled clip, a fixed-rate RMS
envelope (what the orb animates to) and phrase captions on the same clock. Both
must come from the MP3 that actually ships — a guessed envelope drifts against
the audio and the orb pulses on silence.

Until now those numbers were produced by hand, which is why replacing a take was
a chore nobody wanted to do. This does the envelope exactly and gives the
captions a starting cut from the silence gaps; the caption TEXT and any nudging
of the boundaries is still a human call.

Usage:
    cd backend && python -m scripts.clip_timeline ../frontend/assets/audio/eura/onboarding/location_ask.mp3
    cd backend && python -m scripts.clip_timeline <clip.mp3> --phrases "First phrase." "Second phrase."

Requires ffmpeg on PATH (already required by the audio pipeline).
"""

from __future__ import annotations

import argparse
import math
import subprocess
import sys
from pathlib import Path

# Must match `envelopeStepMs` in the emitted entry — 20Hz, the rate the shipped
# envelopes already use.
STEP_MS = 50
SAMPLE_RATE = 48_000

# Below this fraction of the clip's peak, a step reads as silence and is emitted
# as a hard 0. The shipped envelopes are full of exact zeros between phrases;
# keeping that shape is what makes the orb settle rather than shimmer.
SILENCE_FLOOR = 0.10

# Peak the emitted envelope at this, not at 1.0. The hand-made envelopes already
# in euraAudio.ts top out between 0.53 and 0.75 with no reproducible rule behind
# the difference (the per-clip factor ranges 8x-11.7x against absolute RMS), so
# there is nothing exact to match. 0.75 is what the two loudest shipped clips
# use, and it keeps a new clip from driving the orb harder than any existing one.
PEAK_TARGET = 0.75

# A gap of at least this long is a phrase boundary rather than a word break.
GAP_MS_FOR_PHRASE_BREAK = 300


def decode_pcm(path: Path) -> bytes:
    """Decode to mono 16-bit PCM at SAMPLE_RATE via ffmpeg."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise SystemExit(f"ffmpeg failed: {proc.stderr.decode()[:400]}")
    return proc.stdout


def envelope(pcm: bytes) -> list[float]:
    """RMS per STEP_MS window, normalised to the clip's peak and floored."""
    import array

    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    per_step = SAMPLE_RATE * STEP_MS // 1000

    rms: list[float] = []
    for start in range(0, len(samples), per_step):
        window = samples[start : start + per_step]
        if not window:
            break
        total = sum(float(s) * float(s) for s in window)
        rms.append(math.sqrt(total / len(window)))

    peak = max(rms) if rms else 0.0
    if peak <= 0:
        return [0.0] * len(rms)
    return [0.0 if (v / peak) < SILENCE_FLOOR else round(v / peak * PEAK_TARGET, 2) for v in rms]


def phrase_spans(env: list[float]) -> list[tuple[int, int]]:
    """Voiced spans, merging gaps shorter than a phrase break."""
    min_gap_steps = GAP_MS_FOR_PHRASE_BREAK // STEP_MS
    spans: list[list[int]] = []
    run_start: int | None = None
    silence = 0

    for i, v in enumerate(env):
        if v > 0:
            if run_start is None:
                run_start = i
            elif silence and silence < min_gap_steps and spans and spans[-1][1] == run_start:
                pass
            silence = 0
        else:
            if run_start is not None:
                silence += 1
                if silence >= min_gap_steps:
                    spans.append([run_start, i - silence + 1])
                    run_start = None
                    silence = 0
    if run_start is not None:
        spans.append([run_start, len(env)])

    return [(a * STEP_MS, b * STEP_MS) for a, b in spans]


def main() -> int:
    parser = argparse.ArgumentParser(description="Emit an ONBOARDING_TIMELINES entry for a clip")
    parser.add_argument("clip", type=Path)
    parser.add_argument("--key", help="Timeline key (default: the filename in camelCase)")
    parser.add_argument("--phrases", nargs="*", default=[], help="Caption text, one per detected phrase")
    args = parser.parse_args()

    if not args.clip.exists():
        raise SystemExit(f"no such clip: {args.clip}")

    env = envelope(decode_pcm(args.clip))
    spans = phrase_spans(env)

    stem = args.clip.stem
    key = args.key or "".join(w if i == 0 else w.capitalize() for i, w in enumerate(stem.split("_")))

    print(f"  // {args.clip.name} — {len(env) * STEP_MS / 1000:.1f}s")
    print(f"  {key}: {{")
    print(f"    envelopeStepMs: {STEP_MS},")
    print(f"    envelope: [{', '.join(str(v) for v in env)}],")
    print("    captions: [")
    for i, (start, end) in enumerate(spans):
        text = args.phrases[i] if i < len(args.phrases) else "TODO"
        print(f'      {{ startMs: {start}, endMs: {end}, text: "{text}" }},')
    print("    ],")
    print("  },")
    if len(args.phrases) != len(spans):
        print(
            f"\n// NOTE: detected {len(spans)} phrase span(s), given {len(args.phrases)} caption(s).",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
