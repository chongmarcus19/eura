"""Convergence Cluster A — the onboarding gender write.

Onboarding collects a presentation pick (womenswear/menswear/both-fluid) but historically
persisted it NOWHERE, so `users.gender_preference` was NULL for every user and the coaching
context's gender read was dead. These tests pin the two-target write:
  - users.gender_preference        (verbatim onboarding id — coaching/persona read)
  - users.known_facts.clothing_gender (normalized men/women — mart/shop gender lane)
and the route wiring (PUT /user/onboarding-status accepts an optional `gender`).

DB is fully mocked — no real connection (matches test_auth_flow).
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.models import UserModel

_USER_ID = "user-abc-123"


def _mock_db(rowcount: int = 1):
    """A MagicMock db whose get_connection() context manager yields a conn→cursor with a
    settable rowcount. Returns (db, cursor) so a test can inspect the executed SQL/params."""
    cursor = MagicMock()
    cursor.rowcount = rowcount
    conn = MagicMock()
    conn.cursor.return_value = cursor
    cm = MagicMock()
    cm.__enter__.return_value = conn
    cm.__exit__.return_value = False
    db = MagicMock()
    db.get_connection.return_value = cm
    return db, cursor


# --------------------------------------------------------------------------- #
# UserModel.set_onboarding_gender — mapping + the two write targets            #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "onboarding_id, expect_clothing_gender",
    [("womenswear", "women"), ("menswear", "men"), ("Womenswear", "women")],
)
def test_gendered_pick_writes_both_columns(onboarding_id, expect_clothing_gender):
    db, cursor = _mock_db(rowcount=1)
    ok = UserModel(db=db).set_onboarding_gender(_USER_ID, onboarding_id)
    assert ok is True
    sql, params = cursor.execute.call_args[0]
    # both targets written in one statement
    assert "gender_preference = %s" in sql
    assert "jsonb_build_object('clothing_gender'" in sql
    assert "known_facts" in sql
    # gender_preference stored VERBATIM; clothing_gender NORMALIZED
    assert params[0] == onboarding_id
    assert params[1] == expect_clothing_gender
    assert params[-1] == _USER_ID


def test_both_fluid_sets_gender_preference_but_not_clothing_gender():
    # "both-fluid" normalizes to "" → the shop lane keeps its men-first default (no
    # clothing_gender merge), but the presentation pick is still recorded for coaching.
    db, cursor = _mock_db(rowcount=1)
    ok = UserModel(db=db).set_onboarding_gender(_USER_ID, "both-fluid")
    assert ok is True
    sql, params = cursor.execute.call_args[0]
    assert "gender_preference = %s" in sql
    assert "jsonb_build_object" not in sql  # clothing_gender deliberately left unset
    assert "known_facts" not in sql
    assert params[0] == "both-fluid"


def test_empty_gender_is_a_noop_and_returns_false():
    db, cursor = _mock_db()
    for empty in ("", "   ", None):
        assert UserModel(db=db).set_onboarding_gender(_USER_ID, empty) is False
    cursor.execute.assert_not_called()


def test_no_matching_user_row_returns_false():
    db, _ = _mock_db(rowcount=0)
    assert UserModel(db=db).set_onboarding_gender(_USER_ID, "menswear") is False


# --------------------------------------------------------------------------- #
# Route wiring — PUT /user/onboarding-status                                   #
# --------------------------------------------------------------------------- #
@pytest.fixture()
def client_and_model():
    from api.auth import get_current_user
    from api.routes.user import router as user_router

    user_model = MagicMock()
    user_model.complete_onboarding.return_value = True
    user_model.get_onboarding_status.return_value = {"onboarding_completed": True}

    app = FastAPI()
    app.include_router(user_router)
    app.dependency_overrides[get_current_user] = lambda: {"user_id": _USER_ID, "email": "e@x.com"}
    with patch("api.routes.user.user_model", user_model), TestClient(app) as c:
        yield c, user_model
    app.dependency_overrides.clear()


def test_put_with_gender_persists_it(client_and_model):
    client, user_model = client_and_model
    r = client.put("/user/onboarding-status", json={"gender": "womenswear"})
    assert r.status_code == 200
    user_model.set_onboarding_gender.assert_called_once_with(_USER_ID, "womenswear")


def test_put_with_no_body_still_completes_and_skips_gender_write(client_and_model):
    # Shipped clients PUT with no body — must still mark complete, and never call the gender write.
    client, user_model = client_and_model
    r = client.put("/user/onboarding-status")
    assert r.status_code == 200
    user_model.complete_onboarding.assert_called_once_with(_USER_ID)
    user_model.set_onboarding_gender.assert_not_called()


def test_gender_write_failure_prevents_completion_readiness(client_and_model):
    # Completion is the Mart build gate, so it must not land ahead of gender.
    client, user_model = client_and_model
    user_model.set_onboarding_gender.side_effect = RuntimeError("db blip")
    r = client.put("/user/onboarding-status", json={"gender": "menswear"})
    assert r.status_code == 500
    user_model.complete_onboarding.assert_not_called()
