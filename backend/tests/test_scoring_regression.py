"""
Call #2 scoring regression harness: gpt-4o vs gpt-4o-mini winner agreement.

Runs 10 fixed outfit candidate sets through score_outfits_batch() with both
models (3x each for LLM variance majority vote). Reports winner agreement
rate and score spread comparison.

Decision criteria (tiered):
  >= 90% winner agreement: Green light to ship mini
  85-90%: Full manual review of every disagreement. Ship only if mini's picks
          are defensible (different but not worse)
  < 85%: Do not ship. Mini loses too much subjective judgment quality.

Requires live OpenAI API. Skipped by default in pytest.
Run explicitly: pytest tests/test_scoring_regression.py -k test_scoring --run-live
Or standalone:  python3 tests/test_scoring_regression.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import asyncio
import os
import time
from collections import Counter

import pytest

from methods.generation import score_outfits_batch

live = pytest.mark.skipif(
    os.getenv("RUN_LIVE_TESTS", "").lower() not in ("1", "true"),
    reason="Live API test — set RUN_LIVE_TESTS=1 to run",
)


def _item(category, color, style, tone, pattern=None):
    """Helper to build a minimal item dict for TOON encoding."""
    semantic = {"style": style, "tone": tone}
    if pattern:
        semantic["pattern"] = pattern
    return {
        "item_id": f"test_{category}_{color}_{style}",
        "category": category,
        "color": color,
        "semantic_data": semantic,
    }


# ---------- 10 test case categories ----------
TEST_CASES = [
    {
        "name": "1_clear_winner",
        "occasion": "date night",
        "season": "Fall",
        "weather": "Cool",
        "candidates": [
            {
                "item_details": [
                    _item("top", "black", "elegant", "warm"),
                    _item("pants", "charcoal", "tailored", "cool"),
                    _item("shoes", "black", "dressy", "neutral"),
                ]
            },
            {
                "item_details": [
                    _item("top", "neon green", "sporty", "bright"),
                    _item("pants", "cargo khaki", "utilitarian", "neutral"),
                    _item("shoes", "white", "athletic", "bright"),
                ]
            },
            {
                "item_details": [
                    _item("top", "brown", "casual", "warm"),
                    _item("pants", "blue denim", "casual", "cool"),
                    _item("shoes", "brown", "casual", "warm"),
                ]
            },
        ],
    },
    {
        "name": "2_close_competition",
        "occasion": "brunch",
        "season": "Spring",
        "weather": "Mild",
        "candidates": [
            {
                "item_details": [
                    _item("top", "white", "minimal", "neutral"),
                    _item("pants", "light blue", "relaxed", "cool"),
                    _item("shoes", "white", "clean", "neutral"),
                ]
            },
            {
                "item_details": [
                    _item("top", "cream", "minimal", "warm"),
                    _item("pants", "beige", "relaxed", "warm"),
                    _item("shoes", "tan", "casual", "warm"),
                ]
            },
            {
                "item_details": [
                    _item("top", "light pink", "soft", "warm"),
                    _item("pants", "white", "clean", "neutral"),
                    _item("shoes", "nude", "minimal", "neutral"),
                ]
            },
        ],
    },
    {
        "name": "3_formality_mismatch",
        "occasion": "job interview",
        "season": "Winter",
        "weather": "Cold",
        "candidates": [
            {
                "item_details": [
                    _item("top", "navy", "professional", "cool"),
                    _item("pants", "charcoal", "tailored", "neutral"),
                    _item("shoes", "black", "oxford", "neutral"),
                ]
            },
            {
                "item_details": [
                    _item("top", "graphic tee", "streetwear", "bright"),
                    _item("pants", "ripped jeans", "distressed", "cool"),
                    _item("shoes", "high top sneakers", "street", "bright"),
                ]
            },
            {
                "item_details": [
                    _item("top", "light blue", "business casual", "cool"),
                    _item("pants", "navy", "chino", "cool"),
                    _item("shoes", "brown", "loafer", "warm"),
                ]
            },
        ],
    },
    {
        "name": "4_color_clash",
        "occasion": "casual outing",
        "season": "Summer",
        "weather": "Hot",
        "candidates": [
            {
                "item_details": [
                    _item("top", "navy", "casual", "cool"),
                    _item("pants", "white", "casual", "neutral"),
                    _item("shoes", "brown", "sandal", "warm"),
                ]
            },
            {
                "item_details": [
                    _item("top", "red", "bold", "warm", "plaid"),
                    _item("pants", "orange", "casual", "warm"),
                    _item("shoes", "purple", "casual", "cool"),
                ]
            },
            {
                "item_details": [
                    _item("top", "olive", "casual", "neutral"),
                    _item("pants", "khaki", "relaxed", "warm"),
                    _item("shoes", "white", "sneaker", "neutral"),
                ]
            },
        ],
    },
    {
        "name": "5_mixed_quality",
        "occasion": "dinner party",
        "season": "Fall",
        "weather": "Cool",
        "candidates": [
            {
                "item_details": [
                    _item("top", "burgundy", "elegant", "warm"),
                    _item("pants", "neon yellow", "sporty", "bright"),
                    _item("shoes", "black", "dressy", "neutral"),
                ]
            },
            {
                "item_details": [
                    _item("top", "beige", "neutral", "warm"),
                    _item("pants", "black", "tailored", "neutral"),
                    _item("shoes", "brown", "loafer", "warm"),
                ]
            },
            {
                "item_details": [
                    _item("top", "emerald", "statement", "cool"),
                    _item("pants", "black", "slim", "neutral"),
                    _item("shoes", "gold", "heel", "warm"),
                ]
            },
        ],
    },
    {
        "name": "6_casual_streetwear",
        "occasion": "hanging out with friends",
        "season": "Summer",
        "weather": "Warm",
        "candidates": [
            {
                "item_details": [
                    _item("top", "white", "oversized", "neutral"),
                    _item("pants", "black", "cargo", "neutral"),
                    _item("shoes", "white", "chunky sneaker", "neutral"),
                ]
            },
            {
                "item_details": [
                    _item("top", "tie-dye", "streetwear", "bright", "tie-dye"),
                    _item("pants", "blue denim", "baggy", "cool"),
                    _item("shoes", "black", "platform", "neutral"),
                ]
            },
            {
                "item_details": [
                    _item("top", "sage green", "relaxed", "neutral"),
                    _item("pants", "cream", "wide leg", "warm"),
                    _item("shoes", "off-white", "retro runner", "neutral"),
                ]
            },
        ],
    },
    {
        "name": "7_formal_professional",
        "occasion": "business meeting",
        "season": "Winter",
        "weather": "Cold",
        "candidates": [
            {
                "item_details": [
                    _item("top", "white", "crisp dress shirt", "neutral"),
                    _item("pants", "charcoal", "wool trouser", "neutral"),
                    _item("shoes", "black", "cap-toe oxford", "neutral"),
                ]
            },
            {
                "item_details": [
                    _item("top", "light blue", "dress shirt", "cool"),
                    _item("pants", "navy", "suit trouser", "cool"),
                    _item("shoes", "burgundy", "brogue", "warm"),
                ]
            },
            {
                "item_details": [
                    _item("top", "pink", "dress shirt", "warm"),
                    _item("pants", "tan", "chino", "warm"),
                    _item("shoes", "brown", "monk strap", "warm"),
                ]
            },
        ],
    },
    {
        "name": "8_weather_specific",
        "occasion": "winter walk",
        "season": "Winter",
        "weather": "Cold",
        "candidates": [
            {
                "item_details": [
                    _item("top", "cream", "cable knit", "warm"),
                    _item("pants", "dark wash denim", "insulated", "cool"),
                    _item("shoes", "brown", "leather boot", "warm"),
                ]
            },
            {
                "item_details": [
                    _item("top", "linen white", "lightweight", "neutral"),
                    _item("pants", "light khaki", "shorts", "warm"),
                    _item("shoes", "white", "sandal", "neutral"),
                ]
            },
            {
                "item_details": [
                    _item("top", "forest green", "fleece", "neutral"),
                    _item("pants", "black", "thermal", "neutral"),
                    _item("shoes", "black", "waterproof boot", "neutral"),
                ]
            },
        ],
    },
    {
        "name": "9_bold_experimental",
        "occasion": "art gallery opening",
        "season": "Spring",
        "weather": "Mild",
        "candidates": [
            {
                "item_details": [
                    _item("top", "electric blue", "structured", "cool"),
                    _item("pants", "black", "leather", "neutral"),
                    _item("shoes", "silver", "metallic", "cool"),
                ]
            },
            {
                "item_details": [
                    _item("top", "mustard", "vintage", "warm", "paisley"),
                    _item("pants", "maroon", "velvet", "warm"),
                    _item("shoes", "gold", "pointed", "warm"),
                ]
            },
            {
                "item_details": [
                    _item("top", "gray", "basic", "neutral"),
                    _item("pants", "navy", "plain", "cool"),
                    _item("shoes", "black", "loafer", "neutral"),
                ]
            },
        ],
    },
    {
        "name": "10_minimal_neutral",
        "occasion": "coffee run",
        "season": "Fall",
        "weather": "Cool",
        "candidates": [
            {
                "item_details": [
                    _item("top", "black", "minimal", "neutral"),
                    _item("pants", "gray", "tapered", "neutral"),
                    _item("shoes", "white", "clean sneaker", "neutral"),
                ]
            },
            {
                "item_details": [
                    _item("top", "charcoal", "fitted", "neutral"),
                    _item("pants", "black", "straight", "neutral"),
                    _item("shoes", "black", "minimalist", "neutral"),
                ]
            },
            {
                "item_details": [
                    _item("top", "navy", "crew neck", "cool"),
                    _item("pants", "olive", "slim", "neutral"),
                    _item("shoes", "brown", "desert boot", "warm"),
                ]
            },
        ],
    },
]


async def run_harness():
    results = []
    total_gpt4o_time = 0
    total_mini_time = 0

    for tc in TEST_CASES:
        print(f"\n  Testing: {tc['name']}...")
        gpt4o_results = []
        mini_results = []

        for run in range(3):  # 3 runs per model for majority vote (odd number)
            t0 = time.time()
            r = await score_outfits_batch(
                tc["candidates"],
                tc["occasion"],
                tc["season"],
                tc["weather"],
                model="gpt-4o",
            )
            t1 = time.time()
            total_gpt4o_time += t1 - t0
            gpt4o_results.append(r)

            t0 = time.time()
            r = await score_outfits_batch(
                tc["candidates"],
                tc["occasion"],
                tc["season"],
                tc["weather"],
                model="gpt-4o-mini",
            )
            t1 = time.time()
            total_mini_time += t1 - t0
            mini_results.append(r)

        # Extract winners and spreads
        gpt4o_winners = []
        gpt4o_spreads = []
        mini_winners = []
        mini_spreads = []

        for r in gpt4o_results:
            scores = [o.get("openai_score", 5.0) for o in r]
            gpt4o_winners.append(scores.index(max(scores)))
            gpt4o_spreads.append(max(scores) - min(scores))

        for r in mini_results:
            scores = [o.get("openai_score", 5.0) for o in r]
            mini_winners.append(scores.index(max(scores)))
            mini_spreads.append(max(scores) - min(scores))

        gpt4o_consensus = Counter(gpt4o_winners).most_common(1)[0][0]
        mini_consensus = Counter(mini_winners).most_common(1)[0][0]

        agreed = gpt4o_consensus == mini_consensus
        avg_gpt4o_spread = sum(gpt4o_spreads) / len(gpt4o_spreads)
        avg_mini_spread = sum(mini_spreads) / len(mini_spreads)

        results.append(
            {
                "name": tc["name"],
                "agreed": agreed,
                "gpt4o_consensus": gpt4o_consensus + 1,
                "mini_consensus": mini_consensus + 1,
                "gpt4o_spread": avg_gpt4o_spread,
                "mini_spread": avg_mini_spread,
                "gpt4o_scores": [[o.get("openai_score", 5.0) for o in r] for r in gpt4o_results],
                "mini_scores": [[o.get("openai_score", 5.0) for o in r] for r in mini_results],
            }
        )

        status = "AGREE" if agreed else "DISAGREE"
        print(
            f"    [{status}] gpt4o=#{gpt4o_consensus + 1} mini=#{mini_consensus + 1} "
            f"gpt4o_spread={avg_gpt4o_spread:.1f} mini_spread={avg_mini_spread:.1f}"
        )

    # Summary
    agreed_count = sum(1 for r in results if r["agreed"])
    total = len(results)
    pct = agreed_count / total * 100

    avg_gpt4o_spread = sum(r["gpt4o_spread"] for r in results) / len(results)
    avg_mini_spread = sum(r["mini_spread"] for r in results) / len(results)

    print(f"\n{'=' * 60}")
    print("RESULTS")
    print(f"{'=' * 60}")
    print(f"Winner agreement: {agreed_count}/{total} ({pct:.0f}%)")
    print(f"Avg score spread - gpt-4o: {avg_gpt4o_spread:.1f}, mini: {avg_mini_spread:.1f}")
    print(f"Total API time - gpt-4o: {total_gpt4o_time:.1f}s, mini: {total_mini_time:.1f}s")

    if avg_mini_spread < 2.0 and avg_gpt4o_spread > 4.0:
        print("\nWARNING: Mini's score spread is compressed (<2) while gpt-4o's is wide (>4).")
        print("  Mini may be a worse discriminator even if winner agreement is high.")

    print("\nDecision:")
    if pct >= 90:
        print(f"  GREEN LIGHT ({pct:.0f}% >= 90%) -- safe to ship mini for Call #2")
    elif pct >= 85:
        print(f"  REVIEW NEEDED ({pct:.0f}% in 85-90%) -- manually check disagreements:")
        for r in results:
            if not r["agreed"]:
                print(f"    {r['name']}: gpt4o=#{r['gpt4o_consensus']} mini=#{r['mini_consensus']}")
                print(f"      gpt4o scores: {r['gpt4o_scores']}")
                print(f"      mini scores:  {r['mini_scores']}")
    else:
        print(f"  NO-GO ({pct:.0f}% < 85%) -- do NOT ship mini. Quality loss too high.")

    # Detailed disagreements
    disagreements = [r for r in results if not r["agreed"]]
    if disagreements:
        print("\nDisagreement details:")
        for r in disagreements:
            print(f"  {r['name']}: gpt4o winner=#{r['gpt4o_consensus']} mini winner=#{r['mini_consensus']}")
            print(f"    gpt4o scores: {r['gpt4o_scores']}")
            print(f"    mini scores:  {r['mini_scores']}")

    return results


@live
async def test_scoring_regression_winner_agreement():
    """gpt-4o vs gpt-4o-mini must agree on >= 85% of winners."""
    results = await run_harness()
    agreed_count = sum(1 for r in results if r["agreed"])
    total = len(results)
    pct = agreed_count / total * 100
    assert pct >= 85, f"Winner agreement {pct:.0f}% < 85% threshold — mini loses too much subjective judgment quality."


if __name__ == "__main__":
    print("Call #2 Scoring Regression: gpt-4o vs gpt-4o-mini")
    print("=" * 60)
    asyncio.run(run_harness())
