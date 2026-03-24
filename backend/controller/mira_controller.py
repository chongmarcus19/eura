"""
Mira Controller - Main orchestration layer.
Handles user interactions, intent classification, workflow execution, and response formatting.
"""

import logging
import asyncio
import async_timeout
import json
import re
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from pathlib import Path
import sys
import numpy as np
import cv2
from utils.perf import PerfTimer, perf_logger
from PIL import Image
import io

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

import random
from controller.session_state import SessionState, ConversationFlow
from controller.intent_classifier import classify_intents, classify_chat_type
from controller.response_formatter import (
    format_rating_response,
    format_outfit_generation_response,
    format_complementary_response,
    format_closet_action_response,
    format_item_info_response,
    format_error_response,
    format_general_chat_response,
    select_reasoning_tier,
)
from controller.response_combiner import combine_responses

# Import methods (your existing code - unchanged)
from methods.rating import score_outfit_from_photo, score_outfit_from_items
from methods.generation import create_outfit, suggest_complementary_items
from methods.retrieval import get_item_by_id, get_closet_items, get_matching_items
from services.clothing_taxonomy import derive_layer_position, classify_clothing_item

# Import CV services
from services.computer_vision import (
    CLIPSegClothingSegmentor,
    FashnSegmentor,
    SegFormerB2Segmentor,
    segment_with_fallback,
    ExtractedItem,
    load_fashionclip_model,
    generate_image_embedding,
    generate_text_embedding
)
from utils.config import get_cv_config, CV_NONWORN_MODEL
from utils.prompt_guard import sanitize_for_prompt

# Import database
from services.storage import ClosetDatabase

# Import LLM services
from services.llm import OpenAIClient

# Import memory model
from api.models import UserMemoryModel

logger = logging.getLogger(__name__)

# Import shared bare-rejection set from canonical source
from methods.rejection_extractor import BARE_REJECTIONS as _BARE_REJECTIONS

# Per-handler execution timeouts (seconds).
# Prevents a single hung handler from consuming the full 90s global timeout.
_HANDLER_TIMEOUTS = {
    'generate_outfit': 45,
    'refine_outfit': 45,
    'select_previous': 10,
    'reject_item': 15,
    'rate_outfit': 20,
    'analyze_outfit': 20,
    'find_complementary': 20,
    'check_compatibility': 15,
    'suggest_improvements': 15,
    'add_to_closet': 15,
    'remove_from_closet': 10,
    'get_item_info': 10,
    'show_closet': 10,
    'wardrobe_analytics': 15,
    'fashion_question': 10,
    'general_chat': 10,
    'small_talk': 10,
    'schedule_outfit': 10,
    'check_schedule': 10,
}  # Default for unlisted handlers (e.g. _handle_unclear_request): 15s


class MiraController:
    """
    Main controller for Mira conversational AI stylist.
    
    Orchestrates:
    - Intent classification (understand user requests)
    - Workflow execution (call appropriate methods)
    - Response formatting (convert data to conversation)
    - Session state management (remember context)
    
    Usage:
        controller = MiraController(user_id="user-123")
        response = await controller.process_user_request("Create a casual outfit")
        print(response)  # "I'd suggest a grey hoodie with black pants..."
    """
    
    def __init__(self, user_id: str, session_id: Optional[str] = None, modality: str = "text"):
        """
        Initialize controller for a user session.

        Args:
            user_id: UUID of the user
            session_id: Optional session ID (generated if not provided)
            modality: "text" (API) or "voice" (LiveKit agent)
        """
        self.user_id = user_id
        self.modality = modality
        # Only pass session_id if explicitly provided
        if session_id:
            self.state = SessionState(user_id=user_id, session_id=session_id)
        else:
            self.state = SessionState(user_id=user_id)
        
        # Initialize CV services (lazy loading for performance)
        self.clipseg = None
        self.clothing_segmentor = None  # Will be FashnSegmentor or SegFormerB2Segmentor
        self.fallback_segmentor = None  # For validation-based fallback
        self._bg_removal_session = None  # rembg session for non-worn items (u2net)
        self._bg_removal_fallback_session = None  # rembg fallback (isnet-general-use)
        self.fashionclip_model = None
        self.fashionclip_processor = None
        
        # Initialize database and LLM clients
        self.db = ClosetDatabase()
        self.llm_client = OpenAIClient()

        # Taste context cache (avoids repeated DB reads within a session)
        self._taste_context_cache: Optional[str] = None
        self._taste_context_loaded_at: Optional[datetime] = None
        self._extraction_turn_counter: int = 0

        # User memory (persistent cross-session)
        self._memory_model = UserMemoryModel(db=self.db)

        session_preview = self.state.session_id[:8] if self.state.session_id else "unknown"
        logger.info(f"Initialized MiraController for user {user_id[:8]}... session {session_preview}...")
    
    # ============================================
    # PUBLIC API - Main Entry Points
    # ============================================
    
    def set_frame(self, frame_bytes: bytes):
        """
        Set the current camera frame for analysis.
        Called by LiveKit agent when processing video frames.
        
        Args:
            frame_bytes: JPEG/PNG encoded image bytes
        """
        self.state.set_frame(frame_bytes)
    
    async def process_user_request(self, user_input: str, return_full_result: bool = False) -> str:
        """
        Main entry point for all text-based user requests.
        Handles single or multiple intents in one request.
        
        Args:
            user_input: What the user said (from voice STT, text chat, etc.)
            return_full_result: If True, returns dict with 'response' and 'data' keys
        
        Returns:
            Text response for TTS or display (or full dict if return_full_result=True)
        
        Examples:
            >>> await controller.process_user_request("Create a casual outfit")
            "I'd suggest a grey hoodie with black pants..."
            
            >>> await controller.process_user_request("Rate this and add to closet")
            "I'd give this a 7/10! And I've saved it to your closet."
        """
        
        logger.info(f"Processing request: {user_input[:100]}")
        
        # Check for duplicate request (within 5 seconds)
        if self.state.is_duplicate_request(user_input, window_seconds=5):
            logger.info("Duplicate request detected, using cached response")
            last_interaction = self.state.get_last_interaction()
            if last_interaction:
                return last_interaction['mira']
        
        # Check for session timeout (15 min inactivity)
        if self.state.is_session_expired(timeout_minutes=15):
            logger.info("Session expired, clearing temporary state")
            self.state.clear_temporary_state()
            # Don't clear conversation history - keep context
        
        # Update activity timestamp
        self.state.touch()

        # Check for outcome signal BEFORE flow timeout
        # (flow timeout resets current_flow to IDLE, which would lose context)
        if self.state.awaiting_outcome:
            self.state.awaiting_outcome_turns += 1

            if self.state.awaiting_outcome_turns > 3:
                # Window expired — clear silently
                self.state.awaiting_outcome = False
                self.state.awaiting_outcome_outfit_id = None
            else:
                outcome = self._check_outcome_signal(user_input)
                if outcome:
                    self.state.awaiting_outcome = False
                    self.state.last_outcome = outcome  # Track for taste observation triggers (1.22)
                    if self.state.awaiting_outcome_outfit_id:
                        await self._log_voice_outcome(
                            self.state.awaiting_outcome_outfit_id, outcome,
                            user_input=user_input
                        )
                    response = self._format_outcome_acknowledgement(outcome)
                    self.state.add_to_history(user_input, response, ['outcome_signal'])
                    if return_full_result:
                        return {'response': response, 'data': {'outcome': outcome}}
                    return response

        # Check for flow timeout (5 min) - reset to IDLE if expired
        flow_was_expired = False
        expired_flow = None
        if self.state.is_flow_expired(timeout_minutes=5):
            expired_flow = self.state.current_flow
            logger.info(f"Flow {expired_flow.value} expired, resetting to IDLE")
            self.state.clear_flow()
            flow_was_expired = True
        
        _req_perf_start = time.monotonic()
        try:
          async with async_timeout.timeout(90):
            # 1. Classify intents (pass flow context for better understanding)
            with PerfTimer("intent_classification", user_id=self.user_id):
                intents = await classify_intents(
                    user_input=user_input,
                    conversation_history=self.state.conversation_history,
                    pending_clarification=self.state.pending_clarification,
                    current_flow=self.state.current_flow.value  # NEW: Pass flow state
                )
            
            # Handle clarification responses specially
            if intents and intents[0]['intent'] == 'clarification_response':
                # Route to outfit generation which handles clarification
                result = await self._handle_outfit_generation(
                    params=intents[0].get('params', {}),
                    user_input=user_input,
                    context={}
                )
                self.state.add_to_history(user_input, result['response'], ['clarification_response'])
                
                # Return full result with data if requested (for images)
                if return_full_result:
                    return result
                return result['response']
            
            # Handle unclear requests
            if not intents or intents[0]['intent'] == 'unclear':
                response = await self._handle_unclear_request({}, user_input, {})
                self.state.add_to_history(user_input, response['response'], ['unclear'])
                return response['response']
            
            # 2. Execute handlers in priority order
            responses = []
            execution_context = {}  # Pass data between handlers
            
            for intent_data in intents:
                try:
                    with PerfTimer("handler_execution", user_id=self.user_id, intent=intent_data['intent']):
                        result = await self._execute_handler(
                            intent=intent_data['intent'],
                            params=intent_data.get('params', {}),
                            user_input=user_input,
                            context=execution_context
                        )

                    responses.append(result)
                    execution_context[intent_data['intent']] = result
                    
                except Exception as e:
                    logger.error(f"Handler failed for {intent_data['intent']}: {e}")
                    error_response = {
                        'response': format_error_response('api_error'),
                        'data': None
                    }
                    responses.append(error_response)
            
            # 3. Combine responses
            if len(responses) == 1:
                final_response = responses[0]['response']
            else:
                with PerfTimer("response_combination", user_id=self.user_id):
                    final_response = await combine_responses(
                        responses=responses,
                        intents=intents,
                        original_request=user_input,
                        conversation_history=self.state.conversation_history
                    )
            
            # 4. Update conversation history
            intent_names = [i['intent'] for i in intents]
            self.state.add_to_history(user_input, final_response, intent_names)

            # 5. Extract taste signals and memories (non-blocking, fire-and-forget)
            asyncio.create_task(self._extract_signals_and_memories(
                user_input=user_input,
                response=final_response,
                intents=intent_names,
            ))

            logger.info(f"Response: {final_response[:100]}...")
            
            # Return full result with data if requested
            if return_full_result:
                return {
                    'response': final_response,
                    'data': responses[0].get('data') if len(responses) == 1 else [r.get('data') for r in responses]
                }
            
            return final_response
            
        except (asyncio.TimeoutError, TimeoutError):
            logger.error("process_user_request timed out after 90s")
            timeout_msg = "Sorry, I'm having trouble right now — can you try that again?"
            if return_full_result:
                return {'response': timeout_msg, 'data': None}
            return timeout_msg
        except Exception as e:
            logger.error(f"Request processing failed: {e}", exc_info=True)
            error_msg = format_error_response('unknown')
            if return_full_result:
                return {'response': error_msg, 'data': None}
            return error_msg
        finally:
            perf_logger.info(json.dumps({
                "op": "process_request_total", "user": self.user_id[:8],
                "ms": round((time.monotonic() - _req_perf_start) * 1000, 1),
            }))

    # ============================================
    # TASTE LEDGER — Extraction, Injection, Outcome
    # ============================================

    def _get_taste_context_block(self) -> str:
        """Load user's taste profile and format for system prompt injection.

        Cached for 5 minutes to avoid repeated DB reads.
        Falls back to "" on any error — taste context is non-critical enrichment.
        """
        now = datetime.now()
        if (self._taste_context_cache is not None
                and self._taste_context_loaded_at
                and (now - self._taste_context_loaded_at).total_seconds() < 300):
            return self._taste_context_cache

        try:
            taste = self.db.get_taste_context(self.user_id) or ""
        except Exception as e:
            logger.warning(f"Taste context load failed (falling back to empty): {e}")
            taste = ""

        # If no taste data yet, check if a Pinterest scan is in progress
        if not taste:
            try:
                from api.models import PinterestConnectionModel
                conn_model = PinterestConnectionModel(db=self.db)
                connection = conn_model.get_connection(self.user_id)
                if connection and connection.get('onboarding_status') == 'scanning':
                    taste = (
                        "I'm currently analyzing this user's Pinterest boards — "
                        "style insights are coming soon. If they ask about their style, "
                        "acknowledge that I'm still learning their preferences from their pins."
                    )
            except Exception as e:
                logger.warning(f"Pinterest scan-status check failed (non-critical): {e}")

        try:
            raw = self._memory_model.get_memory_context_block(self.user_id)
            memory_block = raw if isinstance(raw, str) else ""
        except Exception as e:
            logger.warning(f"Memory context load failed (falling back to empty): {e}")
            memory_block = ""

        parts = [p for p in (taste, memory_block) if p]
        self._taste_context_cache = "\n\n".join(parts)
        self._taste_context_loaded_at = now
        return self._taste_context_cache

    def _get_cached_user_profile(self) -> Optional[Dict]:
        """Return user profile with style preferences, cached for the session.

        Mirrors _get_taste_context_block pattern — loads once, reused across turns.
        Profile doesn't change within a session (no user-facing edit flow).

        Sync method: first call hits DB (~100ms), subsequent calls return cache.
        Use ensure_user_profile_cached() on the async path to pre-warm before
        sync callers (e.g. _try_fast_refine) need it.
        """
        if not hasattr(self, '_user_profile_cache') or self._user_profile_cache is None:
            user = self.db.get_user(self.user_id)
            if user:
                style_data = self.db.get_user_style_preferences(self.user_id)
                if style_data:
                    user['style_preferences'] = style_data.get('style_preferences', {})
                    user['color_preferences'] = style_data.get('color_preferences', {})
                else:
                    user['style_preferences'] = {}
                    user['color_preferences'] = {}
            self._user_profile_cache = user
        return self._user_profile_cache

    async def _ensure_user_profile_cached(self):
        """Pre-warm user profile cache from the async path.
        Call early in generation/rating handlers so sync callers get a cache hit.
        """
        if not hasattr(self, '_user_profile_cache') or self._user_profile_cache is None:
            await asyncio.to_thread(self._get_cached_user_profile)

    def _build_taste_observation(self) -> Optional[str]:
        """Generate a taste observation to append to outfit response, if conditions met.

        Capped to 1 per session via SessionState.surfaced_observations.
        Only uses data available without get_taste_context() (full trigger system
        deferred to 2.25).

        Two triggers:
        1. Positive outcome acknowledgment — zero-dependency, keyed off last_outcome
        2. Avoided colors from user_style_dna — requires 3+ logged outcomes as
           minimum-evidence threshold to avoid confident-sounding observations
           from sparse data.
        """
        # Trigger 1: Positive outcome acknowledgment
        if self.state.last_outcome in ('wore', 'saved'):
            if self.state.should_surface_observation('positive_outcome_ack'):
                self.state.mark_observation_surfaced('positive_outcome_ack')
                return "Good to know — I'll keep leaning that way."

        # Trigger 2: Avoided colors from user_style_dna (if available)
        # Minimum-evidence threshold: 3+ extracted signals (item_count) before
        # surfacing taste observations — avoids confident-sounding observations
        # from sparse data.
        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT color_preferences, item_count "
                    "FROM user_style_dna WHERE user_id = %s",
                    (self.user_id,)
                )
                row = cursor.fetchone()
            if row and (row.get('item_count') or 0) >= 3:
                colors = row.get('color_preferences') or {}
                if isinstance(colors, dict):
                    avoided = colors.get('avoids', [])
                    if isinstance(avoided, list) and avoided and self.state.should_surface_observation('avoided_color'):
                        self.state.mark_observation_surfaced('avoided_color')
                        return f"I noticed you don't gravitate toward {avoided[0]}, so I steered clear."
        except Exception as e:
            logger.warning(f"[TASTE_OBS] Style DNA query failed (non-blocking): {e}")

        # Clear last_outcome after consumption — prevents stale outcome from
        # re-triggering if observation cap is raised in future (2.25)
        self.state.last_outcome = None

        return None

    async def _extract_signals_and_memories(self, user_input: str, response: str, intents: list):
        """Extract taste signals AND memories in a single LLM call.

        Unified from separate _extract_taste_signals + _extract_memories.
        Runs every 3 style-relevant turns. Uses GPT-4o-mini.
        Non-blocking — failure doesn't affect user response.
        """
        try:
            if len(self.state.conversation_history) < 2:
                return

            # Skip for non-style intents
            non_style_intents = {'general_chat', 'unclear', 'small_talk'}
            if all(i in non_style_intents for i in intents):
                return

            # Unified debounce: every 3 style-relevant turns
            self._extraction_turn_counter += 1
            if self._extraction_turn_counter % 3 != 0:
                return

            recent_history = self.state.conversation_history[-3:]
            conversation_text = sanitize_for_prompt("\n".join([
                f"User: {ex['user']}\nEura: {ex['mira']}"
                for ex in recent_history
            ]), max_len=4000)

            extraction_prompt = (
                "Given this conversation between a user and their fashion stylist Eura, "
                "extract TWO things:\n\n"
                "1. **taste_signals**: Style preferences the USER EXPLICITLY STATED.\n"
                "   RULES:\n"
                "   - ONLY extract preferences the user directly expressed "
                '("I love earth tones", "I hate pastels", "I prefer relaxed fits").\n'
                "   - Do NOT infer preferences from occasion requests. "
                '"Make me a work outfit" does NOT mean "prefers formal clothing."\n'
                "   - Do NOT infer preferences from what Eura suggested.\n"
                "   - If contradicting a previous preference, treat as replacement.\n\n"
                "2. **memories**: Persistent facts worth remembering across sessions.\n"
                "   Types:\n"
                '   - "preference": Style preferences ("I love oversized fits")\n'
                '   - "event": Upcoming events with dates ("My wedding is June 15th")\n'
                '   - "fact": Personal facts relevant to styling ("I work in finance")\n'
                '   - "feedback": Reaction to suggestions ("Too formal for me")\n'
                "   Extract ONLY things the USER explicitly stated. Do NOT infer.\n\n"
                f"CONVERSATION:\n{conversation_text}\n\n"
                "Return JSON:\n"
                "{\n"
                '  "taste_signals": {\n'
                '    "color_preferences": {"gravitates_toward": [...], "avoids": [...]},\n'
                '    "silhouette_preferences": [...],\n'
                '    "dislikes_constraints": {"items": [...], "attributes": [...], "stated_reasons": {}},\n'
                '    "formality_range": {"low": "...", "high": "..."},\n'
                '    "style_notes": "one-sentence summary"\n'
                "  },\n"
                '  "memories": [\n'
                '    {"type": "preference|event|fact|feedback", "content": "...", '
                '"metadata": {"event_date": "YYYY-MM-DD"}}\n'
                "  ]\n"
                "}\n\n"
                "Omit taste_signals fields with no evidence. "
                "metadata.event_date is ONLY for event type with a specific date. "
                "Return empty objects/arrays if no signal found."
            )

            result = await self.llm_client.analyze_with_text_async(
                prompt=extraction_prompt,
                max_tokens=500,
                temperature=0.2,
                model="gpt-4o-mini",
                response_format={"type": "json_object"},
            )

            if not isinstance(result, dict):
                return

            # --- Process taste signals ---
            taste = result.get("taste_signals", {})
            if isinstance(taste, dict):
                taste = {k: v for k, v in taste.items() if v}

                _DICT_FIELDS = {'color_preferences', 'dislikes_constraints', 'formality_range'}
                for field in _DICT_FIELDS:
                    if field in taste and not isinstance(taste[field], dict):
                        logger.warning(f"Dropping malformed extraction field {field}: expected dict")
                        del taste[field]

                if taste:
                    self.db.upsert_taste_extraction(self.user_id, taste)
                    self._taste_context_cache = None
                    logger.info(
                        f"Extracted taste signals for user {self.user_id[:8]}: "
                        f"{list(taste.keys())}"
                    )

            # --- Process memories ---
            memories_raw = result.get("memories", [])
            if isinstance(memories_raw, dict):
                memories_raw = []
            elif not isinstance(memories_raw, list):
                memories_raw = []

            saved_count = 0
            for mem in memories_raw:
                if not isinstance(mem, dict):
                    continue
                mem_type = mem.get("type", "")
                content = mem.get("content", "").strip()
                if not content or mem_type not in UserMemoryModel.VALID_TYPES:
                    continue

                metadata = mem.get("metadata") if isinstance(mem.get("metadata"), dict) else None
                try:
                    self._memory_model.add_memory(
                        user_id=self.user_id,
                        memory_type=mem_type,
                        content=content,
                        source="conversation",
                        confidence=0.8,
                        metadata=metadata,
                    )
                    saved_count += 1
                except Exception as e:
                    logger.warning(f"Failed to save memory: {e}")

            if saved_count:
                self._taste_context_cache = None
                logger.info(
                    f"Extracted {saved_count} memories for user {self.user_id[:8]}"
                )

        except Exception as e:
            logger.warning(f"Signals+memories extraction failed (non-blocking): {e}")

    def _check_outcome_signal(self, user_input: str) -> Optional[str]:
        """Check if user input is an outcome signal (wore/pass/save).

        Gates on awaiting_outcome flag ONLY, not current_flow.
        Uses word-boundary regex to avoid substring false positives
        (e.g. "pass" must not match "passionflower").
        """
        if not self.state.awaiting_outcome:
            return None

        lower = user_input.lower().strip()

        # Strong positive signals (word-boundary matched)
        strong_positive = [
            r"i'd wear", r"wear it", r"wore it", r"wore that",
            r"love it", r"save it", r"keep it", r"i'd keep",
            r"i'd rock that", r"yes definitely", r"absolutely",
            r"that'?s? (the one|perfect|great)", r"i('d| would) (pick|choose) that",
        ]
        if any(re.search(rf'\b{p}\b', lower) for p in strong_positive):
            return 'saved'

        # Strong negative signals (word-boundary matched)
        strong_negative = [
            r"pass", r"not for me", r"skip", r"don't like",
            r"no way", r"hard no", r"next", r"not (that|this) one",
            r"didn't (wear|like)", r"never wore",
        ]
        if any(re.search(rf'\b{n}\b', lower) for n in strong_negative):
            return 'rejected'

        # Weak signals — only match for very short inputs (< 4 words)
        words = lower.split()
        if len(words) <= 3:
            if lower in ('yes', 'yeah', 'yep', 'yup', 'sure', 'perfect', 'love', 'kept', 'wore'):
                return 'saved'
            if lower in ('no', 'nah', 'nope', 'meh', 'skip', 'pass'):
                return 'rejected'

        return None

    def _format_outcome_acknowledgement(self, outcome: str) -> str:
        """Brief acknowledgement in Eura's voice after outcome recorded."""
        if outcome == 'saved':
            return "Noted \u2014 I'll keep that style direction in mind for next time."
        return "Got it. I'll adjust. Want me to try something different?"

    async def _log_voice_outcome(self, outfit_id: str, outcome: str,
                                 user_input: str = ""):
        """Log outcome from voice flow. Non-blocking.

        Skips DB persistence for non-persisted outfit IDs (generated_* placeholders)
        since they have no FK-backed row in the outfits table.

        For rejections with reason text, fires async extraction to capture
        rejection signals for the Taste Ledger.
        """
        # Invalidate taste cache IMMEDIATELY (synchronous) so the next
        # generation won't use stale pre-rejection data, even if extraction
        # hasn't completed yet.
        self._taste_context_cache = None

        is_generated = not outfit_id or outfit_id.startswith("generated_")
        if is_generated:
            logger.info(f"Skipping outcome persistence for non-persisted outfit: {outfit_id}")
        else:
            try:
                self.db.insert_outcome(self.user_id, outfit_id, outcome)
                self.db.rebuild_outcomes_summary(self.user_id)
            except Exception as e:
                logger.warning(f"Voice outcome logging failed (non-blocking): {e}")

        # Fire-and-forget rejection extraction for rejections with reason text
        if (outcome == 'rejected' and user_input
                and user_input.lower().strip() not in _BARE_REJECTIONS):
            rejection_context = self._get_rejection_context(user_input)
            asyncio.create_task(self._extract_and_store_rejection(
                outfit_id, user_input, rejection_context, is_generated
            ))

    def _get_rejection_context(self, user_input: str) -> dict:
        """Get outfit context for rejection extraction without changing outcome signal API."""
        context = {"raw_input": user_input}

        # Use session state for generated outfit context (most voice outfits are generated)
        if self.state.last_suggested_outfit:
            outfit = self.state.last_suggested_outfit
            context["outfit_items"] = outfit.get("items", [])
            context["occasion"] = outfit.get("occasion", "")
        elif hasattr(self.state, 'current_session_context'):
            session_ctx = getattr(self.state, 'current_session_context', None)
            if isinstance(session_ctx, dict):
                context["occasion"] = session_ctx.get("occasion", "")

        return context

    async def _extract_and_store_rejection(self, outfit_id: str, user_input: str,
                                            rejection_context: dict,
                                            is_generated: bool = False):
        """Fire-and-forget extraction — runs after response is sent."""
        try:
            from methods.rejection_extractor import (
                extract_rejection_reason, CONFIDENCE_TASTE_WRITE_THRESHOLD,
                CONFIDENCE_AUDIT_ONLY_FLOOR,
            )

            taste_str = self.db.get_taste_context(self.user_id)

            rejection_data = await extract_rejection_reason(
                self.llm_client, user_input,
                outfit_context=rejection_context,
                existing_taste=taste_str
            )

            if not rejection_data or rejection_data.get("confidence", 0) == 0.0:
                return

            confidence = rejection_data.get("confidence", 0)

            # Store structured rejection in DB only above audit floor
            if not is_generated and confidence >= CONFIDENCE_AUDIT_ONLY_FLOOR:
                self.db.update_outcome_rejection_reason(
                    self.user_id, outfit_id, rejection_data
                )

            # Upsert taste signals only above confidence threshold
            if (confidence >= CONFIDENCE_TASTE_WRITE_THRESHOLD
                    and rejection_data.get("taste_signals")):
                self.db.upsert_taste_extraction(
                    self.user_id, rejection_data["taste_signals"]
                )
                # Invalidate again after new data lands
                self._taste_context_cache = None

            logger.info(
                f"Rejection extraction complete: categories={rejection_data.get('categories')}, "
                f"confidence={rejection_data.get('confidence')}"
            )
        except Exception as e:
            logger.warning(f"Rejection extraction failed (non-fatal): {e}")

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
            from PIL import Image
            import io
            
            img = Image.fromarray(frame)
            buffer = io.BytesIO()
            img.save(buffer, format='JPEG')
            frame_bytes = buffer.getvalue()
            
            # Store in state
            self.state.update_frame(frame_bytes)
            logger.debug("Updated frame in state")
            
        except Exception as e:
            logger.error(f"Frame processing failed: {e}")
    
    async def add_reference_image(self, image_bytes: bytes) -> Dict:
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
                'message': str  # User-friendly feedback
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
            
            image_type = classification['type']
            confidence = classification['confidence']
            usable_for = classification['usable_for']
            description = classification['description']
            
            # Step 2: Store in session memory
            self.state.add_reference_image(
                image_data=image_bytes,
                image_type=image_type,
                confidence=confidence,
                usable_for=usable_for,
                description=description
            )
            
            # Step 3: Generate user feedback message
            if image_type == 'unknown' or confidence < 0.3:
                message = "I'm not sure how to use this image for fashion advice. Try uploading outfits, clothing items, or style inspiration."
                success = False
            else:
                # Generate helpful message based on type
                type_messages = {
                    'outfit': f"Added outfit reference: {description}. I can compare your outfits to this!",
                    'item': f"Added clothing item reference: {description}. I can help you find similar items.",
                    'inspiration': f"Added style inspiration: {description}. I can match this vibe with your closet!",
                    'location': f"Added location reference: {description}. I can help you dress for this destination!"
                }
                message = type_messages.get(image_type, f"Added reference: {description}")
                success = True
            
            ref_count = len(self.state.reference_images)
            if ref_count > 1:
                message += f" (Total references: {ref_count}/{self.state.MAX_REFERENCES})"
            
            logger.info(f"✓ Reference added: {image_type} ({confidence:.2f}) - {description}")
            
            return {
                'success': success,
                'type': image_type,
                'confidence': confidence,
                'usable_for': usable_for,
                'description': description,
                'message': message,
                'reference_count': ref_count
            }
            
        except Exception as e:
            logger.error(f"Failed to add reference image: {e}", exc_info=True)
            return {
                'success': False,
                'type': 'unknown',
                'confidence': 0.0,
                'usable_for': [],
                'description': 'error processing image',
                'message': f"Sorry, I couldn't process that image: {str(e)}"
            }
    
    async def add_item_from_upload(self, image_bytes: bytes) -> Dict:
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
        try:
            logger.info("Processing uploaded image for closet (BATCHED)...")
            
            # Step 1: BATCHED ANALYSIS - Single API call
            batched_analysis = await self._analyze_frame_batched(image_bytes)
            image_type = batched_analysis.get('image_type', 'worn')
            logger.info(f"Batched analysis: type={image_type}, items={batched_analysis.get('item_count', 0)}")
            
            # Step 2: Route to appropriate pipeline (using pre-computed data)
            # Jewelry: handheld/laid_flat only (CLIPSeg). Worn jewelry silently ignored.
            # Hats: FASHN handles both worn and handheld (dedicated FASHN_HAT class).
            JEWELRY_TYPES = {'necklace', 'rings', 'bracelet', 'watch', 'jewelry', 'earrings', 'ring', 'chain'}
            detected_types = {item.get('base_type', '').lower() for item in batched_analysis.get('items_detected', [])}
            is_jewelry_only = detected_types and detected_types.issubset(JEWELRY_TYPES)

            if is_jewelry_only and image_type == "worn":
                # Worn photo with ONLY jewelry visible (e.g. close-up wrist watch shot)
                # Route to CLIPSeg since FASHN can't segment small accessories
                logger.info("🔄 Worn jewelry-only detected — routing to CLIPSeg pipeline for extraction")
                processed_items = await self._process_handheld_item_batched(image_bytes, batched_analysis)
            elif is_jewelry_only and (image_type == "handheld" or image_type == "laid_flat"):
                # Handheld jewelry → CLIPSeg (text-guided, good for small items)
                logger.info(f"Using CLIPSeg pipeline for {image_type} jewelry")
                processed_items = await self._process_handheld_item_batched(image_bytes, batched_analysis)
            elif image_type == "handheld" or image_type == "laid_flat":
                # Non-worn clothing → bg-removal if enabled, else FASHN
                if CV_NONWORN_MODEL:
                    logger.info(f"Using rembg ({CV_NONWORN_MODEL}) for {image_type} item")
                    processed_items = await self._process_nonworn_item_bg_removal(image_bytes, batched_analysis)
                else:
                    logger.info(f"Using FASHN pipeline for {image_type} item (batched)")
                    processed_items = await self._process_handheld_item_batched(image_bytes, batched_analysis)
            else:
                # Worn → FASHN extracts clothing + hats (jewelry silently skipped)
                logger.info("Using FASHN pipeline for worn items (batched)")
                processed_items = await self._process_worn_items_batched(image_bytes, batched_analysis)
            
            if not processed_items:
                return {
                    'response': "I couldn't isolate the clothing item in that photo. "
                                "Try holding it up against a plain background, or take "
                                "the photo from a bit further back.",
                    'data': None,
                    'error': 'segmentation_failed'
                }
            
            # Step 3: Save ALL items (for worn items, this includes top + pants)
            # Filter: Only allow tops, pants/bottoms, shoes, and accessories (hats, jewelry)
            ALLOWED_CATEGORIES = {'top', 'pants', 'shoes', 'accessories'}
            EXCLUDED_BASE_TYPES = {'bag', 'tights', 'clothing item', 'accessory', 'scarf', 'belt'}

            from PIL import Image
            import io

            saved_items = []
            logger.info(f"Saving {len(processed_items)} items to closet...")

            for item in processed_items:
                category = item['semantics'].get('base_category', 'unknown')
                base_type = item['semantics'].get('base_type', 'unknown').lower()

                # Derive base_category from base_type via taxonomy if missing
                if category == 'unknown' and base_type != 'unknown':
                    derived_cat, _ = classify_clothing_item(base_type)
                    if derived_cat:
                        category = derived_cat
                        item['semantics']['base_category'] = category

                # Skip items not in allowed categories
                if category not in ALLOWED_CATEGORIES:
                    logger.info(f"   ⏭️ Skipping {category} (not in allowed categories)")
                    continue

                # Skip excluded base types (bags, accessories, etc.)
                if base_type in EXCLUDED_BASE_TYPES:
                    logger.info(f"   ⏭️ Skipping {base_type} (excluded type)")
                    continue

                # Read backend PNG bytes
                with open(item['backend_path'], 'rb') as f:
                    image_data = f.read()

                # Read display JPG bytes
                with open(item['display_path'], 'rb') as f:
                    display_image_data = f.read()

                # Save to database (single retry for transient DB errors)
                _cat = item['semantics'].get('base_category', 'unknown')
                _sub = item['semantics'].get('base_type', 'unknown')
                _, _taxo_sub = classify_clothing_item(_sub)
                for attempt in range(2):
                    try:
                        item_id = self.db.add_item(
                            user_id=self.user_id,
                            category=_cat,
                            color=item['semantics'].get('color', 'unknown'),
                            style=item['semantics'].get('style', 'casual'),
                            season=item['semantics'].get('season', 'all-season'),
                            material=item['semantics'].get('material', 'unknown'),
                            image_data=image_data,
                            display_image_data=display_image_data,
                            image_embedding=item['image_embedding'],
                            text_embedding=item['text_embedding'],
                            semantic_data=item['semantics'],
                            layer_position=derive_layer_position(_cat, _taxo_sub)
                        )
                        break
                    except Exception as e:
                        if attempt == 0:
                            logger.warning(f"DB insert retry after: {e}")
                            await asyncio.sleep(0.5)
                        else:
                            raise
                
                display_name = item['semantics'].get('display_name', 'item')
                logger.info(f"   ✅ Saved: {display_name} ({item_id})")
                
                saved_items.append({
                    'item_id': item_id,
                    'display_name': display_name,
                    'base_type': item['semantics'].get('base_type', 'unknown'),
                    'color': item['semantics'].get('color', 'unknown')
                })
            
            logger.info(f"✅ Added {len(saved_items)} items to closet")
            
            # Return first item for backwards compatibility
            return saved_items[0]
            
        except Exception as e:
            logger.error(f"Failed to add item from upload: {e}", exc_info=True)
            raise ValueError(f"Could not process image: {str(e)}")
    
    # ============================================
    # HANDLER ROUTING (Private)
    # ============================================
    
    async def _execute_handler(
        self,
        intent: str,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Route intent to appropriate handler.
        
        Args:
            intent: The intent to execute
            params: Extracted parameters
            user_input: Original user input
            context: Data from previous handlers
        
        Returns:
            {'response': str, 'data': dict}
        """
        
        handlers = {
            'analyze_outfit': self._handle_outfit_analysis,
            'rate_outfit': self._handle_outfit_rating,
            'generate_outfit': self._handle_outfit_generation,
            'refine_outfit': self._handle_refine_outfit,
            'select_previous': self._handle_select_previous,
            'reject_item': self._handle_reject_item,
            'suggest_improvements': self._handle_improvement_suggestions,
            'find_complementary': self._handle_complementary_search,
            'check_compatibility': self._handle_check_compatibility,
            'add_to_closet': self._handle_closet_addition,
            'remove_from_closet': self._handle_closet_removal,
            'get_item_info': self._handle_item_info_request,
            'show_closet': self._handle_show_closet,
            'wardrobe_analytics': self._handle_wardrobe_analytics,
            'general_chat': self._handle_general_chat,
            'small_talk': self._handle_small_talk,
            'fashion_question': self._handle_fashion_question,
            'schedule_outfit': self._handle_schedule_outfit,
            'check_schedule': self._handle_check_schedule,
        }
        
        handler = handlers.get(intent, self._handle_unclear_request)
        timeout = _HANDLER_TIMEOUTS.get(intent, 15)

        logger.info(f"Executing handler for: {intent} (timeout={timeout}s)")
        try:
            return await asyncio.wait_for(
                handler(params, user_input, context),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            logger.error(f"Handler '{intent}' timed out after {timeout}s")
            return {
                'response': "Sorry, that's taking longer than expected. Want to try again?",
                'data': None,
            }
    
    # ============================================
    # WORKFLOW HANDLERS (Private)
    # ============================================
    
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
            score_result = await asyncio.to_thread(
                score_outfit_from_photo,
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
            score_result = await asyncio.to_thread(
                score_outfit_from_photo,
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
    
    async def _handle_outfit_generation(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "Create a casual outfit"
        
        Workflow:
        1. Check for pending clarification response
        2. Check if clarification needed (vague request)
        3. Extract context from params
        4. Check for seed items
        5. Check for reference images
        6. Call create_outfit()
        7. Format response
        8. Store in state
        """
        
        try:
            # Check if this is a response to a pending clarification
            if self.state.pending_clarification == 'fit_preference':
                return await self._handle_fit_preference_response(user_input)
            if self.state.pending_clarification:
                return await self._handle_clarification_response(user_input, params)
            
            # Check if we need to ask for more info (vague request)
            missing_field = self._needs_clarification(params, user_input)
            if missing_field:
                return self._ask_clarifying_question(missing_field, user_input, params)
            
            # Build prompt from user input + params
            prompt = user_input
            
            # Get seed items if specified
            seed_items = []
            if params.get('seed_item'):
                seed_name = params['seed_item'].lower()
                seed_cat = params.get('seed_category')
                seed_color = params.get('color')
                # Search closet by category + color, then fuzzy match name
                candidates = get_closet_items(
                    user_id=self.user_id,
                    category=seed_cat,
                    color=seed_color,
                    limit=20,
                )
                # Pick best name match
                for item in candidates:
                    item_name = (item.get('name') or '').lower()
                    item_cat = (item.get('category') or '').lower()
                    item_color = (item.get('color') or '').lower()
                    # Match if seed name appears in item name, or color+category match
                    if (seed_name in item_name
                            or item_name in seed_name
                            or (item_color and item_color in seed_name and item_cat and item_cat in seed_name)):
                        seed_items.append(item['item_id'])
                        logger.info(f"Seed item matched: {item.get('name')} ({item['item_id'][:8]})")
                        break
            
            # NEW: Check for comparison/inspiration intent
            comparison_keywords = ['like this', 'similar to', 'match this', 'inspired by', 'like the', 'from this', 'based on', 'matching']
            should_use_reference = any(kw in user_input.lower() for kw in comparison_keywords)
            
            # NEW: Get usable references if requested
            references = None
            if should_use_reference and self.state.has_references():
                # Try outfit, inspiration, or any usable reference
                references = self.state.get_usable_references('outfit_generation')
                if not references:
                    references = self.state.get_usable_references('style_inspiration')
                if not references and self.state.reference_images:
                    # Use any reference if user explicitly said "like this"
                    references = [self.state.reference_images[0]]
                
                if references:
                    logger.info(f"Using {len(references)} reference(s) for outfit generation")
            
            # Fetch user profile for personalized scoring
            user_profile = self.db.get_user(self.user_id)
            if user_profile:
                # Add style preferences from user_style_dna table
                style_data = self.db.get_user_style_preferences(self.user_id)
                if style_data:
                    user_profile['style_preferences'] = style_data.get('style_preferences', {})
                    user_profile['color_preferences'] = style_data.get('color_preferences', {})
                    user_profile['dislikes_constraints'] = style_data.get('dislikes_constraints') or {}
                    # 2B: Build taste_profile for score_taste_alignment()
                    from methods.generation import _taste_ledger_to_profile
                    _tp = _taste_ledger_to_profile(user_profile)
                    if _tp:
                        user_profile['taste_profile'] = _tp
                else:
                    user_profile['style_preferences'] = {}
                    user_profile['color_preferences'] = {}
                    user_profile['dislikes_constraints'] = {}
                logger.info(f"Loaded user profile with style prefs: {user_profile.get('style_preferences', {})}")

            # Check if user has set a fit preference yet (deferred onboarding)
            fit_preference = user_profile.get('style_preferences', {}).get('fit_preference') if user_profile else None
            if fit_preference is None:
                # Save pending generation context in session state
                self.state.pending_clarification = 'fit_preference'
                self.state.original_request = prompt
                self.state.clarification_context = {
                    'type': 'fit_preference_prompt',
                    'generation_params': params,
                }

                return {
                    'response': "Before I put this together \u2014 how do you like your clothes to fit?",
                    'data': {
                        'type': 'fit_preference_prompt',
                        'options': [
                            {'value': 'fitted', 'label': 'Fitted', 'description': 'Close to the body, defining your shape'},
                            {'value': 'relaxed', 'label': 'Relaxed', 'description': 'Comfortable and easy, some room to breathe'},
                            {'value': 'oversized', 'label': 'Oversized', 'description': 'Loose and flowy, extra room everywhere'},
                            {'value': 'varies', 'label': 'Depends', 'description': 'It depends on the piece'}
                        ]
                    }
                }

            # Detect multi-outfit request: "give me 3 options", "a few looks", "some outfits"
            multi_count = self._detect_multi_outfit_count(user_input)

            if multi_count and multi_count > 1:
                outfits = await self._generate_multiple_outfits(
                    prompt=prompt,
                    count=min(multi_count, 5),
                    user_profile=user_profile,
                    seed_items=seed_items,
                    references=references,
                )
                if not outfits:
                    return {
                        'response': "I couldn't generate any outfits right now. Want to try a different request?",
                        'data': None
                    }
                # Use the first outfit as the "active" one, store all
                outfit_result = outfits[0]

                # Keep TTS response brief — the visuals show the details
                response_text = f"Here are {len(outfits)} outfit options for you. Take a look and let me know which one you like, or I can tweak any of them."

                # Store all in generation history
                if self.state.current_flow != ConversationFlow.GENERATION:
                    self.state.set_flow(ConversationFlow.GENERATION, clear_history=True)
                generation_params = {
                    'occasion': params.get('occasion'),
                    'formality': params.get('formality'),
                    'prompt': prompt,
                }
                for o in outfits:
                    self.state.add_to_generation_history(o, generation_params)

                return {
                    'response': response_text,
                    'data': {'outfits': outfits, 'count': len(outfits)}
                }

            # Single outfit generation
            outfit_result = await asyncio.to_thread(
                create_outfit,
                user_id=self.user_id,
                user_prompt=prompt,
                seed_items=seed_items,
                top_n_candidates=3,
                reference_images=references,
                user_profile=user_profile,
            )

            # Check for errors
            if 'error' in outfit_result:
                return {
                    'response': outfit_result['error'],
                    'data': None
                }

            # Add images to outfit items
            import base64
            outfit_items = outfit_result.get('items', [])
            for item in outfit_items:
                try:
                    # Fetch display image for frontend (JPG with blurred background)
                    image_data = self.db.get_item_display_image(item['item_id'])
                    if image_data:
                        item['image_base64'] = base64.b64encode(image_data).decode('utf-8')
                    else:
                        logger.warning(f"No display image found for outfit item {item['item_id'][:8]}")
                except Exception as e:
                    logger.warning(f"Could not load image for outfit item {item['item_id'][:8]}: {e}")

            # Format response — count fresh generations (non-rejected) for verbosity
            _fresh_gen_count = sum(1 for h in self.state.generation_history
                                   if not h.get('rejected'))
            response_text = format_outfit_generation_response(
                outfit_result,
                modality=self.modality,
                generation_count=_fresh_gen_count + 1,  # +1: current not in history yet
            )

            # Store in state (legacy field)
            self.state.last_suggested_outfit = outfit_result
            # Persist per-slot candidates for fast refinement/rejection
            self.state.last_generation_candidates = outfit_result.get('_layer_candidates', {})

            # Set conversation flow to GENERATION
            if self.state.current_flow != ConversationFlow.GENERATION:
                self.state.set_flow(ConversationFlow.GENERATION, clear_history=True)
            
            # Track generation in history (enables "something different", "go back to first")
            generation_params = {
                'occasion': params.get('occasion'),
                'formality': params.get('formality'),
                'weather': params.get('weather'),
                'prompt': prompt
            }
            self.state.add_to_generation_history(outfit_result, generation_params)
            
            logger.info(f"Generation flow: {len(self.state.generation_history)} suggestions in history")
            
            # Add proactive suggestion for first generation
            if len(self.state.generation_history) == 1:
                response_text = self._add_proactive_hint(response_text, 'generation')

            # Surface a taste observation if conditions met (max 1 per session).
            # Skip on first generation — outcome prompt fires there and they'd compete.
            _is_first_generation = len(self.state.generation_history) == 1
            if not _is_first_generation:
                observation = await asyncio.to_thread(self._build_taste_observation)
                if observation:
                    response_text += f" {observation}"

            # Set awaiting_outcome flag for voice outcome tracking
            if self.state.last_suggested_outfit:
                outfit_items = self.state.last_suggested_outfit.get('items', [])
                if outfit_items:
                    self.state.awaiting_outcome = True
                    self.state.awaiting_outcome_turns = 0
                    self.state.awaiting_outcome_outfit_id = self.state.last_suggested_outfit.get('outfit_id')
                    # Prompt on first generation only (teaches habit)
                    if len(self.state.generation_history) == 1:
                        from controller.eura_persona import OUTCOME_PROMPTS
                        response_text += " " + random.choice(OUTCOME_PROMPTS)

            return {
                'response': response_text,
                'data': outfit_result
            }
            
        except Exception as e:
            logger.error(f"Outfit generation failed: {e}", exc_info=True)
            return {
                'response': format_error_response('api_error'),
                'data': None
            }
    
    async def _generate_multiple_outfits(
        self,
        prompt: str,
        count: int = 3,
        user_profile: Optional[Dict] = None,
        seed_items: Optional[List[str]] = None,
        references: Optional[List[Dict]] = None,
    ) -> List[Dict]:
        """
        Generate multiple distinct outfits in parallel using anchor diversity.

        Pre-selects N different hero items in the anchor category (top/pants),
        then runs N create_outfit calls concurrently, each forced to build around
        a different anchor. Non-anchor slots use the full closet freely.

        This guarantees perceptual distinctness: different tops with the same jeans
        reads as 3 different looks; same top with different jeans doesn't.

        Wall time: ~same as single outfit (~28-30s). LLM calls: 2×N.
        Returns list of outfit dicts (may be shorter than count).
        """
        import base64
        from methods.generation import (
            determine_anchor,
            infer_outfit_targets,
            score_item_against_targets,
            get_openai_client,
        )
        from services.computer_vision import load_fashionclip_model, generate_text_embedding

        try:
            # Step 1: Infer targets (1 LLM call — shared across all outfits)
            llm_client = get_openai_client()
            context = {'user_id': self.user_id}  # 2.12: user_id in cache key
            if references:
                context['reference_images'] = [
                    {'type': ref.get('type'), 'description': ref.get('description')}
                    for ref in references
                ]
            targets = infer_outfit_targets(
                user_profile=user_profile or {},
                request_text=prompt,
                context=context,
                llm_client=llm_client,
            )

            # Step 2: Determine anchor category
            anchor_result = determine_anchor(prompt, targets, user_profile)
            anchor_category = anchor_result['category'] if anchor_result else 'top'
            logger.info(f"[MULTI-GEN] Anchor category: {anchor_category}")

            # Step 3: Get reference embedding for anchor retrieval
            if seed_items:
                from methods.retrieval import get_item_by_id
                seed_item = get_item_by_id(seed_items[0], include_embedding=True)
                reference_embedding = seed_item['image_embedding'] if seed_item else None
            else:
                model, processor = load_fashionclip_model()
                weather = targets.get('weather', 'Mild')
                weather_terms = {
                    'Cold': 'warm layered jacket sweater coat',
                    'Cool': 'layered jacket sweater',
                    'Warm': 'lightweight breathable',
                    'Hot': 'light breathable summer',
                }
                weather_mod = weather_terms.get(weather, '')
                context_text = f"{weather_mod} {' '.join(targets['target_vibes'])} {targets['occasion']} outfit"
                if targets['target_palette']:
                    context_text += f" in {', '.join(targets['target_palette'][:2])} colors"
                reference_embedding = generate_text_embedding(context_text, model, processor)
                if hasattr(reference_embedding, 'tolist'):
                    reference_embedding = reference_embedding.tolist()

            # Step 4: Retrieve and score anchor candidates
            if reference_embedding is not None:
                anchor_candidates = get_matching_items(
                    user_id=self.user_id,
                    target_embedding=reference_embedding,
                    top_k=count * 3,
                    category=anchor_category,
                )
                # Score each candidate against targets
                for item in anchor_candidates:
                    ts = score_item_against_targets(item, targets, user_profile)
                    item['anchor_score'] = ts['composite_score']
                anchor_candidates.sort(key=lambda x: x.get('anchor_score', 0), reverse=True)
            else:
                anchor_candidates = []

            # Step 5: Select top N distinct anchors
            selected_anchors = anchor_candidates[:count]
            logger.info(
                f"[MULTI-GEN] Selected {len(selected_anchors)} anchors in '{anchor_category}': "
                + ", ".join(f"{a['item_id'][:8]}({a.get('anchor_score', 0):.2f})" for a in selected_anchors)
            )

            if not selected_anchors:
                # Fallback: no viable anchors, run single generation
                logger.warning("[MULTI-GEN] No anchor candidates found, falling back to single outfit")
                outfit = await asyncio.to_thread(
                    create_outfit,
                    user_id=self.user_id,
                    user_prompt=prompt,
                    seed_items=seed_items or [],
                    top_n_candidates=3,
                    reference_images=references,
                    user_profile=user_profile,
                )
                if 'error' in outfit:
                    return []
                return [outfit]

            # Step 6: Dispatch parallel create_outfit calls, each with a forced anchor
            tasks = [
                asyncio.to_thread(
                    create_outfit,
                    user_id=self.user_id,
                    user_prompt=prompt,
                    seed_items=seed_items or [],
                    anchor={"type": "item", "item_id": selected_anchors[i]['item_id']},
                    top_n_candidates=3,
                    reference_images=references,
                    user_profile=user_profile,
                )
                for i in range(len(selected_anchors))
            ]
            results = await asyncio.gather(*tasks, return_exceptions=True)

            # Collect successful outfits, log overlap for monitoring
            outfits = []
            seen_item_ids: set = set()
            total_items = 0
            overlap_count = 0
            for i, result in enumerate(results):
                if isinstance(result, Exception):
                    logger.warning(f"[MULTI-GEN] Outfit {i+1} failed: {result}")
                    continue
                if isinstance(result, dict) and 'error' in result:
                    logger.warning(f"[MULTI-GEN] Outfit {i+1} error: {result['error']}")
                    continue
                # Skip incomplete outfits (< 3 items = missing key pieces)
                if len(result.get('items', [])) < 3:
                    logger.warning(f"[MULTI-GEN] Outfit {i+1} incomplete ({len(result.get('items', []))} items), skipping")
                    continue
                outfit_item_ids = {item['item_id'] for item in result.get('items', []) if item.get('item_id')}
                overlap = outfit_item_ids & seen_item_ids
                if overlap:
                    overlap_count += len(overlap)
                total_items += len(outfit_item_ids)
                seen_item_ids.update(outfit_item_ids)
                outfits.append(result)

            if total_items > 0:
                overlap_pct = overlap_count / total_items * 100
                logger.info(f"[MULTI-GEN] Item overlap: {overlap_count}/{total_items} ({overlap_pct:.0f}%)")

            if not outfits:
                return []

            # Add display images to each outfit
            for outfit in outfits:
                for item in outfit.get('items', []):
                    try:
                        image_data = self.db.get_item_display_image(item['item_id'])
                        if image_data:
                            item['image_base64'] = base64.b64encode(image_data).decode('utf-8')
                    except Exception as e:
                        logger.warning(f"Image load failed for {item['item_id'][:8]}: {e}")

            return outfits

        except Exception as e:
            logger.warning(f"[MULTI-GEN] Error: {e}")
            import traceback
            logger.warning(traceback.format_exc())
            return []

    # ============================================
    # REFINEMENT HANDLERS (Phase 2)
    # ============================================

    async def _try_fast_refine(self, params: Dict, user_input: str) -> Optional[Dict]:
        """Fast refinement: adjust targets, find weakest item, swap from stored candidates.

        Returns outfit result dict if succeeded, None if full regen needed.
        Fires for simple formality/vibe adjustments. Falls through for structural changes,
        missing state, composite degradation, or 3+ consecutive fast refinements.
        """
        prev_outfit = self.state.last_suggested_outfit
        candidates = self.state.last_generation_candidates
        if not prev_outfit or 'targets' not in prev_outfit or not candidates:
            return None

        # Guard: fall through after 3 consecutive fast refinements
        _fast_count = self.state.fast_refine_count
        if _fast_count >= 3:
            self.state.fast_refine_count = 0
            logger.info("[FAST_REFINE] 3 consecutive fast refines, falling through to full regen")
            return None

        import copy
        targets = copy.deepcopy(prev_outfit['targets'])
        input_lower = user_input.lower()

        # Structural change → full regen
        if any(kw in input_lower for kw in [
            'totally different', 'completely different', 'change everything',
            'start over', 'something else entirely', 'different style',
        ]):
            return None

        # Apply formality/vibe delta
        formality_adj = params.get('formality_adjustment')
        if formality_adj == 'more_casual' or 'more casual' in input_lower or 'less formal' in input_lower:
            targets['target_formality'] = max(1, targets.get('target_formality', 5) - 2)
            if 'relaxed' not in targets.get('target_vibes', []):
                targets.setdefault('target_vibes', []).append('relaxed')
        elif formality_adj == 'more_formal' or 'more formal' in input_lower or 'more dressy' in input_lower:
            targets['target_formality'] = min(10, targets.get('target_formality', 5) + 2)
            if 'polished' not in targets.get('target_vibes', []):
                targets.setdefault('target_vibes', []).append('polished')
        elif 'more colorful' in input_lower:
            targets['target_palette'] = ['red', 'blue', 'green', 'yellow']
            targets['risk_tolerance'] = min(1.0, targets.get('risk_tolerance', 0.2) + 0.3)
        else:
            return None  # Can't determine adjustment

        # Re-score existing items against adjusted targets
        from methods.generation import score_outfit_against_targets, score_item_against_targets
        items = prev_outfit.get('items', []) or prev_outfit.get('item_details', [])
        if not items or len(items) < 2:
            return None

        user_profile = self._get_cached_user_profile()
        new_scores = score_outfit_against_targets(items, targets, user_profile)

        # Guard: if composite dropped significantly, full regen is better
        orig_composite = (
            prev_outfit.get('composite_score', 0)
            or prev_outfit.get('target_scores', {}).get('composite_score', 0)
        )
        if new_scores['composite_score'] < orig_composite - 0.1:
            logger.info(f"[FAST_REFINE] Composite dropped {orig_composite:.3f} → "
                        f"{new_scores['composite_score']:.3f}, falling through")
            return None

        # Find weakest item under new targets and attempt swap from stored candidates
        item_scores = new_scores.get('item_scores', [])
        if item_scores and len(item_scores) == len(items):
            worst_idx = min(range(len(item_scores)),
                            key=lambda i: item_scores[i].get('composite_score') or 1.0)
            worst_item = items[worst_idx]
            worst_slot = worst_item.get('layer_position', '')

            slot_candidates = candidates.get(worst_slot, [])
            current_ids = {it.get('item_id') for it in items}
            excluded = set(self.state.get_rejected_item_ids())

            best_swap = None
            best_swap_score = item_scores[worst_idx].get('composite_score') or 0
            for alt in slot_candidates:
                if alt['item_id'] in current_ids or alt['item_id'] in excluded:
                    continue
                alt_score = score_item_against_targets(alt, targets, user_profile or {})
                if alt_score['composite_score'] > best_swap_score:
                    best_swap = alt
                    best_swap_score = alt_score['composite_score']

            if best_swap:
                items = list(items)
                items[worst_idx] = best_swap
                new_scores = score_outfit_against_targets(items, targets, user_profile)
                logger.info(f"[FAST_REFINE] Swapped slot '{worst_slot}': "
                            f"{worst_item.get('item_id', '?')[:8]} → {best_swap['item_id'][:8]} "
                            f"(score {item_scores[worst_idx].get('composite_score', 0):.3f} → {best_swap_score:.3f})")

        # Check if we actually changed anything
        prev_item_ids = {it.get('item_id') for it in (prev_outfit.get('items', []) or prev_outfit.get('item_details', []))}
        new_item_ids = {it.get('item_id') for it in items}
        if prev_item_ids == new_item_ids:
            # Same items — fast refine couldn't find alternatives, fall through to full regen
            logger.info("[FAST_REFINE] No item changes possible, falling through to full regen")
            return None

        # Build result in same shape as create_outfit() return
        result = copy.deepcopy(prev_outfit)
        result['items'] = items
        result['item_details'] = items
        result['targets'] = targets
        result['target_scores'] = new_scores
        result['composite_score'] = new_scores['composite_score']
        result['final_score'] = new_scores['composite_score']
        # Human-readable reasoning — sounds like Eura, not a debug log
        if 'casual' in input_lower:
            result['reasoning'] = "I dialed down the formality and swapped in something more relaxed"
        elif 'formal' in input_lower or 'dressy' in input_lower:
            result['reasoning'] = "I took it up a notch — a bit more polished and put-together"
        elif 'colorful' in input_lower:
            result['reasoning'] = "I brought in more color to liven things up"
        else:
            result['reasoning'] = ""
        result['_fast_refined'] = True

        self.state.fast_refine_count = _fast_count + 1
        logger.info(f"[FAST_REFINE] formality={targets['target_formality']}, "
                    f"composite={new_scores['composite_score']:.3f}, fast_count={_fast_count + 1}")
        return result

    async def _handle_refine_outfit(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "Something different", "more casual", "try again",
                "keep the pants, change everything else"

        Uses conversation state to:
        1. Detect item locks ("keep the pants")
        2. Mark current outfit as rejected
        3. Adjust formality if requested
        4. Regenerate excluding rejected items, keeping locked items
        """

        # Detect item locking: "keep the pants", "keep those shoes"
        input_lower = user_input.lower()
        lock_patterns = ['keep the ', 'keep those ', 'keep my ', 'love the ', "don't change the "]
        negated = any(neg in input_lower for neg in ["don't ", "do not ", "don\u2019t ", "not really ", "never "])
        current_outfit = self.state.last_suggested_outfit
        # When negation is present, only "don't change the" is a valid lock (it's already negative).
        # "I don't love the pants" should NOT lock the pants.
        has_lock = (
            (not negated and any(p in input_lower for p in lock_patterns))
            or ("don't change the " in input_lower or "do not change the " in input_lower)
        )
        if current_outfit and has_lock:
            category_keywords = {
                'top': ['shirt', 'top', 'hoodie', 'sweater', 'blouse', 'tee'],
                'pants': ['pants', 'jeans', 'trousers', 'shorts', 'bottoms'],
                'shoes': ['shoes', 'sneakers', 'boots', 'heels', 'sandals', 'loafers', 'flats'],
                'dress': ['dress'],
                'skirt': ['skirt'],
                'outerwear': ['coat', 'jacket', 'blazer', 'cardigan'],
                'bag': ['bag', 'handbag', 'purse', 'tote', 'clutch', 'backpack'],
                'accessories': ['hat', 'cap', 'scarf', 'belt', 'watch', 'jewelry', 'necklace',
                                'earring', 'sunglasses', 'glasses', 'ring'],
            }
            for cat, keywords in category_keywords.items():
                if any(kw in input_lower for kw in keywords):
                    for item in current_outfit.get('items', []):
                        if item.get('category') == cat:
                            self.state.lock_items([item.get('item_id')])
                            logger.info(f"Locked {cat}: {item.get('name', item.get('item_id'))}")
                            break

        # Check if we're in an active generation flow
        if not self.state.has_active_generation():
            # No active generation - treat as new request
            logger.info("Refine requested but no active generation, treating as new request")
            return await self._handle_outfit_generation(params, user_input, context)

        # Fast refinement: adjust targets + swap weakest item from stored candidates
        fast_result = await self._try_fast_refine(params, user_input)
        if fast_result is not None:
            import base64
            for item in fast_result.get('items', []):
                try:
                    image_data = self.db.get_item_display_image(item['item_id'])
                    if image_data:
                        item['image_base64'] = base64.b64encode(image_data).decode('utf-8')
                except Exception as e:
                    logger.warning(f"Could not load image for item {item['item_id'][:8]}: {e}")

            _fresh_gen_count = sum(1 for h in self.state.generation_history
                                   if not h.get('rejected'))
            response_text = format_outfit_generation_response(
                fast_result, modality=self.modality, generation_count=_fresh_gen_count + 1,
            )
            if _fresh_gen_count + 1 <= 3:
                response_text = f"Here's another option. {response_text}"

            self.state.last_suggested_outfit = fast_result
            self.state.add_to_generation_history(fast_result, {**params, '_fast_refined': True})

            return {'response': response_text, 'data': fast_result}

        # Reset fast refine counter on full regen
        self.state.fast_refine_count = 0

        try:
            # Mark current outfit as rejected
            self.state.reject_current_outfit()
            logger.info("Marked current outfit as rejected")
            
            # Get last generation params and adjust if needed
            last_params = self.state.get_last_generation_params() or {}
            new_params = {**last_params, **params}  # Merge with any new params
            
            # Handle formality adjustments
            formality_adj = params.get('formality_adjustment')
            if formality_adj:
                current_formality = last_params.get('formality', 'casual')
                formality_scale = ['very_casual', 'casual', 'smart_casual', 'business_casual', 'formal', 'very_formal']
                
                try:
                    current_idx = formality_scale.index(current_formality) if current_formality in formality_scale else 1
                except ValueError:
                    current_idx = 1
                
                if formality_adj == 'more_casual' and current_idx > 0:
                    new_params['formality'] = formality_scale[current_idx - 1]
                elif formality_adj == 'more_formal' and current_idx < len(formality_scale) - 1:
                    new_params['formality'] = formality_scale[current_idx + 1]
                
                logger.info(f"Adjusted formality: {current_formality} -> {new_params.get('formality')}")
            
            # Get items to exclude
            excluded_items = self.state.get_rejected_item_ids()
            logger.info(f"Excluding {len(excluded_items)} rejected items from regeneration")
            
            # Build enhanced prompt
            prompt = last_params.get('prompt', user_input)
            if formality_adj == 'more_casual':
                prompt = f"{prompt} (more casual/relaxed)"
            elif formality_adj == 'more_formal':
                prompt = f"{prompt} (more formal/dressy)"
            
            # Fetch user profile
            user_profile = self.db.get_user(self.user_id)
            if user_profile:
                # Add style preferences from user_style_dna table
                style_data = self.db.get_user_style_preferences(self.user_id)
                if style_data:
                    user_profile['style_preferences'] = style_data.get('style_preferences', {})
                    user_profile['color_preferences'] = style_data.get('color_preferences', {})
                    user_profile['dislikes_constraints'] = style_data.get('dislikes_constraints') or {}
                    # 2B: Build taste_profile for score_taste_alignment()
                    from methods.generation import _taste_ledger_to_profile
                    _tp = _taste_ledger_to_profile(user_profile)
                    if _tp:
                        user_profile['taste_profile'] = _tp
                else:
                    user_profile['style_preferences'] = {}
                    user_profile['color_preferences'] = {}
                    user_profile['dislikes_constraints'] = {}

            # Use locked items as seeds so they're kept in the new outfit
            seed_items = list(self.state.locked_items) if self.state.locked_items else []

            # Regenerate with exclusions
            outfit_result = await asyncio.to_thread(
                create_outfit,
                user_id=self.user_id,
                user_prompt=prompt,
                seed_items=seed_items,
                top_n_candidates=3,
                reference_images=None,
                user_profile=user_profile,
                excluded_item_ids=excluded_items,
            )
            
            if 'error' in outfit_result:
                return {
                    'response': outfit_result['error'],
                    'data': None
                }
            
            # Add images to outfit items
            import base64
            outfit_items = outfit_result.get('items', [])
            for item in outfit_items:
                try:
                    image_data = self.db.get_item_display_image(item['item_id'])
                    if image_data:
                        item['image_base64'] = base64.b64encode(image_data).decode('utf-8')
                except Exception as e:
                    logger.warning(f"Could not load image for item {item['item_id'][:8]}: {e}")
            
            # Format response with refinement context
            _fresh_gen_count = sum(1 for h in self.state.generation_history
                                   if not h.get('rejected'))
            _gen_count = _fresh_gen_count + 1
            response_text = format_outfit_generation_response(
                outfit_result,
                modality=self.modality,
                generation_count=_gen_count,
            )
            # Prepend "Here's another option" unless verbosity is minimal (4+ gens)
            # — at that point the terse response already signals it's a new take
            if _gen_count <= 3:
                response_text = f"Here's another option. {response_text}"
            
            # Store in state
            self.state.last_suggested_outfit = outfit_result
            self.state.add_to_generation_history(outfit_result, new_params)
            
            iteration = len(self.state.generation_history)
            logger.info(f"Refinement complete, now at iteration {iteration}")

            # Add refinement hint after multiple rejections
            if iteration >= 3:
                response_text = self._add_refinement_hint(response_text, iteration)
            
            return {
                'response': response_text,
                'data': outfit_result
            }
            
        except Exception as e:
            logger.error(f"Outfit refinement failed: {e}", exc_info=True)
            return {
                'response': format_error_response('api_error'),
                'data': None
            }
    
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
        import base64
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
                logger.info(f"[MISROUTE_GUARD] reject_item → remove_from_closet "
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
                            f"{rejected_item.get('item_id', '?')[:8]} → {replacement['item_id'][:8]}")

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
        import base64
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
            response_text = f"Done — I brought back the {old_name}. How's this version?"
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
    
    # ============================================
    # PROACTIVE HINTS & SMART TRANSITIONS (Phase 3)
    # ============================================
    
    def _add_proactive_hint(self, response: str, context_type: str, data: Dict = None) -> str:
        """
        Add a proactive follow-up hint to responses.

        Args:
            response: The base response text
            context_type: 'generation', 'rating', or 'addition'
            data: Optional context data (score for rating, items for addition)

        Returns:
            Response with proactive hint appended
        """
        import random

        hints = {
            'generation': [
                " Want me to try a different direction, or is this the one?",
                " Say 'something different' if this isn't quite right.",
                " I can swap individual pieces too — just say the word.",
            ],
            'rating': {
                'high': [  # Score 7+
                    " This is working — want me to build more outfits with this energy?",
                    " Solid look. Want me to save it?",
                ],
                'medium': [  # Score 4-6
                    " Want me to suggest a few tweaks?",
                    " I've got ideas to push this higher — want to hear them?",
                ],
                'low': [  # Score 1-3
                    " Want me to put something together that works better?",
                    " Let me build you something from scratch — I know your closet.",
                ]
            },
            'addition': [
                " Want me to build an outfit around this piece?",
                " I can show you what pairs well with this.",
                " Good addition — I already see some pairings in your closet.",
            ]
        }
        
        if context_type == 'generation':
            hint = random.choice(hints['generation'])
        elif context_type == 'rating' and data:
            score = data.get('score', 5)
            fix = data.get('fix')
            if score >= 7:
                hint = random.choice(hints['rating']['high'])
            elif score >= 4:
                hint = random.choice(hints['rating']['medium'])
            else:
                hint = random.choice(hints['rating']['low'])
        elif context_type == 'addition':
            hint = random.choice(hints['addition'])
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
            return response + " If this still isn't right, try telling me more about what you're looking for - a specific color, style, or vibe?"
        elif iteration == 4:
            return response + " We've tried a few options. What specifically would make this perfect for you?"
        elif iteration >= 5:
            return response + " Let's start fresh - describe your ideal outfit and I'll find it for you!"
        
        return response
    
    # ============================================
    # CALENDAR / SCHEDULING HANDLERS
    # ============================================

    async def _handle_schedule_outfit(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "Save this for Saturday", "Schedule this for my interview Tuesday"

        Schedules the current outfit to a date using the existing scheduled_outfits table.
        """
        from api.models import ScheduledOutfitModel

        current_outfit = self.state.last_suggested_outfit
        if not current_outfit:
            return {
                'response': "I don't have an outfit to schedule. Want me to create one first?",
                'data': None
            }

        outfit_id = current_outfit.get('outfit_id')
        if not outfit_id:
            return {
                'response': "This outfit hasn't been saved yet. Want me to save it first?",
                'data': None
            }

        # Parse the date from params or user input
        schedule_date_str = params.get('schedule_date', '')
        parsed_date = self._parse_natural_date(schedule_date_str or user_input)

        if not parsed_date:
            return {
                'response': "What date should I schedule this for?",
                'data': {'awaiting': 'schedule_date'}
            }

        occasion = params.get('occasion', context.get('occasion', ''))

        try:
            model = ScheduledOutfitModel(db=self.db)
            result = model.schedule_outfit(
                user_id=self.user_id,
                outfit_id=outfit_id,
                date=parsed_date.isoformat(),
                occasion=occasion,
                notes="Scheduled via conversation",
            )
            day_name = parsed_date.strftime('%A, %B %d')
            return {
                'response': f"Done — I've saved this outfit for {day_name}. You'll see it in your calendar.",
                'data': {'scheduled': result, 'date': parsed_date.isoformat()}
            }
        except Exception as e:
            logger.error(f"Failed to schedule outfit: {e}")
            return {
                'response': "I couldn't schedule that outfit. Want to try again?",
                'data': None
            }

    async def _handle_check_schedule(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """
        Handle: "What am I wearing Friday?", "Show me my week"
        """
        from api.models import ScheduledOutfitModel

        schedule_date_str = params.get('schedule_date', '')
        target_date = self._parse_natural_date(schedule_date_str or user_input)

        model = ScheduledOutfitModel(db=self.db)

        if target_date:
            # Single day query
            from datetime import timedelta
            outfits = model.get_scheduled_outfits(
                user_id=self.user_id,
                start_date=target_date.isoformat(),
                end_date=target_date.isoformat(),
            )
            day_name = target_date.strftime('%A, %B %d')
            if not outfits:
                return {
                    'response': f"Nothing scheduled for {day_name} yet. Want me to put something together?",
                    'data': None
                }
            outfit = outfits[0]
            occasion_text = f" for {outfit.get('occasion')}" if outfit.get('occasion') else ""
            return {
                'response': f"For {day_name}{occasion_text}, you have an outfit planned. Here it is.",
                'data': {'scheduled_outfits': outfits}
            }
        else:
            # Week view
            from datetime import date, timedelta
            today = date.today()
            end = today + timedelta(days=7)
            outfits = model.get_scheduled_outfits(
                user_id=self.user_id,
                start_date=today.isoformat(),
                end_date=end.isoformat(),
            )
            if not outfits:
                return {
                    'response': "You don't have any outfits scheduled this week. Want me to help plan some?",
                    'data': None
                }
            days = [o.get('date', o.get('scheduled_date', '')) for o in outfits]
            return {
                'response': f"You have {len(outfits)} outfit{'s' if len(outfits) > 1 else ''} planned this week. Here's what's coming up.",
                'data': {'scheduled_outfits': outfits}
            }

    def _detect_multi_outfit_count(self, text: str) -> Optional[int]:
        """
        Detect if user is requesting multiple outfits and how many.
        Returns count (2-5) or None for single outfit.
        """
        import re
        text_lower = text.lower()

        # Explicit number: "give me 3 options", "make 2 outfits"
        num_match = re.search(r'(\d+)\s*(?:options?|outfits?|looks?|choices?|suggestions?)', text_lower)
        if num_match:
            return min(max(int(num_match.group(1)), 1), 5)

        # Word numbers: "a couple", "a few", "some", "several"
        if any(w in text_lower for w in ['a couple', 'couple of']):
            return 2
        if any(w in text_lower for w in ['a few', 'few options', 'few outfits', 'few looks']):
            return 3
        if any(w in text_lower for w in ['some options', 'some outfits', 'some looks', 'several']):
            return 3
        if 'multiple' in text_lower:
            return 3

        # Bare plural with generation verb: "make me outfits", "show me looks",
        # "give me options", "create some looks", "I want alternatives"
        # Requires a generation/request verb to avoid false positives like
        # "what are my options" or "I like these looks"
        _GEN_VERBS = r'\b(?:make|create|generate|show|give|get|want|need|pick|find)\b'
        _PLURAL_NOUNS = r'\b(?:outfits|looks|options|alternatives)\b'
        if re.search(_GEN_VERBS + r'.*' + _PLURAL_NOUNS, text_lower) or \
           re.search(_PLURAL_NOUNS + r'.*' + _GEN_VERBS, text_lower):
            return 3

        return None

    def _parse_natural_date(self, text: str):
        """
        Parse natural language dates like 'Saturday', 'next Tuesday', 'March 15', 'the 15th'.
        Returns a date object or None.
        """
        from datetime import date, timedelta
        import re

        if not text:
            return None

        text_lower = text.lower().strip()
        today = date.today()

        # Day of week names
        day_names = {
            'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3,
            'friday': 4, 'saturday': 5, 'sunday': 6,
            'mon': 0, 'tue': 1, 'tues': 1, 'wed': 2, 'thu': 3, 'thur': 3,
            'fri': 4, 'sat': 5, 'sun': 6,
        }

        # "today" / "tomorrow"
        if 'today' in text_lower:
            return today
        if 'tomorrow' in text_lower:
            return today + timedelta(days=1)

        # "next [day]" or just "[day]" — find next occurrence
        # Full names match anywhere; abbreviations (3-4 chars) require scheduling
        # context to avoid false positives ("I sat down" → Saturday, "sun is out" → Sunday)
        _SCHED_CTX = r'(?:on|for|this|next|schedule|plan)\s+'
        for name, dow in day_names.items():
            if len(name) <= 4:
                pattern = _SCHED_CTX + re.escape(name) + r'\b'
            else:
                pattern = r'\b' + re.escape(name) + r'\b'
            if re.search(pattern, text_lower):
                days_ahead = dow - today.weekday()
                if days_ahead <= 0:
                    days_ahead += 7
                return today + timedelta(days=days_ahead)

        # "March 15", "march 15th", "3/15"
        month_names = {
            'january': 1, 'february': 2, 'march': 3, 'april': 4,
            'may': 5, 'june': 6, 'july': 7, 'august': 8,
            'september': 9, 'october': 10, 'november': 11, 'december': 12,
            'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4,
            'jun': 6, 'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12,
        }
        for mname, mnum in month_names.items():
            match = re.search(rf'{mname}\s+(\d{{1,2}})', text_lower)
            if match:
                day = int(match.group(1))
                year = today.year
                try:
                    d = date(year, mnum, day)
                    if d < today:
                        d = date(year + 1, mnum, day)
                    return d
                except ValueError:
                    pass

        # "the 15th", "on the 20th"
        ordinal_match = re.search(r'(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)', text_lower)
        if ordinal_match:
            day = int(ordinal_match.group(1))
            try:
                d = date(today.year, today.month, day)
                if d < today:
                    # Next month
                    month = today.month + 1
                    year = today.year
                    if month > 12:
                        month = 1
                        year += 1
                    d = date(year, month, day)
                return d
            except ValueError:
                pass

        # YYYY-MM-DD format
        iso_match = re.search(r'(\d{4})-(\d{2})-(\d{2})', text_lower)
        if iso_match:
            try:
                return date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
            except ValueError:
                pass

        return None

    # ============================================
    # SMART CLARIFYING QUESTIONS
    # ============================================

    # Fields that can be clarified with their questions (multiple variants for variety)
    CLARIFIABLE_FIELDS = {
        'occasion': {
            'questions': [
                "What's the occasion?",
                "What are you dressing for?",
                "Where are you headed?",
                "What's the vibe you're going for?",
                "Is this for something specific?",
            ],
            'priority': 1
        },
        'formality': {
            'questions': [
                "Casual or more dressed up?",
                "Something relaxed or put-together?",
                "Low-key or polished?",
            ],
            'priority': 2
        },
        'weather': {
            'questions': [
                "What's the weather like?",
                "Hot, cold, or in between?",
                "Need layers or keeping it light?",
            ],
            'priority': 3
        }
    }
    
    def _needs_clarification(self, params: dict, user_input: str) -> Optional[str]:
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
        skip_phrases = ['just', 'quick', 'any', 'whatever', 'anything', 'surprise me', 
                       'pick something', 'choose for me', 'you decide', 'don\'t care',
                       'up to you', 'your choice']
        if any(phrase in input_lower for phrase in skip_phrases):
            logger.debug("Skipping clarification - user wants quick response")
            return None
        
        # Check what's already provided in params (from intent classifier)
        has_occasion = bool(params.get('occasion'))
        has_weather = bool(params.get('weather'))
        has_formality = bool(params.get('formality'))
        
        # Specific occasion keywords that indicate clear intent
        # These are strong signals that user knows what they want
        specific_occasion_keywords = {
            'gym': ['gym', 'workout', 'exercise', 'running', 'yoga', 'sports', 'athletic'],
            'work': ['work', 'office', 'meeting', 'interview', 'professional', 'business', 'job'],
            'date': ['date', 'romantic', 'dinner date', 'first date', 'impress'],
            'party': ['party', 'club', 'night out', 'going out', 'drinks', 'celebration', 'birthday'],
            'formal': ['formal', 'wedding', 'gala', 'ceremony', 'black tie', 'cocktail'],
            'outdoor': ['hiking', 'camping', 'beach', 'picnic', 'barbecue', 'bbq'],
            'travel': ['travel', 'airport', 'flight', 'trip', 'vacation']
        }
        
        for occasion, keywords in specific_occasion_keywords.items():
            if any(kw in input_lower for kw in keywords):
                has_occasion = True
                params['occasion'] = occasion
                logger.debug(f"Detected specific occasion: {occasion}")
                break
        
        # Weather keywords
        weather_keywords = {
            'cold': ['cold', 'winter', 'freezing', 'snow', 'cozy', 'layered', 'chilly', 'cool weather'],
            'hot': ['hot', 'summer', 'heat', 'sunny', 'warm weather', 'humid'],
            'rainy': ['rain', 'rainy', 'wet', 'drizzle']
        }
        
        for weather, keywords in weather_keywords.items():
            if any(kw in input_lower for kw in keywords):
                has_weather = True
                params['weather'] = weather
                logger.debug(f"Detected weather: {weather}")
                break
        
        # Formality keywords (NOT occasion - just style preference)
        formality_keywords = {
            'casual': ['casual', 'relaxed', 'chill', 'comfy', 'comfortable', 'laid back'],
            'smart_casual': ['smart casual', 'nice but casual', 'put together'],
            'formal': ['formal', 'dressy', 'elegant', 'fancy', 'polished']
        }
        
        for formality, keywords in formality_keywords.items():
            if any(kw in input_lower for kw in keywords):
                has_formality = True
                params['formality'] = formality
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
        detail_keywords = ['for', 'to', 'at', 'with', 'tonight', 'today', 'tomorrow', 
                          'this weekend', 'next week', 'morning', 'evening', 'afternoon']
        has_details = any(kw in input_lower for kw in detail_keywords)
        if has_details:
            context_signals += 1
        
        # Long detailed requests (10+ words) suggest user has context in mind
        word_count = len(user_input.split())
        if word_count >= 10:
            context_signals += 1
            logger.debug(f"Long request ({word_count} words) - assuming has context")
        
        logger.debug(f"Clarification check: occasion={has_occasion}, weather={has_weather}, "
                    f"formality={has_formality}, details={has_details}, signals={context_signals}")
        
        # Ask for occasion if we don't have enough context
        # Need at least 2 signals OR specific occasion to skip clarification
        if context_signals < 2 and not has_occasion:
            logger.info(f"Request lacks context (signals={context_signals}), asking for occasion")
            return 'occasion'
        
        return None
    
    def _ask_clarifying_question(self, field: str, original_request: str, params: dict) -> Dict:
        """
        Store state and return a clarifying question.
        Randomly selects from question variants for natural variety.
        """
        import random
        
        self.state.pending_clarification = field
        self.state.original_request = original_request
        self.state.clarification_context = params.copy()
        
        # Pick a random question variant
        questions = self.CLARIFIABLE_FIELDS[field]['questions']
        question = random.choice(questions)
        logger.info(f"Asking clarifying question for '{field}': {question}")
        
        return {
            'response': question,
            'data': {'awaiting': field, 'type': 'clarification'}
        }
    
    async def _handle_clarification_response(self, user_input: str, params: dict) -> Dict:
        """
        Handle user's response to a clarification question.
        Extracts the answer, clears clarification state, and proceeds with generation.
        """
        field = self.state.pending_clarification
        original_request = self.state.original_request
        existing_params = self.state.clarification_context or {}
        
        logger.info(f"Processing clarification response for '{field}': {user_input}")
        
        # Parse the response based on what we asked
        if field == 'occasion':
            occasion = self._parse_occasion_response(user_input)
            existing_params['occasion'] = occasion
            logger.info(f"Parsed occasion: {occasion}")
        elif field == 'formality':
            formality = self._parse_formality_response(user_input)
            existing_params['formality'] = formality
        elif field == 'weather':
            weather = self._parse_weather_response(user_input)
            existing_params['weather'] = weather
        
        # Clear clarification state
        self.state.pending_clarification = None
        self.state.original_request = None
        self.state.clarification_context = {}
        
        # Enhance the original request with clarified info
        # Include both the parsed label (structured hint) and user's raw words (full context)
        occasion_label = existing_params.get('occasion', 'casual')
        enhanced_request = f"{original_request}. Occasion: {occasion_label}. The user specified: \"{user_input}\""
        
        # Now generate with the complete info (recursive call without clarification)
        return await self._handle_outfit_generation(
            existing_params,
            enhanced_request,
            context={}
        )

    async def _handle_fit_preference_response(self, user_input: str) -> Dict:
        """
        Handle user's fit preference selection, then resume pending outfit generation.

        Called when pending_clarification == 'fit_preference'. Saves the preference
        to the DB, clears pending state, and re-fires the original generation request.
        Works for both chat (tapped card value) and voice (spoken answer).
        """
        # Parse fit preference from user input
        input_lower = user_input.lower().strip()
        fit_map = {
            'fitted': 'fitted',
            'relaxed': 'relaxed',
            'oversized': 'oversized',
            'depends': 'varies',
            'varies': 'varies',
            'it depends': 'varies',
            'close': 'fitted',
            'tight': 'fitted',
            'loose': 'oversized',
            'comfortable': 'relaxed',
            'baggy': 'oversized',
        }
        fit_value = 'varies'  # default
        for keyword, value in fit_map.items():
            if keyword in input_lower:
                fit_value = value
                break

        logger.info(f"Fit preference selected: {fit_value} (from: '{user_input}')")

        # Save fit preference to user's style preferences
        self.db.update_style_preferences(self.user_id, {'fit_preference': fit_value})

        # Pull pending generation context from session state
        original_request = self.state.original_request
        pending_context = self.state.clarification_context or {}
        generation_params = pending_context.get('generation_params', {})

        # Clear pending state
        self.state.pending_clarification = None
        self.state.original_request = None
        self.state.clarification_context = {}

        # Re-fire generation with the original prompt
        return await self._handle_outfit_generation(
            generation_params,
            original_request or "Make me an outfit",
            context={}
        )

    def _parse_occasion_response(self, response: str) -> str:
        """Parse user's occasion response into a standard category."""
        response_lower = response.lower()

        # Check for formal occasions FIRST (interview, wedding have priority)
        formal_keywords = ['interview', 'wedding', 'gala', 'ceremony', 'formal', 'fancy', 'elegant', 'special event', 'funeral', 'black tie']
        if any(kw in response_lower for kw in formal_keywords):
            return 'formal'

        occasion_map = {
            'work': ['work', 'office', 'meeting', 'professional', 'business'],
            'date': ['date', 'romantic', 'dinner', 'impress', 'special someone', 'partner'],
            'casual': ['casual', 'chill', 'relaxed', 'hangout', 'nothing special', 'regular',
                      'everyday', 'normal', 'mall', 'shopping', 'errands'],
            'gym': ['gym', 'workout', 'exercise', 'sports', 'running', 'active', 'fitness'],
            'party': ['party', 'club', 'going out', 'night out', 'drinks', 'bar', 'celebration'],
            'outdoor': ['outdoor', 'hike', 'hiking', 'walk', 'park', 'outside', 'nature', 'picnic', 'beach']
        }

        for occasion, keywords in occasion_map.items():
            if any(kw in response_lower for kw in keywords):
                return occasion

        # Default to casual if unclear
        return 'casual'
    
    def _parse_formality_response(self, response: str) -> str:
        """Parse user's formality response."""
        response_lower = response.lower()
        
        if any(w in response_lower for w in ['formal', 'polished', 'put-together', 'dressy', 'fancy']):
            return 'formal'
        elif any(w in response_lower for w in ['smart casual', 'neat', 'presentable']):
            return 'smart_casual'
        else:
            return 'casual'
    
    def _parse_weather_response(self, response: str) -> str:
        """Parse user's weather response."""
        response_lower = response.lower()
        
        if any(w in response_lower for w in ['cold', 'freezing', 'chilly', 'winter', 'cool']):
            return 'Cold'
        elif any(w in response_lower for w in ['hot', 'warm', 'summer', 'sunny', 'humid']):
            return 'Hot'
        else:
            return 'Mild'
    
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
        1. Check if frame exists → process frame (Scenario 1)
        2. If no frame → search closet (Scenario 2 - fallback)
        3. Call suggest_complementary_items()
        4. Format response
        """
        
        try:
            seed_item_desc = params.get('seed_item', '')
            seed_color = params.get('color')
            seed_category = params.get('category')  # Category of the seed item
            
            # Determine target category for complementary items
            # If seed is pants → find top, and vice versa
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
            import base64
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
    
    def _select_seed_item(
        self, 
        processed_items: List[Dict], 
        seed_item_desc: str, 
        seed_category: Optional[str]
    ) -> Dict:
        """
        Select best seed item from frame using deterministic policy.
        
        Priority:
        1. Match seed_item text description using embedding similarity (if provided)
        2. Match seed_category (if provided as disambiguation)
        3. Pick dominant garment using category priority
        
        Args:
            processed_items: List of items extracted from frame
            seed_item_desc: User's description like "floral top" or "these jeans"
            seed_category: Expected category like "top" or "pants"
            
        Returns:
            Best matching item dict
        """
        if not processed_items:
            raise ValueError("No items to select from")
        
        # Rule 1: Match seed_item text description using embeddings
        if seed_item_desc:
            self._ensure_cv_models_loaded()
            
            # Generate text embedding for user's description
            query_embedding = generate_text_embedding(
                seed_item_desc,
                self.fashionclip_model,
                self.fashionclip_processor
            )
            
            # Find item with highest cosine similarity
            best_match = None
            best_score = -1
            
            for item in processed_items:
                item_emb = np.array(item['text_embedding'])
                query_emb = np.array(query_embedding)
                
                # Cosine similarity
                similarity = np.dot(query_emb, item_emb) / (
                    np.linalg.norm(query_emb) * np.linalg.norm(item_emb) + 1e-8
                )
                
                # Optionally gate by seed_category if provided
                if seed_category and item['semantics'].get('category') != seed_category:
                    similarity *= 0.5  # Penalize but don't exclude
                
                if similarity > best_score:
                    best_score = similarity
                    best_match = item
            
            if best_match and best_score > 0.3:  # Threshold for confidence
                logger.info(f"Selected seed by text embedding: '{seed_item_desc}' → {best_match['semantics'].get('display_name')} (score={best_score:.3f})")
                return best_match
        
        # Rule 2: Filter by seed_category if provided (disambiguation)
        candidates = processed_items
        if seed_category:
            # Normalize category names
            category_mapping = {
                'pants': 'pants',
                'jeans': 'pants',
                'trousers': 'pants',
                'shirt': 'top',
                'jacket': 'top',
                'coat': 'top',
                'top': 'top'
            }
            normalized_category = category_mapping.get(seed_category, seed_category)
            
            category_matches = [i for i in processed_items 
                               if i['semantics'].get('category') == normalized_category]
            if category_matches:
                candidates = category_matches
                logger.info(f"Filtered to {len(candidates)} items matching seed_category={seed_category}")
        
        # Rule 3: Pick dominant item using category priority
        category_priority = {
            'top': 1,
            'pants': 2,
            'dress': 1,
            'outerwear': 1,
            'shoes': 3,
            'accessories': 4
        }
        
        candidates.sort(key=lambda x: category_priority.get(
            x['semantics'].get('category', 'accessories'), 999
        ))
        
        selected = candidates[0]
        logger.info(f"Selected seed by priority: {selected['semantics'].get('display_name')} ({selected['semantics'].get('category')})")
        return selected
    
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
    
    async def _analyze_frame_batched(self, frame_bytes: bytes) -> Dict:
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
        logger.info("🔄 Using BATCHED frame analysis (single API call)")
        return await self.llm_client.analyze_frame_comprehensive_async(
            image_data=frame_bytes,
            include_clipseg_prompt=True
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
            result = await self.llm_client.analyze_with_vision_async(
                prompt=prompt,
                images=[frame_bytes]
            )

            # Extract text from result
            if isinstance(result, dict):
                classification = result.get('response', '').strip().lower()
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
            result = await self.llm_client.analyze_with_vision_async(
                prompt=prompt,
                images=[frame_bytes]
            )

            # Extract text from result
            if isinstance(result, dict):
                prompt_text = result.get('response', 'clothing item being held up').strip()
            else:
                prompt_text = str(result).strip()
            
            return prompt_text
        
        except Exception as e:
            logger.error(f"Prompt generation failed: {e}")
            # Fallback generic prompt
            return "clothing item being held up"
    
    async def classify_reference_image(self, image_data: bytes) -> Dict:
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
- Pinterest boards → C (style inspiration)
- Vacation destinations → D (location vibe)
- Architecture with aesthetic → D (can extract colors/vibe)
- Random unrelated content → E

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
                temperature=0.3  # Lower temperature for consistent classification
            )
            
            # Parse result
            type_letter = result.get('type', 'E').upper()
            
            # Map letter to type name
            type_map = {
                'A': 'outfit',
                'B': 'item',
                'C': 'inspiration',
                'D': 'location',
                'E': 'unknown'
            }
            
            image_type = type_map.get(type_letter, 'unknown')
            confidence = float(result.get('confidence', 0.5))
            usable_for = result.get('usable_for', [])
            description = result.get('brief_description', 'reference image')
            
            logger.info(f"✓ Reference classified: {image_type} (confidence={confidence:.2f})")
            
            return {
                'type': image_type,
                'confidence': confidence,
                'usable_for': usable_for,
                'description': description
            }
        
        except Exception as e:
            logger.error(f"Reference image classification failed: {e}")
            # Return safe default
            return {
                'type': 'unknown',
                'confidence': 0.0,
                'usable_for': [],
                'description': 'unable to classify'
            }
    
    async def _extract_item_semantics(self, cutout_image: np.ndarray) -> Dict:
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
        _, buffer = cv2.imencode('.jpg', cutout_rgb)
        cutout_bytes = buffer.tobytes()
        
        prompt = """Analyze this clothing item and extract the following attributes.

IMPORTANT: This image may contain digital compression artifacts — vertical banding, block patterns, or slight color noise on smooth surfaces. These are encoding artifacts, not actual fabric texture. Base your material and texture assessment on the garment's overall silhouette, drape, color uniformity, and construction — not on fine surface detail noise.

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
            result = await self.llm_client.analyze_with_vision_async(
                prompt=prompt,
                images=[cutout_bytes]
            )
            
            # Result should already be a dict with the JSON
            if isinstance(result, dict) and 'base_category' in result:
                return result
            elif isinstance(result, dict) and 'response' in result:
                # Try to parse response field as JSON
                import json
                return json.loads(result['response'])
            else:
                # Fallback
                logger.warning(f"Unexpected result format: {result}")
                raise ValueError("Unexpected result format")
        
        except Exception as e:
            logger.error(f"Semantic extraction failed: {e}")
            # Return minimal fallback
            return {
                'base_type': 'clothing item',
                'base_category': 'top',
                'display_name': 'clothing item',
                'color': 'unknown',
                'style': 'casual',
                'season': 'all-season',
                'material': 'cotton',
                'description': 'Clothing item',
                'formality': 5,
                'vibes': ['versatile'],
                'seasonality': 'all-season'
            }
    
    async def _process_handheld_item(self, frame_bytes: bytes) -> List[Dict]:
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
                model_name = cv_config['segmentation_model']
                logger.info(f"Loading {model_name} segmentation model for handheld...")

                if model_name == 'fashn':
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
                validation_config=None
            )

            if not items:
                # FASHN found nothing — fall back to CLIPSeg with text prompt
                logger.warning("FASHN found no items, falling back to CLIPSeg...")
                clipseg_prompt = await self._generate_clipseg_prompt(frame_bytes)
                logger.info(f"CLIPSeg fallback prompt: {clipseg_prompt}")

                if self.clipseg is None:
                    self.clipseg = CLIPSegClothingSegmentor()

                temp_path = "/tmp/mira_temp_frame.jpg"
                cv2.imwrite(temp_path, frame)

                image_array, mask = self.clipseg.segment_with_prompt(
                    image_path=temp_path,
                    text_prompt=clipseg_prompt,
                    threshold=0.4
                )
                cutout = self.clipseg.crop_clothing_item(image_array, mask)

                if cutout is None:
                    logger.warning("CLIPSeg fallback also failed")
                    return []

                cutout_pil = Image.fromarray(cutout, mode='RGBA')
                seg_category = None
            else:
                item = items[0]
                logger.info(f"FASHN segmented handheld item: category={item.category}")
                cutout_pil = Image.fromarray(item.cutout_png, mode='RGBA')
                seg_category = item.category

            # Convert RGBA to RGB (white bg) for downstream
            bg = Image.new('RGB', cutout_pil.size, (255, 255, 255))
            bg.paste(cutout_pil, mask=cutout_pil.split()[3])
            cutout_rgb = np.array(bg)

            # Extract semantics
            logger.info("Extracting semantic attributes...")
            semantics = await self._extract_item_semantics(cutout_rgb)

            # Use FASHN's category if semantics didn't provide one
            if seg_category and not semantics.get('base_category'):
                semantics['base_category'] = seg_category

            # Generate embeddings
            self._ensure_cv_models_loaded()
            logger.info("Generating FashionCLIP embeddings...")

            image_embedding = generate_image_embedding(
                self.fashionclip_model,
                self.fashionclip_processor,
                bg
            )

            text_embedding = generate_text_embedding(
                semantics.get('description', 'clothing item'),
                self.fashionclip_model,
                self.fashionclip_processor
            )

            return [{
                'cutout': np.array(cutout_pil),
                'semantics': semantics,
                'image_embedding': image_embedding.tolist(),
                'text_embedding': text_embedding.tolist()
            }]

        except Exception as e:
            logger.error(f"Handheld processing failed: {e}", exc_info=True)
            return []
    
    async def _process_worn_items(self, frame_bytes: bytes) -> List[Dict]:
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
                model_name = cv_config['segmentation_model']
                logger.info(f"Loading {model_name} segmentation model...")
                
                if model_name == 'fashn':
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
                validation_config=None  # Use defaults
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
                    cutout_pil = Image.fromarray(item.cutout_png, mode='RGBA')
                    
                    # Convert to RGB for processing
                    bg = Image.new('RGB', cutout_pil.size, (255, 255, 255))
                    bg.paste(cutout_pil, mask=cutout_pil.split()[3])
                    cutout_rgb = bg
                    cutout = np.array(cutout_rgb)
                    
                    # Save cutouts to disk
                    temp_output_dir = "/tmp/mira_segmented_items"
                    Path(temp_output_dir).mkdir(exist_ok=True)
                    
                    item_filename = f"{item.category}_{hash(item.cutout_png.tobytes()) & 0xFFFFFFFF}"
                    backend_path = f"{temp_output_dir}/{item_filename}_backend.png"
                    display_path = f"{temp_output_dir}/{item_filename}_display.png"
                    
                    cutout_pil.save(backend_path, format='PNG')
                    cutout_pil.save(display_path, format='PNG')
                    
                    # Extract semantics (LLM returns color/style/material, NOT category)
                    semantics = await self._extract_item_semantics(cutout)
                    # Add category from segmentation
                    semantics['base_category'] = item.category
                    
                    # Generate embeddings
                    image_embedding = generate_image_embedding(
                        self.fashionclip_model,
                        self.fashionclip_processor,
                        cutout_rgb
                    )
                    
                    text_embedding = generate_text_embedding(
                        semantics.get('description', 'clothing item'),
                        self.fashionclip_model,
                        self.fashionclip_processor
                    )
                    
                    processed_items.append({
                        'cutout': cutout,
                        'backend_path': backend_path,
                        'display_path': display_path,
                        'semantics': semantics,
                        'image_embedding': image_embedding.tolist(),
                        'text_embedding': text_embedding.tolist(),
                        'metadata': item.item_metadata  # Include segmentation metadata
                    })
                
                except Exception as e:
                    logger.error(f"Failed to process item: {e}")
                    continue
            
            logger.info(f"Successfully processed {len(processed_items)} items")
            return processed_items
        
        except Exception as e:
            logger.error(f"Worn items processing failed: {e}", exc_info=True)
            return []
    
    async def _process_handheld_item_batched(
        self,
        frame_bytes: bytes,
        batched_analysis: Dict
    ) -> List[Dict]:
        """
        Process handheld item using FASHN segmentation + PRE-COMPUTED batched semantics.

        Uses FASHN (SegFormer B2) for segmentation — produces cleaner cutouts than CLIPSeg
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
                model_name = cv_config['segmentation_model']
                logger.info(f"Loading {model_name} segmentation model for handheld...")

                if model_name == 'fashn':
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
                validation_config=None
            )

            if not items:
                # FASHN found nothing — fall back to CLIPSeg with text prompt
                clipseg_prompt = batched_analysis.get('clipseg_prompt', 'clothing item being held')
                logger.warning(f"FASHN found no items, falling back to CLIPSeg with prompt: {clipseg_prompt}")

                if self.clipseg is None:
                    self.clipseg = CLIPSegClothingSegmentor()

                temp_path = "/tmp/mira_temp_frame.jpg"
                cv2.imwrite(temp_path, frame)

                image_array, mask = self.clipseg.segment_with_prompt(
                    image_path=temp_path,
                    text_prompt=clipseg_prompt,
                    threshold=0.4
                )
                cutout = self.clipseg.crop_clothing_item(image_array, mask)

                if cutout is None:
                    logger.warning("CLIPSeg fallback also failed to extract item")
                    return []

                # CLIPSeg returns RGBA numpy array
                cutout_pil = Image.fromarray(cutout, mode='RGBA')
                seg_category = None
                logger.info("CLIPSeg fallback succeeded")
            else:
                # FASHN succeeded — pick the item matching GPT-4V's detected category.
                # FASHN is a human parser, so a shoe photo with a model's leg may
                # return pants + shoes + top.  Use batched_analysis to pick the right one.
                target_cat = None
                detected = batched_analysis.get('items_detected', [])
                if detected:
                    target_cat = detected[0].get('base_category')

                if target_cat and len(items) > 1:
                    matching = [it for it in items if it.category == target_cat]
                    if matching:
                        item = max(matching, key=lambda it: it.mask.sum())
                        logger.info(f"FASHN multi-detect: picked '{item.category}' matching "
                                   f"GPT-4V target '{target_cat}' (from {len(items)} items)")
                    else:
                        item = max(items, key=lambda it: it.mask.sum())
                        logger.warning(f"FASHN multi-detect: no match for target '{target_cat}', "
                                      f"using largest mask '{item.category}'")
                else:
                    item = max(items, key=lambda it: it.mask.sum())

                logger.info(f"FASHN segmented handheld item: category={item.category}, "
                           f"cutout={item.cutout_png.shape}")
                cutout_pil = Image.fromarray(item.cutout_png, mode='RGBA')
                seg_category = item.category

            # Convert RGBA to RGB (white bg) for embeddings
            bg = Image.new('RGB', cutout_pil.size, (255, 255, 255))
            bg.paste(cutout_pil, mask=cutout_pil.split()[3])
            cutout_rgb = np.array(bg)

            # Use semantics from batched analysis (NO EXTRA API CALL)
            if batched_analysis.get('items_detected'):
                semantics = batched_analysis['items_detected'][0]
                logger.info(f"Using batched semantics: {semantics.get('display_name')}")
            else:
                logger.warning("Batched semantics missing, falling back to separate call")
                semantics = await self._extract_item_semantics(cutout_rgb)

            # Use FASHN's category if batched analysis didn't provide one
            if seg_category and not semantics.get('base_category'):
                semantics['base_category'] = seg_category
                logger.info(f"Using FASHN category: {seg_category}")

            # Generate embeddings (local model - no API call)
            self._ensure_cv_models_loaded()
            logger.info("Generating FashionCLIP embeddings...")
            image_embedding = generate_image_embedding(
                self.fashionclip_model,
                self.fashionclip_processor,
                bg
            )

            text_embedding = generate_text_embedding(
                semantics.get('description', 'clothing item'),
                self.fashionclip_model,
                self.fashionclip_processor
            )

            # Save cutout images (backend PNG + display JPG)
            from utils.image_utils import create_display_image
            output_dir = Path("/tmp/mira_segmented_items")
            output_dir.mkdir(exist_ok=True)

            # Backend: RGBA PNG with transparency
            backend_path = output_dir / f"handheld_item_backend.png"
            cutout_pil.save(str(backend_path), format='PNG')

            # Display: Normalized JPEG on dark background
            display_path = output_dir / f"handheld_item_display.jpg"
            category = semantics.get('base_category', seg_category)
            display_bytes = create_display_image(cutout_pil, category=category)
            with open(str(display_path), 'wb') as f:
                f.write(display_bytes)

            return [{
                'backend_path': str(backend_path),
                'display_path': str(display_path),
                'cutout': np.array(cutout_pil),
                'semantics': semantics,
                'image_embedding': image_embedding.tolist(),
                'text_embedding': text_embedding.tolist()
            }]

        except Exception as e:
            logger.error(f"Batched handheld processing failed: {e}", exc_info=True)
            return []

    async def _process_nonworn_item_bg_removal(
        self,
        frame_bytes: bytes,
        batched_analysis: Dict
    ) -> List[Dict]:
        """
        Process non-worn item using rembg background removal instead of FASHN.

        FASHN is a human parser — it needs a body to segment against. For non-worn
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
            import rembg
            from uuid import uuid4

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
                proc_img = image_pil.resize(
                    (int(orig_w * scale), int(orig_h * scale)), Image.LANCZOS
                )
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
            alpha = np.array(result_pil.getchannel('A'))
            mask = (alpha > 128).astype(np.uint8)

            # Mask quality check 1: area ratio bounds
            mask_area_ratio = mask.sum() / (mask.shape[0] * mask.shape[1])
            fallback_needed = False
            used_model = model_name

            if mask_area_ratio < 0.05 or mask_area_ratio > 0.90:
                logger.warning(
                    f"rembg {model_name} suspicious mask area: {mask_area_ratio:.3f} — trying fallback"
                )
                fallback_needed = True

            # Mask quality check 2: connected component count (catches fragmentation)
            # Uses cv2.connectedComponents (explicit dep) instead of scipy.ndimage
            if not fallback_needed:
                num_labels, labeled = cv2.connectedComponents(mask)
                if num_labels > 1:  # label 0 is background
                    component_sizes = [
                        np.sum(labeled == lbl)
                        for lbl in range(1, num_labels)
                    ]
                    significant_components = sum(
                        1 for s in component_sizes if s > mask.size * 0.02
                    )
                    if significant_components > 3:
                        logger.warning(
                            f"rembg {model_name} fragmented mask: "
                            f"{significant_components} significant components — trying fallback"
                        )
                        fallback_needed = True

            # Fallback: try isnet-general-use (NOT FASHN — FASHN is worse on non-worn items)
            if fallback_needed:
                if self._bg_removal_fallback_session is None:
                    logger.info("Loading rembg fallback session: isnet-general-use...")
                    self._bg_removal_fallback_session = rembg.new_session("isnet-general-use")

                logger.info("Running rembg fallback (isnet-general-use)...")
                result_pil = rembg.remove(proc_img, session=self._bg_removal_fallback_session)
                result_pil = result_pil.convert("RGBA")
                if result_pil.size != (orig_w, orig_h):
                    result_pil = result_pil.resize((orig_w, orig_h), Image.LANCZOS)

                alpha = np.array(result_pil.getchannel('A'))
                mask = (alpha > 128).astype(np.uint8)
                mask_area_ratio = mask.sum() / (mask.shape[0] * mask.shape[1])
                used_model = "isnet-general-use"

                # Check area bounds on fallback
                if mask_area_ratio < 0.05 or mask_area_ratio > 0.90:
                    logger.warning(
                        f"Both rembg models failed (isnet area={mask_area_ratio:.3f}). "
                        f"Falling back to FASHN pipeline."
                    )
                    return await self._process_handheld_item_batched(frame_bytes, batched_analysis)

                # Check fragmentation on fallback too
                num_labels, labeled = cv2.connectedComponents(mask)
                if num_labels > 1:
                    component_sizes = [
                        np.sum(labeled == lbl)
                        for lbl in range(1, num_labels)
                    ]
                    significant_components = sum(
                        1 for s in component_sizes if s > mask.size * 0.02
                    )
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
            cutout_pil = Image.fromarray(rgba_array, mode='RGBA')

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
            bg = Image.new('RGB', cutout_pil.size, (255, 255, 255))
            bg.paste(cutout_pil, mask=cutout_pil.split()[3])
            cutout_rgb = np.array(bg)

            # Use semantics from batched analysis (NO EXTRA API CALL)
            if batched_analysis.get('items_detected'):
                semantics = batched_analysis['items_detected'][0]
                logger.info(f"Using batched semantics: {semantics.get('display_name')}")
            else:
                logger.warning("Batched semantics missing, falling back to separate call")
                semantics = await self._extract_item_semantics(cutout_rgb)

            # Generate embeddings (local model - no API call)
            self._ensure_cv_models_loaded()
            logger.info("Generating FashionCLIP embeddings...")
            image_embedding = generate_image_embedding(
                self.fashionclip_model,
                self.fashionclip_processor,
                bg
            )

            text_embedding = generate_text_embedding(
                semantics.get('description', 'clothing item'),
                self.fashionclip_model,
                self.fashionclip_processor
            )

            # Save cutout images (backend PNG + display JPG)
            # UUID filenames prevent collisions under concurrent requests
            from utils.image_utils import create_display_image
            output_dir = Path("/tmp/mira_segmented_items")
            output_dir.mkdir(exist_ok=True)
            item_uid = uuid4().hex[:12]

            # Backend: RGBA PNG with transparency
            backend_path = output_dir / f"nonworn_{item_uid}_backend.png"
            cutout_pil.save(str(backend_path), format='PNG')

            # Display: Normalized JPEG on dark background
            display_path = output_dir / f"nonworn_{item_uid}_display.jpg"
            category = semantics.get('base_category')
            display_bytes = create_display_image(cutout_pil, category=category)
            with open(str(display_path), 'wb') as f:
                f.write(display_bytes)

            return [{
                'backend_path': str(backend_path),
                'display_path': str(display_path),
                'cutout': np.array(cutout_pil),
                'semantics': semantics,
                'image_embedding': image_embedding.tolist(),
                'text_embedding': text_embedding.tolist()
            }]

        except Exception as e:
            logger.error(f"Non-worn bg-removal processing failed: {e}", exc_info=True)
            # Fall back to FASHN pipeline on any unexpected error
            logger.warning("Falling back to FASHN pipeline after bg-removal error")
            return await self._process_handheld_item_batched(frame_bytes, batched_analysis)

    async def _process_worn_items_batched(
        self, 
        frame_bytes: bytes,
        batched_analysis: Dict
    ) -> List[Dict]:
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
                model_name = cv_config['segmentation_model']
                logger.info(f"Loading {model_name} segmentation model...")
                
                if model_name == 'fashn':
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
                validation_config=None
            )
            
            if not items:
                logger.warning("No clothing items extracted")
                return []
            
            logger.info(f"Segmented {len(items)} items: {[item.category for item in items]}")
            
            # Get pre-computed semantics from batched analysis
            batched_items = batched_analysis.get('items_detected', [])
            
            # Process each extracted item
            processed_items = []
            self._ensure_cv_models_loaded()
            
            temp_output_dir = "/tmp/mira_segmented_items"
            Path(temp_output_dir).mkdir(exist_ok=True)
            
            for idx, item in enumerate(items):
                try:
                    # Convert RGBA cutout to PIL Image
                    cutout_pil = Image.fromarray(item.cutout_png, mode='RGBA')
                    
                    # Convert to RGB for processing
                    bg = Image.new('RGB', cutout_pil.size, (255, 255, 255))
                    bg.paste(cutout_pil, mask=cutout_pil.split()[3])
                    cutout_rgb = bg
                    cutout = np.array(cutout_rgb)
                    
                    # Save cutouts
                    from utils.image_utils import create_display_image
                    item_filename = f"{item.category}_{hash(item.cutout_png.tobytes()) & 0xFFFFFFFF}"
                    backend_path = f"{temp_output_dir}/{item_filename}_backend.png"
                    display_path = f"{temp_output_dir}/{item_filename}_display.jpg"

                    # Backend: RGBA PNG with transparency (source of truth)
                    cutout_pil.save(backend_path, format='PNG')

                    # Display: Normalized JPEG on dark background
                    display_bytes = create_display_image(cutout_pil, category=item.category)
                    with open(display_path, 'wb') as f:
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
                    openai_category = semantics.get('base_category', 'unknown')
                    if seg_category != openai_category:
                        logger.warning(
                            f"Category disagreement for item {idx}: "
                            f"segmentation={seg_category}, openai={openai_category}. "
                            f"Using OpenAI's category."
                        )
                    # OpenAI owns category; segmentation owns the mask/crop
                    if not semantics.get('base_category'):
                        semantics['base_category'] = seg_category
                    
                    # Generate embeddings (local model - no API call)
                    image_embedding = generate_image_embedding(
                        self.fashionclip_model,
                        self.fashionclip_processor,
                        cutout_rgb
                    )
                    
                    text_embedding = generate_text_embedding(
                        semantics.get('description', 'clothing item'),
                        self.fashionclip_model,
                        self.fashionclip_processor
                    )
                    
                    processed_items.append({
                        'cutout': cutout,
                        'backend_path': backend_path,
                        'display_path': display_path,
                        'semantics': semantics,
                        'image_embedding': image_embedding.tolist(),
                        'text_embedding': text_embedding.tolist(),
                        'metadata': item.item_metadata
                    })
                
                except Exception as e:
                    logger.error(f"Failed to process item {idx}: {e}")
                    continue
            
            logger.info(f"Successfully processed {len(processed_items)} items (batched)")
            return processed_items
        
        except Exception as e:
            logger.error(f"Batched worn items processing failed: {e}", exc_info=True)
            return []
    
    # ============================================
    # HANDLER: CLOSET OPERATIONS
    # ============================================
    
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
                logger.info("🔄 Worn jewelry-only detected — routing to CLIPSeg pipeline for extraction")
                processed_items = await self._process_handheld_item_batched(
                    self.state.current_frame, batched_analysis
                )
            elif is_jewelry_only and (image_type == "handheld" or image_type == "laid_flat"):
                # Handheld jewelry → CLIPSeg
                logger.info(f"Using CLIPSeg pipeline for {image_type} jewelry")
                processed_items = await self._process_handheld_item_batched(
                    self.state.current_frame, batched_analysis
                )
            elif image_type == "handheld" or image_type == "laid_flat":
                # Non-worn clothing → bg-removal if enabled, else FASHN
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
                        logger.info(f"   ⏭️ Skipping {category} (not in allowed categories: {ALLOWED_CATEGORIES})")
                        continue

                    # Skip excluded base types (bags, accessories, etc.)
                    if base_type in EXCLUDED_BASE_TYPES:
                        logger.info(f"   ⏭️ Skipping {base_type} (excluded type)")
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
                    
                    logger.info(f"   ✅ Saved {category} item {item_id} to closet")
                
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
        import re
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
        import re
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
            import base64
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
    
    async def _handle_general_chat(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """Handle: Greetings, thanks, casual conversation"""
        
        chat_type = classify_chat_type(user_input)
        
        # For simple greetings/thanks/goodbye, use quick hardcoded responses
        # These are so common that LLM would be overkill
        quick_responses = {
            'greeting': "Hey! What are we working on today?",
            'goodbye': "See you! Your closet's not going anywhere.",
        }
        
        if chat_type in quick_responses:
            return {
                'response': quick_responses[chat_type],
                'data': None
            }
        
        # For thanks, confirmations, and unknown - use LLM for natural response
        from controller.eura_persona import get_system_prompt
        system_msg = get_system_prompt("general_chat", self.modality, user_context_block=self._get_taste_context_block())
        user_msg = (
            f'The user just said: "{user_input[:2000]}"\n\n'
            "Respond naturally and briefly (1 sentence max).\n"
            "- If they're saying thanks: acknowledge warmly\n"
            "- If they're confirming (yes, ok, sure): acknowledge and ask what's next\n"
            "- Otherwise: respond and keep it fashion-related if relevant\n\n"
            "Your response (1 sentence only):"
        )

        try:
            result = await self.llm_client.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=50,
                temperature=0.7,
                system_message=system_msg,
            )
            # analyze_with_text returns {"response": content} for non-JSON
            if isinstance(result, dict):
                response_text = result.get('response', str(result))
            else:
                response_text = str(result)
            response_text = response_text.strip().strip('"')
        except Exception as e:
            logger.warning(f"LLM failed for general_chat, using fallback: {e}")
            response_text = format_general_chat_response(chat_type)
        
        return {
            'response': response_text,
            'data': None
        }
    
    async def _handle_small_talk(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """Handle: Casual conversation, emotional sharing, personal updates"""
        
        try:
            # Use OpenAI for empathetic, context-aware responses
            from controller.eura_persona import get_system_prompt
            system_msg = get_system_prompt("small_talk", self.modality, user_context_block=self._get_taste_context_block())
            user_msg = (
                f'The user just said: "{user_input[:2000]}"\n\n'
                "Respond warmly and empathetically. Keep it brief (1-2 sentences). "
                "If appropriate, gently connect to fashion/style, but prioritize being supportive.\n\n"
                "Your response:"
            )

            result = await self.llm_client.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=100,
                temperature=0.7,
                system_message=system_msg,
            )

            response_text = result.get('response', "I hear you. Want to talk style or just hang?")

            return {
                'response': response_text,
                'data': None
            }

        except Exception as e:
            logger.error(f"Small talk handler failed: {e}")
            # Fallback response
            return {
                'response': "I hear you. Want to talk style or just hang?",
                'data': None
            }
    
    @staticmethod
    def _infer_category_from_name(item_name: str) -> Optional[str]:
        """Extract garment category from a natural language item name.

        Uses the clothing taxonomy to map type keywords to canonical categories.
        E.g., "navy blazer" → "top", "white sneakers" → "shoes"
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
            import base64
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

    async def _handle_wardrobe_analytics(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """Handle: 'What are my most versatile pieces?' """
        try:
            from services.compatibility import get_most_versatile_items

            # Get top versatile items from graph
            versatile = get_most_versatile_items(self.user_id, self.db, k=5)

            if not versatile:
                return {
                    'response': "I don't have enough data yet to identify your most versatile pieces. Keep building outfits and I'll learn which pieces work best!",
                    'data': None
                }

            # Build response
            import base64
            items_data = []
            item_descriptions = []

            for i, item in enumerate(versatile, 1):
                name = item.get('name') or f"{item.get('color', '')} {item.get('category', '')}".strip()
                edge_count = item.get('_edge_count', 0)
                avg_score = item.get('_avg_compatibility', 0)

                item_descriptions.append(f"{name} — pairs with {edge_count} items")

                # Encode image for frontend
                item_copy = dict(item)
                display_img = item_copy.get('display_image_data')
                if display_img:
                    item_copy['image_base64'] = base64.b64encode(display_img).decode('utf-8')
                    item_copy.pop('display_image_data', None)
                item_copy.pop('image_data', None)
                item_copy.pop('image_embedding', None)
                item_copy.pop('text_embedding', None)
                items_data.append(item_copy)

            # Natural voice-friendly response
            top_name = versatile[0].get('name') or f"{versatile[0].get('color', '')} {versatile[0].get('category', '')}".strip()
            response = f"Your most versatile piece is your {top_name}! Here are your top {len(versatile)} wardrobe workhorses: {', '.join(item_descriptions)}."

            return {
                'response': response,
                'data': {
                    'items': items_data,
                    'count': len(items_data),
                    'analytics_type': 'versatile_pieces'
                }
            }

        except Exception as e:
            logger.error(f"Wardrobe analytics handler failed: {e}")
            return {
                'response': "I had trouble analyzing your wardrobe. Let me try again later!",
                'data': None
            }

    async def _handle_fashion_question(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """Handle: General fashion questions, styling advice, fashion knowledge — with closet awareness"""

        try:
            # Skip expensive closet queries for generic fashion questions
            # that don't reference the user's wardrobe
            input_lower = user_input.lower()
            input_words = set(input_lower.split())
            needs_closet = bool(input_words & {'my', 'mine', 'closet', 'wardrobe', 'own', 'outfit', 'wear', 'wearing'}) or \
                           any(phrase in input_lower for phrase in (
                               'i own', 'i bought', 'i wear', 'my clothes', 'my items',
                               'i have', 'i got', 'pair with', 'go with', 'match with',
                               'style my', 'dress for', 'what to wear', 'what should i wear',
                           ))

            # Build closet context for personalized answers
            closet_context = ""
            if not needs_closet:
                logger.info("Skipping closet context for generic fashion question")
            else:
                try:
                    from services.compatibility import get_connectivity_stats, get_orphan_items
                    from collections import Counter

                    items = get_closet_items(self.user_id)
                    if items:
                        # Category breakdown
                        categories = Counter(item.get('category', 'unknown') for item in items)
                        cat_summary = ", ".join(f"{count} {cat}" for cat, count in categories.most_common(6))

                        # Top colors
                        colors = Counter(item.get('color', '').lower() for item in items if item.get('color'))
                        color_summary = ", ".join(color for color, _ in colors.most_common(5))

                        # Graph stats
                        stats = get_connectivity_stats(self.user_id, self.db)
                        avg_compat = stats.get('avg_score', 0)

                        # Orphan items (hard to pair)
                        orphan_ids = get_orphan_items(self.user_id, self.db, threshold=0.3)
                        orphan_items = self.db.get_items_batch(orphan_ids) if orphan_ids else {}
                        orphan_desc = ", ".join(
                            f"{item.get('name') or (item.get('color', '') + ' ' + item.get('category', '')).strip()}"
                            for item in list(orphan_items.values())[:3]
                        ) if orphan_items else "none identified"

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
            system_msg = get_system_prompt("fashion_question", self.modality, user_context_block=combined_context)
            if needs_closet:
                user_msg = (
                    f'The user asked: "{user_input[:2000]}"\n\n'
                    "Provide helpful, accurate fashion advice. Be conversational and concise (2-4 sentences). "
                    "Focus on practical, actionable tips.\n"
                    "When relevant, reference what's actually in their closet — suggest pairings with items they own, or note gaps they could fill.\n"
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

            result = await self.llm_client.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=250,
                temperature=0.7,
                system_message=system_msg,
            )

            response_text = result.get('response', "Good question — can you give me a bit more detail so I can be specific?")

            return {
                'response': response_text,
                'data': {'question': user_input}
            }

        except Exception as e:
            logger.error(f"Fashion question handler failed: {e}")
            # Fallback response
            return {
                'response': "Good question — can you give me a bit more detail so I can be specific?",
                'data': None
            }
    
    async def _handle_unclear_request(
        self,
        params: Dict,
        user_input: str,
        context: Dict
    ) -> Dict:
        """Handle: Cannot understand what user wants - ABSOLUTE LAST RESORT"""
        import random
        
        # Short, natural responses - rotate to feel less robotic
        responses = [
            "Sorry, I didn't catch that. Could you say it again?",
            "Hmm, I'm not sure what you mean. Could you rephrase that?",
            "I didn't quite get that. What would you like help with?",
            "Could you say that differently? I want to make sure I understand.",
        ]
        
        return {
            'response': random.choice(responses),
            'data': None
        }
