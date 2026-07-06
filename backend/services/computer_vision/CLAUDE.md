# Backend Services — Computer Vision
<!-- Last verified: 2026-04-15 -->

Eura's perception layer. Converts images into embeddings, segments, and color signals so the rest of the system can reason in text/vector space. This is what fires when the user has the camera on during a GRWM session — "what is Eura looking at?"

## Layout
```
computer_vision/
├── fashion_clip.py              (475)  — 🔴 Marqo-FashionCLIP embeddings (sync) — 512-dim
├── fashion_clip_async.py        (329)  — ⚫ DEAD IN PRODUCTION — see "Async vs Sync" below
├── color_analysis.py            (114)  — Warm/cool/neutral tone detection + tones_compatible
├── color_palette_analyzer.py    (221)  — Seasonal palette analysis from selfie
├── clothing_segmentor_fashn.py (1502)  — 🔴 FASHN API segmentation (primary production segmentor); also defines the `SegFormerB2Segmentor` class (there is no separate `clothing_segmentor.py` file)
├── clipseg_segmentor.py         (293)  — Alternative CLIPSeg (handheld items)
├── person_detector.py           (440)  — Detectron2 person detection (optional, gated)
├── cv_gate.py                          — ⚫ DEAD — its own docstring says "superseded by the pure `extract_seen_items` in `services/closet/extract.py`. Slated for deletion." Nothing imports it except a stale comment in `services/closet/seen_item.py`.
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
- Sync (`fashion_clip.py`) — used inside synchronous backend paths (storage, generation), and is the only genuinely live FashionCLIP consumer today
- Async (`fashion_clip_async.py`) — **effectively dead in production.** The live Pinterest sync code (`services/pinterest/sync.py`) does not import this module at all — it imports `AsyncFashionCLIP` from `services.fashionclip.async_fashionclip`, a module/directory that does not exist anywhere in the repo. That import is wrapped in a broad `try/except` and silently falls back to `fashionclip = None`, so Pinterest's "FashionCLIP pre-filter" is currently a silent no-op. The only real caller of `fashion_clip_async.py` is the offline script `scripts/populate_db_from_images.py`.
- Both wrap the same model conceptually. Don't load twice; share the cached model instance where it is actually used.

## Conventions
- **Models lazy-load** on first use. Don't import at module top-level if you can avoid it — keeps startup time bounded.
- **Image input as `bytes`** or `PIL.Image`, not file paths
- **Embeddings always L2-normalized** before storage (so `<#>` inner product equals cosine similarity)
- **Color tone**: warm (R > B + 15), cool (B > R + 15), neutral otherwise. Compatibility: same tone OK, neutral compatible with anything, warm+cool incompatible.

## Eura context
- CV pipeline only fires when **camera is active** (`camera_active=True`). Note: there's no "DJ mode" (camera-off-by-default) in the frontend — camera actually defaults **on** (`isVideoEnabled` defaults `true` in `LiveScreen.tsx`), so in practice the CV pipeline is live far more often than a camera-off default would imply. Track N2 in `EURA_CLAUDE_CODE_PLAN.md` adds parallel CV processing on VAD end-of-speech.
- iOS Vision framework gates frames before they reach this layer — only person-detected frames are sent to the backend. Saves CV cost.
- Coming with N0.1: this whole pipeline migrates from always-on EC2 to on-demand Modal. Code stays mostly the same; the `EC2_ML_HOST` proxy in `api/routes/ec2_proxy.py` switches endpoints.

## Pre-Change Checklist
- [ ] Touching FashionCLIP loading: confirm model cache still works (singleton pattern)
- [ ] Adding a new segmentation path: route through `image_processing.py` in controller, don't call directly from handlers
- [ ] Embedding dimension is 512 — DB schema (`vector(512)`) and similarity indexes assume this. Do not change models without a migration plan.
- [ ] If you change preprocessing (resize, normalize), embeddings change → existing closet items become unsearchable

## Pitfalls
- This is a **leaf module** — no imports from other backend packages. Keep it that way (other modules import from us, not vice versa).
- Detectron2 is optional and brittle to install (CUDA-dependent). The `person_detector.py` path is gated; iOS-side person detection (Vision framework) is the production gate.
- FASHN API has rate limits and cold starts. Cache aggressively for repeated frames during a single session.
- `clothing_segmentor_fashn.py` is 1,502 lines because it handles every handheld/worn/laid-flat variant + retry/fallback logic. Read existing branches before adding new ones.
