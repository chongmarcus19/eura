"""Regression guard for board #319 item 2 — users.avatar + distilled_sessions.turn_count
stay stripped. Pure source/introspection assertions (no DB, no network).
"""

import inspect
from pathlib import Path

from api import models, schemas

_BACKEND = Path(__file__).resolve().parent.parent


def test_avatar_gone_from_response_and_request_schemas():
    assert "avatar" not in schemas.UserResponse.model_fields
    assert "avatar" not in schemas.UpdateProfileRequest.model_fields


def test_avatar_gone_from_user_model():
    assert "avatar" not in inspect.signature(models.UserModel.update_user).parameters
    src = Path(models.__file__).read_text(encoding="utf-8")
    # No SQL column list should name avatar anymore.
    assert "avatar" not in src


def test_turn_count_write_removed_from_distillation():
    src = (_BACKEND / "services" / "memory" / "distillation_service.py").read_text(encoding="utf-8")
    assert "turn_count" not in src


def test_migration_046_drops_both_columns():
    mig = (_BACKEND / "migrations" / "046_drop_avatar_turncount.sql").read_text(encoding="utf-8")
    assert "DROP COLUMN IF EXISTS avatar" in mig
    assert "DROP COLUMN IF EXISTS turn_count" in mig
