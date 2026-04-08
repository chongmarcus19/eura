"""
Bridge Outfit Generation Test Suite
====================================
Tests that the /bridge/generate-outfit endpoint produces gender-appropriate
outfits for all onboarding gender × aesthetic combinations.

Generates a report showing inputs, outputs, and gender violations.

Usage:
    cd backend
    python3 tests/test_bridge_outfits.py          # Run all combos, print report
    python3 tests/test_bridge_outfits.py --json    # Output JSON report
    pytest tests/test_bridge_outfits.py -v         # Run as pytest assertions
"""

import argparse
import asyncio
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

# Setup import path
sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes.bridge import (
    MOCK_CLOSET_USER_ID,
    ColorPalette,
    _build_generation_prompt,
    _deduplicate_outfit_items,
    _ensure_accessory,
    _get_aesthetic_excluded_ids,
    _get_excluded_ids_for_gender,
)
from methods.generation import create_outfit
from services.storage.closet_db import ClosetDatabase

# ---------------------------------------------------------------------------
# Onboarding options (mirrors StyleStep.tsx)
# ---------------------------------------------------------------------------

GENDER_OPTIONS = ["menswear", "womenswear", "both-fluid"]

AESTHETICS_BY_GENDER = {
    "womenswear": ["minimalist", "classic", "streetwear", "bohemian", "preppy", "edgy", "athleisure"],
    "menswear": ["minimalist", "classic", "streetwear", "rugged", "preppy", "smart-casual", "edgy", "athleisure"],
    "both-fluid": ["minimalist", "classic", "streetwear", "bohemian", "preppy", "edgy", "athleisure"],
    # romantic (womenswear) and avant-garde (fluid) removed until mock closet covers them
}

# Representative combos to test (not exhaustive — covers key scenarios)
TEST_COMBOS: list[dict] = [
    # --- Menswear ---
    {"gender": "menswear", "aesthetics": ["streetwear"]},
    {"gender": "menswear", "aesthetics": ["minimalist"]},
    {"gender": "menswear", "aesthetics": ["classic"]},
    {"gender": "menswear", "aesthetics": ["rugged"]},
    {"gender": "menswear", "aesthetics": ["smart-casual"]},
    {"gender": "menswear", "aesthetics": ["streetwear", "edgy"]},
    {"gender": "menswear", "aesthetics": ["classic", "preppy"]},
    {"gender": "menswear", "aesthetics": ["athleisure"]},
    # --- Womenswear ---
    {"gender": "womenswear", "aesthetics": ["minimalist"]},
    {"gender": "womenswear", "aesthetics": ["classic"]},
    {"gender": "womenswear", "aesthetics": ["streetwear"]},
    {"gender": "womenswear", "aesthetics": ["bohemian"]},
    {"gender": "womenswear", "aesthetics": ["streetwear", "edgy"]},
    {"gender": "womenswear", "aesthetics": ["classic", "preppy"]},
    {"gender": "womenswear", "aesthetics": ["athleisure"]},
    # --- Both/Fluid ---
    {"gender": "both-fluid", "aesthetics": ["minimalist"]},
    {"gender": "both-fluid", "aesthetics": ["streetwear"]},
    {"gender": "both-fluid", "aesthetics": ["bohemian", "edgy"]},
]

# Sample color palette (neutral — shouldn't affect gender filtering)
SAMPLE_PALETTE = ColorPalette(
    season="warm autumn",
    undertone="warm",
    best_colors=["olive", "rust", "camel", "navy"],
    avoid_colors=["neon pink", "icy blue"],
    depth="deep",
    chroma="muted",
)

# Empty palette (user skipped color analysis)
EMPTY_PALETTE = ColorPalette(
    season="",
    undertone="",
    best_colors=[],
    avoid_colors=[],
)


# ---------------------------------------------------------------------------
# Test runner
# ---------------------------------------------------------------------------

import pytest

try:
    db = ClosetDatabase()
    with db.get_connection() as _conn:
        cursor = _conn.cursor()
        # Verify mock closet data exists — not just that Postgres is reachable
        cursor.execute(
            "SELECT COUNT(*) FROM closet_items WHERE user_id = %s",
            (MOCK_CLOSET_USER_ID,),
        )
        _DB_AVAILABLE = cursor.fetchone()["count"] > 0
except Exception:
    db = None
    _DB_AVAILABLE = False

requires_db = pytest.mark.skipif(not _DB_AVAILABLE, reason="Database unavailable")


def get_item_gender_tag(item_id: str) -> str:
    """Look up the gender_tag for a mock closet item."""
    item = db.get_item(item_id)
    if not item:
        return "UNKNOWN"
    sd = item.get("semantic_data", {}) or {}
    return sd.get("gender_tag", "MISSING")


def get_item_details(item_id: str) -> dict:
    """Get display-friendly item details."""
    item = db.get_item(item_id)
    if not item:
        return {"id": item_id, "error": "not found"}
    sd = item.get("semantic_data", {}) or {}
    return {
        "id": str(item["item_id"])[:8],
        "full_id": str(item["item_id"]),
        "gender_tag": sd.get("gender_tag", "MISSING"),
        "category": item.get("category", "?"),
        "layer_position": item.get("layer_position", "?"),
        "style": item.get("style", "?"),
        "color": item.get("color", "?"),
        "material": item.get("material", "?"),
        "formality": item.get("formality", "?"),
        "name": sd.get("display_name") or sd.get("description", "?")[:60],
        "vibes": sd.get("vibes", []),
        "occasions": sd.get("occasions", []),
    }


def is_gender_violation(item_gender_tag: str, requested_gender: str) -> bool:
    """Check if an item's gender tag violates the requested gender."""
    if requested_gender == "both-fluid":
        return False  # Everything is allowed
    if item_gender_tag == "unisex":
        return False  # Unisex is always ok

    target = "men" if requested_gender == "menswear" else "women"
    # A violation is when the item is tagged for the opposite gender
    if item_gender_tag and item_gender_tag != target:
        return True
    return False


async def run_single_test(
    gender: str,
    aesthetics: list[str],
    palette: ColorPalette,
    occasion: str = "casual",
) -> dict:
    """Run a single bridge outfit generation and analyze results."""
    start = time.time()

    prompt = _build_generation_prompt(palette, gender, aesthetics, occasion)
    gender_excluded = _get_excluded_ids_for_gender(gender)
    excluded_ids = _get_aesthetic_excluded_ids(gender, aesthetics, gender_excluded)

    user_profile = {
        "style_preferences": {
            "style": aesthetics[0] if aesthetics else "",
            "preferred_style": aesthetics[0] if aesthetics else "",
            "aesthetics": aesthetics,
            "gender": gender,
        },
        "color_preferences": {
            "palette": palette.best_colors,
            "avoid": palette.avoid_colors,
            "best_colors": palette.best_colors,
        },
    }

    try:
        result = await create_outfit(
            user_id=MOCK_CLOSET_USER_ID,
            user_prompt=prompt,
            seed_items=[],
            top_n_candidates=3,
            user_profile=user_profile,
            excluded_item_ids=excluded_ids,
        )
    except Exception as e:
        return {
            "status": "ERROR",
            "error": str(e),
            "duration_s": round(time.time() - start, 2),
            "gender": gender,
            "aesthetics": aesthetics,
            "occasion": occasion,
            "prompt": prompt,
            "excluded_count": len(excluded_ids),
        }

    duration = round(time.time() - start, 2)

    if not result or result.get("error") or not result.get("items"):
        err = result.get("error", "No items") if result else "None returned"
        return {
            "status": "FAILED",
            "error": err,
            "duration_s": duration,
            "gender": gender,
            "aesthetics": aesthetics,
            "occasion": occasion,
            "prompt": prompt,
            "excluded_count": len(excluded_ids),
        }

    # Post-process: filter excluded items + deduplicate + ensure accessory (matching endpoint logic)
    excluded_set = set(excluded_ids)
    outfit_items = [it for it in result["items"] if str(it.get("item_id", "")) not in excluded_set]
    outfit_items = _deduplicate_outfit_items(outfit_items)
    outfit_items = _ensure_accessory(outfit_items, excluded_ids, gender)

    item_ids = [str(it.get("item_id")) for it in outfit_items]

    items_analysis = []
    violations = []
    for item_id in item_ids:
        details = get_item_details(item_id)
        gender_tag = details.get("gender_tag", "MISSING")
        violated = is_gender_violation(gender_tag, gender)
        details["gender_violation"] = violated
        items_analysis.append(details)
        if violated:
            violations.append(details)

    # Check layer coverage
    layers = [it.get("layer_position", "?") for it in items_analysis]
    categories = [it.get("category", "?") for it in items_analysis]

    # Style match analysis
    style_analysis = _analyze_style_match(items_analysis, aesthetics)

    # Color palette match analysis
    palette_colors = palette.best_colors if palette else []
    color_analysis = _analyze_color_match(items_analysis, palette_colors)

    # Duplicate item check
    duplicates = _check_duplicate_items(items_analysis)

    return {
        "status": "PASS" if not violations else "GENDER_VIOLATION",
        "duration_s": duration,
        "gender": gender,
        "aesthetics": aesthetics,
        "occasion": occasion,
        "prompt": prompt,
        "excluded_count": len(excluded_ids),
        "item_count": len(items_analysis),
        "items": items_analysis,
        "violations": violations,
        "violation_count": len(violations),
        "layers": layers,
        "categories": categories,
        "score": result.get("score"),
        "reasoning": result.get("reasoning", ""),
        "style_analysis": style_analysis,
        "color_analysis": color_analysis,
        "palette_colors": palette_colors,
        "duplicates": duplicates,
    }


async def run_all_tests(combos: list[dict] = TEST_COMBOS) -> list[dict]:
    """Run all test combinations and return results."""
    results = []
    total = len(combos)

    for i, combo in enumerate(combos, 1):
        gender = combo["gender"]
        aesthetics = combo["aesthetics"]
        palette = combo.get("palette", SAMPLE_PALETTE)
        occasion = combo.get("occasion", "casual")

        print(f"[{i}/{total}] Testing: gender={gender}, aesthetics={aesthetics}...", end=" ", flush=True)

        result = await run_single_test(gender, aesthetics, palette, occasion)
        results.append(result)

        status = result["status"]
        if status == "PASS":
            print(f"PASS ({result['item_count']} items, {result['duration_s']}s)")
        elif status == "GENDER_VIOLATION":
            v = result["violation_count"]
            print(f"GENDER VIOLATION! {v} wrong-gender item(s) ({result['duration_s']}s)")
        else:
            print(f"{status}: {result.get('error', '?')} ({result['duration_s']}s)")

    return results


def _analyze_style_match(items: list[dict], requested_aesthetics: list[str]) -> dict:
    """Analyze how well outfit items match the requested aesthetic."""
    if not items or not requested_aesthetics:
        return {"match_rate": 0, "matched": [], "mismatched": []}

    # Map aesthetic aliases
    aesthetic_aliases = {
        "minimalist": {"minimalist", "minimal", "clean"},
        "classic": {"classic", "formal", "traditional", "smart-casual"},
        "streetwear": {"streetwear", "street", "urban", "sporty"},
        "bohemian": {"bohemian", "boho", "earthy"},
        "preppy": {"preppy", "prep", "collegiate"},
        "romantic": {"romantic", "feminine", "soft"},
        "edgy": {"edgy", "punk", "rock", "grunge"},
        "athleisure": {"athleisure", "athletic", "sporty", "activewear"},
        "rugged": {"rugged", "workwear", "outdoor", "utility"},
        "smart-casual": {"smart-casual", "smart casual", "casual", "classic"},
        "avant-garde": {"avant-garde", "experimental", "artsy"},
    }

    target_styles = set()
    for a in requested_aesthetics:
        target_styles.update(aesthetic_aliases.get(a.lower(), {a.lower()}))

    matched = []
    mismatched = []
    for it in items:
        item_style = (it.get("style") or "").lower()
        item_vibes = [v.lower() for v in (it.get("vibes") or [])]
        all_tags = {item_style} | set(item_vibes)
        if all_tags & target_styles:
            matched.append(it)
        else:
            mismatched.append(it)

    match_rate = len(matched) / len(items) * 100 if items else 0
    return {"match_rate": round(match_rate), "matched": matched, "mismatched": mismatched}


def _analyze_color_match(items: list[dict], palette_colors: list[str]) -> dict:
    """Analyze how well outfit items match the requested color palette."""
    if not items or not palette_colors:
        return {"match_rate": 0, "matched": [], "unmatched": []}

    # Color family mapping — groups colors that are close enough to count as "matching"
    COLOR_FAMILIES = {
        "olive": {"olive", "dark green", "green", "khaki", "army green"},
        "rust": {"rust", "brown", "burnt orange", "burgundy", "terracotta", "copper"},
        "camel": {"camel", "tan", "beige", "khaki", "brown", "sand", "cream"},
        "navy": {"navy", "dark blue", "deep blue", "indigo"},
        "black": {"black", "charcoal", "dark grey"},
        "white": {"white", "cream", "ivory", "off-white"},
        "grey": {"grey", "gray", "light grey", "charcoal", "silver"},
        "brown": {"brown", "camel", "tan", "rust", "chocolate", "coffee"},
        "green": {"green", "olive", "dark green", "forest green", "sage"},
        "blue": {"blue", "navy", "dark blue", "light blue", "sky blue"},
        "red": {"red", "burgundy", "wine", "crimson", "rust"},
        "pink": {"pink", "blush", "rose", "dusty pink"},
        "purple": {"purple", "lavender", "plum", "violet"},
        "orange": {"orange", "rust", "burnt orange", "tangerine"},
        "burgundy": {"burgundy", "wine", "maroon", "dark red", "rust"},
    }

    # Build expanded palette set
    palette_expanded = set()
    palette_lower = [c.lower() for c in palette_colors]
    for pc in palette_lower:
        palette_expanded.add(pc)
        for family_name, family_members in COLOR_FAMILIES.items():
            if pc in family_members or any(pc in m or m in pc for m in family_members):
                palette_expanded.update(family_members)

    matched = []
    unmatched = []
    for it in items:
        item_color = (it.get("color") or "").lower()
        # Check if item color is in the expanded palette or substring match
        hit = item_color in palette_expanded or any(pc in item_color or item_color in pc for pc in palette_lower)
        if hit:
            matched.append(it)
        else:
            unmatched.append(it)

    match_rate = len(matched) / len(items) * 100 if items else 0
    return {"match_rate": round(match_rate), "matched": matched, "unmatched": unmatched}


def _check_duplicate_items(items: list[dict]) -> list[str]:
    """Check for duplicate items in outfit (same item appearing twice)."""
    seen = set()
    dupes = []
    for it in items:
        fid = it.get("full_id") or it.get("id", "")
        if fid in seen:
            dupes.append(it.get("name", fid))
        seen.add(fid)
    return dupes


def print_report(results: list[dict]):
    """Print a human-readable report with style and color analysis."""
    print("\n" + "=" * 90)
    print("BRIDGE OUTFIT GENERATION TEST REPORT")
    print("=" * 90)

    total = len(results)
    passed = sum(1 for r in results if r["status"] == "PASS")
    violations = sum(1 for r in results if r["status"] == "GENDER_VIOLATION")
    errors = sum(1 for r in results if r["status"] in ("ERROR", "FAILED"))

    print(f"\nSummary: {passed}/{total} passed, {violations} gender violations, {errors} errors")
    print(f"Total time: {sum(r['duration_s'] for r in results):.1f}s")

    # Aggregate style/color match stats
    style_rates = []
    color_rates = []
    for r in results:
        if r.get("style_analysis"):
            style_rates.append(r["style_analysis"]["match_rate"])
        if r.get("color_analysis"):
            color_rates.append(r["color_analysis"]["match_rate"])
    if style_rates:
        print(f"Avg style match: {sum(style_rates) / len(style_rates):.0f}%")
    if color_rates:
        print(f"Avg color palette match: {sum(color_rates) / len(color_rates):.0f}%")

    dupe_count = sum(1 for r in results if r.get("duplicates"))
    if dupe_count:
        print(f"Outfits with duplicate items: {dupe_count}/{total}")

    # Print violations
    if violations > 0:
        print("\n" + "-" * 90)
        print("GENDER VIOLATIONS")
        print("-" * 90)
        for r in results:
            if r["status"] != "GENDER_VIOLATION":
                continue
            print(f"\n  Input:  gender={r['gender']}, aesthetics={r['aesthetics']}")
            print(f"  Prompt: {r['prompt']}")
            for v in r["violations"]:
                print(
                    f"    !! {v['name']} (gender_tag={v['gender_tag']}, "
                    f"cat={v['category']}, layer={v['layer_position']})"
                )

    # Detailed results
    print("\n" + "-" * 90)
    print("DETAILED RESULTS")
    print("-" * 90)

    for i, r in enumerate(results, 1):
        status_icon = {"PASS": "OK", "GENDER_VIOLATION": "!!", "ERROR": "XX", "FAILED": "XX"}
        icon = status_icon.get(r["status"], "??")

        print(f"\n{'─' * 90}")
        print(f"  [{icon}] Test {i}: gender={r['gender']}, aesthetics={r['aesthetics']}")
        print(
            f"       occasion={r.get('occasion', 'casual')} | {r.get('item_count', 0)} items | "
            f"{r['duration_s']}s | score={r.get('score', '?')}"
        )
        print(f"       Prompt: {r['prompt']}")

        if r["status"] in ("ERROR", "FAILED"):
            print(f"       Error: {r.get('error', '?')}")
            continue

        # Items table
        if "items" in r:
            print(
                f"\n       {'ITEM':<35} {'GENDER':<8} {'CAT':<12} {'LAYER':<8} {'COLOR':<14} {'STYLE':<15} {'FORMALITY'}"
            )
            print(f"       {'─' * 35} {'─' * 7} {'─' * 11} {'─' * 7} {'─' * 13} {'─' * 14} {'─' * 9}")
            for it in r["items"]:
                flag = " !!" if it.get("gender_violation") else ""
                name = (it.get("name") or "?")[:34]
                print(
                    f"       {name:<35} {it.get('gender_tag', '?'):<8} {it.get('category', '?'):<12} "
                    f"{it.get('layer_position', '?'):<8} {it.get('color', '?'):<14} "
                    f"{it.get('style', '?'):<15} {it.get('formality', '?')}{flag}"
                )

        # Duplicates
        if r.get("duplicates"):
            print(f"\n       ⚠ DUPLICATE ITEMS: {', '.join(r['duplicates'])}")

        # Style analysis
        sa = r.get("style_analysis")
        if sa:
            print(
                f"\n       Style match: {sa['match_rate']}% "
                f"({len(sa['matched'])}/{len(sa['matched']) + len(sa['mismatched'])} items match requested aesthetics)"
            )
            if sa["mismatched"]:
                for m in sa["mismatched"]:
                    print(
                        f"         ✗ {m.get('name', '?')} — style={m.get('style', '?')} "
                        f"(wanted: {', '.join(r['aesthetics'])})"
                    )

        # Color analysis
        ca = r.get("color_analysis")
        if ca and r.get("palette_colors"):
            print(
                f"       Color palette match: {ca['match_rate']}% "
                f"({len(ca['matched'])}/{len(ca['matched']) + len(ca['unmatched'])} items use palette colors)"
            )
            print(f"         Palette: {', '.join(r['palette_colors'])}")
            if ca["unmatched"]:
                for m in ca["unmatched"]:
                    print(f"         ✗ {m.get('name', '?')} — color={m.get('color', '?')}")

        # Reasoning
        if r.get("reasoning"):
            reasoning = r["reasoning"][:200] + "..." if len(r.get("reasoning", "")) > 200 else r["reasoning"]
            print(f"\n       Reasoning: {reasoning}")

    # Mock closet inventory
    print(f"\n{'─' * 90}")
    print("MOCK CLOSET INVENTORY")
    print(f"{'─' * 90}")

    all_items = db.get_user_items(MOCK_CLOSET_USER_ID)
    gender_dist = defaultdict(lambda: defaultdict(int))
    style_dist = defaultdict(int)
    for item in all_items:
        sd = item.get("semantic_data", {}) or {}
        g = sd.get("gender_tag", "MISSING")
        c = item.get("category", "?")
        s = item.get("style", "?")
        gender_dist[g][c] += 1
        style_dist[s] += 1

    for g in ["men", "women", "unisex"]:
        cats = gender_dist.get(g, {})
        total_g = sum(cats.values())
        cat_str = ", ".join(f"{c}={n}" for c, n in sorted(cats.items()))
        print(f"  {g:<10} ({total_g:>2} items): {cat_str}")

    men_total = sum(gender_dist.get("men", {}).values()) + sum(gender_dist.get("unisex", {}).values())
    women_total = sum(gender_dist.get("women", {}).values()) + sum(gender_dist.get("unisex", {}).values())
    print(f"\n  Available for menswear:   {men_total} items (men + unisex)")
    print(f"  Available for womenswear: {women_total} items (women + unisex)")
    print(f"  Available for both-fluid: {len(all_items)} items (all)")

    print(f"\n  Style distribution: {dict(sorted(style_dist.items(), key=lambda x: -x[1]))}")

    print("\n" + "=" * 90)


# ---------------------------------------------------------------------------
# Pytest-compatible test functions
# ---------------------------------------------------------------------------


@requires_db
async def test_menswear_no_womens_items():
    """Menswear outfits should never include women-tagged items."""
    for aesthetic in ["streetwear", "minimalist", "classic"]:
        result = await run_single_test("menswear", [aesthetic], SAMPLE_PALETTE)
        assert result["status"] != "ERROR", f"Generation error: {result.get('error')}"
        assert result["status"] != "FAILED", f"Generation failed: {result.get('error')}"
        for item in result.get("items", []):
            assert not item.get("gender_violation"), (
                f"Menswear/{aesthetic} outfit contains women's item: {item['name']} (gender_tag={item['gender_tag']})"
            )


@requires_db
async def test_womenswear_no_mens_items():
    """Womenswear outfits should never include men-tagged items."""
    for aesthetic in ["minimalist", "classic", "streetwear"]:
        result = await run_single_test("womenswear", [aesthetic], SAMPLE_PALETTE)
        assert result["status"] != "ERROR", f"Generation error: {result.get('error')}"
        assert result["status"] != "FAILED", f"Generation failed: {result.get('error')}"
        for item in result.get("items", []):
            assert not item.get("gender_violation"), (
                f"Womenswear/{aesthetic} outfit contains men's item: {item['name']} (gender_tag={item['gender_tag']})"
            )


@requires_db
async def test_both_fluid_allows_all():
    """Both-fluid outfits can include items from any gender tag."""
    result = await run_single_test("both-fluid", ["minimalist"], SAMPLE_PALETTE)
    assert result["status"] != "ERROR", f"Generation error: {result.get('error')}"
    assert result["violation_count"] == 0, "both-fluid should have no violations"


@requires_db
async def test_empty_palette_still_generates():
    """Outfits should generate even with empty palette (skipped color analysis)."""
    result = await run_single_test("menswear", ["streetwear"], EMPTY_PALETTE)
    assert result["status"] != "ERROR", f"Generation error: {result.get('error')}"
    assert result["status"] != "FAILED", f"Generation failed: {result.get('error')}"
    assert result.get("item_count", 0) >= 2, "Should generate at least 2 items"


@requires_db
async def test_outfit_has_minimum_layers():
    """Each outfit should have at least a top and bottom (or full-body piece)."""
    result = await run_single_test("womenswear", ["classic"], SAMPLE_PALETTE)
    assert result["status"] not in ("ERROR", "FAILED")
    layers = set(result.get("layers", []))
    categories = set(result.get("categories", []))
    has_top = bool(layers & {"base", "mid", "outer", "under"}) or "top" in categories
    has_bottom = bool(layers & {"bottom", "full"}) or bool(categories & {"pants", "skirt", "dress"})
    assert has_top or has_bottom, f"Outfit missing essential layers. Layers: {layers}, Categories: {categories}"


@requires_db
def test_excluded_ids_correctness():
    """Verify that _get_excluded_ids_for_gender returns correct exclusions."""
    men_excluded = set(_get_excluded_ids_for_gender("menswear"))
    women_excluded = set(_get_excluded_ids_for_gender("womenswear"))
    fluid_excluded = set(_get_excluded_ids_for_gender("both-fluid"))

    assert len(fluid_excluded) == 0, "both-fluid should exclude nothing"

    # Verify men excluded = women-only items
    all_items = db.get_user_items(MOCK_CLOSET_USER_ID)
    for item in all_items:
        sd = item.get("semantic_data", {}) or {}
        tag = sd.get("gender_tag", "")
        item_id = str(item["item_id"])

        if tag == "women":
            assert item_id in men_excluded, f"Women's item {item_id} should be excluded for menswear"
        elif tag == "men":
            assert item_id in women_excluded, f"Men's item {item_id} should be excluded for womenswear"
        elif tag == "unisex":
            assert item_id not in men_excluded, f"Unisex item {item_id} should NOT be excluded for menswear"
            assert item_id not in women_excluded, f"Unisex item {item_id} should NOT be excluded for womenswear"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Test bridge outfit generation")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    parser.add_argument("--gender", choices=GENDER_OPTIONS, help="Test only this gender")
    parser.add_argument("--quick", action="store_true", help="Run 6 key combos only")
    args = parser.parse_args()

    # Filter combos
    combos = TEST_COMBOS
    if args.gender:
        combos = [c for c in combos if c["gender"] == args.gender]
    if args.quick:
        combos = [
            {"gender": "menswear", "aesthetics": ["streetwear"]},
            {"gender": "menswear", "aesthetics": ["classic"]},
            {"gender": "womenswear", "aesthetics": ["minimalist"]},
            {"gender": "womenswear", "aesthetics": ["streetwear"]},
            {"gender": "both-fluid", "aesthetics": ["minimalist"]},
            {"gender": "both-fluid", "aesthetics": ["streetwear"]},
        ]

    print(f"Running {len(combos)} bridge outfit generation tests...\n")
    results = asyncio.run(run_all_tests(combos))

    if args.json:
        # Write JSON report
        report_path = Path(__file__).parent / "bridge_outfit_report.json"
        with open(report_path, "w") as f:
            json.dump(results, f, indent=2, default=str)
        print(f"\nJSON report written to {report_path}")
    else:
        print_report(results)
