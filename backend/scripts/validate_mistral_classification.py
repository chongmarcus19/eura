#!/usr/bin/env python3
"""
Validation: Mistral Small vs gpt-4o-mini on intent classification accuracy.

Purpose: smoke-test Mistral's classification quality BEFORE wiring it into
production `intent_classifier.py`. If Mistral matches gpt-4o-mini on our
labeled fixture, the N11.2 swap is safe. If not, we find out here, cheap.

Uses the router from services.llm.model_router — exercises the infrastructure
as well as the model quality.

Usage:
    cd backend && MISTRAL_API_KEY=sk_... python -m scripts.validate_mistral_classification
    cd backend && python -m scripts.validate_mistral_classification --limit 20  # quick check

Requirements:
    - MISTRAL_API_KEY set (free tier OK — https://console.mistral.ai/)
    - OPENAI_API_KEY set (already in .env)
    - tests/fixtures/intent_test_cases.json (already exists)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections import Counter
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_backend_root / ".env")

from services.llm.model_router import PROVIDERS, get_client  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("validate_mistral")

FIXTURE_PATH = _backend_root / "tests" / "fixtures" / "intent_test_cases.json"

# Simplified classification prompt — strips the full production taxonomy to
# just the intents the fixture covers. Keeps the comparison fair: same prompt
# for both models, only the model differs.
CLASSIFICATION_PROMPT = """You are an intent classifier for a fashion styling app.

Given the user's message, return ONLY the intent name as a single lowercase string, no other text.

Available intents:
- generate_outfit — user wants outfit suggestions / mentions an occasion
- rate_outfit — user explicitly asks for a score/rating
- analyze_outfit — user asks "how do I look", "what do you think", general feedback
- refine_outfit — "more casual", "something different", "try again" (during active generation)
- reject_item — "change the top", "different pants", swap one item
- select_previous — "the first one", "go back"
- find_complementary — "what goes with this", "show me pants for this"
- check_compatibility — "do X and Y go together", specific items named
- add_to_closet — save to closet/wardrobe
- remove_from_closet — delete an item
- get_item_info — "tell me about this"
- show_closet — "show me my closet"
- wardrobe_analytics — "most versatile pieces", "my best basics"
- schedule_outfit — save outfit for a specific date
- check_schedule — "what am I wearing Friday"
- small_talk — sharing feelings/emotions/personal updates
- fashion_question — general fashion knowledge (not about current outfit)
- general_chat — greetings, thanks, goodbyes, simple confirmations
- unclear — cannot determine

User message: "{text}"

Intent:"""


# Tasks to compare: (label, provider, model)
MODELS_TO_COMPARE = [
    ("gpt-4o-mini", "openai", "gpt-4o-mini"),
    ("mistral-small-2503", "mistral", "mistral-small-2503"),
]


async def classify_one(client, model: str, text: str) -> tuple[str, str | None]:
    """Classify a single input. Returns (predicted_intent, error_or_none)."""
    try:
        response = await client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": CLASSIFICATION_PROMPT.format(text=text)}],
            temperature=0.1,
            max_tokens=30,
        )
        raw = (response.choices[0].message.content or "").strip().lower()
        # Model sometimes prefixes with "Intent:" or wraps in punctuation
        cleaned = raw.replace("intent:", "").strip().strip(".,\"'`")
        # Extract first word-ish token if multi-word response
        cleaned = cleaned.split()[0] if cleaned else ""
        return cleaned, None
    except Exception as e:
        return "", str(e)


# Provider-specific concurrency — Mistral's free tier has a tight rate limit,
# so we serialize requests. OpenAI's paid tier handles higher concurrency fine.
PROVIDER_CONCURRENCY = {
    "openai": 5,
    "mistral": 2,
    "google": 2,
}


async def validate_model(label: str, provider: str, model: str, test_cases: list[dict]) -> dict:
    """Run a model against all test cases. Returns summary dict."""
    logger.info(f"Running {label} on {len(test_cases)} cases...")

    # Skip if API key missing for provider
    import os

    api_key_env = PROVIDERS[provider]["api_key_env"]
    if not os.getenv(api_key_env, ""):
        logger.error(f"  SKIP {label}: {api_key_env} not set")
        return {"label": label, "skipped": True}

    # Use the router — proves the infrastructure works end-to-end
    from services.llm.model_router import MODEL_ROUTES

    original_route = MODEL_ROUTES.get("intent_classification", {}).copy()
    MODEL_ROUTES["intent_classification"] = {"provider": provider, "model": model}
    try:
        client = get_client("intent_classification")
    finally:
        MODEL_ROUTES["intent_classification"] = original_route

    # Bump the SDK's retry count so transient 429/503 errors don't count as misses.
    # AsyncOpenAI.with_options returns a configured copy without mutating the original.
    client = client.with_options(max_retries=5)

    max_concurrency = PROVIDER_CONCURRENCY.get(provider, 3)

    sem = asyncio.Semaphore(max_concurrency)

    async def run_case(case):
        async with sem:
            predicted, error = await classify_one(client, model, case["input"])
            return {
                "input": case["input"],
                "expected": case["expected_intent"],
                "predicted": predicted,
                "match": predicted == case["expected_intent"],
                "error": error,
            }

    results = await asyncio.gather(*(run_case(c) for c in test_cases))

    # Two accuracy metrics — API errors are infrastructure failures, not model
    # quality issues. Report both so the caller can judge honestly.
    matches = sum(1 for r in results if r["match"])
    errors = sum(1 for r in results if r["error"])
    responded = len(results) - errors
    quality_accuracy = matches / responded if responded else 0.0  # of responses that came back
    overall_accuracy = matches / len(results) if results else 0.0  # treats errors as misses

    return {
        "label": label,
        "provider": provider,
        "model": model,
        "total": len(results),
        "matches": matches,
        "errors": errors,
        "responded": responded,
        "quality_accuracy": quality_accuracy,
        "overall_accuracy": overall_accuracy,
        "results": results,
    }


def print_summary(summaries: list[dict]) -> None:
    print()
    print("=" * 88)
    print(f"{'Model':<24} {'Quality':>10} {'Overall':>10} {'Matches':>10} {'Errors':>8} {'Total':>8}")
    print("-" * 88)
    for s in summaries:
        if s.get("skipped"):
            print(f"{s['label']:<24} SKIPPED (missing API key)")
            continue
        print(
            f"{s['label']:<24} {s['quality_accuracy']:>9.1%} "
            f"{s['overall_accuracy']:>9.1%} "
            f"{s['matches']:>10} {s['errors']:>8} {s['total']:>8}"
        )
    print("=" * 88)
    print("Quality = accuracy of responses that came back. Overall = API errors counted as misses.")


def print_diffs(summaries: list[dict]) -> None:
    """Print cases where models disagreed or failed."""
    valid = [s for s in summaries if not s.get("skipped")]
    if len(valid) < 2:
        return

    print()
    print("Per-case disagreements and misses:")
    print("-" * 100)

    results_by_label: dict[str, list[dict]] = {s["label"]: s["results"] for s in valid}
    labels = list(results_by_label.keys())

    count = len(valid[0]["results"])
    disagreements = 0
    both_missed = 0

    for i in range(count):
        row = {label: results_by_label[label][i] for label in labels}
        expected = row[labels[0]]["expected"]
        predictions = {label: row[label]["predicted"] for label in labels}
        all_match = all(row[label]["match"] for label in labels)

        if all_match:
            continue

        all_wrong = all(not row[label]["match"] for label in labels)
        any_wrong = any(not row[label]["match"] for label in labels)

        if all_wrong:
            both_missed += 1
            marker = "BOTH WRONG"
        elif any_wrong:
            disagreements += 1
            marker = "DISAGREE  "
        else:
            continue

        input_text = row[labels[0]]["input"][:50]
        preds_str = " | ".join(f"{label}={predictions[label]}" for label in labels)
        print(f"  [{marker}] expected={expected:<22} {preds_str}")
        print(f"              input: {input_text!r}")

    print("-" * 100)
    print(f"Summary: {disagreements} cases where models disagreed, {both_missed} where both missed")


def print_error_breakdown(summaries: list[dict]) -> None:
    for s in summaries:
        if s.get("skipped") or not s.get("results"):
            continue
        errors = [r for r in s["results"] if r["error"]]
        if not errors:
            continue
        print()
        print(f"{s['label']} errors ({len(errors)}):")
        err_counter = Counter(e["error"][:80] for e in errors)
        for err, count in err_counter.most_common(5):
            print(f"  x{count}: {err}")


async def main(limit: int | None = None) -> int:
    if not FIXTURE_PATH.exists():
        logger.error(f"Fixture not found: {FIXTURE_PATH}")
        return 1

    with open(FIXTURE_PATH) as f:
        test_cases: list[dict] = json.load(f)

    if limit:
        test_cases = test_cases[:limit]

    logger.info(f"Loaded {len(test_cases)} test cases from {FIXTURE_PATH.name}")

    summaries = []
    for label, provider, model in MODELS_TO_COMPARE:
        summary = await validate_model(label, provider, model, test_cases)
        summaries.append(summary)

    print_summary(summaries)
    print_diffs(summaries)
    print_error_breakdown(summaries)

    # Exit code: fail if any non-skipped model has < 80% accuracy
    valid = [s for s in summaries if not s.get("skipped")]
    if not valid:
        logger.warning("No models ran — all skipped due to missing API keys")
        return 2
    # Quality accuracy = correctness of responses that actually came back.
    # API errors are infrastructure issues (rate limits, outages), not model quality.
    if any(s["quality_accuracy"] < 0.80 for s in valid):
        logger.warning("At least one model scored below 80% quality accuracy — review diffs above")
        return 1
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Validate Mistral vs OpenAI on intent classification")
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Max test cases to run (default: all)",
    )
    args = parser.parse_args()
    sys.exit(asyncio.run(main(limit=args.limit)))
