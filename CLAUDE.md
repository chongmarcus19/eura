# Eura
<!-- Last verified: 2026-07-06 -->

Eura is a voice-first, taste-first AI style coach for iOS. Users tap a button to
talk to her, and she explicitly looks through the camera only when invited
("Eura, look at this" / "rate me"). She learns taste through conversation —
there is no closet for the user to populate or manage (Eura keeps an internal
wardrobe model she never surfaces). The codebase still uses "Mira" in many filenames.

The product's center of gravity is the **fashion knowledge layer** — stylist-level
judgment about proportion, color, occasion, layering, and brand positioning. That
layer is what makes Eura visibly better than ChatGPT from session one.

See `docs/analysis/EURA_PRODUCT_REPORT_UPDATED.md` and `docs/plans/EURA_CLAUDE_CODE_PLAN.md` for full context.

## Do Not Modify Without Explicit Ask

### Active high-risk files
Critical, in active use, affect multiple systems. Never edit as a side effect of adjacent work:
- `backend/controller/mira_controller.py` (1,874 lines — orchestration router)
- `backend/controller/handlers/` (6 handler mixins + `__init__.py`, ~4,917 lines — handler logic)
- `backend/prompts/eura_coaching_system.py` (coaching system prompt — taste identity, phrasing discipline)
- `backend/api/auth.py` (372 lines — JWT auth, password hashing, rate limiter)
- `backend/services/storage/closet_db.py` (2,506 lines — ThreadedConnectionPool, all DB access)
- `backend/services/storage/schema.sql` (base DB schema — NOTE: no longer fully canonical; missing tables added by migrations 027+ such as `raw_session_logs`, `distilled_sessions`, `product_library`, `verdict_artifacts` (055). NB `conversational_entries` was added by 027 and later DROPPED by 049 — heard items now live on `closet_items` (`source='heard'`). Treat `migrations/*.sql` as the source of truth for current schema state, not this file alone.)
- `backend/migrations/*.sql` (applied migrations)
- `backend/api/routes/hume.py` — PRODUCTION CLM endpoint + WebSocket sidecar (mounted in the main app; this is what the phone hits via Railway). This is now the ONLY CLM/sidecar implementation — the standalone `hume/` variant on port 8100 was deleted (nobody ran it, and it silently drifted from prod).

### Dormant files
Routing-severed or retired. Do not modify because they're not in active use, not because they're load-bearing:
- `backend/methods/generation/` (9 modules + `__init__.py`, ~7,039 lines — outfit generation pipeline). **Dormancy is by ROUTING, not by a gate.** There is no runtime gate over this package — the only flag in it is `USE_SCORECARD_GENERATION` (`__init__.py`), which picks between two scorers and defaults ON. Individual symbols stay reachable through top-level imports in the handlers, and one of them (`suggest_complementary_items`) ran on a live prod turn on 2026-09-02 for 117 seconds before that call site was deleted. Treat "dormant" as "no user phrase routes to the pipeline", and check the call site before assuming a symbol here is cold.
- `backend/methods/outfit_scorecard.py` (533 lines — outfit quality evaluation; dormant)

## Architecture
```
iOS App (Expo/React Native)
    ↓ REST (https://api.eura.style)
    ↓ Button-activated mic (no wake word, no always-on)
    ↓ Camera invoked explicitly per request (no continuous capture)
FastAPI Backend (port 8000)
    ├── api/routes/             19 route files (HTTP interface)
    ├── controller/             Intent classification, session state, response formatting
    ├── prompts/                Coaching system prompts (eura_coaching_system.py)
    │                           + fashion_reasoning.py (structured fashion knowledge — live)
    ├── services/fashion/       Fashion knowledge layer (LIVE — center of gravity): curated
    │                           corpus (knowledge_selector + knowledge_store, 277 entries),
    │                           brand_graph, and Tavily live-search enrichment (web_enrichment)
    ├── services/computer_vision/   Invocation-only camera scoring (gpt-4o-mini on explicit camera invoke)
    │                           + fire-and-forget wardrobe extraction into the internal closet
    ├── methods/                Fashion AI logic (generation pipeline dormant — see "Dormant files")
    ├── services/storage/       PostgreSQL + pgvector (ThreadedConnectionPool)
    └── services/llm/           OpenAI / Gemini / Anthropic clients, task-routed via model_router

Hume EVI Voice
    → CLM endpoint + WebSocket sidecar: api/routes/hume.py (mounted in the main
      FastAPI app — what Railway runs). This is the only implementation; the standalone
      hume/ variant on port 8100 was removed.
    → CLM wraps MiraController.process_user_request()
    → Coaching LLM is Claude Sonnet 4.6 (not GPT-4o, not Gemini — see services/llm/model_router.py)
    → Hume handles STT/TTS/VAD as a single service
```

Voice transport runs on Hume EVI. The previous LiveKit + Deepgram STT + OpenAI TTS + Silero VAD stack has been retired; the `livekit/` directory has been removed.

Computer vision is **invocation-only** — there is no continuous CV pipeline and no passive capture. The camera turns on for a 2–3 second window when the user explicitly asks ("Eura, look at this" / "rate me"), one follow-up look is allowed, then it's off. On each invocation a **fire-and-forget background pipeline** segments the visible garments (SegFormer/u2net) and FashionCLIP-embeds each crop into the **internal closet** (see Key Product Decisions) — full frames are discarded, only per-garment crops persist, and this never blocks the voice path.

## Roadmap
Current phase priorities. Where work is happening now:

1. **Phase A — Foundation:** ✅ Shipped (taste identity, phrasing discipline)
2. **Phase B — Fashion Knowledge:** 🔄 Current priority (`services/fashion/`, `prompts/fashion_reasoning.py`)
3. **Phase C — Visual Output + Mart v1:** 🔄 In progress, not "Next" — `mart_router` is live in `api/main.py`; `services/mart/` (harness, sim, cache) has dozens of shipped increments (taste-alignment scoring, source-quality stage, open-web-primary shop path, no-repeat windowing)
4. **Phase D — Camera Invocation:** ✅ Live, not "Next" — the invocation loop (she invokes → camera opens → frame arrives → she coaches it) is wired end-to-end through `MiraController`; `extract_seen_items` (`services/closet/extract.py`) is the current pipeline, superseding the deprecated `cv_gate.py`. NOTE (2026-07-14): `camera_active` — the "Camera Mode" flag gating the speculative/parallel scoring path — was NOT actually set by anything in prod until the frame-arrival wiring in `controller/camera_transport.receive_invocation_frame`. Camera Mode is now entered when a photo lands and left when the sheet closes; earlier claims that "the FSM flips it from the transcript" were wrong.
5. **Phase E — Proactive Outreach:** 🔄 Initial slice shipped 2026-07-05, not "Planned" — Eura proactively offers to shop a wardrobe gap and routes a bare confirm to a real product search (commits `97fb64e`, `6db97b6`, board "Problem 6")
6. **Phase F — Expand to Women:** Planned (post-validation)

## Key Product Decisions
Resolved decisions that should shape suggestions and design:

- **Taste-first, not closet-first.** No *user-facing* closet — no uploads, no inventory grid, no wardrobe UI the user ever sees or manages. Internally Eura keeps a two-track wardrobe model: **seen items** (camera reads → segmented crops + FashionCLIP embeddings in `closet_items`) and **heard items** (conversation → lightweight text records, separate from `known_facts`). Mart purchases are bought-source closet items at highest confidence.
- **Internal closet: design ratified (2026-07-02), build pending.** Seen-items schema settled (`closet_items`: description, role, category, source seen/bought, confidence with decay, color[], brand, status active/no_longer_owned, S3 crop, FashionCLIP `VECTOR 512`). Heard items are persisted on `closet_items` with `source='heard'` (PR #308) — carrying a `confidence` column with read-time decay and a FashionCLIP `text_embedding`; the earlier `conversational_entries` table (mig 027) was DROPPED in mig 049. Looks integration deferred ("look minus closet = shopping list", but separable). Users never see it.
- **Fashion knowledge layer is the product's center of gravity.** Structured as conditional decision trees with exceptions (not prose). Highest build priority.
- **Explicit camera invocation (Meta Ray-Ban model)**, not continuous capture. Camera off by default; clear UI signal when active.
- **Button-activated voice**, not wake word. No "Hey Eura," no always-on mic.
- **A2 positioning:** relationship at the door, discovery inside.
- **Men-first launch** (under validation via interviews).
- **Wardrobe learning is silent and internal, two-track** — seen (camera, structured + visual) and heard (conversation, text-only). No user-facing ingestion or management surface.
- **Visual artifacts are fire-and-forget** — never block voice on card rendering.

## Development Commands
```bash
# One-time per clone — enables the curated-data guard (see "Curated data" below)
git config core.hooksPath .githooks

# Backend
cd backend && uvicorn api.main:app --reload --host 0.0.0.0 --port 8000

# Frontend
cd frontend && npx expo start          # Dev server
cd frontend && npx expo run:ios        # iOS Simulator (required for native audio)

# Hume CLM + sidecar are served by the main backend (api/routes/hume.py) —
# no separate process. Point Hume's CLM at the backend's /chat/completions.

# Tests
cd backend && pytest tests/

# Health check
curl http://localhost:8000/health

# Full stack
./build_and_run.sh start
```

## Critical Conventions

### API Response Contract
Every backend endpoint returns this shape. Do not change field names — the iOS app depends on them:
```json
{"success": true, "data": <T | null>, "error": <string | null>}
```
Errors include an `X-Error-Code` header for frontend error handling.

### Authentication
All protected endpoints use FastAPI dependency injection:
```python
@router.get("/endpoint")
async def my_endpoint(current_user: dict = Depends(get_current_user)):
    user_id = current_user["user_id"]
```

### Database Access
Always use the context manager (auto-commit on success, auto-rollback on exception):
```python
db = ClosetDatabase()
with db.get_connection() as conn:
    cursor = conn.cursor()  # RealDictCursor
    cursor.execute("SELECT ... WHERE user_id = %s", (user_id,))
```
**Never** use f-strings in SQL. Always `%s` parameterized queries. Always scope by `user_id`.

## EC2 Dual-Instance Setup
Two parallel Eura instances share this EC2 and PostgreSQL:
- `/home/ubuntu/<founder>/Mira` — Marcus's instance
- `/home/ubuntu/<founder>/Mira` — cofounder's instance

## Curated data — travels alone, never as a passenger
`backend/services/fashion/data/brand_graph.jsonl` and `entries.jsonl` are **human-vouched**.
The vouching gate is that their PRs (`#215`, `#246`) stay open until a human has vetted the
additions — and both of us pull those branches locally to work with the data without merging.

The trap: `brand_edge_merge` writes into the **tracked** file in place, so the vouched file
and the working file are the same file. On 2026-07-06, `f9a9192` — a commit about the sandbox,
on `fix/sourcer-footwear` — swept both data files in alongside nine other files. 74 unvouched
brands and 2 un-vetted fit rules went live for eight days, and it wiped the accessory curation
from `e9bafbf` on the way in: `belts` went to **zero brands graph-wide**, so Eura stopped
believing anyone made a belt.

Every brand row also carries a `provenance` block (`backend/services/fashion/brand_provenance.py`):
`source` (founder_authored | auto_imported | cc_generated | unvetted) plus `vetted_by`/`vetted_at`
for the human pass. `brand_graph_merge` stamps every new row automatically — a brand cannot land
unlabelled. All 105 pre-existing rows read `unvetted` on purpose; they are being re-vetted by hand
(`python -m services.fashion.brand_provenance --list` is the worklist).

Two guards now enforce **data travels alone**:
- `.githooks/pre-commit` — refuses to commit either file unless you're on a
  `brand-graph-update-*` / `knowledge-rules-update-*` branch. Needs the one-time
  `git config core.hooksPath .githooks` above.
- CI job **Curated Data Guard** — backstop for un-installed hooks. Fails any PR where these
  files change *alongside* non-data files. A data-only diff on any branch is fine.

## Database Migrations
SQL files in `backend/migrations/`. Auto-run on startup via `api/main.py` lifespan.
To add a new migration:
1. Create `backend/migrations/NNN_description.sql`
2. Add the filename to `migration_files` list in `backend/api/main.py`
3. Tracked in `schema_migrations` table (idempotent)

## CI/CD
GitHub Actions workflow at `.github/workflows/ci.yml`. Runs on push/PR to `main`:
- **Backend Lint**: `ruff format --check` + `ruff check`
- **Backend Tests**: Python 3.11, PostgreSQL + pgvector, `pytest tests/`
- **Frontend Lint**: `prettier --check` + `eslint`
- **Frontend Type Check**: Node 20, `npx tsc --noEmit`

## Eura Improvement Principles

### Product principles
- **Fashion knowledge is the product** — Eura's coaching must be visibly better than ChatGPT from session one. The difference is conditionals, opinions, and taste-relative application, not generic advice.
- **Internal knowledge, no friction** — Eura builds wardrobe knowledge silently from camera reads and conversation; users never see, manage, or upload to an inventory. Every closet app in the space is failing because users won't populate the closet — Eura's closet is infrastructure, not a product surface. `known_facts` holds **identity facts only** (proportions, occupation, life context, style prefs); wardrobe items live in the internal closet, not `known_facts`.
- **Eura only looks when invited** — explicit camera invocation (Meta Ray-Ban model), never passive capture. Privacy is a competitive advantage.
- **Demonstrate taste, don't claim it** — daily outputs must pass the "would a real stylist say this?" test.
- **Phrasing discipline by confidence tier** (four tiers, driven by the internal closet):
  - Seen clearly (0.85+) → natural reference ("that navy blazer you showed me")
  - Bought (0.95) → full confidence ("the Taylor Stitch blazer")
  - Heard, recent (0.6–0.8) → hedged ("I think you have a navy blazer…")
  - Heard, stale / low-clarity (0.3–0.5) → not proactively referenced, but available for matching
  - `no_longer_owned` → never referenced; unknown → suggested ("try a navy blazer")
- **Visual artifacts are fire-and-forget** — never block the voice path on card rendering or Mart fetches.

### Engineering principles
- Instrument before optimizing — add logging before changing thresholds.
- Try a better prompt before a more expensive model. Coaching runs on Claude Sonnet 4.6 (task-routed via `services/llm/model_router.py`; was Gemini 2.5 Flash until 2026-05-08, then Claude Haiku 4.5 until 2026-06-18); camera scoring on gpt-4o-mini (invocation-only). Don't reach for a heavier model on the coaching path without a strong reason.
- Taste Ledger extraction is explicitly conservative — never infer preferences from occasion requests.
- Voice layer changes must ship with session-position verbosity awareness (first outfit = full explanation, subsequent = abbreviated, rapid iteration = minimal).

### Dormant — do not extend
- The dual scoring paths (`methods/generation/scoring.py` and `methods/outfit_scorecard.py`) and the blend ratio in `methods/generation/core.py` are unrouted and not in active use (unrouted — see "Dormant files"; there is no gate holding them back). Don't unify, tune, or extend them as side work.
- N-plan tracks targeting `livekit/` are obsolete — that stack has been retired.

Subdirectory CLAUDE.md files provide detailed context for high-complexity areas. Claude Code reads these automatically when working in those directories.
