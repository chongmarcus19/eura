"""
Clarification mixin — clarifying questions, proactive hints, refinement hints.
Handles missing-param detection, clarifying questions, and response decoration.
"""

import logging
import random

logger = logging.getLogger(__name__)


class ClarificationMixin:
    """Mixin providing clarification and proactive hint methods for MiraController."""

    # Fields that can be clarified with their questions (multiple variants for variety)
    CLARIFIABLE_FIELDS = {
        "voice_mode_vibe": {
            "questions": [
                "What's the vibe — dressed up or keeping it easy?",
                "You leaning more polished or relaxed for this?",
                "Smart casual or laid-back?",
                "What feel are you going for — sharp or chill?",
            ],
            "priority": 0,
        },
        "rating_occasion": {
            # Populated at runtime by the rating gate — the question is the
            # coaching-voice partial read ("Striped tee and shorts — where's
            # this for?"), not a canned template. Defaults here are the
            # fallback when the vision identification fails.
            "questions": [
                "Where's this for?",
                "What's the occasion?",
                "Where you headed?",
            ],
            "priority": 0,
        },
        "rating_venue": {
            # c1 (board #467c): populated at runtime by the venue-clarification gate — the question is
            # the situation stage's own clarifying_question ("casual bar or somewhere with a dress
            # code?"). Defaults here are the fallback if that question is missing.
            "questions": [
                "Where's this for — casual or somewhere with a dress code?",
                "What kind of place are you headed to?",
            ],
            "priority": 0,
        },
        "occasion": {
            "questions": [
                "What's the occasion?",
                "What are you dressing for?",
                "Where are you headed?",
                "What's the vibe you're going for?",
                "Is this for something specific?",
            ],
            "priority": 1,
        },
        "formality": {
            "questions": [
                "Casual or more dressed up?",
                "Something relaxed or put-together?",
                "Low-key or polished?",
            ],
            "priority": 2,
        },
        "weather": {
            "questions": [
                "What's the weather like?",
                "Hot, cold, or in between?",
                "Need layers or keeping it light?",
            ],
            "priority": 3,
        },
    }

    def _needs_clarification(self, params: dict, user_input: str) -> str | None:
        """
        Determine if we need more info before generating outfit.
        Returns the field to clarify, or None if we have enough.

        Strategy:
        1. Skip if user explicitly wants quick response
        2. Check for explicit occasion/weather in params or keywords
        3. Ask for occasion if request lacks clear context
        """
        input_lower = user_input.lower()

        # Check for skip indicators - user wants quick response
        skip_phrases = [
            "just",
            "quick",
            "any",
            "whatever",
            "anything",
            "surprise me",
            "pick something",
            "choose for me",
            "you decide",
            "don't care",
            "up to you",
            "your choice",
        ]
        if any(phrase in input_lower for phrase in skip_phrases):
            logger.debug("Skipping clarification - user wants quick response")
            return None

        # Check what's already provided in params (from intent classifier)
        has_occasion = bool(params.get("occasion"))
        has_weather = bool(params.get("weather"))
        has_formality = bool(params.get("formality"))

        # Specific occasion keywords that indicate clear intent
        # These are strong signals that user knows what they want
        specific_occasion_keywords = {
            "gym": ["gym", "workout", "exercise", "running", "yoga", "sports", "athletic"],
            "work": ["work", "office", "meeting", "interview", "professional", "business", "job"],
            "date": ["date", "romantic", "dinner date", "first date", "impress"],
            "party": ["party", "club", "night out", "going out", "drinks", "celebration", "birthday"],
            "formal": ["formal", "wedding", "gala", "ceremony", "black tie", "cocktail"],
            "outdoor": ["hiking", "camping", "beach", "picnic", "barbecue", "bbq"],
            "travel": ["travel", "airport", "flight", "trip", "vacation"],
        }

        for occasion, keywords in specific_occasion_keywords.items():
            if any(kw in input_lower for kw in keywords):
                has_occasion = True
                params["occasion"] = occasion
                logger.debug(f"Detected specific occasion: {occasion}")
                break

        # Weather keywords
        weather_keywords = {
            "cold": ["cold", "winter", "freezing", "snow", "cozy", "layered", "chilly", "cool weather"],
            "hot": ["hot", "summer", "heat", "sunny", "warm weather", "humid"],
            "rainy": ["rain", "rainy", "wet", "drizzle"],
        }

        for weather, keywords in weather_keywords.items():
            if any(kw in input_lower for kw in keywords):
                has_weather = True
                params["weather"] = weather
                logger.debug(f"Detected weather: {weather}")
                break

        # Formality keywords (NOT occasion - just style preference)
        formality_keywords = {
            "casual": ["casual", "relaxed", "chill", "comfy", "comfortable", "laid back"],
            "smart_casual": ["smart casual", "nice but casual", "put together"],
            "formal": ["formal", "dressy", "elegant", "fancy", "polished"],
        }

        for formality, keywords in formality_keywords.items():
            if any(kw in input_lower for kw in keywords):
                has_formality = True
                params["formality"] = formality
                logger.debug(f"Detected formality: {formality}")
                break

        # Decide if we should ask for clarification
        # Key insight: Having formality alone (e.g., "casual outfit") is NOT enough context
        # We want to know the OCCASION (what are you doing?) not just style preference

        # Count meaningful context signals
        context_signals = 0
        if has_occasion:
            context_signals += 2  # Occasion is most valuable
        if has_weather:
            context_signals += 1
        if has_formality:
            context_signals += 1

        # Check for descriptive details that suggest user has thought about it
        detail_keywords = [
            "for",
            "to",
            "at",
            "with",
            "tonight",
            "today",
            "tomorrow",
            "this weekend",
            "next week",
            "morning",
            "evening",
            "afternoon",
        ]
        has_details = any(kw in input_lower for kw in detail_keywords)
        if has_details:
            context_signals += 1

        # Long detailed requests (10+ words) suggest user has context in mind
        word_count = len(user_input.split())
        if word_count >= 10:
            context_signals += 1
            logger.debug(f"Long request ({word_count} words) - assuming has context")

        logger.debug(
            f"Clarification check: occasion={has_occasion}, weather={has_weather}, "
            f"formality={has_formality}, details={has_details}, signals={context_signals}"
        )

        # Ask for occasion if we don't have enough context
        # Need at least 2 signals OR specific occasion to skip clarification
        if context_signals < 2 and not has_occasion:
            logger.info(f"Request lacks context (signals={context_signals}), asking for occasion")
            return "occasion"

        return None

    def _ask_clarifying_question(self, field: str, original_request: str, params: dict) -> dict:
        """
        Store state and return a clarifying question.
        Randomly selects from question variants for natural variety.
        """
        self.state.pending_clarification = field
        self.state.original_request = original_request
        self.state.clarification_context = params.copy()

        # Pick a random question variant
        questions = self.CLARIFIABLE_FIELDS[field]["questions"]
        question = random.choice(questions)
        logger.info(f"Asking clarifying question for '{field}': {question}")

        return {"response": question, "data": {"awaiting": field, "type": "clarification"}}

    async def _handle_clarification_response(self, user_input: str, params: dict) -> dict:
        """
        Handle user's response to a clarification question.
        Extracts the answer, clears clarification state, and proceeds with generation.
        """
        field = self.state.pending_clarification
        original_request = self.state.original_request
        existing_params = self.state.clarification_context or {}

        logger.info(f"Processing clarification response for '{field}': {user_input}")

        # Parse the response based on what we asked
        if field == "occasion":
            occasion = self._parse_occasion_response(user_input)
            existing_params["occasion"] = occasion
            logger.info(f"Parsed occasion: {occasion}")
        elif field == "formality":
            formality = self._parse_formality_response(user_input)
            existing_params["formality"] = formality
        elif field == "weather":
            weather = self._parse_weather_response(user_input)
            existing_params["weather"] = weather
        elif field == "voice_mode_vibe":
            formality = self._parse_formality_response(user_input)
            existing_params["formality"] = formality
            # Also capture raw text so downstream prompt sees user's phrasing
            existing_params["vibe_note"] = user_input
            logger.info(f"Voice Mode vibe captured: formality={formality}")
        elif field == "rating_occasion":
            occasion = self._parse_occasion_response(user_input)
            existing_params["occasion"] = occasion
            # Persist on FSM so subsequent reads in this session skip the gate
            if self.fsm is not None:
                self.fsm.occasion = occasion
            logger.info(f"Rating occasion captured: {occasion}")
        elif field == "rating_venue":
            # c1 (board #467c): the reasoner asked a venue-formality question because the read was
            # CONDITIONAL for the stated occasion. REFINE the original occasion with the answer
            # (e.g. "a night out" + "a cocktail bar") so the re-warm gate re-runs situation + C for
            # the specific setting — the read stops being conditional and C gives the tailored fix.
            original_occasion = (existing_params.get("occasion") or "casual").strip()
            answer = user_input.strip()
            existing_params["occasion"] = f"{original_occasion} — {answer}" if answer else original_occasion
            if self.fsm is not None:
                self.fsm.occasion = existing_params["occasion"]
            logger.info(f"Rating venue captured -> occasion refined to: {existing_params['occasion']}")

        # Clear clarification state
        self.state.pending_clarification = None
        self.state.original_request = None
        self.state.clarification_context = {}

        # Route to the resuming handler. Default (and legacy) path is
        # outfit generation; the rating gate sets resume_handler="rating".
        resume_handler = existing_params.pop("resume_handler", "generation")
        analysis_mode = existing_params.pop("resume_analysis_mode", True)

        occasion_label = existing_params.get("occasion", "casual")
        enhanced_request = f'{original_request}. Occasion: {occasion_label}. The user specified: "{user_input}"'

        if resume_handler == "rating":
            return await self._rate_or_analyze_outfit(existing_params, enhanced_request, analysis_mode=analysis_mode)
        return await self._handle_outfit_generation(existing_params, enhanced_request, context={})

    async def _handle_fit_preference_response(self, user_input: str) -> dict:
        """
        Handle user's fit preference selection, then resume pending outfit generation.

        Called when pending_clarification == 'fit_preference'. Saves the preference
        to the DB, clears pending state, and re-fires the original generation request.
        Works for both chat (tapped card value) and voice (spoken answer).
        """
        # Parse fit preference from user input
        input_lower = user_input.lower().strip()
        fit_map = {
            "fitted": "fitted",
            "relaxed": "relaxed",
            "oversized": "oversized",
            "depends": "varies",
            "varies": "varies",
            "it depends": "varies",
            "close": "fitted",
            "tight": "fitted",
            "loose": "oversized",
            "comfortable": "relaxed",
            "baggy": "oversized",
        }
        fit_value = "varies"  # default
        for keyword, value in fit_map.items():
            if keyword in input_lower:
                fit_value = value
                break

        logger.info(f"Fit preference selected: {fit_value} (from: '{user_input}')")

        # Save fit preference to user's style preferences
        self.db.update_style_preferences(self.user_id, {"fit_preference": fit_value})

        # Invalidate cached profile so generation re-reads the updated fit_preference
        self._user_profile_cache = None

        # Pull pending generation context from session state
        original_request = self.state.original_request
        pending_context = self.state.clarification_context or {}
        generation_params = pending_context.get("generation_params", {})

        # Clear pending state
        self.state.pending_clarification = None
        self.state.original_request = None
        self.state.clarification_context = {}

        # Re-fire generation with the original prompt
        return await self._handle_outfit_generation(
            generation_params, original_request or "Make me an outfit", context={}
        )

    def _parse_occasion_response(self, response: str) -> str:
        """Parse user's occasion response into a standard category."""
        import re

        response_lower = response.lower()

        # 1) Check for UNAMBIGUOUS CASUAL signals first — a user saying "errands"
        #    or "just hanging out" should never be classified as formal, even
        #    if another keyword fuzzy-matches.
        unambiguous_casual = [
            "errand",
            "errands",
            "hang out",
            "hanging out",
            "around the house",
            "around the neighborhood",
            "grocery",
            "groceries",
            "coffee run",
            "running out",
            "quick trip",
            "lazy",
            "lounging",
            "home",
        ]
        if any(kw in response_lower for kw in unambiguous_casual):
            return "casual"

        # 2) Detect negations so "nothing fancy" / "not formal" / "no dress code"
        #    don't misclassify as formal. Pattern: (not/nothing/no/don't)
        #    within 3 words before a formality keyword.
        formality_words = ("fancy", "formal", "dressy", "elegant", "dressed up")
        negation_pattern = re.compile(
            r"\b(not|no|nothing|don'?t|isn'?t)\b[\s\w]{0,20}\b(" + "|".join(formality_words) + r")\b",
            re.IGNORECASE,
        )
        has_negated_formal = bool(negation_pattern.search(response_lower))

        # 3) Check for formal occasions — but ONLY if no negation applies.
        #    Use word boundaries so "fancy" doesn't match inside "nothing fancy".
        formal_keywords = [
            "interview",
            "wedding",
            "gala",
            "ceremony",
            "funeral",
            "black tie",
            "special event",
            "presentation",
            "client meeting",
            "court",
        ]
        # Formality-adjective keywords only fire when NOT negated
        formality_adjective_keywords = ["formal", "fancy", "elegant", "dressy", "black tie"]

        if any(kw in response_lower for kw in formal_keywords):
            return "formal"
        if not has_negated_formal and any(kw in response_lower for kw in formality_adjective_keywords):
            return "formal"

        occasion_map = {
            "work": ["work", "office", "meeting", "professional", "business"],
            "date": ["date", "romantic", "dinner", "impress", "special someone", "partner"],
            "casual": [
                "casual",
                "chill",
                "relaxed",
                "hangout",
                "nothing special",
                "regular",
                "everyday",
                "normal",
                "mall",
                "shopping",
                "errands",
            ],
            "gym": ["gym", "workout", "exercise", "sports", "running", "active", "fitness"],
            "party": ["party", "club", "going out", "night out", "drinks", "bar", "celebration"],
            "outdoor": ["outdoor", "hike", "hiking", "walk", "park", "outside", "nature", "picnic", "beach"],
        }

        for occasion, keywords in occasion_map.items():
            if any(kw in response_lower for kw in keywords):
                return occasion

        # Default to casual if unclear
        return "casual"

    def _parse_formality_response(self, response: str) -> str:
        """Parse user's formality response."""
        response_lower = response.lower()

        if any(w in response_lower for w in ["formal", "polished", "put-together", "dressy", "fancy"]):
            return "formal"
        elif any(w in response_lower for w in ["smart casual", "neat", "presentable"]):
            return "smart_casual"
        else:
            return "casual"

    def _parse_weather_response(self, response: str) -> str:
        """Parse user's weather response."""
        response_lower = response.lower()

        if any(w in response_lower for w in ["cold", "freezing", "chilly", "winter", "cool"]):
            return "Cold"
        elif any(w in response_lower for w in ["hot", "warm", "summer", "sunny", "humid"]):
            return "Hot"
        else:
            return "Mild"

    def _add_proactive_hint(self, response: str, context_type: str, data: dict = None) -> str:
        """
        Add a proactive follow-up hint to responses.

        Args:
            response: The base response text
            context_type: 'generation', 'rating', or 'addition'
            data: Optional context data (score for rating, items for addition)

        Returns:
            Response with proactive hint appended
        """
        hints = {
            "generation": [
                " Want me to try a different direction, or is this the one?",
                " Say 'something different' if this isn't quite right.",
                " I can swap individual pieces too \u2014 just say the word.",
            ],
            "rating": {
                "high": [  # Score 7+
                    " This is working \u2014 want me to build more outfits with this energy?",
                    " Solid look. Want me to save it?",
                ],
                "medium": [  # Score 4-6
                    " Want me to suggest a few tweaks?",
                    " I've got ideas to push this higher \u2014 want to hear them?",
                ],
                "low": [  # Score 1-3
                    " Want me to put something together that works better?",
                    " Let me build you something from scratch \u2014 I know your closet.",
                ],
            },
            "addition": [
                " Want me to build an outfit around this piece?",
                " I can show you what pairs well with this.",
                " Good addition \u2014 I already see some pairings in your closet.",
            ],
        }

        if context_type == "generation":
            hint = random.choice(hints["generation"])
        elif context_type == "rating" and data:
            score = data.get("score", 5)
            fix = data.get("fix")
            if score >= 7:
                hint = random.choice(hints["rating"]["high"])
            elif score >= 4:
                hint = random.choice(hints["rating"]["medium"])
            else:
                hint = random.choice(hints["rating"]["low"])
        elif context_type == "addition":
            hint = random.choice(hints["addition"])
        else:
            return response  # No hint for unknown context

        return response + hint

    def _add_refinement_hint(self, response: str, iteration: int) -> str:
        """
        Add helpful guidance after multiple refinement attempts.
        Helps users who are stuck find what they want.

        Args:
            response: The base response text
            iteration: Current iteration number (3+ triggers hint)

        Returns:
            Response with refinement hint
        """
        if iteration == 3:
            return (
                response
                + " If this still isn't right, try telling me more about what you're looking for - a specific color, style, or vibe?"
            )
        elif iteration == 4:
            return response + " We've tried a few options. What specifically would make this perfect for you?"
        elif iteration >= 5:
            return response + " Let's start fresh - describe your ideal outfit and I'll find it for you!"

        return response
