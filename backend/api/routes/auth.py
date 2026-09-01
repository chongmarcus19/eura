"""
Authentication routes for Mira API.
Handles user registration, login, token refresh, and password management.
"""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from api.auth import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_current_user,
    get_token_hash,
    hash_password,
    rate_limiter,
    verify_password,
)
from api.models import PasswordResetModel, TokenModel, UserModel
from api.schemas import (
    ApiResponse,
    AppleAuthRequest,
    ForgotPasswordRequest,
    GoogleAuthRequest,
    LoginRequest,
    RefreshTokenRequest,
    RegisterRequest,
    ResetPasswordRequest,
)
from services.apple import signin as apple_signin

logger = logging.getLogger(__name__)


def _redact_email(email: str | None) -> str:
    """A stable, non-reversible handle for an address, for logs.

    PRIVACY IS THE PRODUCT'S STATED ADVANTAGE, AND THE LOGS DID NOT REFLECT IT. A 41-minute prod
    log pull on 2026-09-01 carried two users' plaintext addresses ("Tokens refreshed for user:
    ...@gmail.com") into a file that gets copied into tickets, pasted into reviews and handed to
    tooling. Nothing here needs the address — every one of these lines exists to answer "which
    account", and a domain plus a short digest answers that while surviving being read by someone
    who should not have it.

    Keeps the domain, because "is this the test account or a real signup" is a question these
    lines are genuinely asked, and the domain is the part that answers it.
    """
    if not email or "@" not in email:
        return "unknown"
    import hashlib

    local, _, domain = email.partition("@")
    return f"{hashlib.sha256(local.encode()).hexdigest()[:8]}@{domain}"


router = APIRouter(prefix="/auth", tags=["Authentication"])

# Initialize models
user_model = UserModel()
token_model = TokenModel()
password_reset_model = PasswordResetModel()


@router.post("/register", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
async def register(request: RegisterRequest) -> dict[str, Any]:
    """
    Register a new user account.

    Creates a new user with email/password authentication and optional style profile.
    Returns user data and JWT tokens for immediate authentication.
    """
    # Rate limiting: 10 requests per minute
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"register:{request.email}", limit=10, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many registration attempts",
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset_time)},
        )

    # Hash password
    password_hash = hash_password(request.password)

    # Prepare style profile
    style_profile = None
    if request.style_profile:
        style_profile = {
            "favoriteColors": request.style_profile.favorite_colors,
            "preferredStyles": request.style_profile.preferred_styles,
            "avoidColors": request.style_profile.avoid_colors,
            "bodyType": request.style_profile.body_type,
            "lifestyle": request.style_profile.lifestyle,
        }

    try:
        # Create user
        user = user_model.create_user(
            email=request.email, password_hash=password_hash, name=request.name, style_profile=style_profile
        )

        if not user:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="User with this email already exists",
                headers={"X-Error-Code": "USER_ALREADY_EXISTS"},
            )

        # Generate tokens
        access_token = create_access_token(user["id"], user["email"])
        refresh_token, expires_at, token_hash = create_refresh_token(user["id"])

        # Store refresh token
        token_model.store_refresh_token(user["id"], token_hash, expires_at)

        # Get user stats
        stats = user_model.get_user_stats(user["id"])
        user["stats"] = stats
    except HTTPException:
        raise
    except Exception:
        logger.exception(f"Registration failed for {request.email}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Service temporarily unavailable")

    logger.info(f"New user registered: {_redact_email(user['email'])}")

    return {"success": True, "data": {"user": user, "accessToken": access_token, "refreshToken": refresh_token}}


@router.post("/login", response_model=ApiResponse)
async def login(request: LoginRequest) -> dict[str, Any]:
    """
    Authenticate an existing user.

    Validates credentials and returns JWT tokens for session management.
    """
    # Rate limiting: 10 requests per minute per email
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"login:{request.email}", limit=10, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts",
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset_time)},
        )

    try:
        # Get user by email
        user = user_model.get_user_by_email(request.email)
    except Exception:
        logger.exception(f"Login DB lookup failed for {request.email}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Service temporarily unavailable")

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"X-Error-Code": "AUTH_INVALID_CREDENTIALS"},
        )

    # Verify password
    if not verify_password(request.password, user.get("password_hash", "")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"X-Error-Code": "AUTH_INVALID_CREDENTIALS"},
        )

    # Remove password hash from response
    user.pop("password_hash", None)

    try:
        # Generate tokens
        access_token = create_access_token(user["id"], user["email"])
        refresh_token, expires_at, token_hash = create_refresh_token(user["id"])

        # Store refresh token
        token_model.store_refresh_token(user["id"], token_hash, expires_at)

        # Get user stats
        stats = user_model.get_user_stats(user["id"])
        user["stats"] = stats
    except Exception:
        logger.exception(f"Login token generation failed for {user['email']}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Service temporarily unavailable")

    logger.info(f"User logged in: {_redact_email(user['email'])}")

    return {"success": True, "data": {"user": user, "accessToken": access_token, "refreshToken": refresh_token}}


@router.post("/refresh", response_model=ApiResponse)
async def refresh_token(request: RefreshTokenRequest) -> dict[str, Any]:
    """
    Refresh an expired access token.

    Validates the refresh token and issues new access and refresh tokens.
    The old refresh token is invalidated.
    """
    # Decode the refresh token
    try:
        payload = decode_token(request.refresh_token)
    except HTTPException:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
            headers={"X-Error-Code": "AUTH_REFRESH_FAILED"},
        )

    if payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
            headers={"X-Error-Code": "AUTH_REFRESH_FAILED"},
        )

    try:
        # Validate token in database
        token_hash = get_token_hash(request.refresh_token)
        user_id = token_model.validate_refresh_token(token_hash)

        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token has been revoked or expired",
                headers={"X-Error-Code": "AUTH_REFRESH_FAILED"},
            )

        # Get user
        user = user_model.get_user_by_id(user_id)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
                headers={"X-Error-Code": "USER_NOT_FOUND"},
            )

        # Revoke old refresh token
        token_model.revoke_token(token_hash)

        # Generate new tokens
        new_access_token = create_access_token(user["id"], user["email"])
        new_refresh_token, expires_at, new_token_hash = create_refresh_token(user["id"])

        # Store new refresh token
        token_model.store_refresh_token(user["id"], new_token_hash, expires_at)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Token refresh failed")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Service temporarily unavailable")

    logger.info(f"Tokens refreshed for user: {_redact_email(user['email'])}")

    return {"success": True, "data": {"user": user, "accessToken": new_access_token, "refreshToken": new_refresh_token}}


@router.post("/logout", response_model=ApiResponse)
async def logout(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Invalidate the current session.

    Revokes all refresh tokens for the user, effectively logging them out
    of all sessions.
    """
    try:
        # Revoke all user tokens
        revoked_count = token_model.revoke_all_user_tokens(current_user["user_id"])
    except Exception:
        logger.exception(f"Logout failed for {current_user['email']}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Service temporarily unavailable")

    logger.info(f"User logged out: {_redact_email(current_user['email'])}, revoked {revoked_count} tokens")

    return {"success": True, "message": "Logged out successfully"}


@router.post("/forgot-password", response_model=ApiResponse)
async def forgot_password(request: ForgotPasswordRequest) -> dict[str, Any]:
    """
    Initiate password reset flow.

    Sends a password reset email if the user exists.
    Always returns success to prevent email enumeration.
    """
    # Rate limiting: 3 requests per minute
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"forgot:{request.email}", limit=3, window_seconds=60
    )
    if is_limited:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many password reset attempts")

    try:
        # Check if user exists
        user = user_model.get_user_by_email(request.email)

        if user:
            # Generate reset token
            reset_token = password_reset_model.create_reset_token(user["id"])

            # Send password reset email
            from services.email_service import send_password_reset_email

            email_sent = send_password_reset_email(
                to_email=request.email,
                reset_token=reset_token,
                user_name=user.get("name"),
            )
            if email_sent:
                logger.info(f"Password reset email sent to {_redact_email(request.email)}")
            else:
                logger.warning(f"Password reset email failed for {_redact_email(request.email)} (token still valid)")
    except Exception as e:
        logger.error(f"Forgot password flow failed for {request.email}: {e}")

    # Always return success to prevent email enumeration
    return {"success": True, "message": "Password reset email sent if account exists"}


@router.post("/reset-password", response_model=ApiResponse)
async def reset_password(request: ResetPasswordRequest) -> dict[str, Any]:
    """
    Complete password reset with token.

    Validates the reset token and updates the user's password.
    """
    try:
        # Validate token and get user_id
        user_id = password_reset_model.validate_and_use_token(request.token)

        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired reset token",
                headers={"X-Error-Code": "AUTH_TOKEN_INVALID"},
            )

        # Hash new password
        new_password_hash = hash_password(request.new_password)

        # Update password
        updated_user = user_model.update_user(user_id, password_hash=new_password_hash)

        if not updated_user:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update password")

        # Revoke all refresh tokens (force re-login)
        token_model.revoke_all_user_tokens(user_id)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Password reset failed")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Service temporarily unavailable")

    logger.info(f"Password reset completed for user: {user_id}")

    return {"success": True, "message": "Password reset successfully"}


# ============================================
# SOCIAL AUTH ENDPOINTS
# ============================================

import os

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
APPLE_CLIENT_ID = os.getenv("APPLE_CLIENT_ID", "")


def _claim_is_true(value: Any) -> bool:
    """An OIDC boolean claim, which providers send as a bool OR the string "true".

    Anything else — absent, "false", None, 0 — is NOT verified. Defaulting the other
    way would make a missing claim indistinguishable from a verified one, which is
    the whole failure this guards.
    """
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


APPLE_PRIVATE_RELAY_DOMAIN = "privaterelay.appleid.com"


def _is_apple_relay_email(email: str | None) -> bool:
    """Did the user pick "Hide My Email" rather than "Share My Email"?

    Apple offers that choice ONCE, on first authorization, and then remembers it forever.
    Choosing Hide means Apple invents `random@privaterelay.appleid.com` and sends US that,
    never the real address — so our email-based account linking finds nothing and creates a
    SECOND account. The same person then has their closet and taste under one account and an
    empty one under the relay, with no way to tell from inside the app why.

    Board #142/#144 ruled the nudge (option b): detect it, tell them, do not block. Keying
    Apple on the stable `sub` instead of email is the real fix and is a schema change —
    deliberately not before TestFlight.
    """
    return bool(email) and email.strip().lower().endswith("@" + APPLE_PRIVATE_RELAY_DOMAIN)


@router.post("/google", response_model=ApiResponse, status_code=status.HTTP_200_OK)
async def google_auth(request: GoogleAuthRequest) -> dict[str, Any]:
    """
    Authenticate via Google Sign-In.

    Verifies the Google id_token, upserts the user (linking by google_id
    first, then falling back to email), and returns JWT tokens.
    """
    # Rate limiting: 10 per minute per token prefix
    token_prefix = request.id_token[:16] if len(request.id_token) > 16 else request.id_token
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"google_auth:{token_prefix}", limit=10, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication attempts",
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset_time)},
        )

    if not GOOGLE_CLIENT_ID:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Sign-In is not configured",
        )

    # 1. Verify Google id_token
    try:
        from google.auth.transport import requests as google_requests
        from google.oauth2 import id_token as google_id_token

        id_info = google_id_token.verify_oauth2_token(
            request.id_token,
            google_requests.Request(),
            GOOGLE_CLIENT_ID,
        )
    except ValueError as e:
        logger.warning(f"Google token verification failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google token",
            headers={"X-Error-Code": "AUTH_GOOGLE_TOKEN_INVALID"},
        )

    google_sub = id_info["sub"]
    email = id_info.get("email")
    name = id_info.get("name")
    email_verified = _claim_is_true(id_info.get("email_verified"))

    try:
        # 2. Upsert — match on google_id first, then fall back to email
        user = user_model.get_user_by_google_id(google_sub)
        is_new_user = False

        if not user and email:
            existing = user_model.get_user_by_email(email)

            # DO NOT LINK ON AN UNVERIFIED EMAIL. Matching google_id is proof of the
            # Google account; matching an email is only proof of a CLAIM to that
            # address. Google lets a Workspace admin create accounts with arbitrary
            # unverified emails, so without this an attacker who controls any domain
            # can mint `victim@gmail.com`-shaped claims and link straight into the
            # victim's password account — taking the closet, taste identity and
            # memory with it. Google's own guidance is to trust `email` for account
            # linking only when `email_verified` is true.
            #
            # Refuse loudly rather than falling through to create: creation would
            # collide on the UNIQUE email constraint and surface as a confusing
            # "already exists", hiding a security decision behind a data error.
            #
            # NOT APPLIED TO APPLE, on purpose. Apple issues the address itself —
            # either the real Apple ID email or a relay Apple generated — so you
            # cannot assert someone else's email to Apple the way you can to Google.
            # Gating it there would risk breaking a working link for no threat.
            if existing and not email_verified:
                logger.warning(f"Google auth refused: unverified email claims an existing account (sub={google_sub})")
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="This Google account's email is not verified. Sign in with your password instead.",
                    headers={"X-Error-Code": "AUTH_EMAIL_NOT_VERIFIED"},
                )

            if existing:
                user = existing
                # Link Google to existing email account
                user_model.link_google_id(user["id"], google_sub)
                user.pop("password_hash", None)

        if not user:
            user = user_model.create_social_user(
                email=email,
                name=name,
                google_id=google_sub,
            )
            is_new_user = True

        if not user:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Account with this email already exists",
                headers={"X-Error-Code": "USER_ALREADY_EXISTS"},
            )

        # Remove password hash if present
        user.pop("password_hash", None)

        # 3. Generate tokens
        access_token = create_access_token(user["id"], user["email"] or "")
        refresh_token, expires_at, token_hash = create_refresh_token(user["id"])
        token_model.store_refresh_token(user["id"], token_hash, expires_at)

        stats = user_model.get_user_stats(user["id"])
        user["stats"] = stats
    except HTTPException:
        raise
    except Exception:
        logger.exception(f"Google auth failed for sub={google_sub}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable",
        )

    logger.info(f"Google auth {'new' if is_new_user else 'existing'} user: {_redact_email(user.get('email'))}")

    return {
        "success": True,
        "data": {
            "user": user,
            "accessToken": access_token,
            "refreshToken": refresh_token,
            "isNewUser": is_new_user,
        },
    }


@router.post("/apple", response_model=ApiResponse, status_code=status.HTTP_200_OK)
async def apple_auth(request: AppleAuthRequest) -> dict[str, Any]:
    """
    Authenticate via Apple Sign-In.

    Verifies the Apple identity_token, upserts the user (linking by apple_id
    first, then falling back to email), and returns JWT tokens.
    Apple only returns email on the very first sign-in — store it then.
    """
    # Rate limiting
    token_prefix = request.identity_token[:16] if len(request.identity_token) > 16 else request.identity_token
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"apple_auth:{token_prefix}", limit=10, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication attempts",
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset_time)},
        )

    if not APPLE_CLIENT_ID:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Apple Sign-In is not configured",
        )

    # 1. Verify Apple identity_token
    try:
        import jwt as pyjwt
        import requests as http_requests
        from jwt.algorithms import RSAAlgorithm

        apple_keys_response = http_requests.get(
            "https://appleid.apple.com/auth/keys",
            timeout=10,
        )
        apple_keys_response.raise_for_status()
        apple_keys = apple_keys_response.json()

        unverified_header = pyjwt.get_unverified_header(request.identity_token)
        matching_key = next(
            (k for k in apple_keys["keys"] if k["kid"] == unverified_header["kid"]),
            None,
        )
        if not matching_key:
            raise ValueError("No matching Apple public key found")

        public_key = RSAAlgorithm.from_jwk(matching_key)

        payload = pyjwt.decode(
            request.identity_token,
            public_key,
            algorithms=["RS256"],
            audience=APPLE_CLIENT_ID,
        )
    except (ValueError, pyjwt.InvalidTokenError, Exception) as e:
        logger.warning(f"Apple token verification failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Apple token",
            headers={"X-Error-Code": "AUTH_APPLE_TOKEN_INVALID"},
        )

    apple_sub = payload["sub"]
    email = payload.get("email")  # only present on first sign-in

    try:
        # 2. Upsert
        user = user_model.get_user_by_apple_id(apple_sub)
        is_new_user = False
        used_apple_relay = False

        if not user and email:
            user = user_model.get_user_by_email(email)
            if user:
                # Link Apple to existing email account
                user_model.link_apple_id(user["id"], apple_sub)
                user.pop("password_hash", None)

        if not user:
            user = user_model.create_social_user(
                email=email,
                name=request.full_name,
                apple_id=apple_sub,
            )
            is_new_user = True
            # A NEW account on a relay address is the ambiguous case: this is either a genuinely
            # new user (fine — relay forwarding works, nothing is broken) or someone who already
            # has an Eura account under their real address and just got a second, empty one. We
            # cannot tell which from here, so we do not guess and we do not block. The client
            # shows a one-time nudge; #144 ruled that a merge flow is not worth building for ~11
            # users before TestFlight.
            used_apple_relay = _is_apple_relay_email(email)

        if not user:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Account with this email already exists",
                headers={"X-Error-Code": "USER_ALREADY_EXISTS"},
            )

        # Remove password hash if present
        user.pop("password_hash", None)

        # 2b. Exchange the authorization code for a refresh token (audit F5).
        #
        # HAS to happen here: the code is single-use and expires in minutes, so
        # there is no deferring it to deletion time, which is when we actually
        # need the refresh token.
        #
        # Best-effort by design. A failure here must NEVER block a sign-in —
        # the user came to talk to Eura, and the only thing lost is our ability
        # to revoke later, which is recoverable on their next sign-in. Logged at
        # warning so it is visible without being alarming.
        if request.authorization_code and apple_signin.is_configured():
            try:
                apple_refresh = apple_signin.exchange_authorization_code(request.authorization_code)
                if apple_refresh:
                    user_model.set_apple_refresh_token(user["id"], apple_refresh)
                else:
                    logger.warning(f"Apple code exchange returned no refresh token for user {user['id']}")
            except apple_signin.AppleSignInError as e:
                logger.warning(f"Apple code exchange failed for user {user['id']}: {e}")

        # 3. Generate tokens
        access_token = create_access_token(user["id"], user["email"] or "")
        refresh_token, expires_at, token_hash = create_refresh_token(user["id"])
        token_model.store_refresh_token(user["id"], token_hash, expires_at)

        stats = user_model.get_user_stats(user["id"])
        user["stats"] = stats
    except HTTPException:
        raise
    except Exception:
        logger.exception(f"Apple auth failed for sub={apple_sub}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable",
        )

    logger.info(
        f"Apple auth {'new' if is_new_user else 'existing'} user: {user.get('email')}"
        + (" [relay email — new account, nudge shown]" if used_apple_relay else "")
    )

    return {
        "success": True,
        "data": {
            "user": user,
            "accessToken": access_token,
            "refreshToken": refresh_token,
            "isNewUser": is_new_user,
            # True ONLY when Apple's Hide My Email produced a brand-new account. Never on a
            # returning apple_id and never when the address linked to an existing account —
            # in both of those the user is already where they belong and a nudge would be noise.
            "usedAppleRelay": used_apple_relay,
        },
    }
