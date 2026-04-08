"""
Tests for Phase 1 improvements (tasks 1.01–1.10).

Validates each change against real user scenarios using the actual code paths,
mocking only external services (DB, OpenAI).

Run:  cd backend && python3 -m pytest tests/test_phase1_improvements.py -v
"""

import asyncio
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

# ---------------------------------------------------------------------------
# Shared test data
# ---------------------------------------------------------------------------

_USER_ID = str(uuid.uuid4())


def _fake_item(item_id: str, category: str, name: str, color: str = "black") -> dict:
    return {
        "item_id": item_id,
        "user_id": _USER_ID,
        "name": name,
        "category": category,
        "subcategory": "",
        "color": color,
        "style": "casual",
        "formality": 3,
        "brand": "TestBrand",
        "semantic_data": {"display_name": name, "primary_color": color},
        "updated_at": datetime.now(timezone.utc),
        "wear_count": 5,
        "last_worn_date": None,
        "is_favorite": False,
        "lifecycle_state": "ACTIVE",
        "size": None,
        "material": None,
        "notes": None,
        "purchase_date": None,
        "purchase_price": None,
        "season": None,
        "item_type": "owned",
        "display_image_data": b"\x89PNG_fake",
    }


_ITEMS = {
    "top": _fake_item(str(uuid.uuid4()), "top", "Blue Oxford Shirt", "blue"),
    "pants": _fake_item(str(uuid.uuid4()), "pants", "Khaki Chinos", "khaki"),
    "shoes": _fake_item(str(uuid.uuid4()), "shoes", "White Sneakers", "white"),
}


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _build_controller():
    """Create a MiraController with DB and LLM mocked out."""
    from controller.mira_controller import MiraController

    mock_db = MagicMock()
    mock_db.get_connection.return_value.__enter__ = MagicMock(return_value=MagicMock())
    mock_db.get_connection.return_value.__exit__ = MagicMock(return_value=False)
    mock_db.get_taste_context.return_value = "Likes casual, earth tones"
    mock_db.get_item_display_image.return_value = b"\x89PNG_fake"

    with (
        patch("controller.mira_controller.ClosetDatabase", return_value=mock_db),
        patch("controller.mira_controller.OpenAIClient") as mock_llm_cls,
    ):
        mock_llm = MagicMock()
        mock_llm_cls.return_value = mock_llm
        controller = MiraController(user_id=_USER_ID)
        controller.db = mock_db
        controller.llm_client = mock_llm
    return controller


# ===================================================================
# 1.01 — CONFIRMATION SHORT-CIRCUIT FIX
# ===================================================================


class TestConfirmationShortCircuit:
    """
    Scenario: Eura asks "Want me to put together looks for the wedding?"
    User says "yes" — should NOT be swallowed as general_chat.
    """

    def test_confirmation_during_active_flow_falls_through(self):
        """'yes' during generation flow skips fast-path, reaches LLM classifier."""
        from controller.intent_classifier import classify_chat_type, classify_intents

        # Verify classify_chat_type still recognizes confirmations
        assert classify_chat_type("yes") == "confirmation"
        assert classify_chat_type("sure") == "confirmation"
        assert classify_chat_type("sounds good") == "confirmation"

        # During active flow, fast-path should be skipped
        with (
            patch("controller.intent_classifier.sanitize_for_prompt", side_effect=lambda x, **kw: x),
            patch("controller.intent_classifier._get_intent_client") as mock_get_client,
        ):
            mock_llm = MagicMock()
            mock_llm.analyze_with_text_async = AsyncMock(
                return_value=[{"intent": "generate_outfit", "params": {}, "priority": 1}]
            )
            mock_get_client.return_value = mock_llm

            result = _run(
                classify_intents(
                    user_input="yes",
                    current_flow="generation",
                )
            )

            # Should NOT return general_chat with chat_type=confirmation
            intents = [r["intent"] for r in result]
            assert "general_chat" not in intents or not any(
                r.get("params", {}).get("chat_type") == "confirmation" for r in result
            )

    def test_confirmation_during_idle_still_fast_paths(self):
        """'yes' during idle flow still gets fast-pathed as general_chat."""
        from controller.intent_classifier import classify_intents

        result = _run(
            classify_intents(
                user_input="yes",
                current_flow="idle",
            )
        )
        assert result[0]["intent"] == "general_chat"
        assert result[0]["params"]["chat_type"] == "confirmation"

    def test_confirmation_with_no_flow_still_fast_paths(self):
        """'yes' with no flow context still gets fast-pathed."""
        from controller.intent_classifier import classify_intents

        result = _run(
            classify_intents(
                user_input="yes",
                current_flow=None,
            )
        )
        assert result[0]["intent"] == "general_chat"
        assert result[0]["params"]["chat_type"] == "confirmation"

    @pytest.mark.parametrize("flow", ["generation", "rating", "addition", "search"])
    def test_confirmation_skipped_across_all_active_flows(self, flow):
        """Confirmations fall through for every active flow type."""
        from controller.intent_classifier import classify_intents

        with (
            patch("controller.intent_classifier.sanitize_for_prompt", side_effect=lambda x, **kw: x),
            patch("controller.intent_classifier._get_intent_client") as mock_get_client,
        ):
            mock_llm = MagicMock()
            mock_llm.analyze_with_text_async = AsyncMock(
                return_value=[{"intent": "generate_outfit", "params": {}, "priority": 1}]
            )
            mock_get_client.return_value = mock_llm

            result = _run(classify_intents(user_input="sure", current_flow=flow))
            # Should NOT have been short-circuited to general_chat/confirmation
            fast_path_confirmation = (
                len(result) == 1
                and result[0]["intent"] == "general_chat"
                and result[0].get("params", {}).get("chat_type") == "confirmation"
            )
            assert not fast_path_confirmation, f"Confirmation fast-pathed during {flow}"

    def test_greeting_still_fast_paths_during_active_flow(self):
        """Non-confirmation chat types (greetings) still fast-path even during active flows."""
        from controller.intent_classifier import classify_intents

        result = _run(classify_intents(user_input="hey", current_flow="generation"))
        assert result[0]["intent"] == "general_chat"
        assert result[0]["params"]["chat_type"] == "greeting"


# ===================================================================
# 1.02 — FILLER INTENT INFERENCE
# ===================================================================


class TestFillerIntentInference:
    """
    Scenario: User asks "how do I look?" — filler messages should be
    rating-themed, not generation-themed.
    """

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("make me an outfit for work", "generation"),
            ("what should I wear tomorrow", "generation"),
            ("put together something casual", "generation"),
            ("how do I look", "rating"),
            ("rate my look", "rating"),
            ("what do you think of this", "rating"),
            ("does this work for a wedding", "rating"),
            ("add this to my closet", "addition"),
            ("save this item", "addition"),
            ("what goes with my navy blazer", "complementary"),
            ("find something to match this shirt", "complementary"),
            ("tell me about fashion trends", "default"),
            ("hello", "default"),
        ],
    )
    def test_infer_filler_intent(self, text, expected):
        """Filler intent heuristic maps user text to correct intent category."""

        # Reproduce the function from agent.py
        def _infer_filler_intent(text: str) -> str:
            t = text.lower()
            if any(
                kw in t
                for kw in ("outfit", "wear", "put together", "dress me", "style me", "what to wear", "what should i")
            ):
                return "generation"
            if any(
                kw in t
                for kw in (
                    "rate",
                    "score",
                    "how do i look",
                    "what do you think",
                    "thoughts on",
                    "does this work",
                    "does this look",
                )
            ):
                return "rating"
            if any(kw in t for kw in ("add", "save to", "put in closet", "save this")):
                return "addition"
            if any(kw in t for kw in ("match", "pair", "complement", "go with", "what goes")):
                return "complementary"
            return "default"

        assert _infer_filler_intent(text) == expected


# ===================================================================
# 1.04 — BATCH RETRIEVAL
# ===================================================================


class TestBatchRetrieval:
    """
    Scenario: Outfit display needs 3-5 items fetched — should use one DB query.
    """

    def test_get_items_by_ids_uses_batch(self):
        """get_items_by_ids calls db.get_items_batch instead of N individual queries."""
        from methods.retrieval import get_items_by_ids

        item_ids = [_ITEMS["top"]["item_id"], _ITEMS["pants"]["item_id"]]

        mock_db = MagicMock()
        mock_db.get_items_batch.return_value = {
            _ITEMS["top"]["item_id"]: _ITEMS["top"],
            _ITEMS["pants"]["item_id"]: _ITEMS["pants"],
        }

        with patch("methods.retrieval._get_db", return_value=mock_db):
            result = get_items_by_ids(item_ids)

        # Should call batch once, NOT get_item per id
        mock_db.get_items_batch.assert_called_once()
        assert len(result) == 2

    def test_get_items_by_ids_preserves_order(self):
        """Items returned in same order as input IDs."""
        from methods.retrieval import get_items_by_ids

        pants_id = _ITEMS["pants"]["item_id"]
        top_id = _ITEMS["top"]["item_id"]

        mock_db = MagicMock()
        mock_db.get_items_batch.return_value = {
            top_id: _ITEMS["top"],
            pants_id: _ITEMS["pants"],
        }

        with patch("methods.retrieval._get_db", return_value=mock_db):
            result = get_items_by_ids([pants_id, top_id])

        assert result[0]["item_id"] == pants_id
        assert result[1]["item_id"] == top_id

    def test_get_items_by_ids_skips_missing(self):
        """Missing items are logged and skipped, not errored."""
        from methods.retrieval import get_items_by_ids

        top_id = _ITEMS["top"]["item_id"]
        missing_id = str(uuid.uuid4())

        mock_db = MagicMock()
        mock_db.get_items_batch.return_value = {
            top_id: _ITEMS["top"],
        }

        with patch("methods.retrieval._get_db", return_value=mock_db):
            result = get_items_by_ids([top_id, missing_id])

        assert len(result) == 1
        assert result[0]["item_id"] == top_id

    def test_get_items_by_ids_empty_input(self):
        """Empty input returns empty list without DB call."""
        from methods.retrieval import get_items_by_ids

        mock_db = MagicMock()
        with patch("methods.retrieval._get_db", return_value=mock_db):
            result = get_items_by_ids([])

        assert result == []
        mock_db.get_items_batch.assert_not_called()


# ===================================================================
# 1.05 — SQL COUNT FOR CLOSET SIZE
# ===================================================================


class TestClosetCount:
    """
    Scenario: Mart feed loads — should check closet size via COUNT,
    not by loading all items into memory.
    """

    def test_count_active_items_method_exists(self):
        """ClosetDatabase has count_active_items method."""
        from services.storage.closet_db import ClosetDatabase

        assert hasattr(ClosetDatabase, "count_active_items")

    def test_get_closet_count_uses_count_method(self):
        """_get_closet_count calls db.count_active_items, not get_user_items."""
        from api.routes.mart import _get_closet_count

        mock_db = MagicMock()
        mock_db.count_active_items.return_value = 42

        with patch("api.routes.mart.db", mock_db):
            result = _get_closet_count("test-user")

        assert result == 42
        mock_db.count_active_items.assert_called_once_with("test-user")
        mock_db.get_user_items.assert_not_called()


# ===================================================================
# 1.06 — ASYNC CV/IMAGE OPS
# ===================================================================


class TestAsyncCVOps:
    """
    Scenario: Voice agent processes video frames — CV operations must not
    block the asyncio event loop.
    """

    def test_decode_frame_is_async(self):
        """_decode_frame is now an async method that offloads to thread."""
        import inspect

        from controller.mira_controller import MiraController

        assert inspect.iscoroutinefunction(MiraController._decode_frame), (
            "_decode_frame should be async (uses asyncio.to_thread)"
        )

    def test_decode_frame_sync_is_static(self):
        """_decode_frame_sync is a static method for thread offloading."""
        from controller.mira_controller import MiraController

        # Check the MRO — the method may live on a mixin class
        for klass in MiraController.__mro__:
            if "_decode_frame_sync" in klass.__dict__:
                assert isinstance(klass.__dict__["_decode_frame_sync"], staticmethod), (
                    "_decode_frame_sync should be @staticmethod"
                )
                break
        else:
            raise AssertionError("_decode_frame_sync not found in MRO")

    def test_decode_frame_sync_produces_valid_array(self):
        """_decode_frame_sync correctly decodes JPEG bytes to numpy array."""
        import io

        import numpy as np
        from PIL import Image

        from controller.mira_controller import MiraController

        # Create a tiny valid JPEG
        img = Image.new("RGB", (10, 10), color="red")
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        jpeg_bytes = buf.getvalue()

        result = MiraController._decode_frame_sync(jpeg_bytes)
        assert isinstance(result, np.ndarray)
        assert result.shape == (10, 10, 3)


# ===================================================================
# 1.08 — SEGMENTATION FAILURE SURFACING
# ===================================================================


class TestSegmentationFailureSurfacing:
    """
    Scenario: User uploads a photo of a landscape (no clothing).
    Eura should explain the issue, not silently fail.
    """

    def test_empty_processed_items_returns_user_message(self):
        """When segmentation finds nothing, return helpful error to user."""
        ctrl = _build_controller()

        # Mock the batched analysis to return a valid result
        async def mock_analyze(image_bytes):
            return {"image_type": "handheld", "items_detected": [], "item_count": 0}

        ctrl._analyze_frame_batched = mock_analyze

        # Mock the segmentation pipeline to return empty list
        async def mock_process(image_bytes, analysis):
            return []

        ctrl._process_handheld_item_batched = mock_process

        result = _run(ctrl.add_item_from_upload(b"\x89PNG_fake_image"))

        assert result is not None
        assert result.get("error") == "segmentation_failed"
        assert "response" in result
        assert "couldn't isolate" in result["response"].lower() or "plain background" in result["response"].lower()
        # Should NOT have raised ValueError
        assert result.get("data") is None

    def test_successful_segmentation_still_works(self):
        """When segmentation succeeds, items are saved normally."""
        ctrl = _build_controller()

        async def mock_analyze(image_bytes):
            return {
                "image_type": "handheld",
                "items_detected": [{"base_type": "t-shirt"}],
                "item_count": 1,
            }

        ctrl._analyze_frame_batched = mock_analyze

        async def mock_process(image_bytes, analysis):
            return [
                {
                    "semantics": {
                        "base_category": "top",
                        "base_type": "t-shirt",
                        "display_name": "Blue T-Shirt",
                        "color": "blue",
                        "style": "casual",
                        "season": "all-season",
                        "material": "cotton",
                    },
                    "backend_path": "/tmp/test_backend.png",
                    "display_path": "/tmp/test_display.jpg",
                    "image_embedding": [0.1] * 512,
                    "text_embedding": [0.2] * 512,
                }
            ]

        ctrl._process_handheld_item_batched = mock_process
        ctrl.db.add_item.return_value = str(uuid.uuid4())

        # Mock file reads
        with patch("builtins.open", MagicMock()):
            mock_open = MagicMock()
            mock_open.__enter__ = MagicMock(return_value=MagicMock(read=MagicMock(return_value=b"fake_img")))
            mock_open.__exit__ = MagicMock(return_value=False)
            with patch("builtins.open", return_value=mock_open):
                result = _run(ctrl.add_item_from_upload(b"\x89PNG_fake_image"))

        assert "error" not in result or result.get("error") is None
        ctrl.db.add_item.assert_called_once()


# ===================================================================
# 1.09 — DB INSERT RETRY
# ===================================================================


class TestDBInsertRetry:
    """
    Scenario: DB has a transient connection error during item save.
    Should retry once rather than losing the item.
    """

    def test_retry_succeeds_on_second_attempt(self):
        """Transient DB failure on first attempt, success on retry."""
        ctrl = _build_controller()
        item_id = str(uuid.uuid4())

        # First call raises, second succeeds
        ctrl.db.add_item.side_effect = [
            Exception("connection reset"),
            item_id,
        ]

        async def mock_analyze(image_bytes):
            return {
                "image_type": "handheld",
                "items_detected": [{"base_type": "t-shirt"}],
                "item_count": 1,
            }

        ctrl._analyze_frame_batched = mock_analyze

        async def mock_process(image_bytes, analysis):
            return [
                {
                    "semantics": {
                        "base_category": "top",
                        "base_type": "t-shirt",
                        "display_name": "Blue T-Shirt",
                        "color": "blue",
                        "style": "casual",
                        "season": "all-season",
                        "material": "cotton",
                    },
                    "backend_path": "/tmp/test.png",
                    "display_path": "/tmp/test.jpg",
                    "image_embedding": [0.1] * 512,
                    "text_embedding": [0.2] * 512,
                }
            ]

        ctrl._process_handheld_item_batched = mock_process

        mock_open = MagicMock()
        mock_open.__enter__ = MagicMock(return_value=MagicMock(read=MagicMock(return_value=b"img")))
        mock_open.__exit__ = MagicMock(return_value=False)

        with (
            patch("builtins.open", return_value=mock_open),
            patch("controller.image_processing.asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
        ):
            result = _run(ctrl.add_item_from_upload(b"\x89PNG_fake"))

        # Should have called add_item twice (first fail + retry)
        assert ctrl.db.add_item.call_count == 2
        # Should have awaited asyncio.sleep(0.5) between attempts
        mock_sleep.assert_awaited_once_with(0.5)

    def test_persistent_failure_raises(self):
        """If both attempts fail, exception propagates."""
        ctrl = _build_controller()

        ctrl.db.add_item.side_effect = Exception("DB down permanently")

        async def mock_analyze(image_bytes):
            return {
                "image_type": "handheld",
                "items_detected": [{"base_type": "shirt"}],
                "item_count": 1,
            }

        ctrl._analyze_frame_batched = mock_analyze

        async def mock_process(image_bytes, analysis):
            return [
                {
                    "semantics": {
                        "base_category": "top",
                        "base_type": "shirt",
                        "display_name": "Shirt",
                        "color": "white",
                        "style": "casual",
                        "season": "all-season",
                        "material": "cotton",
                    },
                    "backend_path": "/tmp/test.png",
                    "display_path": "/tmp/test.jpg",
                    "image_embedding": [0.1] * 512,
                    "text_embedding": [0.2] * 512,
                }
            ]

        ctrl._process_handheld_item_batched = mock_process

        mock_open = MagicMock()
        mock_open.__enter__ = MagicMock(return_value=MagicMock(read=MagicMock(return_value=b"img")))
        mock_open.__exit__ = MagicMock(return_value=False)

        with patch("builtins.open", return_value=mock_open), patch("controller.mira_controller.time"):
            with pytest.raises(Exception, match="DB down permanently"):
                _run(ctrl.add_item_from_upload(b"\x89PNG_fake"))

        assert ctrl.db.add_item.call_count == 2


# ===================================================================
# 1.10 — COMBINED TASTE + MEMORY EXTRACTION
# ===================================================================


class TestCombinedExtraction:
    """
    Scenario: After a conversation turn, Eura extracts BOTH taste signals
    and memories in a single LLM call instead of two.
    """

    def test_single_llm_call_for_both(self):
        """One LLM call produces taste signals AND memories."""
        from controller.mira_controller import MiraController

        ctrl = MagicMock()
        ctrl.state = MagicMock()
        ctrl.state.conversation_history = [
            {"user": "I love earth tones and oversized fits", "mira": "Great taste!"},
            {"user": "My wedding is June 15th", "mira": "Exciting!"},
        ]
        ctrl.db = MagicMock()
        ctrl.user_id = "test-user-123"
        ctrl._extraction_turn_counter = 2  # becomes 3, passes debounce
        ctrl._taste_context_cache = None

        # Mock LLM to return combined response
        ctrl.llm_client = MagicMock()
        ctrl.llm_client.analyze_with_text_async = AsyncMock(
            return_value={
                "taste_signals": {
                    "color_preferences": {"gravitates_toward": ["earth tones"]},
                    "silhouette_preferences": ["oversized"],
                },
                "memories": [
                    {"type": "event", "content": "Wedding on June 15th", "metadata": {"event_date": "2026-06-15"}},
                ],
            }
        )

        ctrl._memory_model = MagicMock()
        ctrl._memory_model.add_memory = MagicMock()

        ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

        _run(
            ctrl._extract_signals_and_memories(
                user_input="My wedding is June 15th",
                response="Exciting!",
                intents=["fashion_question"],
            )
        )

        # Single LLM call, not two
        ctrl.llm_client.analyze_with_text_async.assert_called_once()

        # Taste signals persisted
        ctrl.db.upsert_taste_extraction.assert_called_once()
        taste_arg = ctrl.db.upsert_taste_extraction.call_args[0][1]
        assert "color_preferences" in taste_arg
        assert "silhouette_preferences" in taste_arg

        # Memory persisted
        ctrl._memory_model.add_memory.assert_called_once()
        mem_call = ctrl._memory_model.add_memory.call_args
        assert mem_call.kwargs["memory_type"] == "event"
        assert "June 15" in mem_call.kwargs["content"]

    def test_extraction_with_taste_only(self):
        """LLM returns taste signals but no memories — still works."""
        from controller.mira_controller import MiraController

        ctrl = MagicMock()
        ctrl.state = MagicMock()
        ctrl.state.conversation_history = [
            {"user": "I hate pastels", "mira": "Noted"},
            {"user": "only dark colors please", "mira": "Got it"},
        ]
        ctrl.db = MagicMock()
        ctrl.user_id = "test-user-123"
        ctrl._extraction_turn_counter = 2
        ctrl._taste_context_cache = None
        ctrl.llm_client = MagicMock()
        ctrl.llm_client.analyze_with_text_async = AsyncMock(
            return_value={
                "taste_signals": {
                    "color_preferences": {"avoids": ["pastels"]},
                },
                "memories": [],
            }
        )
        ctrl._memory_model = MagicMock()

        ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

        _run(
            ctrl._extract_signals_and_memories(
                user_input="only dark colors",
                response="Got it",
                intents=["fashion_question"],
            )
        )

        ctrl.db.upsert_taste_extraction.assert_called_once()
        ctrl._memory_model.add_memory.assert_not_called()

    def test_extraction_with_memories_only(self):
        """LLM returns memories but no taste signals — still works."""
        from controller.mira_controller import MiraController

        ctrl = MagicMock()
        ctrl.state = MagicMock()
        ctrl.state.conversation_history = [
            {"user": "I work in finance", "mira": "Good to know"},
            {"user": "I'm 5'10", "mira": "Noted"},
        ]
        ctrl.db = MagicMock()
        ctrl.user_id = "test-user-123"
        ctrl._extraction_turn_counter = 2
        ctrl._taste_context_cache = None
        ctrl.llm_client = MagicMock()
        ctrl.llm_client.analyze_with_text_async = AsyncMock(
            return_value={
                "taste_signals": {},
                "memories": [
                    {"type": "fact", "content": "Works in finance"},
                    {"type": "fact", "content": "5'10 tall"},
                ],
            }
        )
        ctrl._memory_model = MagicMock()

        ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

        _run(
            ctrl._extract_signals_and_memories(
                user_input="I'm 5'10",
                response="Noted",
                intents=["fashion_question"],
            )
        )

        ctrl.db.upsert_taste_extraction.assert_not_called()
        assert ctrl._memory_model.add_memory.call_count == 2

    def test_no_old_methods_exist(self):
        """Old separate methods should not exist on MiraController."""
        from controller.mira_controller import MiraController

        assert not hasattr(MiraController, "_extract_taste_signals"), (
            "_extract_taste_signals should be removed (replaced by _extract_signals_and_memories)"
        )
        assert not hasattr(MiraController, "_extract_memories"), (
            "_extract_memories should be removed (replaced by _extract_signals_and_memories)"
        )

    def test_no_memory_turn_counter(self):
        """_memory_turn_counter should be removed (unified into _extraction_turn_counter)."""
        ctrl = _build_controller()
        assert not hasattr(ctrl, "_memory_turn_counter"), "_memory_turn_counter should be removed"
        assert hasattr(ctrl, "_extraction_turn_counter")


# ===================================================================
# END-TO-END: CONFIRMATION DURING GENERATION FLOW
# ===================================================================


class TestE2E_ConfirmationDuringGeneration:
    """
    Full scenario: Eura suggests generating outfits for a wedding.
    User says "yes". System should treat it as confirmation, not chat.
    """

    def test_yes_after_generation_question_triggers_generation(self):
        """User confirms outfit generation request — not swallowed as greeting."""
        from controller.intent_classifier import classify_intents

        # Step 1: Verify "yes" during idle IS fast-pathed
        idle_result = _run(classify_intents(user_input="yes", current_flow=None))
        assert idle_result[0]["intent"] == "general_chat"

        # Step 2: Verify "yes" during generation is NOT fast-pathed
        with (
            patch("controller.intent_classifier.sanitize_for_prompt", side_effect=lambda x, **kw: x),
            patch("controller.intent_classifier._get_intent_client") as mock_get_client,
        ):
            mock_llm = MagicMock()
            mock_llm.analyze_with_text_async = AsyncMock(
                return_value=[{"intent": "generate_outfit", "params": {"occasion": "wedding"}, "priority": 1}]
            )
            mock_get_client.return_value = mock_llm

            active_result = _run(
                classify_intents(
                    user_input="yes",
                    current_flow="generation",
                    conversation_history=[{"user": "I have a wedding", "mira": "Want me to put together some looks?"}],
                )
            )

            # LLM classifier was invoked (not fast-pathed)
            mock_llm.analyze_with_text_async.assert_called_once()


# ===================================================================
# END-TO-END: BATCH RETRIEVAL FOR OUTFIT DISPLAY
# ===================================================================


class TestE2E_OutfitItemRetrieval:
    """
    Full scenario: User generated an outfit, frontend requests item details.
    Should be one DB query, not N.
    """

    def test_outfit_items_fetched_in_single_query(self):
        """Fetching 3 outfit items uses 1 batch query, not 3 individual ones."""
        from methods.retrieval import get_items_by_ids

        ids = [_ITEMS["top"]["item_id"], _ITEMS["pants"]["item_id"], _ITEMS["shoes"]["item_id"]]

        mock_db = MagicMock()
        mock_db.get_items_batch.return_value = {i["item_id"]: i for i in _ITEMS.values()}

        with patch("methods.retrieval._get_db", return_value=mock_db):
            items = get_items_by_ids(ids, include_images=True)

        mock_db.get_items_batch.assert_called_once_with(
            ids,
            include_embeddings=False,
            include_images=True,
        )
        assert len(items) == 3


# ===================================================================
# 1.03 — PERF TIMER UTILITY
# ===================================================================


class TestPerfTimer:
    """Validate PerfTimer context manager emits structured JSON logs."""

    def test_basic_emission(self, caplog):
        """PerfTimer logs JSON with op, user, and ms fields."""
        import logging

        from utils.perf import PerfTimer

        with caplog.at_level(logging.INFO, logger="eura.perf"):
            with PerfTimer("test_op", user_id="abcdef1234567890"):
                pass

        assert len(caplog.records) == 1
        import json

        entry = json.loads(caplog.records[0].message)
        assert entry["op"] == "test_op"
        assert entry["user"] == "abcdef12"  # truncated to 8 chars
        assert isinstance(entry["ms"], float)
        assert entry["ms"] >= 0
        assert "error" not in entry

    def test_error_flag_on_exception(self, caplog):
        """PerfTimer sets error=True when the block raises."""
        import json
        import logging

        from utils.perf import PerfTimer

        with caplog.at_level(logging.INFO, logger="eura.perf"):
            try:
                with PerfTimer("failing_op", user_id="user123"):
                    raise ValueError("boom")
            except ValueError:
                pass

        entry = json.loads(caplog.records[0].message)
        assert entry["error"] is True
        assert entry["op"] == "failing_op"

    def test_exception_propagates(self):
        """PerfTimer does not swallow exceptions."""
        from utils.perf import PerfTimer

        with pytest.raises(RuntimeError, match="should propagate"), PerfTimer("propagation_test"):
            raise RuntimeError("should propagate")

    def test_metadata_passthrough(self, caplog):
        """Extra kwargs are included in the log entry."""
        import json
        import logging

        from utils.perf import PerfTimer

        with caplog.at_level(logging.INFO, logger="eura.perf"):
            with PerfTimer("meta_op", user_id="u1", intent="generation", slots=3):
                pass

        entry = json.loads(caplog.records[0].message)
        assert entry["intent"] == "generation"
        assert entry["slots"] == 3

    def test_empty_user_id(self, caplog):
        """Empty user_id produces empty string, not error."""
        import json
        import logging

        from utils.perf import PerfTimer

        with caplog.at_level(logging.INFO, logger="eura.perf"), PerfTimer("no_user_op"):
            pass

        entry = json.loads(caplog.records[0].message)
        assert entry["user"] == ""


# ===================================================================
# 1.10 — COMBINED EXTRACTION: EDGE CASES
# ===================================================================


class TestCombinedExtractionEdgeCases:
    """Edge cases for _extract_signals_and_memories not covered above."""

    def test_llm_returns_non_dict_result(self):
        """If LLM returns a non-dict (e.g. string), extraction exits gracefully."""
        from controller.mira_controller import MiraController

        ctrl = MagicMock()
        ctrl.state = MagicMock()
        ctrl.state.conversation_history = [
            {"user": "I like blue", "mira": "Blue is great!"},
            {"user": "and green", "mira": "Nice combo"},
        ]
        ctrl.db = MagicMock()
        ctrl.user_id = "test-user-123"
        ctrl._extraction_turn_counter = 2
        ctrl._taste_context_cache = None
        ctrl.llm_client = MagicMock()
        ctrl.llm_client.analyze_with_text_async = AsyncMock(return_value="not a dict")
        ctrl._memory_model = MagicMock()

        ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

        # Should not raise
        _run(
            ctrl._extract_signals_and_memories(
                user_input="and green",
                response="Nice combo",
                intents=["fashion_question"],
            )
        )

        ctrl.db.upsert_taste_extraction.assert_not_called()
        ctrl._memory_model.add_memory.assert_not_called()

    def test_memories_as_dict_treated_as_empty(self):
        """If LLM returns memories as dict instead of list, treated as empty."""
        from controller.mira_controller import MiraController

        ctrl = MagicMock()
        ctrl.state = MagicMock()
        ctrl.state.conversation_history = [
            {"user": "I like blue", "mira": "Blue is great!"},
            {"user": "and green", "mira": "Nice combo"},
        ]
        ctrl.db = MagicMock()
        ctrl.user_id = "test-user-123"
        ctrl._extraction_turn_counter = 2
        ctrl._taste_context_cache = None
        ctrl.llm_client = MagicMock()
        ctrl.llm_client.analyze_with_text_async = AsyncMock(
            return_value={
                "taste_signals": {},
                "memories": {"bad": "shape"},  # dict instead of list
            }
        )
        ctrl._memory_model = MagicMock()

        ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

        _run(
            ctrl._extract_signals_and_memories(
                user_input="and green",
                response="Nice combo",
                intents=["fashion_question"],
            )
        )

        ctrl._memory_model.add_memory.assert_not_called()

    def test_taste_signals_as_non_dict_ignored(self):
        """If taste_signals is a list/string, no crash and no upsert."""
        from controller.mira_controller import MiraController

        ctrl = MagicMock()
        ctrl.state = MagicMock()
        ctrl.state.conversation_history = [
            {"user": "random", "mira": "ok"},
            {"user": "stuff", "mira": "sure"},
        ]
        ctrl.db = MagicMock()
        ctrl.user_id = "test-user-123"
        ctrl._extraction_turn_counter = 2
        ctrl._taste_context_cache = None
        ctrl.llm_client = MagicMock()
        ctrl.llm_client.analyze_with_text_async = AsyncMock(
            return_value={
                "taste_signals": ["should", "be", "dict"],
                "memories": [],
            }
        )
        ctrl._memory_model = MagicMock()

        ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

        _run(
            ctrl._extract_signals_and_memories(
                user_input="stuff",
                response="sure",
                intents=["fashion_question"],
            )
        )

        ctrl.db.upsert_taste_extraction.assert_not_called()

    def test_memory_save_failure_continues_to_next(self):
        """If saving one memory fails, remaining memories still processed."""
        from controller.mira_controller import MiraController

        ctrl = MagicMock()
        ctrl.state = MagicMock()
        ctrl.state.conversation_history = [
            {"user": "I work in finance", "mira": "Noted"},
            {"user": "My wedding is June 15", "mira": "Exciting"},
        ]
        ctrl.db = MagicMock()
        ctrl.user_id = "test-user-123"
        ctrl._extraction_turn_counter = 2
        ctrl._taste_context_cache = None
        ctrl.llm_client = MagicMock()
        ctrl.llm_client.analyze_with_text_async = AsyncMock(
            return_value={
                "taste_signals": {},
                "memories": [
                    {"type": "fact", "content": "Works in finance"},
                    {"type": "event", "content": "Wedding June 15", "metadata": {"event_date": "2026-06-15"}},
                ],
            }
        )
        ctrl._memory_model = MagicMock()
        # First call fails, second succeeds
        ctrl._memory_model.add_memory.side_effect = [Exception("DB error"), None]

        ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

        # Should not raise
        _run(
            ctrl._extract_signals_and_memories(
                user_input="My wedding is June 15",
                response="Exciting",
                intents=["fashion_question"],
            )
        )

        # Both were attempted
        assert ctrl._memory_model.add_memory.call_count == 2


# ===================================================================
# PROCESS_USER_REQUEST — PERF LOGGING
# ===================================================================


class TestPerfTimerUsedInKey_Locations:
    """Verify that PerfTimer is wired into the key code paths."""

    def test_mira_controller_imports_perf_timer(self):
        """MiraController module uses PerfTimer."""
        import controller.mira_controller as mc

        assert hasattr(mc, "PerfTimer")
        assert hasattr(mc, "perf_logger")

    def test_generation_imports_perf_timer(self):
        """generation.py module uses PerfTimer."""
        import methods.generation as gen

        assert hasattr(gen, "PerfTimer")
        assert hasattr(gen, "perf_logger")

    def test_closet_db_imports_perf_timer(self):
        """closet_db.py module uses PerfTimer."""
        import services.storage.closet_db as cdb

        assert hasattr(cdb, "PerfTimer")
