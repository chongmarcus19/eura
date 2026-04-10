# Mira (Eura) - AI Fashion Assistant
<!-- Last verified: 2026-04-04 -->

Mira is the internal codebase name. The product is branded **Eura** in all user-facing contexts.

## Do Not Modify Without Explicit Ask
These files are high-risk and affect multiple systems. Never edit as a side effect of adjacent work:
- `backend/controller/mira_controller.py` (398 lines — thin orchestration router)
- `backend/controller/handlers/` (7 handler mixins, ~2,775 lines — all handler logic lives here)
- `backend/methods/generation/` (directory, 9 modules, ~5,750 lines — outfit generation core)
- `backend/methods/outfit_scorecard.py` (566 lines — outfit quality evaluation)
- `backend/api/auth.py` (JWT auth, password hashing, rate limiter)
- `backend/services/storage/closet_db.py` (ThreadedConnectionPool, all DB access)
- `backend/scripts/schema.sql` (canonical DB schema)
- `backend/migrations/*.sql` (applied migrations)
- `hume/clm_server.py` — CLM endpoint + WebSocket sidecar (voice migration sandbox)
- `hume/sidecar.py` — WebSocket data channel replacement for LiveKit

## Architecture
```
iOS App (Expo/React Native)
    ↓ REST (https://api.eura.style)
FastAPI Backend (port 8000)
    ├── api/routes/        16 route files (HTTP interface)
    ├── controller/        Intent classification, session state, response formatting
    ├── methods/           Fashion AI logic (generation, rating, retrieval)
    ├── services/storage/  PostgreSQL + pgvector (ThreadedConnectionPool)
    ├── services/llm/      OpenAI client (sync + AsyncOpenAI for controller/API layer)
    └── services/cv/       FashionCLIP embeddings, FASHN segmentation

Hume EVI Voice (hume/)
    → CLM endpoint wraps MiraController (hume/clm_server.py)
    → WebSocket sidecar for outfit cards/data (hume/sidecar.py)
    → Hume handles STT/TTS/VAD as single service
```

## Development Commands
```bash
# Backend
cd backend && uvicorn api.main:app --reload --host 0.0.0.0 --port 8000

# Frontend
cd frontend && npx expo start          # Dev server
cd frontend && npx expo run:ios        # iOS Simulator

# Hume CLM + sidecar server
cd hume && python3 clm_server.py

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

## Read agent.md Before Modifying Any Module
For implementation details, patterns, and pitfalls in any module, **READ the agent.md in that directory FIRST** before making changes. These are comprehensive and current:
- `backend/api/agent.md` — Routes, schemas, auth, rate limiting
- `backend/controller/agent.md` — Intent routing, session state, response formatting
- `backend/methods/agent.md` — Generation, rating, retrieval algorithms
- `backend/services/storage/agent.md` — DB schema, CRUD, vector search
- `backend/services/llm/agent.md` — OpenAI integration, prompt patterns
- `backend/services/computer_vision/agent.md` — FashionCLIP, FASHN segmentation, color analysis
- `backend/services/visualization/agent.md` — Mannequin rendering (Gemini)
- `backend/services/pinterest/agent.md` — Pinterest OAuth, style DNA
- `backend/utils/agent.md` — Config, image compression
- `frontend/agent.md` — Expo/RN architecture, navigation, hooks, services
- `hume/README.md` — Hume EVI sandbox setup, milestones

## EC2 Dual-Instance Setup
Two parallel Mira instances share this EC2 and PostgreSQL:
- `/home/ubuntu/<founder>/Mira` — Marcus's instance (this one)
- `/home/ubuntu/<founder>/Mira` — Eura's instance (cofounder)

## Database Migrations
SQL files in `backend/migrations/`. Auto-run on startup via `api/main.py` lifespan.
To add a new migration:
1. Create `backend/migrations/NNN_description.sql`
2. Add the filename to `migration_files` list in `backend/api/main.py` (line ~94)
3. Tracked in `schema_migrations` table (idempotent)

## Hume EVI Voice
```bash
cd hume && python3 clm_server.py       # CLM endpoint + WebSocket sidecar (port 8100)
```
- Hume EVI handles STT/TTS/VAD as a single service (replaces LiveKit + Deepgram + OpenAI TTS + Silero)
- CLM endpoint (`/chat/completions`) wraps `MiraController.process_user_request()`
- WebSocket sidecar (`/ws/{session_id}`) replaces LiveKit data channel for outfit cards, auto-capture signals
- Frontend uses `useHumeEVI` hook (voice) + `useEuraSidecar` hook (data)
- Native audio module at `frontend/modules/audio/` (Swift, handles streaming + echo cancellation)
- Changes to `MiraController.process_user_request()` signature will break the CLM endpoint

## CI/CD
GitHub Actions workflow at `.github/workflows/ci.yml`. Runs on push/PR to `main` (4 parallel jobs):
- **Backend Lint**: `ruff format --check` (fails on unformatted) + `ruff check` (warnings only)
- **Backend Tests**: Python 3.11, PostgreSQL + pgvector, `pytest tests/` (909+ tests, excludes `eval/`)
- **Frontend Lint**: `prettier --check` (fails on unformatted) + `eslint` (warnings only)
- **Frontend Type Check**: Node 20, `npx tsc --noEmit`

Local checks:
```bash
# Backend
cd backend && ruff format --check .                                # Format check
cd backend && ruff check .                                         # Lint
cd backend && ruff format .                                        # Auto-format
cd backend && pytest tests/                                        # Tests
cd backend && python -c "from api.main import app; print('OK')"   # Import check

# Frontend
cd frontend && npm run format:check                                # Format check
cd frontend && npm run lint                                        # Lint
cd frontend && npm run format                                      # Auto-format
cd frontend && npx tsc --noEmit                                    # Type check
```

## Eura Improvement Principles
- Instrument before optimizing — add logging before changing thresholds
- Try a better prompt before a more expensive model (gpt-4o is 15-20x more expensive than mini)
- Taste Ledger extraction is explicitly conservative — never infer preferences from occasion requests
- **Dual scoring paths** (TO BE UNIFIED — see N9 in EURA_CLAUDE_CODE_PLAN.md):
  - `generation/scoring.py` → `score_outfits_batch()` (gpt-4o-mini, env-configurable)
  - `backend/methods/outfit_scorecard.py` → `OutfitScorecard.evaluate_batch()` (gpt-4o, hardcoded)
  - Toggled by `USE_SCORECARD_GENERATION` flag in `generation/__init__.py:23`
  - Changes to one do NOT apply to the other — unify before adding model routing
- The blend ratio uses `_adaptive_blend()` (defined in `generation/scoring.py:41-61`) at **THREE** locations in `generation/core.py`: lines 1113, 1238, and 1691 — update all three or none
- Voice layer changes must ship with session-position verbosity awareness (first outfit = full explanation, subsequent = abbreviated, rapid iteration = minimal)
- Voice pipeline N-plan tracks (N0.2, N1, N2, N7, N10) now target `hume/` instead of the removed `livekit/agent.py`