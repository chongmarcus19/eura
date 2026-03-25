"""
Closet handler mixin — add, remove, info, show closet.
Covers wardrobe CRUD operations and item info lookups.
"""

import logging
import re
import base64
from typing import Dict, Optional

from controller.response_formatter import (
    format_closet_action_response,
    format_item_info_response,
    format_error_response,
)
from controller.session_state import ConversationFlow
from methods.retrieval import get_closet_items, get_matching_items
from services.clothing_taxonomy import derive_layer_position, classify_clothing_item
from services.computer_vision import load_fashionclip_model, generate_text_embedding
from utils.config import CV_NONWORN_MODEL

logger = logging.getLogger(__name__)


class ClosetHandlersMixin:
    """Mixin providing closet operation handler methods for MiraController."""

    async def _handle_closet_addition(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "Add this to my closet"

        OPTIMIZED CV Pipeline (batched LLM calls):
        1. Batched analysis: image_type + semantics + clipseg_prompt (SINGLE API CALL)
        2. Segment: CLIPSeg or SegFormer2
        3. Generate: FashionCLIP embeddings (local)
        4. Save: To database

        Cost savings: ~60-70% reduction in OpenAI API calls
        """

        # Check if we have a frame
        if self.state.current_frame is None:
            return {
                'response': "I need to see the clothing item first. Can you show it to the camera?",
                'data': {'success': False, 'reason': 'no_frame'}
            }

        try:
            logger.info("Starting add-to-closet pipeline (BATCHED)...")

            # 1. BATCHED ANALYSIS - Single API call for image_type + semantics + clipseg_prompt
            batched_analysis = await self._analyze_frame_batched(self.state.current_frame)
            image_type = batched_analysis.get('image_type', 'worn')
            logger.info(f"Batched analysis: type={image_type}, items={batched_analysis.get('item_count', 0)}")

            # 2. Process based on type (using pre-computed data)
            # Jewelry: handheld/laid_flat only (CLIPSeg). Worn jewelry silently ignored.
            # Hats: FASHN handles both worn and handheld (dedicated FASHN_HAT class).
            JEWELRY_TYPES = {'necklace', 'rings', 'bracelet', 'watch', 'jewelry', 'earrings', 'ring', 'chain'}
            detected_types = {item.get('base_type', '').lower() for item in batched_analysis.get('items_detected', [])}
            is_jewelry_only = detected_types and detected_types.issubset(JEWELRY_TYPES)

            if is_jewelry_only and image_type == "worn":
                # Worn photo with ONLY jewelry visible (e.g. close-up wrist watch shot)
                logger.info("\U0001f504 Worn jewelry-only detected \u2014 routing to CLIPSeg pipeline for extraction")
                processed_items = await self._process_handheld_item_batched(
                    self.state.current_frame, batched_analysis
                )
            elif is_jewelry_only and (image_type == "handheld" or image_type == "laid_flat"):
                # Handheld jewelry -> CLIPSeg
                logger.info(f"Using CLIPSeg pipeline for {image_type} jewelry")
                processed_items = await self._process_handheld_item_batched(
                    self.state.current_frame, batched_analysis
                )
            elif image_type == "handheld" or image_type == "laid_flat":
                # Non-worn clothing -> bg-removal if enabled, else FASHN
                if CV_NONWORN_MODEL:
                    logger.info(f"Using rembg ({CV_NONWORN_MODEL}) for {image_type} item")
                    processed_items = await self._process_nonworn_item_bg_removal(
                        self.state.current_frame,
                        batched_analysis
                    )
                else:
                    processed_items = await self._process_handheld_item_batched(
                        self.state.current_frame,
                        batched_analysis
                    )

                # FALLBACK: If detection fails, try worn pipeline
                if not processed_items:
                    logger.warning("Non-worn detection failed, falling back to worn pipeline...")
                    processed_items = await self._process_worn_items_batched(
                        self.state.current_frame,
                        batched_analysis
                    )
            else:  # worn — FASHN extracts clothing + hats (jewelry silently skipped)
                processed_items = await self._process_worn_items_batched(
                    self.state.current_frame,
                    batched_analysis
                )

            if not processed_items:
                return {
                    'response': format_error_response('detection_failed'),
                    'data': {'success': False, 'reason': 'detection_failed'}
                }

            # 3. Save each item to database
            # Filter: Only allow tops, pants/bottoms, shoes, and accessories (hats, jewelry)
            ALLOWED_CATEGORIES = {'top', 'pants', 'shoes', 'accessories'}
            EXCLUDED_BASE_TYPES = {'bag', 'tights', 'clothing item', 'accessory', 'scarf', 'belt'}

            saved_items = []
            for i, item in enumerate(processed_items, 1):
                try:
                    semantics = item['semantics']
                    category = semantics.get('base_category', 'unknown')
                    base_type = semantics.get('base_type', 'unknown').lower()

                    # Batched analysis omits base_category — derive from base_type via taxonomy
                    if category == 'unknown' and base_type != 'unknown':
                        derived_cat, _ = classify_clothing_item(base_type)
                        if derived_cat:
                            category = derived_cat
                            semantics['base_category'] = category

                    logger.info(f"   Item {i}: category={category}, base_type={base_type}, color={semantics.get('color')}")

                    # Skip items not in allowed categories
                    if category not in ALLOWED_CATEGORIES:
                        logger.info(f"   \u23ed\ufe0f Skipping {category} (not in allowed categories: {ALLOWED_CATEGORIES})")
                        continue

                    # Skip excluded base types (bags, accessories, etc.)
                    if base_type in EXCLUDED_BASE_TYPES:
                        logger.info(f"   \u23ed\ufe0f Skipping {base_type} (excluded type)")
                        continue

                    # Read backend and display images from disk
                    with open(item['backend_path'], 'rb') as f:
                        image_bytes = f.read()
                    with open(item['display_path'], 'rb') as f:
                        display_image_bytes = f.read()

                    # Add to database
                    _, _taxo_sub = classify_clothing_item(semantics.get('base_type', 'unknown'))
                    item_id = self.db.add_item(
                        user_id=self.user_id,
                        category=category,
                        color=semantics.get('color', 'unknown'),
                        style=semantics.get('style', 'casual'),
                        season=semantics.get('season', 'all-season'),
                        material=semantics.get('material', 'cotton'),
                        image_data=image_bytes,
                        display_image_data=display_image_bytes,
                        image_embedding=item['image_embedding'],
                        text_embedding=item['text_embedding'],
                        semantic_data=semantics,
                        layer_position=derive_layer_position(category, _taxo_sub)
                    )

                    saved_items.append({
                        'item_id': item_id,
                        'category': category,
                        'description': semantics.get('description'),
                        'semantic_data': semantics  # Include full semantics for response formatter
                    })

                    logger.info(f"   \u2705 Saved {category} item {item_id} to closet")

                except Exception as e:
                    logger.error(f"Failed to save item to DB: {e}")
                    continue

            if not saved_items:
                return {
                    'response': format_error_response('save_failed'),
                    'data': {'success': False, 'reason': 'save_failed'}
                }

            # 4. Format success response
            response_text = format_closet_action_response('add', True, {
                'items_added': len(saved_items),
                'items': saved_items
            })

            # Set conversation flow to ADDITION
            self.state.set_flow(ConversationFlow.ADDITION)
            logger.info("Set conversation flow to ADDITION")

            # Add proactive suggestion after adding to closet
            response_text = self._add_proactive_hint(response_text, 'addition', {'items': saved_items})

            return {
                'response': response_text,
                'data': {
                    'success': True,
                    'items_added': len(saved_items),
                    'items': saved_items
                }
            }

        except Exception as e:
            logger.error(f"Closet addition failed: {e}", exc_info=True)
            return {
                'response': format_error_response('api_error'),
                'data': {'success': False, 'reason': 'error'}
            }

    async def _handle_closet_removal(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """Handle: "Remove that item from my closet" """
        try:
            item_desc = params.get('seed_item')
            if not isinstance(item_desc, str) or not item_desc:
                item_desc = re.sub(
                    r'^(remove|delete|get rid of|throw away|toss)\s+(my\s+|the\s+|that\s+)?',
                    '', user_input, flags=re.IGNORECASE
                ).strip() or user_input

            resolved = await self._resolve_items_by_name([item_desc])
            item = resolved[0] if resolved else None

            if not item:
                return {
                    'response': format_error_response('item_not_found'),
                    'data': {'success': False, 'reason': 'not_found'}
                }

            item_id = str(item['item_id'])
            current_state = item.get('lifecycle_state', 'ACTIVE')

            if current_state == 'REMOVED':
                return {
                    'response': "That item has already been removed from your closet.",
                    'data': {'success': True, 'item_id': item_id, 'already_removed': True}
                }

            try:
                # Both transitions in a single transaction to avoid OFFBOARDING limbo
                # if the second call fails. State machine: ACTIVE/ARCHIVED -> OFFBOARDING -> REMOVED.
                with self.db.get_connection() as conn:
                    cursor = conn.cursor()
                    if current_state in ('ACTIVE', 'ARCHIVED'):
                        cursor.execute(
                            "UPDATE closet_items SET lifecycle_state = 'OFFBOARDING' WHERE item_id = %s AND user_id = %s",
                            (item_id, self.user_id)
                        )
                    cursor.execute(
                        "UPDATE closet_items SET lifecycle_state = 'REMOVED' WHERE item_id = %s AND user_id = %s",
                        (item_id, self.user_id)
                    )
            except Exception as e:
                logger.warning(f"Lifecycle transition failed for {item_id[:8]}: {e}")
                return {
                    'response': format_closet_action_response('remove', False, None),
                    'data': {'success': False, 'reason': 'transition_error'}
                }

            response_text = format_closet_action_response('remove', True, item)
            return {
                'response': response_text,
                'data': {'success': True, 'item_id': item_id}
            }
        except Exception as e:
            logger.error(f"Closet removal failed: {e}", exc_info=True)
            return {
                'response': format_closet_action_response('remove', False, None),
                'data': {'success': False, 'reason': 'error'}
            }

    async def _handle_item_info_request(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """Handle: "Tell me more about that hoodie" """
        try:
            item_desc = params.get('seed_item')
            if not isinstance(item_desc, str) or not item_desc:
                item_desc = re.sub(
                    r'^(tell me about|what about|info on|details on|describe)\s+(my\s+|the\s+)?',
                    '', user_input, flags=re.IGNORECASE
                ).strip() or user_input

            resolved = await self._resolve_items_by_name([item_desc])
            item = resolved[0] if resolved else None

            if not item:
                return {
                    'response': format_error_response('item_not_found'),
                    'data': None
                }

            response_text = format_item_info_response(item)
            return {
                'response': response_text,
                'data': {
                    'item_id': str(item['item_id']),
                    'item': {
                        'name': item.get('name'),
                        'category': item.get('category'),
                        'color': item.get('color'),
                        'semantic_data': item.get('semantic_data', {}),
                    }
                }
            }
        except Exception as e:
            logger.error(f"Item info request failed: {e}", exc_info=True)
            return {
                'response': format_error_response('api_error'),
                'data': None
            }

    async def _handle_show_closet(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """Handle: "Show me my closet" """

        try:
            # Get user's closet items with images
            items = get_closet_items(
                self.user_id,
                category=params.get('category'),
                include_images=True
            )

            if not items:
                return {
                    'response': format_error_response('no_items'),
                    'data': None
                }

            # Encode images as base64
            for item in items:
                try:
                    # Use display image (JPG with blurred background) for frontend
                    display_image_data = item.get('display_image_data')
                    if display_image_data:
                        item['image_base64'] = base64.b64encode(display_image_data).decode('utf-8')
                        # Remove binary data to keep response clean
                        item.pop('display_image_data', None)
                except Exception as e:
                    logger.warning(f"Could not encode image for item {item['item_id'][:8]}: {e}")

            # Build response
            count = len(items)
            category = params.get('category', 'items')
            response = f"You have {count} {category} in your closet."

            return {
                'response': response,
                'data': {'items': items, 'count': count}
            }

        except Exception as e:
            logger.error(f"Show closet failed: {e}")
            return {
                'response': format_error_response('database_error'),
                'data': None
            }

    @staticmethod
    def _infer_category_from_name(item_name: str) -> Optional[str]:
        """Extract garment category from a natural language item name.

        Uses the clothing taxonomy to map type keywords to canonical categories.
        E.g., "navy blazer" -> "top", "white sneakers" -> "shoes"
        """
        _DEFAULT = ('top', 'tees')  # classify_clothing_item's fallback

        # Try the full name first (handles "dress shoes", "running shoes", etc.)
        result = classify_clothing_item(item_name)
        if result != _DEFAULT:
            return result[0]

        # Try individual words — the garment-type word will classify correctly
        # while color/modifier words ("navy", "white") hit the default
        for word in item_name.strip().split():
            result = classify_clothing_item(word)
            if result != _DEFAULT:
                return result[0]

        return None

    async def _resolve_items_by_name(self, item_names: list) -> list:
        """Resolve user-provided item names to closet items using text embedding similarity.

        Uses category inference to avoid cross-category mismatches
        (e.g., "navy blazer" matching "navy pants" instead of a jacket).
        """
        results = []
        model, processor = load_fashionclip_model()

        for name in item_names:
            text_emb = generate_text_embedding(name, model, processor)
            if text_emb is None:
                results.append(None)
                continue

            # Convert numpy array to Python list for psycopg2 compatibility
            if hasattr(text_emb, 'tolist'):
                text_emb = text_emb.tolist()

            # Infer garment category from the item name
            inferred_cat = self._infer_category_from_name(name)

            # Try category-filtered search first
            if inferred_cat:
                matches = get_matching_items(
                    user_id=self.user_id,
                    target_embedding=text_emb,
                    embedding_type="text",
                    category=inferred_cat,
                    top_k=1,
                    min_similarity=0.3
                )
                if matches:
                    full_item = self.db.get_item(str(matches[0]['item_id']))
                    results.append(full_item)
                    continue

            # Fallback: unfiltered search (no category constraint)
            matches = get_matching_items(
                user_id=self.user_id,
                target_embedding=text_emb,
                embedding_type="text",
                top_k=1,
                min_similarity=0.3
            )

            if matches:
                full_item = self.db.get_item(str(matches[0]['item_id']))
                results.append(full_item)
            else:
                results.append(None)

        return results
