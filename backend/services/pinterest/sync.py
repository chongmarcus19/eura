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

import logging

# Import StyleDNAModel and UserModel for database operations
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from .board_filter import BoardFilter
from .client import PinterestAPIError, PinterestClient
from .profile_computer import compute_taste_profile
from .signal_extractor import (
    compress_thumbnail,
    download_images_parallel,
    extract_signal_attributes,
)
from .style_extractor import StyleProfileExtractor

backend_path = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_path))
from api.models import (
    SIGNAL_CAP_PER_USER,
    PinterestBoardScanModel,
    PinterestConnectionModel,
    StyleDNAModel,
    StyleSignalModel,
    UserModel,
)
from services.styling_profile.dial_initializer import DialInitializer

logger = logging.getLogger(__name__)

# Configuration
MAX_PINS_PER_BOARD = 50  # Limit pins per board
MAX_BOARDS = 10  # Maximum boards to process
MAX_TOTAL_PINS = 100  # Total pins to process for style extraction
DEFAULT_CLUSTERS = 6  # Number of style clusters for Option B

# Onboarding scan configuration
ONBOARD_MAX_PINS_PER_BOARD = 50
ONBOARD_MAX_BOARDS = 5
ONBOARD_MAX_TOTAL_PINS = 200
ONBOARD_DOWNLOAD_CONCURRENCY = 10
ONBOARD_DOWNLOAD_TIMEOUT = 5.0  # seconds per image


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
        board_filter: BoardFilter = None,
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
                fashionclip=fashionclip, openai_client=openai_client, default_clusters=DEFAULT_CLUSTERS
            )

    async def sync_user_pinterest(
        self,
        user_id: str,
        access_token: str,
        selected_board_ids: list[str] = None,
        force_resync: bool = False,
        skip_semantic: bool = False,
    ) -> dict[str, Any]:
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
            "started_at": datetime.now(timezone.utc).isoformat(),
            "boards_found": 0,
            "boards_processed": 0,
            "pins_found": 0,
            "pins_downloaded": 0,
            "style_dna_updated": False,
            "style_preferences": {},
            "clusters": 0,
            "errors": [],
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
                            pins = await client.get_board_pins_list(board["id"], limit=MAX_PINS_PER_BOARD)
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
                        skip_semantic=skip_semantic or (self.openai_client is None),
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
                            preferences=profile.style_preferences,
                        )

                        # Recompute style_fit edges now that the style DNA embedding
                        # has changed.  Non-blocking: failures must not abort the sync.
                        if profile.style_dna_embedding:
                            try:
                                from services.compatibility import recompute_style_fit

                                recompute_style_fit(
                                    user_id=user_id,
                                    style_dna_embedding=profile.style_dna_embedding,
                                    db=self.db,
                                )
                                logger.info(f"[Pinterest Sync] style_fit edges recomputed for user {user_id[:8]}")
                            except Exception as _sf_err:
                                logger.warning(f"[Pinterest Sync] recompute_style_fit failed (non-blocking): {_sf_err}")

                    result["style_dna_updated"] = True
                    result["embedding_count"] = profile.pin_count
                    result["confidence"] = profile.confidence

                result["success"] = True
                result["completed_at"] = datetime.now(timezone.utc).isoformat()

        except PinterestAPIError as e:
            result["errors"].append(f"Pinterest API error: {e.message}")
            logger.error(f"Pinterest API error during sync: {e}")

        except Exception as e:
            result["errors"].append(f"Sync error: {e!s}")
            logger.exception(f"Unexpected error during Pinterest sync: {e}")

        logger.info(
            f"Pinterest sync completed for user {user_id}: "
            f"{result['pins_downloaded']} pins processed, "
            f"clusters={result.get('clusters', 0)}, "
            f"success={result['success']}"
        )

        return result

    async def _process_board(
        self, client: PinterestClient, user_id: str, board: dict[str, Any], force_resync: bool
    ) -> dict[str, Any]:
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

        result = {"pins_found": 0, "pins_processed": 0, "embeddings": [], "pins_data": []}

        logger.debug(f"Processing board: {board_name} ({board_id})")

        # Fetch pins from board
        pins = await client.get_board_pins_list(board_id, limit=MAX_PINS_PER_BOARD)
        result["pins_found"] = len(pins)

        # Process pins in batches
        for i in range(0, len(pins), BATCH_SIZE):
            batch = pins[i : i + BATCH_SIZE]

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
                                result["pins_data"].append(
                                    {
                                        "pin_id": pin_id,
                                        "board_id": board_id,
                                        "image_url": image_url,
                                        "embedding": embedding,
                                        "metadata": client.extract_pin_metadata(pin),
                                    }
                                )
                                result["pins_processed"] += 1
                    else:
                        # No FashionCLIP available, just store pin data
                        result["pins_data"].append(
                            {
                                "pin_id": pin_id,
                                "board_id": board_id,
                                "image_url": image_url,
                                "embedding": None,
                                "metadata": client.extract_pin_metadata(pin),
                            }
                        )
                        result["pins_processed"] += 1

                except Exception as e:
                    logger.warning(f"Error processing pin {pin.get('id')}: {e}")
                    continue

        logger.debug(f"Board {board_name}: {result['pins_processed']}/{result['pins_found']} pins processed")

        return result

    async def _get_image_embedding(self, image_url: str) -> np.ndarray | None:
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

    async def _verify_fashion_content(self, embedding: np.ndarray, threshold: float = 0.3) -> bool:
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
                similarity = await self.fashionclip.text_image_similarity(query, embedding)
                max_similarity = max(max_similarity, similarity)

            return max_similarity >= threshold

        except Exception as e:
            logger.warning(f"Fashion verification failed: {e}")
            return True  # Include by default

    async def _aggregate_style_dna(self, embeddings: list[np.ndarray]) -> np.ndarray:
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
        self, user_id: str, embedding: np.ndarray, source: str, pin_count: int, preferences: dict[str, Any] = None
    ):
        """
        Store style DNA using StyleDNAModel.

        Persistence is split into a NON-DESTRUCTIVE taste-term merge and a
        separate embedding/metadata write (PR B, BUG 1 + BUG 2):

        1. Taste terms — Pinterest preferences are translated into the COACHING
           vocabulary (`services.pinterest.vocabulary`) and DEEP-MERGED into
           user_style_dna via `upsert_taste_extraction`, exactly the way the
           coaching extractor merges. This is what stops a `POST /pinterest/sync`
           from wiping the coaching-learned style/color/dislikes terms the mart
           feed reads. The original Pinterest keys are ALSO preserved (dual-write
           via `update_style_preferences`) so the coaching prompt's Pinterest
           block keeps rendering untouched.
        2. Embedding + source/item_count/confidence bookkeeping — written LAST so
           its metadata wins, with style/color preferences OMITTED so it never
           clobbers the JSONB taste terms merged in step 1. The weighted-embedding
           merge is preserved for existing closet/merged users.
        """
        if not self.db:
            logger.warning(f"No database - would store style DNA for user {user_id}")
            if preferences:
                logger.info(f"Style preferences: {preferences.get('overall_style', 'unknown')}")
            return

        try:
            style_dna_model = StyleDNAModel(db=self.db)

            # Check if user has existing style DNA (drives the embedding path below)
            existing = style_dna_model.get_style_dna(user_id)
            embedding_list = embedding.tolist() if embedding is not None else None

            # ── 1. Non-destructive taste-term merge (BUG 1 + BUG 2) ──────────
            if preferences:
                from services.pinterest.vocabulary import normalize_pinterest_preferences

                normalized = normalize_pinterest_preferences(preferences)

                # Coaching-vocabulary terms: deep-merged (APPEND to lists, merge
                # dicts) under FOR UPDATE — silhouette/pattern/formality_range +
                # color_preferences.gravitates_toward + dislikes_constraints.attributes.
                if normalized.taste_extraction:
                    self.db.upsert_taste_extraction(user_id, normalized.taste_extraction)

                # Original Pinterest keys (overall_style, color_palette,
                # style_keywords, preferred_fits, aesthetic_references, …):
                # shallow `||` merge so the coaching prompt stays fed.
                if normalized.style_passthrough:
                    self.db.update_style_preferences(user_id, normalized.style_passthrough)

            # ── 1b. Seed taste_identity from onboarding (eura-board #42->#43) ──
            # Deterministic (no LLM): Pinterest overall_style + the quiz's
            # preferredStyles (now living in style_preferences.aesthetic_references
            # after HALF 1) -> a 0.50-confidence anchor. Without this a
            # Pinterest-onboarded, not-yet-coached user is taste-blank at the look
            # picker / brand gate / coaching anchor. The confidence-monotonic
            # upsert means a real coaching identity (0.65+) is never downgraded.
            try:
                from services.onboarding.quiz_taste import synthesize_onboarding_anchor

                overall_style = preferences.get("overall_style") if preferences else None
                current_style = (self.db.get_user_style_preferences(user_id) or {}).get("style_preferences") or {}
                seed = synthesize_onboarding_anchor(
                    overall_style=overall_style,
                    preferred_styles=current_style.get("aesthetic_references"),
                )
                if seed:
                    self.db.upsert_taste_identity(user_id, seed)
            except Exception as e:
                logger.warning(f"Onboarding taste-identity seed failed (non-fatal): {e}")

            # ── 2. Embedding + source/count bookkeeping (JSONB untouched) ────
            if existing and existing.get("embedding") and existing.get("source") in ["closet", "merged"]:
                # Preserve the weighted-embedding merge for closet/merged users.
                # Empty preference dicts => merge_style_dna writes the existing
                # JSONB back unchanged (the real term-merge already happened above).
                result = style_dna_model.merge_style_dna(
                    user_id=user_id,
                    new_embedding=embedding_list,
                    new_preferences={"style_preferences": {}, "color_preferences": {}, "cluster_count": None},
                    new_item_count=pin_count,
                    source="pinterest",
                )
                logger.info(
                    f"Merged style DNA (weighted embedding) for user {user_id}: "
                    f"pins={pin_count}, total_items={result['itemCount']}"
                )
            else:
                # Fresh row or pinterest/manual re-sync: write embedding + metadata
                # only. style_preferences/color_preferences are omitted (None) so
                # the coaching + Pinterest terms merged in step 1 survive intact.
                result = style_dna_model.update_style_dna(
                    user_id=user_id,
                    embedding=embedding_list,
                    source=source,
                    item_count=pin_count,
                    confidence=min(1.0, pin_count / 50.0),
                )
                logger.info(
                    f"Stored style DNA for user {user_id}: source={source}, "
                    f"pins={pin_count}, style={preferences.get('overall_style', 'N/A') if preferences else 'N/A'}"
                )

            # Auto-initialize style dials from Pinterest data (Step 5)
            if preferences:
                try:
                    logger.info(f"Auto-initializing style dials for user {user_id}")
                    dials = DialInitializer.initialize_from_pinterest(preferences)

                    user_model = UserModel(db=self.db)
                    user_model.update_style_dials(user_id=user_id, dials=dials, source="pinterest")

                    logger.info(f"Style dials initialized: {dials}")
                except Exception as dial_error:
                    logger.error(f"Failed to initialize style dials: {dial_error}")
                    # Don't fail the entire sync if dial initialization fails

        except Exception as e:
            logger.error(f"Failed to store style DNA: {e}")
            import traceback

            traceback.print_exc()

    async def _store_sync_records(self, user_id: str, boards: list[dict], pins_data: list[dict]):
        """Store board and pin records in database"""
        if not self.db:
            logger.warning(f"No database - would store {len(boards)} boards, {len(pins_data)} pins")
            return

        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()

                # Store boards
                for board in boards:
                    cursor.execute(
                        """
                        INSERT INTO pinterest_boards 
                            (user_id, board_id, board_name, is_fashion, fashion_confidence, pin_count)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        ON CONFLICT (user_id, board_id) DO UPDATE SET
                            board_name = EXCLUDED.board_name,
                            is_fashion = EXCLUDED.is_fashion,
                            fashion_confidence = EXCLUDED.fashion_confidence,
                            pin_count = EXCLUDED.pin_count,
                            last_synced_at = CURRENT_TIMESTAMP
                    """,
                        (
                            user_id,
                            board["id"],
                            board.get("name", ""),
                            board.get("is_fashion", True),
                            board.get("fashion_confidence", 0.5),
                            board.get("pin_count", 0),
                        ),
                    )

                # Store pins
                for pin in pins_data:
                    embedding_list = pin["embedding"].tolist() if pin.get("embedding") is not None else None
                    cursor.execute(
                        """
                        INSERT INTO pinterest_processed_pins 
                            (user_id, pin_id, board_id, image_url, pin_title, pin_description, embedding, is_fashion)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (user_id, pin_id) DO UPDATE SET
                            embedding = EXCLUDED.embedding,
                            processed_at = CURRENT_TIMESTAMP
                    """,
                        (
                            user_id,
                            pin["pin_id"],
                            pin.get("board_id"),
                            pin["image_url"],
                            pin.get("metadata", {}).get("title"),
                            pin.get("metadata", {}).get("description"),
                            embedding_list,
                            True,
                        ),
                    )

                logger.info(f"Stored sync records: {len(boards)} boards, {len(pins_data)} pins")
        except Exception as e:
            logger.error(f"Failed to store sync records: {e}")

    async def _check_pin_processed(self, user_id: str, pin_id: str) -> dict | None:
        """Check if pin was already processed and return existing data"""
        if not self.db:
            return None

        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT pin_id, embedding, is_fashion 
                    FROM pinterest_processed_pins 
                    WHERE user_id = %s AND pin_id = %s
                """,
                    (user_id, pin_id),
                )
                result = cursor.fetchone()

                if result:
                    return {
                        "pin_id": result["pin_id"],
                        "embedding": np.array(result["embedding"]) if result["embedding"] else None,
                        "is_fashion": result["is_fashion"],
                    }
                return None
        except Exception as e:
            logger.warning(f"Failed to check processed pin: {e}")
            return None

    async def get_sync_status(self, user_id: str) -> dict[str, Any]:
        """
        Get Pinterest sync status from style DNA (no token storage).

        Args:
            user_id: Mira user ID

        Returns:
            Status dict with last_sync, item_count, confidence, etc.
        """
        if not self.db:
            return {"connected": False, "last_sync": None, "board_count": 0, "pin_count": 0, "style_dna_ready": False}

        try:
            style_dna_model = StyleDNAModel(db=self.db)
            style_dna = style_dna_model.get_style_dna(user_id)

            if not style_dna:
                return {
                    "connected": False,
                    "last_sync": None,
                    "board_count": 0,
                    "pin_count": 0,
                    "style_dna_ready": False,
                }

            # Check if Pinterest data exists
            source = style_dna.get("source", "")
            has_pinterest = source in ["pinterest", "merged"]

            return {
                "connected": has_pinterest,
                "last_sync": style_dna.get("lastSyncedAt"),
                "board_count": 0,  # Not tracked anymore (simplified)
                "pin_count": style_dna.get("itemCount", 0) if has_pinterest else 0,
                "style_dna_ready": has_pinterest and style_dna.get("confidence", 0) >= 0.5,
                "source": source,
                "confidence": style_dna.get("confidence", 0.0),
            }

        except Exception as e:
            logger.error(f"Failed to get sync status: {e}")
            return {
                "connected": False,
                "last_sync": None,
                "board_count": 0,
                "pin_count": 0,
                "style_dna_ready": False,
                "error": str(e),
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

            source = style_dna.get("source", "")

            if source in ["pinterest", "merged"]:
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

    async def get_selected_boards(self, user_id: str) -> list[str]:
        """
        Get list of board IDs (not implemented - auto-selecting fashion boards).

        Returns empty list to trigger automatic fashion board selection.
        """
        # Not storing board selections anymore - auto-select during sync
        return []

    async def update_board_selection(self, user_id: str, board_ids: list[str]) -> bool:
        """
        Update board selection (not implemented - auto-selecting fashion boards).

        Returns True to indicate success, but doesn't store anything.
        """
        # Not storing board selections anymore - auto-select during sync
        logger.info(f"Board selection update requested for user {user_id} (auto-select enabled)")
        return True


# =============================================================================
# Onboarding Scan — Milestone 1 background task
# =============================================================================


async def onboarding_scan_background(
    user_id: str,
    access_token: str,
    board_ids: list[str],
    db=None,
):
    """
    Background task for Pinterest onboarding (called via FastAPI BackgroundTasks).

    Pipeline:
    1. Set onboarding_status = 'scanning'
    2. For each selected board: fetch pins (up to 50/board, 200 total)
    3. Record board scans in pinterest_board_scans
    4. Download all pin images in parallel (Semaphore-bounded)
    5. FashionCLIP pre-filter: skip non-fashion pins
    6. For each fashion pin (up to 50-signal cap):
       - GPT-4V extraction via signal_extractor
       - Thumbnail compression
       - Store as style_signal
    7. Compute taste profile
    8. Set onboarding_status = 'complete'
    On any fatal error: set onboarding_status = 'failed'

    Args:
        user_id: Mira user UUID
        access_token: Pinterest OAuth access token
        board_ids: Board IDs the user selected for scanning
        db: Optional ClosetDatabase instance
    """
    from services.storage.closet_db import ClosetDatabase

    if db is None:
        db = ClosetDatabase()

    conn_model = PinterestConnectionModel(db)
    board_scan_model = PinterestBoardScanModel(db)
    signal_model = StyleSignalModel(db)

    # Lazy-load OpenAI client (synchronous wrapper used via asyncio.to_thread)
    openai_client = None
    try:
        from services.llm import OpenAIClient

        openai_client = OpenAIClient()
    except Exception as e:
        logger.error(f"[ONBOARD] Could not create OpenAI client: {e}")

    # Lazy-load FashionCLIP for pre-filtering (optional — skip if unavailable).
    # Uses the process-wide async singleton: the first onboarding after a deploy
    # loads the model (~2-3s) inside this fire-and-forget task, then every later
    # task reuses the resident instance. Never blocks the voice path.
    fashionclip = None
    try:
        from services.computer_vision import get_async_fashionclip

        fashionclip = await get_async_fashionclip()
    except Exception:
        logger.info("[ONBOARD] FashionCLIP unavailable — skipping pre-filter")
        fashionclip = None

    try:
        # ── 1. Mark scanning ─────────────────────────────────────
        conn_model.update_onboarding_status(user_id, "scanning")
        logger.info(f"[ONBOARD] Starting scan for user {user_id[:8]}, boards={board_ids}")

        pinterest = PinterestClient(access_token)
        total_pins_collected = 0
        all_pin_data: list[dict[str, Any]] = []  # [{pin_id, image_url, board_id, board_name}, ...]

        # ── 2–3. Fetch pins per board ────────────────────────────
        for board_id in board_ids[:ONBOARD_MAX_BOARDS]:
            try:
                pins = await pinterest.get_board_pins_list(board_id, limit=ONBOARD_MAX_PINS_PER_BOARD)
            except PinterestAPIError as e:
                logger.warning(f"[ONBOARD] Failed to fetch pins for board {board_id}: {e}")
                board_scan_model.create_scan(
                    user_id=user_id,
                    board_id=board_id,
                    pins_scanned=0,
                    pins_failed=0,
                )
                continue

            board_name = None  # Will be overwritten if we get metadata
            pin_entries = []
            for pin in pins:
                if total_pins_collected >= ONBOARD_MAX_TOTAL_PINS:
                    break
                image_url = PinterestClient.extract_image_url(pin, size="1200x")
                if not image_url:
                    continue
                meta = PinterestClient.extract_pin_metadata(pin)
                if board_name is None:
                    board_name = meta.get("board_id", board_id)  # fallback
                pin_entries.append(
                    {
                        "pin_id": pin.get("id"),
                        "image_url": image_url,
                        "board_id": board_id,
                        "board_name": board_name,
                    }
                )
                total_pins_collected += 1

            all_pin_data.extend(pin_entries)

            # Record board scan (pins_scanned filled later after extraction)
            board_scan_model.create_scan(
                user_id=user_id,
                board_id=board_id,
                board_name=board_name,
                pins_scanned=len(pin_entries),
                pins_failed=0,
            )

            if total_pins_collected >= ONBOARD_MAX_TOTAL_PINS:
                break

        logger.info(f"[ONBOARD] Collected {len(all_pin_data)} pin URLs from {len(board_ids)} boards")

        if not all_pin_data:
            conn_model.update_onboarding_status(user_id, "complete", pins_scanned_count=0)
            logger.info("[ONBOARD] No pins found — marking complete with 0 signals")
            return

        # ── 4. Download images in parallel ───────────────────────
        urls = [p["image_url"] for p in all_pin_data]
        download_results = await download_images_parallel(
            urls,
            concurrency=ONBOARD_DOWNLOAD_CONCURRENCY,
            timeout=ONBOARD_DOWNLOAD_TIMEOUT,
        )

        # Pair downloads with pin metadata
        downloaded_pins: list[tuple[dict, bytes]] = []
        download_failures = 0
        for pin_info, (_, image_bytes) in zip(all_pin_data, download_results):
            if image_bytes is not None:
                downloaded_pins.append((pin_info, image_bytes))
            else:
                download_failures += 1

        logger.info(f"[ONBOARD] Downloaded {len(downloaded_pins)} images ({download_failures} failed)")

        # ── 5. FashionCLIP pre-filter ────────────────────────────
        fashion_pins: list[tuple[dict, bytes]] = []
        if fashionclip:
            for pin_info, image_bytes in downloaded_pins:
                try:
                    embedding = await fashionclip.get_image_embedding(image_bytes)
                    if embedding is not None:
                        is_fashion = await _check_fashion(fashionclip, embedding)
                        if is_fashion:
                            fashion_pins.append((pin_info, image_bytes))
                        else:
                            logger.debug(f"[ONBOARD] Filtered non-fashion pin {pin_info['pin_id']}")
                    else:
                        # Can't embed → include it (err on the side of inclusion)
                        fashion_pins.append((pin_info, image_bytes))
                except Exception:
                    fashion_pins.append((pin_info, image_bytes))
            logger.info(f"[ONBOARD] FashionCLIP filter: {len(fashion_pins)}/{len(downloaded_pins)} passed")
        else:
            fashion_pins = downloaded_pins

        # ── 6. GPT-4V extraction + thumbnail + store ─────────────
        signals_created = 0
        extraction_failures = 0

        for pin_info, image_bytes in fashion_pins:
            # Stop at signal cap
            current_count = signal_model.count_signals_for_user(user_id)
            if current_count >= SIGNAL_CAP_PER_USER:
                logger.info(f"[ONBOARD] Hit {SIGNAL_CAP_PER_USER}-signal cap, stopping extraction")
                break

            try:
                # Extract attributes via GPT-4V
                attributes = await extract_signal_attributes(image_bytes, openai_client)
                if attributes is None:
                    extraction_failures += 1
                    continue

                # Store source image URL for Mira board seeding (avoids N+1 get_pin calls)
                if pin_info.get("image_url"):
                    attributes["source_image_url"] = pin_info["image_url"]

                # Compress thumbnail
                try:
                    thumb = compress_thumbnail(image_bytes)
                except Exception:
                    thumb = None

                # Store signal
                result = signal_model.create_signal(
                    user_id=user_id,
                    source="pinterest",
                    attributes=attributes,
                    thumbnail=thumb,
                    pin_id=pin_info.get("pin_id"),
                )
                if result:
                    signals_created += 1

                # Update progress periodically
                if signals_created % 5 == 0:
                    conn_model.update_onboarding_status(
                        user_id,
                        "scanning",
                        pins_scanned_count=signals_created,
                    )

            except Exception as e:
                logger.warning(f"[ONBOARD] Extraction error for pin {pin_info.get('pin_id')}: {e}")
                extraction_failures += 1

        logger.info(f"[ONBOARD] Extraction done: {signals_created} signals created, {extraction_failures} failures")

        # ── 7. Compute taste profile (stored in memory, fetched on demand) ──
        try:
            profile = compute_taste_profile(user_id, db)
            logger.info(f"[ONBOARD] Taste profile computed: {profile.get('stats', {})}")
        except Exception as e:
            logger.warning(f"[ONBOARD] Profile computation failed (non-fatal): {e}")

        # ── 7b. Create private Eura Style board and seed top signals (non-fatal) ──
        try:
            await _create_and_seed_eura_board(user_id, access_token, db)
        except Exception as e:
            logger.warning(f"[ONBOARD] Eura board creation failed (non-fatal): {e}")

        # ── 8. Mark complete ─────────────────────────────────────
        conn_model.update_onboarding_status(
            user_id,
            "complete",
            pins_scanned_count=signals_created,
        )
        logger.info(f"[ONBOARD] Completed for user {user_id[:8]}: {signals_created} signals")

    except Exception as e:
        logger.error(f"[ONBOARD] Fatal error for user {user_id[:8]}: {e}")
        import traceback

        traceback.print_exc()
        try:
            conn_model.update_onboarding_status(user_id, "failed")
        except Exception:
            pass


async def _check_fashion(fashionclip, embedding) -> bool:
    """Check if an embedding represents fashion content using FashionCLIP text similarity."""
    fashion_queries = ["clothing outfit", "fashion clothes", "dress shirt pants shoes"]
    threshold = 0.12

    try:
        max_sim = 0.0
        for query in fashion_queries:
            sim = await fashionclip.text_image_similarity(query, embedding)
            max_sim = max(max_sim, sim)
        return max_sim >= threshold
    except Exception:
        return True  # Include on error


# =============================================================================
# Eura Style Board — creation + seeding (Milestone 2)
# =============================================================================

EURA_BOARD_NAME = "Eura Style"
EURA_BOARD_SEED_COUNT = 12  # Top N signals to pin


async def _create_and_seed_eura_board(
    user_id: str,
    access_token: str,
    db=None,
) -> str | None:
    """
    Create a private Eura Style board and seed it with top signals.

    1. Create private board via Pinterest API
    2. Store board ID in pinterest_connections (mira_board_id column)
    3. Get user's Pinterest signals, take top 12 with source_image_url
    4. For each: create_pin using stored source_image_url
       - On stale URL failure: fetch fresh URL via get_pin(), retry once

    Returns the board_id or None on failure.
    Non-fatal — onboarding succeeds even if board creation fails.
    """
    from services.storage.closet_db import ClosetDatabase

    if db is None:
        db = ClosetDatabase()

    conn_model = PinterestConnectionModel(db)
    signal_model = StyleSignalModel(db)

    # Check if board already exists
    connection = conn_model.get_connection(user_id)
    if connection and connection.get("mira_board_id"):
        logger.info(f"[EURA_BOARD] Board already exists for user {user_id[:8]}")
        return connection["mira_board_id"]

    client = PinterestClient(access_token)

    # 1. Check if an "Eura Style" board already exists on Pinterest
    #    (handles reconnect / account switch where DB lost the board ID)
    board_id = None
    try:
        existing_boards = await client.get_boards()
        for b in existing_boards:
            if b.get("name") == EURA_BOARD_NAME:
                board_id = b.get("id")
                logger.info(f"[EURA_BOARD] Found existing board {board_id} on Pinterest for user {user_id[:8]}")
                break
    except Exception as e:
        logger.warning(f"[EURA_BOARD] Failed to list boards, will attempt create: {e}")

    # 2. Create board if none found
    if not board_id:
        try:
            board = await client.create_board(
                name=EURA_BOARD_NAME,
                description="Your curated style references, powered by Eura.",
                privacy="PROTECTED",
            )
            board_id = board.get("id")
            if not board_id:
                logger.error("[EURA_BOARD] create_board returned no ID")
                return None
        except PinterestAPIError as e:
            logger.error(f"[EURA_BOARD] Failed to create board: {e}")
            reason = "insufficient_scopes" if getattr(e, "status_code", 0) == 403 else "api_error"
            conn_model.update_onboarding_status(user_id, "failed", failure_reason=reason)
            return None

    # 3. Store board ID
    conn_model.update_mira_board(user_id, board_id)
    logger.info(f"[EURA_BOARD] Using board {board_id} for user {user_id[:8]}")

    # 4. Get signals with source_image_url, take top N
    signals = signal_model.get_signals_by_source(user_id, "pinterest")
    seedable = [s for s in signals if s.get("attributes", {}).get("source_image_url")][:EURA_BOARD_SEED_COUNT]

    if not seedable:
        logger.info("[EURA_BOARD] No signals with source_image_url to seed")
        return board_id

    # 5. Create pins and update signal pin_ids to match board pins
    #    (Critical: without this, manual sync would see all original signals
    #     as "removed" because their pin_ids don't match the Eura board pins)
    pins_created = 0
    for signal in seedable:
        attrs = signal.get("attributes", {})
        image_url = attrs.get("source_image_url", "")
        title = (attrs.get("aesthetic_notes", "") or "")[:100]
        signal_id = signal.get("signal_id")

        new_pin = None
        try:
            new_pin = await client.create_pin(
                board_id=board_id,
                title=title,
                image_url=image_url,
            )
            pins_created += 1
        except PinterestAPIError:
            # Stale URL fallback: fetch fresh URL via get_pin()
            old_pin_id = signal.get("pin_id")
            if old_pin_id:
                try:
                    pin_data = await client.get_pin(old_pin_id)
                    fresh_url = PinterestClient.extract_image_url(pin_data)
                    if fresh_url:
                        new_pin = await client.create_pin(
                            board_id=board_id,
                            title=title,
                            image_url=fresh_url,
                        )
                        pins_created += 1
                except Exception as retry_err:
                    logger.debug(f"[EURA_BOARD] Retry also failed for pin {old_pin_id}: {retry_err}")
        except Exception as e:
            logger.debug(f"[EURA_BOARD] Pin creation failed: {e}")

        # Update signal's pin_id to the new Eura board pin so sync diff works
        if new_pin and signal_id:
            new_pin_id = new_pin.get("id")
            if new_pin_id:
                signal_model.update_pin_id(user_id, signal_id, new_pin_id)

    logger.info(f"[EURA_BOARD] Seeded {pins_created}/{len(seedable)} pins for user {user_id[:8]}")
    return board_id


# =============================================================================
# Manual Sync — diff-based (Milestone 2)
# =============================================================================


async def manual_sync_background(
    user_id: str,
    access_token: str,
    db=None,
):
    """
    Background task for manual "Sync Now" — diffs Mira board pins against stored signals.

    Pipeline:
    1. Set status = 'scanning', clear last_sync_error
    2. Get mira_board_id (create if missing)
    3. Fetch all pin IDs from Mira board
    4. Fetch all stored signal pin_ids (source='pinterest')
    5. Diff: new pins (board - stored), removed pins (stored - board)
    6. For new pins: download, FashionCLIP filter, GPT-4V extract, store signal
    7. For removed pins: delete corresponding style_signals
    8. Recompute taste profile
    9. Set status = 'complete'
    On error: set status = 'failed' with failure_reason
    """
    from services.storage.closet_db import ClosetDatabase

    if db is None:
        db = ClosetDatabase()

    conn_model = PinterestConnectionModel(db)
    signal_model = StyleSignalModel(db)

    # Lazy-load OpenAI client
    openai_client = None
    try:
        from services.llm import OpenAIClient

        openai_client = OpenAIClient()
    except Exception as e:
        logger.error(f"[SYNC] Could not create OpenAI client: {e}")

    # Lazy-load FashionCLIP — process-wide async singleton, shared with the
    # onboarding scan (loads once per process, then reused).
    fashionclip = None
    try:
        from services.computer_vision import get_async_fashionclip

        fashionclip = await get_async_fashionclip()
    except Exception:
        logger.info("[SYNC] FashionCLIP unavailable — skipping pre-filter")

    try:
        # ── 1. Mark scanning ─────────────────────────────────────
        conn_model.update_onboarding_status(user_id, "scanning")
        logger.info(f"[SYNC] Starting manual sync for user {user_id[:8]}")

        client = PinterestClient(access_token)

        # ── 2. Get or create Eura board ──────────────────────────
        connection = conn_model.get_connection(user_id)
        mira_board_id = connection.get("mira_board_id") if connection else None

        if not mira_board_id:
            logger.info("[SYNC] No Eura board found, creating one...")
            mira_board_id = await _create_and_seed_eura_board(user_id, access_token, db)
            if not mira_board_id:
                conn_model.update_onboarding_status(user_id, "failed", failure_reason="api_error")
                return

        # ── 3. Fetch board pins ──────────────────────────────────
        try:
            board_pins = await client.get_board_pins_list(mira_board_id)
        except PinterestAPIError as e:
            if e.status_code == 404:
                # Board was deleted on Pinterest — clear and re-create
                logger.warning("[SYNC] Eura board deleted on Pinterest, re-creating...")
                conn_model.update_mira_board(user_id, None)
                mira_board_id = await _create_and_seed_eura_board(user_id, access_token, db)
                conn_model.update_onboarding_status(user_id, "complete")
                return
            elif e.status_code == 403:
                conn_model.update_onboarding_status(user_id, "failed", failure_reason="insufficient_scopes")
                return
            else:
                raise

        board_pin_ids = {pin.get("id") for pin in board_pins if pin.get("id")}
        # Build lookup: pin_id → pin data (for downloading new pins)
        board_pin_map = {pin.get("id"): pin for pin in board_pins if pin.get("id")}

        # ── 4. Fetch stored signal pin_ids ───────────────────────
        stored_signals = signal_model.get_signals_by_source(user_id, "pinterest")
        stored_pin_ids = {s["pin_id"] for s in stored_signals if s.get("pin_id")}

        # ── 5. Diff ──────────────────────────────────────────────
        new_pin_ids = board_pin_ids - stored_pin_ids
        removed_pin_ids = stored_pin_ids - board_pin_ids

        logger.info(
            f"[SYNC] Diff: {len(new_pin_ids)} new, {len(removed_pin_ids)} removed, "
            f"{len(board_pin_ids & stored_pin_ids)} unchanged"
        )

        # ── 6. Process new pins ──────────────────────────────────
        signals_created = 0
        if new_pin_ids:
            # Collect pin info for new pins
            new_pin_data = []
            for pin_id in new_pin_ids:
                pin = board_pin_map.get(pin_id)
                if not pin:
                    continue
                image_url = PinterestClient.extract_image_url(pin, size="1200x")
                if image_url:
                    new_pin_data.append(
                        {
                            "pin_id": pin_id,
                            "image_url": image_url,
                        }
                    )

            # Download images
            if new_pin_data:
                urls = [p["image_url"] for p in new_pin_data]
                download_results = await download_images_parallel(
                    urls,
                    concurrency=ONBOARD_DOWNLOAD_CONCURRENCY,
                    timeout=ONBOARD_DOWNLOAD_TIMEOUT,
                )

                downloaded = []
                for pin_info, (_, image_bytes) in zip(new_pin_data, download_results):
                    if image_bytes is not None:
                        downloaded.append((pin_info, image_bytes))

                # FashionCLIP pre-filter
                fashion_pins = []
                if fashionclip:
                    for pin_info, image_bytes in downloaded:
                        try:
                            embedding = await fashionclip.get_image_embedding(image_bytes)
                            if embedding is not None:
                                is_fashion = await _check_fashion(fashionclip, embedding)
                                if is_fashion:
                                    fashion_pins.append((pin_info, image_bytes))
                            else:
                                fashion_pins.append((pin_info, image_bytes))
                        except Exception:
                            fashion_pins.append((pin_info, image_bytes))
                else:
                    fashion_pins = downloaded

                # GPT-4V extract + store
                for pin_info, image_bytes in fashion_pins:
                    current_count = signal_model.count_signals_for_user(user_id)
                    if current_count >= SIGNAL_CAP_PER_USER:
                        logger.info(f"[SYNC] Hit {SIGNAL_CAP_PER_USER}-signal cap")
                        break

                    try:
                        attributes = await extract_signal_attributes(image_bytes, openai_client)
                        if attributes is None:
                            continue

                        if pin_info.get("image_url"):
                            attributes["source_image_url"] = pin_info["image_url"]

                        try:
                            thumb = compress_thumbnail(image_bytes)
                        except Exception:
                            thumb = None

                        result = signal_model.create_signal(
                            user_id=user_id,
                            source="pinterest",
                            attributes=attributes,
                            thumbnail=thumb,
                            pin_id=pin_info.get("pin_id"),
                        )
                        if result:
                            signals_created += 1
                    except Exception as e:
                        logger.warning(f"[SYNC] Extraction error for pin {pin_info.get('pin_id')}: {e}")

        # ── 7. Delete removed signals ────────────────────────────
        signals_deleted = 0
        if removed_pin_ids:
            # Find signal_ids for removed pin_ids
            stored_by_pin = {s["pin_id"]: s for s in stored_signals if s.get("pin_id")}
            for pin_id in removed_pin_ids:
                signal = stored_by_pin.get(pin_id)
                if signal:
                    if signal_model.delete_signal(user_id, signal["signal_id"]):
                        signals_deleted += 1

        logger.info(f"[SYNC] Created {signals_created} new, deleted {signals_deleted} removed")

        # ── 8. Recompute taste profile ───────────────────────────
        try:
            profile = compute_taste_profile(user_id, db)
            logger.info(f"[SYNC] Taste profile recomputed: {profile.get('stats', {})}")
        except Exception as e:
            logger.warning(f"[SYNC] Profile computation failed (non-fatal): {e}")

        # ── 9. Mark complete ─────────────────────────────────────
        total_signals = signal_model.count_signals_for_user(user_id)
        conn_model.update_onboarding_status(
            user_id,
            "complete",
            pins_scanned_count=total_signals,
        )
        logger.info(f"[SYNC] Completed for user {user_id[:8]}: +{signals_created}/-{signals_deleted}")

    except PinterestAPIError as e:
        logger.error(f"[SYNC] Pinterest API error for user {user_id[:8]}: {e}")
        failure_reason = "api_error"
        if e.status_code == 403:
            failure_reason = "insufficient_scopes"
        try:
            conn_model.update_onboarding_status(user_id, "failed", failure_reason=failure_reason)
        except Exception:
            pass

    except Exception as e:
        logger.error(f"[SYNC] Fatal error for user {user_id[:8]}: {e}")
        import traceback

        traceback.print_exc()
        try:
            conn_model.update_onboarding_status(user_id, "failed", failure_reason="api_error")
        except Exception:
            pass
