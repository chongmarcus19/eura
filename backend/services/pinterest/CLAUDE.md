# Backend Services — Pinterest Integration
<!-- Last verified: 2026-09-08 -->

Pinterest is the cold-start input for Eura's Style DNA. Users connect their Pinterest during onboarding (optional) → boards → fashion-only pins → FashionCLIP embeddings → K-Means clusters → GPT-4V semantic analysis of representatives → Style DNA stored on the user. This gives Eura something to work with on day one before sessions accumulate.

## Layout
```
pinterest/
├── sync.py                       — 🟡 PinterestSyncService — full pipeline orchestrator
├── vocabulary.py                 — 🟡 Pinterest vocabulary
├── style_extractor.py     (552)  — Option B: clustering + GPT-4V → StyleProfile
├── client.py              (481)  — Pinterest API v5 wrapper (httpx async)
├── board_filter.py        (445)  — Fashion vs non-fashion board detection
├── oauth.py               (283)  — OAuth 2.0 (PKCE), state token CSRF protection
├── profile_computer.py    (265)  — Aggregate embedding + preferences → final profile
├── signal_extractor.py    (256)  — Extract specific style signals from pins
└── __init__.py             (30)  — Exports: PinterestOAuth, PinterestClient, PinterestSyncService
```

## Pipeline (one-shot per user; no incremental sync)
```
OAuth → access_token
  → fetch boards
  → BoardFilter: keep fashion boards (keyword + exclusion list, confidence threshold)
  → fetch pins (cap ~100 total)
  → async FashionCLIP: embed images, drop low-fashion-similarity (<0.12). **This step is LIVE.** An earlier version of this doc said it was "currently broken" because `sync.py` imported `AsyncFashionCLIP` from a non-existent `services.fashionclip.async_fashionclip`. That import was fixed — `sync.py:499` now reads `from services.computer_vision import get_async_fashionclip` and resolves. Verify with `python -c "from services.computer_vision import get_async_fashionclip"` before believing any claim that it is dead.
  → KMeans (6 clusters) → 2 representatives per cluster (12 images)
  → GPT-4V analyzes representatives → overall_style, color_palette, keywords
  → Aggregate embeddings (mean + L2 normalize) → 512-dim Style DNA vector
  → Store in user_style_dna with source="pinterest"
```

Cost: ~$0.20-0.30 per user (one-time).

## Conventions
- **Async throughout** (httpx, asyncio.gather for concurrent image downloads)
- **OAuth state tokens** stored in-memory with 10-min expiration (CSRF protection).
- **Write operations do exist**: `client.py`'s `create_board()`/`create_pin()` are live, called from `sync.py`'s `_create_and_seed_eura_board`, triggered by the live `/pinterest/create-board` endpoint (called by the frontend when a user views their Taste Profile — it creates and seeds a re-pinned "Eura board"). `oauth.py`'s `DEFAULT_SCOPES` includes `boards:write`/`pins:write`, and the actual OAuth call uses them unmodified. (`utils/config.py`'s `PINTEREST_CONFIG["scopes"]` is read-only-only but isn't the scope list actually requested — a separate, minor config inconsistency.)
- **Style DNA merging**: when user has both Pinterest + closet-derived signals, source becomes `"merged"` and `profile_computer.py` blends them. Pinterest weight decays over time as session signals accumulate.

## Eura context
- Pinterest is **optional** in onboarding. Skipping it means Style DNA bootstraps from explicit taste-swipe results + first-session coaching.
- The "rich flavor" of Style DNA (e.g. "Japanese minimal with relaxed tailoring") comes from GPT-4V analysis of the representatives — not from Pinterest's metadata. The output quality of `style_extractor.py` directly shapes how much Eura "gets" the user on session 1.
- Track `style_signals` table caps at 50 references per user — old signals get evicted as new ones come in. Don't try to keep everything.

## Pre-Change Checklist
- [ ] Pinterest API v5 has rate limits — be careful with batch size if you bump it from 100
- [ ] Embedding similarity threshold (0.12) for fashion filter — too high drops valid pins; too low admits noise. Test before changing.
- [ ] K-Means cluster count (6) is tuned for ~100 pins. If you raise the pin cap, retune clusters.
- [ ] Don't add features that auto-sync periodically — battery/cost reasons. One-time onboarding sync only.

## Pitfalls
- Pinterest's API silently truncates large board fetches — paginate or you'll miss content.
- `BoardFilter` uses keyword matching with exclusions (food, recipes, home decor, travel...). Adding new fashion keywords is safe; removing exclusions invites noise.
- The GPT-4V analysis prompt lives inline in `style_extractor.py` — extracting it into a `prompts/` template would be nice but isn't required.
- Failed OAuth (user denies) returns to the iOS app via deep link — don't change the redirect URI without coordinating with `app.config.js`.
