# Eura Backend
<!-- Last verified: 2026-09-08 -->

FastAPI backend for Eura, the voice-first, taste-first AI style coach. The product is **Eura**; the codebase still uses "mira" in many file/class names (e.g. `MiraController`) — keep filenames as-is, but write user-facing strings as Eura.

**Phase 0 (May 2026)** severed routing for closet management, outfit generation, and scheduling. The handler files (`closet_handlers.py`, `generation_handlers.py`, `scheduling_handlers.py`) and `methods/generation/` remain on disk and stay in `MiraController`'s mixin inheritance to keep dormant cross-handler call sites resolvable, but no user phrase routes to them. `_handle_unclear_request` redirects fashion-adjacent phrases ("create me an outfit", "show my closet", "schedule this") to coaching mode rather than generic deflection.

## Running
```bash
.venv311/bin/python -m uvicorn api.main:app --reload --host 0.0.0.0 --port 8000
.venv311/bin/python -m pytest tests/     # ~13,200 tests, against a REAL db
.venv311/bin/python -c "from api.main import app"   # quick import check
# backend/.venv311 is Python 3.11 and is the interpreter the Makefile and CI use.
# The old backend/.venv was Python 3.9 and silently failed; it has been deleted.
```

## Import Paths
Backend runs from `backend/` as working directory. All imports are relative to that:
```python
from api.auth import get_current_user              # NOT backend.api.auth
from api.schemas import ApiResponse                # NOT backend.api.schemas
from services.storage.closet_db import ClosetDatabase
from controller.mira_controller import MiraController
from methods.generation import create_outfit
from utils.config import DATABASE_CONFIG
```

## API Response Contract
Every endpoint MUST return this shape. The iOS app unwraps `response.data.data` in its axios interceptor:
```json
{"success": true, "data": <T | null>, "error": <string | null>}
```
- **Never** rename or remove fields in existing responses
- **Never** add required fields to existing request bodies (breaks existing clients)
- Errors: raise `HTTPException` with `X-Error-Code` header

## Route Pattern
```python
router = APIRouter(prefix="/feature", tags=["Feature"])
db = ClosetDatabase()

@router.post("/endpoint", response_model=ApiResponse)
async def my_endpoint(
    request: MyRequest,
    current_user: dict = Depends(get_current_user),  # JWT auth
):
    user_id = current_user["user_id"]
    # Business logic via methods/ or controller/
    return {"success": True, "data": result}
```
New routes MUST be imported and registered in `api/main.py` (`app.include_router(...)`).

## Database Access Pattern
```python
db = ClosetDatabase()  # Uses module-level ThreadedConnectionPool (minconn=2, maxconn=30)
with db.get_connection() as conn:
    cursor = conn.cursor()  # RealDictCursor by default
    cursor.execute("SELECT ... WHERE user_id = %s", (user_id,))
    rows = cursor.fetchall()
# Auto-commit on success, auto-rollback on exception
```
- **Always** use `%s` parameterized queries — never f-strings in SQL
- **Always** scope queries by `user_id` — no cross-user data access

## Methods Layer Error Pattern
Methods return dicts instead of raising exceptions:
```python
def some_method(...) -> dict:
    if not valid:
        return {"error": "Description of what went wrong"}
    return {"success": True, "data": result}
```

## Key Rules
- Prompt templates live in `methods/prompts/*.txt` and `services/llm/prompts/*.txt` — prefer editing prompts over code
- `controller/handlers/` (6 mixins + `__init__`) is the largest live surface, and `controller/mira_controller.py` is the largest single module in `controller/`. Both are far bigger than any line count previously quoted here — check with `wc -l` rather than trusting a number in a doc.
- `methods/generation/` and the closet/scheduling handlers are routing-severed Phase 0 — files stay, no live entry points. Do not extend.
- Tests in `tests/` use real DB (no test database) — be careful with test data
- Test imports: `sys.path.insert(0, str(Path(__file__).parent.parent))`

## File Risk Levels
**CRITICAL** (breaks multiple systems): `api/main.py`, `controller/mira_controller.py`, `controller/response_rewriter.py`, `controller/coaching_keywords.py`, `api/routes/hume.py`, `controller/handlers/chat_handlers.py`, `controller/handlers/rating_handlers.py`, `controller/handlers/selection_handlers.py`, `controller/image_processing.py`, `services/storage/closet_db.py`, `prompts/eura_coaching_system.py`
**MODERATE** (affects direct dependents): `api/auth.py`, `api/routes/conversation.py`, `controller/intent_classifier.py`, `methods/rating.py`, `services/llm/openai_client.py`, `services/llm/persona_client.py` (the actual coaching client)
**SAFE** (isolated changes): `api/schemas.py`, `methods/prompts/`, `controller/response_formatter.py`
**ROUTING-SEVERED Phase 0** (do not extend): `controller/handlers/closet_handlers.py`, `controller/handlers/generation_handlers.py`, `controller/handlers/scheduling_handlers.py`, `methods/generation/`

## Eura-specific Context
- **Taste-first, not closet-first.** No *user-facing* closet — no upload, no inventory grid, no wardrobe UI. Internally Eura keeps a two-track wardrobe model: **seen items** (camera → segmented crops + FashionCLIP embeddings in `closet_items`) and **heard items** (conversation → text records persisted on `closet_items` with `source='heard'`, PR #308; the old `conversational_entries` table was dropped in migration 049). `known_facts` is **identity-only**; wardrobe items do not live there. Mart purchases = bought-source closet items at highest confidence.
- Voice-first by default. Camera is invocation-only — turns on when the user explicitly asks ("rate me", "look at this"), CV pipeline only fires when `camera_active=True`. Each invocation also fires a **fire-and-forget** background job that segments visible garments and FashionCLIP-embeds them into the internal closet (`closet_items`) — never blocks the voice path.
- The fashion knowledge layer (`services/fashion/`, LIVE) is the product's center of gravity — stylist-level conditional reasoning that makes Eura visibly better than ChatGPT. Curated corpus (`knowledge_selector`/`knowledge_store`) + `brand_graph` + Tavily live-search enrichment (`web_enrichment`), assembled into the coaching prompt via `prompts/fashion_reasoning.py`.
- Coaching/persona LLM is **Claude Sonnet 4.6** (task-routed via `services/llm/model_router.py`; was Haiku 4.5 until 2026-06-18), not Gemini. Intent classification and memory extraction/distillation are OpenAI gpt-4o-mini; memory embedding uses `text-embedding-3-small`.
- The `MiraController.process_user_request()` signature is the contract the CLM endpoint (`api/routes/hume.py`) and the text door (`api/routes/conversation.py`) depend on — adding optional kwargs is safe; changing existing params is not.

For detailed patterns in each subsystem, see the `CLAUDE.md` in each subdirectory.
