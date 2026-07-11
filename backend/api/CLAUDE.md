# Backend API — RESTful Interface
<!-- Last verified: 2026-07-06 -->

The HTTP boundary between the iOS app and Eura's backend logic. FastAPI router-based, JWT-authenticated, Pydantic-validated. **All client-visible behavior flows through here** — breaking schema changes break the iOS app immediately.

## Layout
```
api/
├── main.py        (519 lines)  — FastAPI app, middleware, lifespan, migration runner
├── auth.py        (372 lines)  — JWT issuance/validation, password hashing, rate limiter 🟡
├── schemas.py    (1345 lines)  — Pydantic request/response models 🟢
├── models.py     (2218 lines)  — DB models for auth/extended tables 🟡
└── routes/       (19 files, ~11,520 lines total)
    ├── auth.py            (581)  — register/login/refresh/reset 🟡
    ├── user.py            (350)  — profile, style preferences 🟢
    ├── closet.py          (336)  — item read/thumbnail/wear/untag (CRUD retired, PR #358) 🟢
    ├── outfits.py        (1330)  — outfit CRUD, generation, scheduling, visualize 🔴
    ├── conversation.py    (691)  — text/voice chat, controller invocation 🟡
    ├── pinterest.py       (821)  — OAuth, board sync, Style DNA 🟡
    ├── hume.py            (620)  — Hume EVI tokens, sidecar handshake 🟡
    ├── bridge.py          (754)  — Post-onboarding bridge (mock-closet → outfit) 🟡
    ├── mart.py            (836)  — Eura Mart shopping discovery 🟡
    ├── tracking.py       (1079)  — User analytics + outcome logging 🟡
    ├── inspo.py           (408)  — Inspo-feed outfit generation, swipe/tap tracking 🟡
    ├── memories.py        (132)  — User memory CRUD 🟢
    ├── daily_snaps.py     (131)  — Daily inspo snaps 🟢
    ├── photo_grading.py   (348)  — Photo quality scoring 🟢
    ├── color_analysis.py  (223)  — Selfie → seasonal palette 🟢
    ├── style_signals.py   (206)  — Pinterest-style reference uploads 🟢
    ├── profile.py         (408)  — Extended profile 🟢
    ├── ec2_proxy.py       (130)  — Proxy to EC2_ML_HOST (Modal/EC2 CV) 🟢
    └── waitlist.py         (87)  — Waitlist signup 🟢
```

## Conventions
- **Response shape**: `{"success": bool, "data": T | null, "error": str | null}`. Wrap with `ApiResponse` from `schemas.py`. The iOS axios interceptor unwraps to `response.data.data`.
- **Field naming**: snake_case in Python, camelCase in JSON (Pydantic `Field(alias="...")` handles conversion).
- **Auth**: `current_user: dict = Depends(get_current_user)` — pulls `user_id` from JWT. Use `get_current_user_optional` for endpoints that work logged-out.
- **Rate limiting**: `rate_limiter.is_rate_limited(f"action:{user_id}", limit, window_seconds)` — in-memory only (single-process).
- **Errors**: Raise `HTTPException(status_code=..., detail=..., headers={"X-Error-Code": "CONST"})`. Frontend reads `X-Error-Code` for branching.
- **New routes** must be imported and `app.include_router(...)`-registered in `main.py`.

## Pre-Change Checklist
- [ ] Will this break iOS schema expectations? (grep `frontend/src/services/api/` for the affected fields)
- [ ] Adding a required request field breaks every existing client — make it Optional and default it
- [ ] Removing a response field breaks the app silently — keep it (return `null` if needed) or coordinate a release
- [ ] If touching `auth.py`, verify token-format compatibility — old tokens in clients must still validate

## Eura context for new endpoints
- **Coaching first.** Endpoints that serve the Eura Live screen (voice CLM, sidecar, frame ingest) are highest priority — first-session quality is the #1 metric.
- **Closet endpoints support passive accumulation**, not upload-first onboarding. Don't introduce flows that require a populated closet to function.
- The `bridge.py` route serves the post-onboarding three-beat flow (Style Read → First Outfit → Handoff). It queries a *mock* user's closet items while authenticated as the real user — by design.
- The `ec2_proxy.py` route fronts CV calls; `EC2_ML_HOST` env var routes between EC2 and Modal (track N0.1 in `EURA_CLAUDE_CODE_PLAN.md`).

## Pitfalls
- Rate limiter is in-memory: meaningless on multi-worker deploys (Railway runs one worker — fine for now).
- `closet.py` and `outfits.py` are too large; if splitting, keep paths/router prefixes identical to avoid frontend changes.
- The `/conversation/*` routes share state with the Hume CLM endpoint via `MiraController` — changing the controller's signature breaks both.
