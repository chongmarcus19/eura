"""
Authentication routes for Mira API.
Handles user registration, login, token refresh, and password management.
"""

from fastapi import APIRouter, HTTPException, status, Depends
from typing import Dict, Any
from datetime import datetime
import logging

from api.schemas import (
    ApiResponse, RegisterRequest, LoginRequest, RefreshTokenRequest,
    ForgotPasswordRequest, ResetPasswordRequest, AuthResponse, UserResponse
)
from api.auth import (
    hash_password, verify_password, create_access_token, create_refresh_token,
    decode_token, get_token_hash, get_current_user, rate_limiter
)
from api.models import UserModel, TokenModel, PasswordResetModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])

# Initialize models
user_model = UserModel()
token_model = TokenModel()
password_reset_model = PasswordResetModel()


@router.post("/register", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
async def register(request: RegisterRequest) -> Dict[str, Any]:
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
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_time)
            }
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
            "lifestyle": request.style_profile.lifestyle
        }

    try:
        # Create user
        user = user_model.create_user(
            email=request.email,
            password_hash=password_hash,
            name=request.name,
            style_profile=style_profile
        )

        if not user:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="User with this email already exists",
                headers={"X-Error-Code": "USER_ALREADY_EXISTS"}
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
    except Exception as e:
        logger.exception(f"Registration failed for {request.email}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable"
        )

    logger.info(f"New user registered: {user['email']}")

    return {
        "success": True,
        "data": {
            "user": user,
            "accessToken": access_token,
            "refreshToken": refresh_token
        }
    }


@router.post("/login", response_model=ApiResponse)
async def login(request: LoginRequest) -> Dict[str, Any]:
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
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_time)
            }
        )
    
    try:
        # Get user by email
        user = user_model.get_user_by_email(request.email)
    except Exception as e:
        logger.exception(f"Login DB lookup failed for {request.email}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable"
        )

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"X-Error-Code": "AUTH_INVALID_CREDENTIALS"}
        )

    # Verify password
    if not verify_password(request.password, user.get("password_hash", "")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"X-Error-Code": "AUTH_INVALID_CREDENTIALS"}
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
    except Exception as e:
        logger.exception(f"Login token generation failed for {user['email']}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable"
        )

    logger.info(f"User logged in: {user['email']}")

    return {
        "success": True,
        "data": {
            "user": user,
            "accessToken": access_token,
            "refreshToken": refresh_token
        }
    }


@router.post("/refresh", response_model=ApiResponse)
async def refresh_token(request: RefreshTokenRequest) -> Dict[str, Any]:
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
            headers={"X-Error-Code": "AUTH_REFRESH_FAILED"}
        )
    
    if payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
            headers={"X-Error-Code": "AUTH_REFRESH_FAILED"}
        )
    
    try:
        # Validate token in database
        token_hash = get_token_hash(request.refresh_token)
        user_id = token_model.validate_refresh_token(token_hash)

        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token has been revoked or expired",
                headers={"X-Error-Code": "AUTH_REFRESH_FAILED"}
            )

        # Get user
        user = user_model.get_user_by_id(user_id)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
                headers={"X-Error-Code": "USER_NOT_FOUND"}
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
    except Exception as e:
        logger.exception("Token refresh failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable"
        )

    logger.info(f"Tokens refreshed for user: {user['email']}")

    return {
        "success": True,
        "data": {
            "user": user,
            "accessToken": new_access_token,
            "refreshToken": new_refresh_token
        }
    }


@router.post("/logout", response_model=ApiResponse)
async def logout(current_user: dict = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Invalidate the current session.
    
    Revokes all refresh tokens for the user, effectively logging them out
    of all sessions.
    """
    try:
        # Revoke all user tokens
        revoked_count = token_model.revoke_all_user_tokens(current_user["user_id"])
    except Exception as e:
        logger.exception(f"Logout failed for {current_user['email']}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable"
        )

    logger.info(f"User logged out: {current_user['email']}, revoked {revoked_count} tokens")

    return {
        "success": True,
        "message": "Logged out successfully"
    }


@router.post("/forgot-password", response_model=ApiResponse)
async def forgot_password(request: ForgotPasswordRequest) -> Dict[str, Any]:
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
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many password reset attempts"
        )
    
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
                logger.info(f"Password reset email sent to {request.email}")
            else:
                logger.warning(f"Password reset email failed for {request.email} (token still valid)")
    except Exception as e:
        logger.error(f"Forgot password flow failed for {request.email}: {e}")

    # Always return success to prevent email enumeration
    return {
        "success": True,
        "message": "Password reset email sent if account exists"
    }


@router.post("/reset-password", response_model=ApiResponse)
async def reset_password(request: ResetPasswordRequest) -> Dict[str, Any]:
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
                headers={"X-Error-Code": "AUTH_TOKEN_INVALID"}
            )

        # Hash new password
        new_password_hash = hash_password(request.new_password)

        # Update password
        updated_user = user_model.update_user(user_id, password_hash=new_password_hash)

        if not updated_user:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update password"
            )

        # Revoke all refresh tokens (force re-login)
        token_model.revoke_all_user_tokens(user_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Password reset failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable"
        )

    logger.info(f"Password reset completed for user: {user_id}")

    return {
        "success": True,
        "message": "Password reset successfully"
    }
