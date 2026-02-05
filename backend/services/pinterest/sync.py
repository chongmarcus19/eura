"""
Pinterest Sync Service.

Orchestrates the full Pinterest sync process:
1. Fetch user's boards
2. Filter for fashion-related boards
3. Fetch pins from selected boards
4. Process images through Marqo-FashionCLIP (clustering + embeddings)
5. Extract semantic preferences via GPT-4V (Option B)
6. Store results in database

This is the main entry point for Pinterest integration.
"""

import asyncio
import httpx
import numpy as np
from typing import Optional, List, Dict, Any, Tuple
from datetime import datetime
import logging
from psycopg2.extras import Json

from .client import PinterestClient, PinterestAPIError
from .board_filter import BoardFilter
from .style_extractor import StyleProfileExtractor, StyleProfile

# Import StyleDNAModel and UserModel for database operations
import sys
from pathlib import Path
backend_path = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_path))
from api.models import StyleDNAModel, UserModel
from services.styling_profile.dial_initializer import DialInitializer

logger = logging.getLogger(__name__)

# Configuration
MAX_PINS_PER_BOARD = 50  # Limit pins per board
MAX_BOARDS = 10  # Maximum boards to process
MAX_TOTAL_PINS = 100  # Total pins to process for style extraction
DEFAULT_CLUSTERS = 6  # Number of style clusters for Option B


class PinterestSyncError(Exception):
    """Exception raised during Pinterest sync"""
    def __init__(self, message: str, stage: str = None):
        self.message = message
        self.stage = stage
        super().__init__(self.message)


class PinterestSyncService:
    """
    Pinterest sync service for extracting style DNA.
    
    Uses Option B: Smart Sampling
    - Marqo-FashionCLIP for embeddings
    - K-Means clustering to find style themes
    - GPT-4V for semantic analysis (~$0.20/user)
    
    Usage:
        sync_service = PinterestSyncService(db, fashionclip, openai_client)
        
        result = await sync_service.sync_user_pinterest(
            user_id="...",
            access_token="..."
        )
    """
    
    def __init__(
        self,
        db=None,  # ClosetDatabase instance
        fashionclip=None,  # AsyncFashionCLIP model for embeddings
        openai_client=None,  # OpenAI client for GPT-4V semantic analysis
        board_filter: BoardFilter = None
    ):
        """
        Initialize Pinterest sync service.
        
        Args:
            db: Database connection for storing results
            fashionclip: AsyncFashionCLIP model for generating embeddings
            openai_client: OpenAI client for GPT-4V (optional, skip semantic if None)
            board_filter: Board filter instance (uses default if None)
        """
        self.db = db
        self.fashionclip = fashionclip
        self.openai_client = openai_client
        self.board_filter = board_filter or BoardFilter()
        
        # Style extractor for Option B pipeline
        self.style_extractor = None
        if fashionclip:
            self.style_extractor = StyleProfileExtractor(
                fashionclip=fashionclip,
                openai_client=openai_client,
                default_clusters=DEFAULT_CLUSTERS
            )
    
    async def sync_user_pinterest(
        self,
        user_id: str,
        access_token: str,
        selected_board_ids: List[str] = None,
        force_resync: bool = False,
        skip_semantic: bool = False
    ) -> Dict[str, Any]:
        """
        Full Pinterest sync for a user using Option B pipeline.
        
        Pipeline:
        1. Fetch boards and pins from Pinterest
        2. Download pin images
        3. Generate Marqo-FashionCLIP embeddings
        4. Cluster into style themes
        5. GPT-4V semantic analysis on representatives
        6. Store style DNA (embedding + preferences)
        
        Args:
            user_id: Mira user ID
            access_token: Pinterest OAuth access token
            selected_board_ids: Optional list of specific board IDs to sync
            force_resync: If True, re-process already synced pins
            skip_semantic: If True, skip GPT-4V analysis (just embeddings)
            
        Returns:
            Sync result dict with stats and any errors
        """
        result = {
            "success": False,
            "user_id": user_id,
            "started_at": datetime.utcnow().isoformat(),
            "boards_found": 0,
            "boards_processed": 0,
            "pins_found": 0,
            "pins_downloaded": 0,
            "style_dna_updated": False,
            "style_preferences": {},
            "clusters": 0,
            "errors": []
        }
        
        try:
            async with PinterestClient(access_token) as client:
                # Step 1: Get user info
                logger.info(f"Starting Pinterest sync (Option B) for user {user_id}")
                user_info = await client.get_user_account()
                result["pinterest_username"] = user_info.get("username")
                
                # Step 2: Fetch boards
                boards = await client.get_boards()
                result["boards_found"] = len(boards)
                
                # Step 3: Select boards
                if selected_board_ids:
                    fashion_boards = [b for b in boards if b.get("id") in selected_board_ids]
                else:
                    # Include all boards, let image analysis filter
                    fashion_boards = self.board_filter.filter_fashion_boards(
                        boards, min_confidence=0.0, include_ambiguous=True
                    )
                
                fashion_boards = fashion_boards[:MAX_BOARDS]
                logger.info(f"Processing {len(fashion_boards)} boards")
                
                # Step 4: Collect pin images from all boards
                pin_images = []  # List of (url, image_bytes)
                
                async with httpx.AsyncClient(timeout=15.0) as http_client:
                    for board in fashion_boards:
                        try:
                            pins = await client.get_board_pins_list(
                                board["id"], 
                                limit=MAX_PINS_PER_BOARD
                            )
                            result["pins_found"] += len(pins)
                            
                            for pin in pins:
                                if len(pin_images) >= MAX_TOTAL_PINS:
                                    break
                                
                                url = client.extract_image_url(pin)
                                if not url:
                                    continue
                                
                                try:
                                    resp = await http_client.get(url, follow_redirects=True)
                                    if resp.status_code == 200:
                                        pin_images.append((url, resp.content))
                                        result["pins_downloaded"] += 1
                                except Exception as e:
                                    logger.debug(f"Failed to download {url}: {e}")
                            
                            result["boards_processed"] += 1
                            
                            if len(pin_images) >= MAX_TOTAL_PINS:
                                logger.info(f"Reached max pins ({MAX_TOTAL_PINS})")
                                break
                                
                        except Exception as e:
                            error_msg = f"Error processing board {board.get('name')}: {e}"
                            logger.error(error_msg)
                            result["errors"].append(error_msg)
                
                logger.info(f"Downloaded {len(pin_images)} pin images")
                
                # Step 5: Extract style profile using Option B pipeline
                if pin_images and self.style_extractor:
                    profile = await self.style_extractor.extract_profile(
                        pin_images=pin_images,
                        num_clusters=DEFAULT_CLUSTERS,
                        skip_semantic=skip_semantic or (self.openai_client is None)
                    )
                    
                    result["clusters"] = profile.cluster_count
                    result["style_preferences"] = profile.style_preferences
                    
                    # Store style DNA
                    if self.db:
                        await self._store_style_dna(
                            user_id,
                            profile.style_dna_embedding,
                            source="pinterest",
                            pin_count=profile.pin_count,
                            preferences=profile.style_preferences
                        )
                    
                    result["style_dna_updated"] = True
                    result["embedding_count"] = profile.pin_count
                    result["confidence"] = profile.confidence
                
                result["success"] = True
                result["completed_at"] = datetime.utcnow().isoformat()
                
        except PinterestAPIError as e:
            result["errors"].append(f"Pinterest API error: {e.message}")
            logger.error(f"Pinterest API error during sync: {e}")
            
        except Exception as e:
            result["errors"].append(f"Sync error: {str(e)}")
            logger.exception(f"Unexpected error during Pinterest sync: {e}")
        
        logger.info(
            f"Pinterest sync completed for user {user_id}: "
            f"{result['pins_downloaded']} pins processed, "
            f"clusters={result.get('clusters', 0)}, "
            f"success={result['success']}"
        )
        
        return result
    
    async def _process_board(
        self,
        client: PinterestClient,
        user_id: str,
        board: Dict[str, Any],
        force_resync: bool
    ) -> Dict[str, Any]:
        """
        Process a single board: fetch pins and generate embeddings.
        
        Args:
            client: Pinterest API client
            user_id: Mira user ID
            board: Board dict from Pinterest API
            force_resync: Whether to re-process already synced pins
            
        Returns:
            Dict with pins_found, pins_processed, embeddings, pins_data
        """
        board_id = board.get("id")
        board_name = board.get("name")
        
        result = {
            "pins_found": 0,
            "pins_processed": 0,
            "embeddings": [],
            "pins_data": []
        }
        
        logger.debug(f"Processing board: {board_name} ({board_id})")
        
        # Fetch pins from board
        pins = await client.get_board_pins_list(board_id, limit=MAX_PINS_PER_BOARD)
        result["pins_found"] = len(pins)
        
        # Process pins in batches
        for i in range(0, len(pins), BATCH_SIZE):
            batch = pins[i:i + BATCH_SIZE]
            
            for pin in batch:
                try:
                    # Extract image URL
                    image_url = client.extract_image_url(pin, size="orig")
                    if not image_url:
                        continue
                    
                    # Check if already processed (skip if not force_resync)
                    pin_id = pin.get("id")
                    if not force_resync and self.db:
                        existing = await self._check_pin_processed(user_id, pin_id)
                        if existing:
                            # Use existing embedding
                            if existing.get("embedding"):
                                result["embeddings"].append(existing["embedding"])
                            continue
                    
                    # Generate FashionCLIP embedding
                    if self.fashionclip:
                        embedding = await self._get_image_embedding(image_url)
                        
                        if embedding is not None:
                            # Verify it's fashion content (optional)
                            is_fashion = await self._verify_fashion_content(embedding)
                            
                            if is_fashion:
                                result["embeddings"].append(embedding)
                                result["pins_data"].append({
                                    "pin_id": pin_id,
                                    "board_id": board_id,
                                    "image_url": image_url,
                                    "embedding": embedding,
                                    "metadata": client.extract_pin_metadata(pin)
                                })
                                result["pins_processed"] += 1
                    else:
                        # No FashionCLIP available, just store pin data
                        result["pins_data"].append({
                            "pin_id": pin_id,
                            "board_id": board_id,
                            "image_url": image_url,
                            "embedding": None,
                            "metadata": client.extract_pin_metadata(pin)
                        })
                        result["pins_processed"] += 1
                        
                except Exception as e:
                    logger.warning(f"Error processing pin {pin.get('id')}: {e}")
                    continue
        
        logger.debug(
            f"Board {board_name}: {result['pins_processed']}/{result['pins_found']} pins processed"
        )
        
        return result
    
    async def _get_image_embedding(self, image_url: str) -> Optional[np.ndarray]:
        """
        Get FashionCLIP embedding for an image URL.
        
        Args:
            image_url: URL of the image
            
        Returns:
            512-dim numpy array or None if failed
        """
        if not self.fashionclip:
            return None
        
        try:
            # Download image
            import httpx
            async with httpx.AsyncClient() as client:
                response = await client.get(image_url, timeout=15.0)
                if response.status_code != 200:
                    return None
                image_bytes = response.content
            
            # Generate embedding using FashionCLIP
            # Note: The actual implementation depends on your FashionCLIP wrapper
            embedding = await self.fashionclip.get_image_embedding(image_bytes)
            
            return embedding
            
        except Exception as e:
            logger.warning(f"Failed to get embedding for {image_url}: {e}")
            return None
    
    async def _verify_fashion_content(
        self,
        embedding: np.ndarray,
        threshold: float = 0.3
    ) -> bool:
        """
        Verify that an embedding represents fashion content.
        
        Uses FashionCLIP text similarity to check if image
        is clothing-related.
        
        Args:
            embedding: Image embedding
            threshold: Minimum similarity threshold
            
        Returns:
            True if content appears to be fashion-related
        """
        if not self.fashionclip:
            return True  # Assume fashion if we can't verify
        
        try:
            # Compare against fashion-related text queries
            fashion_queries = [
                "clothing outfit",
                "fashion clothes",
                "dress shirt pants",
            ]
            
            max_similarity = 0.0
            for query in fashion_queries:
                similarity = await self.fashionclip.text_image_similarity(
                    query, embedding
                )
                max_similarity = max(max_similarity, similarity)
            
            return max_similarity >= threshold
            
        except Exception as e:
            logger.warning(f"Fashion verification failed: {e}")
            return True  # Include by default
    
    async def _aggregate_style_dna(
        self,
        embeddings: List[np.ndarray]
    ) -> np.ndarray:
        """
        Aggregate multiple embeddings into single style DNA.
        
        Uses mean aggregation with normalization.
        
        Args:
            embeddings: List of 512-dim embeddings
            
        Returns:
            Single 512-dim style DNA embedding
        """
        if not embeddings:
            return None
        
        # Stack embeddings
        stacked = np.stack(embeddings, axis=0)
        
        # Mean aggregation
        mean_embedding = np.mean(stacked, axis=0)
        
        # L2 normalize
        norm = np.linalg.norm(mean_embedding)
        if norm > 0:
            mean_embedding = mean_embedding / norm
        
        return mean_embedding
    
    async def _store_style_dna(
        self,
        user_id: str,
        embedding: np.ndarray,
        source: str,
        pin_count: int,
        preferences: Dict[str, Any] = None
    ):
        """
        Store style DNA using StyleDNAModel.
        
        If user has existing style DNA from closet, this will merge it.
        Otherwise, it creates new Pinterest-sourced style DNA.
        """
        if not self.db:
            logger.warning(f"No database - would store style DNA for user {user_id}")
            if preferences:
                logger.info(f"Style preferences: {preferences.get('overall_style', 'unknown')}")
            return
        
        try:
            style_dna_model = StyleDNAModel(db=self.db)
            
            # Check if user has existing style DNA
            existing = style_dna_model.get_style_dna(user_id)
            
            if existing and existing.get('source') in ['closet', 'merged']:
                # Merge with existing closet data
                new_preferences = {
                    'style_preferences': preferences or {},
                    'color_preferences': {},  # TODO: Extract from pins if needed
                    'cluster_count': None  # Can add cluster count if available
                }
                
                result = style_dna_model.merge_style_dna(
                    user_id=user_id,
                    new_embedding=embedding.tolist(),
                    new_preferences=new_preferences,
                    new_item_count=pin_count,
                    source='pinterest'
                )
                
                logger.info(
                    f"Merged style DNA for user {user_id}: "
                    f"pins={pin_count}, total_items={result['itemCount']}, "
                    f"style={preferences.get('overall_style', 'N/A') if preferences else 'N/A'}"
                )
            else:
                # Create or replace Pinterest style DNA
                result = style_dna_model.update_style_dna(
                    user_id=user_id,
                    embedding=embedding.tolist(),
                    style_preferences=preferences or {},
                    color_preferences={},
                    source='pinterest',
                    item_count=pin_count,
                    confidence=min(1.0, pin_count / 50.0)
                )
                
                logger.info(
                    f"Stored style DNA for user {user_id}: source=pinterest, "
                    f"pins={pin_count}, style={preferences.get('overall_style', 'N/A') if preferences else 'N/A'}"
                )
            
            # Auto-initialize style dials from Pinterest data (Step 5)
            if preferences:
                try:
                    logger.info(f"Auto-initializing style dials for user {user_id}")
                    dials = DialInitializer.initialize_from_pinterest(preferences)
                    
                    user_model = UserModel(db=self.db)
                    user_model.update_style_dials(
                        user_id=user_id,
                        dials=dials,
                        source='pinterest'
                    )
                    
                    logger.info(f"Style dials initialized: {dials}")
                except Exception as dial_error:
                    logger.error(f"Failed to initialize style dials: {dial_error}")
                    # Don't fail the entire sync if dial initialization fails
                
        except Exception as e:
            logger.error(f"Failed to store style DNA: {e}")
            import traceback
            traceback.print_exc()
    
    async def _store_sync_records(
        self,
        user_id: str,
        boards: List[Dict],
        pins_data: List[Dict]
    ):
        """Store board and pin records in database"""
        if not self.db:
            logger.warning(f"No database - would store {len(boards)} boards, {len(pins_data)} pins")
            return
        
        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                
                # Store boards
                for board in boards:
                    cursor.execute("""
                        INSERT INTO pinterest_boards 
                            (user_id, board_id, board_name, is_fashion, fashion_confidence, pin_count)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        ON CONFLICT (user_id, board_id) DO UPDATE SET
                            board_name = EXCLUDED.board_name,
                            is_fashion = EXCLUDED.is_fashion,
                            fashion_confidence = EXCLUDED.fashion_confidence,
                            pin_count = EXCLUDED.pin_count,
                            last_synced_at = CURRENT_TIMESTAMP
                    """, (
                        user_id,
                        board["id"],
                        board.get("name", ""),
                        board.get("is_fashion", True),
                        board.get("fashion_confidence", 0.5),
                        board.get("pin_count", 0)
                    ))
                
                # Store pins
                for pin in pins_data:
                    embedding_list = pin["embedding"].tolist() if pin.get("embedding") is not None else None
                    cursor.execute("""
                        INSERT INTO pinterest_processed_pins 
                            (user_id, pin_id, board_id, image_url, pin_title, pin_description, embedding, is_fashion)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (user_id, pin_id) DO UPDATE SET
                            embedding = EXCLUDED.embedding,
                            processed_at = CURRENT_TIMESTAMP
                    """, (
                        user_id,
                        pin["pin_id"],
                        pin.get("board_id"),
                        pin["image_url"],
                        pin.get("metadata", {}).get("title"),
                        pin.get("metadata", {}).get("description"),
                        embedding_list,
                        True
                    ))
                
                logger.info(f"Stored sync records: {len(boards)} boards, {len(pins_data)} pins")
        except Exception as e:
            logger.error(f"Failed to store sync records: {e}")
    
    async def _check_pin_processed(
        self,
        user_id: str,
        pin_id: str
    ) -> Optional[Dict]:
        """Check if pin was already processed and return existing data"""
        if not self.db:
            return None
        
        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT pin_id, embedding, is_fashion 
                    FROM pinterest_processed_pins 
                    WHERE user_id = %s AND pin_id = %s
                """, (user_id, pin_id))
                result = cursor.fetchone()
                
                if result:
                    return {
                        "pin_id": result["pin_id"],
                        "embedding": np.array(result["embedding"]) if result["embedding"] else None,
                        "is_fashion": result["is_fashion"]
                    }
                return None
        except Exception as e:
            logger.warning(f"Failed to check processed pin: {e}")
            return None
    
    async def get_sync_status(self, user_id: str) -> Dict[str, Any]:
        """
        Get Pinterest sync status from style DNA (no token storage).
        
        Args:
            user_id: Mira user ID
            
        Returns:
            Status dict with last_sync, item_count, confidence, etc.
        """
        if not self.db:
            return {
                "connected": False,
                "last_sync": None,
                "board_count": 0,
                "pin_count": 0,
                "style_dna_ready": False
            }
        
        try:
            style_dna_model = StyleDNAModel(db=self.db)
            style_dna = style_dna_model.get_style_dna(user_id)
            
            if not style_dna:
                return {
                    "connected": False,
                    "last_sync": None,
                    "board_count": 0,
                    "pin_count": 0,
                    "style_dna_ready": False
                }
            
            # Check if Pinterest data exists
            source = style_dna.get('source', '')
            has_pinterest = source in ['pinterest', 'merged']
            
            return {
                "connected": has_pinterest,
                "last_sync": style_dna.get('lastSyncedAt'),
                "board_count": 0,  # Not tracked anymore (simplified)
                "pin_count": style_dna.get('itemCount', 0) if has_pinterest else 0,
                "style_dna_ready": has_pinterest and style_dna.get('confidence', 0) >= 0.5,
                "source": source,
                "confidence": style_dna.get('confidence', 0.0)
            }
                
        except Exception as e:
            logger.error(f"Failed to get sync status: {e}")
            return {
                "connected": False,
                "last_sync": None,
                "board_count": 0,
                "pin_count": 0,
                "style_dna_ready": False,
                "error": str(e)
            }
    
    async def disconnect_pinterest(self, user_id: str) -> bool:
        """
        Remove Pinterest data from style DNA (no tokens stored).
        
        If source is 'pinterest', deletes the style DNA.
        If source is 'merged', resets to defaults (loses closet data too).
        
        Args:
            user_id: Mira user ID
            
        Returns:
            True if successful
        """
        if not self.db:
            logger.warning(f"No database - would disconnect Pinterest for user {user_id}")
            return True
        
        try:
            style_dna_model = StyleDNAModel(db=self.db)
            style_dna = style_dna_model.get_style_dna(user_id)
            
            if not style_dna:
                logger.info(f"No style DNA to remove for user {user_id}")
                return True
            
            source = style_dna.get('source', '')
            
            if source in ['pinterest', 'merged']:
                # Delete or reset style DNA
                success = style_dna_model.delete_style_dna(user_id)
                logger.info(f"Removed Pinterest data for user {user_id} (source was: {source})")
                return success
            else:
                # No Pinterest data
                logger.info(f"No Pinterest data to remove for user {user_id} (source: {source})")
                return True
                
        except Exception as e:
            logger.error(f"Failed to disconnect Pinterest: {e}")
            return False
    
    # Note: Token storage methods removed - using one-time OAuth flow
    # Tokens are used once during callback and discarded
    
    async def get_selected_boards(self, user_id: str) -> List[str]:
        """
        Get list of board IDs (not implemented - auto-selecting fashion boards).
        
        Returns empty list to trigger automatic fashion board selection.
        """
        # Not storing board selections anymore - auto-select during sync
        return []
    
    async def update_board_selection(
        self, 
        user_id: str, 
        board_ids: List[str]
    ) -> bool:
        """
        Update board selection (not implemented - auto-selecting fashion boards).
        
        Returns True to indicate success, but doesn't store anything.
        """
        # Not storing board selections anymore - auto-select during sync
        logger.info(f"Board selection update requested for user {user_id} (auto-select enabled)")
        return True
