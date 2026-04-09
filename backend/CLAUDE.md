# Mira Backend
<!-- Last verified: 2026-03-03 -->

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
- Prompt templates live in `methods/prompts/*.txt` — prefer editing prompts over code
- `generation.py` (~4234 lines) and `mira_controller.py` (~3384 lines) are the largest files — read agent.md before modifying
- Tests in `tests/` use real DB (no test database) — be careful with test data
- Test imports: `sys.path.insert(0, str(Path(__file__).parent.parent))`

## File Risk Levels
**CRITICAL** (breaks multiple systems): `api/main.py`, `api/routes/closet.py`, `api/routes/outfits.py`, `controller/mira_controller.py`, `methods/generation.py`, `services/storage/closet_db.py`
**MODERATE** (affects direct dependents): `api/auth.py`, `api/routes/conversation.py`, `controller/intent_classifier.py`, `methods/rating.py`
**SAFE** (isolated changes): `api/schemas.py`, `methods/prompts/`, `controller/response_formatter.py`

## For detailed patterns, see `agent.md` files in each subdirectory.
