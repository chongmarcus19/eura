"""Shared error-response shaping.

The app's contract is `{"success": bool, "data": T | None, "error": str | None}`
plus an error code. Every handler in `api/main.py` funnels through here so the
shape has one definition rather than one per handler.
"""

from typing import Any


def format_validation_message(errors: list[dict[str, Any]]) -> str:
    """Collapse Pydantic's error list into one sentence a user can act on.

    Pydantic reports `[{"type": ..., "loc": [...], "msg": ..., "ctx": {...}}, ...]`.
    Only `msg` is meaningful to a person, and only the first one is worth showing —
    a form that fails three rules at once still only needs one instruction. `loc`
    is kept just far enough to name the offending field.

    Custom `ValueError`s raised inside a `field_validator` reach here with Pydantic's
    "Value error, " prefix glued on; strip it so the author's wording survives intact.
    """
    if not errors:
        return "Invalid request"

    first = errors[0]
    raw = str(first.get("msg", "")).removeprefix("Value error, ").strip()
    loc = [str(part) for part in first.get("loc", ()) if part != "body"]
    field = loc[-1] if loc else None

    if field and raw:
        return f"{field}: {raw}"
    return raw or "Invalid request"
