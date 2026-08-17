"""Regression coverage for the style-summary outfit-feedback schema."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

_USER_ID = "user-style-summary"


def test_style_summary_counts_actions_from_current_feedback_schema():
    from api.auth import get_current_user
    from api.routes.user import router as user_router

    cursor = MagicMock()
    cursor.fetchone.return_value = {"count": 2}
    conn = MagicMock()
    conn.cursor.return_value = cursor
    connection = MagicMock()
    connection.__enter__.return_value = conn
    connection.__exit__.return_value = False

    user_model = MagicMock()
    user_model.db.get_connection.return_value = connection
    user_model.get_user_stats.return_value = {"totalOutfits": 3, "totalItems": 8}

    style_dna_model = MagicMock()
    style_dna_model.get_style_dna.return_value = None

    app = FastAPI()
    app.include_router(user_router)
    app.dependency_overrides[get_current_user] = lambda: {"user_id": _USER_ID, "email": "e@x.com"}

    with (
        patch("api.routes.user.user_model", user_model),
        patch("api.models.StyleDNAModel", return_value=style_dna_model),
        TestClient(app) as client,
    ):
        response = client.get("/user/style-summary")

    app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json()["data"]["likedOutfits"] == 2
    sql, params = cursor.execute.call_args.args
    assert "action IN ('like', 'save')" in sql
    assert "feedback_type" not in sql
    assert params == (_USER_ID,)
