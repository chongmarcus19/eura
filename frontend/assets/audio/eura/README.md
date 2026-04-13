# Eura Audio Assets

Pre-rendered audio clips in Eura's voice. Bundled with the app for:

- **Zero runtime cost** — no TTS API call needed at playback time
- **Instant playback** — no network latency, works offline
- **Voice consistency** — same Hume voice as Live-mode EVI

## Voice

All files in this tree are generated using **Hume Octave TTS** with voice ID
`5add9038-28df-40a6-900c-2f736d008ab3` ("English Casual Conversationalist").
This is the same voice bound to the Hume EVI config for Live mode.

If the Eura voice changes, all files in this tree must be regenerated.

## Directory structure

```
eura/
├── bridge/              # Post-onboarding bridge monologue
│   ├── welcome_intro.mp3
│   ├── handoff.mp3
│   ├── season_openers/  # 12 season variants
│   │   ├── warm_autumn.mp3
│   │   ├── cool_winter.mp3
│   │   └── ... (etc)
│   └── aesthetics/      # ~9 aesthetic variants
│       ├── minimalist.mp3
│       ├── streetwear.mp3
│       └── ... (etc)
├── fillers/             # "thinking" / "let me see" — played during LLM latency
├── acks/                # "got it" / "nice" / "love it" — fast intent responses
└── transitions/         # "one sec" / "alright" — between-turn connective tissue
```

## Pre-render script (future)

A one-time Python script at `backend/scripts/pre_render_audio.py` will:
1. Loop through every template variant defined below
2. Call Hume Octave TTS for each (voice ID above)
3. Write MP3s to this directory
4. Run this before builds or manually when the script content changes

**Not yet implemented.** This directory is scaffolded but empty.

## Script content (what to pre-render)

### `bridge/`
Lines from `frontend/src/hooks/usePostOnboardingBridge.ts`:

- `welcome_intro.mp3` — reserved for first-open welcome (not yet in code)
- `handoff.mp3` — `HANDOFF_LINE_NO_MOCK` (coaching-first flow)
- `season_openers/<season>.mp3` — one per season from `seasonOpeners` map
  (12 variants: Warm Autumn, Cool Winter, Warm Spring, Cool Summer, Deep Autumn,
  Deep Winter, Light Spring, Light Summer, Soft Autumn, Soft Summer,
  Bright Spring, Bright Winter)
- `aesthetics/<aesthetic>.mp3` — one per aesthetic from `aestheticLines` map
  (minimalist, streetwear, classic, bohemian, edgy, preppy, athleisure, rugged,
  smart-casual)

### `fillers/`
To be defined. Target phrases: "thinking...", "let me see...", "ok so...", "hmm".

### `acks/`
To be defined. Target phrases: "got it", "nice", "love it", "perfect".

### `transitions/`
To be defined. Target phrases: "one sec", "alright".

## Runtime usage

`frontend/src/hooks/useBridgeTTS.ts` (future) will check for bundled asset
first, fall back to the backend `/bridge/tts` proxy endpoint only for
truly dynamic lines (the per-user color insight). Everything else plays
from this directory instantly.

The intent classifier (`backend/controller/intent_classifier.py`) will also
be able to route simple acks/fillers to bundled playback, bypassing LLM+TTS
generation for those turns.
