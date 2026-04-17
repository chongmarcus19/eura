# Eura Backend
<!-- Last verified: 2026-04-15 -->

FastAPI backend for Eura, the GRWM voice-first AI stylist. The product is **Eura**; the codebase still uses "mira" in many file/class names (e.g. `MiraController`) — keep filenames as-is, but write user-facing strings as Eura.

## Running
```bash
source .venv/bin/activate               # If using venv
uvicorn api.main:app --reload --host 0.0.0.0 --port 8000
pytest tests/                            # Run tests
python -c "from api.main import app"     # Quick import check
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
The `hume/clm_server.py` adds `backend/` to `sys.path` to use these same imports.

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
db = ClosetDatabase()  # Uses module-level ThreadedConnectionPool (min=2, max=20)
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
- `methods/generation/` (8 modules + `__init__`, ~6,060 lines) and `controller/handlers/` (6 mixins + `__init__`, ~2,638 lines) are the largest critical surfaces. `controller/mira_controller.py` itself is a thin 392-line router.
- Tests in `tests/` use real DB (no test database) — be careful with test data
- Test imports: `sys.path.insert(0, str(Path(__file__).parent.parent))`

## File Risk Levels
**CRITICAL** (breaks multiple systems): `api/main.py`, `api/routes/closet.py`, `api/routes/outfits.py`, `controller/mira_controller.py`, `controller/handlers/`, `methods/generation/`, `services/storage/closet_db.py`
**MODERATE** (affects direct dependents): `api/auth.py`, `api/routes/conversation.py`, `controller/intent_classifier.py`, `methods/rating.py`, `services/llm/openai_client.py`
**SAFE** (isolated changes): `api/schemas.py`, `methods/prompts/`, `controller/response_formatter.py`

## Eura-specific Context
- Outfit generation is a **tool Eura uses during coaching**, not the product itself. The coaching conversation is the differentiator; the relationship loop is the moat.
- DJ mode (voice/text, no camera) is the default session state — camera is opt-in. CV pipeline only fires when `camera_active=True`.
- Closet builds **passively** from sessions. Don't treat closet upload as a prerequisite to anything.
- The `MiraController.process_user_request()` signature is the contract `hume/clm_server.py` depends on — adding optional kwargs is safe; changing existing params is not.

For detailed patterns in each subsystem, see the `CLAUDE.md` in each subdirectory.
