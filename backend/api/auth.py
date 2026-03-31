"""
Authentication and security utilities for Mira API.
Handles JWT token creation/validation, password hashing, and user authentication.
"""

import os
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple
from pathlib import Path

import jwt
import bcrypt
from fastapi import HTTPException, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

# Load environment variables
from dotenv import load_dotenv
env_path = Path(__file__).parent.parent / '.env'
load_dotenv(env_path)

logger = logging.getLogger(__name__)

# JWT Configuration
# Reads from env at import time; validated at server startup via validate_jwt_config().
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "")


def validate_jwt_config() -> None:
    """Call during server startup to ensure JWT_SECRET_KEY is set.
    Raises RuntimeError if missing so the server fails fast with a clear message,
    but importing this module for tests or workers won't crash."""
    if not JWT_SECRET_KEY:
        raise RuntimeError(
            "JWT_SECRET_KEY environment variable is required. "
            "Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(32))\""
        )
JWT_ALGORITHM = "HS256"
JWT_ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "30"))
JWT_REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("JWT_REFRESH_TOKEN_EXPIRE_DAYS", "7"))

# HTTP Bearer security scheme
security = HTTPBearer()


def hash_password(password: str) -> str:
    """Hash a password using bcrypt."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash."""
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except (ValueError, TypeError, AttributeError):
        return False


def create_access_token(
    user_id: str,
    email: str,
    expires_delta: Optional[timedelta] = None
) -> str:
    """
    Create a JWT access token.

    Args:
        user_id: User UUID
        email: User email
        expires_delta: Optional custom expiration time

    Returns:
        JWT token string
    """
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=JWT_ACCESS_TOKEN_EXPIRE_MINUTES)

    payload = {
        "sub": user_id,
        "email": email,
        "type": "access",
        "exp": expire,
        "iat": datetime.now(timezone.utc)
    }

    return jwt.encode(payload, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)


def create_refresh_token(
    user_id: str,
    expires_delta: Optional[timedelta] = None
) -> Tuple[str, datetime, str]:
    """
    Create a JWT refresh token.

    Args:
        user_id: User UUID
        expires_delta: Optional custom expiration time

    Returns:
        Tuple of (token, expiration datetime, token_hash for storage)
    """
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(days=JWT_REFRESH_TOKEN_EXPIRE_DAYS)

    # Generate a unique token ID
    jti = secrets.token_urlsafe(16)

    payload = {
        "sub": user_id,
        "type": "refresh",
        "jti": jti,
        "exp": expire,
        "iat": datetime.now(timezone.utc)
    }

    token = jwt.encode(payload, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)
    token_hash = hashlib.sha256(token.encode()).hexdigest()

    return token, expire, token_hash


def decode_token(token: str) -> dict:
    """
    Decode and validate a JWT token.

    Args:
        token: JWT token string

    Returns:
        Decoded token payload

    Raises:
        HTTPException: If token is invalid or expired
    """
    try:
        payload = jwt.decode(token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
            headers={"WWW-Authenticate": "Bearer", "X-Error-Code": "AUTH_TOKEN_EXPIRED"}
        )
    except jwt.InvalidTokenError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
            headers={"WWW-Authenticate": "Bearer", "X-Error-Code": "AUTH_TOKEN_INVALID"}
        )


def get_token_hash(token: str) -> str:
    """Get SHA256 hash of a token for storage/lookup."""
    return hashlib.sha256(token.encode()).hexdigest()


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security)
) -> dict:
    """
    FastAPI dependency to get the current authenticated user from JWT token.

    Args:
        credentials: HTTP Bearer credentials from request

    Returns:
        Dict with user_id and email from token

    Raises:
        HTTPException: If authentication fails
    """
    token = credentials.credentials
    payload = decode_token(token)

    if payload.get("type") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
            headers={"WWW-Authenticate": "Bearer", "X-Error-Code": "AUTH_TOKEN_INVALID"}
        )

    user_id = payload.get("sub")
    email = payload.get("email")

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer", "X-Error-Code": "AUTH_TOKEN_INVALID"}
        )

    return {"user_id": user_id, "email": email}


async def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(HTTPBearer(auto_error=False))
) -> Optional[dict]:
    """
    FastAPI dependency to optionally get the current authenticated user.
    Returns None if no valid token is provided (instead of raising an error).
    Useful for endpoints that can work with or without authentication.

    Args:
        credentials: HTTP Bearer credentials from request (optional)

    Returns:
        Dict with user_id and email from token, or None if not authenticated
    """
    if credentials is None:
        return None

    try:
        token = credentials.credentials
        payload = decode_token(token)

        if payload.get("type") != "access":
            return None

        user_id = payload.get("sub")
        email = payload.get("email")

        if not user_id:
            return None

        return {"user_id": user_id, "email": email}
    except HTTPException:
        return None


class RateLimiter:
    """
    DB-backed rate limiter using PostgreSQL.

    Stores request counts in per-second buckets. Persists across restarts
    and works across multiple workers. Falls back to in-memory on DB failure.
    """

    _ENSURE_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS rate_limit_buckets (
        key        TEXT NOT NULL,
        bucket_ts  TIMESTAMPTZ NOT NULL,
        hit_count  INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY (key, bucket_ts)
    );
    """

    def __init__(self):
        self._db = None
        self._table_ensured = False
        # In-memory fallback
        self._mem_requests: dict = {}
        self._last_cleanup = datetime.now(timezone.utc)

    def _get_db(self):
        if self._db is None:
            try:
                from services.storage.closet_db import ClosetDatabase
                self._db = ClosetDatabase()
            except Exception:
                return None
        if not self._table_ensured and self._db is not None:
            try:
                with self._db.get_connection() as conn:
                    conn.cursor().execute(self._ENSURE_TABLE_SQL)
                self._table_ensured = True
            except Exception:
                self._db = None
                return None
        return self._db

    def is_rate_limited(
        self,
        key: str,
        limit: int,
        window_seconds: int
    ) -> Tuple[bool, int, int]:
        """
        Check if a key is rate limited.

        Returns:
            Tuple of (is_limited, remaining, reset_time)
        """
        db = self._get_db()
        if db is not None:
            try:
                return self._db_check(db, key, limit, window_seconds)
            except Exception as e:
                logger.warning(f"DB rate limiter failed, falling back to memory: {e}")
        return self._mem_check(key, limit, window_seconds)

    def _db_check(self, db, key: str, limit: int, window_seconds: int) -> Tuple[bool, int, int]:
        now = datetime.now(timezone.utc)
        window_start = now - timedelta(seconds=window_seconds)
        bucket_ts = now.replace(microsecond=0)

        with db.get_connection() as conn:
            cursor = conn.cursor()

            # Advisory lock on key hash prevents concurrent requests from
            # racing between the count check and the upsert. Released
            # automatically when the transaction commits.
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))", (key,)
            )

            # Count current hits
            cursor.execute(
                "SELECT COALESCE(SUM(hit_count), 0) AS total "
                "FROM rate_limit_buckets WHERE key = %s AND bucket_ts >= %s",
                (key, window_start),
            )
            current_count = cursor.fetchone()["total"]

            if current_count >= limit:
                cursor.execute(
                    "SELECT MIN(bucket_ts) AS oldest "
                    "FROM rate_limit_buckets WHERE key = %s AND bucket_ts >= %s",
                    (key, window_start),
                )
                oldest = cursor.fetchone()["oldest"]
                reset_time = int((oldest + timedelta(seconds=window_seconds) - now).total_seconds()) if oldest else window_seconds
                return True, 0, max(reset_time, 1)

            # Upsert into current-second bucket (still under advisory lock)
            cursor.execute(
                "INSERT INTO rate_limit_buckets (key, bucket_ts, hit_count) "
                "VALUES (%s, %s, 1) "
                "ON CONFLICT (key, bucket_ts) DO UPDATE "
                "SET hit_count = rate_limit_buckets.hit_count + 1",
                (key, bucket_ts),
            )

            # Probabilistic cleanup: ~10% of allowed requests purge old buckets.
            # Avoids serialized DELETE on every call (especially under burst).
            import random
            if random.random() < 0.1:
                cursor.execute(
                    "DELETE FROM rate_limit_buckets WHERE key = %s AND bucket_ts < %s",
                    (key, window_start),
                )

            remaining = max(0, limit - current_count - 1)
            return False, remaining, window_seconds

    # Max distinct keys before forcing a full cleanup pass
    _MEM_MAX_KEYS = 10_000

    def _mem_check(self, key: str, limit: int, window_seconds: int) -> Tuple[bool, int, int]:
        """In-memory fallback."""
        now = datetime.now(timezone.utc)
        window_start = now - timedelta(seconds=window_seconds)

        if (now - self._last_cleanup).total_seconds() >= 300 or len(self._mem_requests) > self._MEM_MAX_KEYS:
            stale = [k for k, v in self._mem_requests.items() if not v or max(v) < window_start]
            for k in stale:
                del self._mem_requests[k]
            # Hard cap: if still over limit after stale cleanup, evict oldest active keys
            if len(self._mem_requests) > self._MEM_MAX_KEYS:
                by_age = sorted(self._mem_requests, key=lambda k: max(self._mem_requests[k]))
                for k in by_age[:len(self._mem_requests) - self._MEM_MAX_KEYS]:
                    del self._mem_requests[k]
            self._last_cleanup = now

        if key in self._mem_requests:
            self._mem_requests[key] = [ts for ts in self._mem_requests[key] if ts > window_start]
        else:
            self._mem_requests[key] = []

        current_count = len(self._mem_requests[key])
        remaining = max(0, limit - current_count)

        if self._mem_requests[key]:
            oldest = min(self._mem_requests[key])
            reset_time = int((oldest + timedelta(seconds=window_seconds) - now).total_seconds())
        else:
            reset_time = window_seconds

        if current_count >= limit:
            return True, 0, reset_time

        self._mem_requests[key].append(now)
        return False, remaining - 1, reset_time


# Global rate limiter instance
rate_limiter = RateLimiter()
