"""Sign in with Apple — authorization-code exchange and token revocation (audit F5).

Apple has required since June 2022 that an app offering account deletion and
using Sign in with Apple call the REST revoke endpoint. Reviewers have rejected
under 5.1.1(v) for exactly this.

The old flow verified the identity token against appleid.apple.com/auth/keys and
stopped there. It never exchanged the authorization code, so there was no refresh
token stored, and therefore nothing to revoke — the user's Apple ID kept Eura
listed under Settings > Apple ID > Sign in with Apple after the account was gone.

Three steps, and the first one is why this is the most involved item in the
audit:

  1. Build a CLIENT SECRET: an ES256 JWT signed with the .p8 private key from the
     Apple Developer portal. Apple does not issue a static secret.
  2. Exchange the one-time authorization code for a refresh token, at sign-in
     time — the code is single-use and short-lived, so this cannot be deferred to
     deletion.
  3. POST the refresh token to /auth/revoke when the account is deleted.

Configuration (Railway, board #157):
    APPLE_SIGN_IN_PRIVATE_KEY   the .p8 contents
    APPLE_SIGN_IN_KEY_ID        KEYID12345
    APPLE_TEAM_ID               TEAMID1234
    APPLE_CLIENT_ID             the service/bundle id, already used for audience
                                verification in routes/auth.py
"""

from __future__ import annotations

import logging
import os
import time

import requests

logger = logging.getLogger(__name__)

APPLE_TOKEN_URL = "https://appleid.apple.com/auth/token"
APPLE_REVOKE_URL = "https://appleid.apple.com/auth/revoke"
APPLE_AUDIENCE = "https://appleid.apple.com"

# Apple caps the client secret's lifetime at six months. Nothing is gained by
# going long — it is minted per request — so keep it short.
_CLIENT_SECRET_TTL_SECONDS = 300
_REQUEST_TIMEOUT_SECONDS = 10


class AppleSignInError(RuntimeError):
    """Something in the Apple exchange failed. Never carries key material."""


def is_configured() -> bool:
    """True when every credential the exchange needs is present.

    Callers use this to stay silent rather than log an error per sign-in on a
    deployment where Apple revocation was never set up.
    """
    return all(
        os.getenv(name)
        for name in ("APPLE_SIGN_IN_PRIVATE_KEY", "APPLE_SIGN_IN_KEY_ID", "APPLE_TEAM_ID", "APPLE_CLIENT_ID")
    )


def _build_client_secret() -> str:
    """Mint the ES256 client-secret JWT Apple requires in place of a static secret."""
    private_key = os.getenv("APPLE_SIGN_IN_PRIVATE_KEY", "")
    key_id = os.getenv("APPLE_SIGN_IN_KEY_ID", "")
    team_id = os.getenv("APPLE_TEAM_ID", "")
    client_id = os.getenv("APPLE_CLIENT_ID", "")

    missing = [
        name
        for name, value in (
            ("APPLE_SIGN_IN_PRIVATE_KEY", private_key),
            ("APPLE_SIGN_IN_KEY_ID", key_id),
            ("APPLE_TEAM_ID", team_id),
            ("APPLE_CLIENT_ID", client_id),
        )
        if not value
    ]
    if missing:
        raise AppleSignInError(f"Apple Sign-In revocation not configured: {', '.join(missing)}")

    # Railway (and .env files generally) collapse the .p8's newlines into a
    # literal backslash-n. PEM parsing fails on that with a message that does not
    # say why, so normalise before handing it to the JWT library.
    private_key = private_key.replace("\\n", "\n")

    import jwt as pyjwt

    now = int(time.time())
    try:
        return pyjwt.encode(
            {
                "iss": team_id,
                "iat": now,
                "exp": now + _CLIENT_SECRET_TTL_SECONDS,
                "aud": APPLE_AUDIENCE,
                "sub": client_id,
            },
            private_key,
            algorithm="ES256",
            headers={"kid": key_id},
        )
    except Exception as e:
        # The exception text can echo key content on a malformed PEM.
        raise AppleSignInError(f"Could not sign the Apple client secret: {type(e).__name__}") from e


def _post(url: str, data: dict[str, str]) -> requests.Response:
    try:
        return requests.post(
            url,
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=_REQUEST_TIMEOUT_SECONDS,
        )
    except requests.RequestException as e:
        raise AppleSignInError(f"Apple request to {url} failed: {e}") from e


def exchange_authorization_code(authorization_code: str) -> str | None:
    """Exchange a one-time authorization code for a long-lived refresh token.

    MUST happen at sign-in: the code is single-use and expires in minutes, so
    there is no deferring it to deletion time.

    Returns the refresh token, or None when Apple returns a token response
    without one (which happens if the code was already redeemed). Raises
    AppleSignInError on a configuration or transport failure — the caller decides
    whether that should block sign-in. It should not.
    """
    client_secret = _build_client_secret()

    response = _post(
        APPLE_TOKEN_URL,
        {
            "client_id": os.getenv("APPLE_CLIENT_ID", ""),
            "client_secret": client_secret,
            "code": authorization_code,
            "grant_type": "authorization_code",
        },
    )

    if response.status_code != 200:
        # Apple's error bodies are terse ("invalid_grant") and safe, but the
        # request carried a signed secret, so keep the log to the status.
        raise AppleSignInError(f"Apple code exchange returned {response.status_code}")

    try:
        payload = response.json()
    except ValueError as e:
        raise AppleSignInError("Apple code exchange returned a non-JSON body") from e

    return payload.get("refresh_token")


def revoke_refresh_token(refresh_token: str) -> None:
    """Revoke a refresh token, unlinking Eura from the user's Apple ID.

    Apple answers 200 with an empty body on success. Raises AppleSignInError
    otherwise; the caller decides whether that blocks deletion. It should not —
    see delete_account.
    """
    client_secret = _build_client_secret()

    response = _post(
        APPLE_REVOKE_URL,
        {
            "client_id": os.getenv("APPLE_CLIENT_ID", ""),
            "client_secret": client_secret,
            "token": refresh_token,
            "token_type_hint": "refresh_token",
        },
    )

    if response.status_code != 200:
        raise AppleSignInError(f"Apple revoke returned {response.status_code}")

    logger.info("Revoked Apple refresh token")
