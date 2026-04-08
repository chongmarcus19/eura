"""
Mira Controller - Main orchestration layer.
Handles user interactions, intent classification, workflow execution, and response formatting.
"""

import asyncio
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

import async_timeout

from utils.perf import PerfTimer, perf_logger

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

# Import memory model
from api.models import UserMemoryModel
from controller.clarification import ClarificationMixin
from controller.handlers.chat_handlers import ChatHandlersMixin
from controller.handlers.closet_handlers import ClosetHandlersMixin
from controller.handlers.generation_handlers import GenerationHandlersMixin
from controller.handlers.rating_handlers import RatingHandlersMixin
from controller.handlers.scheduling_handlers import SchedulingHandlersMixin
from controller.handlers.selection_handlers import SelectionHandlersMixin
from controller.image_processing import ImageProcessingMixin
from controller.intent_classifier import classify_intents
from controller.response_combiner import combine_responses
from controller.response_formatter import format_error_response
from controller.session_state import SessionState

# Import mixins
from controller.taste_context import TasteContextMixin

# Import LLM services
from services.llm import OpenAIClient

# Import database
from services.storage import ClosetDatabase

logger = logging.getLogger(__name__)

# Per-handler execution timeouts (seconds).
# Prevents a single hung handler from consuming the full 90s global timeout.
_HANDLER_TIMEOUTS = {
    "generate_outfit": 45,
    "refine_outfit": 45,
    "select_previous": 10,
    "reject_item": 15,
    "rate_outfit": 20,
    "analyze_outfit": 20,
    "find_complementary": 20,
    "check_compatibility": 15,
    "suggest_improvements": 15,
    "add_to_closet": 15,
    "remove_from_closet": 10,
    "get_item_info": 10,
    "show_closet": 10,
    "wardrobe_analytics": 15,
    "fashion_question": 10,
    "general_chat": 10,
    "small_talk": 10,
    "schedule_outfit": 10,
    "check_schedule": 10,
}  # Default for unlisted handlers (e.g. _handle_unclear_request): 15s


class MiraController(
    TasteContextMixin,
    ImageProcessingMixin,
    ClarificationMixin,
    GenerationHandlersMixin,
    RatingHandlersMixin,
    ClosetHandlersMixin,
    ChatHandlersMixin,
    SchedulingHandlersMixin,
    SelectionHandlersMixin,
):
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

    def __init__(self, user_id: str, session_id: str | None = None, modality: str = "text"):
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
        self._taste_context_cache: str | None = None
        self._taste_context_loaded_at: datetime | None = None
        self._extraction_turn_counter: int = 0
        self._user_profile_cache: dict | None = None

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
                return last_interaction["mira"]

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
                            self.state.awaiting_outcome_outfit_id, outcome, user_input=user_input
                        )
                    response = self._format_outcome_acknowledgement(outcome)
                    self.state.add_to_history(user_input, response, ["outcome_signal"])
                    if return_full_result:
                        return {"response": response, "data": {"outcome": outcome}}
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
                        current_flow=self.state.current_flow.value,  # NEW: Pass flow state
                    )

                # Handle clarification responses specially
                if intents and intents[0]["intent"] == "clarification_response":
                    # Route to outfit generation which handles clarification
                    result = await self._handle_outfit_generation(
                        params=intents[0].get("params", {}), user_input=user_input, context={}
                    )
                    self.state.add_to_history(user_input, result["response"], ["clarification_response"])

                    # Return full result with data if requested (for images)
                    if return_full_result:
                        return result
                    return result["response"]

                # Handle unclear requests
                if not intents or intents[0]["intent"] == "unclear":
                    response = await self._handle_unclear_request({}, user_input, {})
                    self.state.add_to_history(user_input, response["response"], ["unclear"])
                    return response["response"]

                # 2. Execute handlers in priority order
                responses = []
                execution_context = {}  # Pass data between handlers

                for intent_data in intents:
                    try:
                        with PerfTimer("handler_execution", user_id=self.user_id, intent=intent_data["intent"]):
                            result = await self._execute_handler(
                                intent=intent_data["intent"],
                                params=intent_data.get("params", {}),
                                user_input=user_input,
                                context=execution_context,
                            )

                        responses.append(result)
                        execution_context[intent_data["intent"]] = result

                    except Exception as e:
                        logger.error(f"Handler failed for {intent_data['intent']}: {e}")
                        error_response = {"response": format_error_response("api_error"), "data": None}
                        responses.append(error_response)

                # 3. Combine responses
                if len(responses) == 1:
                    final_response = responses[0]["response"]
                else:
                    with PerfTimer("response_combination", user_id=self.user_id):
                        final_response = await combine_responses(
                            responses=responses,
                            intents=intents,
                            original_request=user_input,
                            conversation_history=self.state.conversation_history,
                        )

                # 4. Update conversation history
                intent_names = [i["intent"] for i in intents]
                self.state.add_to_history(user_input, final_response, intent_names)

                # 5. Extract taste signals and memories (non-blocking, fire-and-forget)
                asyncio.create_task(
                    self._extract_signals_and_memories(
                        user_input=user_input,
                        response=final_response,
                        intents=intent_names,
                    )
                )

                logger.info(f"Response: {final_response[:100]}...")

                # Return full result with data if requested
                if return_full_result:
                    return {
                        "response": final_response,
                        "data": responses[0].get("data") if len(responses) == 1 else [r.get("data") for r in responses],
                    }

                return final_response

        except TimeoutError:
            logger.error("process_user_request timed out after 90s")
            timeout_msg = "Sorry, I'm having trouble right now — can you try that again?"
            if return_full_result:
                return {"response": timeout_msg, "data": None}
            return timeout_msg
        except Exception as e:
            logger.error(f"Request processing failed: {e}", exc_info=True)
            error_msg = format_error_response("unknown")
            if return_full_result:
                return {"response": error_msg, "data": None}
            return error_msg
        finally:
            perf_logger.info(
                json.dumps(
                    {
                        "op": "process_request_total",
                        "user": self.user_id[:8],
                        "ms": round((time.monotonic() - _req_perf_start) * 1000, 1),
                    }
                )
            )

    # ============================================
    # HANDLER ROUTING (Private)
    # ============================================

    async def _execute_handler(self, intent: str, params: dict, user_input: str, context: dict) -> dict:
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
            "analyze_outfit": self._handle_outfit_analysis,
            "rate_outfit": self._handle_outfit_rating,
            "generate_outfit": self._handle_outfit_generation,
            "refine_outfit": self._handle_refine_outfit,
            "select_previous": self._handle_select_previous,
            "reject_item": self._handle_reject_item,
            "suggest_improvements": self._handle_improvement_suggestions,
            "find_complementary": self._handle_complementary_search,
            "check_compatibility": self._handle_check_compatibility,
            "add_to_closet": self._handle_closet_addition,
            "remove_from_closet": self._handle_closet_removal,
            "get_item_info": self._handle_item_info_request,
            "show_closet": self._handle_show_closet,
            "wardrobe_analytics": self._handle_wardrobe_analytics,
            "general_chat": self._handle_general_chat,
            "small_talk": self._handle_small_talk,
            "fashion_question": self._handle_fashion_question,
            "schedule_outfit": self._handle_schedule_outfit,
            "check_schedule": self._handle_check_schedule,
        }

        handler = handlers.get(intent, self._handle_unclear_request)
        timeout = _HANDLER_TIMEOUTS.get(intent, 15)

        logger.info(f"Executing handler for: {intent} (timeout={timeout}s)")
        try:
            return await asyncio.wait_for(
                handler(params, user_input, context),
                timeout=timeout,
            )
        except TimeoutError:
            logger.error(f"Handler '{intent}' timed out after {timeout}s")
            return {
                "response": "Sorry, that's taking longer than expected. Want to try again?",
                "data": None,
            }
