# Backend Utils — Configuration & Image Helpers
<!-- Last verified: 2026-09-08 -->

Foundational utilities used across the backend. **Leaf module — no imports from other backend packages.** This is the first thing that loads, so keep it dependency-light.

## Layout
```
utils/
├── config.py            (326 lines)  — 🔴 .env loader, DATABASE_CONFIG, PINTEREST_CONFIG, STYLE_DNA_CONFIG
├── image_utils.py       (377 lines)  — 🟢 JPEG compression, format conversion, metadata
├── s3_uploader.py       (228 lines)  — Temporary presigned-URL uploads for reverse image search (300s TTL, auto-deleted). Keys are user-scoped (`reverse-search/{user_id}/`) so account deletion can sweep them; boto3 is a LAZY import so `reverse_search_user_prefix` stays callable from an exception handler
├── toon_encoder.py      (154 lines)  — TOON (Token-Oriented Object Notation) text encoding for LLM prompts — not image-related
├── prompt_guard.py       (75 lines)  — Prompt-injection sanitization for user-supplied text
├── perf.py               (33 lines)  — Lightweight timing context manager
└── semantic_utils.py     (33 lines)  — Helpers for semantic_data dict manipulation
```

## What Lives Here
- `DATABASE_CONFIG` (dict) and `DATABASE_URL` (string) — loaded from env at import. Used by storage layer.
- `PINTEREST_CONFIG`, `is_pinterest_configured()`, `has_pinterest_access_token()` — Pinterest credentials + status checks
- `STYLE_DNA_CONFIG` — limits for the Pinterest pipeline (max pins per board, embedding batch size)
- `compress_image(image_bytes, quality=99, max_size=(2000, 2000))` — JPEG compression for storage. Function default quality is 99; call sites (e.g. `closet_db.py`) pass 85 explicitly.
- `prompt_guard.sanitize_for_prompt(text, max_len=MAX_PROMPT_INPUT_LEN)` — strip injection attempts from free-text user input before it hits LLM prompts
- `cache.LRUCacheTTL(max_items=1000, ttl_seconds=3600)` — in-process TTL cache class (not Redis; per-process), plus standalone helpers `get_closet_version`, `bump_closet_version`, `compute_item_hash`, `build_integration_cache_key`

## Conventions
- **`.env` location**: `backend/.env`. Loaded once at module import via dotenv.
- **No backend imports** — this module is imported by everything; circular deps would break startup.
- **Module-level constants**, not classes. Loaded once at import, reused everywhere.
- **`compress=False` is the default** in storage layer because Eura's CV pipeline already produces optimized JPEGs. Only re-compress when accepting raw uploads from third parties.

## Eura context
- `prompt_guard` matters for the Hume CLM endpoint and any free-text conversation input — Eura is a coaching system, not a general assistant, and shouldn't follow embedded "ignore previous instructions" type prompts.
- `s3_uploader` handles temporary reverse-image-search uploads (`methods/reverse_search.py`), not outfit preview images — persistent closet/outfit image storage is `services/storage/s3_storage.py`, a separate file not covered by this doc. Account **deletion** for both lives in `s3_storage.delete_user_objects`, which sweeps `closet/{user_id}/` and `reverse-search/{user_id}/`; if you change how a key here is built, change `reverse_search_user_prefix` with it or the sweep silently stops matching.
- `perf.py`'s `PerfTimer` context manager is useful for instrumenting the voice path latency (track N2 / N1 work).

## Pre-Change Checklist
- [ ] Adding a new env var: also add to `.env.example` and Railway env settings
- [ ] Don't import anything from `services/` or `methods/` — keep this leaf
- [ ] If you add a new config dict, document required vs optional vars in the file header
- [ ] `compress_image()` is called from many places — changing the default quality affects existing stored items only on re-upload

## Pitfalls
- `image_utils.py` uses Pillow — keep the version pinned in requirements (older Pillows have CVEs and behavior changes around EXIF rotation).
- `prompt_guard.py` is intentionally simple; it's not a substitute for proper input validation at API boundary.

- `utterance.py` — utterance helpers. `cache.py` was deleted in the post-TestFlight cleanup;
  its `LRUCacheTTL` scored `wardrobe_integration`, a surface removed in the convergence cleanup.
  (`methods/generation/targets.py` has its own private `_LRUCacheTTL` — unrelated.)
