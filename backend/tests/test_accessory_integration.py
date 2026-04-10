#!/usr/bin/env python3
"""
Comprehensive Outfit Generation Quality Test Suite

Tests outfit generation across realistic scenarios with focus on:
- Accessory integration (Changes 1, 3, 4, 5)
- Layer-aware coherence (Change 2)
- Full-body/dress track (Change 3C)
- Gender filtering
- Completeness scoring (Change 6)
- Focal point styling (Change 7)

Uses the mock closet (MOCK_CLOSET_USER_ID) with 56 items.
Produces a detailed markdown report at tests/outfit_quality_report.md
"""

import asyncio
import logging
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Backend imports
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from methods.generation import (
    ACCENT_DIP_TOLERANCE,
    ACCENT_INCLUSION_FLOOR,
    PHASE2_ATTACH_MIN_DELTA,
    calculate_item_boldness,
    create_outfit,
)
from services.storage.closet_db import ClosetDatabase

logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

# ── Constants ──────────────────────────────────────────────────────────────

MOCK_CLOSET_USER_ID = "53aecb24-7674-4459-9901-82e2e87841e5"
REPORT_PATH = Path(__file__).parent / "outfit_quality_report.md"


# ── Scenario Definitions ──────────────────────────────────────────────────


@dataclass
class Scenario:
    """A test scenario for outfit generation."""

    id: str
    name: str
    prompt: str
    gender: str  # "menswear" or "womenswear"
    aesthetics: list[str]  # e.g. ["casual", "streetwear"]
    color_palette: list[str]  # preferred colors
    expected_weather: str | None = None  # expected inferred weather
    expected_formality_min: int = 1
    expected_formality_max: int = 10
    expect_accessory: bool = True  # should we expect an accent item?
    expect_outer: bool = False  # should we expect outerwear?
    expect_dress: bool = False  # should dress track be possible?
    tags: list[str] = field(default_factory=list)  # test categories


SCENARIOS = [
    # ── Accessory integration tests ──────────────────────────────────
    Scenario(
        id="hot_casual",
        name="Hot Summer Day - Casual Errands",
        prompt="casual outfit for running errands on a hot summer day",
        gender="menswear",
        aesthetics=["casual", "streetwear"],
        color_palette=["black", "white", "grey"],
        expected_weather="Hot",
        expected_formality_min=1,
        expected_formality_max=4,
        expect_accessory=True,  # KEY: previously impossible for Hot weather
        tags=["accessory", "weather", "hot"],
    ),
    Scenario(
        id="warm_brunch",
        name="Warm Day Brunch",
        prompt="outfit for weekend brunch on a warm spring day",
        gender="womenswear",
        aesthetics=["casual", "feminine"],
        color_palette=["white", "beige", "light blue"],
        expected_weather="Warm",
        expected_formality_min=3,
        expected_formality_max=6,
        expect_accessory=True,
        tags=["accessory", "weather", "warm"],
    ),
    Scenario(
        id="mild_coffee",
        name="Mild Weather Coffee Date",
        prompt="outfit for a coffee date on a nice mild day",
        gender="menswear",
        aesthetics=["smart_casual", "minimal"],
        color_palette=["navy", "white", "grey"],
        expected_weather="Mild",
        expected_formality_min=3,
        expected_formality_max=6,
        expect_accessory=True,
        tags=["accessory", "weather", "mild"],
    ),
    Scenario(
        id="cold_bar",
        name="Cold Night at a Bar",
        prompt="going out to a bar on a cold winter night",
        gender="menswear",
        aesthetics=["casual", "streetwear"],
        color_palette=["black", "dark blue", "grey"],
        expected_weather="Cold",
        expected_formality_min=3,
        expected_formality_max=6,
        expect_accessory=True,
        expect_outer=True,
        tags=["accessory", "weather", "cold", "layering"],
    ),
    Scenario(
        id="cool_sports",
        name="Cool Day at a Sports Game",
        prompt="outfit for a football game on a cool fall day",
        gender="menswear",
        aesthetics=["casual", "sporty"],
        color_palette=["navy", "grey", "green"],
        expected_weather="Cool",
        expected_formality_min=1,
        expected_formality_max=4,
        expect_accessory=True,
        expect_outer=True,
        tags=["accessory", "weather", "cool", "layering"],
    ),
    # ── Formality & occasion tests ───────────────────────────────────
    Scenario(
        id="interview",
        name="Job Interview",
        prompt="outfit for a job interview at a corporate office",
        gender="menswear",
        aesthetics=["formal", "smart_casual"],
        color_palette=["navy", "white", "black"],
        expected_formality_min=6,
        expected_formality_max=10,
        expect_accessory=True,
        tags=["formality", "formal", "completeness"],
    ),
    Scenario(
        id="date_upscale",
        name="Upscale Restaurant Date Night",
        prompt="date night at an upscale restaurant",
        gender="menswear",
        aesthetics=["smart_casual", "refined"],
        color_palette=["black", "navy", "white"],
        expected_formality_min=5,
        expected_formality_max=8,
        expect_accessory=True,
        tags=["formality", "date"],
    ),
    Scenario(
        id="gym_workout",
        name="Gym Workout",
        prompt="outfit for a gym workout session",
        gender="menswear",
        aesthetics=["athletic", "sporty"],
        color_palette=["black", "grey"],
        expected_formality_min=1,
        expected_formality_max=3,
        expect_accessory=False,
        tags=["athletic", "casual"],
    ),
    Scenario(
        id="casual_friday",
        name="Casual Friday at the Office",
        prompt="casual friday outfit for the office",
        gender="menswear",
        aesthetics=["smart_casual", "casual"],
        color_palette=["navy", "grey", "white", "khaki"],
        expected_formality_min=4,
        expected_formality_max=7,
        expect_accessory=True,
        tags=["formality", "work"],
    ),
    # ── Gender & dress tests ─────────────────────────────────────────
    Scenario(
        id="womens_dress_formal",
        name="Women's Formal Event (Dress Track)",
        prompt="formal evening event, would love to wear a dress",
        gender="womenswear",
        aesthetics=["formal", "feminine", "elegant"],
        color_palette=["black", "navy", "burgundy"],
        expected_formality_min=6,
        expected_formality_max=10,
        expect_accessory=True,
        expect_dress=True,
        tags=["dress", "gender", "formal", "accessory"],
    ),
    Scenario(
        id="womens_casual",
        name="Women's Casual Weekend",
        prompt="relaxed weekend outfit for shopping and lunch",
        gender="womenswear",
        aesthetics=["casual", "feminine"],
        color_palette=["white", "beige", "light blue", "lavender"],
        expected_formality_min=2,
        expected_formality_max=5,
        expect_accessory=True,
        tags=["gender", "casual", "accessory"],
    ),
    Scenario(
        id="womens_cold_layered",
        name="Women's Cold Day Layered Look",
        prompt="warm layered outfit for a cold winter day going to work",
        gender="womenswear",
        aesthetics=["smart_casual", "chic"],
        color_palette=["camel", "black", "grey", "burgundy"],
        expected_weather="Cold",
        expected_formality_min=5,
        expected_formality_max=8,
        expect_accessory=True,
        expect_outer=True,
        tags=["gender", "weather", "cold", "layering", "accessory"],
    ),
    # ── Layering coherence tests ─────────────────────────────────────
    Scenario(
        id="layered_fall",
        name="Layered Fall Outfit",
        prompt="layered outfit for a crisp fall day walking around the city",
        gender="menswear",
        aesthetics=["casual", "streetwear"],
        color_palette=["olive", "brown", "black", "grey"],
        expected_weather="Cool",
        expected_formality_min=2,
        expected_formality_max=5,
        expect_outer=True,
        expect_accessory=True,
        tags=["layering", "weather", "cool"],
    ),
    # ── Edge case: summer wedding (formal + hot) ─────────────────────
    Scenario(
        id="summer_wedding",
        name="Summer Outdoor Wedding",
        prompt="attending an outdoor summer wedding as a guest",
        gender="menswear",
        aesthetics=["formal", "smart_casual"],
        color_palette=["light blue", "navy", "white", "beige"],
        expected_weather="Hot",
        expected_formality_min=6,
        expected_formality_max=9,
        expect_accessory=True,
        tags=["formal", "hot", "accessory", "completeness"],
    ),
]


# ── Helpers ────────────────────────────────────────────────────────────────


def get_gender_excluded_ids(gender: str) -> list[str]:
    """Replicate bridge.py gender filtering for the mock closet."""
    db = ClosetDatabase()
    target = "men" if gender == "menswear" else "women"
    all_items = db.get_user_items(MOCK_CLOSET_USER_ID)
    excluded = []
    for item in all_items:
        sd = item.get("semantic_data", {}) or {}
        tag = sd.get("gender_tag", "")
        if tag and tag != target and tag != "unisex":
            excluded.append(str(item["item_id"]))
    return excluded


def build_user_profile(scenario: Scenario) -> dict:
    """Build a user_profile dict matching bridge.py's pattern."""
    return {
        "style_preferences": {
            "style": scenario.aesthetics[0] if scenario.aesthetics else "",
            "preferred_style": scenario.aesthetics[0] if scenario.aesthetics else "",
            "aesthetics": scenario.aesthetics,
            "gender": scenario.gender,
        },
        "color_preferences": {
            "palette": scenario.color_palette,
            "best_colors": scenario.color_palette,
            "avoid": [],
        },
    }


def item_summary(item: dict) -> dict:
    """Extract a human-readable summary of an outfit item."""
    sd = item.get("semantic_data", {}) or {}
    return {
        "item_id": str(item.get("item_id", ""))[:8],
        "name": sd.get("display_name") or item.get("name") or "N/A",
        "category": item.get("category", "N/A"),
        "subcategory": item.get("subcategory", "N/A"),
        "color": item.get("color", "N/A"),
        "layer_position": item.get("layer_position", "N/A"),
        "formality": sd.get("formality_level", item.get("formality", "N/A")),
        "gender_tag": sd.get("gender_tag", "N/A"),
        "vibes": sd.get("vibes", []),
        "tone": sd.get("tone", "N/A"),
        "base_type": sd.get("base_type", "N/A"),
        "style": item.get("style", "N/A"),
        "material": item.get("material", "N/A"),
    }


def has_layer(items: list[dict], position: str) -> bool:
    """Check if any item has the given layer_position."""
    return any(
        i.get("layer_position") == position or (position == "accent" and i.get("category") in ("accessories", "bag"))
        for i in items
    )


def get_layers_present(items: list[dict]) -> list[str]:
    """Get unique layer positions in outfit."""
    layers = set()
    for i in items:
        lp = i.get("layer_position")
        if lp:
            layers.add(lp)
        if i.get("category") in ("accessories", "bag"):
            layers.add("accent")
    return sorted(layers)


def count_same_layer_tops(items: list[dict]) -> int:
    """Count items sharing the same top layer position (conflict indicator)."""
    top_layers = {}
    for item in items:
        cat = (item.get("category") or "").lower()
        if cat in ("top", "upper_clothes"):
            lp = item.get("layer_position", "unknown")
            top_layers[lp] = top_layers.get(lp, 0) + 1
    return sum(v for v in top_layers.values() if v > 1)


def get_statement_pieces(items: list[dict]) -> int:
    """Count items with overall boldness >= 0.6 (statement pieces)."""
    count = 0
    for item in items:
        dim_bold = item.get("dimensional_boldness") or calculate_item_boldness(item)
        overall = (
            dim_bold.get("color", 0) * 0.35
            + dim_bold.get("pattern", 0) * 0.30
            + dim_bold.get("silhouette", 0) * 0.20
            + dim_bold.get("material", 0) * 0.15
        )
        if overall >= 0.6:
            count += 1
    return count


# ── Test Runner ────────────────────────────────────────────────────────────


@dataclass
class ScenarioResult:
    scenario: Scenario
    success: bool
    error: str | None = None
    items: list[dict] = field(default_factory=list)
    item_summaries: list[dict] = field(default_factory=list)
    targets: dict = field(default_factory=dict)
    target_scores: dict = field(default_factory=dict)
    composite_score: float = 0.0
    outfit_score: float = 0.0
    layers_present: list[str] = field(default_factory=list)
    has_accent: bool = False
    has_outer: bool = False
    has_dress: bool = False
    same_layer_conflicts: int = 0
    statement_pieces: int = 0
    gender_violations: list[str] = field(default_factory=list)
    inferred_weather: str = ""
    inferred_formality: int = 0
    reasoning: str = ""
    strengths: list[str] = field(default_factory=list)
    improvements: list[str] = field(default_factory=list)
    elapsed_seconds: float = 0.0
    # Score breakdown
    avg_formality_score: float = 0.0
    avg_vibe_score: float = 0.0
    avg_palette_score: float = 0.0
    avg_weather_score: float = 0.0
    coherence_score: float = 0.0


async def run_scenario(scenario: Scenario) -> ScenarioResult:
    """Run a single scenario through create_outfit and analyze results."""
    result = ScenarioResult(scenario=scenario, success=False)

    # Build inputs
    excluded_ids = get_gender_excluded_ids(scenario.gender)
    user_profile = build_user_profile(scenario)

    print(f"  Running: {scenario.name} ({scenario.prompt})")
    start = time.time()

    try:
        outfit = await create_outfit(
            user_id=MOCK_CLOSET_USER_ID,
            user_prompt=scenario.prompt,
            user_profile=user_profile,
            excluded_item_ids=excluded_ids,
        )
        result.elapsed_seconds = round(time.time() - start, 2)

        if not outfit or outfit.get("error"):
            result.error = outfit.get("error", "No outfit returned") if outfit else "None returned"
            print(f"    ERROR: {result.error}")
            return result

        items = outfit.get("items", [])
        if not items:
            result.error = "Outfit returned with empty items list"
            print(f"    ERROR: {result.error}")
            return result

        result.success = True
        result.items = items
        result.item_summaries = [item_summary(i) for i in items]
        result.targets = outfit.get("targets", {})
        result.target_scores = outfit.get("target_scores", {})
        result.composite_score = result.target_scores.get("composite_score", 0.0)
        result.outfit_score = outfit.get("score", 0.0)
        result.reasoning = outfit.get("reasoning", "")
        result.strengths = outfit.get("strengths", [])
        result.improvements = outfit.get("improvements", [])

        # Score breakdown
        result.avg_formality_score = result.target_scores.get("avg_formality_score", 0.0)
        result.avg_vibe_score = result.target_scores.get("avg_vibe_score", 0.0)
        result.avg_palette_score = result.target_scores.get("avg_palette_score", 0.0)
        result.avg_weather_score = result.target_scores.get("avg_weather_score", 0.0)
        result.coherence_score = result.target_scores.get("coherence_score", 0.0)

        # Structural analysis
        result.layers_present = get_layers_present(items)
        result.has_accent = has_layer(items, "accent")
        result.has_outer = has_layer(items, "outer")
        result.has_dress = has_layer(items, "full")
        result.same_layer_conflicts = count_same_layer_tops(items)
        result.statement_pieces = get_statement_pieces(items)

        # Inferred targets
        result.inferred_weather = result.targets.get("weather", "N/A")
        result.inferred_formality = result.targets.get("target_formality", 0)

        # Gender violation check
        expected_gender = "men" if scenario.gender == "menswear" else "women"
        for i in items:
            sd = i.get("semantic_data", {}) or {}
            tag = sd.get("gender_tag", "")
            if tag and tag != expected_gender and tag != "unisex":
                result.gender_violations.append(f"{sd.get('display_name', i.get('name', '?'))} (gender_tag={tag})")

        n_items = len(items)
        acc_str = "ACC" if result.has_accent else "no-acc"
        print(
            f"    OK: {n_items} items, {acc_str}, score={result.composite_score:.3f}, "
            f"layers={result.layers_present}, {result.elapsed_seconds}s"
        )

    except Exception as e:
        result.elapsed_seconds = round(time.time() - start, 2)
        result.error = str(e)
        print(f"    EXCEPTION: {e}")
        import traceback

        traceback.print_exc()

    return result


# ── Report Generation ──────────────────────────────────────────────────────


def generate_report(results: list[ScenarioResult]) -> str:
    """Generate a detailed markdown report."""
    lines = []
    w = lines.append  # shorthand

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    w("# Outfit Generation Quality Report")
    w("")
    w(f"**Generated:** {timestamp}")
    w(f"**Mock Closet:** `{MOCK_CLOSET_USER_ID}` (56 items)")
    w("**Branch:** `accessories`")
    w(
        f"**Key Constants:** `ACCENT_INCLUSION_FLOOR={ACCENT_INCLUSION_FLOOR}`, "
        f"`ACCENT_DIP_TOLERANCE={ACCENT_DIP_TOLERANCE}`, "
        f"`PHASE2_ATTACH_MIN_DELTA={PHASE2_ATTACH_MIN_DELTA}`"
    )
    w("")

    # ── Executive Summary ──
    w("## Executive Summary")
    w("")
    successful = [r for r in results if r.success]
    failed = [r for r in results if not r.success]
    total = len(results)

    if successful:
        avg_composite = sum(r.composite_score for r in successful) / len(successful)
        avg_outfit = sum(r.outfit_score for r in successful) / len(successful)
        acc_count = sum(1 for r in successful if r.has_accent)
        acc_rate = acc_count / len(successful) * 100
        gender_clean = sum(1 for r in successful if not r.gender_violations)
        layer_conflicts = sum(r.same_layer_conflicts for r in successful)
        avg_time = sum(r.elapsed_seconds for r in successful) / len(successful)
    else:
        avg_composite = avg_outfit = acc_rate = avg_time = 0
        acc_count = gender_clean = layer_conflicts = 0

    w("| Metric | Value |")
    w("|--------|-------|")
    w(f"| Scenarios Tested | {total} |")
    w(f"| Successful Generations | {len(successful)}/{total} |")
    w(f"| Failed Generations | {len(failed)}/{total} |")
    w(f"| Avg Composite Score | {avg_composite:.3f} |")
    w(f"| Avg LLM Outfit Score | {avg_outfit:.1f}/10 |")
    w(f"| **Accessory Inclusion Rate** | **{acc_rate:.0f}%** ({acc_count}/{len(successful)}) |")
    w(f"| Gender Filter Clean | {gender_clean}/{len(successful)} |")
    w(f"| Same-Layer Conflicts | {layer_conflicts} total |")
    w(f"| Avg Generation Time | {avg_time:.1f}s |")
    w("")

    # ── Accessory Analysis ──
    w("## Accessory Integration Analysis")
    w("")
    w("Tests whether our changes successfully include accessories across all weather conditions.")
    w("")
    w("| Scenario | Weather | Accessory? | Accent Item | Composite |")
    w("|----------|---------|------------|-------------|-----------|")
    for r in successful:
        if "accessory" in r.scenario.tags:
            acc_item = "N/A"
            for s in r.item_summaries:
                if s["layer_position"] == "accent" or s["category"] in ("accessories", "bag"):
                    acc_item = f"{s['color']} {s['category']}/{s['subcategory']}"
                    break
            check = "YES" if r.has_accent else "**NO**"
            w(f"| {r.scenario.name} | {r.inferred_weather} | {check} | {acc_item} | {r.composite_score:.3f} |")
    w("")

    # Accessory by weather breakdown
    w("### Accessory Inclusion by Weather Tier")
    w("")
    weather_groups = {}
    for r in successful:
        wx = r.inferred_weather
        if wx not in weather_groups:
            weather_groups[wx] = {"total": 0, "with_accent": 0}
        weather_groups[wx]["total"] += 1
        if r.has_accent:
            weather_groups[wx]["with_accent"] += 1

    w("| Weather | Tested | With Accessory | Rate |")
    w("|---------|--------|----------------|------|")
    for wx in ["Hot", "Warm", "Mild", "Cool", "Cold"]:
        if wx in weather_groups:
            g = weather_groups[wx]
            rate = g["with_accent"] / g["total"] * 100 if g["total"] > 0 else 0
            w(f"| {wx} | {g['total']} | {g['with_accent']} | {rate:.0f}% |")
    w("")

    # ── Gender Filtering ──
    w("## Gender Filtering Analysis")
    w("")
    w("| Scenario | Gender | Violations | Details |")
    w("|----------|--------|------------|---------|")
    for r in successful:
        if "gender" in r.scenario.tags or r.gender_violations:
            v_count = len(r.gender_violations)
            v_detail = "; ".join(r.gender_violations) if r.gender_violations else "Clean"
            status = f"**{v_count}**" if v_count > 0 else "0"
            w(f"| {r.scenario.name} | {r.scenario.gender} | {status} | {v_detail} |")
    w("")

    # ── Dress Track ──
    w("## Dress / Full-Body Track Analysis")
    w("")
    dress_scenarios = [r for r in successful if "dress" in r.scenario.tags]
    if dress_scenarios:
        for r in dress_scenarios:
            w(f"### {r.scenario.name}")
            w(f"- **Dress included:** {'YES' if r.has_dress else 'NO'}")
            w(f"- **Accessory included:** {'YES' if r.has_accent else 'NO'}")
            w(f"- **Layers:** {', '.join(r.layers_present)}")
            w("- **Items:**")
            for s in r.item_summaries:
                w(
                    f"  - `{s['layer_position']}` {s['color']} {s['category']}/{s['subcategory']} (formality={s['formality']})"
                )
            w("")
    else:
        w("No dress-specific scenarios in results.")
    w("")

    # ── Layering & Coherence ──
    w("## Layering & Coherence Analysis")
    w("")
    w("| Scenario | Layers | Same-Layer Conflicts | Statement Pieces | Coherence |")
    w("|----------|--------|---------------------|------------------|-----------|")
    for r in successful:
        conflict_str = f"**{r.same_layer_conflicts}**" if r.same_layer_conflicts > 0 else "0"
        fp_str = f"{r.statement_pieces}"
        if r.statement_pieces == 1:
            fp_str += " (focal bonus)"
        w(
            f"| {r.scenario.name} | {', '.join(r.layers_present)} | {conflict_str} | {fp_str} | {r.coherence_score:.3f} |"
        )
    w("")

    # ── Completeness Analysis ──
    w("## Completeness Analysis")
    w("")
    w("Checks whether outfits have all expected slots filled for their weather/formality context.")
    w("")
    for r in successful:
        if "completeness" in r.scenario.tags or "formal" in r.scenario.tags:
            weather = r.inferred_weather
            formality = r.inferred_formality
            expected = {"base", "bottom", "feet"}
            if weather in ("Cool", "Cold"):
                expected.add("outer")
            if formality >= 7:
                expected.add("accent")

            filled = set()
            for item in r.items:
                lp = item.get("layer_position", "")
                if lp:
                    filled.add(lp)
                if lp == "full":
                    filled.update({"base", "bottom"})
                if item.get("category") in ("accessories", "bag"):
                    filled.add("accent")

            missing = expected - filled
            status = "COMPLETE" if not missing else f"MISSING: {', '.join(missing)}"

            w(f"### {r.scenario.name}")
            w(f"- Weather: {weather}, Formality: {formality}")
            w(f"- Expected slots: {', '.join(sorted(expected))}")
            w(f"- Filled slots: {', '.join(sorted(filled))}")
            w(f"- **Status:** {status}")
            w("")

    # ── Detailed Scenario Reports ──
    w("## Detailed Scenario Reports")
    w("")

    for r in results:
        w(f"### {r.scenario.id}: {r.scenario.name}")
        w("")
        w(f'**Prompt:** "{r.scenario.prompt}"')
        w(f"**Gender:** {r.scenario.gender} | **Aesthetics:** {', '.join(r.scenario.aesthetics)}")
        w(f"**Color Palette:** {', '.join(r.scenario.color_palette)}")
        w("")

        if not r.success:
            w(f"> **FAILED:** {r.error}")
            w("")
            continue

        # Inferred targets
        w("**Inferred Targets:**")
        w(f"- Weather: {r.inferred_weather} (expected: {r.scenario.expected_weather or 'any'})")
        w(
            f"- Formality: {r.inferred_formality} (expected range: {r.scenario.expected_formality_min}-{r.scenario.expected_formality_max})"
        )
        w(f"- Vibes: {', '.join(r.targets.get('target_vibes', []))}")
        w(f"- Palette: {', '.join(r.targets.get('target_palette', []))}")
        w("")

        # Outfit items table
        w(f"**Outfit ({len(r.items)} items):**")
        w("")
        w("| Layer | Color | Category | Subcategory | Formality | Gender | Style |")
        w("|-------|-------|----------|-------------|-----------|--------|-------|")
        for s in r.item_summaries:
            w(
                f"| {s['layer_position']} | {s['color']} | {s['category']} | {s['subcategory']} | {s['formality']} | {s['gender_tag']} | {s['style']} |"
            )
        w("")

        # Scores
        w("**Scores:**")
        w("| Dimension | Score |")
        w("|-----------|-------|")
        w(f"| Composite | {r.composite_score:.3f} |")
        w(f"| LLM Outfit Score | {r.outfit_score}/10 |")
        w(f"| Formality Match | {r.avg_formality_score:.3f} |")
        w(f"| Vibe Match | {r.avg_vibe_score:.3f} |")
        w(f"| Palette Match | {r.avg_palette_score:.3f} |")
        w(f"| Weather Match | {r.avg_weather_score:.3f} |")
        w(f"| Coherence | {r.coherence_score:.3f} |")
        w("")

        # Quality checks
        checks = []
        if r.scenario.expect_accessory:
            checks.append(("Accessory included", r.has_accent))
        if r.scenario.expect_outer:
            checks.append(("Outer layer included", r.has_outer))
        if r.scenario.expect_dress:
            checks.append(("Dress track used", r.has_dress))
        checks.append(("No gender violations", len(r.gender_violations) == 0))
        checks.append(("No same-layer conflicts", r.same_layer_conflicts == 0))
        if r.scenario.expected_weather:
            checks.append(("Weather inferred correctly", r.inferred_weather == r.scenario.expected_weather))
        checks.append(
            (
                "Formality in range",
                r.scenario.expected_formality_min <= r.inferred_formality <= r.scenario.expected_formality_max,
            )
        )

        w("**Quality Checks:**")
        for label, passed in checks:
            icon = "PASS" if passed else "**FAIL**"
            w(f"- [{icon}] {label}")
        w("")

        # LLM reasoning
        if r.reasoning:
            w(f"**LLM Reasoning:** {r.reasoning}")
            w("")
        if r.strengths:
            w(f"**Strengths:** {'; '.join(r.strengths)}")
        if r.improvements:
            w(f"**Suggested Improvements:** {'; '.join(r.improvements)}")
        w("")
        w(f"*Generation time: {r.elapsed_seconds}s*")
        w("")
        w("---")
        w("")

    # ── Score Distribution ──
    w("## Score Distribution")
    w("")
    w("| Scenario | Composite | Formality | Vibe | Palette | Weather | Coherence | LLM |")
    w("|----------|-----------|-----------|------|---------|---------|-----------|-----|")
    for r in successful:
        w(
            f"| {r.scenario.id} | {r.composite_score:.3f} | {r.avg_formality_score:.3f} | "
            f"{r.avg_vibe_score:.3f} | {r.avg_palette_score:.3f} | {r.avg_weather_score:.3f} | "
            f"{r.coherence_score:.3f} | {r.outfit_score:.1f} |"
        )
    w("")

    # ── Failures ──
    if failed:
        w("## Failed Scenarios")
        w("")
        for r in failed:
            w(f"- **{r.scenario.name}**: {r.error}")
        w("")

    # ── Observations & Recommendations ──
    w("## Observations")
    w("")

    # Auto-generate observations
    if successful:
        # Accessory rate
        if acc_rate == 100:
            w(
                "- **Accessories:** 100% inclusion rate across all tested scenarios. "
                "The WEATHER_LAYER_RULES and ACCENT_INCLUSION_FLOOR changes are working as intended."
            )
        elif acc_rate >= 70:
            w(
                f"- **Accessories:** {acc_rate:.0f}% inclusion rate. Most scenarios get accessories, "
                f"but some miss. Check ACCENT_INCLUSION_FLOOR ({ACCENT_INCLUSION_FLOOR}) threshold."
            )
        else:
            w(f"- **Accessories:** Only {acc_rate:.0f}% inclusion rate. The accessory changes may need further tuning.")

        # Gender
        all_gender_clean = all(not r.gender_violations for r in successful)
        if all_gender_clean:
            w("- **Gender filtering:** No cross-gender violations detected in any scenario.")
        else:
            violators = [r.scenario.name for r in successful if r.gender_violations]
            w(
                f"- **Gender filtering:** Violations found in: {', '.join(violators)}. "
                f"Investigate excluded_item_ids pipeline."
            )

        # Coherence
        if layer_conflicts == 0:
            w(
                "- **Layer coherence:** No same-layer top conflicts. "
                "The layer-aware coherence check (Change 2) is preventing duplication."
            )
        else:
            w(
                f"- **Layer coherence:** {layer_conflicts} same-layer conflict(s) detected. "
                f"Review layer_position assignment in retrieval."
            )

        # Focal point
        fp_one = sum(1 for r in successful if r.statement_pieces == 1)
        w(
            f"- **Focal point:** {fp_one}/{len(successful)} outfits have exactly one statement piece "
            f"(eligible for +0.05 coherence bonus)."
        )

        # Weather inference
        weather_mismatches = [
            r for r in successful if r.scenario.expected_weather and r.inferred_weather != r.scenario.expected_weather
        ]
        if weather_mismatches:
            w(
                f"- **Weather inference:** {len(weather_mismatches)} mismatch(es): "
                + ", ".join(
                    f"{r.scenario.name} (expected {r.scenario.expected_weather}, got {r.inferred_weather})"
                    for r in weather_mismatches
                )
            )
        else:
            w("- **Weather inference:** All explicit weather expectations matched correctly.")

        # Dress track observation
        dress_scenarios = [r for r in successful if r.scenario.name == "womens_dress_formal"]
        if dress_scenarios:
            ds = dress_scenarios[0]
            if not ds.has_dress:
                w("")
                w("### Dress Track Note")
                w("")
                w(
                    "The formal dress scenario did not use the dress track. Investigation found the dress IS retrieved "
                    "and scored (composite ~0.61), but three compounding issues prevent it from winning consistently: "
                    "(1) the auto-anchor attaches a blazer as `outer` to the dress outfit, (2) the mock closet's "
                    "formal shoes (formality=5) combined with formal accessories (formality=9) trigger the "
                    "`formality_spread > 3` gate on ALL candidates including the dress outfit, "
                    "(3) after the 'all filtered' fallback to top-3 by composite, the dress outfit may not rank "
                    "in top 3 and `weighted_sample` adds non-determinism. This is partly a mock data issue "
                    "(shoe formality gap) and partly a design issue to address post-TestFlight with the mini "
                    "cross-product optimization for dress outfits."
                )

        # Subcategory observation
        w("")
        w("### Subcategory Filtering Note")
        w("")
        w(
            "The mock closet items have taxonomy *group* subcategories (`hands`, `waist`, `head`, `neck`, `other`) "
            "rather than *leaf* subcategories (`watch`, `belt`, `sunglasses`). This means Change 5's "
            "`accent_preferred_subcategories` filtering falls through to the soft fallback (full pool used) "
            "for all mock closet items. This is correct behavior — the soft fallback ensures no items are "
            "lost — but means weather-appropriate accessory *type* filtering is not exercised in this test. "
            "Items ingested through the normal CV pipeline with leaf subcategories will benefit from this filtering."
        )

        # Timing note
        w("")
        w("### Generation Timing Note")
        w("")
        w(
            "This branch (`accessories`) does NOT include the optimization work from the `optimize` branch "
            "(parallelized slot retrieval, gpt-4o-mini for inference calls, removed vision scoring call). "
            "The ~37s average generation time reflects the pre-optimization pipeline. After merging the "
            "optimize branch, expect ~11s average. Timing numbers in this report are not representative "
            "of production latency."
        )

    w("")
    return "\n".join(lines)


# ── Main ───────────────────────────────────────────────────────────────────


async def main():
    print("=" * 70)
    print("OUTFIT GENERATION QUALITY TEST SUITE")
    print(f"Scenarios: {len(SCENARIOS)} | Mock Closet: {MOCK_CLOSET_USER_ID}")
    print("=" * 70)
    print()

    results = []
    for i, scenario in enumerate(SCENARIOS, 1):
        print(f"[{i}/{len(SCENARIOS)}] {scenario.name}")
        result = await run_scenario(scenario)
        results.append(result)
        print()

    # Generate report
    print("=" * 70)
    print("Generating report...")
    report = generate_report(results)

    with open(REPORT_PATH, "w") as f:
        f.write(report)

    print(f"Report saved to: {REPORT_PATH}")
    print()

    # Print quick summary
    successful = [r for r in results if r.success]
    failed = [r for r in results if not r.success]
    acc_count = sum(1 for r in successful if r.has_accent)

    print("QUICK SUMMARY:")
    print(f"  Successful: {len(successful)}/{len(results)}")
    print(
        f"  Accessory rate: {acc_count}/{len(successful)} ({acc_count / len(successful) * 100:.0f}%)"
        if successful
        else "  No successful runs"
    )
    print(f"  Avg composite: {sum(r.composite_score for r in successful) / len(successful):.3f}" if successful else "")
    print(f"  Gender clean: {sum(1 for r in successful if not r.gender_violations)}/{len(successful)}")
    if failed:
        print(f"  FAILED: {', '.join(r.scenario.name for r in failed)}")


if __name__ == "__main__":
    asyncio.run(main())
