"""
Tests for latency masking (three-tier run_with_progress pattern).

Exercises the actual async machinery: Event, gather, sleep timings,
grace period, mid-tier (tier 2), extended (tier 3), 1-second guards,
intent routing, error propagation, and message bank coverage.
"""

import asyncio
import sys
import os
import time

# Add backend to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from controller.eura_persona import (
    get_progress_message,
    _last_message_index,
    _PROGRESS_MESSAGES,
    _MID_PROGRESS_MESSAGES,
    _EXTENDED_PROGRESS_MESSAGES,
)


# ---------------------------------------------------------------------------
# Standalone run_with_progress (mirrors agent.py 3-tier implementation)
# Uses a list to capture "spoken" messages instead of real TTS.
# ---------------------------------------------------------------------------

def make_run_with_progress(spoken_messages: list):
    """
    Build a run_with_progress function that records spoken messages
    instead of calling TTS. Mirrors the 3-tier implementation in agent.py.
    """

    async def say(text: str):
        spoken_messages.append({"text": text, "time": time.monotonic()})
        # Simulate TTS speaking duration (~200ms)
        await asyncio.sleep(0.05)

    async def run_with_progress(coro, intent="default"):
        done = asyncio.Event()
        result_box = {}

        async def _run():
            try:
                result_box["value"] = await coro
            except Exception as e:
                result_box["error"] = e
            finally:
                done.set()

        async def _progress():
            # Tier 1: Grace period (400ms)
            await asyncio.sleep(0.4)

            if not done.is_set():
                msg = get_progress_message(intent, extended=False)
                await say(msg)

            # Tier 2: wait 3s after tier 1 completes
            try:
                await asyncio.wait_for(done.wait(), timeout=3.0)
                return
            except asyncio.TimeoutError:
                pass

            # 1s guard before tier 2
            if not done.is_set():
                try:
                    await asyncio.wait_for(done.wait(), timeout=1.0)
                    return
                except asyncio.TimeoutError:
                    pass

            if not done.is_set():
                msg2 = get_progress_message(intent, extended="mid")
                await say(msg2)

            # Tier 3: wait 3s after tier 2 completes
            try:
                await asyncio.wait_for(done.wait(), timeout=3.0)
                return
            except asyncio.TimeoutError:
                pass

            # 1s guard before tier 3
            if not done.is_set():
                try:
                    await asyncio.wait_for(done.wait(), timeout=1.0)
                    return
                except asyncio.TimeoutError:
                    pass

            if not done.is_set():
                msg3 = get_progress_message(intent, extended=True)
                await say(msg3)

            await done.wait()

        await asyncio.gather(
            asyncio.create_task(_run()),
            asyncio.create_task(_progress()),
        )

        if "error" in result_box:
            raise result_box["error"]
        return result_box["value"]

    return run_with_progress


# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------

async def fast_operation():
    """Simulates a fast operation (<400ms) — e.g. simple chat response."""
    await asyncio.sleep(0.1)
    return "fast_result"


async def moderate_operation():
    """Simulates a moderate operation (~2s) — e.g. closet item upload."""
    await asyncio.sleep(2.0)
    return "moderate_result"


async def slow_operation():
    """Simulates a slow operation (~7s) — triggers tiers 1 and 2."""
    await asyncio.sleep(7.0)
    return "slow_result"


async def very_slow_operation():
    """Simulates a very slow operation (~14s) — triggers all 3 tiers."""
    await asyncio.sleep(14.0)
    return "very_slow_result"


async def failing_operation():
    """Simulates an operation that raises an error."""
    await asyncio.sleep(1.0)
    raise ValueError("OpenAI API timeout")


async def guard_edge_operation():
    """Completes at ~4.0s — during the 1s guard before tier 2.
    Timeline: 0.4s tier1 + 0.05s say + 3.0s wait = 3.45s, then guard starts.
    Operation finishes at 4.0s which is inside the 1s guard window (3.45-4.45s).
    Should get tier 1 only (tier 2 skipped by guard)."""
    await asyncio.sleep(4.0)
    return "guard_edge_result"


# ---------------------------------------------------------------------------
# Tests (pytest-discoverable)
# ---------------------------------------------------------------------------

import pytest


@pytest.mark.asyncio
async def test_fast_operation_no_filler():
    """Fast operation (<400ms) should complete before grace period — zero messages."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    result = await run_with_progress(fast_operation())

    assert result == "fast_result"
    assert len(spoken) == 0, f"Expected 0 messages for fast op, got {len(spoken)}"


@pytest.mark.asyncio
async def test_moderate_operation_one_message():
    """Moderate operation (~2s) should get exactly one progress message (tier 1)."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    result = await run_with_progress(moderate_operation())

    assert result == "moderate_result"
    assert len(spoken) == 1, f"Expected 1 message, got {len(spoken)}"
    assert spoken[0]["text"] in _PROGRESS_MESSAGES["default"]


@pytest.mark.asyncio
async def test_slow_operation_two_messages():
    """Slow operation (~7s) should get tier 1 + tier 2 (mid) messages."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    start = time.monotonic()
    result = await run_with_progress(slow_operation())

    assert result == "slow_result"
    assert len(spoken) == 2, f"Expected 2 messages, got {len(spoken)}: {[m['text'] for m in spoken]}"

    # First message: tier 1 (default bank)
    assert spoken[0]["text"] in _PROGRESS_MESSAGES["default"]
    # Second message: tier 2 (mid bank)
    assert spoken[1]["text"] in _MID_PROGRESS_MESSAGES["default"]

    # Timing: tier 1 ~0.4s, tier 2 ~4.4s (0.4 grace + 0.05 say + 3.0 wait + 1.0 guard)
    t1_offset = spoken[0]["time"] - start
    t2_offset = spoken[1]["time"] - start
    assert 0.3 < t1_offset < 0.6, f"Tier 1 at {t1_offset:.2f}s, expected ~0.4s"
    assert 4.0 < t2_offset < 5.5, f"Tier 2 at {t2_offset:.2f}s, expected ~4.5s"


@pytest.mark.asyncio
async def test_very_slow_operation_three_messages():
    """Very slow operation (~14s) should trigger all 3 tiers."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    result = await run_with_progress(very_slow_operation())

    assert result == "very_slow_result"
    assert len(spoken) == 3, f"Expected 3 messages, got {len(spoken)}: {[m['text'] for m in spoken]}"

    # Tier 1: default bank, Tier 2: mid bank, Tier 3: extended bank
    assert spoken[0]["text"] in _PROGRESS_MESSAGES["default"]
    assert spoken[1]["text"] in _MID_PROGRESS_MESSAGES["default"]
    assert spoken[2]["text"] in _EXTENDED_PROGRESS_MESSAGES["default"]


@pytest.mark.asyncio
async def test_guard_skips_tier2():
    """Operation completing during the 1s guard window should skip tier 2."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    result = await run_with_progress(guard_edge_operation())

    assert result == "guard_edge_result"
    # Should get tier 1 only — result arrives during the 1s guard before tier 2
    assert len(spoken) == 1, (
        f"Expected 1 message (tier 2 should be skipped by guard), "
        f"got {len(spoken)}: {[m['text'] for m in spoken]}"
    )


@pytest.mark.asyncio
async def test_error_propagation():
    """Errors from the operation should propagate, progress messages still work."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    with pytest.raises(ValueError, match="OpenAI API timeout"):
        await run_with_progress(failing_operation())

    # Operation takes 1s (>400ms grace), so should get 1 message
    assert len(spoken) == 1


@pytest.mark.asyncio
async def test_result_passthrough():
    """Complex return values should pass through unchanged."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    async def return_complex():
        await asyncio.sleep(0.5)  # Just past grace period
        return {"outfit_items": [{"id": 1, "name": "blazer"}], "score": 8.5}

    result = await run_with_progress(return_complex())

    assert result == {"outfit_items": [{"id": 1, "name": "blazer"}], "score": 8.5}
    assert len(spoken) == 1


@pytest.mark.asyncio
async def test_intent_routing_generation():
    """Intent='generation' should pull from generation message banks."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    async def gen_operation():
        await asyncio.sleep(7.0)
        return "outfit"

    await run_with_progress(gen_operation(), intent="generation")

    assert len(spoken) == 2
    # Tier 1 from generation bank
    assert spoken[0]["text"] in _PROGRESS_MESSAGES["generation"]
    # Tier 2 from generation mid bank
    assert spoken[1]["text"] in _MID_PROGRESS_MESSAGES["generation"]


@pytest.mark.asyncio
async def test_intent_routing_addition():
    """Intent='addition' should pull from addition message banks."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    async def add_operation():
        await asyncio.sleep(2.0)
        return "added"

    await run_with_progress(add_operation(), intent="addition")

    assert len(spoken) == 1
    assert spoken[0]["text"] in _PROGRESS_MESSAGES["addition"]


def test_anti_repetition():
    """Consecutive calls should never repeat the same message back-to-back."""
    _last_message_index.clear()

    messages = []
    for _ in range(20):
        msg = get_progress_message("default", extended=False)
        messages.append(msg)

    consecutive_repeats = sum(
        1 for i in range(1, len(messages)) if messages[i] == messages[i - 1]
    )
    assert consecutive_repeats == 0, f"Found {consecutive_repeats} consecutive repeats"

    unique = set(messages)
    assert len(unique) >= 4, f"Expected at least 4 unique messages, got {len(unique)}"


def test_message_bank_coverage():
    """All categories and tiers should return valid messages."""
    _last_message_index.clear()

    for category in _PROGRESS_MESSAGES:
        msg = get_progress_message(category, extended=False)
        assert msg in _PROGRESS_MESSAGES[category]

    for category in _MID_PROGRESS_MESSAGES:
        msg = get_progress_message(category, extended="mid")
        assert msg in _MID_PROGRESS_MESSAGES[category]

    for category in _EXTENDED_PROGRESS_MESSAGES:
        msg = get_progress_message(category, extended=True)
        assert msg in _EXTENDED_PROGRESS_MESSAGES[category]

    # Unknown category falls back to default
    msg = get_progress_message("nonexistent_category", extended=False)
    assert msg in _PROGRESS_MESSAGES["default"]

    msg_mid = get_progress_message("nonexistent_category", extended="mid")
    assert msg_mid in _MID_PROGRESS_MESSAGES["default"]


@pytest.mark.asyncio
async def test_concurrent_safety():
    """Multiple concurrent run_with_progress calls shouldn't interfere."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    async def op_a():
        await asyncio.sleep(1.0)
        return "result_a"

    async def op_b():
        await asyncio.sleep(1.5)
        return "result_b"

    result_a, result_b = await asyncio.gather(
        run_with_progress(op_a()),
        run_with_progress(op_b()),
    )

    assert result_a == "result_a"
    assert result_b == "result_b"
    assert len(spoken) >= 2


# ---------------------------------------------------------------------------
# Standalone runner (for manual execution outside pytest)
# ---------------------------------------------------------------------------

async def run_all_tests():
    print("=" * 60)
    print("LATENCY MASKING — ASYNC INTEGRATION TESTS (3-tier)")
    print("=" * 60)
    print()

    tests = [
        ("Test 1: Fast operation (<400ms) skips filler", test_fast_operation_no_filler),
        ("Test 2: Moderate operation (~2s) gets 1 message", test_moderate_operation_one_message),
        ("Test 3: Slow operation (~7s) gets 2 messages (tier 1+2)", test_slow_operation_two_messages),
        ("Test 4: Very slow operation (~14s) gets 3 messages", test_very_slow_operation_three_messages),
        ("Test 5: Guard window skips tier 2", test_guard_skips_tier2),
        ("Test 6: Error propagation", test_error_propagation),
        ("Test 7: Complex result passthrough", test_result_passthrough),
        ("Test 8: Intent routing (generation)", test_intent_routing_generation),
        ("Test 9: Intent routing (addition)", test_intent_routing_addition),
        ("Test 10: Anti-repetition (20 draws)", lambda: asyncio.coroutine(lambda: test_anti_repetition())()),
        ("Test 11: All category/tier banks valid", lambda: asyncio.coroutine(lambda: test_message_bank_coverage())()),
        ("Test 12: Concurrent operations", test_concurrent_safety),
    ]

    passed = 0
    failed = 0
    for name, test_fn in tests:
        print(f"\n{name}")
        try:
            result = test_fn()
            if asyncio.iscoroutine(result):
                await result
            passed += 1
            print("  PASS")
        except Exception as e:
            print(f"  FAIL: {e}")
            failed += 1

    print(f"\n{'=' * 60}")
    print(f"Results: {passed} passed, {failed} failed, {passed + failed} total")
    print(f"{'=' * 60}")

    return failed == 0


if __name__ == "__main__":
    success = asyncio.run(run_all_tests())
    sys.exit(0 if success else 1)
