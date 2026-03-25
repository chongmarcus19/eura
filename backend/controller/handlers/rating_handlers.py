"""
Rating handler mixin — outfit analysis and rating.
Covers photo-based and item-based outfit scoring.
"""

import logging
from datetime import datetime
from typing import Dict

from controller.response_formatter import (
    format_rating_response,
    format_error_response,
    select_reasoning_tier,
)
from controller.session_state import ConversationFlow
from controller.constants import RATING_COMPARISON_KEYWORDS
from methods.rating import score_outfit_from_photo

logger = logging.getLogger(__name__)

_WHY_KEYWORDS = ('why', 'explain', 'teach', 'how come', 'tell me more')


class RatingHandlersMixin:
    """Mixin providing rating/analysis handler methods for MiraController."""

    async def _handle_outfit_analysis(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "How do I look?" / "What do you think?" — conversational feedback.
        Uses the structured rating pipeline but omits explicit numeric score in voice.
        """
        return await self._rate_or_analyze_outfit(params, user_input, analysis_mode=True)

    async def _handle_outfit_rating(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "Rate my outfit" — explicit numerical rating request.
        """
        return await self._rate_or_analyze_outfit(params, user_input, analysis_mode=False)

    async def _rate_or_analyze_outfit(
        self,
        params: Dict,
        user_input: str,
        analysis_mode: bool,
    ) -> Dict:
        """Shared core for outfit analysis and rating.

        analysis_mode=True  → omits explicit "X out of 10" from voice output
        analysis_mode=False → includes numeric score
        """
        if not self.state.current_frame or self.state.is_frame_stale():
            return {
                'response': format_error_response('no_frame'),
                'data': None
            }

        try:
            # Context from params or state
            occasion = params.get('occasion', self.state.context.get('occasion', 'casual'))
            season = params.get('season', self.state.context.get('season', 'current'))
            weather = params.get('weather', self.state.context.get('weather', 'mild'))

            # Comparison intent
            should_compare = any(kw in user_input.lower() for kw in RATING_COMPARISON_KEYWORDS)

            references = None
            if should_compare and self.state.has_references():
                references = self.state.get_usable_references('outfit_comparison')
                if not references:
                    references = self.state.get_usable_references('vibe_matching')
                if not references and analysis_mode:
                    references = self.state.reference_images[:1]

                if references:
                    logger.info(f"Using {len(references)} reference(s) for {'analysis' if analysis_mode else 'rating'}")

            # Fetch user profile (cached for session)
            await self._ensure_user_profile_cached()
            user_profile = self._get_cached_user_profile()

            # Score
            score_result = await score_outfit_from_photo(
                image_data=self.state.current_frame,
                occasion=occasion,
                season=season,
                weather=weather,
                reference_images=references,
                comparison_mode=should_compare,
                user_profile=user_profile,
            )

            # Compute reasoning tier
            user_asked_why = any(kw in user_input.lower() for kw in _WHY_KEYWORDS)
            now = datetime.now()
            rating_entries = [
                entry for entry in self.state.conversation_history
                if any(i in entry.get('intents', []) for i in ('rate_outfit', 'analyze_outfit'))
            ]
            session_rating_count = len(rating_entries)
            recent_ratings = sum(
                1 for entry in rating_entries
                if isinstance(entry.get('timestamp'), datetime)
                and (now - entry['timestamp']).total_seconds() < 300
            )
            tier = select_reasoning_tier(
                score=score_result.get('score', 5),
                recent_rating_count=recent_ratings,
                user_asked_why=user_asked_why,
                session_rating_count=session_rating_count,
            )

            # Format response
            response_text = format_rating_response(score_result, tier=tier, analysis_mode=analysis_mode)

            # Store in state for follow-ups
            self.state.last_rating = {
                **score_result,
                'frame_data': self.state.current_frame
            }

            # Set conversation flow
            self.state.set_flow(ConversationFlow.RATING)
            logger.info(f"Set conversation flow to RATING{' (via analysis)' if analysis_mode else ''}")

            # Add proactive suggestion based on score
            response_text = self._add_proactive_hint(response_text, 'rating', score_result)

            return {
                'response': response_text,
                'data': score_result
            }

        except Exception as e:
            label = "analysis" if analysis_mode else "rating"
            logger.error(f"Outfit {label} failed: {e}", exc_info=True)
            return {
                'response': format_error_response('api_error'),
                'data': None
            }
