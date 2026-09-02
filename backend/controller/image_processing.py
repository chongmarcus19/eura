"""
Image processing mixin — CV pipeline, frame analysis, segmentation.
Handles frame decoding, clothing segmentation, item uploads, and reference images.
"""

import asyncio
import logging
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from controller.constants import ALLOWED_CATEGORIES, EXCLUDED_BASE_TYPES, JEWELRY_TYPES
from services.computer_vision import (
    CLIPSegClothingSegmentor,
    FashnSegmentor,
    SegFormerB2Segmentor,
    generate_image_embedding,
    generate_text_embedding,
    load_fashionclip_model,
    segment_with_fallback,
)
from utils.config import CV_NONWORN_MODEL, get_cv_config

logger = logging.getLogger(__name__)


class ImageProcessingMixin:
    """Mixin providing image/CV processing methods for MiraController."""

    async def process_frame(self, frame: np.ndarray):
        """
        Process camera frame (async, non-blocking).
        Stores frame for when user asks about outfit.

        Args:
            frame: Camera frame as numpy array (RGB)

        Note:
            This is called continuously by camera feed.
            Frame is stored in state for rating requests.
        """
        try:
            # Convert to bytes for storage
            import io

            from PIL import Image

            img = Image.fromarray(frame)
            buffer = io.BytesIO()
            img.save(buffer, format="JPEG")
            frame_bytes = buffer.getvalue()

            # Store in state
            self.state.update_frame(frame_bytes)
            logger.debug("Updated frame in state")

        except Exception as e:
            logger.error(f"Frame processing failed: {e}")

    async def add_reference_image(self, image_bytes: bytes) -> dict:
        """
        Add reference image to session memory for comparison/inspiration.
        Classifies image and stores with metadata (not saved to database).

        Args:
            image_bytes: JPEG/PNG encoded image

        Returns:
            Dict with classification result: {
                'success': bool,
                'type': str,
                'confidence': float,
                'usable_for': List[str],
                'description': str,
            }

        Flow:
            1. Classify image type (outfit/item/inspiration/location/unknown)
            2. Store in session.reference_images[] with metadata
            3. Return classification for user feedback
        """
        try:
            logger.info(f"Adding reference image ({len(image_bytes)} bytes)...")

            # Step 1: Classify the reference image
            classification = await self.classify_reference_image(image_bytes)

            image_type = classification["type"]
            confidence = classification["confidence"]
            usable_for = classification["usable_for"]
            description = classification["description"]

            # Step 2: Store in session memory
            self.state.add_reference_image(
                image_data=image_bytes,
                image_type=image_type,
                confidence=confidence,
                usable_for=usable_for,
                description=description,
            )

            # Step 3: Generate user feedback message
            if image_type == "unknown" or confidence < 0.3:
                message = "I'm not sure how to use this image for fashion advice. Try uploading outfits, clothing items, or style inspiration."
                success = False
            else:
                # Generate helpful message based on type
                type_messages = {
                    "outfit": f"Added outfit reference: {description}. I can compare your outfits to this!",
                    "item": f"Added clothing item reference: {description}. I can help you find similar items.",
                    "inspiration": f"Added style inspiration: {description}. I can match this vibe with your closet!",
                    "location": f"Added location reference: {description}. I can help you dress for this destination!",
                }
                message = type_messages.get(image_type, f"Added reference: {description}")
                success = True

            ref_count = len(self.state.reference_images)
            if ref_count > 1:
                message += f" (Total references: {ref_count}/{self.state.MAX_REFERENCES})"

            logger.info(f"\u2713 Reference added: {image_type} ({confidence:.2f}) - {description}")

            return {
                "success": success,
                "type": image_type,
                "confidence": confidence,
                "usable_for": usable_for,
                "description": description,
                "message": message,
                "reference_count": ref_count,
            }

        except Exception as e:
            logger.error(f"Failed to add reference image: {e}", exc_info=True)
            return {
                "success": False,
                "type": "unknown",
                "confidence": 0.0,
                "usable_for": [],
                "description": "error processing image",
                "message": f"Sorry, I couldn't process that image: {e!s}",
            }

    async def add_item_from_upload(self, image_bytes: bytes) -> dict:
        """
        Add clothing item to closet from uploaded image.
        Handles worn, handheld, and laid flat items.

        OPTIMIZED: Uses batched LLM calls for ~60-70% cost reduction.

        Args:
            image_bytes: JPEG/PNG encoded image

        Returns:
            Dict with item details: {
                'item_id': str,
                'display_name': str,
                'base_type': str,
                'color': str
            }

        Raises:
            ValueError: If no clothing item detected or processing fails

        Flow (BATCHED):
            1. Single API call: image_type + semantics + clipseg_prompt
            2. Route to appropriate segmentation pipeline (using pre-computed data)
            3. Generate embeddings (local FashionCLIP)
            4. Save to closet_items database
        """
        from services.clothing_taxonomy import classify_clothing_item, derive_layer_position

        try:
            logger.info("Processing uploaded image for closet (BATCHED)...")

            # Step 1: BATCHED ANALYSIS - Single API call
            batched_analysis = await self._analyze_frame_batched(image_bytes)
            image_type = batched_analysis.get("image_type", "worn")
            logger.info(f"Batched analysis: type={image_type}, items={batched_analysis.get('item_count', 0)}")

            # Step 2: Route to appropriate pipeline (using pre-computed data)
            # Jewelry: handheld/laid_flat only (CLIPSeg). Worn jewelry silently ignored.
            # Hats: FASHN handles both worn and handheld (dedicated FASHN_HAT class).
            detected_types = {item.get("base_type", "").lower() for item in batched_analysis.get("items_detected", [])}
            is_jewelry_only = detected_types and detected_types.issubset(JEWELRY_TYPES)

            if is_jewelry_only and image_type == "worn":
                # Worn photo with ONLY jewelry visible (e.g. close-up wrist watch shot)
                # Route to CLIPSeg since FASHN can't segment small accessories
                logger.info("\U0001f504 Worn jewelry-only detected \u2014 routing to CLIPSeg pipeline for extraction")
                processed_items = await self._process_handheld_item_batched(image_bytes, batched_analysis)
            elif is_jewelry_only and (image_type == "handheld" or image_type == "laid_flat"):
                # Handheld jewelry \u2192 CLIPSeg (text-guided, good for small items)
                logger.info(f"Using CLIPSeg pipeline for {image_type} jewelry")
                processed_items = await self._process_handheld_item_batched(image_bytes, batched_analysis)
            elif image_type == "handheld" or image_type == "laid_flat":
                # Non-worn clothing \u2192 bg-removal if enabled, else FASHN
                if CV_NONWORN_MODEL:
                    logger.info(f"Using rembg ({CV_NONWORN_MODEL}) for {image_type} item")
                    processed_items = await self._process_nonworn_item_bg_removal(image_bytes, batched_analysis)
                else:
                    logger.info(f"Using FASHN pipeline for {image_type} item (batched)")
                    processed_items = await self._process_handheld_item_batched(image_bytes, batched_analysis)
            else:
                # Worn \u2192 FASHN extracts clothing + hats (jewelry silently skipped)
                logger.info("Using FASHN pipeline for worn items (batched)")
                processed_items = await self._process_worn_items_batched(image_bytes, batched_analysis)

            if not processed_items:
                return {
                    "response": "I couldn't isolate the clothing item in that photo. "
                    "Try holding it up against a plain background, or take "
                    "the photo from a bit further back.",
                    "data": None,
                    "error": "segmentation_failed",
                }

            # Step 3: Save ALL items (for worn items, this includes top + pants)

            saved_items = []
            logger.info(f"Saving {len(processed_items)} items to closet...")

            for item in processed_items:
                category = item["semantics"].get("base_category", "unknown")
                base_type = item["semantics"].get("base_type", "unknown").lower()

                # Derive base_category from base_type via taxonomy if missing
                if category == "unknown" and base_type != "unknown":
                    derived_cat, _ = classify_clothing_item(base_type)
                    if derived_cat:
                        category = derived_cat
                        item["semantics"]["base_category"] = category

                # Skip items not in allowed categories
                if category not in ALLOWED_CATEGORIES:
                    logger.info(f"   \u23ed\ufe0f Skipping {category} (not in allowed categories)")
                    continue

                # Skip excluded base types (bags, accessories, etc.)
                if base_type in EXCLUDED_BASE_TYPES:
                    logger.info(f"   \u23ed\ufe0f Skipping {base_type} (excluded type)")
                    continue

                # Read backend PNG bytes
                with open(item["backend_path"], "rb") as f:
                    image_data = f.read()

                # Read display JPG bytes
                with open(item["display_path"], "rb") as f:
                    display_image_data = f.read()

                # Save to database (single retry for transient DB errors)
                _cat = item["semantics"].get("base_category", "unknown")
                _sub = item["semantics"].get("base_type", "unknown")
                _, _taxo_sub = classify_clothing_item(_sub)
                for attempt in range(2):
                    try:
                        item_id = self.db.add_item(
                            user_id=self.user_id,
                            category=_cat,
                            color=item["semantics"].get("color", "unknown"),
                            style=item["semantics"].get("style", "casual"),
                            season=item["semantics"].get("season", "all-season"),
                            material=item["semantics"].get("material", "unknown"),
                            image_data=image_data,
                            display_image_data=display_image_data,
                            image_embedding=item["image_embedding"],
                            text_embedding=item["text_embedding"],
                            semantic_data=item["semantics"],
                            layer_position=derive_layer_position(_cat, _taxo_sub),
                        )
                        break
                    except Exception as e:
                        if attempt == 0:
                            logger.warning(f"DB insert retry after: {e}")
                            await asyncio.sleep(0.5)
                        else:
                            raise

                display_name = item["semantics"].get("display_name", "item")
                logger.info(f"   \u2705 Saved: {display_name} ({item_id})")

                saved_items.append(
                    {
                        "item_id": item_id,
                        "display_name": display_name,
                        "base_type": item["semantics"].get("base_type", "unknown"),
                        "color": item["semantics"].get("color", "unknown"),
                    }
                )

            logger.info(f"\u2705 Added {len(saved_items)} items to closet")

            # Return first item for backwards compatibility
            return saved_items[0]

        except Exception as e:
            logger.error(f"Failed to add item from upload: {e}", exc_info=True)
            raise ValueError(f"Could not process image: {e!s}")

    # ============================================
    # THE CHEAP READ
    # ============================================

    #: Ceiling on the one vision call a coaching turn is allowed to wait for. Sized against the
    #: turn it sits inside, not against the model: `find_complementary` has 20s total and the
    #: coaching LLM alone budgets 10s, so 4s is what is actually spare. Past it she answers
    #: frame-blind, which is a good answer about clothes rather than a timeout about nothing.
    FRAME_SUBJECT_TIMEOUT_S = 4.0

    async def frame_subject(self) -> str | None:
        """One short phrase for what the photo in hand SHOWS, or None.

        "white and navy USA basketball jersey" — enough for the coaching path to talk about the
        garment without segmenting it. ONE gpt-4o-mini call, cached by frame hash: a captured frame
        is that outfit until it is replaced (session_state.is_frame_stale), so a whole conversation
        about one photo pays for one read.

        WHY THIS EXISTS AT ALL, given two other reads of the same frame already do. The closet
        ingest's read is voice-only, flag-gated, and deliberately lands a turn LATE (closet_ingest
        .spawn_invocation_frame) — it cannot serve the turn it arrives on, and on the text door it
        never runs. The reasoner verdict is a ~42s pipeline the text door declines outright
        (prewarm=False at api/routes/conversation.py). Neither can answer "what is he showing me"
        inside a coaching turn. Consolidating the three belongs to the closet workstream; this is
        the one that had to exist for a photo turn to stop taking two minutes.

        NEVER RAISES, NEVER OVERRUNS. None on a failure, None on a timeout, and None is a complete
        answer: the caller coaches frame-blind, which is the turn we shipped before this and 110
        seconds faster than the pipeline it replaces.
        """
        frame = getattr(self.state, "current_frame", None)
        if not frame:
            return None

        # hasattr, not a direct call: `_frame_hash` lives on RatingHandlersMixin and this is
        # ImageProcessingMixin — resolved only by MiraController composing both. Tests build fake
        # controllers from a single mixin, and the local convention for this cross-mixin reach is
        # to degrade rather than AttributeError (selection_handlers.py:189, chat_handlers.py:1634).
        frame_hash = self._frame_hash() if hasattr(self, "_frame_hash") else None

        # A None hash BYPASSES the cache in both directions. It cannot be stored (set_frame_subject
        # refuses it) and it must not be read, because a stored None would make `None == None` a
        # HIT and serve the next photo the previous photo's description.
        cached = self.state.get_frame_subject(frame_hash)
        if cached:
            logger.info("[FRAME_SUBJECT] cache=hit | subject=%s", cached)
            return cached

        try:
            batched = await asyncio.wait_for(self._analyze_frame_batched(frame), timeout=self.FRAME_SUBJECT_TIMEOUT_S)
        except TimeoutError:
            # SLOWNESS, NOT FAILURE, is the likely event here, and the first draft of this only
            # handled the exception. A vision call that is merely slow would have run the turn into
            # its handler timeout and answered "Sorry, I'm having trouble right now" — a worse turn
            # than coaching blind, on a request that is now genuinely cheap.
            logger.warning("[FRAME_SUBJECT] timeout after %ss — coaching blind", self.FRAME_SUBJECT_TIMEOUT_S)
            return None
        except Exception:
            logger.warning("[FRAME_SUBJECT] read failed — coaching blind", exc_info=True)
            return None

        subject = self._subject_phrase(batched)
        if not subject:
            logger.info("[FRAME_SUBJECT] cache=miss | subject=none_detected")
            return None

        self.state.set_frame_subject(frame_hash, subject)
        logger.info("[FRAME_SUBJECT] cache=miss | subject=%s", subject)
        return subject

    @staticmethod
    def _subject_phrase(batched: dict | None) -> str | None:
        """The one garment phrase out of a batched analysis, or None.

        `display_name` already reads like a person describing a thing ("USA basketball jersey"), so
        colour is only prepended when the name does not already carry it — "navy navy blazer" is the
        failure this guards.
        """
        items = (batched or {}).get("items_detected") or []
        if not items or not isinstance(items[0], dict):
            return None
        item = items[0]
        name = str(item.get("display_name") or item.get("base_type") or "").strip()
        if not name:
            return None
        color = str(item.get("color") or "").strip()
        if color and color.lower() not in name.lower():
            name = f"{color} {name}"
        return name[:80]

    # ============================================
    # COMPUTER VISION PIPELINE HELPERS
    # ============================================

    def _ensure_cv_models_loaded(self):
        """Lazy load CV models (only when needed for performance)"""
        if self.fashionclip_model is None:
            logger.info("Loading FashionCLIP model...")
            self.fashionclip_model, self.fashionclip_processor = load_fashionclip_model()

    @staticmethod
    def _decode_frame_sync(frame_bytes: bytes) -> np.ndarray:
        """Convert stored frame bytes back to numpy array (sync, CPU-bound)."""
        nparr = np.frombuffer(frame_bytes, np.uint8)
        return cv2.imdecode(nparr, cv2.IMREAD_COLOR)

    async def _decode_frame(self, frame_bytes: bytes) -> np.ndarray:
        """Convert stored frame bytes back to numpy array without blocking the event loop."""
        return await asyncio.to_thread(self._decode_frame_sync, frame_bytes)

    async def _analyze_frame_batched(self, frame_bytes: bytes) -> dict:
        """
        BATCHED ANALYSIS: Single API call that returns image type + semantics.

        Replaces separate calls to:
        - _classify_image_type()
        - _generate_clipseg_prompt()
        - _extract_item_semantics()

        Cost savings: ~60-70% reduction in API calls

        Args:
            frame_bytes: Image as bytes

        Returns:
            {
                'image_type': 'handheld' | 'worn' | 'laid_flat',
                'items_detected': List[Dict],  # Pre-extracted semantics
                'clipseg_prompt': str,  # For handheld segmentation
                'item_count': int
            }
        """
        logger.info("\U0001f504 Using BATCHED frame analysis (single API call)")
        return await self.llm_client.analyze_frame_comprehensive_async(
            image_data=frame_bytes, include_clipseg_prompt=True
        )

    async def _classify_image_type(self, frame_bytes: bytes) -> str:
        """
        Use OpenAI to classify if clothing is handheld, worn, or laid flat.

        Args:
            frame_bytes: Image as bytes (from session state)

        Returns:
            "handheld", "worn", or "laid_flat"
        """
        prompt = """Analyze this image and determine how the clothing item(s) are presented:
- "handheld": Being held up by someone (not being worn)
- "worn": Being worn on a person's body
- "laid_flat": Clothing item laid flat on a surface (bed, floor, table, hanger)

Respond with ONLY one word: "handheld", "worn", or "laid_flat"."""

        try:
            result = await self.llm_client.analyze_with_vision_async(prompt=prompt, images=[frame_bytes])

            # Extract text from result
            if isinstance(result, dict):
                classification = result.get("response", "").strip().lower()
            else:
                classification = str(result).strip().lower()

            if "handheld" in classification:
                return "handheld"
            elif "laid_flat" in classification or "laid flat" in classification:
                return "laid_flat"
            elif "worn" in classification:
                return "worn"
            else:
                # Default to worn if unclear
                logger.warning(f"Unclear classification: {result}, defaulting to worn")
                return "worn"

        except Exception as e:
            logger.error(f"Image classification failed: {e}")
            # Default to worn on error
            return "worn"

    async def _generate_clipseg_prompt(self, frame_bytes: bytes) -> str:
        """
        Use OpenAI to generate a descriptive prompt for CLIPSeg.

        Args:
            frame_bytes: Image as bytes (from session state)

        Returns:
            Descriptive prompt like "red shirt being held up in front of camera"
        """
        prompt = """Look at this image of a clothing item being held up.
Create a SHORT, descriptive prompt (5-8 words) that describes what you see.
Include: color, item type, and the fact it's being held.

Examples:
- "red shirt being held up"
- "blue jeans held in front of camera"
- "black hoodie being displayed"

Respond with ONLY the prompt, nothing else."""

        try:
            result = await self.llm_client.analyze_with_vision_async(prompt=prompt, images=[frame_bytes])

            # Extract text from result
            if isinstance(result, dict):
                prompt_text = result.get("response", "clothing item being held up").strip()
            else:
                prompt_text = str(result).strip()

            return prompt_text

        except Exception as e:
            logger.error(f"Prompt generation failed: {e}")
            # Fallback generic prompt
            return "clothing item being held up"

    async def classify_reference_image(self, image_data: bytes) -> dict:
        """
        Classify a reference image to determine how it can be used.
        Quick classification to route image appropriately for analysis.

        Args:
            image_data: Raw image bytes

        Returns:
            {
                'type': 'outfit' | 'item' | 'inspiration' | 'location' | 'unknown',
                'confidence': float (0.0-1.0),
                'usable_for': List[str],
                'description': str
            }

        Types:
            - outfit: Person wearing complete clothing
            - item: Individual garments (not worn)
            - inspiration: Fashion editorial, mood board, color palette
            - location: Places, destinations, environments (for vibe matching)
            - unknown: Cannot be used for fashion advice
        """
        prompt = """Classify this image for fashion analysis context:

A) Full outfit - Person wearing complete clothing
B) Clothing items - Individual garments (not worn)
C) Style inspiration - Fashion editorial, mood board, color palette, style reference
D) Location/scene - Places, destinations, environments (for vibe matching)
E) Not fashion-relevant - Cannot be used for fashion advice

Consider:
- Pinterest boards \u2192 C (style inspiration)
- Vacation destinations \u2192 D (location vibe)
- Architecture with aesthetic \u2192 D (can extract colors/vibe)
- Random unrelated content \u2192 E

Return JSON:
{
  "type": "A" | "B" | "C" | "D" | "E",
  "confidence": 0.0-1.0,
  "usable_for": ["outfit_comparison", "color_extraction", "vibe_matching", "trip_planning"],
  "brief_description": "what's in the image (10 words max)"
}

Examples of usable_for:
- Type A (outfit): ["outfit_comparison", "style_analysis"]
- Type B (items): ["outfit_comparison", "color_extraction"]
- Type C (inspiration): ["style_analysis", "vibe_matching", "color_extraction"]
- Type D (location): ["vibe_matching", "trip_planning", "color_extraction"]
- Type E (unknown): []
"""

        try:
            logger.info("Classifying reference image...")
            result = await self.llm_client.analyze_with_vision_async(
                prompt=prompt,
                images=[image_data],
                max_tokens=150,
                temperature=0.3,  # Lower temperature for consistent classification
            )

            # Parse result
            type_letter = result.get("type", "E").upper()

            # Map letter to type name
            type_map = {"A": "outfit", "B": "item", "C": "inspiration", "D": "location", "E": "unknown"}

            image_type = type_map.get(type_letter, "unknown")
            confidence = float(result.get("confidence", 0.5))
            usable_for = result.get("usable_for", [])
            description = result.get("brief_description", "reference image")

            logger.info(f"\u2713 Reference classified: {image_type} (confidence={confidence:.2f})")

            return {"type": image_type, "confidence": confidence, "usable_for": usable_for, "description": description}

        except Exception as e:
            logger.error(f"Reference image classification failed: {e}")
            # Return safe default
            return {"type": "unknown", "confidence": 0.0, "usable_for": [], "description": "unable to classify"}

    async def _extract_item_semantics(self, cutout_image: np.ndarray) -> dict:
        """
        Use OpenAI to extract semantic attributes from a clothing cutout.

        Args:
            cutout_image: Cutout as numpy array (BGR format from OpenCV)

        Returns:
            Dict with: category, color, style, season, material, description, formality, vibes, seasonality
        """
        # Convert BGR to RGB before sending to GPT-4 Vision
        cutout_rgb = cv2.cvtColor(cutout_image, cv2.COLOR_BGR2RGB)

        # Convert to bytes
        _, buffer = cv2.imencode(".jpg", cutout_rgb)
        cutout_bytes = buffer.tobytes()

        prompt = """Analyze this clothing item and extract the following attributes.

IMPORTANT: This image may contain digital compression artifacts \u2014 vertical banding, block patterns, or slight color noise on smooth surfaces. These are encoding artifacts, not actual fabric texture. Base your material and texture assessment on the garment's overall silhouette, drape, color uniformity, and construction \u2014 not on fine surface detail noise.

1. base_type: Specific item type (e.g., hoodie, jeans, t-shirt, dress, sneakers)
2. base_category: Broad category (top, pants, dress, skirt, shoes, accessories)
3. display_name: Natural name for conversation (e.g., "grey hoodie", "blue jeans", "white t-shirt")
4. color: dominant color (e.g., black, white, blue, red, grey)
5. style: casual, formal, sporty, streetwear, minimalist
6. season: spring, summer, fall, winter, all-season
7. material: cotton, denim, polyester, wool, leather (best guess based on garment type and drape, not surface noise)
8. description: brief 1-sentence description
9. formality: integer from 1-10 where 1=very casual (gym clothes, loungewear), 5=smart casual, 7=business casual, 10=formal (suit, evening wear)
10. vibes: list of 2-3 aesthetic energy words (e.g., ["edgy", "urban"], ["preppy", "classic"], ["relaxed", "cozy"])
11. seasonality: primary seasons this item works for (e.g., "all-season", "summer", "winter", "spring/fall")

Respond in JSON format:
{
  "base_type": "...",
  "base_category": "...",
  "display_name": "...",
  "color": "...",
  "style": "...",
  "season": "...",
  "material": "...",
  "description": "...",
  "formality": 5,
  "vibes": ["...", "..."],
  "seasonality": "..."
}"""

        try:
            result = await self.llm_client.analyze_with_vision_async(prompt=prompt, images=[cutout_bytes])

            # Result should already be a dict with the JSON
            if isinstance(result, dict) and "base_category" in result:
                return result
            elif isinstance(result, dict) and "response" in result:
                # Try to parse response field as JSON
                import json

                return json.loads(result["response"])
            else:
                # Fallback
                logger.warning(f"Unexpected result format: {result}")
                raise ValueError("Unexpected result format")

        except Exception as e:
            logger.error(f"Semantic extraction failed: {e}")
            # Return minimal fallback
            return {
                "base_type": "clothing item",
                "base_category": "top",
                "display_name": "clothing item",
                "color": "unknown",
                "style": "casual",
                "season": "all-season",
                "material": "cotton",
                "description": "Clothing item",
                "formality": 5,
                "vibes": ["versatile"],
                "seasonality": "all-season",
            }

    async def _process_handheld_item(self, frame_bytes: bytes) -> list[dict]:
        """
        Process handheld clothing item using FASHN segmentation.
        Falls back to CLIPSeg if FASHN finds no items.

        Returns:
            List of dicts with cutout, semantics, embeddings
        """
        try:
            frame = await self._decode_frame(frame_bytes)

            # Initialize FASHN segmentor if needed
            if self.clothing_segmentor is None:
                cv_config = get_cv_config()
                model_name = cv_config["segmentation_model"]
                logger.info(f"Loading {model_name} segmentation model for handheld...")

                if model_name == "fashn":
                    self.clothing_segmentor = FashnSegmentor()
                    self.fallback_segmentor = SegFormerB2Segmentor()
                else:
                    self.clothing_segmentor = SegFormerB2Segmentor()
                    self.fallback_segmentor = None

            # Convert frame to RGB for FASHN
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

            # Run FASHN segmentation
            logger.info("Running FASHN segmentation for handheld item...")
            items, frame_metadata = segment_with_fallback(
                frame_rgb,
                primary_segmentor=self.clothing_segmentor,
                fallback_segmentor=self.fallback_segmentor,
                validation_config=None,
            )

            if not items:
                # FASHN found nothing \u2014 fall back to CLIPSeg with text prompt
                logger.warning("FASHN found no items, falling back to CLIPSeg...")
                clipseg_prompt = await self._generate_clipseg_prompt(frame_bytes)
                logger.info(f"CLIPSeg fallback prompt: {clipseg_prompt}")

                if self.clipseg is None:
                    self.clipseg = CLIPSegClothingSegmentor()

                # frame_rgb, not frame: cv2 decodes BGR, and CLIPSeg wants RGB.
                # In-memory rather than a temp file — see audit S4.
                image_array, mask = self.clipseg.segment_with_prompt(
                    image_rgb=frame_rgb, text_prompt=clipseg_prompt, threshold=0.4
                )
                cutout = self.clipseg.crop_clothing_item(image_array, mask)

                if cutout is None:
                    logger.warning("CLIPSeg fallback also failed")
                    return []

                cutout_pil = Image.fromarray(cutout, mode="RGBA")
                seg_category = None
            else:
                item = items[0]
                logger.info(f"FASHN segmented handheld item: category={item.category}")
                cutout_pil = Image.fromarray(item.cutout_png, mode="RGBA")
                seg_category = item.category

            # Convert RGBA to RGB (white bg) for downstream
            bg = Image.new("RGB", cutout_pil.size, (255, 255, 255))
            bg.paste(cutout_pil, mask=cutout_pil.split()[3])
            cutout_rgb = np.array(bg)

            # Extract semantics
            logger.info("Extracting semantic attributes...")
            semantics = await self._extract_item_semantics(cutout_rgb)

            # Use FASHN's category if semantics didn't provide one
            if seg_category and not semantics.get("base_category"):
                semantics["base_category"] = seg_category

            # Generate embeddings
            self._ensure_cv_models_loaded()
            logger.info("Generating FashionCLIP embeddings...")

            image_embedding = generate_image_embedding(self.fashionclip_model, self.fashionclip_processor, bg)

            text_embedding = generate_text_embedding(
                semantics.get("description", "clothing item"), self.fashionclip_model, self.fashionclip_processor
            )

            return [
                {
                    "cutout": np.array(cutout_pil),
                    "semantics": semantics,
                    "image_embedding": image_embedding.tolist(),
                    "text_embedding": text_embedding.tolist(),
                }
            ]

        except Exception as e:
            logger.error(f"Handheld processing failed: {e}", exc_info=True)
            return []

    async def _process_worn_items(self, frame_bytes: bytes) -> list[dict]:
        """
        Process worn clothing items using SegFormer2 pipeline.

        Returns:
            List of dicts with cutout, semantics, embeddings (top & pants only)
        """
        try:
            # Decode frame from bytes
            frame = await self._decode_frame(frame_bytes)

            # 1. Initialize segmentor if needed
            if self.clothing_segmentor is None:
                cv_config = get_cv_config()
                model_name = cv_config["segmentation_model"]
                logger.info(f"Loading {model_name} segmentation model...")

                if model_name == "fashn":
                    self.clothing_segmentor = FashnSegmentor()
                    self.fallback_segmentor = SegFormerB2Segmentor()  # B2 as fallback
                else:
                    self.clothing_segmentor = SegFormerB2Segmentor()
                    self.fallback_segmentor = None

            # 2. Convert frame to RGB format
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

            # 3. Segment clothing with fallback
            logger.info("Running segmentation with validation...")
            items, frame_metadata = segment_with_fallback(
                frame_rgb,
                primary_segmentor=self.clothing_segmentor,
                fallback_segmentor=self.fallback_segmentor,
                validation_config=None,  # Use defaults
            )

            if not items:
                logger.warning("No clothing items extracted")
                return []

            logger.info(f"Segmented {len(items)} items: {[item.category for item in items]}")

            # 4. Process each extracted item
            processed_items = []
            self._ensure_cv_models_loaded()

            for item in items:
                try:
                    # Convert RGBA cutout to PIL Image
                    cutout_pil = Image.fromarray(item.cutout_png, mode="RGBA")

                    # Convert to RGB for processing
                    bg = Image.new("RGB", cutout_pil.size, (255, 255, 255))
                    bg.paste(cutout_pil, mask=cutout_pil.split()[3])
                    cutout_rgb = bg
                    cutout = np.array(cutout_rgb)

                    # Save cutouts to disk
                    temp_output_dir = "/tmp/mira_segmented_items"
                    Path(temp_output_dir).mkdir(exist_ok=True)

                    item_filename = f"{item.category}_{hash(item.cutout_png.tobytes()) & 0xFFFFFFFF}"
                    backend_path = f"{temp_output_dir}/{item_filename}_backend.png"
                    display_path = f"{temp_output_dir}/{item_filename}_display.png"

                    cutout_pil.save(backend_path, format="PNG")
                    cutout_pil.save(display_path, format="PNG")

                    # Extract semantics (LLM returns color/style/material, NOT category)
                    semantics = await self._extract_item_semantics(cutout)
                    # Add category from segmentation
                    semantics["base_category"] = item.category

                    # Generate embeddings
                    image_embedding = generate_image_embedding(
                        self.fashionclip_model, self.fashionclip_processor, cutout_rgb
                    )

                    text_embedding = generate_text_embedding(
                        semantics.get("description", "clothing item"),
                        self.fashionclip_model,
                        self.fashionclip_processor,
                    )

                    processed_items.append(
                        {
                            "cutout": cutout,
                            "backend_path": backend_path,
                            "display_path": display_path,
                            "semantics": semantics,
                            "image_embedding": image_embedding.tolist(),
                            "text_embedding": text_embedding.tolist(),
                            "metadata": item.item_metadata,  # Include segmentation metadata
                        }
                    )

                except Exception as e:
                    logger.error(f"Failed to process item: {e}")
                    continue

            logger.info(f"Successfully processed {len(processed_items)} items")
            return processed_items

        except Exception as e:
            logger.error(f"Worn items processing failed: {e}", exc_info=True)
            return []

    async def _process_handheld_item_batched(self, frame_bytes: bytes, batched_analysis: dict) -> list[dict]:
        """
        Process handheld item using FASHN segmentation + PRE-COMPUTED batched semantics.

        Uses FASHN (SegFormer B2) for segmentation \u2014 produces cleaner cutouts than CLIPSeg
        and provides category for free. Falls back to CLIPSeg if FASHN finds no items.

        Args:
            frame_bytes: Raw image bytes
            batched_analysis: Result from _analyze_frame_batched()

        Returns:
            List of dicts with backend_path, display_path, semantics, embeddings
        """
        try:
            frame = await self._decode_frame(frame_bytes)

            # Initialize FASHN segmentor if needed (same as worn path)
            if self.clothing_segmentor is None:
                cv_config = get_cv_config()
                model_name = cv_config["segmentation_model"]
                logger.info(f"Loading {model_name} segmentation model for handheld...")

                if model_name == "fashn":
                    self.clothing_segmentor = FashnSegmentor()
                    self.fallback_segmentor = SegFormerB2Segmentor()
                else:
                    self.clothing_segmentor = SegFormerB2Segmentor()
                    self.fallback_segmentor = None

            # Convert frame to RGB for FASHN
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

            # Run FASHN segmentation with fallback
            logger.info("Running FASHN segmentation for handheld item...")
            items, frame_metadata = segment_with_fallback(
                frame_rgb,
                primary_segmentor=self.clothing_segmentor,
                fallback_segmentor=self.fallback_segmentor,
                validation_config=None,
            )

            if not items:
                # FASHN found nothing \u2014 fall back to CLIPSeg with text prompt
                clipseg_prompt = batched_analysis.get("clipseg_prompt", "clothing item being held")
                logger.warning(f"FASHN found no items, falling back to CLIPSeg with prompt: {clipseg_prompt}")

                if self.clipseg is None:
                    self.clipseg = CLIPSegClothingSegmentor()

                # frame_rgb, not frame: cv2 decodes BGR, and CLIPSeg wants RGB.
                # In-memory rather than a temp file — see audit S4.
                image_array, mask = self.clipseg.segment_with_prompt(
                    image_rgb=frame_rgb, text_prompt=clipseg_prompt, threshold=0.4
                )
                cutout = self.clipseg.crop_clothing_item(image_array, mask)

                if cutout is None:
                    logger.warning("CLIPSeg fallback also failed to extract item")
                    return []

                # CLIPSeg returns RGBA numpy array
                cutout_pil = Image.fromarray(cutout, mode="RGBA")
                seg_category = None
                logger.info("CLIPSeg fallback succeeded")
            else:
                # FASHN succeeded \u2014 pick the item matching GPT-4V's detected category.
                # FASHN is a human parser, so a shoe photo with a model's leg may
                # return pants + shoes + top.  Use batched_analysis to pick the right one.
                target_cat = None
                detected = batched_analysis.get("items_detected", [])
                if detected:
                    target_cat = detected[0].get("base_category")

                if target_cat and len(items) > 1:
                    matching = [it for it in items if it.category == target_cat]
                    if matching:
                        item = max(matching, key=lambda it: it.mask.sum())
                        logger.info(
                            f"FASHN multi-detect: picked '{item.category}' matching "
                            f"GPT-4V target '{target_cat}' (from {len(items)} items)"
                        )
                    else:
                        item = max(items, key=lambda it: it.mask.sum())
                        logger.warning(
                            f"FASHN multi-detect: no match for target '{target_cat}', "
                            f"using largest mask '{item.category}'"
                        )
                else:
                    item = max(items, key=lambda it: it.mask.sum())

                logger.info(f"FASHN segmented handheld item: category={item.category}, cutout={item.cutout_png.shape}")
                cutout_pil = Image.fromarray(item.cutout_png, mode="RGBA")
                seg_category = item.category

            # Convert RGBA to RGB (white bg) for embeddings
            bg = Image.new("RGB", cutout_pil.size, (255, 255, 255))
            bg.paste(cutout_pil, mask=cutout_pil.split()[3])
            cutout_rgb = np.array(bg)

            # Use semantics from batched analysis (NO EXTRA API CALL)
            if batched_analysis.get("items_detected"):
                semantics = batched_analysis["items_detected"][0]
                logger.info(f"Using batched semantics: {semantics.get('display_name')}")
            else:
                logger.warning("Batched semantics missing, falling back to separate call")
                semantics = await self._extract_item_semantics(cutout_rgb)

            # Use FASHN's category if batched analysis didn't provide one
            if seg_category and not semantics.get("base_category"):
                semantics["base_category"] = seg_category
                logger.info(f"Using FASHN category: {seg_category}")

            # Generate embeddings (local model - no API call)
            self._ensure_cv_models_loaded()
            logger.info("Generating FashionCLIP embeddings...")
            image_embedding = generate_image_embedding(self.fashionclip_model, self.fashionclip_processor, bg)

            text_embedding = generate_text_embedding(
                semantics.get("description", "clothing item"), self.fashionclip_model, self.fashionclip_processor
            )

            # Save cutout images (backend PNG + display JPG)
            from utils.image_utils import create_display_image

            output_dir = Path("/tmp/mira_segmented_items")
            output_dir.mkdir(exist_ok=True)

            # Backend: RGBA PNG with transparency
            backend_path = output_dir / "handheld_item_backend.png"
            cutout_pil.save(str(backend_path), format="PNG")

            # Display: Normalized JPEG on dark background
            display_path = output_dir / "handheld_item_display.jpg"
            category = semantics.get("base_category", seg_category)
            display_bytes = create_display_image(cutout_pil, category=category)
            with open(str(display_path), "wb") as f:
                f.write(display_bytes)

            return [
                {
                    "backend_path": str(backend_path),
                    "display_path": str(display_path),
                    "cutout": np.array(cutout_pil),
                    "semantics": semantics,
                    "image_embedding": image_embedding.tolist(),
                    "text_embedding": text_embedding.tolist(),
                }
            ]

        except Exception as e:
            logger.error(f"Batched handheld processing failed: {e}", exc_info=True)
            return []

    async def _process_nonworn_item_bg_removal(self, frame_bytes: bytes, batched_analysis: dict) -> list[dict]:
        """
        Process non-worn item using rembg background removal instead of FASHN.

        FASHN is a human parser \u2014 it needs a body to segment against. For non-worn
        items (handheld, laid_flat, hanger), background removal produces better masks.
        Uses u2net as primary model with isnet-general-use as fallback.

        Falls back to FASHN pipeline if both bg-removal models produce suspicious masks.

        Args:
            frame_bytes: Raw image bytes
            batched_analysis: Result from _analyze_frame_batched()

        Returns:
            List of dicts with backend_path, display_path, semantics, embeddings
        """
        try:
            from uuid import uuid4

            import rembg

            frame = await self._decode_frame(frame_bytes)
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            image_pil = Image.fromarray(frame_rgb)
            orig_w, orig_h = image_pil.size

            # Lazy-init primary rembg session (once, not per-image)
            model_name = CV_NONWORN_MODEL or "u2net"
            if self._bg_removal_session is None:
                logger.info(f"Loading rembg session: {model_name} for non-worn segmentation...")
                self._bg_removal_session = rembg.new_session(model_name)
                logger.info(f"rembg session loaded: {model_name}")

            # Downscale to 1024px max side (matches benchmark conditions)
            max_side = 1024
            if max(orig_w, orig_h) > max_side:
                scale = max_side / max(orig_w, orig_h)
                proc_img = image_pil.resize((int(orig_w * scale), int(orig_h * scale)), Image.LANCZOS)
            else:
                proc_img = image_pil

            # Run background removal
            logger.info(f"Running rembg ({model_name}) on non-worn item...")
            result_pil = rembg.remove(proc_img, session=self._bg_removal_session)
            result_pil = result_pil.convert("RGBA")

            # Upscale result back to original dimensions
            if result_pil.size != (orig_w, orig_h):
                result_pil = result_pil.resize((orig_w, orig_h), Image.LANCZOS)

            # Binarize alpha at 128 (u2net produces gradient alpha;
            # downstream collage autocrop/shadow expect binary masks like FASHN)
            alpha = np.array(result_pil.getchannel("A"))
            mask = (alpha > 128).astype(np.uint8)

            # Mask quality check 1: area ratio bounds
            mask_area_ratio = mask.sum() / (mask.shape[0] * mask.shape[1])
            fallback_needed = False
            used_model = model_name

            if mask_area_ratio < 0.05 or mask_area_ratio > 0.90:
                logger.warning(f"rembg {model_name} suspicious mask area: {mask_area_ratio:.3f} \u2014 trying fallback")
                fallback_needed = True

            # Mask quality check 2: connected component count (catches fragmentation)
            # Uses cv2.connectedComponents (explicit dep) instead of scipy.ndimage
            if not fallback_needed:
                num_labels, labeled = cv2.connectedComponents(mask)
                if num_labels > 1:  # label 0 is background
                    component_sizes = [np.sum(labeled == lbl) for lbl in range(1, num_labels)]
                    significant_components = sum(1 for s in component_sizes if s > mask.size * 0.02)
                    if significant_components > 3:
                        logger.warning(
                            f"rembg {model_name} fragmented mask: "
                            f"{significant_components} significant components \u2014 trying fallback"
                        )
                        fallback_needed = True

            # Fallback: try isnet-general-use (NOT FASHN \u2014 FASHN is worse on non-worn items)
            if fallback_needed:
                if self._bg_removal_fallback_session is None:
                    logger.info("Loading rembg fallback session: isnet-general-use...")
                    self._bg_removal_fallback_session = rembg.new_session("isnet-general-use")

                logger.info("Running rembg fallback (isnet-general-use)...")
                result_pil = rembg.remove(proc_img, session=self._bg_removal_fallback_session)
                result_pil = result_pil.convert("RGBA")
                if result_pil.size != (orig_w, orig_h):
                    result_pil = result_pil.resize((orig_w, orig_h), Image.LANCZOS)

                alpha = np.array(result_pil.getchannel("A"))
                mask = (alpha > 128).astype(np.uint8)
                mask_area_ratio = mask.sum() / (mask.shape[0] * mask.shape[1])
                used_model = "isnet-general-use"

                # Check area bounds on fallback
                if mask_area_ratio < 0.05 or mask_area_ratio > 0.90:
                    logger.warning(
                        f"Both rembg models failed (isnet area={mask_area_ratio:.3f}). Falling back to FASHN pipeline."
                    )
                    return await self._process_handheld_item_batched(frame_bytes, batched_analysis)

                # Check fragmentation on fallback too
                num_labels, labeled = cv2.connectedComponents(mask)
                if num_labels > 1:
                    component_sizes = [np.sum(labeled == lbl) for lbl in range(1, num_labels)]
                    significant_components = sum(1 for s in component_sizes if s > mask.size * 0.02)
                    if significant_components > 3:
                        logger.warning(
                            f"isnet-general-use also fragmented ({significant_components} components). "
                            f"Falling back to FASHN pipeline."
                        )
                        return await self._process_handheld_item_batched(frame_bytes, batched_analysis)

            # Apply binarized mask to create RGBA cutout
            mask_full = (mask * 255).astype(np.uint8)
            orig_array = np.array(image_pil)
            rgba_array = np.dstack([orig_array, mask_full])
            cutout_pil = Image.fromarray(rgba_array, mode="RGBA")

            # Crop to content (remove transparent padding)
            bbox = cutout_pil.getbbox()
            if bbox:
                cutout_pil = cutout_pil.crop(bbox)

            logger.info(
                f"rembg segmentation complete ({used_model}): "
                f"{cutout_pil.size[0]}x{cutout_pil.size[1]}, "
                f"mask_area={mask_area_ratio:.3f}"
            )

            # Convert RGBA to RGB (white bg) for embeddings
            bg = Image.new("RGB", cutout_pil.size, (255, 255, 255))
            bg.paste(cutout_pil, mask=cutout_pil.split()[3])
            cutout_rgb = np.array(bg)

            # Use semantics from batched analysis (NO EXTRA API CALL)
            if batched_analysis.get("items_detected"):
                semantics = batched_analysis["items_detected"][0]
                logger.info(f"Using batched semantics: {semantics.get('display_name')}")
            else:
                logger.warning("Batched semantics missing, falling back to separate call")
                semantics = await self._extract_item_semantics(cutout_rgb)

            # Generate embeddings (local model - no API call)
            self._ensure_cv_models_loaded()
            logger.info("Generating FashionCLIP embeddings...")
            image_embedding = generate_image_embedding(self.fashionclip_model, self.fashionclip_processor, bg)

            text_embedding = generate_text_embedding(
                semantics.get("description", "clothing item"), self.fashionclip_model, self.fashionclip_processor
            )

            # Save cutout images (backend PNG + display JPG)
            # UUID filenames prevent collisions under concurrent requests
            from utils.image_utils import create_display_image

            output_dir = Path("/tmp/mira_segmented_items")
            output_dir.mkdir(exist_ok=True)
            item_uid = uuid4().hex[:12]

            # Backend: RGBA PNG with transparency
            backend_path = output_dir / f"nonworn_{item_uid}_backend.png"
            cutout_pil.save(str(backend_path), format="PNG")

            # Display: Normalized JPEG on dark background
            display_path = output_dir / f"nonworn_{item_uid}_display.jpg"
            category = semantics.get("base_category")
            display_bytes = create_display_image(cutout_pil, category=category)
            with open(str(display_path), "wb") as f:
                f.write(display_bytes)

            return [
                {
                    "backend_path": str(backend_path),
                    "display_path": str(display_path),
                    "cutout": np.array(cutout_pil),
                    "semantics": semantics,
                    "image_embedding": image_embedding.tolist(),
                    "text_embedding": text_embedding.tolist(),
                }
            ]

        except Exception as e:
            logger.error(f"Non-worn bg-removal processing failed: {e}", exc_info=True)
            # Fall back to FASHN pipeline on any unexpected error
            logger.warning("Falling back to FASHN pipeline after bg-removal error")
            return await self._process_handheld_item_batched(frame_bytes, batched_analysis)

    async def _process_worn_items_batched(self, frame_bytes: bytes, batched_analysis: dict) -> list[dict]:
        """
        Process worn items using PRE-COMPUTED batched analysis where possible.

        For worn items, FASHN extracts multiple items (top, pants).
        We use batched semantics for the FIRST item, then extract individually
        for additional items (since batched analysis may only have one item's details).

        Args:
            frame_bytes: Raw image bytes
            batched_analysis: Result from _analyze_frame_batched()

        Returns:
            List of dicts with backend_path, display_path, semantics, embeddings
        """
        try:
            frame = await self._decode_frame(frame_bytes)

            # Initialize segmentor if needed
            if self.clothing_segmentor is None:
                cv_config = get_cv_config()
                model_name = cv_config["segmentation_model"]
                logger.info(f"Loading {model_name} segmentation model...")

                if model_name == "fashn":
                    self.clothing_segmentor = FashnSegmentor()
                    self.fallback_segmentor = SegFormerB2Segmentor()
                else:
                    self.clothing_segmentor = SegFormerB2Segmentor()
                    self.fallback_segmentor = None

            # Convert frame to RGB
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

            # Segment clothing with fallback
            logger.info("Running segmentation with validation...")
            items, frame_metadata = segment_with_fallback(
                frame_rgb,
                primary_segmentor=self.clothing_segmentor,
                fallback_segmentor=self.fallback_segmentor,
                validation_config=None,
            )

            if not items:
                logger.warning("No clothing items extracted")
                return []

            logger.info(f"Segmented {len(items)} items: {[item.category for item in items]}")

            # Get pre-computed semantics from batched analysis
            batched_items = batched_analysis.get("items_detected", [])

            # Process each extracted item
            processed_items = []
            self._ensure_cv_models_loaded()

            temp_output_dir = "/tmp/mira_segmented_items"
            Path(temp_output_dir).mkdir(exist_ok=True)

            for idx, item in enumerate(items):
                try:
                    # Convert RGBA cutout to PIL Image
                    cutout_pil = Image.fromarray(item.cutout_png, mode="RGBA")

                    # Convert to RGB for processing
                    bg = Image.new("RGB", cutout_pil.size, (255, 255, 255))
                    bg.paste(cutout_pil, mask=cutout_pil.split()[3])
                    cutout_rgb = bg
                    cutout = np.array(cutout_rgb)

                    # Save cutouts
                    from utils.image_utils import create_display_image

                    item_filename = f"{item.category}_{hash(item.cutout_png.tobytes()) & 0xFFFFFFFF}"
                    backend_path = f"{temp_output_dir}/{item_filename}_backend.png"
                    display_path = f"{temp_output_dir}/{item_filename}_display.jpg"

                    # Backend: RGBA PNG with transparency (source of truth)
                    cutout_pil.save(backend_path, format="PNG")

                    # Display: Normalized JPEG on dark background
                    display_bytes = create_display_image(cutout_pil, category=item.category)
                    with open(display_path, "wb") as f:
                        f.write(display_bytes)

                    # Use batched semantics if available for this index
                    if idx < len(batched_items):
                        semantics = batched_items[idx]
                        logger.info(f"Using batched semantics for item {idx}: {semantics.get('display_name')}")
                    else:
                        # Fallback to individual extraction
                        logger.info(f"Extracting semantics for additional item {idx}...")
                        semantics = await self._extract_item_semantics(cutout)

                    # Log disagreement between segmentation and OpenAI category
                    seg_category = item.category
                    openai_category = semantics.get("base_category", "unknown")
                    if seg_category != openai_category:
                        logger.warning(
                            f"Category disagreement for item {idx}: "
                            f"segmentation={seg_category}, openai={openai_category}. "
                            f"Using OpenAI's category."
                        )
                    # OpenAI owns category; segmentation owns the mask/crop
                    if not semantics.get("base_category"):
                        semantics["base_category"] = seg_category

                    # Generate embeddings (local model - no API call)
                    image_embedding = generate_image_embedding(
                        self.fashionclip_model, self.fashionclip_processor, cutout_rgb
                    )

                    text_embedding = generate_text_embedding(
                        semantics.get("description", "clothing item"),
                        self.fashionclip_model,
                        self.fashionclip_processor,
                    )

                    processed_items.append(
                        {
                            "cutout": cutout,
                            "backend_path": backend_path,
                            "display_path": display_path,
                            "semantics": semantics,
                            "image_embedding": image_embedding.tolist(),
                            "text_embedding": text_embedding.tolist(),
                            "metadata": item.item_metadata,
                        }
                    )

                except Exception as e:
                    logger.error(f"Failed to process item {idx}: {e}")
                    continue

            logger.info(f"Successfully processed {len(processed_items)} items (batched)")
            return processed_items

        except Exception as e:
            logger.error(f"Batched worn items processing failed: {e}", exc_info=True)
            return []
