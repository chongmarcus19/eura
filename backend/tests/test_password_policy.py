"""Password policy, the 422 envelope, and the CLM's exemption from it.

Three things are pinned here:

1. `validate_password_strength` — the rule itself, including the byte-counted
   72-byte cap that stops a long password surfacing as a 500.
2. The `RequestValidationError` handler — a 422 must come back in the app's
   `{success, data, error}` envelope, not FastAPI's `{"detail": [...]}` array.
   The array is what reached the iOS client as the literal string
   "[object Object]".
3. The Hume CLM endpoint is NOT affected by (2). `chat_completions` takes a bare
   `Request`, so RequestValidationError cannot fire on it. This test exists so the
   next person to touch the handler does not have to re-derive that.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api.errors import format_validation_message
from api.schemas import (
    PASSWORD_MAX_BYTES,
    LoginRequest,
    RegisterRequest,
    ResetPasswordRequest,
    validate_password_strength,
)

# ---------------------------------------------------------------------------
# 1. The rule
# ---------------------------------------------------------------------------


class TestPasswordStrength:
    @pytest.mark.parametrize(
        "password",
        [
            "abcdefg1",  # exactly 8, letter + digit
            "StrongPass123",
            "correct-horse-battery-staple-9",
            "p4ssword with spaces",
        ],
    )
    def test_accepts_valid(self, password):
        assert validate_password_strength(password) == password

    @pytest.mark.parametrize(
        ("password", "why"),
        [
            ("abc123", "too short"),
            ("a1", "far too short"),
            ("", "empty"),
            ("abcdefghij", "letters only"),
            ("1234567890", "digits only"),
            ("!@#$%^&*()", "symbols only — no letter, no digit"),
        ],
    )
    def test_rejects_invalid(self, password, why):
        with pytest.raises(ValueError):
            validate_password_strength(password)

    def test_rejects_over_72_bytes(self):
        """bcrypt >= 4.1 raises past 72 bytes, and hash_password() is called
        outside the route's try block — so without this cap it surfaced as a 500."""
        with pytest.raises(ValueError):
            validate_password_strength("a1" + "x" * 71)

    def test_counts_bytes_not_characters_for_the_cap(self):
        """The emoji case is the whole reason this is a byte count.

        25 emoji is 25 characters and 100 bytes: well inside a len() cap and well
        past what bcrypt will accept.
        """
        emoji_password = "a1" + ("🙂" * 25)
        assert len(emoji_password) < PASSWORD_MAX_BYTES
        assert len(emoji_password.encode("utf-8")) > PASSWORD_MAX_BYTES
        with pytest.raises(ValueError):
            validate_password_strength(emoji_password)

    def test_72_bytes_exactly_is_allowed(self):
        pw = "a1" + "x" * 70
        assert len(pw.encode("utf-8")) == PASSWORD_MAX_BYTES
        assert validate_password_strength(pw) == pw


class TestPolicyScope:
    """The rule applies to account creation and reset — never to login."""

    def test_register_enforces_it(self):
        with pytest.raises(ValidationError):
            RegisterRequest(email="a@b.com", password="abcdefghij", name="A")

    def test_reset_enforces_it(self):
        with pytest.raises(ValidationError):
            ResetPasswordRequest(token="t", newPassword="abcdefghij")

    def test_login_does_not_enforce_it(self):
        """Every existing account predates this rule. Enforcing it at login would
        lock out every user whose password happens to be letters-only."""
        assert LoginRequest(email="a@b.com", password="abcdefghij").password == "abcdefghij"

    def test_login_accepts_a_password_the_rule_would_reject(self):
        assert LoginRequest(email="a@b.com", password="short").password == "short"


# ---------------------------------------------------------------------------
# 2. The envelope
# ---------------------------------------------------------------------------


class TestValidationMessage:
    def test_empty_errors_falls_back(self):
        assert format_validation_message([]) == "Invalid request"

    def test_names_the_field_and_strips_pydantics_prefix(self):
        msg = format_validation_message([{"loc": ["body", "password"], "msg": "Value error, At least 8 characters."}])
        assert msg == "password: At least 8 characters."

    def test_drops_the_body_segment(self):
        msg = format_validation_message([{"loc": ["body"], "msg": "Field required"}])
        assert msg == "Field required"

    def test_first_error_wins(self):
        msg = format_validation_message(
            [
                {"loc": ["body", "email"], "msg": "not an email"},
                {"loc": ["body", "password"], "msg": "too short"},
            ]
        )
        assert msg == "email: not an email"


@pytest.fixture()
def enveloped_client():
    """An app wired the way api/main.py wires it — router plus the 422 handler."""
    from api.routes.auth import router as auth_router

    app = FastAPI()
    app.include_router(auth_router)

    @app.exception_handler(RequestValidationError)
    async def _handler(request, exc):
        return JSONResponse(
            status_code=422,
            content={
                "success": False,
                "error": format_validation_message(exc.errors()),
                "code": "VALIDATION_ERROR",
            },
        )

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


class TestRegisterEnvelope:
    def test_weak_password_returns_the_envelope_not_an_array(self, enveloped_client):
        resp = enveloped_client.post(
            "/auth/register",
            json={"email": "a@b.com", "password": "abcdefghij", "name": "A"},
        )
        assert resp.status_code == 422
        body = resp.json()
        # The bug: `detail` was a list, and the client read it before `error`.
        assert "detail" not in body
        assert body["success"] is False
        assert body["code"] == "VALIDATION_ERROR"
        assert isinstance(body["error"], str)
        assert "password" in body["error"]

    def test_error_is_a_string_a_person_can_read(self, enveloped_client):
        """Guards the exact regression: `new ApiError(array)` → "[object Object]"."""
        resp = enveloped_client.post(
            "/auth/register",
            json={"email": "a@b.com", "password": "short", "name": "A"},
        )
        assert resp.status_code == 422
        error = resp.json()["error"]
        assert isinstance(error, str)
        assert "object Object" not in error
        assert error.strip() != ""


# ---------------------------------------------------------------------------
# 3. The CLM is untouched
# ---------------------------------------------------------------------------


class TestClmUnaffected:
    """The 422 handler is app-wide, so prove it cannot reach the Hume CLM path.

    `chat_completions(request: Request)` declares no Pydantic model and no
    path/query params, and parses the body itself — so FastAPI never runs request
    validation on it and RequestValidationError never fires. Hume keeps getting
    the auth/payload errors it already got.
    """

    @pytest.fixture()
    def clm_client(self):
        from api.routes import hume

        app = FastAPI()
        app.include_router(hume.router)

        @app.exception_handler(RequestValidationError)
        async def _handler(request, exc):
            return JSONResponse(
                status_code=422,
                content={
                    "success": False,
                    "error": format_validation_message(exc.errors()),
                    "code": "VALIDATION_ERROR",
                },
            )

        with TestClient(app, raise_server_exceptions=False) as c:
            yield c

    def test_malformed_body_is_never_a_422(self, clm_client):
        resp = clm_client.post(
            "/chat/completions",
            content=b"not json at all",
            headers={"content-type": "application/json"},
        )
        assert resp.status_code != 422, (
            "The CLM started returning 422 — Hume expects an OpenAI-shaped error "
            "here, so the app-wide validation handler must not be reaching it."
        )
        assert resp.status_code in (400, 401, 403)

    def test_empty_body_is_never_a_422(self, clm_client):
        resp = clm_client.post("/chat/completions", json={})
        assert resp.status_code != 422
        assert resp.status_code in (400, 401, 403)

    def test_the_route_takes_no_validated_params(self):
        """The structural reason the two tests above hold. If someone converts this
        signature to a Pydantic model, this fails first and explains why."""
        import inspect

        from api.routes.hume import chat_completions

        params = inspect.signature(chat_completions).parameters
        assert list(params) == ["request"]
        assert params["request"].annotation.__name__ == "Request"
