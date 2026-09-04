"""Loudness normalization for Eura's pre-rendered voice clips.

WHY THIS EXISTS. Hume Octave returns whatever level the take came out at, and
nothing downstream ever levelled it. Measured 2026-09-04 across the seven voice
clips actually shipped in the app:

    session_handoff  -26.5 LUFS      reaction         -31.7 LUFS
    location_ask     -28.1 LUFS      let_me_think     -33.8 LUFS
    pinterest_ask    -28.2 LUFS      one_sec          -33.9 LUFS
    intro            -30.5 LUFS

7.4 LU between the loudest and the quietest — the thinking acks land at roughly
half the perceived volume of the handoff, in the same session, at the same
system volume. That is the "some are louder than others" a user hears.

LINEAR GAIN, NOT `loudnorm`. ffmpeg's loudnorm filter is a dynamics processor:
in its single-pass form it compresses and limits to hit the target, which would
quietly re-perform takes that were chosen by ear. Every clip here is already
well below the target's headroom, so the whole correction is a constant gain —
measure, subtract, apply `volume`. The take is untouched; only its level moves.

TARGET. -27 LUFS, which is the level the LOUDEST shipped clip already sits at.
Chosen over a broadcast-style -16 deliberately: this audio is interleaved with
Hume's live EVI voice, which we do not control and cannot re-level, so raising
the bundled clips to a "correct" absolute target would make the authored beats
jump out against the live ones. Matching the existing ceiling closes the spread
without changing how loud the flow is overall — and guarantees no clip gets
louder than something that already shipped.

IDEMPOTENT. Re-running on a normalized file computes a gain of ~0 dB and skips
the re-encode entirely, so this is safe to wire into the render scripts and
safe to re-run over the tree.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

#: Integrated loudness every spoken clip is levelled to. See module docstring.
TARGET_LUFS = -27.0

#: True-peak ceiling. Nothing measured comes close (the loudest peak after
#: normalization is about -6 dBFS), but a clip re-rendered with a hotter take
#: must not be pushed into the codec's lap by a gain computed from an integrated
#: number that says nothing about peaks.
MAX_TRUE_PEAK_DBFS = -1.5

#: Gains below this are left alone. Two reasons, and the second is the load-bearing
#: one. An mp3 decode/encode round-trip is lossy, and this runs on every render.
#: More importantly, lame does not reproduce its input level exactly: a clip
#: levelled to -27.0 measures about -27.5 after encoding, so a threshold tighter
#: than that offset would re-encode the same file on every single run and grind
#: it down a generation at a time. 0.75 dB sits above the observed offset and
#: below the ~1 LU that is audible at all, which is also the tolerance `--check`
#: enforces.
MIN_GAIN_DB = 0.75

_I_RE = re.compile(r"^\s*I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", re.MULTILINE)
_PEAK_RE = re.compile(r"^\s*Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", re.MULTILINE)


class LoudnessError(RuntimeError):
    """ffmpeg was missing, or its output did not contain a measurement."""


def _ffmpeg(args: list[str]) -> str:
    try:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", *args],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:  # pragma: no cover - environment
        raise LoudnessError("ffmpeg not found on PATH") from exc
    if proc.returncode != 0:
        raise LoudnessError(f"ffmpeg failed: {proc.stderr[-2000:]}")
    return proc.stderr


def measure(path: Path) -> tuple[float, float]:
    """Return (integrated LUFS, true peak dBFS) for one file.

    EBU R128 integrated loudness is specified for programme material and gets
    noisy under about three seconds — several clips here are barely one. It is
    still the right measure: the alternative (plain RMS) counts the silence
    around a short line and reports a one-word ack as quieter than it sounds,
    which is the exact error that would make this pass overcorrect. The gating
    in R128 is what stops that. Spot-checked against max-momentary across all
    seven clips, which tracked it within about 2 LU throughout.
    """
    out = _ffmpeg(["-i", str(path), "-filter:a", "ebur128=peak=true", "-f", "null", "-"])
    summary = out.rsplit("Summary:", 1)[-1]
    i_match = _I_RE.search(summary)
    peak_match = _PEAK_RE.search(summary)
    if not i_match or not peak_match:
        raise LoudnessError(f"no ebur128 summary for {path.name}")
    return float(i_match.group(1)), float(peak_match.group(1))


def normalize_in_place(path: Path, target_lufs: float = TARGET_LUFS) -> float:
    """Level one clip to `target_lufs`. Returns the gain applied, in dB.

    Encodes back to the file's own format at its own parameters — mono 48 kHz
    s16 for the ack WAVs (the format the native audio module assumes), 128k mp3
    for the onboarding beats. Writes via a temp file and moves into place, so a
    failure mid-encode cannot leave a truncated asset in the app bundle.
    """
    loudness, peak = measure(path)
    gain = target_lufs - loudness

    # Never let the gain push the peak past the ceiling. In practice this never
    # binds today; it is here so a future hot take fails quiet instead of loud.
    headroom = MAX_TRUE_PEAK_DBFS - peak
    if gain > headroom:
        gain = headroom

    if abs(gain) < MIN_GAIN_DB:
        return 0.0

    suffix = path.suffix.lower()
    if suffix == ".wav":
        codec_args = ["-ac", "1", "-ar", "48000", "-sample_fmt", "s16"]
    elif suffix == ".mp3":
        codec_args = ["-ac", "1", "-ar", "48000", "-c:a", "libmp3lame", "-b:a", "128k"]
    else:
        raise LoudnessError(f"unsupported audio format: {path.name}")

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        dst = Path(tmp.name)
    try:
        _ffmpeg(
            [
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(path),
                "-filter:a",
                f"volume={gain:.2f}dB",
                *codec_args,
                str(dst),
            ]
        )
        shutil.move(str(dst), str(path))
    finally:
        dst.unlink(missing_ok=True)

    return gain


# -----------------------------------------------------------------------------
# CLI
# -----------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parents[2]
_EURA_AUDIO = _REPO_ROOT / "frontend" / "assets" / "audio" / "eura"

#: The clips that are Eura SPEAKING. Deliberately not every file under
#: assets/audio/eura: `precision_lock.mp3` (a musical swell with 20 LU of its own
#: range), `entrance.mp3` and `cues/session_ready.wav` are sound design, mixed by
#: ear against the animation they sit under. Levelling those to a speech target
#: would flatten the swell and make a cue that is meant to be barely there into
#: an announcement.
_BUNDLED_VOICE: tuple[Path, ...] = (
    _EURA_AUDIO / "onboarding" / "intro.mp3",
    _EURA_AUDIO / "onboarding" / "reaction.mp3",
    _EURA_AUDIO / "onboarding" / "pinterest_ask.mp3",
    _EURA_AUDIO / "onboarding" / "location_ask.mp3",
    _EURA_AUDIO / "onboarding" / "session_handoff.mp3",
    _EURA_AUDIO / "acks" / "let_me_think.wav",
    _EURA_AUDIO / "acks" / "one_sec.wav",
)


#: The spoken onboarding questions, served from the backend rather than bundled
#: in the app. Same voice, same TTS, same problem — and worse in practice,
#: because these play one after another inside a single flow: they measured
#: -29.2 to -35.3 LUFS, so the user heard Eura get quieter question by question.
#:
#: The filenames are content-addressed over the prompt TEXT and the voice id, not
#: over the bytes (see pre_render_onboarding_audio.py), so re-levelling a clip
#: correctly keeps its name — it is the same prompt in the same voice. The one
#: consequence worth knowing: any copy already uploaded to S3 is cached
#: `immutable`, so a bucket that was populated before this pass keeps serving the
#: un-levelled take until those objects are replaced.
def _hosted_voice() -> tuple[Path, ...]:
    hosted = _REPO_ROOT / "backend" / "assets" / "onboarding_audio"
    return tuple(sorted(hosted.glob("v*/*.mp3")))


VOICE_CLIPS: tuple[Path, ...] = _BUNDLED_VOICE + _hosted_voice()


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(
        description="Level Eura's pre-rendered voice clips to a common loudness.",
    )
    ap.add_argument("paths", nargs="*", type=Path, help="clips to level (default: the shipped voice set)")
    ap.add_argument("--target", type=float, default=TARGET_LUFS, help=f"integrated LUFS (default {TARGET_LUFS})")
    ap.add_argument("--check", action="store_true", help="measure only; exit 1 if any clip is off target")
    args = ap.parse_args()

    paths = args.paths or list(VOICE_CLIPS)
    off_target = 0

    for path in paths:
        if not path.exists():
            print(f"  MISSING {path}")
            off_target += 1
            continue
        loudness, peak = measure(path)
        if args.check:
            drift = args.target - loudness
            flag = "" if abs(drift) < 1.0 else f"   <- {drift:+.1f} LU off target"
            print(f"  {path.name:<24} {loudness:>7.1f} LUFS  peak {peak:>6.1f} dBFS{flag}")
            if abs(drift) >= 1.0:
                off_target += 1
            continue
        gain = normalize_in_place(path, args.target)
        after, after_peak = measure(path)
        verb = "levelled" if gain else "unchanged"
        print(
            f"  {path.name:<24} {loudness:>7.1f} -> {after:>6.1f} LUFS  ({gain:+.2f} dB, peak {after_peak:.1f})  {verb}"
        )

    return 1 if (args.check and off_target) else 0


if __name__ == "__main__":
    raise SystemExit(main())
