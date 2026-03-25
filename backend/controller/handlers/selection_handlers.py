"""
Selection handler mixin — select previous, reject item, swap, compatibility, improvements.
Covers outfit selection, item rejection/swap, compatibility checks, and complementary search.
"""

import logging
import asyncio
import base64
import numpy as np
from typing import Dict, List, Optional

from controller.response_formatter import (
    format_outfit_generation_response,
    format_complementary_response,
    format_error_response,
)
from controller.session_state import ConversationFlow
from methods.generation import suggest_complementary_items
from methods.retrieval import get_item_by_id, get_closet_items, get_matching_items

logger = logging.getLogger(__name__)


class SelectionHandlersMixin:
    """Mixin providing selection/rejection/complementary handler methods for MiraController."""

    async def _handle_select_previous(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "The first one", "go back to option 2", "the previous suggestion"

        Retrieves a previous outfit from generation history.
        """

        if not self.state.has_active_generation():
            return {
                'response': "I don't have any previous suggestions to go back to. Would you like me to create an outfit for you?",
                'data': None
            }

        # Determine which index to retrieve
        selection_index = params.get('selection_index')

        if selection_index is not None:
            # User specified an index (1-based)
            index = int(selection_index) - 1
        else:
            # "Previous one" or "go back" - get second to last
            index = len(self.state.generation_history) - 2

        # Validate index
        if index < 0:
            return {
                'response': "That was actually the first suggestion. Would you like something different instead?",
                'data': None
            }

        # Retrieve the outfit
        outfit = self.state.get_generation_by_index(index)

        if outfit is None:
            total = len(self.state.generation_history)
            return {
                'response': f"I only have {total} suggestion{'s' if total != 1 else ''} in history. Which one would you like?",
                'data': None
            }

        # Add images to outfit items
        outfit_items = outfit.get('items', [])
        for item in outfit_items:
            try:
                image_data = self.db.get_item_display_image(item['item_id'])
                if image_data:
                    item['image_base64'] = base64.b64encode(image_data).decode('utf-8')
            except Exception as e:
                logger.warning(f"Could not load image for item {item['item_id'][:8]}: {e}")

        # Format response
        ordinal = ['first', 'second', 'third', 'fourth', 'fifth'][index] if index < 5 else f"#{index+1}"
        response_text = f"Here's the {ordinal} suggestion again. "
        response_text += format_outfit_generation_response(
            outfit, modality=self.modality, generation_count=99,  # always minimal for re-show
        )

        # Update current suggestion reference
        self.state.last_suggested_outfit = outfit

        logger.info(f"Retrieved suggestion #{index+1} from history")

        return {
            'response': response_text,
            'data': outfit
        }

    async def _handle_reject_item(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "Not that shirt", "replace the blue shirt with a red one",
                "bring back the blue shirt", "try another shade of blue"

        Enhanced flow:
        1. Color/attribute-specific swap: search closet for matching replacement
        2. Undo support: "bring back the X" restores from swap history
        3. Records each swap for future undo
        """

        # Check if we have an outfit to modify (from generation OR rating)
        current_outfit = self.state.last_suggested_outfit

        # If no last_suggested_outfit, check if we're in generation flow with history
        if not current_outfit and self.state.generation_history:
            current_outfit = self.state.generation_history[-1].get('outfit')

        if not current_outfit:
            # Check if user meant closet removal, not outfit rejection
            _removal_keywords = ('remove', 'delete', 'get rid of', 'toss', 'throw away')
            if any(kw in user_input.lower() for kw in _removal_keywords):
                logger.info(f"[MISROUTE_GUARD] reject_item -> remove_from_closet "
                            f"(no active outfit + removal language): '{user_input[:50]}'")
                return await self._handle_closet_removal(params, user_input, context)
            return {
                'response': "I don't have an active outfit to modify. Would you like me to create one?",
                'data': None
            }

        # If we were in RATING flow, switch back to GENERATION
        if self.state.current_flow != ConversationFlow.GENERATION:
            self.state.set_flow(ConversationFlow.GENERATION, clear_history=False)
            logger.info("Switched from RATING to GENERATION flow for item rejection")

        input_lower = user_input.lower()

        # --- Check for REDO request: "redo", "actually put it back", "nevermind" ---
        redo_keywords = ['redo', 'actually put it back', 'actually i liked', 'nevermind undo']
        is_redo = any(kw in input_lower for kw in redo_keywords)

        if is_redo:
            redo_swap = self.state.pop_redo()
            if redo_swap:
                return await self._apply_item_swap(
                    current_outfit, redo_swap['category'],
                    redo_swap['new_item_id'], redo_swap['new_item_name'],
                    is_undo=False,  # This is a forward action, not another undo
                )

        # --- Check for UNDO request: "bring back the blue", "undo", "go back" ---
        undo_keywords = ['bring back', 'undo', 'revert', 'go back to the', 'put back the', 'restore']
        is_undo = any(kw in input_lower for kw in undo_keywords)

        if is_undo and self.state.item_swap_history:
            # Try to find which category to undo
            undo_category = self._infer_rejected_category(params, input_lower)
            if undo_category:
                swap = self.state.get_last_swap_for_category(undo_category)
            else:
                # Undo most recent swap
                swap = self.state.item_swap_history[-1] if self.state.item_swap_history else None

            if swap:
                return await self._apply_item_swap(
                    current_outfit, swap['category'],
                    swap['old_item_id'], swap['old_item_name'],
                    is_undo=True
                )

        # --- Normal reject/swap flow ---
        rejected_category = self._infer_rejected_category(params, input_lower)

        if not rejected_category:
            return {
                'response': "Which item would you like me to change? The top, pants, or shoes?",
                'data': {'awaiting': 'rejected_category'}
            }

        # Find the rejected item in current outfit.
        # For accessories, match by item_type/base_type to distinguish belt vs. sunglasses.
        rejected_item = None
        if rejected_category == 'accessories':
            # Try to match the specific accessory type the user mentioned
            for item in current_outfit.get('items', []):
                if item.get('category') != 'accessories':
                    continue
                item_type = (item.get('item_type') or '').lower()
                base_type = ((item.get('semantic_data') or {}).get('base_type') or '').lower()
                if any(kw in input_lower for kw in [item_type, base_type] if kw):
                    rejected_item = item
                    break
            # Fallback: if no specific match, take the first accessory
            if not rejected_item:
                for item in current_outfit.get('items', []):
                    if item.get('category') == 'accessories':
                        rejected_item = item
                        break
        else:
            for item in current_outfit.get('items', []):
                if item.get('category') == rejected_category:
                    rejected_item = item
                    break

        if not rejected_item:
            return {
                'response': f"I don't see a {rejected_category} in the current outfit to swap.",
                'data': None
            }

        # Extract color/attribute hint for targeted search
        desired_color = params.get('color')

        # If user specified a color, try to find a matching item in closet
        if desired_color:
            candidates = get_closet_items(
                user_id=self.user_id,
                category=rejected_category,
                color=desired_color,
                limit=5,
            )
            # Exclude the rejected item and any previously rejected items
            excluded = set(self.state.get_rejected_item_ids())
            excluded.add(rejected_item.get('item_id'))
            candidates = [c for c in candidates if c.get('item_id') not in excluded]

            if candidates:
                replacement = candidates[0]
                return await self._apply_item_swap(
                    current_outfit, rejected_category,
                    replacement['item_id'],
                    replacement.get('name', f"{desired_color} {rejected_category}"),
                    old_item=rejected_item,
                )

            # No exact match — fall through to regeneration with hint
            logger.info(f"No {desired_color} {rejected_category} found, falling back to regeneration")

        # --- Fast reject: swap from stored candidates without re-retrieving ---
        candidates = self.state.last_generation_candidates
        if candidates and rejected_item:
            slot = rejected_item.get('layer_position', '')
            # Derive slot from category if layer_position missing
            if not slot:
                from services.clothing_taxonomy import CATEGORY_LAYER_DEFAULTS
                slot = CATEGORY_LAYER_DEFAULTS.get(rejected_item.get('category', ''), '')
            slot_candidates = candidates.get(slot, [])
            current_ids = {it.get('item_id') for it in current_outfit.get('items', [])}
            excluded = set(self.state.get_rejected_item_ids())
            excluded.add(rejected_item.get('item_id'))

            # Find best alternative that isn't current or excluded
            alternatives = [c for c in slot_candidates
                            if c.get('item_id') not in current_ids
                            and c.get('item_id') not in excluded]

            if alternatives:
                # Pick the highest-scoring alternative (guard against None scores)
                replacement = max(alternatives, key=lambda c: c.get('composite_score') or 0)
                logger.info(f"[FAST_REJECT] Swapping {rejected_category} slot '{slot}': "
                            f"{rejected_item.get('item_id', '?')[:8]} -> {replacement['item_id'][:8]}")

                # Derive display name — semantic_data may nest under 'semantics'
                _sem = replacement.get('semantic_data') or {}
                _inner_sem = _sem.get('semantics') or {}
                _name = (
                    _sem.get('display_name')
                    or _inner_sem.get('display_name')
                    or _inner_sem.get('base_type')
                    or f"{replacement.get('color', '')} {rejected_category}".strip()
                    or rejected_category
                )
                return await self._apply_item_swap(
                    current_outfit, rejected_category,
                    replacement['item_id'],
                    _name,
                    old_item=rejected_item,
                )

            logger.info(f"[FAST_REJECT] No alternatives in stored candidates for slot '{slot}', falling through")

        # Mark the item as rejected and regenerate
        if rejected_item:
            self.state.reject_current_outfit([rejected_item.get('item_id')])
            logger.info(f"Rejected {rejected_category}: {rejected_item.get('name', rejected_item.get('item_id'))}")

        # Pass color hint through to regeneration
        if desired_color and 'color' not in params:
            params['color'] = desired_color

        return await self._handle_refine_outfit(params, user_input, context)

    def _infer_rejected_category(self, params: Dict, input_lower: str) -> Optional[str]:
        """Infer which item category the user is referring to."""
        rejected_category = params.get('rejected_category')
        if rejected_category:
            return rejected_category

        category_keywords = {
            'top': ['shirt', 'top', 'hoodie', 'sweater', 'blouse', 'tee', 't-shirt', 'polo'],
            'pants': ['pants', 'jeans', 'trousers', 'shorts', 'bottoms', 'chinos', 'slacks'],
            'shoes': ['shoes', 'sneakers', 'boots', 'footwear', 'heels', 'sandals', 'loafers', 'flats'],
            'dress': ['dress', 'gown', 'romper', 'jumpsuit'],
            'skirt': ['skirt'],
            'outerwear': ['coat', 'jacket', 'blazer', 'cardigan', 'parka', 'vest'],
            'bag': ['bag', 'handbag', 'purse', 'tote', 'clutch', 'backpack', 'sling bag'],
            'accessories': ['accessory', 'accessories', 'hat', 'cap', 'scarf', 'belt', 'watch',
                            'jewelry', 'necklace', 'earring', 'bracelet', 'ring', 'tie',
                            'glasses', 'sunglasses'],
        }

        for category, keywords in category_keywords.items():
            if any(kw in input_lower for kw in keywords):
                return category
        return None

    async def _apply_item_swap(
        self,
        current_outfit: Dict,
        category: str,
        new_item_id: str,
        new_item_name: str,
        old_item: Optional[Dict] = None,
        is_undo: bool = False,
    ) -> Dict:
        """
        Swap a single item in the current outfit and return the updated outfit.
        Records the swap for undo capability.
        """
        # Find the old item if not provided
        if not old_item:
            for item in current_outfit.get('items', []):
                if item.get('category') == category:
                    old_item = item
                    break

        # Fetch the replacement item by ID
        try:
            replacement = get_item_by_id(new_item_id, include_image=True)
        except Exception as e:
            logger.warning(f"[swap_item] get_item_by_id({new_item_id}) raised unexpectedly: {e}")
            replacement = None

        if not replacement:
            return {
                'response': f"I couldn't find that item in your closet. Want me to try a different {category}?",
                'data': None
            }

        # Build updated outfit
        updated_items = []
        for item in current_outfit.get('items', []):
            if item.get('category') == category and item.get('item_id') == (old_item.get('item_id') if old_item else None):
                # Swap this item
                new_entry = {
                    'item_id': replacement.get('item_id'),
                    'category': replacement.get('category', category),
                    'name': replacement.get('name', new_item_name),
                    'color': replacement.get('color'),
                    'style': replacement.get('style'),
                    'semantic_data': replacement.get('semantic_data', {}),
                    'layer_position': replacement.get('layer_position'),
                    'role': 'suggested',
                }
                # Add display image if available
                if replacement.get('display_image_data'):
                    img_data = replacement['display_image_data']
                    if isinstance(img_data, (bytes, memoryview)):
                        new_entry['image_base64'] = base64.b64encode(bytes(img_data)).decode('utf-8')
                updated_items.append(new_entry)
            else:
                updated_items.append(item)

        updated_outfit = {**current_outfit, 'items': updated_items}

        # Record swap (undo pushes to redo stack, normal swap clears it)
        if old_item:
            self.state.record_item_swap(
                category=category,
                old_item_id=old_item.get('item_id', ''),
                new_item_id=new_item_id,
                old_item_name=old_item.get('name', ''),
                new_item_name=new_item_name,
                is_undo=is_undo,
            )

        # Update session state
        self.state.last_suggested_outfit = updated_outfit
        self.state.add_to_generation_history(updated_outfit, {'swap': True, 'category': category})

        old_name = (old_item.get('name') or old_item.get('semantic_data', {}).get('display_name') or category) if old_item else category
        new_name = replacement.get('name') or replacement.get('semantic_data', {}).get('display_name') or new_item_name or category
        if is_undo:
            response_text = f"Done \u2014 I brought back the {old_name}. How's this version?"
        else:
            response_text = f"Swapped the {old_name} for your {new_name}. What do you think?"

        return {
            'response': response_text,
            'data': {
                'outfit': updated_outfit,
                'swapped_item': {
                    'category': category,
                    'old': old_name,
                    'new': new_name,
                },
            }
        }

    async def _handle_improvement_suggestions(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "What would you change?"

        Uses rating from context if available, otherwise rates first.
        """

        # Check if rating was just done
        if 'rate_outfit' in context and context['rate_outfit']['data']:
            rating_data = context['rate_outfit']['data']
        elif self.state.last_rating:
            rating_data = self.state.last_rating
        else:
            # Need to rate first
            rating_result = await self._handle_outfit_rating(params, user_input, context)
            rating_data = rating_result['data']

        if not rating_data:
            return {
                'response': format_error_response('no_frame'),
                'data': None
            }

        # Extract improvements
        improvements = rating_data.get('improvements', [])

        if not improvements:
            return {
                'response': "This outfit looks great as is! I don't have any major suggestions.",
                'data': improvements
            }

        # Format suggestions
        response = "To improve it, I'd suggest: " + "; ".join(improvements[:2]) + "."

        return {
            'response': response,
            'data': improvements
        }

    async def _handle_complementary_search(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "What goes well with this?" or "What goes well with my black pants?"

        Workflow (Frame-First):
        1. Check if frame exists -> process frame (Scenario 1)
        2. If no frame -> search closet (Scenario 2 - fallback)
        3. Call suggest_complementary_items()
        4. Format response
        """

        try:
            seed_item_desc = params.get('seed_item', '')
            seed_color = params.get('color')
            seed_category = params.get('category')  # Category of the seed item

            # Determine target category for complementary items
            # If seed is pants -> find top, and vice versa
            target_category = None
            if seed_category == 'pants':
                target_category = 'top'
            elif seed_category == 'top':
                target_category = 'pants'

            # SCENARIO 1: Frame exists - analyze what user is holding/wearing
            if self.state.current_frame and not self.state.is_frame_stale():
                logger.info("Using frame for complementary search (Scenario 1 - BATCHED)")

                # Step 1: BATCHED ANALYSIS - Single API call
                batched_analysis = await self._analyze_frame_batched(self.state.current_frame)
                image_type = batched_analysis.get('image_type', 'worn')
                logger.info(f"Batched analysis: type={image_type}, items={batched_analysis.get('item_count', 0)}")

                # Step 2: Process based on type (using pre-computed data)
                if image_type == "handheld" or image_type == "laid_flat":
                    processed_items = await self._process_handheld_item_batched(
                        self.state.current_frame,
                        batched_analysis
                    )
                else:  # worn
                    processed_items = await self._process_worn_items_batched(
                        self.state.current_frame,
                        batched_analysis
                    )

                if not processed_items:
                    return {
                        'response': "I'm having trouble seeing the item clearly. Can you adjust the camera?",
                        'data': None
                    }

                # Step 3: SEED SELECTION (deterministic, not just "first item")
                seed_scope = params.get('seed_scope', 'item')
                semantic_warning = False

                if seed_scope == "outfit":
                    # Multi-seed: use all major garments (exclude accessories AND target category)
                    major_items = [i for i in processed_items
                                  if i['semantics'].get('category') in ['top', 'pants', 'dress', 'outerwear']]

                    # CRITICAL: Exclude target category from seed (avoid bias)
                    # "Pants for this outfit" should seed from top/jacket, not existing pants
                    if target_category:
                        major_items = [i for i in major_items
                                      if i['semantics'].get('category') != target_category]

                    if not major_items:
                        # Fallback: use all processed items if filter removed everything
                        major_items = processed_items

                    # Compute combined embedding with normalization
                    seed_embeddings = []
                    for item in major_items:
                        emb = np.array(item['image_embedding'])
                        # L2 normalize each embedding
                        emb = emb / (np.linalg.norm(emb) + 1e-8)
                        seed_embeddings.append(emb)

                    # Weighted average (equal weights for now; could use bbox_area * confidence)
                    combined_embedding = np.mean(seed_embeddings, axis=0)
                    # L2 normalize final vector
                    combined_embedding = combined_embedding / (np.linalg.norm(combined_embedding) + 1e-8)

                    seed_item = {'image_embedding': combined_embedding.tolist()}
                    seed_type = None  # Don't pass "outfit" - use None for multi-seed
                    logger.info(f"Using outfit seed: {len(major_items)} items combined (excluding {target_category})")

                    # Check if any items had parsing failures
                    if any(i['semantics'].get('_parsing_failed') for i in major_items):
                        semantic_warning = True
                else:
                    # Single-seed: pick best matching item using policy
                    seed_item = self._select_seed_item(processed_items, seed_item_desc, seed_category)
                    seed_type = seed_item['semantics'].get('category', 'top')

                    # Check for parsing failures
                    if seed_item.get('semantics', {}).get('_parsing_failed'):
                        # Check if we have a usable embedding despite parsing failure
                        if 'image_embedding' not in seed_item or not seed_item['image_embedding']:
                            return {
                                'response': "I'm having trouble analyzing the item. Try re-centering it in the frame or ensuring good lighting.",
                                'data': None
                            }
                        # We have embedding - proceed but warn user
                        logger.warning("Proceeding with recommendation despite semantic parsing failure")
                        semantic_warning = True

                    logger.info(f"Using frame item: {seed_type} - {seed_item['semantics'].get('display_name')}")

                # Extract seed embedding
                seed_embedding = seed_item['image_embedding']
                seed_item_category = seed_item.get('semantics', {}).get('category', 'top') if seed_scope == 'item' else None
                seed_tone = seed_item.get('semantics', {}).get('tone', 'neutral') if seed_scope == 'item' else 'neutral'

                # Determine target category if not already set
                if not target_category:
                    if seed_item_category:  # Single item seed
                        if seed_item_category == 'pants':
                            target_category = 'top'
                        elif seed_item_category == 'top':
                            target_category = 'pants'
                    # For outfit-level (seed_item_category is None), target_category stays None
                    # This finds items that match the overall vibe

                # Step 5: Call complementary search with embedding
                result = await asyncio.to_thread(
                    suggest_complementary_items,
                    seed_embedding=seed_embedding,
                    seed_category=seed_item_category,
                    seed_tone=seed_tone,
                    user_id=self.user_id,
                    category=target_category,
                    top_k=3,
                )

            # SCENARIO 2: No frame - fall back to database search
            else:
                logger.info("No frame available, searching closet (Scenario 2 - fallback)")

                items = get_closet_items(
                    user_id=self.user_id,
                    category=seed_category,
                    color=seed_color
                )

                if not items:
                    # Try without color filter
                    if seed_color:
                        items = get_closet_items(
                            user_id=self.user_id,
                            category=seed_category
                        )

                    if not items:
                        return {
                            'response': f"I don't see any {seed_item_desc} in your closet. Would you like to add some?",
                            'data': None
                        }

                # Use first matching item as seed
                seed_item_id = items[0]['item_id']
                logger.info(f"Found seed item in closet: {seed_item_id[:8]}... ({items[0].get('color')} {items[0].get('category')})")

                # Call complementary search with item_id
                result = await asyncio.to_thread(
                    suggest_complementary_items,
                    seed_item_id=seed_item_id,
                    category=target_category,
                    top_k=3,
                )

            # Check for errors
            if 'error' in result:
                return {
                    'response': result['error'],
                    'data': None
                }

            # Add images to suggestions
            suggestions = result.get('suggestions', [])
            for item in suggestions:
                try:
                    # Fetch display image for frontend (JPG with blurred background)
                    image_data = self.db.get_item_display_image(item['item_id'])
                    if image_data:
                        item['image_base64'] = base64.b64encode(image_data).decode('utf-8')
                    else:
                        logger.warning(f"No display image found for suggestion {item['item_id'][:8]}")
                except Exception as e:
                    logger.warning(f"Could not load image for suggestion {item['item_id'][:8]}: {e}")

            # Format response
            response_text = format_complementary_response(result)

            # Store in state
            self.state.last_suggested_items = suggestions

            # Set conversation flow to SEARCH
            self.state.set_flow(ConversationFlow.SEARCH)
            logger.info("Set conversation flow to SEARCH")

            return {
                'response': response_text,
                'data': result
            }

        except Exception as e:
            logger.error(f"Complementary search failed: {e}", exc_info=True)
            return {
                'response': format_error_response('api_error'),
                'data': None
            }

    async def _handle_check_compatibility(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """Handle: 'Do my navy blazer and white sneakers go together?' """
        try:
            item_names = params.get('item_names', [])

            if len(item_names) < 2:
                return {
                    'response': "I'd need at least two items to check compatibility. Which pieces are you thinking about?",
                    'data': None
                }

            # Resolve item names to closet items
            resolved = await self._resolve_items_by_name(item_names[:2])

            item_a = resolved[0]
            item_b = resolved[1]

            if not item_a:
                return {
                    'response': f"I couldn't find \"{item_names[0]}\" in your closet. Could you describe it differently?",
                    'data': None
                }
            if not item_b:
                return {
                    'response': f"I couldn't find \"{item_names[1]}\" in your closet. Could you describe it differently?",
                    'data': None
                }

            # Query compatibility graph
            from services.compatibility import get_edge_explanation
            explanation = get_edge_explanation(
                str(item_a['item_id']),
                str(item_b['item_id']),
                self.user_id,
                self.db
            )

            # Build item display names
            item_a_name = item_a.get('name') or f"{item_a.get('color', '')} {item_a.get('category', '')}".strip()
            item_b_name = item_b.get('name') or f"{item_b.get('color', '')} {item_b.get('category', '')}".strip()

            score = explanation.get('composite_score', 0)
            reasons = explanation.get('reasons', [])

            if reasons:
                reasons_text = ". ".join(reasons[:2])
            else:
                reasons_text = "I don't have enough data on this pairing yet"

            # Format natural response based on score
            if score >= 0.7:
                verdict = f"Your {item_a_name} and {item_b_name} are a great match! {reasons_text}."
            elif score >= 0.5:
                verdict = f"Your {item_a_name} and {item_b_name} work reasonably well together. {reasons_text}."
            elif score > 0:
                verdict = f"Your {item_a_name} and {item_b_name} might clash a bit. {reasons_text}."
            else:
                verdict = f"I don't have compatibility data for your {item_a_name} and {item_b_name} yet. Try wearing them together and I'll learn!"

            # Encode images for frontend
            items_data = []
            for item in [item_a, item_b]:
                item_copy = dict(item)
                display_img = item_copy.get('display_image_data')
                if display_img:
                    item_copy['image_base64'] = base64.b64encode(display_img).decode('utf-8')
                    item_copy.pop('display_image_data', None)
                item_copy.pop('image_data', None)
                item_copy.pop('image_embedding', None)
                item_copy.pop('text_embedding', None)
                items_data.append(item_copy)

            return {
                'response': verdict,
                'data': {
                    'compatibility': explanation,
                    'items': items_data
                }
            }

        except Exception as e:
            logger.error(f"Check compatibility handler failed: {e}")
            return {
                'response': "I had trouble checking that pairing. Could you try describing the items again?",
                'data': None
            }
