"""
Chat handler mixin — general chat, small talk, fashion questions, unclear, wardrobe analytics.
Covers general conversation, fashion Q&A, and wardrobe analytics.
"""

import base64
import logging
import random

from controller.intent_classifier import classify_chat_type
from controller.response_formatter import (
    format_general_chat_response,
)
from methods.retrieval import get_closet_items

logger = logging.getLogger(__name__)


class ChatHandlersMixin:
    """Mixin providing chat/question handler methods for MiraController."""

    async def _handle_general_chat(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: Greetings, thanks, casual conversation"""

        chat_type = classify_chat_type(user_input)

        # For simple greetings/thanks/goodbye, use quick hardcoded responses
        # These are so common that LLM would be overkill
        quick_responses = {
            "greeting": "Hey! What are we working on today?",
            "goodbye": "See you! Your closet's not going anywhere.",
        }

        if chat_type in quick_responses:
            return {"response": quick_responses[chat_type], "data": None}

        # For thanks, confirmations, and unknown - use LLM for natural response
        from controller.eura_persona import get_system_prompt

        coaching_ctx = await self._build_coaching_context(user_input)
        system_msg = get_system_prompt(
            "general_chat",
            self.modality,
            user_context_block=self._get_taste_context_block(),
            coaching_context=coaching_ctx,
        )
        user_msg = (
            f'The user just said: "{user_input[:2000]}"\n\n'
            "Respond naturally and briefly (1 sentence max).\n"
            "- If they're saying thanks: acknowledge warmly\n"
            "- If they're confirming (yes, ok, sure): acknowledge and ask what's next\n"
            "- Otherwise: respond and keep it fashion-related if relevant\n\n"
            "Your response (1 sentence only):"
        )

        try:
            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=50,
                temperature=0.7,
                system_message=system_msg,
            )
            # analyze_with_text returns {"response": content} for non-JSON
            if isinstance(result, dict):
                response_text = result.get("response", str(result))
            else:
                response_text = str(result)
            response_text = response_text.strip().strip('"')
        except Exception as e:
            logger.warning(f"LLM failed for general_chat, using fallback: {e}")
            response_text = format_general_chat_response(chat_type)

        return {"response": response_text, "data": None}

    async def _handle_small_talk(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: Casual conversation, emotional sharing, personal updates"""

        try:
            # Use OpenAI for empathetic, context-aware responses
            from controller.eura_persona import get_system_prompt

            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "small_talk",
                self.modality,
                user_context_block=self._get_taste_context_block(),
                coaching_context=coaching_ctx,
            )
            user_msg = (
                f'The user just said: "{user_input[:2000]}"\n\n'
                "Respond warmly and empathetically. Keep it brief (1-2 sentences). "
                "If appropriate, gently connect to fashion/style, but prioritize being supportive.\n\n"
                "Your response:"
            )

            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=100,
                temperature=0.7,
                system_message=system_msg,
            )

            response_text = result.get("response", "I hear you. Want to talk style or just hang?")

            return {"response": response_text, "data": None}

        except Exception as e:
            logger.error(f"Small talk handler failed: {e}")
            # Fallback response
            return {"response": "I hear you. Want to talk style or just hang?", "data": None}

    async def _handle_fashion_question(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: General fashion questions, styling advice, fashion knowledge — with closet awareness"""

        try:
            # Skip expensive closet queries for generic fashion questions
            # that don't reference the user's wardrobe
            input_lower = user_input.lower()
            input_words = set(input_lower.split())
            needs_closet = bool(
                input_words & {"my", "mine", "closet", "wardrobe", "own", "outfit", "wear", "wearing"}
            ) or any(
                phrase in input_lower
                for phrase in (
                    "i own",
                    "i bought",
                    "i wear",
                    "my clothes",
                    "my items",
                    "i have",
                    "i got",
                    "pair with",
                    "go with",
                    "match with",
                    "style my",
                    "dress for",
                    "what to wear",
                    "what should i wear",
                )
            )

            # Build closet context for personalized answers
            closet_context = ""
            if not needs_closet:
                logger.info("Skipping closet context for generic fashion question")
            else:
                try:
                    from collections import Counter

                    from services.compatibility import get_connectivity_stats, get_orphan_items

                    items = get_closet_items(self.user_id)
                    if items:
                        # Category breakdown
                        categories = Counter(item.get("category", "unknown") for item in items)
                        cat_summary = ", ".join(f"{count} {cat}" for cat, count in categories.most_common(6))

                        # Top colors
                        colors = Counter(item.get("color", "").lower() for item in items if item.get("color"))
                        color_summary = ", ".join(color for color, _ in colors.most_common(5))

                        # Graph stats
                        stats = get_connectivity_stats(self.user_id, self.db)
                        avg_compat = stats.get("avg_score", 0)

                        # Orphan items (hard to pair)
                        orphan_ids = get_orphan_items(self.user_id, self.db, threshold=0.3)
                        orphan_items = self.db.get_items_batch(orphan_ids) if orphan_ids else {}
                        orphan_desc = (
                            ", ".join(
                                f"{item.get('name') or (item.get('color', '') + ' ' + item.get('category', '')).strip()}"
                                for item in list(orphan_items.values())[:3]
                            )
                            if orphan_items
                            else "none identified"
                        )

                        closet_context = f"""
The user's closet has {len(items)} items: {cat_summary}.
Top colors: {color_summary}.
Average item compatibility: {avg_compat:.0%}.
Hard-to-pair items: {orphan_desc}.
"""
                except Exception as e:
                    logger.warning(f"Could not build closet context for fashion question: {e}")

            # Use OpenAI to answer with closet context
            from controller.eura_persona import get_system_prompt

            # Prepend taste context before closet context so priority frame
            # sits closer to the identity block
            taste_block = self._get_taste_context_block()
            combined_context = (taste_block + "\n\n" + closet_context).strip() if taste_block else closet_context
            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "fashion_question",
                self.modality,
                user_context_block=combined_context,
                coaching_context=coaching_ctx,
            )
            if needs_closet:
                user_msg = (
                    f'The user asked: "{user_input[:2000]}"\n\n'
                    "Provide helpful, accurate fashion advice. Be conversational and concise (2-4 sentences). "
                    "Focus on practical, actionable tips.\n"
                    "When relevant, reference what's actually in their closet \u2014 suggest pairings with items they own, or note gaps they could fill.\n"
                    "Do NOT list their entire closet contents back. Only mention specific items if directly relevant.\n\n"
                    "Your response:"
                )
            else:
                user_msg = (
                    f'The user asked: "{user_input[:2000]}"\n\n'
                    "Provide helpful, accurate fashion advice. Be conversational and concise (2-4 sentences). "
                    "Focus on practical, actionable tips.\n\n"
                    "Your response:"
                )

            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=250,
                temperature=0.7,
                system_message=system_msg,
            )

            response_text = result.get(
                "response", "Good question \u2014 can you give me a bit more detail so I can be specific?"
            )

            return {"response": response_text, "data": {"question": user_input}}

        except Exception as e:
            logger.error(f"Fashion question handler failed: {e}")
            # Fallback response
            return {
                "response": "Good question \u2014 can you give me a bit more detail so I can be specific?",
                "data": None,
            }

    async def _handle_unclear_request(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: Cannot understand what user wants - ABSOLUTE LAST RESORT.

        Two modes:
        1. Genuinely unclear (garbled speech, fragments): ask to repeat
        2. Off-topic (cookie recipes, math, non-fashion): deflect warmly
        Users should NEVER hear silence. Always return something.
        """
        input_lower = user_input.lower().strip()

        # Detect obviously off-topic requests and deflect warmly
        off_topic_signals = [
            "recipe", "math", "code", "programming", "homework",
            "weather forecast", "news", "stocks", "sports score",
            "translate", "calculate", "write me a",
        ]
        if any(sig in input_lower for sig in off_topic_signals):
            deflections = [
                "Ha, I'm better with outfits than that. What are you getting dressed for?",
                "That's a bit outside my lane! I'm all about style. What are you wearing today?",
                "I'll leave that to someone else — want to talk outfits instead?",
            ]
            return {"response": random.choice(deflections), "data": None}

        # Genuinely unclear — ask to rephrase, stay warm
        responses = [
            "I didn't quite catch that — what are you working on?",
            "Say that again for me? I want to make sure I get it right.",
            "Hmm, I missed that. What can I help you with?",
        ]
        return {"response": random.choice(responses), "data": None}

    async def _handle_wardrobe_analytics(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: 'What are my most versatile pieces?'"""
        try:
            from services.compatibility import get_most_versatile_items

            # Get top versatile items from graph
            versatile = get_most_versatile_items(self.user_id, self.db, k=5)

            if not versatile:
                return {
                    "response": "I don't have enough data yet to identify your most versatile pieces. Keep building outfits and I'll learn which pieces work best!",
                    "data": None,
                }

            # Build response
            items_data = []
            item_descriptions = []

            for i, item in enumerate(versatile, 1):
                name = item.get("name") or f"{item.get('color', '')} {item.get('category', '')}".strip()
                edge_count = item.get("_edge_count", 0)
                avg_score = item.get("_avg_compatibility", 0)

                item_descriptions.append(f"{name} \u2014 pairs with {edge_count} items")

                # Encode image for frontend
                from utils.image_utils import get_image_bytes_from_item

                item_copy = dict(item)
                # Prefer S3 URL, fall back to DB blob
                display_img = get_image_bytes_from_item(item_copy)
                if display_img:
                    item_copy["image_base64"] = base64.b64encode(display_img).decode("utf-8")
                    item_copy.pop("display_image_data", None)
                item_copy.pop("image_data", None)
                item_copy.pop("image_embedding", None)
                item_copy.pop("text_embedding", None)
                items_data.append(item_copy)

            # Natural voice-friendly response
            top_name = (
                versatile[0].get("name")
                or f"{versatile[0].get('color', '')} {versatile[0].get('category', '')}".strip()
            )
            response = f"Your most versatile piece is your {top_name}! Here are your top {len(versatile)} wardrobe workhorses: {', '.join(item_descriptions)}."

            return {
                "response": response,
                "data": {"items": items_data, "count": len(items_data), "analytics_type": "versatile_pieces"},
            }

        except Exception as e:
            logger.error(f"Wardrobe analytics handler failed: {e}")
            return {"response": "I had trouble analyzing your wardrobe. Let me try again later!", "data": None}
