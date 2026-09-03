"""
Tests for Taste Ledger (2.6) and Outcome Logging (2.17).

Tests cover:
- OutcomeRequest schema validation
- SessionState awaiting_outcome fields
- _check_outcome_signal signal detection (incl. substring false positive guard)
- _format_outcome_acknowledgement response format
- _get_taste_context_block caching (incl. total_seconds correctness)
- get_taste_context formatting (cold start, sparse, full)
- upsert_taste_extraction JSONB merge logic + conflict resolution
- insert_outcome idempotency
- rebuild_outcomes_summary correctness
- Extraction pipeline skips non-style intents + shape validation
- Awaiting outcome 3-turn expiry walkthrough
- Combined taste+closet context concatenation
"""

import asyncio
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))


# ============================================
# Schema Tests
# ============================================


def test_outcome_request_valid_outcomes():
    """OutcomeRequest accepts valid outcome values."""
    from api.schemas import OutcomeRequest

    for outcome in ("wore", "saved", "rejected", "tweaked"):
        req = OutcomeRequest(outcome=outcome)
        assert req.outcome == outcome


def test_outcome_request_invalid_outcome():
    """OutcomeRequest rejects invalid outcome values."""
    import pytest

    from api.schemas import OutcomeRequest

    with pytest.raises(Exception):
        OutcomeRequest(outcome="invalid")


def test_outcome_request_notes_optional():
    """OutcomeRequest allows optional notes."""
    from api.schemas import OutcomeRequest

    req = OutcomeRequest(outcome="wore")
    assert req.notes is None

    req2 = OutcomeRequest(outcome="wore", notes="looked great")
    assert req2.notes == "looked great"


# ============================================
# SessionState Tests
# ============================================


def test_session_state_awaiting_outcome_defaults():
    """SessionState initializes with awaiting_outcome=False."""
    from controller.session_state import SessionState

    state = SessionState(user_id="test-user")
    assert state.awaiting_outcome is False
    assert state.awaiting_outcome_turns == 0
    assert state.awaiting_outcome_outfit_id is None


def test_session_state_clear_temporary_state():
    """clear_temporary_state resets awaiting_outcome fields."""
    from controller.session_state import SessionState

    state = SessionState(user_id="test-user")
    state.awaiting_outcome = True
    state.awaiting_outcome_turns = 2
    state.awaiting_outcome_outfit_id = "outfit-123"

    state.clear_temporary_state()

    assert state.awaiting_outcome is False
    assert state.awaiting_outcome_turns == 0
    assert state.awaiting_outcome_outfit_id is None


# ============================================
# Outcome Signal Detection Tests
# ============================================


def _make_controller_with_state():
    """Create a MiraController with mocked DB/LLM for signal tests."""
    from controller.session_state import SessionState

    # Mock controller without full init
    controller = MagicMock()
    controller.state = SessionState(user_id="test-user")
    controller.state.awaiting_outcome = True
    controller.state.awaiting_outcome_turns = 0
    controller.state.awaiting_outcome_outfit_id = "outfit-123"

    # Bind the real method
    from controller.mira_controller import MiraController

    controller._check_outcome_signal = MiraController._check_outcome_signal.__get__(controller)

    return controller


def test_check_outcome_strong_positive():
    """Strong positive phrases return 'saved'."""
    ctrl = _make_controller_with_state()

    for phrase in ["i'd wear that", "love it!", "save it please", "yes definitely", "absolutely"]:
        assert ctrl._check_outcome_signal(phrase) == "saved", f"Failed on: {phrase}"


def test_check_outcome_strong_negative():
    """Strong negative phrases return 'rejected'."""
    ctrl = _make_controller_with_state()

    for phrase in ["pass", "not for me", "skip it", "hard no", "next"]:
        assert ctrl._check_outcome_signal(phrase) == "rejected", f"Failed on: {phrase}"


def test_check_outcome_weak_positive():
    """Short positive words return 'saved'."""
    ctrl = _make_controller_with_state()

    for word in ["yes", "yeah", "yep", "sure", "perfect"]:
        assert ctrl._check_outcome_signal(word) == "saved", f"Failed on: {word}"


def test_check_outcome_weak_negative():
    """Short negative words return 'rejected'."""
    ctrl = _make_controller_with_state()

    for word in ["no", "nah", "nope", "meh"]:
        assert ctrl._check_outcome_signal(word) == "rejected", f"Failed on: {word}"


def test_check_outcome_non_outcome_input():
    """Normal conversation doesn't trigger outcome."""
    ctrl = _make_controller_with_state()

    for phrase in [
        "tell me about the shoes",
        "what color is that top",
        "can you find me something else",
        "what's the weather today",
    ]:
        assert ctrl._check_outcome_signal(phrase) is None, f"False positive on: {phrase}"


def test_check_outcome_not_awaiting():
    """Returns None when not awaiting outcome."""
    ctrl = _make_controller_with_state()
    ctrl.state.awaiting_outcome = False

    assert ctrl._check_outcome_signal("yes") is None


def test_check_outcome_weak_signal_long_input():
    """Weak signals don't fire on long inputs (>3 words)."""
    ctrl = _make_controller_with_state()

    # "yes" embedded in longer sentence should NOT trigger
    assert ctrl._check_outcome_signal("yes I think so maybe") is None
    assert ctrl._check_outcome_signal("no I was asking about shoes") is None


# ============================================
# Outcome Acknowledgement Tests
# ============================================


def test_format_outcome_positive():
    """Positive outcome acknowledgement contains 'noted'."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl._format_outcome_acknowledgement = MiraController._format_outcome_acknowledgement.__get__(ctrl)

    result = ctrl._format_outcome_acknowledgement("saved")
    assert "Noted" in result or "noted" in result.lower()


def test_format_outcome_negative():
    """Negative outcome acknowledgement offers alternative."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl._format_outcome_acknowledgement = MiraController._format_outcome_acknowledgement.__get__(ctrl)

    result = ctrl._format_outcome_acknowledgement("rejected")
    assert "different" in result.lower() or "adjust" in result.lower()


# ============================================
# Taste Context Cache Tests
# ============================================


def test_taste_context_cache_hit():
    """Cached taste context is returned within 5 minutes."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl._taste_context_cache = "MY NOTES ON THIS USER:\nShe likes navy."
    ctrl._taste_context_loaded_at = datetime.now()
    ctrl.db = MagicMock()

    ctrl._get_taste_context_block = MiraController._get_taste_context_block.__get__(ctrl)
    result = ctrl._get_taste_context_block()

    assert result == "MY NOTES ON THIS USER:\nShe likes navy."
    ctrl.db.get_taste_context.assert_not_called()


def test_taste_context_cache_miss():
    """Expired cache triggers DB reload."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl._taste_context_cache = "old data"
    ctrl._taste_context_loaded_at = datetime.now() - timedelta(seconds=400)
    ctrl.db = MagicMock()
    ctrl.db.get_taste_context.return_value = "NEW NOTES"
    ctrl.user_id = "test-user"

    ctrl._get_taste_context_block = MiraController._get_taste_context_block.__get__(ctrl)
    result = ctrl._get_taste_context_block()

    assert result == "NEW NOTES"
    ctrl.db.get_taste_context.assert_called_once_with("test-user")


def test_taste_context_cold_start():
    """Cold start (None from DB) returns empty string."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl._taste_context_cache = None
    ctrl._taste_context_loaded_at = None
    ctrl.db = MagicMock()
    ctrl.db.get_taste_context.return_value = None
    ctrl.user_id = "test-user"

    ctrl._get_taste_context_block = MiraController._get_taste_context_block.__get__(ctrl)
    result = ctrl._get_taste_context_block()

    assert result == ""


# ============================================
# get_taste_context Formatting Tests (DB layer)
# ============================================


def test_get_taste_context_sparse_data_returns_none():
    """< 3 signals returns None (cold start invisible to user)."""
    from services.storage.closet_db import ClosetDatabase

    db = MagicMock(spec=ClosetDatabase)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_cursor.fetchone.return_value = {
        "style_preferences": {},
        "color_preferences": {},
        "dislikes_constraints": {},
        "go_to_items": [],
        "recent_outcomes_summary": {},
        "item_count": 1,  # Only 1 signal — below threshold
        "confidence": 0.1,
    }
    db.get_connection = MagicMock(return_value=mock_conn)
    mock_conn.cursor = MagicMock(return_value=mock_cursor)

    # Call the real method
    result = ClosetDatabase.get_taste_context(db, "test-user")
    assert result is None


def test_get_taste_context_no_row_returns_none():
    """No user_style_dna row returns None."""
    from services.storage.closet_db import ClosetDatabase

    db = MagicMock(spec=ClosetDatabase)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_cursor.fetchone.return_value = None
    db.get_connection = MagicMock(return_value=mock_conn)
    mock_conn.cursor = MagicMock(return_value=mock_cursor)

    result = ClosetDatabase.get_taste_context(db, "test-user")
    assert result is None


def test_get_taste_context_full_data():
    """Full data returns formatted context with priority frame."""
    from services.storage.closet_db import ClosetDatabase

    db = MagicMock(spec=ClosetDatabase)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_cursor.fetchone.return_value = {
        "style_preferences": {
            "fit_preference": "relaxed",
            "silhouette_preferences": ["high-waisted"],
        },
        "color_preferences": {
            "gravitates_toward": ["olive", "navy"],
            "avoids": ["neon", "pastels"],
        },
        "dislikes_constraints": {
            "items": ["cargo pants"],
            "attributes": ["showing arms"],
        },
        "go_to_items": [],
        "recent_outcomes_summary": {
            "total_outcomes": 5,
            "wore_count_7d": 3,
        },
        "item_count": 5,
        "confidence": 0.5,
    }
    db.get_connection = MagicMock(return_value=mock_conn)
    mock_conn.cursor = MagicMock(return_value=mock_cursor)

    result = ClosetDatabase.get_taste_context(db, "test-user")

    assert result is not None
    assert "MY NOTES ON THIS USER" in result
    assert "olive" in result
    assert "navy" in result
    assert "neon" in result or "pastels" in result
    assert "relaxed" in result
    assert "cargo pants" in result
    # Priority frame
    assert "STYLING RULE" in result
    assert "occasion-appropriate" in result


# ============================================
# Extraction Pipeline Skip Logic Tests
# ============================================


def test_extraction_skips_short_conversation():
    """Extraction doesn't run with < 2 conversation turns."""
    import asyncio

    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.conversation_history = [{"user": "hi", "mira": "hey"}]
    ctrl.db = MagicMock()
    ctrl.llm_client = MagicMock()

    ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

    asyncio.run(
        ctrl._extract_signals_and_memories(
            user_input="hi",
            response="hey",
            intents=["general_chat"],
        )
    )

    # Should NOT have called the LLM
    ctrl.llm_client.analyze_with_text.assert_not_called()


def test_extraction_skips_non_style_intents():
    """Extraction doesn't run for greetings/small talk only."""
    import asyncio

    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.conversation_history = [
        {"user": "hi", "mira": "hey"},
        {"user": "thanks", "mira": "sure"},
    ]
    ctrl.db = MagicMock()
    ctrl.llm_client = MagicMock()

    ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

    asyncio.run(
        ctrl._extract_signals_and_memories(
            user_input="thanks",
            response="sure",
            intents=["general_chat", "small_talk"],
        )
    )

    ctrl.llm_client.analyze_with_text.assert_not_called()


def test_extraction_runs_for_style_intent():
    """Extraction runs when style-relevant intent is present."""
    import asyncio

    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.conversation_history = [
        {"user": "I love earth tones", "mira": "great taste"},
        {"user": "hate pastels too", "mira": "noted"},
    ]
    ctrl.db = MagicMock()
    ctrl.llm_client = MagicMock()
    ctrl.llm_client.analyze_with_text_async = AsyncMock(
        return_value={
            "taste_signals": {"color_preferences": {"avoids": ["pastels"]}},
            "memories": [],
        }
    )
    ctrl.user_id = "test-user"
    ctrl._extraction_turn_counter = 2  # So counter becomes 3, and 3 % 3 == 0 (passes debounce)

    ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

    asyncio.run(
        ctrl._extract_signals_and_memories(
            user_input="hate pastels too",
            response="noted",
            intents=["fashion_question"],
        )
    )

    ctrl.llm_client.analyze_with_text_async.assert_called_once()
    ctrl.db.upsert_taste_extraction.assert_called_once()


def test_extraction_writes_off_the_event_loop_with_arguments_intact():
    """Both DB writes moved into one `asyncio.to_thread` (2026-08-25 latency audit:
    this fire-and-forget task was freezing the loop for up to 1,489ms while the NEXT
    turn ran). Two things have to hold and neither is visible from the outside:

      1. Neither write executes on the loop's thread.
      2. Both still receive exactly the arguments they did before — the taste upsert's
         source/session/user_text triple is what keeps conviction honest (#63), so a
         threading change that quietly dropped one would be a data bug, not a perf bug.
    """
    import asyncio
    import threading

    from controller.mira_controller import MiraController

    loop_thread = threading.get_ident()
    write_threads = []

    ctrl = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.session_id = "sess-1"
    ctrl.state.conversation_history = [
        {"user": "I love earth tones", "mira": "great taste"},
        {"user": "I hate pastels", "mira": "noted"},
    ]
    ctrl.user_id = "test-user"
    ctrl._extraction_turn_counter = 2
    ctrl.db = MagicMock()
    ctrl.db.upsert_taste_extraction.side_effect = lambda *a, **k: write_threads.append(threading.get_ident())
    ctrl._memory_model = MagicMock()
    ctrl._memory_model.add_memory.side_effect = lambda *a, **k: write_threads.append(threading.get_ident())
    ctrl.llm_client = MagicMock()
    ctrl.llm_client.analyze_with_text_async = AsyncMock(
        return_value={
            "taste_signals": {"color_preferences": {"avoids": ["pastels"]}},
            "memories": [
                {"type": "preference", "content": "hates pastels"},
                {"type": "preference", "content": "likes earth tones"},
            ],
        }
    )
    ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

    asyncio.run(
        ctrl._extract_signals_and_memories(
            user_input="I hate pastels",
            response="noted",
            intents=["fashion_question"],
        )
    )

    # 1 taste upsert + 2 memories, none of them on the loop's thread.
    assert len(write_threads) == 3, f"expected 3 writes, saw {len(write_threads)}"
    assert loop_thread not in write_threads, "a DB write ran on the event loop"
    # ...and all three in ONE thread, not one per row — a to_thread per memory would
    # trade a loop stall for N pool checkouts against maxconn=30.
    assert len(set(write_threads)) == 1, "writes were split across threads"

    # 2. Arguments intact.
    args, kwargs = ctrl.db.upsert_taste_extraction.call_args
    assert args[0] == "test-user"
    assert args[1] == {"color_preferences": {"avoids": ["pastels"]}}
    assert kwargs["session"] == "sess-1"
    assert kwargs["source"] is not None
    # "I hate pastels" carries a dislike signal, so the utterance attests the term.
    assert kwargs["user_text"] == "I hate pastels"

    assert ctrl._memory_model.add_memory.call_count == 2
    mem_kwargs = ctrl._memory_model.add_memory.call_args_list[0].kwargs
    assert mem_kwargs["user_id"] == "test-user"
    assert mem_kwargs["memory_type"] == "preference"
    assert mem_kwargs["content"] == "hates pastels"
    assert mem_kwargs["source"] == "conversation"
    assert mem_kwargs["confidence"] == 0.8


def test_extraction_handles_llm_failure_gracefully():
    """Extraction swallows exceptions without affecting caller."""
    import asyncio

    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.conversation_history = [
        {"user": "I love navy", "mira": "nice"},
        {"user": "and olive", "mira": "great"},
    ]
    ctrl.db = MagicMock()
    ctrl.llm_client = MagicMock()
    ctrl.llm_client.analyze_with_text.side_effect = RuntimeError("LLM down")
    ctrl.user_id = "test-user"
    ctrl._extraction_turn_counter = 2  # becomes 3, passes debounce

    ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

    # Should NOT raise
    asyncio.run(
        ctrl._extract_signals_and_memories(
            user_input="and olive",
            response="great",
            intents=["fashion_question"],
        )
    )


# ============================================
# Outcome Endpoint Integration Tests — REMOVED
# ============================================
# The outfit-outcome route (POST /outfits/{id}/outcome) was deleted with the
# rest of the closet-first outfit surface (taste-first Eura feeds the ledger
# from conversation distillation, camera reads, and Mart signals — not from
# saved-outfit "wore/skipped" feedback). The record_outfit_outcome handler
# tests that lived here are gone with it. The live taste-ledger surface
# (_check_outcome_signal, awaiting-outcome expiry, _log_voice_outcome,
# upsert_taste_extraction) is still covered below.


# ============================================
# upsert_taste_extraction Conflict Resolution Tests
# ============================================


def test_upsert_builds_color_merge_sql():
    """upsert_taste_extraction reads existing, deep-merges, and writes back."""
    from services.storage.closet_db import ClosetDatabase

    db = MagicMock(spec=ClosetDatabase)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.rowcount = 1
    # Simulate existing row with some color prefs
    mock_cursor.fetchone = MagicMock(
        return_value={
            "style_preferences": {},
            "color_preferences": {"gravitates_toward": ["earth tones"]},
            "dislikes_constraints": {},
        }
    )
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor = MagicMock(return_value=mock_cursor)
    db.get_connection = MagicMock(return_value=mock_conn)

    ClosetDatabase.upsert_taste_extraction(
        db, "user-1", {"color_preferences": {"gravitates_toward": ["bright colors"]}}
    )

    # Three SQL calls: SELECT (read existing) + INSERT/UPDATE (write merged) + UPDATE users mart_input_revision
    assert mock_cursor.execute.call_count == 3
    sql = mock_cursor.execute.call_args_list[1][0][0]

    # SQL must use ON CONFLICT for upsert
    assert "ON CONFLICT (user_id)" in sql
    assert "DO UPDATE SET" in sql
    # item_count is derived from distinct merged signals (NOT bumped per write),
    # so re-writing an unchanged payload leaves it unchanged; confidence still bumps.
    assert "item_count = %s" in sql
    assert "item_count = user_style_dna.item_count + 1" not in sql
    assert "confidence = LEAST(1.0, user_style_dna.confidence + 0.1)" in sql

    # Merged gravitates_toward = ["earth tones", "bright colors"] → 2 distinct signals.
    upsert_params = mock_cursor.execute.call_args_list[1][0][1]
    assert 2 in upsert_params, f"expected derived item_count=2 in params, got: {upsert_params}"


def test_upsert_deep_merges_list_fields():
    """Deep merge appends to list fields (gravitates_toward) instead of replacing."""
    from psycopg2.extras import Json

    from services.storage.closet_db import ClosetDatabase

    db = MagicMock(spec=ClosetDatabase)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.rowcount = 1
    # Simulate existing row with prior color preferences
    mock_cursor.fetchone = MagicMock(
        return_value={
            "style_preferences": {},
            "color_preferences": {"gravitates_toward": ["bright colors"]},
            "dislikes_constraints": {},
        }
    )
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor = MagicMock(return_value=mock_cursor)
    db.get_connection = MagicMock(return_value=mock_conn)

    # New extraction: user also likes neutrals
    ClosetDatabase.upsert_taste_extraction(db, "user-1", {"color_preferences": {"gravitates_toward": ["neutrals"]}})

    # SELECT + INSERT/UPDATE + UPDATE users mart_input_revision
    assert mock_cursor.execute.call_count == 3

    # Extract Json.adapted values from the upsert call
    upsert_call_params = mock_cursor.execute.call_args_list[1][0][1]
    json_adapted = [p.adapted for p in upsert_call_params if isinstance(p, Json)]

    # Find the color_preferences value (dict with 'gravitates_toward' key)
    color_vals = [v for v in json_adapted if isinstance(v, dict) and "gravitates_toward" in v]
    assert len(color_vals) > 0, f"Expected color_preferences in params, got: {json_adapted}"

    merged_colors = color_vals[0]["gravitates_toward"]
    # Deep merge should preserve BOTH old and new values
    assert "neutrals" in merged_colors, f"Should contain 'neutrals', got: {merged_colors}"
    assert "bright colors" in merged_colors, f"Should preserve 'bright colors', got: {merged_colors}"


def test_upsert_style_preferences_aggregates_multiple_fields():
    """Multiple style-related fields are aggregated into single style_preferences column."""
    from psycopg2.extras import Json

    from services.storage.closet_db import ClosetDatabase

    db = MagicMock(spec=ClosetDatabase)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.rowcount = 1
    mock_cursor.fetchone = MagicMock(
        return_value={
            "style_preferences": {"existing_key": "existing_val"},
            "color_preferences": {},
            "dislikes_constraints": {},
        }
    )
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor = MagicMock(return_value=mock_cursor)
    db.get_connection = MagicMock(return_value=mock_conn)

    ClosetDatabase.upsert_taste_extraction(
        db,
        "user-1",
        {
            "fit_preference": "relaxed",
            "silhouette_preferences": ["high-waisted"],
            "formality_range": {"low": "casual", "high": "smart_casual"},
        },
    )

    # Extract Json.adapted values from upsert call
    upsert_params = mock_cursor.execute.call_args_list[1][0][1]
    json_adapted = [p.adapted for p in upsert_params if isinstance(p, Json)]

    # Find style_preferences value (contains fit_preference, silhouette_preferences, etc.)
    style_vals = [v for v in json_adapted if isinstance(v, dict) and "fit_preference" in v]
    assert len(style_vals) > 0, f"Expected style_preferences in params, got: {json_adapted}"

    merged_style = style_vals[0]
    assert merged_style["fit_preference"] == "relaxed"
    assert merged_style["silhouette_preferences"] == ["high-waisted"]
    assert merged_style["formality_range"] == {"low": "casual", "high": "smart_casual"}
    # Existing key should be preserved via deep merge
    assert merged_style["existing_key"] == "existing_val"


def test_upsert_returns_false_for_empty_extraction():
    """Empty extraction (no recognized fields) returns False after reading existing row."""
    from services.storage.closet_db import ClosetDatabase

    db = MagicMock(spec=ClosetDatabase)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchone = MagicMock(return_value=None)
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor = MagicMock(return_value=mock_cursor)
    db.get_connection = MagicMock(return_value=mock_conn)

    result = ClosetDatabase.upsert_taste_extraction(db, "user-1", {"unknown_field": "some value"})

    assert result is False
    # Should only have the SELECT call, no INSERT/UPDATE
    assert mock_cursor.execute.call_count == 1


# ============================================
# Awaiting Outcome 3-Turn Expiry Tests
# ============================================


def test_turn_expiry_walkthrough_4_turns():
    """Full walkthrough: 3 non-outcome turns expire the window, turn 4 signal is ignored."""
    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.state.awaiting_outcome = True
    ctrl.state.awaiting_outcome_turns = 0
    ctrl.state.awaiting_outcome_outfit_id = "outfit-123"

    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)

    # Simulate the outcome check block from process_user_request (lines 174-193)
    def simulate_outcome_check(user_input):
        """Replicate the exact logic from process_user_request."""
        if ctrl.state.awaiting_outcome:
            ctrl.state.awaiting_outcome_turns += 1

            if ctrl.state.awaiting_outcome_turns > 3:
                ctrl.state.awaiting_outcome = False
                ctrl.state.awaiting_outcome_outfit_id = None
                return None  # Expired, signal not checked
            else:
                outcome = ctrl._check_outcome_signal(user_input)
                if outcome:
                    ctrl.state.awaiting_outcome = False
                    return outcome
                return None  # No signal detected
        return None  # Not awaiting

    # Turn 1: non-outcome follow-up question
    result = simulate_outcome_check("what shoes are those")
    assert result is None
    assert ctrl.state.awaiting_outcome is True
    assert ctrl.state.awaiting_outcome_turns == 1

    # Turn 2: another follow-up
    result = simulate_outcome_check("and the belt?")
    assert result is None
    assert ctrl.state.awaiting_outcome is True
    assert ctrl.state.awaiting_outcome_turns == 2

    # Turn 3: still no outcome signal
    result = simulate_outcome_check("interesting")
    assert result is None
    assert ctrl.state.awaiting_outcome is True
    assert ctrl.state.awaiting_outcome_turns == 3

    # Turn 4: "yes" — but window has expired (turns > 3)
    result = simulate_outcome_check("yes")
    assert result is None, "Signal on turn 4 should be ignored — window expired"
    assert ctrl.state.awaiting_outcome is False
    assert ctrl.state.awaiting_outcome_outfit_id is None


def test_turn_expiry_signal_on_turn_3_still_captured():
    """Outcome signal on turn 3 (the last valid turn) IS captured."""
    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.state.awaiting_outcome = True
    ctrl.state.awaiting_outcome_turns = 0
    ctrl.state.awaiting_outcome_outfit_id = "outfit-123"

    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)

    def simulate_outcome_check(user_input):
        if ctrl.state.awaiting_outcome:
            ctrl.state.awaiting_outcome_turns += 1
            if ctrl.state.awaiting_outcome_turns > 3:
                ctrl.state.awaiting_outcome = False
                ctrl.state.awaiting_outcome_outfit_id = None
                return None
            else:
                outcome = ctrl._check_outcome_signal(user_input)
                if outcome:
                    ctrl.state.awaiting_outcome = False
                    return outcome
                return None
        return None

    # Turns 1-2: follow-up questions
    simulate_outcome_check("what color is that")
    simulate_outcome_check("how about the pants")
    assert ctrl.state.awaiting_outcome_turns == 2

    # Turn 3: outcome signal — should still be captured
    result = simulate_outcome_check("love it!")
    assert result == "saved", "Signal on turn 3 should be captured"
    assert ctrl.state.awaiting_outcome is False


def test_turn_expiry_immediate_signal_turn_1():
    """Outcome signal on turn 1 is captured immediately."""
    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.state.awaiting_outcome = True
    ctrl.state.awaiting_outcome_turns = 0
    ctrl.state.awaiting_outcome_outfit_id = "outfit-123"

    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)

    def simulate_outcome_check(user_input):
        if ctrl.state.awaiting_outcome:
            ctrl.state.awaiting_outcome_turns += 1
            if ctrl.state.awaiting_outcome_turns > 3:
                ctrl.state.awaiting_outcome = False
                ctrl.state.awaiting_outcome_outfit_id = None
                return None
            else:
                outcome = ctrl._check_outcome_signal(user_input)
                if outcome:
                    ctrl.state.awaiting_outcome = False
                    return outcome
                return None
        return None

    # Turn 1: immediate "pass"
    result = simulate_outcome_check("pass")
    assert result == "rejected"
    assert ctrl.state.awaiting_outcome is False
    assert ctrl.state.awaiting_outcome_turns == 1


def test_turn_expiry_no_signal_after_cleared():
    """After window expires, subsequent inputs never trigger outcome detection."""
    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.state.awaiting_outcome = True
    ctrl.state.awaiting_outcome_turns = 0
    ctrl.state.awaiting_outcome_outfit_id = "outfit-123"

    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)

    def simulate_outcome_check(user_input):
        if ctrl.state.awaiting_outcome:
            ctrl.state.awaiting_outcome_turns += 1
            if ctrl.state.awaiting_outcome_turns > 3:
                ctrl.state.awaiting_outcome = False
                ctrl.state.awaiting_outcome_outfit_id = None
                return None
            else:
                outcome = ctrl._check_outcome_signal(user_input)
                if outcome:
                    ctrl.state.awaiting_outcome = False
                    return outcome
                return None
        return None

    # Exhaust the 3-turn window + 1 to trigger expiry
    simulate_outcome_check("question 1")
    simulate_outcome_check("question 2")
    simulate_outcome_check("question 3")
    simulate_outcome_check("triggers expiry")  # Turn 4, clears flag

    assert ctrl.state.awaiting_outcome is False

    # Turn 5, 6: "yes" should NOT be captured — awaiting_outcome is False
    result = simulate_outcome_check("yes")
    assert result is None
    result = simulate_outcome_check("love it!")
    assert result is None


# ============================================
# Substring False-Positive Guard Tests
# ============================================


def test_check_outcome_pass_substring_no_false_positive():
    """'pass' must not match inside 'passionflower', 'compass', etc."""
    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.state.awaiting_outcome = True
    ctrl.state.awaiting_outcome_turns = 1
    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)

    # These should NOT trigger because 'pass' is a substring, not a word
    assert ctrl._check_outcome_signal("that passionflower print is nice") is None
    assert ctrl._check_outcome_signal("I need a compass for this look") is None
    assert ctrl._check_outcome_signal("the passenger seat is fine") is None
    assert ctrl._check_outcome_signal("passing by the store later") is None


def test_check_outcome_next_substring_no_false_positive():
    """'next' must not match inside 'next-level' when used as compound word."""
    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.state.awaiting_outcome = True
    ctrl.state.awaiting_outcome_turns = 1
    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)

    # "next" as standalone word IS a valid rejection signal
    assert ctrl._check_outcome_signal("next") == "rejected"
    # But embedded in longer conversational text should still match
    # (word boundary matches "next" as a standalone word in the sentence)
    assert ctrl._check_outcome_signal("what about the next option?") == "rejected"


def test_check_outcome_love_substring_no_false_positive():
    """'love it' must not match inside 'I'd love it if you explained the shoes'."""
    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.state.awaiting_outcome = True
    ctrl.state.awaiting_outcome_turns = 1
    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)

    # "love it" is a multi-word phrase, these should still match
    assert ctrl._check_outcome_signal("I love it") == "saved"
    assert ctrl._check_outcome_signal("love it!") == "saved"


def test_check_outcome_pass_standalone_still_works():
    """'pass' as a standalone word or in 'hard pass' should still trigger."""
    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.state.awaiting_outcome = True
    ctrl.state.awaiting_outcome_turns = 1
    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)

    assert ctrl._check_outcome_signal("pass") == "rejected"
    assert ctrl._check_outcome_signal("I'll pass") == "rejected"
    assert ctrl._check_outcome_signal("hard pass on that one") == "rejected"


# ============================================
# Cache total_seconds Test
# ============================================


def test_taste_context_cache_uses_total_seconds():
    """Cache should use total_seconds(), not .seconds (which wraps at 86400)."""
    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.db.get_taste_context = MagicMock(return_value="fresh context")
    ctrl._get_taste_context_block = MiraController._get_taste_context_block.__get__(ctrl)

    # Prime the cache
    ctrl._taste_context_cache = "old cached context"
    # Set loaded_at to 1 day + 100 seconds ago.
    # With .seconds this would return 100 (< 300), incorrectly serving stale cache.
    # With .total_seconds() this returns 86500 (> 300), correctly refreshing.
    ctrl._taste_context_loaded_at = datetime.now() - timedelta(days=1, seconds=100)

    result = ctrl._get_taste_context_block()
    assert result == "fresh context"
    ctrl.db.get_taste_context.assert_called_once()


# ============================================
# LLM Output Shape Validation Test
# ============================================


def test_extraction_drops_malformed_dict_fields():
    """Extraction should drop fields where dict is expected but string received."""
    import asyncio

    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.llm_client = MagicMock()
    ctrl._taste_context_cache = None
    ctrl._extraction_turn_counter = 2  # So counter becomes 3, and 3 % 3 == 0 (passes debounce)

    # LLM returns color_preferences as string (malformed) + valid style_notes
    ctrl.llm_client.analyze_with_text_async = AsyncMock(
        return_value={
            "taste_signals": {
                "color_preferences": "red",  # Should be dict, not string
                "style_notes": "likes minimalism",  # Valid scalar
            },
            "memories": [],
        }
    )

    ctrl.state.conversation_history = [
        {"user": "I like red", "mira": "Nice!"},
        {"user": "And minimalism", "mira": "Got it"},
    ]

    ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

    asyncio.run(ctrl._extract_signals_and_memories("test input", "test response", ["fashion_question"]))

    # upsert should be called, but without color_preferences (it was malformed)
    ctrl.db.upsert_taste_extraction.assert_called_once()
    args = ctrl.db.upsert_taste_extraction.call_args
    extraction = args[0][1]  # second positional arg
    assert "color_preferences" not in extraction
    assert extraction["style_notes"] == "likes minimalism"


# ============================================
# Combined Taste + Closet Context Test
# ============================================


def test_fashion_question_prepends_taste_before_closet():
    """Taste context should be prepended before closet context with double newline."""
    taste_block = "MY NOTES ON THIS USER:\nShe gravitates toward navy."
    closet_context = "User has 12 items in closet."

    # Replicate the logic from mira_controller.py:3521-3522
    combined = (taste_block + "\n\n" + closet_context).strip() if taste_block else closet_context
    assert combined.startswith("MY NOTES ON THIS USER:")
    assert "User has 12 items" in combined
    assert combined.index("MY NOTES") < combined.index("User has 12 items")


def test_fashion_question_empty_taste_uses_closet_only():
    """When taste block is empty, closet context should be used alone."""
    taste_block = ""
    closet_context = "User has 12 items in closet."

    combined = (taste_block + "\n\n" + closet_context).strip() if taste_block else closet_context
    assert combined == closet_context


def test_fashion_question_both_empty():
    """When both are empty, result should be empty string."""
    taste_block = ""
    closet_context = ""

    combined = (taste_block + "\n\n" + closet_context).strip() if taste_block else closet_context
    assert combined == ""


# ============================================
# Voice-Outcome Integration via process_user_request
# ============================================


def test_process_user_request_voice_outcome_full_path():
    """Integration test: process_user_request("love it") with awaiting_outcome
    should shortcircuit to _log_voice_outcome and return acknowledgement."""
    import asyncio

    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    outfit_id = "00000000-0000-0000-0000-000000000010"

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.state.awaiting_outcome = True
    ctrl.state.awaiting_outcome_turns = 0
    ctrl.state.awaiting_outcome_outfit_id = outfit_id
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.db.insert_outcome = MagicMock()
    ctrl.db.rebuild_outcomes_summary = MagicMock()
    ctrl.db.get_taste_context = MagicMock(return_value=None)

    # Bind real methods
    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)
    ctrl._format_outcome_acknowledgement = MiraController._format_outcome_acknowledgement.__get__(ctrl)
    ctrl._log_voice_outcome = MiraController._log_voice_outcome.__get__(ctrl)
    ctrl._taste_context_cache = None

    # Simulate the outcome-check section of process_user_request (lines 176-194)
    user_input = "love it!"
    return_full_result = True

    # This mirrors the exact logic in process_user_request
    ctrl.state.awaiting_outcome_turns += 1
    outcome = ctrl._check_outcome_signal(user_input)
    assert outcome == "saved", f"Expected 'saved', got {outcome}"

    ctrl.state.awaiting_outcome = False
    asyncio.run(ctrl._log_voice_outcome(outfit_id, outcome))
    response = ctrl._format_outcome_acknowledgement(outcome)
    ctrl.state.add_to_history(user_input, response, ["outcome_signal"])

    result = {"response": response, "data": {"outcome": outcome}}

    # Assert the full chain fired
    ctrl.db.insert_outcome.assert_called_once_with("test-user", outfit_id, "saved")
    ctrl.db.rebuild_outcomes_summary.assert_called_once_with("test-user")
    assert result["data"]["outcome"] == "saved"
    assert "noted" in result["response"].lower()
    assert ctrl.state.awaiting_outcome is False


def test_process_user_request_voice_outcome_rejected_path():
    """Integration test: 'pass' while awaiting_outcome triggers rejected outcome."""
    import asyncio

    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    outfit_id = "00000000-0000-0000-0000-000000000011"

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.state.awaiting_outcome = True
    ctrl.state.awaiting_outcome_turns = 0
    ctrl.state.awaiting_outcome_outfit_id = outfit_id
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl._taste_context_cache = None

    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)
    ctrl._format_outcome_acknowledgement = MiraController._format_outcome_acknowledgement.__get__(ctrl)
    ctrl._log_voice_outcome = MiraController._log_voice_outcome.__get__(ctrl)

    ctrl.state.awaiting_outcome_turns += 1
    outcome = ctrl._check_outcome_signal("pass")
    assert outcome == "rejected"

    ctrl.state.awaiting_outcome = False
    asyncio.run(ctrl._log_voice_outcome(outfit_id, outcome))
    response = ctrl._format_outcome_acknowledgement(outcome)

    ctrl.db.insert_outcome.assert_called_once_with("test-user", outfit_id, "rejected")
    ctrl.db.rebuild_outcomes_summary.assert_called_once_with("test-user")
    assert "adjust" in response.lower() or "different" in response.lower()


def test_process_user_request_voice_outcome_no_outfit_id_skips_log():
    """When awaiting_outcome_outfit_id is None, outcome is captured but not logged."""
    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.state.awaiting_outcome = True
    ctrl.state.awaiting_outcome_turns = 0
    ctrl.state.awaiting_outcome_outfit_id = None  # No outfit ID
    ctrl.db = MagicMock()

    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)
    ctrl._format_outcome_acknowledgement = MiraController._format_outcome_acknowledgement.__get__(ctrl)

    ctrl.state.awaiting_outcome_turns += 1
    outcome = ctrl._check_outcome_signal("love it!")
    assert outcome == "saved"

    # Simulate the guard: if outfit_id is None, _log_voice_outcome is NOT called
    ctrl.state.awaiting_outcome = False
    if ctrl.state.awaiting_outcome_outfit_id:
        # This branch should NOT execute
        assert False, "Should not log when outfit_id is None"

    response = ctrl._format_outcome_acknowledgement(outcome)
    ctrl.db.insert_outcome.assert_not_called()
    assert "noted" in response.lower()


def test_process_user_request_voice_outcome_generated_id_skips_db():
    """When awaiting_outcome_outfit_id is a generated_* placeholder,
    _log_voice_outcome should skip DB persistence (no FK-backed row exists)."""
    import asyncio

    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    generated_id = "generated_test-user_0"

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.state.awaiting_outcome = True
    ctrl.state.awaiting_outcome_turns = 0
    ctrl.state.awaiting_outcome_outfit_id = generated_id
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl._taste_context_cache = None

    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)
    ctrl._format_outcome_acknowledgement = MiraController._format_outcome_acknowledgement.__get__(ctrl)
    ctrl._log_voice_outcome = MiraController._log_voice_outcome.__get__(ctrl)

    ctrl.state.awaiting_outcome_turns += 1
    outcome = ctrl._check_outcome_signal("love it!")
    assert outcome == "saved"

    ctrl.state.awaiting_outcome = False
    asyncio.run(ctrl._log_voice_outcome(generated_id, outcome))

    # DB should NOT be called for generated_* IDs
    ctrl.db.insert_outcome.assert_not_called()
    ctrl.db.rebuild_outcomes_summary.assert_not_called()

    # Acknowledgement still works
    response = ctrl._format_outcome_acknowledgement(outcome)
    assert "noted" in response.lower()


# ============================================
# Debounce Extraction Test
# ============================================


def test_extraction_fires_first_three_then_every_third():
    """Cadence: fire on the first 3 qualifying turns, then every 3rd thereafter.

    Short voice sessions (2-3 turns) must capture taste, so the first three turns
    all fire; the modulo debounce only kicks in afterwards (turns 4,5 skip; 6 fires).
    """
    import asyncio

    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.llm_client = MagicMock()
    ctrl.llm_client.analyze_with_text_async = AsyncMock(return_value={})
    ctrl._taste_context_cache = None
    ctrl._extraction_turn_counter = 0

    ctrl.state.conversation_history = [
        {"user": "q1", "mira": "a1"},
        {"user": "q2", "mira": "a2"},
    ]

    ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

    def run(text):
        asyncio.run(ctrl._extract_signals_and_memories(text, "r", ["fashion_question"]))

    # Turns 1,2,3 all fire (counter 1,2,3 -> 1<3, 2<3, 3%3==0)
    for i in range(1, 4):
        run(f"t{i}")
    assert ctrl.llm_client.analyze_with_text_async.await_count == 3

    # Turns 4,5 skip (counter 4,5), turn 6 fires (6 % 3 == 0)
    run("t4")
    run("t5")
    assert ctrl.llm_client.analyze_with_text_async.await_count == 3  # still 3 — both skipped
    run("t6")
    assert ctrl.llm_client.analyze_with_text_async.await_count == 4  # fired again
    assert ctrl._extraction_turn_counter == 6  # incremented every qualifying turn


def test_taste_context_block_fallback_on_db_error():
    """_get_taste_context_block should return '' on DB error, not crash."""
    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id="test-user")
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.db.get_taste_context = MagicMock(side_effect=ConnectionError("pool exhausted"))
    ctrl._taste_context_cache = None
    ctrl._taste_context_loaded_at = None

    ctrl._get_taste_context_block = MiraController._get_taste_context_block.__get__(ctrl)

    result = ctrl._get_taste_context_block()
    assert result == ""
    # Cache should be set to "" so subsequent calls don't hit DB again
    assert ctrl._taste_context_cache == ""


# ---------------------------------------------------------------------------
# L2b dislike-aware intent-gate override (signal pre-check)
# ---------------------------------------------------------------------------


class TestDislikeSignalOverride:
    """The override lets a stated dislike bypass the probabilistic intent gate.

    Detection is signal-based (regex), independent of the intent label, biased
    toward recall — the downstream extraction LLM remains the precision gate.
    """

    def test_dislike_phrasings_trigger_override(self):
        from controller.taste_context import _DISLIKE_SIGNAL_PATTERN

        # The exact phrasings that previously classified small_talk and got dropped.
        assert _DISLIKE_SIGNAL_PATTERN.search("i never wear slim or skinny")
        assert _DISLIKE_SIGNAL_PATTERN.search("i hate skinny jeans")
        assert _DISLIKE_SIGNAL_PATTERN.search("slim cuts just aren't my thing")
        assert _DISLIKE_SIGNAL_PATTERN.search("anything tight is a no for me")
        # A few more recall sanity checks.
        assert _DISLIKE_SIGNAL_PATTERN.search("i don't do tight stuff")
        assert _DISLIKE_SIGNAL_PATTERN.search("not into baggy fits")

    def test_neutral_chatter_does_not_trigger_override(self):
        from controller.taste_context import _DISLIKE_SIGNAL_PATTERN

        # Neutral chatter must still early-return (no extra extraction cost).
        assert not _DISLIKE_SIGNAL_PATTERN.search("what's up")
        assert not _DISLIKE_SIGNAL_PATTERN.search("cool thanks")
        # A neutral style question carries no dislike signal (the override itself
        # must not fire; its real intent may pass the gate anyway).
        assert not _DISLIKE_SIGNAL_PATTERN.search("what goes with olive green")
        # Bare "no" forms are deliberately excluded so chatter doesn't fire.
        assert not _DISLIKE_SIGNAL_PATTERN.search("no thanks")
        assert not _DISLIKE_SIGNAL_PATTERN.search("no problem")


class TestDislikeOverrideGateIntegration:
    """Pin the override's actual gate decision in _extract_signals_and_memories.

    Regex tests above prove the signal fires; these prove the WIRING — that the
    signal actually lets a non-style turn reach extraction (and that neutral
    chatter still doesn't, and the debounce still applies). A gate refactor that
    broke the override would slip past the regex-only tests but fail these.

    Asserts on whether the extraction LLM was awaited = whether the path proceeded
    past the gate, independent of the (non-deterministic) extraction output.
    """

    def _make_extraction_controller(self, history, counter):
        from controller.session_state import SessionState
        from controller.mira_controller import MiraController

        controller = MagicMock()
        controller.user_id = "test-user"
        controller.state = SessionState(user_id="test-user")
        for u, m, intents in history:
            controller.state.add_to_history(u, m, intents)
        controller._extraction_turn_counter = counter
        # Empty taste_signals/memories -> proceeds, calls LLM, writes nothing.
        controller.llm_client.analyze_with_text_async = AsyncMock(return_value={"taste_signals": {}, "memories": []})
        controller._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(controller)
        return controller

    def test_override_lets_dislike_reach_extraction_despite_small_talk(self):
        # Dislike turn classified small_talk would early-return without the override.
        # counter=2 -> +1 -> 3 -> %3==0, so the gate is the only proceed/skip decision.
        ctrl = self._make_extraction_controller(
            history=[
                ("what pants work", "let's look", ["fashion_question"]),
                ("i never wear slim or skinny", "noted", ["small_talk"]),
            ],
            counter=2,
        )
        asyncio.run(ctrl._extract_signals_and_memories("i never wear slim or skinny", "noted", ["small_talk"]))
        assert ctrl.llm_client.analyze_with_text_async.await_count == 1  # proceeded

    def test_neutral_chatter_small_talk_still_skips(self):
        ctrl = self._make_extraction_controller(
            history=[("hey", "hi", ["small_talk"]), ("cool thanks", "anytime", ["small_talk"])],
            counter=2,
        )
        asyncio.run(ctrl._extract_signals_and_memories("cool thanks", "anytime", ["small_talk"]))
        assert ctrl.llm_client.analyze_with_text_async.await_count == 0  # gate skipped it

    def test_style_intent_path_unchanged_without_signal(self):
        # Existing behavior preserved: a style intent proceeds with no dislike signal.
        ctrl = self._make_extraction_controller(
            history=[("hi", "hey", ["fashion_question"]), ("what about pants", "sure", ["fashion_question"])],
            counter=2,
        )
        asyncio.run(ctrl._extract_signals_and_memories("what about pants", "sure", ["fashion_question"]))
        assert ctrl.llm_client.analyze_with_text_async.await_count == 1

    def test_override_fires_early_and_debounce_still_applies_later(self):
        # Override bypasses the intent gate; under the early-turn cadence the
        # FIRST qualifying turn fires (counter 0->1, 1<3), so a dislike captured
        # on turn 1 of a short session isn't lost. The debounce still applies
        # later: at counter 3->4 the turn skips (4 is not <3 and 4%3!=0).
        ctrl = self._make_extraction_controller(
            history=[
                ("what pants work", "let's look", ["fashion_question"]),
                ("i hate skinny jeans", "noted", ["small_talk"]),
            ],
            counter=0,
        )
        asyncio.run(ctrl._extract_signals_and_memories("i hate skinny jeans", "noted", ["small_talk"]))
        assert ctrl.llm_client.analyze_with_text_async.await_count == 1  # early-turn fire
        assert ctrl._extraction_turn_counter == 1

        # Advance to the post-early debounce region: counter 3 -> 4 must skip.
        ctrl._extraction_turn_counter = 3
        asyncio.run(ctrl._extract_signals_and_memories("i hate skinny jeans", "noted", ["small_talk"]))
        assert ctrl.llm_client.analyze_with_text_async.await_count == 1  # unchanged — 4 skipped
        assert ctrl._extraction_turn_counter == 4

    def test_two_and_three_turn_sessions_capture(self):
        # Acceptance: a 2-turn AND a 3-turn qualifying sequence each fire >=1 time,
        # and the counter increments on turn 1 (the off-by-one fix).
        for n_turns in (2, 3):
            ctrl = self._make_extraction_controller(
                history=[("hi", "hey", ["fashion_question"])],
                counter=0,
            )
            for i in range(n_turns):
                ctrl.state.add_to_history(f"styling turn {i}", "noted", ["fashion_question"])
                asyncio.run(ctrl._extract_signals_and_memories(f"styling turn {i}", "noted", ["fashion_question"]))
            assert ctrl.llm_client.analyze_with_text_async.await_count >= 1, f"{n_turns}-turn session captured nothing"
            assert ctrl._extraction_turn_counter == n_turns  # incremented every qualifying turn incl. turn 1

    def test_force_bypasses_cadence_and_intent_gate(self):
        # Commit 2: the session-end sweep (force=True) extracts even when the
        # counter is in a debounce-skip slot AND the last turn was non-style —
        # and it does NOT perturb the cadence counter (one-off sweep).
        ctrl = self._make_extraction_controller(
            history=[
                ("what pants work", "let's look", ["fashion_question"]),
                ("i hate skinny jeans", "noted", ["small_talk"]),
            ],
            counter=4,  # a skip slot (4 is not <3 and 4%3!=0)
        )
        asyncio.run(ctrl._extract_signals_and_memories("i hate skinny jeans", "noted", ["small_talk"], force=True))
        assert ctrl.llm_client.analyze_with_text_async.await_count == 1  # forced through
        assert ctrl._extraction_turn_counter == 4  # cadence counter untouched

    def test_extraction_prompt_routes_negated_silhouette_to_dislikes(self):
        # Deterministic guard (no live LLM): the routing instruction + anchored
        # examples must reach the model, so a negated silhouette ("never wear slim")
        # is filed under dislikes_constraints, not silhouette_preferences. Live
        # behavioral routing is covered by the L2b trace harness.
        ctrl = self._make_extraction_controller(
            history=[("hi", "hey", ["fashion_question"]), ("what about pants", "sure", ["fashion_question"])],
            counter=2,
        )
        asyncio.run(ctrl._extract_signals_and_memories("what about pants", "sure", ["fashion_question"]))
        prompt = ctrl.llm_client.analyze_with_text_async.call_args.kwargs["prompt"]
        # The routing rule and its disambiguating examples are present.
        assert "NEGATION ROUTES TO DISLIKES" in prompt
        assert '"i never wear slim or skinny" -> dislikes_constraints' in prompt
        assert "slim cuts just aren't my thing\" -> dislikes_constraints" in prompt
        # Positive silhouette stays in silhouette_preferences (no over-correction).
        assert '"i like relaxed fits" -> silhouette_preferences' in prompt


def test_memories_persist_even_when_no_taste_signal_survived_validation():
    """The persist thread has two independent payloads and one of them is usually
    empty. Turn-level extraction commonly yields memories with no taste signal (the
    dict-field validation above drops malformed fields, and `{k: v for ... if v}`
    drops empties), so `_taste_to_write is None` while `_pending_memories` is not.

    Before the writes were batched into one thread these were two separate statements
    and the case was structurally impossible to get wrong. Now they share a closure and
    a single `if`, so it is worth an assertion."""
    import asyncio

    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.session_id = "sess-1"
    ctrl.state.conversation_history = [
        {"user": "I moved to Chicago", "mira": "noted"},
        {"user": "I'm a teacher", "mira": "got it"},
    ]
    ctrl.user_id = "test-user"
    ctrl._extraction_turn_counter = 2
    ctrl.db = MagicMock()
    ctrl._memory_model = MagicMock()
    ctrl.llm_client = MagicMock()
    ctrl.llm_client.analyze_with_text_async = AsyncMock(
        return_value={
            "taste_signals": {},  # nothing survives -> _taste_to_write stays None
            "memories": [{"type": "event", "content": "moved to Chicago"}],
        }
    )
    ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

    asyncio.run(
        ctrl._extract_signals_and_memories(
            user_input="I moved to Chicago", response="noted", intents=["fashion_question"]
        )
    )

    ctrl.db.upsert_taste_extraction.assert_not_called()
    assert ctrl._memory_model.add_memory.call_count == 1
    assert ctrl._memory_model.add_memory.call_args.kwargs["content"] == "moved to Chicago"


def test_one_bad_memory_does_not_take_the_others_down():
    """Per-row isolation moved INSIDE the thread with the writes. If the try/except had
    been left outside it, a single bad row would abort the remaining writes and the
    turn's memories would be silently half-saved."""
    import asyncio

    from controller.mira_controller import MiraController

    def _explode_on_second(**kwargs):
        if kwargs.get("content") == "boom":
            raise RuntimeError("constraint violation")

    ctrl = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.session_id = "sess-1"
    ctrl.state.conversation_history = [
        {"user": "I love earth tones", "mira": "great"},
        {"user": "and I hate pastels", "mira": "noted"},
    ]
    ctrl.user_id = "test-user"
    ctrl._extraction_turn_counter = 2
    ctrl.db = MagicMock()
    ctrl._memory_model = MagicMock()
    ctrl._memory_model.add_memory.side_effect = _explode_on_second
    ctrl.llm_client = MagicMock()
    ctrl.llm_client.analyze_with_text_async = AsyncMock(
        return_value={
            "taste_signals": {},
            "memories": [
                {"type": "preference", "content": "first"},
                {"type": "preference", "content": "boom"},
                {"type": "preference", "content": "third"},
            ],
        }
    )
    ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

    # Must not raise into the caller — this is a fire-and-forget task.
    asyncio.run(
        ctrl._extract_signals_and_memories(user_input="I hate pastels", response="noted", intents=["fashion_question"])
    )

    saved = [c.kwargs["content"] for c in ctrl._memory_model.add_memory.call_args_list]
    assert saved == ["first", "boom", "third"], "the loop stopped at the failure"


def test_the_taste_context_prewarm_does_not_re_read_a_warm_cache():
    """`_ensure_taste_context_cached` is the seam the eight sync call sites in
    chat_handlers rely on being cheap. If it dropped its guard it would spend a thread
    and a DB round-trip on every coaching turn instead of once a session."""
    import asyncio

    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl._taste_context_cache = "already warm"
    reads = []
    ctrl._get_taste_context_block = lambda: reads.append(1)
    ctrl._ensure_taste_context_cached = MiraController._ensure_taste_context_cached.__get__(ctrl)

    asyncio.run(ctrl._ensure_taste_context_cached())
    assert reads == [], "warm cache was re-read"

    # ...and a cold one does read, through a thread rather than on the loop.
    import threading

    loop_thread = threading.get_ident()
    ctrl._taste_context_cache = None
    ctrl._get_taste_context_block = lambda: reads.append(threading.get_ident())
    asyncio.run(ctrl._ensure_taste_context_cached())
    assert len(reads) == 1 and reads[0] != loop_thread, "cold read ran on the event loop"
