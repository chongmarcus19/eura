"""
Pinterest OAuth 2.0 Authentication Handler.

Handles the full OAuth flow for Pinterest API v5:
1. Generate authorization URL
2. Exchange authorization code for tokens
3. Refresh expired access tokens
4. Revoke tokens on disconnect

Pinterest OAuth Reference:
https://developers.pinterest.com/docs/getting-started/authentication/
"""

import os
import base64
import secrets
import hashlib
import httpx
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple, Dict, Any
from urllib.parse import urlencode
import logging

logger = logging.getLogger(__name__)

# Pinterest OAuth endpoints
PINTEREST_AUTH_URL = "https://www.pinterest.com/oauth/"
PINTEREST_TOKEN_URL = "https://api.pinterest.com/v5/oauth/token"

# Required scopes for Eura
# - boards:read: List user's public boards
# - boards:read_secret: List user's secret boards
# - boards:write_secret: Create/update Eura Style board (secret)
# - pins:read: Read pins from public boards
# - pins:read_secret: Read pins from secret boards
# - pins:write_secret: Seed pins to Eura Style board (secret)
# - user_accounts:read: Get user profile info
DEFAULT_SCOPES = [
    "boards:read", "boards:read_secret", "boards:write_secret",
    "pins:read", "pins:read_secret", "pins:write_secret",
    "user_accounts:read",
]


class PinterestOAuthError(Exception):
    """Exception raised for Pinterest OAuth errors"""
    def __init__(self, message: str, error_code: str = None):
        self.message = message
        self.error_code = error_code
        super().__init__(self.message)


class PinterestOAuth:
    """
    Pinterest OAuth 2.0 handler.
    
    Usage:
        oauth = PinterestOAuth()
        
        # Step 1: Get auth URL for user to visit
        auth_url, state = oauth.get_authorization_url()
        
        # Step 2: After user authorizes, exchange code for tokens
        tokens = await oauth.exchange_code(code, state)
        
        # Step 3: Refresh tokens when needed
        new_tokens = await oauth.refresh_access_token(refresh_token)
    """
    
    def __init__(
        self,
        client_id: str = None,
        client_secret: str = None,
        redirect_uri: str = None
    ):
        """
        Initialize Pinterest OAuth handler.
        
        Args:
            client_id: Pinterest App ID (from developer console)
            client_secret: Pinterest App Secret
            redirect_uri: OAuth callback URL
        """
        self.client_id = client_id or os.getenv("PINTEREST_APP_ID")
        self.client_secret = client_secret or os.getenv("PINTEREST_APP_SECRET")
        self.redirect_uri = redirect_uri or os.getenv("PINTEREST_REDIRECT_URI")
        
        if not all([self.client_id, self.client_secret, self.redirect_uri]):
            raise PinterestOAuthError(
                "Missing Pinterest OAuth credentials. Set PINTEREST_APP_ID, "
                "PINTEREST_APP_SECRET, and PINTEREST_REDIRECT_URI environment variables."
            )
        
        # State tokens for CSRF protection (in-memory for now, use Redis in production)
        self._pending_states: Dict[str, datetime] = {}
    
    def get_authorization_url(
        self,
        scopes: list = None,
        state: str = None
    ) -> Tuple[str, str]:
        """
        Generate Pinterest authorization URL.
        
        Args:
            scopes: List of OAuth scopes to request (default: boards:read, pins:read, user_accounts:read)
            state: Optional CSRF state token (auto-generated if not provided)
            
        Returns:
            Tuple of (authorization_url, state_token)
        """
        # Generate state token for CSRF protection
        if state is None:
            state = secrets.token_urlsafe(32)
        
        # Store state with expiration (10 minutes)
        self._pending_states[state] = datetime.now(timezone.utc) + timedelta(minutes=10)
        self._cleanup_expired_states()
        
        # Build authorization URL
        scopes = scopes or DEFAULT_SCOPES
        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": ",".join(scopes),
            "state": state
        }
        
        auth_url = f"{PINTEREST_AUTH_URL}?{urlencode(params)}"
        
        logger.info(f"Generated Pinterest auth URL with state: {state[:8]}...")
        return auth_url, state
    
    async def exchange_code(
        self,
        code: str,
        state: str
    ) -> Dict[str, Any]:
        """
        Exchange authorization code for access and refresh tokens.
        
        Args:
            code: Authorization code from Pinterest callback
            state: State token for CSRF validation
            
        Returns:
            Dict with access_token, refresh_token, expires_in, token_type, scope
            
        Raises:
            PinterestOAuthError: If state validation fails or token exchange fails
        """
        # Validate state token
        if not self._validate_state(state):
            raise PinterestOAuthError(
                "Invalid or expired state token",
                error_code="INVALID_STATE"
            )
        
        # Prepare token request
        # Pinterest requires Basic auth with client_id:client_secret
        credentials = f"{self.client_id}:{self.client_secret}"
        auth_header = base64.b64encode(credentials.encode()).decode()
        
        headers = {
            "Authorization": f"Basic {auth_header}",
            "Content-Type": "application/x-www-form-urlencoded"
        }
        
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri
        }
        
        async with httpx.AsyncClient() as client:
            try:
                response = await client.post(
                    PINTEREST_TOKEN_URL,
                    headers=headers,
                    data=data,
                    timeout=30.0
                )
                
                if response.status_code != 200:
                    error_data = response.json() if response.content else {}
                    raise PinterestOAuthError(
                        f"Token exchange failed: {error_data.get('error_description', response.text)}",
                        error_code=error_data.get('error', 'TOKEN_EXCHANGE_FAILED')
                    )
                
                tokens = response.json()
                
                # Calculate expiration timestamp
                expires_in = tokens.get("expires_in", 3600)
                tokens["expires_at"] = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
                
                granted = tokens.get("scope", "")
                logger.info(f"Successfully exchanged Pinterest auth code for tokens (scopes: {granted})")
                return tokens

            except httpx.RequestError as e:
                raise PinterestOAuthError(
                    f"Network error during token exchange: {str(e)}",
                    error_code="NETWORK_ERROR"
                )

    async def exchange_code_direct(self, code: str) -> Dict[str, Any]:
        """Exchange authorization code for tokens WITHOUT in-memory state validation.

        Used by the /callback route where state has already been validated
        structurally (base64 user_id decoded). The /connect and /callback
        endpoints create separate PinterestOAuth instances, so in-memory
        state tracking cannot work across them.
        """
        credentials = f"{self.client_id}:{self.client_secret}"
        auth_header = base64.b64encode(credentials.encode()).decode()

        headers = {
            "Authorization": f"Basic {auth_header}",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri,
        }

        async with httpx.AsyncClient() as client:
            try:
                response = await client.post(
                    PINTEREST_TOKEN_URL, headers=headers, data=data, timeout=30.0
                )
                if response.status_code != 200:
                    error_data = response.json() if response.content else {}
                    raise PinterestOAuthError(
                        f"Token exchange failed: {error_data.get('error_description', response.text)}",
                        error_code=error_data.get("error", "TOKEN_EXCHANGE_FAILED"),
                    )
                tokens = response.json()
                expires_in = tokens.get("expires_in", 3600)
                tokens["expires_at"] = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
                granted = tokens.get("scope", "")
                logger.info(f"Successfully exchanged Pinterest auth code for tokens (scopes: {granted})")
                return tokens
            except httpx.RequestError as e:
                raise PinterestOAuthError(
                    f"Network error during token exchange: {str(e)}",
                    error_code="NETWORK_ERROR",
                )

    async def refresh_access_token(
        self,
        refresh_token: str
    ) -> Dict[str, Any]:
        """
        Refresh an expired access token.
        
        Pinterest refresh tokens are valid for 1 year.
        This returns a new access token (valid ~1 hour) and
        optionally a new refresh token.
        
        Args:
            refresh_token: Current refresh token
            
        Returns:
            Dict with new access_token, refresh_token, expires_in
        """
        credentials = f"{self.client_id}:{self.client_secret}"
        auth_header = base64.b64encode(credentials.encode()).decode()
        
        headers = {
            "Authorization": f"Basic {auth_header}",
            "Content-Type": "application/x-www-form-urlencoded"
        }
        
        data = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token
        }
        
        async with httpx.AsyncClient() as client:
            try:
                response = await client.post(
                    PINTEREST_TOKEN_URL,
                    headers=headers,
                    data=data,
                    timeout=30.0
                )
                
                if response.status_code != 200:
                    error_data = response.json() if response.content else {}
                    raise PinterestOAuthError(
                        f"Token refresh failed: {error_data.get('error_description', response.text)}",
                        error_code=error_data.get('error', 'TOKEN_REFRESH_FAILED')
                    )
                
                tokens = response.json()
                
                # Calculate expiration timestamp
                expires_in = tokens.get("expires_in", 3600)
                tokens["expires_at"] = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
                
                logger.info("Successfully refreshed Pinterest access token")
                return tokens
                
            except httpx.RequestError as e:
                raise PinterestOAuthError(
                    f"Network error during token refresh: {str(e)}",
                    error_code="NETWORK_ERROR"
                )
    
    def _validate_state(self, state: str) -> bool:
        """Validate state token and remove from pending list"""
        if state not in self._pending_states:
            return False
        
        expiration = self._pending_states.pop(state)
        if datetime.now(timezone.utc) > expiration:
            return False
        
        return True
    
    def _cleanup_expired_states(self):
        """Remove expired state tokens"""
        now = datetime.now(timezone.utc)
        expired = [s for s, exp in self._pending_states.items() if exp < now]
        for state in expired:
            del self._pending_states[state]


# Utility function for token hash (for secure storage)
def get_pinterest_token_hash(token: str) -> str:
    """Generate SHA-256 hash of token for secure comparison"""
    return hashlib.sha256(token.encode()).hexdigest()
