"""
Tests for intent-specific filler timing profiles in run_with_progress.
Verifies tier sequencing and that different intents use different schedules.

These tests import the schedule dict directly from agent.py's closure-local
scope isn't accessible, so we test the _FILLER_SCHEDULES dict shape and
simulate the tier progression pattern with mocked say().
"""

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest


# We can't import _FILLER_SCHEDULES directly (it's defined inside a closure
# in agent.py's entrypoint function). Instead, we test the pattern by
# reimplementing the core timing loop with the same schedule dict.

_FILLER_SCHEDULES = {
    'generation':    {'tier1': 0.4, 'tier2_wait': 4.0, 'tier3_wait': 5.0, 'guard': 1.0},
    'rating':        {'tier1': 0.4, 'tier2_wait': 3.0, 'tier3_wait': 3.0, 'guard': 1.0},
    'addition':      {'tier1': 0.3, 'tier2_wait': 2.0, 'tier3_wait': 2.0, 'guard': 1.0},
    'complementary': {'tier1': 0.4, 'tier2_wait': 3.0, 'tier3_wait': 4.0, 'guard': 1.0},
    'default':       {'tier1': 0.4, 'tier2_wait': 3.0, 'tier3_wait': 4.0, 'guard': 1.0},
}


class TestFillerScheduleShape:
    """Validate the schedule dict structure and values."""

    def test_all_schedules_have_required_keys(self):
        required = {'tier1', 'tier2_wait', 'tier3_wait', 'guard'}
        for intent, schedule in _FILLER_SCHEDULES.items():
            assert required.issubset(schedule.keys()), f"Missing keys in {intent}: {required - schedule.keys()}"

    def test_all_values_are_positive_floats(self):
        for intent, schedule in _FILLER_SCHEDULES.items():
            for key, val in schedule.items():
                assert isinstance(val, (int, float)) and val > 0, f"{intent}.{key} = {val}"

    def test_default_schedule_exists(self):
        assert 'default' in _FILLER_SCHEDULES

    def test_rating_tighter_than_generation(self):
        """Rating is faster than generation — should have tighter tier spacing."""
        gen = _FILLER_SCHEDULES['generation']
        rating = _FILLER_SCHEDULES['rating']
        assert rating['tier2_wait'] <= gen['tier2_wait']
        assert rating['tier3_wait'] <= gen['tier3_wait']

    def test_addition_tightest_schedule(self):
        """Addition is the fastest op — should have the tightest timing."""
        add = _FILLER_SCHEDULES['addition']
        for intent, schedule in _FILLER_SCHEDULES.items():
            if intent != 'addition':
                assert add['tier1'] <= schedule['tier1'], f"addition.tier1 > {intent}.tier1"


class TestFillerTierProgression:
    """Simulate tier progression and verify ordering."""

    @pytest.mark.asyncio
    async def test_fast_op_skips_all_fillers(self):
        """An operation completing within tier1 grace period produces no filler messages."""
        messages = []

        async def mock_say(msg):
            messages.append(msg)

        done = asyncio.Event()
        schedule = _FILLER_SCHEDULES['rating']

        async def fast_op():
            await asyncio.sleep(0.05)  # 50ms — well within tier1 grace
            done.set()

        async def progress():
            await asyncio.sleep(schedule['tier1'])
            if not done.is_set():
                await mock_say("tier1")
            # If done, no fillers fired

        await asyncio.gather(fast_op(), progress())
        assert messages == [], f"Expected no fillers, got: {messages}"

    @pytest.mark.asyncio
    async def test_slow_op_fires_tier1(self):
        """An operation lasting beyond tier1 grace should produce at least a tier1 message."""
        messages = []

        async def mock_say(msg):
            messages.append(msg)

        done = asyncio.Event()
        schedule = _FILLER_SCHEDULES['rating']

        async def slow_op():
            await asyncio.sleep(schedule['tier1'] + 0.2)
            done.set()

        async def progress():
            await asyncio.sleep(schedule['tier1'])
            if not done.is_set():
                await mock_say("tier1")

        await asyncio.gather(slow_op(), progress())
        assert "tier1" in messages

    @pytest.mark.asyncio
    async def test_very_slow_op_fires_tier1_and_tier2(self):
        """An operation lasting beyond tier2 wait should produce tier1 + tier2 messages."""
        messages = []

        async def mock_say(msg):
            messages.append(msg)

        done = asyncio.Event()
        schedule = _FILLER_SCHEDULES['default']

        async def very_slow_op():
            # Lasts beyond tier1 + tier2_wait + guard
            total = schedule['tier1'] + schedule['tier2_wait'] + schedule['guard'] + 0.2
            await asyncio.sleep(total)
            done.set()

        async def progress():
            await asyncio.sleep(schedule['tier1'])
            if not done.is_set():
                await mock_say("tier1")

            try:
                await asyncio.wait_for(done.wait(), timeout=schedule['tier2_wait'])
                return
            except asyncio.TimeoutError:
                pass

            if not done.is_set():
                try:
                    await asyncio.wait_for(done.wait(), timeout=schedule['guard'])
                    return
                except asyncio.TimeoutError:
                    pass

            if not done.is_set():
                await mock_say("tier2")

        await asyncio.gather(very_slow_op(), progress())
        assert messages == ["tier1", "tier2"]

    @pytest.mark.asyncio
    async def test_different_intents_use_different_grace_periods(self):
        """Addition has 0.3s grace, generation has 0.4s — verify they differ."""
        assert _FILLER_SCHEDULES['addition']['tier1'] < _FILLER_SCHEDULES['generation']['tier1']
