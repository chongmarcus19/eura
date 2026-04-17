# Eura
<!-- Last verified: 2026-04-15 -->

Eura is a voice-first AI style coach for iOS (GRWM format). Users talk to her
while getting dressed — she sees them through the camera, coaches their outfit,
and learns their taste over time. The codebase still uses "Mira" in many filenames.
See `docs/analysis/EURA_PRODUCT_REPORT_UPDATED.md` and `docs/plans/EURA_CLAUDE_CODE_PLAN.md` for full context.

## Do Not Modify Without Explicit Ask
These files are high-risk and affect multiple systems. Never edit as a side effect of adjacent work:
- `backend/controller/mira_controller.py` (392 lines — thin orchestration router)
- `backend/controller/handlers/` (6 handler mixins + `__init__.py`, ~2,638 lines — handler logic)
- `backend/methods/generation/` (8 modules + `__init__.py`, ~6,060 lines — outfit generation core)
- `backend/methods/outfit_scorecard.py` (533 lines — outfit quality evaluation)
- `backend/api/auth.py` (372 lines — JWT auth, password hashing, rate limiter)
- `backend/services/storage/closet_db.py` (2,257 lines — ThreadedConnectionPool, all DB access)
- `backend/services/storage/schema.sql` (canonical DB schema)
- `backend/migrations/*.sql` (applied migrations)
- `hume/clm_server.py` (200 lines) — CLM endpoint + WebSocket sidecar (voice migration sandbox)
- `hume/sidecar.py` (379 lines) — WebSocket data channel replacement for LiveKit

## Architecture
```
iOS App (Expo/React Native)
    ↓ REST (https://api.eura.style)
FastAPI Backend (port 8000)
    ├── api/routes/        19 route files (HTTP interface)
    ├── controller/        Intent classification, session state, response formatting
    ├── methods/           Fashion AI logic (generation, rating, retrieval)
    ├── services/storage/  PostgreSQL + pgvector (ThreadedConnectionPool)
    ├── services/llm/      OpenAI client (sync + AsyncOpenAI for controller/API layer)
    └── services/computer_vision/   FashionCLIP embeddings, FASHN/SegFormer segmentation

Hume EVI Voice (hume/)
    → CLM endpoint wraps MiraController (hume/clm_server.py)
    → WebSocket sidecar for outfit cards/data (hume/sidecar.py)
    → Hume handles STT/TTS/VAD as single service (replacing LiveKit + Deepgram + OpenAI TTS + Silero)
```

The `livekit/` directory has been removed — voice transport is migrating to Hume EVI (track N11.4 in `EURA_CLAUDE_CODE_PLAN.md`).

## Development Commands
```bash
# Backend
cd backend && uvicorn api.main:app --reload --host 0.0.0.0 --port 8000

# Frontend
cd frontend && npx expo start          # Dev server
cd frontend && npx expo run:ios        # iOS Simulator (required for native audio)

# Hume CLM + sidecar server
cd hume && python3 clm_server.py       # port 8100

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
- Instrument before optimizing — add logging before changing thresholds
- Try a better prompt before a more expensive model (gpt-4o is 15-20× more expensive than mini)
- Taste Ledger extraction is explicitly conservative — never infer preferences from occasion requests
- **Dual scoring paths** (TO BE UNIFIED — see N9 in `EURA_CLAUDE_CODE_PLAN.md`):
  - `methods/generation/scoring.py` → `score_outfits_batch()` (gpt-4o-mini, env-configurable)
  - `methods/outfit_scorecard.py` → `OutfitScorecard.evaluate_batch()` (gpt-4o, hardcoded)
  - Toggled by `USE_SCORECARD_GENERATION` flag in `methods/generation/__init__.py`
  - Changes to one do NOT apply to the other — unify before adding model routing
- Voice layer changes must ship with session-position verbosity awareness (first outfit = full explanation, subsequent = abbreviated, rapid iteration = minimal)
- Voice pipeline N-plan tracks (N0.2, N1, N2, N7, N10) now target `hume/` since `livekit/agent.py` was removed

Subdirectory CLAUDE.md files provide detailed context for high-complexity areas. Claude Code reads these automatically when working in those directories.
