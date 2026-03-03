"""
Tests for latency masking (run_with_progress pattern).

Exercises the actual async machinery: Event, gather, sleep timings,
grace period, extended messages, error propagation, and message bank.
"""

import asyncio
import sys
import os
import time

# Add backend to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from controller.eura_persona import get_progress_message, _last_message_index


# ---------------------------------------------------------------------------
# Standalone run_with_progress (extracted from agent.py entrypoint closure)
# Uses a list to capture "spoken" messages instead of real TTS.
# ---------------------------------------------------------------------------

def make_run_with_progress(spoken_messages: list):
    """
    Build a run_with_progress function that records spoken messages
    instead of calling TTS.
    """

    async def say(text: str):
        spoken_messages.append({"text": text, "time": time.monotonic()})
        # Simulate TTS speaking duration (~200ms)
        await asyncio.sleep(0.05)

    async def run_with_progress(coro):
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
            await asyncio.sleep(0.4)

            if not done.is_set():
                msg = get_progress_message("default", extended=False)
                await say(msg)

            try:
                await asyncio.wait_for(done.wait(), timeout=5.0)
                return
            except asyncio.TimeoutError:
                pass

            if not done.is_set():
                msg2 = get_progress_message("default", extended=True)
                await say(msg2)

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
    """Simulates a slow operation (~7s) — e.g. outfit generation."""
    await asyncio.sleep(7.0)
    return "slow_result"


async def failing_operation():
    """Simulates an operation that raises an error."""
    await asyncio.sleep(1.0)
    raise ValueError("OpenAI API timeout")


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

async def test_fast_operation_no_filler():
    """Fast operation (<400ms) should complete before grace period — zero messages."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    result = await run_with_progress(fast_operation())

    assert result == "fast_result", f"Expected 'fast_result', got {result}"
    assert len(spoken) == 0, f"Expected 0 messages for fast op, got {len(spoken)}: {[m['text'] for m in spoken]}"
    print("  PASS: fast operation — no filler spoken")


async def test_moderate_operation_one_message():
    """Moderate operation (~2s) should get exactly one progress message."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    result = await run_with_progress(moderate_operation())

    assert result == "moderate_result", f"Expected 'moderate_result', got {result}"
    assert len(spoken) == 1, f"Expected 1 message, got {len(spoken)}: {[m['text'] for m in spoken]}"

    # Verify it's from the default bank (not extended)
    from controller.eura_persona import _PROGRESS_MESSAGES
    assert spoken[0]["text"] in _PROGRESS_MESSAGES["default"], \
        f"Message '{spoken[0]['text']}' not in default bank"
    print(f"  PASS: moderate operation — 1 message: \"{spoken[0]['text']}\"")


async def test_slow_operation_two_messages():
    """Slow operation (~7s) should get two progress messages (first + extended)."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    start = time.monotonic()
    result = await run_with_progress(slow_operation())
    elapsed = time.monotonic() - start

    assert result == "slow_result", f"Expected 'slow_result', got {result}"
    assert len(spoken) == 2, f"Expected 2 messages, got {len(spoken)}: {[m['text'] for m in spoken]}"

    # First message should be from default bank
    from controller.eura_persona import _PROGRESS_MESSAGES, _EXTENDED_PROGRESS_MESSAGES
    assert spoken[0]["text"] in _PROGRESS_MESSAGES["default"], \
        f"First message '{spoken[0]['text']}' not in default bank"

    # Second message should be from extended bank
    assert spoken[1]["text"] in _EXTENDED_PROGRESS_MESSAGES["default"], \
        f"Second message '{spoken[1]['text']}' not in extended bank"

    # Timing: first message ~0.4s, second ~5.4s
    first_offset = spoken[0]["time"] - start
    second_offset = spoken[1]["time"] - start
    assert 0.3 < first_offset < 0.6, f"First message at {first_offset:.2f}s, expected ~0.4s"
    assert 5.0 < second_offset < 6.5, f"Second message at {second_offset:.2f}s, expected ~5.4s"

    print(f"  PASS: slow operation — 2 messages at {first_offset:.2f}s and {second_offset:.2f}s")


async def test_error_propagation():
    """Errors from the operation should propagate, progress messages still work."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    error_caught = False
    try:
        await run_with_progress(failing_operation())
    except ValueError as e:
        error_caught = True
        assert str(e) == "OpenAI API timeout", f"Wrong error: {e}"

    assert error_caught, "Expected ValueError to propagate"
    # Operation takes 1s (>400ms grace), so should get 1 message
    assert len(spoken) == 1, f"Expected 1 message before error, got {len(spoken)}"
    print(f"  PASS: error propagation — caught ValueError, 1 message spoken")


async def test_result_passthrough():
    """Complex return values should pass through unchanged."""
    spoken = []
    run_with_progress = make_run_with_progress(spoken)

    async def return_complex():
        await asyncio.sleep(0.5)  # Just past grace period
        return {"outfit_items": [{"id": 1, "name": "blazer"}], "score": 8.5}

    result = await run_with_progress(return_complex())

    assert result == {"outfit_items": [{"id": 1, "name": "blazer"}], "score": 8.5}
    assert len(spoken) == 1  # Past grace period, gets 1 message
    print(f"  PASS: complex result passthrough — dict returned correctly")


async def test_anti_repetition():
    """Consecutive calls should never repeat the same message back-to-back."""
    # Clear state
    _last_message_index.clear()

    messages = []
    for _ in range(20):
        msg = get_progress_message("default", extended=False)
        messages.append(msg)

    consecutive_repeats = sum(
        1 for i in range(1, len(messages)) if messages[i] == messages[i - 1]
    )
    assert consecutive_repeats == 0, \
        f"Found {consecutive_repeats} consecutive repeats in: {messages}"

    # With 10 messages in the bank, 20 draws should use most of them
    unique = set(messages)
    assert len(unique) >= 4, f"Expected at least 4 unique messages, got {len(unique)}"
    print(f"  PASS: anti-repetition — 0 consecutive repeats, {len(unique)} unique messages in 20 draws")


async def test_message_bank_coverage():
    """All categories should return valid messages."""
    from controller.eura_persona import _PROGRESS_MESSAGES, _EXTENDED_PROGRESS_MESSAGES
    _last_message_index.clear()

    for category in _PROGRESS_MESSAGES:
        msg = get_progress_message(category, extended=False)
        assert msg in _PROGRESS_MESSAGES[category], \
            f"Message '{msg}' not in {category} bank"

    for category in _EXTENDED_PROGRESS_MESSAGES:
        msg = get_progress_message(category, extended=True)
        assert msg in _EXTENDED_PROGRESS_MESSAGES[category], \
            f"Extended message '{msg}' not in {category} bank"

    # Unknown category falls back to default
    msg = get_progress_message("nonexistent_category", extended=False)
    assert msg in _PROGRESS_MESSAGES["default"], \
        f"Unknown category should fall back to default, got '{msg}'"

    print(f"  PASS: all {len(_PROGRESS_MESSAGES)} categories + {len(_EXTENDED_PROGRESS_MESSAGES)} extended + fallback OK")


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

    # Run two operations concurrently, each with their own progress
    result_a, result_b = await asyncio.gather(
        run_with_progress(op_a()),
        run_with_progress(op_b()),
    )

    assert result_a == "result_a"
    assert result_b == "result_b"
    # Both operations >400ms, so each gets at least 1 message = 2 total
    assert len(spoken) >= 2, f"Expected >= 2 messages, got {len(spoken)}"
    print(f"  PASS: concurrent operations — both returned correctly, {len(spoken)} messages total")


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

async def run_all_tests():
    print("=" * 60)
    print("LATENCY MASKING — ASYNC INTEGRATION TESTS")
    print("=" * 60)
    print()

    tests = [
        ("Test 1: Fast operation (<400ms) skips filler", test_fast_operation_no_filler),
        ("Test 2: Moderate operation (~2s) gets 1 message", test_moderate_operation_one_message),
        ("Test 3: Slow operation (~7s) gets 2 messages", test_slow_operation_two_messages),
        ("Test 4: Error propagation", test_error_propagation),
        ("Test 5: Complex result passthrough", test_result_passthrough),
        ("Test 6: Anti-repetition (20 draws)", test_anti_repetition),
        ("Test 7: All category banks valid", test_message_bank_coverage),
        ("Test 8: Concurrent operations", test_concurrent_safety),
    ]

    passed = 0
    failed = 0
    for name, test_fn in tests:
        print(f"\n{name}")
        try:
            await test_fn()
            passed += 1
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
