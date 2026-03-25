#!/usr/bin/env python3
"""
Eura Generation Quality Test Runner.

Runs 20 test prompts through the real generation pipeline against the mock
closet in Railway. Captures structured output for comparison across waves.

Usage:
    python tests/quality/run_quality_tests.py --mode baseline --output results/baseline.json
    python tests/quality/run_quality_tests.py --mode enhanced --output results/wave2.json
    python tests/quality/run_quality_tests.py --mode baseline --ids GEN-05,GEN-07  # subset

Modes:
    baseline: No taste context injected. Tests current pipeline behavior.
    enhanced: Full taste context injected via mock profile. Tests Wave 2+.
"""
import sys
import os
import asyncio
import json
import time
import argparse
import logging
from pathlib import Path
from datetime import datetime, timezone

# Add backend to path
backend_path = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_path))

from tests.quality.config import (
    TEST_USER_ID, TEST_USER_PROFILE, DETERMINISTIC_ENV, TEST_TASTE_CONTEXT,
)
from tests.quality.test_prompts import PROMPTS
from tests.quality.rubric import score_generation

logger = logging.getLogger("quality_test")


def _apply_env_overrides(overrides: dict):
    """Set environment variables for deterministic runs."""
    for k, v in overrides.items():
        os.environ[k] = v


def _build_user_profile(mode: str) -> dict:
    """Build user_profile dict based on test mode.

    Both modes load dislikes_constraints from the DB (mirrors controller
    behavior after 1A). 'enhanced' mode additionally injects full taste
    context for Wave 2+ testing.
    """
    # Load dislikes from DB (same as controller does post-1A)
    from services.storage.closet_db import ClosetDatabase
    db = ClosetDatabase()
    style_data = db.get_user_style_preferences(TEST_USER_ID)
    dislikes = (style_data.get('dislikes_constraints') or {}) if style_data else {}

    if mode == "enhanced":
        profile = dict(TEST_USER_PROFILE)
        # Overlay DB dislikes (DB is source of truth)
        profile['dislikes_constraints'] = dislikes
        return profile
    else:
        # Baseline: minimal profile with dislikes from DB
        return {
            "user_id": TEST_USER_ID,
            "style_preferences": {},
            "color_preferences": {},
            "dislikes_constraints": dislikes,
        }


def _build_context(prompt_config: dict) -> dict:
    """Build context dict for create_outfit()."""
    ctx = {"user_id": TEST_USER_ID}
    if prompt_config.get("weather"):
        ctx["weather"] = prompt_config["weather"]
    if prompt_config.get("season"):
        ctx["season"] = prompt_config["season"]
    return ctx


def _extract_item_detail(item: dict) -> dict:
    """Extract relevant fields from an outfit item for the result."""
    sd = item.get("semantic_data") or {}
    return {
        "item_id": str(item.get("item_id", ""))[:8],
        "role": item.get("role", "suggested"),
        "category": item.get("category", "unknown"),
        "color": sd.get("color") or item.get("color", ""),
        "base_type": sd.get("base_type") or item.get("item_type", ""),
        "formality": sd.get("formality"),
        "vibes": sd.get("vibes", []),
        "fit": sd.get("fit", ""),
        "style": sd.get("style", ""),
        "tone": sd.get("tone", ""),
        "layer_position": item.get("layer_position", ""),
    }


async def run_single_test(prompt_config: dict, user_profile: dict, mode: str) -> dict:
    """Run a single generation test and capture structured output."""
    from methods.generation import create_outfit

    test_id = prompt_config["id"]
    prompt = prompt_config["prompt"]

    # Build anchor if specified — use seed_items for item-based anchoring
    # (anchor dict requires {"type": "item", "item_id": full_uuid} and is
    # primarily used by the controller; seed_items is simpler for test calls)
    seed_items = None
    if prompt_config.get("anchor_item"):
        seed_items = [prompt_config["anchor_item"]]

    logger.info(f"[{test_id}] Running: \"{prompt}\" (mode={mode})")
    start = time.monotonic()

    try:
        result = await create_outfit(
            user_id=TEST_USER_ID,
            user_prompt=prompt,
            user_profile=user_profile,
            seed_items=seed_items,
        )
    except Exception as e:
        logger.error(f"[{test_id}] EXCEPTION: {e}")
        return {
            "test_id": test_id,
            "prompt": prompt,
            "mode": mode,
            "error": str(e),
            "generation_time_ms": round((time.monotonic() - start) * 1000),
        }

    elapsed = round((time.monotonic() - start) * 1000)

    # Check for generation errors
    if result.get("error"):
        logger.warning(f"[{test_id}] Generation error: {result['error']}")
        return {
            "test_id": test_id,
            "prompt": prompt,
            "mode": mode,
            "error": result["error"],
            "generation_time_ms": elapsed,
        }

    # Extract structured data
    items = result.get("items", [])
    targets = result.get("targets", {})
    target_scores = result.get("target_scores", {})

    outfit_data = {
        "items": [_extract_item_detail(item) for item in items],
        "score": result.get("final_score") or target_scores.get("composite_score", 0),
        "match_quality": result.get("match_quality", "unknown"),
        "reasoning": result.get("reasoning", ""),
        "strengths": result.get("strengths", []),
        "auto_anchor": result.get("auto_anchor", False),
        "anchor_used": result.get("anchor_used"),
        "item_count": len(items),
    }

    scoring_data = {
        "target_composite": target_scores.get("composite_score", 0),
        "llm_score": result.get("openai_score"),
        "final_blended": result.get("final_score", 0),
        "sub_scores": {
            "formality": target_scores.get("avg_formality", 0),
            "vibe": target_scores.get("avg_vibe", 0),
            "palette": target_scores.get("avg_palette", 0),
            "weather": target_scores.get("avg_weather", 0),
            "profile": target_scores.get("avg_profile", 0),
            "coherence": target_scores.get("coherence_score", 0),
        },
        "candidates_scored": result.get("_candidates_scored"),
        "floor_swap": result.get("_floor_swap", False),
        "outfit_track": result.get("_outfit_track", "separates"),
    }

    # Build evaluation data
    item_colors = [(item.get("semantic_data") or {}).get("color", "") for item in items]
    neutral_set = {'black', 'white', 'grey', 'gray', 'cream', 'beige', 'tan', 'navy',
                   'dark blue', 'light grey'}
    non_neutral = {c.lower() for c in item_colors if c and c.lower() not in neutral_set}

    formalities = []
    for item in items:
        f = (item.get("semantic_data") or {}).get("formality")
        if f is not None:
            try:
                formalities.append(int(f))
            except (ValueError, TypeError):
                pass

    eval_data = {
        "all_colors": [c for c in item_colors if c],
        "unique_non_neutral_colors": len(non_neutral),
        "formality_spread": (max(formalities) - min(formalities)) if len(formalities) >= 2 else 0,
        "item_count": len(items),
    }

    output = {
        "test_id": test_id,
        "prompt": prompt,
        "category": prompt_config.get("category", ""),
        "mode": mode,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "generation_time_ms": elapsed,
        "targets": {
            "occasion": targets.get("occasion", ""),
            "target_formality": targets.get("target_formality"),
            "target_vibes": targets.get("target_vibes", []),
            "target_palette": targets.get("target_palette", []),
            "weather": targets.get("weather", ""),
            "risk_tolerance": targets.get("risk_tolerance"),
            "explicit_color_requested": targets.get("explicit_color_requested", False),
        },
        "outfit": outfit_data,
        "scoring": scoring_data,
        "evaluation": eval_data,
    }

    # Auto-score against rubric
    rubric_result = score_generation(
        {"outfit": {"items": items, "score": outfit_data["score"]},
         "targets": targets, "scoring": scoring_data},
        prompt_config,
    )
    output["rubric"] = rubric_result

    status = "PASS" if rubric_result["pass_rate"] >= 0.8 else "WARN" if rubric_result["pass_rate"] >= 0.6 else "FAIL"
    logger.info(
        f"[{test_id}] {status} — score={outfit_data['score']:.2f} "
        f"pass_rate={rubric_result['pass_rate']:.0%} "
        f"({rubric_result['passed_checks']}/{rubric_result['total_checks']}) "
        f"time={elapsed}ms"
    )
    if rubric_result.get("_trap_violations"):
        logger.warning(f"[{test_id}] TRAP VIOLATION: {rubric_result['_trap_violations']}")

    return output


async def run_all_tests(mode: str, test_ids: list = None) -> dict:
    """Run all (or selected) test prompts and aggregate results."""
    user_profile = _build_user_profile(mode)

    prompts = PROMPTS
    if test_ids:
        prompts = [p for p in PROMPTS if p["id"] in test_ids]
        if not prompts:
            logger.error(f"No prompts matched IDs: {test_ids}")
            return {}

    logger.info(f"Running {len(prompts)} tests in '{mode}' mode for user {TEST_USER_ID[:8]}")

    results = []
    for prompt_config in prompts:
        result = await run_single_test(prompt_config, user_profile, mode)
        results.append(result)

    # Aggregate stats
    successful = [r for r in results if "error" not in r]
    errors = [r for r in results if "error" in r]

    scores = [r["outfit"]["score"] for r in successful if r.get("outfit")]
    pass_rates = [r["rubric"]["pass_rate"] for r in successful if r.get("rubric")]
    times = [r["generation_time_ms"] for r in results]

    trap_violations = sum(
        1 for r in successful
        if r.get("rubric", {}).get("_trap_violations")
    )
    missing_shoes = sum(
        1 for r in successful
        if not r.get("rubric", {}).get("has_shoes", True)
    )
    missing_accessories = sum(
        1 for r in successful
        if not r.get("rubric", {}).get("has_accessory", True)
    )

    # Per-category breakdown
    categories = {}
    for r in successful:
        cat = r.get("category", "unknown")
        if cat not in categories:
            categories[cat] = {"count": 0, "scores": [], "pass_rates": []}
        categories[cat]["count"] += 1
        if r.get("outfit"):
            categories[cat]["scores"].append(r["outfit"]["score"])
        if r.get("rubric"):
            categories[cat]["pass_rates"].append(r["rubric"]["pass_rate"])

    # Item frequency
    item_freq = {}
    for r in successful:
        for item in r.get("outfit", {}).get("items", []):
            iid = item.get("item_id", "")[:8]
            key = f"{item.get('base_type', '')} ({item.get('color', '')})"
            item_freq[key] = item_freq.get(key, 0) + 1

    summary = {
        "mode": mode,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "user_id": TEST_USER_ID[:8],
        "tests_run": len(results),
        "tests_successful": len(successful),
        "tests_errored": len(errors),
        "avg_score": round(sum(scores) / len(scores), 3) if scores else 0,
        "avg_pass_rate": round(sum(pass_rates) / len(pass_rates), 3) if pass_rates else 0,
        "avg_time_ms": round(sum(times) / len(times)) if times else 0,
        "trap_violations": trap_violations,
        "missing_shoes": missing_shoes,
        "missing_accessories": missing_accessories,
        "categories": {
            cat: {
                "count": data["count"],
                "avg_score": round(sum(data["scores"]) / len(data["scores"]), 3) if data["scores"] else 0,
                "avg_pass_rate": round(sum(data["pass_rates"]) / len(data["pass_rates"]), 3) if data["pass_rates"] else 0,
            }
            for cat, data in categories.items()
        },
        "top_items": sorted(item_freq.items(), key=lambda x: x[1], reverse=True)[:10],
    }

    return {
        "summary": summary,
        "results": results,
    }


def print_summary(data: dict):
    """Print human-readable summary to console."""
    s = data.get("summary", {})
    print(f"\n{'=' * 60}")
    print(f"EURA GENERATION QUALITY REPORT")
    print(f"{'=' * 60}")
    print(f"Mode: {s.get('mode')} | Date: {s.get('timestamp', '')[:10]} | User: {s.get('user_id')}")
    print()
    print(f"OVERALL:")
    print(f"  Tests run:           {s.get('tests_run')}")
    print(f"  Successful:          {s.get('tests_successful')}")
    print(f"  Errors:              {s.get('tests_errored')}")
    print(f"  Avg score:           {s.get('avg_score', 0):.3f}")
    print(f"  Avg pass rate:       {s.get('avg_pass_rate', 0):.0%}")
    print(f"  Avg generation time: {s.get('avg_time_ms', 0)}ms")
    print(f"  Trap violations:     {s.get('trap_violations')}/{s.get('tests_run')}")
    print(f"  Missing shoes:       {s.get('missing_shoes')}/{s.get('tests_run')}")
    print(f"  Missing accessories: {s.get('missing_accessories')}/{s.get('tests_run')}")
    print()

    print(f"BY CATEGORY:")
    for cat, data in s.get("categories", {}).items():
        print(f"  {cat:20s} ({data['count']}): avg_score={data['avg_score']:.3f}  pass_rate={data['avg_pass_rate']:.0%}")
    print()

    print(f"TOP ITEMS (by frequency):")
    for item_name, count in s.get("top_items", []):
        print(f"  {item_name:35s} — {count}/{s.get('tests_successful')} outfits")
    print()

    # Notable results
    results = data.get("results", [])
    successful = [r for r in results if r.get("rubric")]
    if successful:
        best = max(successful, key=lambda r: r["rubric"]["pass_rate"])
        worst = min(successful, key=lambda r: r["rubric"]["pass_rate"])
        print(f"BEST:  {best['test_id']} \"{best['prompt'][:40]}\" — "
              f"score={best['outfit']['score']:.2f} pass_rate={best['rubric']['pass_rate']:.0%}")
        print(f"WORST: {worst['test_id']} \"{worst['prompt'][:40]}\" — "
              f"score={worst['outfit']['score']:.2f} pass_rate={worst['rubric']['pass_rate']:.0%}")

    # Failures detail
    failures = [r for r in successful if r["rubric"]["pass_rate"] < 0.7]
    if failures:
        print(f"\nFAILURES ({len(failures)}):")
        for r in failures:
            issues = []
            rb = r["rubric"]
            if rb.get("_trap_violations"):
                issues.append(f"trap: {rb['_trap_violations']}")
            if not rb.get("formality_in_range"):
                issues.append("formality miss")
            if not rb.get("has_shoes"):
                issues.append("no shoes")
            if not rb.get("has_accessory"):
                issues.append("no accessories")
            if not rb.get("weather_appropriate"):
                issues.append(f"weather: {rb.get('_weather_violations', [])}")
            if not rb.get("color_coherent"):
                issues.append("color chaos")
            print(f"  {r['test_id']}: {', '.join(issues)}")

    print(f"\n{'=' * 60}")


def main():
    parser = argparse.ArgumentParser(description="Eura Generation Quality Test Runner")
    parser.add_argument("--mode", choices=["baseline", "enhanced"], default="baseline",
                        help="Test mode: baseline (no taste) or enhanced (with taste)")
    parser.add_argument("--output", "-o", type=str, default=None,
                        help="Output JSON file path (default: auto-named in results/)")
    parser.add_argument("--ids", type=str, default=None,
                        help="Comma-separated test IDs to run (e.g., GEN-01,GEN-05)")
    parser.add_argument("--quiet", "-q", action="store_true",
                        help="Suppress per-test logging")
    args = parser.parse_args()

    # Set up logging
    log_level = logging.WARNING if args.quiet else logging.INFO
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    # Apply deterministic env overrides
    _apply_env_overrides(DETERMINISTIC_ENV)

    # Parse test IDs
    test_ids = None
    if args.ids:
        test_ids = [tid.strip() for tid in args.ids.split(",")]

    # Run
    data = asyncio.run(run_all_tests(args.mode, test_ids))

    if not data:
        print("No results generated.")
        sys.exit(1)

    # Output
    output_path = args.output
    if not output_path:
        results_dir = Path(__file__).parent / "results"
        results_dir.mkdir(exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d_%H-%M")
        output_path = str(results_dir / f"{args.mode}_{ts}.json")

    # Ensure output directory exists
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w") as f:
        json.dump(data, f, indent=2, default=str)

    print(f"\nResults saved to: {output_path}")
    print_summary(data)


if __name__ == "__main__":
    main()
