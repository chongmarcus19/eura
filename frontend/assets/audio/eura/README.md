# Eura Audio Assets

Pre-rendered audio clips in Eura's voice. Bundled with the app for:

- **Zero runtime cost** — no TTS API call needed at playback time
- **Instant playback** — no network latency, works offline
- **Voice consistency** — same Hume voice as Live-mode EVI

## Voice

Voice files in this tree are generated using **Hume Octave TTS** with voice ID
`5add9038-28df-40a6-900c-2f736d008ab3` ("English Casual Conversationalist").
This is the same voice bound to the Hume EVI config for Live mode.

`onboarding/session_opener.wav` is the exception: it is a captured EVI 4-mini
response using that same voice, bundled as native PCM to better match the live
session that follows it. The older MP3 remains only as a reference take.

The two explicitly labeled sound-design cues are exceptions: `entrance.mp3`
and `precision_lock.mp3` contain no voice. Precision Lock is generated in-repo
from `frontend/scripts/generate-precision-lock-audio.js`.

If the Eura voice changes, all files in this tree must be regenerated.

## Directory structure

```
eura/
├── onboarding/          # Beats 2-6. COPY.md is the recording artifact.
│   ├── COPY.md          # Signed-off lines + filenames — render from this
│   ├── intro.mp3        # Beat 2
│   ├── reaction.mp3     # Beat 3
│   ├── location_ask.mp3 # Beat 3.5 — the city ask
│   ├── pinterest_ask.mp3 # Beat 4
│   ├── precision_lock.mp3 # Pre-Beat-2 arrival cue — generated in-repo
│   ├── entrance.mp3     # Beat 6 handoff cue — sound design, not a voice line
│   ├── session_opener.wav # Beat 6, active native PCM EVI 4-mini opener
│   └── session_opener.mp3 # Previous Octave reference take (unused)
│   # (Beat 5, the personalized readback, was cut — board first-session-coaching #6)
├── fillers/             # "thinking" / "let me see" — played during LLM latency
├── acks/                # "got it" / "nice" / "love it" — fast intent responses
└── transitions/         # "one sec" / "alright" — between-turn connective tissue
```

The `bridge/` tree (24 clips) was deleted along with `usePostOnboardingBridge`,
its only consumer. `fillers/`, `acks/` and `transitions/` are scaffolded and
still empty.

## Pre-render script

`backend/scripts/pre_render_bridge_audio.py` — Hume Octave, voice ID above.
Clip text lives in module-level dicts in that script (`STANDALONE_LINES`, keyed
by `(subdir, name)`); it takes no text arguments, only `--force`. Adding the
onboarding clips is a data-only addition to that dict.

`backend/scripts/pre_render_onboarding_audio.py` is a _different_ script, for the
server-side voice-onboarding prompts in `backend/assets/onboarding_audio/` — not
these.

## Script content

### `onboarding/`

See [`onboarding/COPY.md`](onboarding/COPY.md) — the signed-off lines, their
filenames, and the standing constraints on any new line. That file is the single
source; do not duplicate copy here.

### `fillers/`, `acks/`, `transitions/`

Not yet specified.
