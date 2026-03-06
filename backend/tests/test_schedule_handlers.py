"""
Tests for scheduling and date parsing in MiraController.

Tests cover:
- _parse_natural_date: "Saturday", "tomorrow", "today", "March 15", empty, gibberish
- _detect_multi_outfit_count: digit counts, "a couple", "a few", plain text, capped at 5
- _handle_schedule_outfit: no outfit, no outfit_id, no date, success, model failure
- _handle_check_schedule: single day found, single day empty, week view
"""

import sys
from pathlib import Path
from datetime import date, timedelta
from unittest.mock import patch, MagicMock, AsyncMock
import asyncio

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))


# ---------------------------------------------------------------------------
# Helper: build a MiraController with a stubbed __init__ so we can call
# instance methods without needing a real DB / user.
# ---------------------------------------------------------------------------

def _make_controller():
    """Return a MiraController whose __init__ is bypassed."""
    with patch("controller.mira_controller.MiraController.__init__", return_value=None):
        from controller.mira_controller import MiraController
        ctrl = MiraController()  # __init__ is a no-op
    return ctrl


# ============================================
# _parse_natural_date tests
# ============================================

def test_parse_natural_date_saturday():
    """'Saturday' returns the next Saturday from today."""
    ctrl = _make_controller()
    today = date.today()
    result = ctrl._parse_natural_date("Saturday")
    assert result is not None
    # result should be a Saturday (weekday 5) and within the next 7 days
    assert result.weekday() == 5
    delta = (result - today).days
    assert 1 <= delta <= 7


def test_parse_natural_date_tomorrow():
    """'tomorrow' returns today + 1 day."""
    ctrl = _make_controller()
    expected = date.today() + timedelta(days=1)
    assert ctrl._parse_natural_date("tomorrow") == expected


def test_parse_natural_date_today():
    """'today' returns today."""
    ctrl = _make_controller()
    assert ctrl._parse_natural_date("today") == date.today()


def test_parse_natural_date_month_day():
    """'March 15' returns the correct date (this year or next)."""
    ctrl = _make_controller()
    today = date.today()
    result = ctrl._parse_natural_date("March 15")
    assert result is not None
    assert result.month == 3
    assert result.day == 15
    # Should be in the future (or today if today is March 15)
    assert result >= today


def test_parse_natural_date_empty():
    """Empty string returns None."""
    ctrl = _make_controller()
    assert ctrl._parse_natural_date("") is None


def test_parse_natural_date_gibberish():
    """Random gibberish returns None."""
    ctrl = _make_controller()
    assert ctrl._parse_natural_date("random gibberish") is None


def test_parse_natural_date_next_tuesday():
    """'next Tuesday' returns a future Tuesday."""
    ctrl = _make_controller()
    result = ctrl._parse_natural_date("next Tuesday")
    assert result is not None
    assert result.weekday() == 1  # Tuesday
    assert result > date.today()


def test_parse_natural_date_ordinal():
    """'the 15th' returns a date with day=15."""
    ctrl = _make_controller()
    result = ctrl._parse_natural_date("the 15th")
    assert result is not None
    assert result.day == 15
    assert result >= date.today()


def test_parse_natural_date_iso():
    """ISO format '2026-06-01' is parsed correctly."""
    ctrl = _make_controller()
    result = ctrl._parse_natural_date("2026-06-01")
    assert result == date(2026, 6, 1)


# ============================================
# _detect_multi_outfit_count tests
# ============================================

def test_detect_multi_outfit_count_explicit_number():
    """'give me 3 options' returns 3."""
    ctrl = _make_controller()
    assert ctrl._detect_multi_outfit_count("give me 3 options") == 3


def test_detect_multi_outfit_count_couple():
    """'a couple of outfits' returns 2."""
    ctrl = _make_controller()
    assert ctrl._detect_multi_outfit_count("a couple of outfits") == 2


def test_detect_multi_outfit_count_few():
    """'a few looks' returns 3."""
    ctrl = _make_controller()
    assert ctrl._detect_multi_outfit_count("a few looks") == 3


def test_detect_multi_outfit_count_single():
    """'make me an outfit' (no multi-request) returns None."""
    ctrl = _make_controller()
    assert ctrl._detect_multi_outfit_count("make me an outfit") is None


def test_detect_multi_outfit_count_capped():
    """'10 outfits' is capped at 5."""
    ctrl = _make_controller()
    assert ctrl._detect_multi_outfit_count("10 outfits") == 5


def test_detect_multi_outfit_count_several():
    """'several' returns 3."""
    ctrl = _make_controller()
    assert ctrl._detect_multi_outfit_count("show me several options") == 3


def test_detect_multi_outfit_count_multiple():
    """'multiple' returns 3."""
    ctrl = _make_controller()
    assert ctrl._detect_multi_outfit_count("I want multiple outfits") == 3


def test_detect_multi_outfit_count_one():
    """'1 outfit' returns 1 (min clamp)."""
    ctrl = _make_controller()
    assert ctrl._detect_multi_outfit_count("1 outfit") == 1


# ============================================
# _handle_schedule_outfit tests
# ============================================

def _make_controller_with_state(**overrides):
    """Build a controller with mocked state for handler tests."""
    ctrl = _make_controller()
    ctrl.user_id = "test-user-123"
    ctrl.db = MagicMock()

    # Mock state
    state = MagicMock()
    state.last_suggested_outfit = overrides.get("outfit", None)
    ctrl.state = state

    return ctrl


def test_schedule_outfit_no_outfit():
    """No active outfit returns prompt to create one."""
    ctrl = _make_controller_with_state(outfit=None)
    result = asyncio.get_event_loop().run_until_complete(
        ctrl._handle_schedule_outfit({}, "save this for Saturday", {})
    )
    assert result['data'] is None
    assert "don't have an outfit" in result['response']


def test_schedule_outfit_no_outfit_id():
    """Outfit without outfit_id returns prompt to save first."""
    ctrl = _make_controller_with_state(outfit={"items": []})
    result = asyncio.get_event_loop().run_until_complete(
        ctrl._handle_schedule_outfit({}, "save this for Saturday", {})
    )
    assert result['data'] is None
    assert "saved yet" in result['response']


def test_schedule_outfit_no_date():
    """No parseable date returns prompt asking for date."""
    ctrl = _make_controller_with_state(outfit={"outfit_id": "abc", "items": []})
    result = asyncio.get_event_loop().run_until_complete(
        ctrl._handle_schedule_outfit({}, "save this", {})
    )
    assert result['data'] == {'awaiting': 'schedule_date'}
    assert "What date" in result['response']


@patch("api.models.ScheduledOutfitModel")
def test_schedule_outfit_success(mock_model_cls):
    """Successful scheduling returns confirmation with date."""
    mock_instance = MagicMock()
    mock_instance.schedule_outfit.return_value = {"id": "sched-1"}
    mock_model_cls.return_value = mock_instance

    ctrl = _make_controller_with_state(outfit={"outfit_id": "abc-123", "items": []})
    result = asyncio.get_event_loop().run_until_complete(
        ctrl._handle_schedule_outfit(
            {"schedule_date": "Saturday"}, "save this for Saturday", {}
        )
    )
    assert result['data'] is not None
    assert "scheduled" in result['data'] or "date" in result['data']
    assert "Done" in result['response'] or "saved" in result['response']
    mock_instance.schedule_outfit.assert_called_once()


@patch("api.models.ScheduledOutfitModel")
def test_schedule_outfit_model_failure(mock_model_cls):
    """Model exception returns error response."""
    mock_instance = MagicMock()
    mock_instance.schedule_outfit.side_effect = Exception("DB error")
    mock_model_cls.return_value = mock_instance

    ctrl = _make_controller_with_state(outfit={"outfit_id": "abc-123", "items": []})
    result = asyncio.get_event_loop().run_until_complete(
        ctrl._handle_schedule_outfit(
            {"schedule_date": "Saturday"}, "save this for Saturday", {}
        )
    )
    assert result['data'] is None
    assert "couldn't" in result['response'].lower() or "try again" in result['response'].lower()


# ============================================
# _handle_check_schedule tests
# ============================================

@patch("api.models.ScheduledOutfitModel")
def test_check_schedule_single_day_found(mock_model_cls):
    """Single day with scheduled outfit returns it."""
    mock_instance = MagicMock()
    mock_instance.get_scheduled_outfits.return_value = [
        {"outfit_id": "o1", "occasion": "interview", "scheduled_date": "2026-03-10"}
    ]
    mock_model_cls.return_value = mock_instance

    ctrl = _make_controller_with_state()
    result = asyncio.get_event_loop().run_until_complete(
        ctrl._handle_check_schedule(
            {"schedule_date": "Tuesday"}, "what am I wearing Tuesday?", {}
        )
    )
    assert result['data'] is not None
    assert "scheduled_outfits" in result['data']
    assert len(result['data']['scheduled_outfits']) == 1


@patch("api.models.ScheduledOutfitModel")
def test_check_schedule_single_day_empty(mock_model_cls):
    """Single day with no outfits suggests creating one."""
    mock_instance = MagicMock()
    mock_instance.get_scheduled_outfits.return_value = []
    mock_model_cls.return_value = mock_instance

    ctrl = _make_controller_with_state()
    result = asyncio.get_event_loop().run_until_complete(
        ctrl._handle_check_schedule(
            {"schedule_date": "Friday"}, "what am I wearing Friday?", {}
        )
    )
    assert result['data'] is None
    assert "Nothing scheduled" in result['response'] or "nothing" in result['response'].lower()


@patch("api.models.ScheduledOutfitModel")
def test_check_schedule_week_view(mock_model_cls):
    """No specific date returns week view."""
    mock_instance = MagicMock()
    mock_instance.get_scheduled_outfits.return_value = [
        {"outfit_id": "o1", "scheduled_date": "2026-03-09"},
        {"outfit_id": "o2", "scheduled_date": "2026-03-11"},
    ]
    mock_model_cls.return_value = mock_instance

    ctrl = _make_controller_with_state()
    result = asyncio.get_event_loop().run_until_complete(
        ctrl._handle_check_schedule({}, "show me my week", {})
    )
    assert result['data'] is not None
    assert "scheduled_outfits" in result['data']
    assert "2" in result['response']
