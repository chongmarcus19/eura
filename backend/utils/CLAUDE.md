# Backend Utils — Configuration & Image Helpers
<!-- Last verified: 2026-04-15 -->

Foundational utilities used across the backend. **Leaf module — no imports from other backend packages.** This is the first thing that loads, so keep it dependency-light.

## Layout
```
utils/
├── config.py            (149 lines)  — 🔴 .env loader, DATABASE_CONFIG, PINTEREST_CONFIG, STYLE_DNA_CONFIG
├── image_utils.py       (377 lines)  — 🟢 JPEG compression, format conversion, metadata
├── cache.py             (112 lines)  — In-process TTL cache helpers
├── s3_uploader.py       (183 lines)  — S3 upload helper (used for outfit previews / inspo cards)
├── toon_encoder.py      (154 lines)  — Toon-style image encoding (preview generation)
├── prompt_guard.py       (75 lines)  — Prompt-injection sanitization for user-supplied text
├── perf.py               (33 lines)  — Lightweight timing decorators
└── semantic_utils.py     (33 lines)  — Helpers for semantic_data dict manipulation
```

## What Lives Here
- `DATABASE_CONFIG` (dict) and `DATABASE_URL` (string) — loaded from env at import. Used by storage layer.
- `PINTEREST_CONFIG`, `is_pinterest_configured()`, `has_pinterest_access_token()` — Pinterest credentials + status checks
- `STYLE_DNA_CONFIG` — limits for the Pinterest pipeline (max pins per board, embedding batch size)
- `compress_image(bytes, quality=85)` — JPEG compression for storage. Default quality 85.
- `prompt_guard.sanitize_user_text()` — strip injection attempts from free-text user input before it hits LLM prompts
- `cache.cached(ttl_seconds)` — in-process TTL cache decorator (not Redis; per-process)

## Conventions
- **`.env` location**: `backend/.env`. Loaded once at module import via dotenv.
- **No backend imports** — this module is imported by everything; circular deps would break startup.
- **Module-level constants**, not classes. Loaded once at import, reused everywhere.
- **`compress=False` is the default** in storage layer because Eura's CV pipeline already produces optimized JPEGs. Only re-compress when accepting raw uploads from third parties.

## Eura context
- `prompt_guard` matters for the Hume CLM endpoint and any free-text conversation input — Eura is a coaching system, not a general assistant, and shouldn't follow embedded "ignore previous instructions" type prompts.
- `s3_uploader` is used for outfit preview images on the inspo feed — when "Eura Creates" cards (track N6) ship, this gets heavier traffic. Watch IAM perms there.
- `perf.py` decorators are useful for instrumenting the voice path latency (track N2 / N1 work).

## Pre-Change Checklist
- [ ] Adding a new env var: also add to `.env.example` and Railway env settings
- [ ] Don't import anything from `services/` or `methods/` — keep this leaf
- [ ] If you add a new config dict, document required vs optional vars in the file header
- [ ] `compress_image()` is called from many places — changing the default quality affects existing stored items only on re-upload

## Pitfalls
- `cache.py` is process-local. On Railway (single worker) that's fine; multi-worker would need Redis.
- `image_utils.py` uses Pillow — keep the version pinned in requirements (older Pillows have CVEs and behavior changes around EXIF rotation).
- `prompt_guard.py` is intentionally simple; it's not a substitute for proper input validation at API boundary.
