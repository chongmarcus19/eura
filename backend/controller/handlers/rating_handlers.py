"""
Rating handler mixin — outfit analysis and rating.
Covers photo-based and item-based outfit scoring.
"""

import logging
from typing import Dict

from controller.response_formatter import (
    format_rating_response,
    format_error_response,
    select_reasoning_tier,
)
from controller.session_state import ConversationFlow
from methods.rating import score_outfit_from_photo

logger = logging.getLogger(__name__)


class RatingHandlersMixin:
    """Mixin providing rating/analysis handler methods for MiraController."""

    async def _handle_outfit_analysis(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "How do I look?" / "What do you think?" - Conversational feedback using
        the structured rating pipeline but without explicit numeric score in voice.

        Delegates to the same score_outfit_from_photo() pipeline as _handle_outfit_rating
        so that analysis gets structured reasoning (reasons, teaching, fix). The voice
        output omits the explicit "X out of 10" since the user asked conversationally.
        The score is still available in the data dict for the mobile app.
        """

        # Check for frame
        if not self.state.current_frame or self.state.is_frame_stale():
            return {
                'response': format_error_response('no_frame'),
                'data': None
            }

        try:
            # Get context from params or state
            occasion = params.get('occasion', self.state.context.get('occasion', 'casual'))
            season = params.get('season', self.state.context.get('season', 'current'))
            weather = params.get('weather', self.state.context.get('weather', 'mild'))

            # Check for comparison intent
            comparison_keywords = ['match', 'compare', 'like this', 'similar to', 'versus', 'vs', 'fit this', 'work for', 'vibe']
            should_compare = any(kw in user_input.lower() for kw in comparison_keywords)

            # Get usable references if comparison requested
            references = None
            if should_compare and self.state.has_references():
                references = self.state.get_usable_references('outfit_comparison')
                if not references:
                    references = self.state.get_usable_references('vibe_matching')
                if not references:
                    references = self.state.reference_images[:1]

                if references:
                    logger.info(f"Using reference for conversational analysis")

            # Fetch user profile for personalized rating
            await self._ensure_user_profile_cached()
            user_profile = self._get_cached_user_profile()

            # Use the same structured rating pipeline
            score_result = await score_outfit_from_photo(
                image_data=self.state.current_frame,
                occasion=occasion,
                season=season,
                weather=weather,
                reference_images=references,
                comparison_mode=should_compare,
                user_profile=user_profile,
            )

            # Compute reasoning tier — same logic as rating, but count both intents
            why_keywords = ['why', 'explain', 'teach', 'how come', 'tell me more']
            user_asked_why = any(kw in user_input.lower() for kw in why_keywords)
            from datetime import datetime as _dt
            _now = _dt.now()
            rating_entries = [
                entry for entry in self.state.conversation_history
                if any(i in entry.get('intents', []) for i in ('rate_outfit', 'analyze_outfit'))
            ]
            session_rating_count = len(rating_entries)
            recent_ratings = sum(
                1 for entry in rating_entries
                if isinstance(entry.get('timestamp'), _dt)
                and (_now - entry['timestamp']).total_seconds() < 300
            )
            tier = select_reasoning_tier(
                score=score_result.get('score', 5),
                recent_rating_count=recent_ratings,
                user_asked_why=user_asked_why,
                session_rating_count=session_rating_count,
            )

            # Format response — analysis_mode omits explicit numeric score from voice
            response_text = format_rating_response(score_result, tier=tier, analysis_mode=True)

            # Store in state for follow-ups
            self.state.last_rating = {
                **score_result,
                'frame_data': self.state.current_frame
            }

            # Set conversation flow to RATING
            self.state.set_flow(ConversationFlow.RATING)
            logger.info("Set conversation flow to RATING (via analysis)")

            # Add proactive suggestion based on score
            response_text = self._add_proactive_hint(response_text, 'rating', score_result)

            return {
                'response': response_text,
                'data': score_result
            }

        except Exception as e:
            logger.error(f"Outfit analysis failed: {e}", exc_info=True)
            return {
                'response': format_error_response('api_error'),
                'data': None
            }

    async def _handle_outfit_rating(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "Rate my outfit" - Explicit numerical rating request

        Workflow:
        1. Check for camera frame
        2. Check for comparison intent and references
        3. Call score_outfit_from_photo() with or without references
        4. Format response with score
        5. Store in state
        """

        # Check for frame
        if not self.state.current_frame or self.state.is_frame_stale():
            return {
                'response': format_error_response('no_frame'),
                'data': None
            }

        try:
            # Get context from params or state
            occasion = params.get('occasion', self.state.context.get('occasion', 'casual'))
            season = params.get('season', self.state.context.get('season', 'current'))
            weather = params.get('weather', self.state.context.get('weather', 'mild'))

            # NEW: Check for comparison intent
            comparison_keywords = ['match', 'compare', 'like this', 'similar to', 'versus', 'vs', 'against', 'fit this', 'work for this']
            should_compare = any(kw in user_input.lower() for kw in comparison_keywords)

            # NEW: Get usable references if comparison requested
            references = None
            if should_compare and self.state.has_references():
                references = self.state.get_usable_references('outfit_comparison')
                if not references:
                    # Try other use cases
                    references = self.state.get_usable_references('vibe_matching')

                if references:
                    logger.info(f"Using {len(references)} reference(s) for comparison")

            # Fetch user profile for personalized rating (includes Pinterest style preferences)
            user_profile = self.db.get_user(self.user_id)
            if user_profile:
                # Add style preferences from user_style_dna table
                style_data = self.db.get_user_style_preferences(self.user_id)
                if style_data:
                    user_profile['style_preferences'] = style_data.get('style_preferences', {})
                    user_profile['color_preferences'] = style_data.get('color_preferences', {})
                    logger.info(f"Including user style preferences in rating")
                else:
                    user_profile['style_preferences'] = {}
                    user_profile['color_preferences'] = {}

            # Call rating method
            score_result = await score_outfit_from_photo(
                image_data=self.state.current_frame,
                occasion=occasion,
                season=season,
                weather=weather,
                reference_images=references,
                comparison_mode=should_compare,
                user_profile=user_profile,
            )

            # Compute reasoning tier based on score, session velocity, and user intent
            why_keywords = ['why', 'explain', 'teach', 'how come', 'tell me more']
            user_asked_why = any(kw in user_input.lower() for kw in why_keywords)
            from datetime import datetime as _dt
            _now = _dt.now()
            rating_entries = [
                entry for entry in self.state.conversation_history
                if any(i in entry.get('intents', []) for i in ('rate_outfit', 'analyze_outfit'))
            ]
            session_rating_count = len(rating_entries)
            recent_ratings = sum(
                1 for entry in rating_entries
                if isinstance(entry.get('timestamp'), _dt)
                and (_now - entry['timestamp']).total_seconds() < 300  # last 5 min
            )
            tier = select_reasoning_tier(
                score=score_result.get('score', 5),
                recent_rating_count=recent_ratings,
                user_asked_why=user_asked_why,
                session_rating_count=session_rating_count,
            )

            # Format response with tier-based depth
            response_text = format_rating_response(score_result, tier=tier)

            # Store in state for follow-ups
            self.state.last_rating = {
                **score_result,
                'frame_data': self.state.current_frame
            }

            # Set conversation flow to RATING
            self.state.set_flow(ConversationFlow.RATING)
            logger.info("Set conversation flow to RATING")

            # Add proactive suggestion based on score
            response_text = self._add_proactive_hint(response_text, 'rating', score_result)

            return {
                'response': response_text,
                'data': score_result
            }

        except Exception as e:
            logger.error(f"Outfit rating failed: {e}", exc_info=True)
            return {
                'response': format_error_response('api_error'),
                'data': None
            }
