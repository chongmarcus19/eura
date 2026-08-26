"""Server-side minting of short-lived Hume EVI access tokens — audit S5.

The phone used to open the EVI socket with the raw account API key:

    useHumeEVI.ts:26   const HUME_API_KEY = process.env.EXPO_PUBLIC_HUME_API_KEY || ""
    useHumeEVI.ts:294  wss://api.hume.ai/v0/evi/chat?api_key=${HUME_API_KEY}&config_id=...

EXPO_PUBLIC_* values are inlined into the JS bundle, so the key was extractable
from any installed build and additionally travelled as a URL query parameter.
A TestFlight build is a distributed binary: the moment it reaches eleven
testers, the account key is out, and rotating it means shipping a new build.

Hume supports OAuth2 client-credentials instead. The secret never leaves the
server; the phone gets a token that expires in 30 minutes.

    POST https://api.hume.ai/oauth2-cc/token
    Authorization: Basic base64(HUME_API_KEY:HUME_SECRET_KEY)
    body: grant_type=client_credentials
    -> { access_token, expires_in }

    wss://api.hume.ai/v0/evi/chat?access_token=...   (replaces api_key=)

CACHING. The token is account-scoped, not user-scoped, so one cached token
serves every caller. That matters for voice-connect latency: minting per
connect would put a round-trip to Hume in front of the socket on the most
latency-sensitive path in the product. We mint once, hold it in process, and
re-mint only inside the refresh margin.
"""

from __future__ import annotations

import base64
import logging
import threading
import time

import requests

from utils.config import HUME_API_KEY

logger = logging.getLogger(__name__)

TOKEN_URL = "https://api.hume.ai/oauth2-cc/token"

# Re-mint this far ahead of expiry. A token has to outlive the socket handshake
# plus any clock skew between us and Hume; 5 minutes of a 30-minute token is
# cheap insurance against handing out one that dies mid-connect.
REFRESH_MARGIN_SECONDS = 300

# Hume states 30 minutes. Only used if the response omits expires_in.
DEFAULT_TTL_SECONDS = 1800

_REQUEST_TIMEOUT_SECONDS = 10

_lock = threading.Lock()
_cached_token: str | None = None
_cached_expires_at: float = 0.0


class HumeTokenError(RuntimeError):
    """Minting failed. Carries no credential material — safe to log."""


def _secret_key() -> str:
    # Read at call time, not import time: Railway sets this, and reading it
    # lazily means a missing value surfaces as a clear error on the first
    # request rather than an import-time crash that takes the whole app down.
    import os

    return os.getenv("HUME_SECRET_KEY", "")


def _mint() -> tuple[str, float]:
    """Exchange the API/secret key pair for an access token. Returns (token, expires_at)."""
    api_key, secret_key = HUME_API_KEY, _secret_key()
    if not api_key or not secret_key:
        missing = [n for n, v in (("HUME_API_KEY", api_key), ("HUME_SECRET_KEY", secret_key)) if not v]
        raise HumeTokenError(f"Hume credentials not configured: {', '.join(missing)}")

    basic = base64.b64encode(f"{api_key}:{secret_key}".encode()).decode()

    try:
        response = requests.post(
            TOKEN_URL,
            headers={
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"grant_type": "client_credentials"},
            timeout=_REQUEST_TIMEOUT_SECONDS,
        )
    except requests.RequestException as e:
        raise HumeTokenError(f"Hume token request failed: {e}") from e

    if response.status_code != 200:
        # Deliberately does not echo the body — a 401 here means our credentials
        # are wrong, and Hume's error payloads are not worth risking in a log.
        raise HumeTokenError(f"Hume token endpoint returned {response.status_code}")

    try:
        payload = response.json()
    except ValueError as e:
        raise HumeTokenError("Hume token endpoint returned a non-JSON body") from e

    token = payload.get("access_token")
    if not token:
        raise HumeTokenError("Hume token response contained no access_token")

    ttl = payload.get("expires_in") or DEFAULT_TTL_SECONDS
    try:
        ttl = int(ttl)
    except (TypeError, ValueError):
        ttl = DEFAULT_TTL_SECONDS

    return token, time.time() + ttl


def get_access_token(force_refresh: bool = False) -> tuple[str, int]:
    """Return (access_token, seconds_until_expiry), minting or reusing as needed.

    Args:
        force_refresh: mint a new token even if the cached one still looks live.
            The client passes this after Hume rejects a socket, which is the one
            case where our cached expiry is provably wrong.

    Raises:
        HumeTokenError: credentials missing, or Hume refused. Never contains the
            key material.
    """
    global _cached_token, _cached_expires_at

    with _lock:
        now = time.time()
        still_good = _cached_token is not None and now < _cached_expires_at - REFRESH_MARGIN_SECONDS

        if still_good and not force_refresh:
            return _cached_token, int(_cached_expires_at - now)

        token, expires_at = _mint()
        _cached_token, _cached_expires_at = token, expires_at
        logger.info("Minted Hume access token, valid for %ds", int(expires_at - now))
        return token, int(expires_at - now)


def reset_cache() -> None:
    """Drop the cached token. For tests, and for a manual credential rotation."""
    global _cached_token, _cached_expires_at
    with _lock:
        _cached_token, _cached_expires_at = None, 0.0
