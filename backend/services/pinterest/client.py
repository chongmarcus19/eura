"""
Pinterest API v5 Client.

Wrapper around Pinterest REST API for fetching user data:
- User account info
- Boards and board sections
- Pins from boards

Pinterest API Reference:
https://developers.pinterest.com/docs/api/v5/
"""

import httpx
from typing import Optional, List, Dict, Any, AsyncGenerator
from datetime import datetime
import logging

logger = logging.getLogger(__name__)

# Pinterest API base URLs
PINTEREST_API_BASE = "https://api.pinterest.com/v5"
PINTEREST_SANDBOX_API_BASE = "https://api-sandbox.pinterest.com/v5"

# Rate limiting
RATE_LIMIT_REQUESTS_PER_MINUTE = 1000  # Pinterest default
REQUEST_TIMEOUT = 30.0


class PinterestAPIError(Exception):
    """Exception raised for Pinterest API errors"""
    def __init__(self, message: str, status_code: int = None, error_code: str = None):
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        super().__init__(self.message)


class PinterestClient:
    """
    Pinterest API v5 client.
    
    Usage:
        client = PinterestClient(access_token="...")
        
        # Get user info
        user = await client.get_user_account()
        
        # Get all boards
        boards = await client.get_boards()
        
        # Get pins from a board
        async for pin in client.get_board_pins(board_id):
            print(pin['id'], pin['media']['images']['orig']['url'])
    """
    
    def __init__(self, access_token: str, sandbox: bool = False):
        """
        Initialize Pinterest client.
        
        Args:
            access_token: Valid Pinterest OAuth access token
            sandbox: If True, use sandbox API (for testing with sandbox tokens)
        """
        self.access_token = access_token
        self.sandbox = sandbox
        self._base_url = PINTEREST_SANDBOX_API_BASE if sandbox else PINTEREST_API_BASE
        self._client: Optional[httpx.AsyncClient] = None
    
    async def __aenter__(self):
        """Async context manager entry"""
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {self.access_token}",
                "Content-Type": "application/json"
            },
            timeout=REQUEST_TIMEOUT
        )
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit"""
        if self._client:
            await self._client.aclose()
            self._client = None
    
    async def _request(
        self,
        method: str,
        endpoint: str,
        params: Dict = None,
        data: Dict = None
    ) -> Dict[str, Any]:
        """
        Make authenticated request to Pinterest API.
        
        Args:
            method: HTTP method (GET, POST, etc.)
            endpoint: API endpoint (e.g., /user_account)
            params: Query parameters
            data: Request body (for POST/PUT)
            
        Returns:
            Response JSON
            
        Raises:
            PinterestAPIError: If request fails
        """
        if self._client is None:
            # Create client for one-off requests
            async with httpx.AsyncClient(
                base_url=PINTEREST_API_BASE,
                headers={
                    "Authorization": f"Bearer {self.access_token}",
                    "Content-Type": "application/json"
                },
                timeout=REQUEST_TIMEOUT
            ) as client:
                return await self._make_request(client, method, endpoint, params, data)
        else:
            return await self._make_request(self._client, method, endpoint, params, data)
    
    async def _make_request(
        self,
        client: httpx.AsyncClient,
        method: str,
        endpoint: str,
        params: Dict = None,
        data: Dict = None
    ) -> Dict[str, Any]:
        """Execute the HTTP request"""
        try:
            response = await client.request(
                method=method,
                url=endpoint,
                params=params,
                json=data
            )
            
            # Handle rate limiting
            if response.status_code == 429:
                raise PinterestAPIError(
                    "Rate limit exceeded. Please try again later.",
                    status_code=429,
                    error_code="RATE_LIMITED"
                )
            
            # Handle auth errors
            if response.status_code == 401:
                raise PinterestAPIError(
                    "Access token is invalid or expired",
                    status_code=401,
                    error_code="AUTH_EXPIRED"
                )
            
            if response.status_code == 403:
                body = response.text[:500] if response.content else "no body"
                logger.error(f"Pinterest 403 on {method} {endpoint}: {body}")
                raise PinterestAPIError(
                    f"Access forbidden ({body}). Check OAuth scopes / app access level.",
                    status_code=403,
                    error_code="FORBIDDEN"
                )
            
            # Handle other errors
            if response.status_code >= 400:
                error_data = response.json() if response.content else {}
                raise PinterestAPIError(
                    f"API error: {error_data.get('message', response.text)}",
                    status_code=response.status_code,
                    error_code=str(error_data.get('code', 'UNKNOWN'))
                )
            
            return response.json()
            
        except httpx.RequestError as e:
            raise PinterestAPIError(
                f"Network error: {str(e)}",
                error_code="NETWORK_ERROR"
            )
    
    # ==================== USER ACCOUNT ====================
    
    async def get_user_account(self) -> Dict[str, Any]:
        """
        Get the authenticated user's account info.
        
        Returns:
            Dict with user info:
            - username: Pinterest username
            - id: Pinterest user ID  
            - profile_image: URL to profile image
            - website_url: User's website
            - pin_count: Number of pins
            - follower_count: Number of followers
            - following_count: Number following
            - board_count: Number of boards
        """
        response = await self._request("GET", "/user_account")
        
        logger.info(f"Fetched Pinterest user account: {response.get('username')}")
        return response
    
    # ==================== BOARDS ====================
    
    async def get_boards(
        self,
        page_size: int = 25,
        privacy: str = None
    ) -> List[Dict[str, Any]]:
        """
        Get all boards owned by the authenticated user.
        
        Args:
            page_size: Number of boards per page (max 250)
            privacy: Filter by privacy (PUBLIC, PROTECTED, SECRET, or None for all)
            
        Returns:
            List of board dicts with:
            - id: Board ID
            - name: Board name
            - description: Board description
            - pin_count: Number of pins
            - privacy: PUBLIC, PROTECTED, or SECRET
            - owner: Owner info
        """
        boards = []
        bookmark = None
        
        params = {"page_size": min(page_size, 250)}
        if privacy:
            params["privacy"] = privacy
        
        while True:
            if bookmark:
                params["bookmark"] = bookmark
            
            response = await self._request("GET", "/boards", params=params)
            
            items = response.get("items", [])
            boards.extend(items)
            
            bookmark = response.get("bookmark")
            if not bookmark or not items:
                break
        
        logger.info(f"Fetched {len(boards)} Pinterest boards")
        return boards
    
    async def get_board(self, board_id: str) -> Dict[str, Any]:
        """
        Get a specific board by ID.
        
        Args:
            board_id: Pinterest board ID
            
        Returns:
            Board dict with id, name, description, pin_count, etc.
        """
        response = await self._request("GET", f"/boards/{board_id}")
        return response
    
    async def get_board_sections(self, board_id: str) -> List[Dict[str, Any]]:
        """
        Get sections within a board.
        
        Args:
            board_id: Pinterest board ID
            
        Returns:
            List of section dicts with id, name
        """
        sections = []
        bookmark = None
        
        while True:
            params = {"page_size": 25}
            if bookmark:
                params["bookmark"] = bookmark
            
            response = await self._request(
                "GET", 
                f"/boards/{board_id}/sections",
                params=params
            )
            
            items = response.get("items", [])
            sections.extend(items)
            
            bookmark = response.get("bookmark")
            if not bookmark or not items:
                break
        
        return sections
    
    # ==================== PINS ====================
    
    async def get_board_pins(
        self,
        board_id: str,
        page_size: int = 25
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Get all pins from a board (generator for memory efficiency).
        
        Args:
            board_id: Pinterest board ID
            page_size: Number of pins per page (max 250)
            
        Yields:
            Pin dicts with:
            - id: Pin ID
            - title: Pin title
            - description: Pin description
            - link: Original link
            - media: Media info with image URLs
            - created_at: When pin was created
        """
        bookmark = None
        total_fetched = 0
        
        while True:
            params = {"page_size": min(page_size, 250)}
            if bookmark:
                params["bookmark"] = bookmark
            
            response = await self._request(
                "GET",
                f"/boards/{board_id}/pins",
                params=params
            )
            
            items = response.get("items", [])
            for pin in items:
                yield pin
                total_fetched += 1
            
            bookmark = response.get("bookmark")
            if not bookmark or not items:
                break
        
        logger.debug(f"Fetched {total_fetched} pins from board {board_id}")
    
    async def get_board_pins_list(
        self,
        board_id: str,
        limit: int = None
    ) -> List[Dict[str, Any]]:
        """
        Get pins from a board as a list.
        
        Args:
            board_id: Pinterest board ID
            limit: Maximum number of pins to return (None for all)
            
        Returns:
            List of pin dicts
        """
        pins = []
        async for pin in self.get_board_pins(board_id):
            pins.append(pin)
            if limit and len(pins) >= limit:
                break
        return pins
    
    async def get_pin(self, pin_id: str) -> Dict[str, Any]:
        """
        Get a specific pin by ID.
        
        Args:
            pin_id: Pinterest pin ID
            
        Returns:
            Pin dict with full details
        """
        response = await self._request("GET", f"/pins/{pin_id}")
        return response
    
    # ==================== HELPER METHODS ====================
    
    @staticmethod
    def extract_image_url(pin: Dict[str, Any], size: str = "1200x") -> Optional[str]:
        """
        Extract image URL from pin data.
        
        Args:
            pin: Pin dict from API
            size: Image size - '1200x' (largest), '600x', '400x300', '150x150' (smallest)
                  Note: 'orig' is not available from Pinterest API v5
            
        Returns:
            Image URL or None if not available
        """
        # Preferred sizes in order (largest to smallest)
        SIZE_PREFERENCE = ["1200x", "600x", "400x300", "150x150"]
        
        try:
            media = pin.get("media", {})
            
            # Handle different media types
            media_type = media.get("media_type")
            
            if media_type == "image":
                images = media.get("images", {})
                
                # Try requested size first
                if size in images:
                    return images[size].get("url")
                
                # Fall back to largest available
                for preferred in SIZE_PREFERENCE:
                    if preferred in images:
                        return images[preferred].get("url")
                
                # Try any available size
                for img_size, img_data in images.items():
                    if "url" in img_data:
                        return img_data["url"]
            
            elif media_type == "video":
                # For videos, get the cover image
                cover = media.get("cover_image_url")
                if cover:
                    return cover
            
            # Fallback: try top-level image
            if "image" in pin:
                return pin["image"].get("original", {}).get("url")
            
            return None
            
        except Exception as e:
            logger.warning(f"Failed to extract image URL from pin: {e}")
            return None
    
    # ==================== WRITE OPERATIONS (Milestone 2) ====================

    async def create_board(
        self,
        name: str,
        description: str = "",
        privacy: str = "SECRET",
    ) -> Dict[str, Any]:
        """
        Create a new Pinterest board.

        Args:
            name: Board name
            description: Board description
            privacy: PUBLIC, PROTECTED, or SECRET

        Returns:
            Created board dict with id, name, privacy, etc.
        """
        response = await self._request("POST", "/boards", data={
            "name": name,
            "description": description,
            "privacy": privacy,
        })
        logger.info(f"Created Pinterest board: {name} (privacy={privacy}, id={response.get('id')})")
        return response

    async def create_pin(
        self,
        board_id: str,
        title: str = "",
        description: str = "",
        image_url: str = "",
        link: str = "",
    ) -> Dict[str, Any]:
        """
        Create a pin on a board using an image URL.

        Pinterest API v5 has no native re-pin endpoint; this creates a new pin
        with the same image URL via media_source.

        Args:
            board_id: Target board ID
            title: Pin title
            description: Pin description
            image_url: Source image URL
            link: Optional link URL

        Returns:
            Created pin dict with id, etc.
        """
        data: Dict[str, Any] = {
            "board_id": board_id,
            "title": title,
            "description": description,
            "media_source": {
                "source_type": "image_url",
                "url": image_url,
            },
        }
        if link:
            data["link"] = link
        response = await self._request("POST", "/pins", data=data)
        logger.info(f"Created pin on board {board_id}: id={response.get('id')}")
        return response

    # ==================== HELPER METHODS ====================

    @staticmethod
    def extract_pin_metadata(pin: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract relevant metadata from pin for style analysis.

        Args:
            pin: Pin dict from API

        Returns:
            Dict with title, description, link, created_at, dominant_color
        """
        return {
            "pin_id": pin.get("id"),
            "title": pin.get("title"),
            "description": pin.get("description"),
            "link": pin.get("link"),
            "created_at": pin.get("created_at"),
            "dominant_color": pin.get("dominant_color"),
            "board_id": pin.get("board_id"),
            "alt_text": pin.get("alt_text")
        }
