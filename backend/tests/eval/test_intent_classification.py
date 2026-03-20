"""
Intent classification eval harness.

Runs all test cases from fixtures/intent_test_cases.json against the live
intent classifier and reports accuracy by category and intent.

Usage:
    # Full eval (makes real LLM calls — ~60 cases × ~0.5s each ≈ 30s):
    cd backend && pytest tests/eval/test_intent_classification.py -v

    # Run only clear cases (faster):
    cd backend && pytest tests/eval/test_intent_classification.py -v -k "clear"

    # Show accuracy summary only:
    cd backend && pytest tests/eval/test_intent_classification.py -v --tb=no

The harness does NOT mock LLM calls — it tests real classification accuracy.
Mark this as slow/integration in CI if needed.
"""

import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

from controller.intent_classifier import classify_intents, classify_chat_type

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FIXTURES_PATH = Path(__file__).parent.parent / "fixtures" / "intent_test_cases.json"


def _load_test_cases() -> List[Dict]:
    with open(FIXTURES_PATH) as f:
        return json.load(f)


_ALL_CASES = _load_test_cases()

# Accuracy tracking — filled during the test run, reported in the summary fixture.
_results: List[Dict] = []


# ---------------------------------------------------------------------------
# Parametrized test — one test per case
# ---------------------------------------------------------------------------


def _case_id(case: Dict) -> str:
    """Human-readable test ID: 'clear__generate_outfit__make_me_a_casual_outfit'."""
    slug = case["input"][:40].replace(" ", "_").replace("'", "")
    return f"{case['category']}__{case['expected_intent']}__{slug}"


@pytest.mark.parametrize("case", _ALL_CASES, ids=[_case_id(c) for c in _ALL_CASES])
@pytest.mark.asyncio
async def test_intent_classification(case: Dict):
    """Classify a single test case and check the primary intent matches."""
    user_input = case["input"]
    expected = case["expected_intent"]
    current_flow = case.get("current_flow")
    category = case["category"]

    # Fast-path cases (greetings, thanks, confirmations) are handled by
    # classify_chat_type and returned as general_chat by classify_intents.
    # We still run them through classify_intents to test the full path.
    intents = await classify_intents(
        user_input=user_input,
        current_flow=current_flow,
    )

    primary_intent = intents[0]["intent"] if intents else "unclear"
    passed = primary_intent == expected

    _results.append({
        "input": user_input,
        "expected": expected,
        "actual": primary_intent,
        "category": category,
        "passed": passed,
    })

    assert passed, (
        f"Expected '{expected}' but got '{primary_intent}' "
        f"for input: \"{user_input}\" (category={category}, flow={current_flow})"
    )


# ---------------------------------------------------------------------------
# Summary fixture — prints accuracy report after all tests run
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True, scope="session")
def print_accuracy_summary(request):
    """Print accuracy breakdown after the full test session."""
    yield

    if not _results:
        return

    total = len(_results)
    passed = sum(1 for r in _results if r["passed"])

    # By category
    categories: Dict[str, Dict] = {}
    for r in _results:
        cat = r["category"]
        if cat not in categories:
            categories[cat] = {"total": 0, "passed": 0}
        categories[cat]["total"] += 1
        if r["passed"]:
            categories[cat]["passed"] += 1

    # By intent
    intents: Dict[str, Dict] = {}
    for r in _results:
        intent = r["expected"]
        if intent not in intents:
            intents[intent] = {"total": 0, "passed": 0}
        intents[intent]["total"] += 1
        if r["passed"]:
            intents[intent]["passed"] += 1

    print("\n" + "=" * 60)
    print(f"INTENT CLASSIFICATION EVAL — {passed}/{total} ({100*passed/total:.0f}%)")
    print("=" * 60)

    print("\nBy category:")
    for cat, stats in sorted(categories.items()):
        pct = 100 * stats["passed"] / stats["total"]
        print(f"  {cat:20s}  {stats['passed']}/{stats['total']}  ({pct:.0f}%)")

    print("\nBy intent:")
    for intent, stats in sorted(intents.items()):
        pct = 100 * stats["passed"] / stats["total"]
        marker = " ✗" if pct < 100 else ""
        print(f"  {intent:25s}  {stats['passed']}/{stats['total']}  ({pct:.0f}%){marker}")

    # Show failures
    failures = [r for r in _results if not r["passed"]]
    if failures:
        print(f"\nFailures ({len(failures)}):")
        for f in failures:
            print(f"  \"{f['input']}\" — expected {f['expected']}, got {f['actual']}")
    print()
