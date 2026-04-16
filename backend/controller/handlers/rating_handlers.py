"""
Rating handler mixin — outfit analysis and rating.
Covers photo-based and item-based outfit scoring.
"""

import logging
from datetime import datetime

from controller.constants import RATING_COMPARISON_KEYWORDS
from controller.response_formatter import (
    format_error_response,
    format_rating_response,
    select_reasoning_tier,
)
from controller.session_state import ConversationFlow
from methods.rating import score_outfit_from_photo

logger = logging.getLogger(__name__)

_WHY_KEYWORDS = ("why", "explain", "teach", "how come", "tell me more")


class RatingHandlersMixin:
    """Mixin providing rating/analysis handler methods for MiraController."""

    async def _handle_outfit_analysis(self, params: dict, user_input: str, context: dict) -> dict:
        """
        Handle: "How do I look?" / "What do you think?" — conversational feedback.
        Uses the structured rating pipeline but omits explicit numeric score in voice.
        """
        return await self._rate_or_analyze_outfit(params, user_input, analysis_mode=True)

    async def _handle_outfit_rating(self, params: dict, user_input: str, context: dict) -> dict:
        """
        Handle: "Rate my outfit" — explicit numerical rating request.
        """
        return await self._rate_or_analyze_outfit(params, user_input, analysis_mode=False)

    async def _rate_or_analyze_outfit(
        self,
        params: dict,
        user_input: str,
        analysis_mode: bool,
    ) -> dict:
        """Shared core for outfit analysis and rating.

        analysis_mode=True  → omits explicit "X out of 10" from voice output
        analysis_mode=False → includes numeric score
        """
        # Frame availability check:
        # - No frame at all: either blind-coach (Voice Mode) or surface the no-frame
        #   message (Camera Mode — user opted in, needs to know the frame is missing).
        # - Frame exists but stale: in Camera Mode during active coaching, use it
        #   anyway. Staleness was designed for auto-capture pipelines; a live
        #   coaching session with an available frame shouldn't regress to blind
        #   fallback mid-conversation just because 30s elapsed.
        if not self.state.current_frame:
            if not self.camera_active:
                return await self._coach_rating_blind(user_input, analysis_mode)
            return {"response": format_error_response("no_frame"), "data": None}

        # In Voice Mode, still honor staleness — legacy behavior.
        if not self.camera_active and self.state.is_frame_stale():
            return await self._coach_rating_blind(user_input, analysis_mode)

        try:
            # Occasion resolution for the gate — only USER-PROVIDED signals count.
            # state.context.occasion has a default of "casual" baked in, so
            # treating it as "known" would never trigger the gate. The gate
            # fires only when both the intent classifier AND the FSM lack an
            # occasion the user actually said.
            params_occasion = params.get("occasion")
            fsm_occasion = self.fsm.occasion if self.fsm else None
            user_provided_occasion = params_occasion or fsm_occasion

            if (
                self.camera_active
                and not user_provided_occasion
                and self.fsm is not None
                and not self.fsm.in_session_state.get("rating_occasion_asked")
            ):
                self.fsm.in_session_state["rating_occasion_asked"] = True
                logger.info("Camera Mode rating gate: asking occasion before scoring")
                return await self._ask_rating_occasion_gate(user_input, params, analysis_mode)

            # For scoring, fall back to state.context's "casual" default so the
            # scorer has something to work with. Mirror onto FSM so follow-up
            # reads this session use the same context without re-triggering
            # the gate.
            occasion = user_provided_occasion or self.state.context.get("occasion", "casual")
            if self.fsm is not None and not self.fsm.occasion:
                self.fsm.occasion = occasion

            season = params.get("season", self.state.context.get("season", "current"))
            weather = params.get("weather", self.state.context.get("weather", "mild"))

            # Comparison intent
            should_compare = any(kw in user_input.lower() for kw in RATING_COMPARISON_KEYWORDS)

            references = None
            if should_compare and self.state.has_references():
                references = self.state.get_usable_references("outfit_comparison")
                if not references:
                    references = self.state.get_usable_references("vibe_matching")
                if not references and analysis_mode:
                    references = self.state.reference_images[:1]

                if references:
                    logger.info(f"Using {len(references)} reference(s) for {'analysis' if analysis_mode else 'rating'}")

            # Fetch user profile (cached for session)
            await self._ensure_user_profile_cached()
            user_profile = self._get_cached_user_profile()

            # Inject aesthetic fingerprint (style_dna) from Tier 1 memory so
            # the scorer coaches within the user's register instead of drifting
            # toward a generic "more tailored = better" baseline. The cached
            # user_profile doesn't carry style_dna — it lives on Tier 1 memory.
            if hasattr(self, "_ensure_tier1_loaded"):
                await self._ensure_tier1_loaded()
                tier1 = getattr(self, "_tier1_memory", None) or {}
                aesthetic = tier1.get("aesthetic_fingerprint") or {}
                if aesthetic and user_profile is not None:
                    user_profile = {**user_profile, "style_dna": aesthetic}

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
                entry
                for entry in self.state.conversation_history
                if any(i in entry.get("intents", []) for i in ("rate_outfit", "analyze_outfit"))
            ]
            session_rating_count = len(rating_entries)
            recent_ratings = sum(
                1
                for entry in rating_entries
                if isinstance(entry.get("timestamp"), datetime) and (now - entry["timestamp"]).total_seconds() < 300
            )
            tier = select_reasoning_tier(
                score=score_result.get("score", 5),
                recent_rating_count=recent_ratings,
                user_asked_why=user_asked_why,
                session_rating_count=session_rating_count,
            )

            # Format response — canned template is the fallback, narrate it
            # through the coaching prompt so Camera Mode ratings land in
            # Eura's voice (partial read + one fix + one reaction) instead
            # of the 5-paragraph structured template.
            base_response = format_rating_response(score_result, tier=tier, analysis_mode=analysis_mode)
            # Tell the narration whether the occasion came from the user or was
            # defaulted. When the user provided it (either in this turn's params
            # or established earlier in the session), the response should commit
            # — no qualifying questions.
            occasion_known = bool(user_provided_occasion)
            response_text = await self._narrate_rating_coaching(
                base_response=base_response,
                score_result=score_result,
                user_input=user_input,
                analysis_mode=analysis_mode,
                occasion=occasion,
                occasion_known=occasion_known,
            )

            # Store in state for follow-ups
            self.state.last_rating = {**score_result, "frame_data": self.state.current_frame}

            # Set conversation flow
            self.state.set_flow(ConversationFlow.RATING)
            logger.info(f"Set conversation flow to RATING{' (via analysis)' if analysis_mode else ''}")

            # Voice modality already got a single reaction question from the
            # narration pass. Only text modality needs the canned proactive hint.
            if self.modality != "voice":
                response_text = self._add_proactive_hint(response_text, "rating", score_result)

            return {"response": response_text, "data": score_result}

        except Exception as e:
            label = "analysis" if analysis_mode else "rating"
            logger.error(f"Outfit {label} failed: {e}", exc_info=True)
            return {"response": format_error_response("api_error"), "data": None}

    async def _ask_rating_occasion_gate(
        self, user_input: str, params: dict, analysis_mode: bool
    ) -> dict:
        """Camera-on rating gate: partial read + occasion question.

        Fires ONE lightweight vision identification to name the pieces (no
        scoring), then builds a coaching-voice partial read plus a single
        occasion question. Defers the full scoring until the user provides
        the occasion on the next turn (routed back via clarification).

        Cost: one gpt-4o vision call (~1s) + one persona_llm call (~1s). Full
        scoring is deferred, so total first-turn latency ends up roughly
        comparable to the old unconditional scoring path.
        """
        # Lightweight vision ID — ask for a 1-sentence description, not a score
        try:
            id_result = await self.llm_client.analyze_with_vision_async(
                prompt=(
                    "In ONE short sentence (under 15 words), name the main garments "
                    "visible in this photo and their general fit ('striped tee, "
                    "relaxed shorts'). Do NOT score, critique, or recommend anything. "
                    "Just name what you see."
                ),
                images=[self.state.current_frame],
                max_tokens=60,
                temperature=0.3,
                detail="low",
            )
            piece_summary = (
                id_result.get("response", "") if isinstance(id_result, dict) else str(id_result)
            ).strip().strip('"')
            if not piece_summary or len(piece_summary) < 5:
                piece_summary = "what you've got on"
        except Exception as e:
            logger.warning(f"Rating gate vision ID failed, using generic: {e}")
            piece_summary = "what you've got on"

        # Coaching-voice partial read + ask
        from controller.eura_persona import get_system_prompt

        try:
            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "rating",
                self.modality,
                user_context_block=self._get_taste_context_block(),
                coaching_context=coaching_ctx,
            )
            gate_prompt = (
                f'User said: "{user_input[:400]}"\n'
                f"What you can see: {piece_summary}.\n\n"
                "Give a SHORT partial read (positive, under 15 words — 'clean casual', "
                "'the vibe works', etc.) then ask ONE question: where they're headed / "
                "what the occasion is. Never coach an occasion you don't know — the full "
                "read comes after they answer. No numeric score. 2 sentences max, under 30 words."
            )
            result = await self.persona_llm.analyze_with_text_async(
                prompt=gate_prompt,
                max_tokens=100,
                temperature=0.7,
                system_message=system_msg,
            )
            response_text = (
                result.get("response", "") if isinstance(result, dict) else str(result)
            ).strip().strip('"')
            if not response_text or len(response_text) < 8:
                response_text = f"{piece_summary.capitalize()} — where's this for?"
        except Exception as e:
            logger.warning(f"Rating gate coaching narration failed: {e}")
            response_text = f"{piece_summary.capitalize()} — where's this for?"

        # Stash the gate state so the clarification response routes back to
        # rating (not generation) and preserves analysis_mode.
        self.state.pending_clarification = "rating_occasion"
        self.state.original_request = user_input
        self.state.clarification_context = {
            **params,
            "resume_handler": "rating",
            "resume_analysis_mode": analysis_mode,
        }
        self.state.set_flow(ConversationFlow.RATING)
        return {
            "response": response_text,
            "data": {"awaiting": "rating_occasion", "type": "clarification"},
        }

    async def _narrate_rating_coaching(
        self,
        base_response: str,
        score_result: dict,
        user_input: str,
        analysis_mode: bool,
        occasion: str,
        occasion_known: bool = False,
    ) -> str:
        """Rewrite a structured rating result in Eura's coaching voice.

        The scoring pipeline produces rich structured data (score, verdict,
        reasons, fix, improvements) that format_rating_response stitches into
        a 5-paragraph template. Voice users hear that as a mini-essay instead
        of a friend's read. This helper condenses the structured data into
        1-3 sentences in Eura's voice.

        analysis_mode=True  → no numeric score in the spoken response
        analysis_mode=False → leads with the score, then one-sentence reasoning

        Falls back to base_response (the template) on any error.
        """
        from controller.eura_persona import get_system_prompt

        try:
            score = score_result.get("score", 0)
            verdict = score_result.get("verdict") or score_result.get("reasoning") or ""
            # Pick the single most important fix + the single most important strength
            fix_obj = score_result.get("fix") or {}
            fix_suggestion = fix_obj.get("suggestion") if isinstance(fix_obj, dict) else None
            improvements = score_result.get("improvements") or []
            top_fix = fix_suggestion or (improvements[0] if improvements else "")
            strengths = score_result.get("strengths") or []
            top_strength = strengths[0] if strengths else ""

            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "rating",
                self.modality,
                user_context_block=self._get_taste_context_block(),
                coaching_context=coaching_ctx,
            )

            if analysis_mode:
                length_hint = (
                    "2 short sentences, under 35 words total. NO numeric score. "
                    "One thing that's working + ONE fix + one short reaction question."
                )
                score_line = f"(Internal score: {score}/10 — do NOT mention the number to the user.)"
            else:
                length_hint = (
                    "1-2 short sentences, under 30 words total. Lead with the score "
                    "('Solid 8.' / 'I'd give it a 7.'), one reason, one short reaction question."
                )
                score_line = f"The score to deliver: {score}/10."

            # When the occasion is known, commit to the read. Don't ask qualifying
            # questions about venue details the user didn't ask to be asked — they
            # already told us what this is for.
            if occasion_known:
                length_hint += (
                    " The user ALREADY told you the occasion — do NOT ask a qualifying "
                    "question ('are you getting in the water', 'what time', 'indoors or outdoors'). "
                    "Commit to the read. The reaction question at the end should be about the "
                    "outfit (how's that sit, does that feel right), not about venue details."
                )

            user_msg = (
                f'User said: "{user_input[:400]}"\n'
                f"Occasion context: {occasion}\n\n"
                f"Rating data to translate into Eura's voice:\n"
                f"- {score_line}\n"
                f"- Verdict: {verdict[:300]}\n"
                f"- What's working: {top_strength[:200]}\n"
                f"- The single most important fix: {top_fix[:200]}\n\n"
                f"{length_hint}\n"
                "STRICT RULES:\n"
                "- Never output raw schema labels like 'formality_alignment' or 'silhouette_balance'.\n"
                "- Never say 'what's working here' or 'the weak spot' — those are template leakage.\n"
                "- Operate within the outfit's intent. If it's casual, don't recommend making it more formal "
                "unless the occasion explicitly requires it.\n"
                "- Respond as Eura, plain text, no preamble, no quotes."
            )

            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=140,
                temperature=0.7,
                system_message=system_msg,
            )
            narrated = (
                result.get("response", "") if isinstance(result, dict) else str(result)
            ).strip().strip('"')
            if not narrated or len(narrated) < 10:
                return base_response
            return narrated
        except Exception as e:
            logger.warning(f"Rating coaching narration failed, using template fallback: {e}")
            return base_response

    async def _coach_rating_blind(self, user_input: str, analysis_mode: bool) -> dict:
        """Voice Mode fallback: user asked for a read/rating but we have no frame.

        Runs the request through the coaching prompt so Eura asks naturally
        what the user is wearing — the Voice Mode behavior described in the
        coaching prompt section. Avoids the old hardcoded "step in front of
        the camera" response.
        """
        from controller.eura_persona import get_system_prompt

        coaching_ctx = await self._build_coaching_context(user_input)
        system_msg = get_system_prompt(
            "rating",
            self.modality,
            user_context_block=self._get_taste_context_block(),
            coaching_context=coaching_ctx,
        )
        user_msg = (
            f'The user just said: "{user_input[:2000]}"\n\n'
            "You are in Voice Mode — no camera. The user wants feedback on their outfit "
            "but you can't see it. Ask them to tell you what they're wearing. Be brief "
            f"{'(1 sentence)' if analysis_mode else '(1-2 sentences; no fake score)'}. "
            "Do not mention the camera or apologize for not seeing — just pivot to asking."
        )
        try:
            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=80,
                temperature=0.7,
                system_message=system_msg,
            )
            if isinstance(result, dict):
                response_text = result.get("response", str(result))
            else:
                response_text = str(result)
            response_text = response_text.strip().strip('"')
            # Set conversation flow so follow-ups route correctly
            self.state.set_flow(ConversationFlow.RATING)
            return {"response": response_text, "data": None}
        except Exception as e:
            logger.warning(f"Voice Mode rating coaching failed, using fallback: {e}")
            return {
                "response": "Tell me what you're working with — what have you got on right now?",
                "data": None,
            }
