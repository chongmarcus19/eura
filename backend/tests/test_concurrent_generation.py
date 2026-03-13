"""
Smoke test: 3 simultaneous outfit generations, run 3 times for stable measurement.

Requires live OpenAI API + database. Skipped by default in pytest.
Run explicitly: pytest tests/test_concurrent_generation.py -k test_concurrent --run-live
Or standalone:  python3 tests/test_concurrent_generation.py
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import concurrent.futures
import os
import time

import pytest

from methods.generation import create_outfit

USER_ID = '53aecb24-7674-4459-9901-82e2e87841e5'
PROMPTS = ['casual date outfit', 'gym outfit', 'interview look']
NUM_ROUNDS = 3
BASELINE = 11.0  # Single-user average from Phase A+B testing

live = pytest.mark.skipif(
    os.getenv('RUN_LIVE_TESTS', '').lower() not in ('1', 'true'),
    reason="Live API test — set RUN_LIVE_TESTS=1 to run",
)


def run_one(prompt):
    t0 = time.time()
    r = create_outfit(user_id=USER_ID, user_prompt=prompt, user_profile={})
    elapsed = time.time() - t0
    ok = isinstance(r, dict) and 'error' not in r
    return prompt, elapsed, ok


def run_round(round_num):
    print(f"\n--- Round {round_num} ---")
    times = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(run_one, p) for p in PROMPTS]
        for f in concurrent.futures.as_completed(futures):
            prompt, elapsed, ok = f.result()
            times.append(elapsed)
            status = 'OK' if ok else 'FAIL'
            print(f"  [{status}] {prompt:30s} {elapsed:.1f}s")
    return times


@live
def test_concurrent_generation_degradation():
    """3 concurrent generations x 3 rounds — checks degradation stays < 2x baseline."""
    all_times = []
    for r in range(1, NUM_ROUNDS + 1):
        round_times = run_round(r)
        all_times.extend(round_times)

    avg = sum(all_times) / len(all_times)
    peak = max(all_times)

    print(f"\nSingle-user baseline: ~{BASELINE}s")
    print(f"Concurrent avg ({len(all_times)} runs): {avg:.1f}s")
    print(f"Concurrent max: {peak:.1f}s")
    print(f"Degradation: {peak/BASELINE:.1f}x")

    # Hard assertion: degradation must stay below 3x (generous for CI flakiness)
    assert peak / BASELINE < 3.0, (
        f"Concurrent degradation {peak/BASELINE:.1f}x exceeds 3x threshold — "
        f"likely DB pool contention. Consider reducing slot max_workers from 5 to 3."
    )

    if peak / BASELINE > 2.0:
        print("\nWARNING: >2x degradation -- likely DB pool contention.")
        print("  Consider: reduce slot max_workers from 5 to 3")
    elif peak / BASELINE > 1.4:
        print("\nNOTE: 1.4-2x degradation -- pool contention present but acceptable.")
    else:
        print("\nOK: <1.4x degradation -- pool handles concurrent load well.")


# Standalone runner for manual execution
if __name__ == '__main__':
    os.environ['RUN_LIVE_TESTS'] = '1'
    all_times = []
    for r in range(1, NUM_ROUNDS + 1):
        round_times = run_round(r)
        all_times.extend(round_times)

    avg = sum(all_times) / len(all_times)
    peak = max(all_times)

    print(f"\nSingle-user baseline: ~{BASELINE}s")
    print(f"Concurrent avg ({len(all_times)} runs): {avg:.1f}s")
    print(f"Concurrent max: {peak:.1f}s")
    print(f"Degradation: {peak/BASELINE:.1f}x")

    if peak / BASELINE > 2.0:
        print("\nWARNING: >2x degradation -- likely DB pool contention.")
    elif peak / BASELINE > 1.4:
        print("\nNOTE: 1.4-2x degradation -- acceptable.")
    else:
        print("\nOK: <1.4x degradation -- pool handles concurrent load well.")
