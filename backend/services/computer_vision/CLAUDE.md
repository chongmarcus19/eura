# Backend Services — Computer Vision
<!-- Last verified: 2026-09-08 -->

Eura's perception layer. Converts images into embeddings, segments, and color signals so the rest of the system can reason in text/vector space. This is what fires when the user has the camera on during a GRWM session — "what is Eura looking at?"

## Layout
```
computer_vision/
├── fashion_clip.py              (475)  — 🔴 Marqo-FashionCLIP embeddings (sync) — 512-dim
├── fashion_clip_async.py        (329)  — 🟡 LIVE — the Pinterest pre-filter path
├── color_analysis.py            (114)  — Warm/cool/neutral tone detection + tones_compatible
├── color_palette_analyzer.py    (221)  — Seasonal palette analysis from selfie
├── clothing_segmentor_fashn.py (1502)  — 🔴 FASHN API segmentation (primary production segmentor); also defines the `SegFormerB2Segmentor` class (there is no separate `clothing_segmentor.py` file)
├── clipseg_segmentor.py         (293)  — Alternative CLIPSeg (handheld items)
├── prompts/                              — CV-specific prompts (e.g. for FASHN routing)
└── __init__.py                   (54)  — Public API exports
```

## What Each Segmentor Is For
- **SegFormer B2** (`SegFormerB2Segmentor` class inside `clothing_segmentor_fashn.py`) — best for worn items in full-body camera frames during coaching sessions
- **FASHN API** (`clothing_segmentor_fashn.py`) — primary production segmentor, called for both worn and handheld items
- **rembg** — live in production, not just pipeline scripts: `controller/image_processing.py` has a non-worn-item branch that uses rembg background removal instead of FASHN, gated by the `CV_NONWORN_MODEL` env var (`utils/config.py`)
- **CLIPSeg** (`clipseg_segmentor.py`) — fallback for handheld items where FASHN fails

The handheld vs worn vs laid-flat decision is made by `analyze_frame_comprehensive` in `services/llm/openai_client.py` (GPT-4V classifies image_type → controller routes to correct segmentor). A known bug previously misrouted handheld items to a worn-only segmentor — fix is in `controller/image_processing.py` using GPT-4V's category to pick the correct FASHN endpoint.

## FashionCLIP
- Model: `Marqo/marqo-fashionCLIP` via `open_clip_torch`
- Output: 512-dim L2-normalized vectors (image and text)
- Used by: `services/storage/closet_db.py` (similarity search). The `methods/generation/` import exists (`complementary.py`) but that whole module is routing-severed post-Phase 0 (no live entry points). The `services/pinterest/` "style DNA clustering" consumer is currently broken — see below.
- Loaded once at module level — `load_fashionclip_model()` is idempotent

## Async vs Sync
`fashion_clip.py` is the synchronous path. `fashion_clip_async.py` is **live**, not dead: it is
the Pinterest pre-filter, reached via `get_async_fashionclip()` exported from this package's
`__init__.py` and imported at `services/pinterest/sync.py:499`.

A previous version of this doc said the async class was "silently broken" because
`sync.py` imported it from a non-existent `services.fashionclip.async_fashionclip`. That import
was fixed; the module resolves and runs. Verify with
`python -c "from services.computer_vision import get_async_fashionclip"` before believing any
claim in this file that it is dead.


## Conventions
- **Models lazy-load** on first use. Don't import at module top-level if you can avoid it — keeps startup time bounded.
- **Image input as `bytes`** or `PIL.Image`, not file paths
- **Embeddings always L2-normalized** before storage (so `<#>` inner product equals cosine similarity)
- **Color tone**: warm (R > B + 15), cool (B > R + 15), neutral otherwise. Compatibility: same tone OK, neutral compatible with anything, warm+cool incompatible.

## Eura context
- CV fires only on explicit invocation. The camera is **blind by default**: it exists only while `CameraInvocationSheet` is open (`frontend/src/screens/LiveScreen.tsx`), a frame is posted to `controller/camera_transport.receive_invocation_frame`, and THAT is what sets `camera_active`. An earlier version of this doc claimed the camera "defaults **on** (`isVideoEnabled` defaults `true` in LiveScreen.tsx)" — **that is false and `isVideoEnabled` no longer exists anywhere in the frontend.** The invocation-only model is real, and it is a stated privacy guarantee; do not reintroduce a passive-capture path.
- iOS Vision framework gates frames before they reach this layer — only person-detected frames are sent to the backend. Saves CV cost.

## Pre-Change Checklist
- [ ] Touching FashionCLIP loading: confirm model cache still works (singleton pattern)
- [ ] Adding a new segmentation path: route through `image_processing.py` in controller, don't call directly from handlers
- [ ] Embedding dimension is 512 — DB schema (`vector(512)`) and similarity indexes assume this. Do not change models without a migration plan.
- [ ] If you change preprocessing (resize, normalize), embeddings change → existing closet items become unsearchable

## Pitfalls
- This is a **leaf module** — no imports from other backend packages. Keep it that way (other modules import from us, not vice versa).
- FASHN API has rate limits and cold starts. Cache aggressively for repeated frames during a single session.
- `clothing_segmentor_fashn.py` is 1,502 lines because it handles every handheld/worn/laid-flat variant + retry/fallback logic. Read existing branches before adding new ones.
