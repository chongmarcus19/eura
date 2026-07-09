"""
Closet Gap Analysis for Mira.

Analyzes user's wardrobe to identify gaps and provide shopping recommendations
across multiple dimensions: category coverage, color diversity, occasion readiness,
item versatility, usage patterns, and seasonal coverage.

NOT WIRED. Retained as a candidate structured-gap input to need_generator's gap
origin. Do not delete; do not assume live.

No production code imports this module. The routes that used it were deleted in
Cleanup #2 (GET /closet/gaps, /gaps/enriched, /orphans, /seasonal-suggestions,
POST /closet/integration-score, and GET /closet/compatibility/orphans, which was
`get_orphan_details`' only caller). The mart's gap detection is an LLM step over
free text in need_generator, which never imported this module.

`get_seasonal_suggestions` is imported by tests/test_user_scenarios.py, and by
nothing else. That is the module's only remaining importer of any kind.

Note the direction of the dependency: this module imports
`services.compatibility.get_orphan_items`, which IS live — coaching reads the
compatibility graph in-process via chat_handlers._handle_fashion_question. This
module being dead says nothing about that one.
"""

import logging
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

# Warmth thresholds for seasonal archive/surface suggestions (scale 1-10)
LIGHTWEIGHT_THRESHOLD = 3  # ≤ this → lightweight / cool-weather item
HEAVY_THRESHOLD = 7  # ≥ this → heavy / warm-weather item


class ClosetGapAnalyzer:
    """
    Analyzes closet for gaps and generates shopping recommendations.

    Gap Analysis Dimensions:
    1. Category Coverage - Missing essential item types
    2. Color Diversity - Underrepresented colors vs. style preferences
    3. Occasion Readiness - Can't dress for specific formality levels
    4. Versatility - Items with low outfit combination potential
    5. Usage Patterns - High-wear items needing backup
    6. Seasonal Coverage - Weather/season gaps
    7. Layer Coverage - Missing layering positions for outfit composition
    """

    # =============================================================================
    # HIERARCHICAL BENCHMARKS (Category → Subcategory → Count)
    # =============================================================================

    # Male wardrobe benchmarks (simpler, fewer categories)
    SUBCATEGORY_BENCHMARKS_MALE = {
        "top": {
            "outerwear": 2,  # Blazer/jacket for professional settings
            "shirts": 4,  # Dress shirts and casual button-downs
            "tees": 3,  # Basic t-shirts
            "tanks": 1,  # Optional: athletic/summer
            "knitwear": 2,  # Sweaters/hoodies
        },
        "pants": {
            "formal": 2,  # Dress pants for work
            "casual": 3,  # Jeans and chinos
            "athletic": 2,  # Joggers/sweatpants
            "shorts": 2,  # Summer essential
        },
        "shoes": {
            "athletic": 2,  # Sneakers/running shoes
            "casual": 2,  # Everyday shoes
            "formal": 1,  # Dress shoes
            "boots": 1,  # Optional
        },
        "accessories": 1,  # Basic accessories (not subcategorized)
    }

    # Female wardrobe benchmarks (more complex, more variety needed)
    SUBCATEGORY_BENCHMARKS_FEMALE = {
        "top": {
            "outerwear": 3,  # More variety: blazer, casual jacket, coat
            "shirts": 5,  # Blouses and dress shirts
            "tees": 3,  # Basic t-shirts
            "tanks": 2,  # Tank tops for layering
            "knitwear": 3,  # Sweaters/cardigans
        },
        "pants": {
            "formal": 2,  # Dress pants
            "casual": 3,  # Jeans and casual pants
            "athletic": 2,  # Leggings/joggers
            "shorts": 2,  # Various styles
        },
        "dress": {
            "casual": 2,  # Sundresses, casual dresses
            "formal": 2,  # Cocktail/evening dresses
            "work": 2,  # Professional dresses
        },
        "skirt": {
            "casual": 2,  # Casual skirts
            "formal": 1,  # Pencil skirts
        },
        "shoes": {
            "athletic": 2,  # Sneakers
            "casual": 3,  # More variety needed
            "formal": 2,  # Heels/dress shoes
            "boots": 2,  # Ankle and taller boots
        },
        "accessories": 5,  # More accessories for variety (not subcategorized)
        "bag": 3,  # Handbags, casual bags, work bag (not subcategorized)
    }

    # Neutral/default benchmarks
    SUBCATEGORY_BENCHMARKS = {
        "top": {"outerwear": 2, "shirts": 4, "tees": 3, "tanks": 1, "knitwear": 2},
        "pants": {"formal": 2, "casual": 3, "athletic": 2, "shorts": 2},
        "dress": {"casual": 1, "formal": 1, "work": 1},
        "shoes": {"athletic": 2, "casual": 2, "formal": 1, "boots": 1},
        "accessories": 3,  # Not subcategorized
        "bag": 2,  # Not subcategorized
    }

    # Essential basics every closet should have
    ESSENTIAL_BASICS = {
        "tops": ["white t-shirt", "black t-shirt", "neutral top"],
        "top": ["white t-shirt", "black top", "button-down"],
        "bottoms": ["jeans", "black pants", "neutral pants"],
        "pants": ["jeans", "black pants", "khakis"],
        "shoes": ["sneakers", "dress shoes", "boots"],
    }

    # Color coverage benchmarks
    ESSENTIAL_NEUTRALS = ["black", "white", "gray", "grey", "beige", "navy", "brown"]
    MIN_NEUTRAL_COUNT = 3  # At least 3 neutral items

    # Formality-based occasion mapping
    FORMALITY_OCCASIONS = {
        "athletic": (1, 3),  # 1-3: gym, lounge, home
        "casual": (3, 5),  # 3-5: errands, weekend, everyday
        "smart_casual": (5, 7),  # 5-7: brunch, date, nice dinner
        "professional": (7, 9),  # 7-9: work, business, office
        "formal": (9, 11),  # 9-10: weddings, black tie, gala
    }

    # Occasion importance weights (for prioritization)
    OCCASION_WEIGHTS = {
        "casual": 1.0,  # Everyone needs casual
        "smart_casual": 0.8,  # Most people need this
        "professional": 0.9,  # High priority for working professionals
        "formal": 0.4,  # Lower priority (less frequent)
        "athletic": 0.6,  # Medium priority
    }

    def analyze_closet_gaps(
        self, user_id: str, db: Any, style_dna: dict | None = None, user_preferences: dict | None = None
    ) -> dict[str, Any]:
        """
        Comprehensive closet gap analysis.

        Args:
            user_id: User ID
            db: ClosetDatabase instance
            style_dna: Optional user style DNA (color preferences, etc.)
            user_preferences: Optional user preferences (lifestyle, gender, etc.)

        Returns:
            {
                "overallScore": 0-100,
                "summary": "Brief overview",
                "gaps": [{"type": "...", "severity": "...", ...}],
                "strengths": ["What's working well"],
                "nextPurchases": ["Top 5 recommendations"],
                "stats": {"category breakdown, formality range, etc."}
            }
        """
        logger.info(f"[ClosetGapAnalysis] Starting analysis for user {user_id[:8]}...")

        # Get gender from user preferences to adjust benchmarks
        gender = user_preferences.get("gender", "neutral") if user_preferences else "neutral"

        # Select appropriate benchmarks based on gender
        if gender.lower() in ["female", "woman", "f"]:
            benchmarks = self.SUBCATEGORY_BENCHMARKS_FEMALE
        elif gender.lower() in ["male", "man", "m"]:
            benchmarks = self.SUBCATEGORY_BENCHMARKS_MALE
        else:
            benchmarks = self.SUBCATEGORY_BENCHMARKS

        logger.debug(f"[ClosetGapAnalysis] Using {gender} benchmarks with subcategories")

        # Get all active items
        items = db.get_user_items(user_id, lifecycle_states=["ACTIVE"])
        logger.info(f"[ClosetGapAnalysis] Found {len(items)} active items")

        if len(items) == 0:
            return self._empty_closet_response()

        # Run all gap analysis dimensions
        gaps = []

        # 1. Category Coverage
        category_gaps = self._analyze_category_coverage(items, benchmarks)
        gaps.extend(category_gaps)

        # 2. Color Diversity
        color_gaps = self._analyze_color_diversity(items, style_dna)
        gaps.extend(color_gaps)

        # 3. Occasion Readiness (from formality)
        occasion_gaps = self._analyze_occasion_readiness(items, user_preferences)
        gaps.extend(occasion_gaps)

        # 4. Versatility
        versatility_gaps = self._analyze_versatility(items, db, user_id)
        gaps.extend(versatility_gaps)

        # 5. Usage Patterns
        usage_gaps = self._analyze_usage_patterns(items)
        gaps.extend(usage_gaps)

        # 6. Seasonal Coverage
        seasonal_gaps = self._analyze_seasonal_coverage(items)
        gaps.extend(seasonal_gaps)

        # 7. Layer Coverage
        layer_gaps = self._analyze_layer_coverage(items)
        gaps.extend(layer_gaps)

        # 8. Item Connectivity (orphan detection via graph)
        connectivity_gaps = self._analyze_item_connectivity(items, db, user_id)
        gaps.extend(connectivity_gaps)

        # Sort by priority score
        gaps = sorted(gaps, key=lambda g: g.get("priorityScore", 0), reverse=True)

        # Calculate overall score
        overall_score = self._calculate_overall_score(items, gaps)

        # Generate summary
        summary = self._generate_summary(gaps, overall_score)

        # Identify strengths
        strengths = self._identify_strengths(items, gaps)

        # Top purchase recommendations
        next_purchases = self._generate_purchase_recommendations(gaps[:5])

        # Statistics
        stats = self._calculate_stats(items)

        logger.info(f"[ClosetGapAnalysis] Found {len(gaps)} gaps, score: {overall_score}")

        return {
            "overallScore": overall_score,
            "summary": summary,
            "gaps": gaps[:10],  # Top 10 gaps
            "strengths": strengths,
            "nextPurchases": next_purchases,
            "stats": stats,
        }

    def _analyze_category_coverage(self, items: list[dict], benchmarks: dict[str, Any]) -> list[dict]:
        """
        Check if user has enough items in each category and subcategory.
        Now supports hierarchical benchmarks: category → subcategory → count
        """
        gaps = []

        # Count items by category and subcategory
        category_subcategory_counts = {}
        for item in items:
            category = (item.get("category") or "").lower()
            subcategory = (item.get("subcategory") or "uncategorized").lower()

            if not category:
                continue

            if category not in category_subcategory_counts:
                category_subcategory_counts[category] = Counter()
            category_subcategory_counts[category][subcategory] += 1

        logger.debug(f"[CategoryCoverage] Hierarchical counts: {dict(category_subcategory_counts)}")

        # Check each category in benchmarks
        for category, category_benchmark in benchmarks.items():
            # Handle both flat (int) and hierarchical (dict) benchmarks
            if isinstance(category_benchmark, int):
                # Flat benchmark: just count total items in category
                total_count = sum(category_subcategory_counts.get(category, {}).values())

                if total_count < category_benchmark:
                    deficit = category_benchmark - total_count
                    severity = (
                        "high" if total_count == 0 else "medium" if total_count < category_benchmark / 2 else "low"
                    )

                    gaps.append(
                        {
                            "type": "category",
                            "category": category,
                            "severity": severity,
                            "description": f"Only {total_count} {category} - need {deficit} more for variety",
                            "recommendations": self._get_category_recommendations(category, deficit),
                            "impact": f"Limited {category} options restrict outfit choices",
                            "priorityScore": (deficit * 10) + (20 if total_count == 0 else 0),
                            "currentCount": total_count,
                            "targetCount": category_benchmark,
                        }
                    )

            elif isinstance(category_benchmark, dict):
                # Hierarchical benchmark: check each subcategory
                subcategory_counts = category_subcategory_counts.get(category, {})

                for subcategory, benchmark_count in category_benchmark.items():
                    current_count = subcategory_counts.get(subcategory, 0)

                    if current_count < benchmark_count:
                        deficit = benchmark_count - current_count
                        severity = (
                            "high" if current_count == 0 else "medium" if current_count < benchmark_count / 2 else "low"
                        )

                        gaps.append(
                            {
                                "type": "subcategory",
                                "category": category,
                                "subcategory": subcategory,
                                "severity": severity,
                                "description": f"Only {current_count} {subcategory} ({category}) - need {deficit} more",
                                "recommendations": self._get_subcategory_recommendations(
                                    category, subcategory, deficit
                                ),
                                "impact": f"Missing {subcategory} limits outfit versatility",
                                "priorityScore": (deficit * 10) + (20 if current_count == 0 else 0),
                                "currentCount": current_count,
                                "targetCount": benchmark_count,
                            }
                        )

        return gaps

    def _analyze_color_diversity(self, items: list[dict], style_dna: dict | None) -> list[dict]:
        """Check color coverage and diversity."""
        gaps = []
        colors = [item.get("color", "").lower() for item in items if item.get("color")]
        color_counts = Counter(colors)

        logger.debug(f"[ColorDiversity] Colors: {dict(color_counts)}")

        # Check neutral coverage
        neutral_count = sum(color_counts.get(n, 0) for n in self.ESSENTIAL_NEUTRALS)
        if neutral_count < self.MIN_NEUTRAL_COUNT:
            missing_neutrals = [n for n in self.ESSENTIAL_NEUTRALS[:5] if color_counts.get(n, 0) == 0]
            gaps.append(
                {
                    "type": "color",
                    "category": "neutrals",
                    "severity": "high" if neutral_count == 0 else "medium",
                    "description": f"Only {neutral_count} neutral items - foundation of versatile wardrobe",
                    "recommendations": [f"{color} item" for color in missing_neutrals[:3]],
                    "impact": "Hard to mix and match without neutral basics",
                    "priorityScore": 75,
                    "currentCount": neutral_count,
                    "targetCount": self.MIN_NEUTRAL_COUNT,
                }
            )

        # Check if style DNA has color preferences
        if style_dna and "colorPreferences" in style_dna:
            preferred_palette = style_dna["colorPreferences"].get("palette", [])
            if preferred_palette:
                missing_preferred = [c for c in preferred_palette[:5] if color_counts.get(c.lower(), 0) == 0]
                if missing_preferred:
                    gaps.append(
                        {
                            "type": "color",
                            "category": "palette",
                            "severity": "medium",
                            "description": f"Your style preferences include {', '.join(missing_preferred[:3])} but closet has none",
                            "recommendations": [f"{color} top or accessory" for color in missing_preferred[:3]],
                            "impact": "Missing colors that match your personal style",
                            "priorityScore": 60,
                            "missingColors": missing_preferred[:3],
                        }
                    )

        # Check for over-concentration (one color dominates)
        if color_counts:
            max_color, max_count = color_counts.most_common(1)[0]
            if max_count > len(items) * 0.5 and len(items) > 5:  # Over 50% one color
                gaps.append(
                    {
                        "type": "color",
                        "category": "diversity",
                        "severity": "low",
                        "description": f"Closet is {int(max_count / len(items) * 100)}% {max_color} - consider diversifying",
                        "recommendations": [f"items in {c}" for c in self.ESSENTIAL_NEUTRALS[:3] if c != max_color],
                        "impact": "Limited color variety makes styling repetitive",
                        "priorityScore": 35,
                        "dominantColor": max_color,
                    }
                )

        return gaps

    def _analyze_occasion_readiness(self, items: list[dict], user_preferences: dict | None) -> list[dict]:
        """Check if user can dress for different occasions (inferred from formality)."""
        gaps = []

        # Extract formality levels from items
        formality_levels = []
        for item in items:
            semantic = item.get("semantic_data", {})
            formality = semantic.get("formality")
            if formality is not None:
                formality_levels.append(formality)

        if not formality_levels:
            # No formality data - can't analyze
            logger.warning("[OccasionReadiness] No formality data in items")
            return gaps

        logger.debug(f"[OccasionReadiness] Formality range: {min(formality_levels)}-{max(formality_levels)}")

        # Check coverage for each occasion type
        lifestyle = user_preferences.get("lifestyle", "general") if user_preferences else "general"

        for occasion, (min_form, max_form) in self.FORMALITY_OCCASIONS.items():
            # Count items in this formality range (inclusive on both ends)
            items_in_range = [f for f in formality_levels if min_form <= f <= max_form]

            # Determine if this occasion is needed based on lifestyle
            is_needed = self._is_occasion_needed(occasion, lifestyle)

            if is_needed and len(items_in_range) < 2:  # Need at least 2 items per occasion
                severity = "high" if len(items_in_range) == 0 else "medium"

                # Get specific recommendations for this formality level
                recommendations = self._get_occasion_recommendations(occasion)

                weight = self.OCCASION_WEIGHTS.get(occasion, 0.5)
                priority = int(70 * weight) + (15 if severity == "high" else 0)

                gaps.append(
                    {
                        "type": "occasion",
                        "category": occasion,
                        "severity": severity,
                        "description": f"No items for {occasion.replace('_', ' ')} occasions (formality {min_form}-{max_form})",
                        "recommendations": recommendations,
                        "impact": f"Can't dress appropriately for {occasion.replace('_', ' ')} events",
                        "priorityScore": priority,
                        "formalityRange": [min_form, max_form],
                        "currentCount": len(items_in_range),
                        "targetCount": 2,
                    }
                )

        return gaps

    def _analyze_versatility(self, items: list[dict], db: Any, user_id: str) -> list[dict]:
        """Analyze item versatility based on outfit appearances."""
        gaps = []

        try:
            # Get user's outfits
            outfits = db.get_user_outfits(user_id, limit=100)

            if len(outfits) < 5:
                # Not enough outfit data to analyze
                logger.info("[Versatility] Insufficient outfit data for analysis")
                return gaps

            # Count appearances per item (use item_ids already returned by get_user_outfits)
            item_appearances = Counter()
            for outfit in outfits:
                for item_id in outfit.get("item_ids") or []:
                    item_appearances[str(item_id)] += 1

            # Calculate versatility by category
            category_versatility = {}
            for item in items:
                cat = item.get("category", "unknown").lower()
                item_id = str(item["item_id"])
                appearances = item_appearances.get(item_id, 0)

                if cat not in category_versatility:
                    category_versatility[cat] = []
                category_versatility[cat].append(appearances)

            # Find low-versatility categories
            for category, appearance_counts in category_versatility.items():
                if len(appearance_counts) >= 2:  # Only analyze if category has multiple items
                    avg_appearances = sum(appearance_counts) / len(appearance_counts)
                    max_possible = len(outfits)
                    versatility_score = avg_appearances / max_possible if max_possible > 0 else 0

                    if versatility_score < 0.3 and len(appearance_counts) < 5:
                        gaps.append(
                            {
                                "type": "versatility",
                                "category": category,
                                "severity": "medium",
                                "description": f"{category.capitalize()} items rarely used in outfits - need more versatile options",
                                "recommendations": [f"versatile {category} that matches multiple items"],
                                "impact": "Low versatility limits outfit combinations",
                                "priorityScore": 55,
                                "versatilityScore": round(versatility_score, 2),
                                "avgAppearances": round(avg_appearances, 1),
                            }
                        )

        except Exception as e:
            logger.error(f"[Versatility] Analysis failed: {e}")

        return gaps

    def _analyze_usage_patterns(self, items: list[dict]) -> list[dict]:
        """Analyze wear patterns to identify backup needs and neglected items."""
        gaps = []

        # Separate high-use and neglected items
        high_use_items = []
        neglected_items = []

        cutoff_date = datetime.now() - timedelta(days=90)  # 90 days ago

        for item in items:
            wear_count = item.get("wear_count", 0) or 0
            last_worn = item.get("last_worn_date")
            created_at = item.get("created_at")

            # High use = worn 10+ times
            if wear_count >= 10:
                high_use_items.append(item)

            # Neglected = never worn and exists for 60+ days
            if wear_count == 0 and created_at:
                if isinstance(created_at, str):
                    created_at = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
                if (datetime.now(created_at.tzinfo) - created_at).days > 60:
                    neglected_items.append(item)

        logger.debug(f"[UsagePatterns] High-use: {len(high_use_items)}, Neglected: {len(neglected_items)}")

        # Check if high-use categories need backup
        if high_use_items:
            category_high_use = Counter(item.get("category", "unknown").lower() for item in high_use_items)
            for category, count in category_high_use.items():
                total_in_category = sum(1 for i in items if i.get("category", "").lower() == category)

                if count >= total_in_category * 0.7 and total_in_category < 4:  # Most items heavily used
                    gaps.append(
                        {
                            "type": "usage",
                            "category": category,
                            "severity": "medium",
                            "description": f"{count} of {total_in_category} {category} heavily worn - need backup options",
                            "recommendations": [f"alternative {category} item"],
                            "impact": "Heavy rotation on limited items causes faster wear",
                            "priorityScore": 60,
                            "highUseCount": count,
                            "totalCount": total_in_category,
                        }
                    )

        # Check for excessive neglected items
        if len(neglected_items) > len(items) * 0.3 and len(items) >= 10:  # >30% never worn
            gaps.append(
                {
                    "type": "usage",
                    "category": "alignment",
                    "severity": "low",
                    "description": f"{len(neglected_items)} items ({int(len(neglected_items) / len(items) * 100)}%) never worn - may not match your style",
                    "recommendations": ["Review and consider donating unused items"],
                    "impact": "Closet clutter with items that don't fit your lifestyle",
                    "priorityScore": 30,
                    "neglectedCount": len(neglected_items),
                    "totalCount": len(items),
                }
            )

        return gaps

    def _analyze_seasonal_coverage(self, items: list[dict]) -> list[dict]:
        """Check seasonal and weather coverage."""
        gaps = []

        # Extract seasons from items
        item_seasons = []
        for item in items:
            season = (item.get("season") or "").lower()
            semantic_seasonality = ((item.get("semantic_data") or {}).get("seasonality") or "").lower()

            # Use semantic_data.seasonality as primary source
            if semantic_seasonality and semantic_seasonality != "unknown":
                item_seasons.append(semantic_seasonality)
            elif season and season != "unknown":
                item_seasons.append(season)

        if not item_seasons:
            logger.warning("[SeasonalCoverage] No seasonal data in items")
            return gaps

        season_counts = Counter(item_seasons)
        logger.debug(f"[SeasonalCoverage] Seasons: {dict(season_counts)}")

        # Check each season
        required_seasons = ["summer", "winter", "fall", "spring"]
        for season in required_seasons:
            # Count items for this season (including all-season)
            season_items = season_counts.get(season, 0)
            all_season_items = season_counts.get("all-season", 0) + season_counts.get("all season", 0)
            total_season = season_items + (all_season_items // 4)  # Distribute all-season across seasons

            if total_season < 2:  # Need at least 2 items per season
                severity = "medium" if season in ["winter", "summer"] else "low"

                recommendations = self._get_seasonal_recommendations(season)

                gaps.append(
                    {
                        "type": "seasonal",
                        "category": season,
                        "severity": severity,
                        "description": f"Limited {season} clothing - only {total_season} items",
                        "recommendations": recommendations,
                        "impact": f"Unprepared for {season} weather",
                        "priorityScore": 50 if season in ["winter", "summer"] else 35,
                        "season": season,
                        "currentCount": total_season,
                        "targetCount": 2,
                    }
                )

        return gaps

    # Minimum items per layer position for a functional wardrobe
    LAYER_BENCHMARKS = {
        "base": 3,  # t-shirts, shirts — most-used layer
        "bottom": 3,  # pants, jeans, shorts
        "feet": 2,  # sneakers, dress shoes
        "outer": 1,  # jacket or coat — needed for cool/cold weather
        "mid": 1,  # sweater, hoodie, cardigan — needed for cool/cold
    }

    LAYER_RECOMMENDATIONS = {
        "under": ["thermal top", "undershirt", "base layer tank"],
        "base": ["white t-shirt", "button-down shirt", "polo shirt"],
        "mid": ["crewneck sweater", "hoodie", "cardigan"],
        "outer": ["casual jacket", "blazer", "lightweight coat"],
        "bottom": ["dark jeans", "khaki chinos", "casual pants"],
        "feet": ["white sneakers", "dress shoes", "casual boots"],
        "accent": ["scarf", "belt", "watch"],
        "full": ["casual dress", "jumpsuit"],
    }

    LAYER_LABELS = {
        "under": "under-layer (thermals, tanks)",
        "base": "base-layer (tees, shirts)",
        "mid": "mid-layer (sweaters, hoodies)",
        "outer": "outer-layer (jackets, coats)",
        "bottom": "bottom (pants, jeans)",
        "feet": "footwear",
        "accent": "accessories",
        "full": "full-body (dresses)",
    }

    def _analyze_item_connectivity(self, items: list[dict], db: Any, user_id: str) -> list[dict]:
        """
        Identify items with no strong compatible partners in the compatibility graph.
        Items below the orphan threshold rarely appear in generated outfits.

        Requires the graph to be populated; silently skips if no edges exist yet.
        """
        gaps = []
        try:
            from services.compatibility import get_orphan_items

            orphan_ids = get_orphan_items(user_id=user_id, db=db, threshold=0.3)
            if len(orphan_ids) >= 3:
                gaps.append(
                    {
                        "type": "compatibility",
                        "category": "orphan_items",
                        "severity": "medium",
                        "description": (
                            f"{len(orphan_ids)} item{'s' if len(orphan_ids) != 1 else ''} "
                            "don't pair well with anything in your closet"
                        ),
                        "recommendations": ["Consider items that bridge style gaps"],
                        "impact": "These items rarely appear in generated outfits",
                        "priorityScore": 50,
                        "currentCount": len(orphan_ids),
                        "targetCount": 0,
                        "orphanItemIds": orphan_ids,
                    }
                )
        except Exception as e:
            logger.debug(f"[ClosetGapAnalysis] Orphan detection skipped: {e}")
        return gaps

    def _analyze_layer_coverage(self, items: list[dict]) -> list[dict]:
        """Check if user has adequate items for each layering position."""
        gaps = []

        layer_counts = Counter(item.get("layer_position") for item in items if item.get("layer_position"))

        for layer, min_count in self.LAYER_BENCHMARKS.items():
            current = layer_counts.get(layer, 0)
            if current >= min_count:
                continue

            deficit = min_count - current
            label = self.LAYER_LABELS.get(layer, layer)

            # outer/mid with 0 items = high severity (blocks cool/cold outfits)
            if layer in ("outer", "mid") and current == 0:
                severity = "high"
                priority = 65
                impact = "Cannot build layered outfits for cool or cold weather"
            elif current == 0:
                severity = "medium"
                priority = 55
                impact = f"Missing {label} items limits outfit options"
            else:
                severity = "low"
                priority = 40
                impact = f"Limited {label} variety"

            recs = self.LAYER_RECOMMENDATIONS.get(layer, [f"{layer} item"])

            gaps.append(
                {
                    "type": "layer",
                    "category": layer,
                    "severity": severity,
                    "description": f"{'No' if current == 0 else f'Only {current}'} {label} items — need {deficit} more",
                    "recommendations": recs[:deficit],
                    "impact": impact,
                    "priorityScore": priority,
                    "currentCount": current,
                    "targetCount": min_count,
                }
            )

        return gaps

    def _calculate_overall_score(self, items: list[dict], gaps: list[dict]) -> int:
        """Calculate 0-100 score of closet completeness."""
        base_score = 100

        # Deduct points for each gap with diminishing impact
        total_deduction = 0
        severity_costs = {"high": 8, "medium": 5, "low": 2}
        for i, gap in enumerate(gaps):
            severity = gap.get("severity", "low")
            cost = severity_costs.get(severity, 2)
            # Each subsequent gap of same severity costs slightly less
            cost = max(1, cost - (i // 4))
            total_deduction += cost

        # Cap total deductions at 70 — a real closet should never score 0
        total_deduction = min(total_deduction, 70)
        base_score -= total_deduction

        # Bonus for having many items (check larger thresholds first)
        if len(items) >= 50:
            base_score += 10
        elif len(items) >= 30:
            base_score += 5

        return max(0, min(100, base_score))

    def _generate_summary(self, gaps: list[dict], overall_score: int) -> str:
        """Generate human-readable summary."""
        if overall_score >= 85:
            return "Your closet is well-rounded with good variety and coverage!"
        elif overall_score >= 70:
            top_gap = gaps[0] if gaps else None
            if top_gap:
                return f"Your closet is solid, but could use {top_gap['description'].lower()}"
            return "Your closet has good coverage with minor gaps"
        elif overall_score >= 50:
            gap_types = list(set(g["type"] for g in gaps[:3]))
            gap_str = ", ".join(gap_types)
            return f"Your closet needs attention in {gap_str} areas"
        else:
            return "Your closet has significant gaps across multiple areas"

    def _identify_strengths(self, items: list[dict], gaps: list[dict]) -> list[str]:
        """Identify what's working well."""
        strengths = []

        # Count by category and subcategory
        category_counts = Counter(item.get("category", "").lower() for item in items if item.get("category"))
        category_subcategory_counts = {}
        for item in items:
            category = (item.get("category") or "").lower()
            subcategory = (item.get("subcategory") or "").lower()
            if category and subcategory:
                if category not in category_subcategory_counts:
                    category_subcategory_counts[category] = Counter()
                category_subcategory_counts[category][subcategory] += 1

        # Check categories with good variety (>= 3 different subcategories)
        for category, subcategories in category_subcategory_counts.items():
            if len(subcategories) >= 3:
                strengths.append(f"Great {category} variety ({len(subcategories)} types)")

        # Check formality coverage
        formality_levels = [item.get("formality") for item in items if item.get("formality")]
        if formality_levels and len(formality_levels) > 5:
            if max(formality_levels) - min(formality_levels) >= 5:
                strengths.append("Wide formality range (casual to formal)")

        # Check color diversity
        colors = [item.get("color", "").lower() for item in items if item.get("color")]
        unique_colors = len(set(colors))
        if unique_colors >= 6:
            strengths.append(f"Good color diversity ({unique_colors} colors)")

        # Check layer position diversity
        layer_positions = set(item.get("layer_position") for item in items if item.get("layer_position"))
        if len(layer_positions) >= 4:
            strengths.append(f"Good layering variety ({len(layer_positions)} layer positions)")

        return strengths[:3]  # Top 3 strengths

    def _generate_purchase_recommendations(self, top_gaps: list[dict]) -> list[str]:
        """Generate specific purchase suggestions from top gaps."""
        recommendations = []
        seen = set()

        for gap in top_gaps:
            gap_recs = gap.get("recommendations", [])
            for rec in gap_recs:
                if rec not in seen:
                    # Add context from gap type
                    context = ""
                    if gap["type"] == "occasion":
                        context = f" ({gap['category'].replace('_', ' ')} occasions)"
                    elif gap["type"] == "versatility":
                        context = " (increases outfit variety)"
                    elif gap["type"] == "layer":
                        context = f" (fills {gap['category']} layer gap)"
                    elif gap["type"] == "category":
                        context = f" (essential {gap['category']})"

                    recommendations.append(f"{rec.capitalize()}{context}")
                    seen.add(rec)

                    if len(recommendations) >= 5:
                        break
            if len(recommendations) >= 5:
                break

        return recommendations

    def _calculate_stats(self, items: list[dict]) -> dict[str, Any]:
        """Calculate closet statistics."""
        category_counts = Counter(item.get("category", "unknown").lower() for item in items)
        color_counts = Counter(item.get("color", "unknown").lower() for item in items if item.get("color"))

        # Formality range
        formality_levels = [
            item.get("semantic_data", {}).get("formality")
            for item in items
            if item.get("semantic_data", {}).get("formality") is not None
        ]
        formality_range = [min(formality_levels), max(formality_levels)] if formality_levels else [0, 0]

        # Occasion coverage (inferred from formality)
        occasions_covered = []
        for occasion, (min_form, max_form) in self.FORMALITY_OCCASIONS.items():
            if any(min_form <= f < max_form for f in formality_levels):
                occasions_covered.append(occasion)

        # Layer position breakdown
        layer_counts = Counter(item.get("layer_position", "unknown") for item in items)

        return {
            "totalItems": len(items),
            "categoryBreakdown": dict(category_counts.most_common()),
            "layerBreakdown": dict(layer_counts.most_common()),
            "colorBreakdown": dict(color_counts.most_common(10)),
            "formalityRange": formality_range,
            "occasionsCovered": occasions_covered,
            "averageWearCount": round(sum(i.get("wear_count", 0) or 0 for i in items) / len(items), 1) if items else 0,
        }

    # Helper methods

    def _is_occasion_needed(self, occasion: str, lifestyle: str) -> bool:
        """Determine if an occasion is relevant for user's lifestyle."""
        if lifestyle == "professional":
            # Need all occasions
            return True
        elif lifestyle == "student":
            # Skip formal, prioritize casual
            return occasion != "formal"
        elif lifestyle == "creative":
            # Skip professional, prioritize casual and smart_casual
            return occasion != "professional"
        else:
            # General: all occasions at medium priority
            return True

    def _get_category_recommendations(self, category: str, count: int) -> list[str]:
        """Get specific recommendations for a category."""
        basics = self.ESSENTIAL_BASICS.get(category, [])
        if basics:
            return basics[:count]
        return [f"{category} item"] * min(count, 3)

    def _get_subcategory_recommendations(self, category: str, subcategory: str, count: int) -> list[str]:
        """Get specific recommendations for a category/subcategory combination."""
        recommendations_map = {
            "top": {
                "outerwear": ["blazer", "casual jacket", "cardigan"],
                "shirts": ["white dress shirt", "blue button-down", "casual shirt"],
                "tees": ["white t-shirt", "black t-shirt", "gray t-shirt"],
                "tanks": ["basic tank top", "athletic tank"],
                "knitwear": ["crewneck sweater", "hoodie", "cardigan"],
            },
            "pants": {
                "formal": ["black dress pants", "navy slacks", "charcoal trousers"],
                "casual": ["dark jeans", "khaki chinos", "blue jeans"],
                "athletic": ["black joggers", "sweatpants", "leggings"],
                "shorts": ["chino shorts", "athletic shorts", "denim shorts"],
            },
            "dress": {
                "casual": ["sundress", "maxi dress", "t-shirt dress"],
                "formal": ["little black dress", "cocktail dress", "evening gown"],
                "work": ["sheath dress", "shift dress", "wrap dress"],
            },
            "skirt": {
                "casual": ["denim skirt", "midi skirt", "maxi skirt"],
                "formal": ["pencil skirt", "a-line skirt", "pleated skirt"],
            },
            "shoes": {
                "athletic": ["white sneakers", "running shoes", "trainers"],
                "casual": ["loafers", "slip-ons", "sandals"],
                "formal": ["dress shoes", "heels", "oxfords"],
                "boots": ["ankle boots", "chelsea boots", "knee-high boots"],
            },
        }

        if category in recommendations_map and subcategory in recommendations_map[category]:
            items = recommendations_map[category][subcategory]
            return items[:count]

        return [f"{subcategory} {category}"] * min(count, 3)

    def _get_occasion_recommendations(self, occasion: str) -> list[str]:
        """Get recommendations for specific occasions."""
        occasion_items = {
            "professional": ["blazer", "dress pants", "button-down shirt"],
            "formal": ["dress", "suit", "dress shoes"],
            "smart_casual": ["nice jeans", "polo shirt", "loafers"],
            "casual": ["t-shirt", "jeans", "sneakers"],
            "athletic": ["joggers", "athletic top", "training shoes"],
        }
        return occasion_items.get(occasion, [f"{occasion} clothing"])

    def _get_seasonal_recommendations(self, season: str) -> list[str]:
        """Get seasonal item recommendations."""
        seasonal_items = {
            "winter": ["warm coat", "sweater", "boots"],
            "summer": ["light top", "shorts", "sandals"],
            "spring": ["light jacket", "transitional top"],
            "fall": ["jacket", "long sleeve top", "boots"],
        }
        return seasonal_items.get(season, [f"{season} clothing"])

    def _empty_closet_response(self) -> dict[str, Any]:
        """Response for empty closet."""
        return {
            "overallScore": 0,
            "summary": "Your closet is empty - start by adding essential basics",
            "gaps": [
                {
                    "type": "category",
                    "category": "all",
                    "severity": "high",
                    "description": "No items in closet",
                    "recommendations": ["white t-shirt", "black pants", "jeans", "sneakers"],
                    "impact": "Cannot create any outfits",
                    "priorityScore": 100,
                }
            ],
            "strengths": [],
            "nextPurchases": ["White t-shirt", "Black pants", "Jeans", "Versatile sneakers", "Neutral jacket"],
            "stats": {
                "totalItems": 0,
                "categoryBreakdown": {},
                "colorBreakdown": {},
                "formalityRange": [0, 0],
                "occasionsCovered": [],
                "averageWearCount": 0,
            },
        }


# =============================================================================
# MODULE-LEVEL HELPERS
# =============================================================================


def get_orphan_details(user_id: str, db: Any) -> list[dict]:
    """
    Get orphan items with context for Eura to communicate proactively.

    Returns each orphan with the layer that has the weakest compatibility
    and a natural-language suggestion for what item would unlock it.

    Requires:
        - services.compatibility.get_orphan_items
        - db.get_item_layer_connectivity(item_id, user_id) -> Dict[layer, avg_score]
        - db.get_user_items(user_id) keyed by item_id for metadata lookup

    Returns:
        List of dicts with keys: item, weakest_connection, suggestion, potential_outfits
    """
    try:
        from services.compatibility import get_orphan_items

        orphan_ids = get_orphan_items(user_id=user_id, db=db, threshold=0.3)
    except Exception as e:
        logger.warning(f"[get_orphan_details] Could not fetch orphan ids: {e}")
        return []

    if not orphan_ids:
        return []

    # Build a lookup dict for item metadata
    try:
        all_items = db.get_user_items(user_id, lifecycle_states=["ACTIVE"])
        item_meta = {str(i["item_id"]): i for i in all_items}
    except Exception:
        item_meta = {}

    detailed: list[dict] = []
    for item_id in orphan_ids:
        try:
            layer_scores: dict[str, float] = db.get_item_layer_connectivity(item_id, user_id)
            if not layer_scores:
                continue
            weakest_layer = min(layer_scores, key=lambda k: layer_scores[k])
            detailed.append(
                {
                    "item": item_meta.get(item_id, {"item_id": item_id}),
                    "weakest_connection": weakest_layer,
                    "suggestion": f"A {weakest_layer}-layer item would unlock this piece",
                    "potential_outfits": layer_scores,
                }
            )
        except Exception as e:
            logger.debug(f"[get_orphan_details] Skipping item {item_id}: {e}")

    return detailed


# ---------------------------------------------------------------------------
# Seasonal rotation suggestions (Issue #26)
# ---------------------------------------------------------------------------

_SEASON_BY_MONTH = {
    1: "winter",
    2: "winter",
    3: "spring",
    4: "spring",
    5: "spring",
    6: "summer",
    7: "summer",
    8: "summer",
    9: "fall",
    10: "fall",
    11: "fall",
    12: "winter",
}

_OPPOSITE_SEASONS = {
    "spring": {"winter", "fall"},
    "summer": {"winter", "fall"},
    "fall": {"summer", "spring"},
    "winter": {"summer", "spring"},
}


def get_seasonal_suggestions(
    user_id: str,
    db,
    current_season: str | None = None,
) -> dict[str, Any]:
    """Return items to archive (out-of-season) and surface (in-season) for the
    current season.

    Args:
        user_id: User ID.
        db: ClosetDatabase instance.
        current_season: Override season (spring/summer/fall/winter). Defaults
            to auto-detect from the current month.

    Returns:
        {
            "current_season": str,
            "archive_suggestions": [item dicts],
            "surface_suggestions": [item dicts],
        }
    """
    if current_season is None:
        current_season = _SEASON_BY_MONTH[datetime.now().month]

    items = db.get_user_items(user_id, lifecycle_states=["ACTIVE", "ARCHIVED"])

    opposites = _OPPOSITE_SEASONS.get(current_season, set())

    archive_suggestions: list[dict] = []
    surface_suggestions: list[dict] = []

    for item in items:
        semantic = item.get("semantic_data", {}) or {}
        item_season = (item.get("season") or "").lower()
        warmth = semantic.get("warmth_rating")
        if isinstance(warmth, (int, float)):
            warmth = int(warmth)
        else:
            warmth = None

        lifecycle = item.get("lifecycle_state", "ACTIVE")

        # --- Archive candidates: currently ACTIVE but out of season ---
        if lifecycle == "ACTIVE":
            should_archive = False
            reason = ""

            if item_season in opposites:
                should_archive = True
                reason = f"{item_season.capitalize()} item — consider archiving for {current_season}"
            elif warmth is not None and warmth >= HEAVY_THRESHOLD and current_season in ("spring", "summer"):
                should_archive = True
                reason = f"High warmth ({warmth}/10) — consider archiving for warmer months"

            if should_archive:
                archive_suggestions.append(
                    {
                        "item_id": str(item["item_id"]),
                        "name": item.get("name") or semantic.get("display_name", ""),
                        "category": item.get("category", ""),
                        "season": item_season or "unknown",
                        "reason": reason,
                    }
                )

        # --- Surface candidates: currently ARCHIVED but matching season ---
        if lifecycle == "ARCHIVED":
            should_surface = False
            reason = ""

            if item_season == current_season:
                should_surface = True
                reason = f"Matches current season ({current_season})"
            elif warmth is not None and warmth <= LIGHTWEIGHT_THRESHOLD and current_season in ("spring", "summer"):
                should_surface = True
                reason = f"Lightweight item (warmth {warmth}/10) — great for {current_season}"
            elif warmth is not None and warmth >= HEAVY_THRESHOLD and current_season in ("fall", "winter"):
                should_surface = True
                reason = f"Warm item (warmth {warmth}/10) — great for {current_season}"

            if should_surface:
                surface_suggestions.append(
                    {
                        "item_id": str(item["item_id"]),
                        "name": item.get("name") or semantic.get("display_name", ""),
                        "category": item.get("category", ""),
                        "season": item_season or "unknown",
                        "reason": reason,
                    }
                )

    return {
        "current_season": current_season,
        "archive_suggestions": archive_suggestions,
        "surface_suggestions": surface_suggestions,
    }
