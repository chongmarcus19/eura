"""
Closet Gap Analysis for Mira.

Analyzes user's wardrobe to identify gaps and provide shopping recommendations
across multiple dimensions: category coverage, color diversity, occasion readiness,
item versatility, usage patterns, and seasonal coverage.
"""

import logging
from typing import Dict, List, Tuple, Optional, Any
from collections import Counter
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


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
    """
    
    # Benchmark: "Complete Wardrobe" minimums
    CATEGORY_BENCHMARKS = {
        'tops': 8,
        'upper_clothes': 8,
        'bottoms': 5,
        'pants': 5,
        'dresses': 2,
        'dress': 2,
        'outerwear': 2,
        'shoes': 4,
        'accessories': 3
    }
    
    # Essential basics every closet should have
    ESSENTIAL_BASICS = {
        'tops': ['white t-shirt', 'black t-shirt', 'neutral top'],
        'upper_clothes': ['white t-shirt', 'black top', 'button-down'],
        'bottoms': ['jeans', 'black pants', 'neutral pants'],
        'pants': ['jeans', 'black pants', 'khakis'],
        'shoes': ['sneakers', 'dress shoes', 'boots']
    }
    
    # Color coverage benchmarks
    ESSENTIAL_NEUTRALS = ['black', 'white', 'gray', 'grey', 'beige', 'navy', 'brown']
    MIN_NEUTRAL_COUNT = 3  # At least 3 neutral items
    
    # Formality-based occasion mapping
    FORMALITY_OCCASIONS = {
        'athletic': (1, 3),      # 1-3: gym, lounge, home
        'casual': (3, 5),        # 3-5: errands, weekend, everyday
        'smart_casual': (5, 7),  # 5-7: brunch, date, nice dinner
        'professional': (7, 9),  # 7-9: work, business, office
        'formal': (9, 11)        # 9-10: weddings, black tie, gala
    }
    
    # Occasion importance weights (for prioritization)
    OCCASION_WEIGHTS = {
        'casual': 1.0,          # Everyone needs casual
        'smart_casual': 0.8,    # Most people need this
        'professional': 0.9,    # High priority for working professionals
        'formal': 0.4,          # Lower priority (less frequent)
        'athletic': 0.6         # Medium priority
    }
    
    def analyze_closet_gaps(
        self,
        user_id: str,
        db: Any,
        style_dna: Optional[Dict] = None,
        user_preferences: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """
        Comprehensive closet gap analysis.
        
        Args:
            user_id: User ID
            db: ClosetDatabase instance
            style_dna: Optional user style DNA (color preferences, etc.)
            user_preferences: Optional user preferences (lifestyle, etc.)
            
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
        
        # Get all active items
        items = db.get_user_items(user_id, lifecycle_states=['ACTIVE'])
        logger.info(f"[ClosetGapAnalysis] Found {len(items)} active items")
        
        if len(items) == 0:
            return self._empty_closet_response()
        
        # Run all gap analysis dimensions
        gaps = []
        
        # 1. Category Coverage
        category_gaps = self._analyze_category_coverage(items)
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
        
        # Sort by priority score
        gaps = sorted(gaps, key=lambda g: g.get('priorityScore', 0), reverse=True)
        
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
            "stats": stats
        }
    
    def _analyze_category_coverage(self, items: List[Dict]) -> List[Dict]:
        """Check if user has enough items in each category."""
        gaps = []
        category_counts = Counter(item.get('category', 'unknown').lower() for item in items)
        
        logger.debug(f"[CategoryCoverage] Counts: {dict(category_counts)}")
        
        for category, benchmark in self.CATEGORY_BENCHMARKS.items():
            current = category_counts.get(category, 0)
            if current < benchmark:
                deficit = benchmark - current
                severity = 'high' if current == 0 else 'medium' if current < benchmark / 2 else 'low'
                
                gaps.append({
                    "type": "category",
                    "category": category,
                    "severity": severity,
                    "description": f"Only {current} {category} - need {deficit} more for variety",
                    "recommendations": self._get_category_recommendations(category, deficit),
                    "impact": f"Limited {category} options restrict outfit choices",
                    "priorityScore": (deficit * 10) + (20 if current == 0 else 0),
                    "currentCount": current,
                    "targetCount": benchmark
                })
        
        return gaps
    
    def _analyze_color_diversity(self, items: List[Dict], style_dna: Optional[Dict]) -> List[Dict]:
        """Check color coverage and diversity."""
        gaps = []
        colors = [item.get('color', '').lower() for item in items if item.get('color')]
        color_counts = Counter(colors)
        
        logger.debug(f"[ColorDiversity] Colors: {dict(color_counts)}")
        
        # Check neutral coverage
        neutral_count = sum(color_counts.get(n, 0) for n in self.ESSENTIAL_NEUTRALS)
        if neutral_count < self.MIN_NEUTRAL_COUNT:
            missing_neutrals = [n for n in self.ESSENTIAL_NEUTRALS[:5] if color_counts.get(n, 0) == 0]
            gaps.append({
                "type": "color",
                "category": "neutrals",
                "severity": "high" if neutral_count == 0 else "medium",
                "description": f"Only {neutral_count} neutral items - foundation of versatile wardrobe",
                "recommendations": [f"{color} item" for color in missing_neutrals[:3]],
                "impact": "Hard to mix and match without neutral basics",
                "priorityScore": 75,
                "currentCount": neutral_count,
                "targetCount": self.MIN_NEUTRAL_COUNT
            })
        
        # Check if style DNA has color preferences
        if style_dna and 'colorPreferences' in style_dna:
            preferred_palette = style_dna['colorPreferences'].get('palette', [])
            if preferred_palette:
                missing_preferred = [c for c in preferred_palette[:5] if color_counts.get(c.lower(), 0) == 0]
                if missing_preferred:
                    gaps.append({
                        "type": "color",
                        "category": "palette",
                        "severity": "medium",
                        "description": f"Your style preferences include {', '.join(missing_preferred[:3])} but closet has none",
                        "recommendations": [f"{color} top or accessory" for color in missing_preferred[:3]],
                        "impact": "Missing colors that match your personal style",
                        "priorityScore": 60,
                        "missingColors": missing_preferred[:3]
                    })
        
        # Check for over-concentration (one color dominates)
        if color_counts:
            max_color, max_count = color_counts.most_common(1)[0]
            if max_count > len(items) * 0.5 and len(items) > 5:  # Over 50% one color
                gaps.append({
                    "type": "color",
                    "category": "diversity",
                    "severity": "low",
                    "description": f"Closet is {int(max_count/len(items)*100)}% {max_color} - consider diversifying",
                    "recommendations": [f"items in {c}" for c in self.ESSENTIAL_NEUTRALS[:3] if c != max_color],
                    "impact": "Limited color variety makes styling repetitive",
                    "priorityScore": 35,
                    "dominantColor": max_color
                })
        
        return gaps
    
    def _analyze_occasion_readiness(
        self,
        items: List[Dict],
        user_preferences: Optional[Dict]
    ) -> List[Dict]:
        """Check if user can dress for different occasions (inferred from formality)."""
        gaps = []
        
        # Extract formality levels from items
        formality_levels = []
        for item in items:
            semantic = item.get('semantic_data', {})
            formality = semantic.get('formality')
            if formality is not None:
                formality_levels.append(formality)
        
        if not formality_levels:
            # No formality data - can't analyze
            logger.warning("[OccasionReadiness] No formality data in items")
            return gaps
        
        logger.debug(f"[OccasionReadiness] Formality range: {min(formality_levels)}-{max(formality_levels)}")
        
        # Check coverage for each occasion type
        lifestyle = user_preferences.get('lifestyle', 'general') if user_preferences else 'general'
        
        for occasion, (min_form, max_form) in self.FORMALITY_OCCASIONS.items():
            # Count items in this formality range
            items_in_range = [f for f in formality_levels if min_form <= f < max_form]
            
            # Determine if this occasion is needed based on lifestyle
            is_needed = self._is_occasion_needed(occasion, lifestyle)
            
            if is_needed and len(items_in_range) < 2:  # Need at least 2 items per occasion
                severity = 'high' if len(items_in_range) == 0 else 'medium'
                
                # Get specific recommendations for this formality level
                recommendations = self._get_occasion_recommendations(occasion)
                
                weight = self.OCCASION_WEIGHTS.get(occasion, 0.5)
                priority = int(70 * weight) + (15 if severity == 'high' else 0)
                
                gaps.append({
                    "type": "occasion",
                    "category": occasion,
                    "severity": severity,
                    "description": f"No items for {occasion.replace('_', ' ')} occasions (formality {min_form}-{max_form})",
                    "recommendations": recommendations,
                    "impact": f"Can't dress appropriately for {occasion.replace('_', ' ')} events",
                    "priorityScore": priority,
                    "formalityRange": [min_form, max_form],
                    "currentCount": len(items_in_range),
                    "targetCount": 2
                })
        
        return gaps
    
    def _analyze_versatility(self, items: List[Dict], db: Any, user_id: str) -> List[Dict]:
        """Analyze item versatility based on outfit appearances."""
        gaps = []
        
        try:
            # Get user's outfits
            outfits = db.get_user_outfits(user_id, limit=100)
            
            if len(outfits) < 5:
                # Not enough outfit data to analyze
                logger.info("[Versatility] Insufficient outfit data for analysis")
                return gaps
            
            # Count appearances per item
            item_appearances = Counter()
            for outfit in outfits:
                outfit_items = db.get_outfit_items(outfit['outfit_id'])
                for item_id in outfit_items:
                    item_appearances[str(item_id)] += 1
            
            # Calculate versatility by category
            category_versatility = {}
            for item in items:
                cat = item.get('category', 'unknown').lower()
                item_id = str(item['item_id'])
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
                        gaps.append({
                            "type": "versatility",
                            "category": category,
                            "severity": "medium",
                            "description": f"{category.capitalize()} items rarely used in outfits - need more versatile options",
                            "recommendations": [f"versatile {category} that matches multiple items"],
                            "impact": "Low versatility limits outfit combinations",
                            "priorityScore": 55,
                            "versatilityScore": round(versatility_score, 2),
                            "avgAppearances": round(avg_appearances, 1)
                        })
        
        except Exception as e:
            logger.error(f"[Versatility] Analysis failed: {e}")
        
        return gaps
    
    def _analyze_usage_patterns(self, items: List[Dict]) -> List[Dict]:
        """Analyze wear patterns to identify backup needs and neglected items."""
        gaps = []
        
        # Separate high-use and neglected items
        high_use_items = []
        neglected_items = []
        
        cutoff_date = datetime.now() - timedelta(days=90)  # 90 days ago
        
        for item in items:
            wear_count = item.get('wear_count', 0) or 0
            last_worn = item.get('last_worn_date')
            created_at = item.get('created_at')
            
            # High use = worn 10+ times
            if wear_count >= 10:
                high_use_items.append(item)
            
            # Neglected = never worn and exists for 60+ days
            if wear_count == 0 and created_at:
                if isinstance(created_at, str):
                    created_at = datetime.fromisoformat(created_at.replace('Z', '+00:00'))
                if (datetime.now(created_at.tzinfo) - created_at).days > 60:
                    neglected_items.append(item)
        
        logger.debug(f"[UsagePatterns] High-use: {len(high_use_items)}, Neglected: {len(neglected_items)}")
        
        # Check if high-use categories need backup
        if high_use_items:
            category_high_use = Counter(item.get('category', 'unknown').lower() for item in high_use_items)
            for category, count in category_high_use.items():
                total_in_category = sum(1 for i in items if i.get('category', '').lower() == category)
                
                if count >= total_in_category * 0.7 and total_in_category < 4:  # Most items heavily used
                    gaps.append({
                        "type": "usage",
                        "category": category,
                        "severity": "medium",
                        "description": f"{count} of {total_in_category} {category} heavily worn - need backup options",
                        "recommendations": [f"alternative {category} item"],
                        "impact": "Heavy rotation on limited items causes faster wear",
                        "priorityScore": 60,
                        "highUseCount": count,
                        "totalCount": total_in_category
                    })
        
        # Check for excessive neglected items
        if len(neglected_items) > len(items) * 0.3 and len(items) >= 10:  # >30% never worn
            gaps.append({
                "type": "usage",
                "category": "alignment",
                "severity": "low",
                "description": f"{len(neglected_items)} items ({int(len(neglected_items)/len(items)*100)}%) never worn - may not match your style",
                "recommendations": ["Review and consider donating unused items"],
                "impact": "Closet clutter with items that don't fit your lifestyle",
                "priorityScore": 30,
                "neglectedCount": len(neglected_items),
                "totalCount": len(items)
            })
        
        return gaps
    
    def _analyze_seasonal_coverage(self, items: List[Dict]) -> List[Dict]:
        """Check seasonal and weather coverage."""
        gaps = []
        
        # Extract seasons from items
        item_seasons = []
        for item in items:
            season = item.get('season', '').lower()
            semantic_seasonality = item.get('semantic_data', {}).get('seasonality', '').lower()
            
            # Use semantic_data.seasonality as primary source
            if semantic_seasonality and semantic_seasonality != 'unknown':
                item_seasons.append(semantic_seasonality)
            elif season and season != 'unknown':
                item_seasons.append(season)
        
        if not item_seasons:
            logger.warning("[SeasonalCoverage] No seasonal data in items")
            return gaps
        
        season_counts = Counter(item_seasons)
        logger.debug(f"[SeasonalCoverage] Seasons: {dict(season_counts)}")
        
        # Check each season
        required_seasons = ['summer', 'winter', 'fall', 'spring']
        for season in required_seasons:
            # Count items for this season (including all-season)
            season_items = season_counts.get(season, 0)
            all_season_items = season_counts.get('all-season', 0) + season_counts.get('all season', 0)
            total_season = season_items + (all_season_items // 4)  # Distribute all-season across seasons
            
            if total_season < 2:  # Need at least 2 items per season
                severity = 'medium' if season in ['winter', 'summer'] else 'low'
                
                recommendations = self._get_seasonal_recommendations(season)
                
                gaps.append({
                    "type": "seasonal",
                    "category": season,
                    "severity": severity,
                    "description": f"Limited {season} clothing - only {total_season} items",
                    "recommendations": recommendations,
                    "impact": f"Unprepared for {season} weather",
                    "priorityScore": 50 if season in ['winter', 'summer'] else 35,
                    "season": season,
                    "currentCount": total_season,
                    "targetCount": 2
                })
        
        return gaps
    
    def _calculate_overall_score(self, items: List[Dict], gaps: List[Dict]) -> int:
        """Calculate 0-100 score of closet completeness."""
        base_score = 100
        
        # Deduct points for each gap
        for gap in gaps:
            severity = gap.get('severity', 'low')
            if severity == 'high':
                base_score -= 12
            elif severity == 'medium':
                base_score -= 7
            else:  # low
                base_score -= 3
        
        # Bonus for having many items
        if len(items) >= 30:
            base_score += 5
        elif len(items) >= 50:
            base_score += 10
        
        return max(0, min(100, base_score))
    
    def _generate_summary(self, gaps: List[Dict], overall_score: int) -> str:
        """Generate human-readable summary."""
        if overall_score >= 85:
            return "Your closet is well-rounded with good variety and coverage!"
        elif overall_score >= 70:
            top_gap = gaps[0] if gaps else None
            if top_gap:
                return f"Your closet is solid, but could use {top_gap['description'].lower()}"
            return "Your closet has good coverage with minor gaps"
        elif overall_score >= 50:
            gap_types = list(set(g['type'] for g in gaps[:3]))
            gap_str = ', '.join(gap_types)
            return f"Your closet needs attention in {gap_str} areas"
        else:
            return "Your closet has significant gaps across multiple areas"
    
    def _identify_strengths(self, items: List[Dict], gaps: List[Dict]) -> List[str]:
        """Identify what's working well."""
        strengths = []
        category_counts = Counter(item.get('category', 'unknown').lower() for item in items)
        
        # Check categories with good coverage
        for category, benchmark in self.CATEGORY_BENCHMARKS.items():
            count = category_counts.get(category, 0)
            if count >= benchmark:
                strengths.append(f"Good variety of {category}")
        
        # Check formality coverage
        formality_levels = [
            item.get('semantic_data', {}).get('formality')
            for item in items
            if item.get('semantic_data', {}).get('formality') is not None
        ]
        if formality_levels:
            if max(formality_levels) - min(formality_levels) >= 5:
                strengths.append("Wide formality range (casual to formal)")
        
        # Check color diversity
        colors = [item.get('color', '').lower() for item in items if item.get('color')]
        unique_colors = len(set(colors))
        if unique_colors >= 6:
            strengths.append(f"Good color diversity ({unique_colors} colors)")
        
        return strengths[:3]  # Top 3 strengths
    
    def _generate_purchase_recommendations(self, top_gaps: List[Dict]) -> List[str]:
        """Generate specific purchase suggestions from top gaps."""
        recommendations = []
        seen = set()
        
        for gap in top_gaps:
            gap_recs = gap.get('recommendations', [])
            for rec in gap_recs:
                if rec not in seen:
                    # Add context from gap type
                    context = ""
                    if gap['type'] == 'occasion':
                        context = f" ({gap['category'].replace('_', ' ')} occasions)"
                    elif gap['type'] == 'versatility':
                        context = " (increases outfit variety)"
                    elif gap['type'] == 'category':
                        context = f" (essential {gap['category']})"
                    
                    recommendations.append(f"{rec.capitalize()}{context}")
                    seen.add(rec)
                    
                    if len(recommendations) >= 5:
                        break
            if len(recommendations) >= 5:
                break
        
        return recommendations
    
    def _calculate_stats(self, items: List[Dict]) -> Dict[str, Any]:
        """Calculate closet statistics."""
        category_counts = Counter(item.get('category', 'unknown').lower() for item in items)
        color_counts = Counter(item.get('color', 'unknown').lower() for item in items if item.get('color'))
        
        # Formality range
        formality_levels = [
            item.get('semantic_data', {}).get('formality')
            for item in items
            if item.get('semantic_data', {}).get('formality') is not None
        ]
        formality_range = [min(formality_levels), max(formality_levels)] if formality_levels else [0, 0]
        
        # Occasion coverage (inferred from formality)
        occasions_covered = []
        for occasion, (min_form, max_form) in self.FORMALITY_OCCASIONS.items():
            if any(min_form <= f < max_form for f in formality_levels):
                occasions_covered.append(occasion)
        
        return {
            "totalItems": len(items),
            "categoryBreakdown": dict(category_counts.most_common()),
            "colorBreakdown": dict(color_counts.most_common(10)),
            "formalityRange": formality_range,
            "occasionsCovered": occasions_covered,
            "averageWearCount": round(sum(i.get('wear_count', 0) or 0 for i in items) / len(items), 1) if items else 0
        }
    
    # Helper methods
    
    def _is_occasion_needed(self, occasion: str, lifestyle: str) -> bool:
        """Determine if an occasion is relevant for user's lifestyle."""
        if lifestyle == 'professional':
            # Need all occasions
            return True
        elif lifestyle == 'student':
            # Skip formal, prioritize casual
            return occasion != 'formal'
        elif lifestyle == 'creative':
            # Skip professional, prioritize casual and smart_casual
            return occasion != 'professional'
        else:
            # General: all occasions at medium priority
            return True
    
    def _get_category_recommendations(self, category: str, count: int) -> List[str]:
        """Get specific recommendations for a category."""
        basics = self.ESSENTIAL_BASICS.get(category, [])
        if basics:
            return basics[:count]
        return [f"{category} item"] * min(count, 3)
    
    def _get_occasion_recommendations(self, occasion: str) -> List[str]:
        """Get recommendations for specific occasions."""
        occasion_items = {
            'professional': ['blazer', 'dress pants', 'button-down shirt'],
            'formal': ['dress', 'suit', 'dress shoes'],
            'smart_casual': ['nice jeans', 'polo shirt', 'loafers'],
            'casual': ['t-shirt', 'jeans', 'sneakers'],
            'athletic': ['joggers', 'athletic top', 'training shoes']
        }
        return occasion_items.get(occasion, [f"{occasion} clothing"])
    
    def _get_seasonal_recommendations(self, season: str) -> List[str]:
        """Get seasonal item recommendations."""
        seasonal_items = {
            'winter': ['warm coat', 'sweater', 'boots'],
            'summer': ['light top', 'shorts', 'sandals'],
            'spring': ['light jacket', 'transitional top'],
            'fall': ['jacket', 'long sleeve top', 'boots']
        }
        return seasonal_items.get(season, [f"{season} clothing"])
    
    def _empty_closet_response(self) -> Dict[str, Any]:
        """Response for empty closet."""
        return {
            "overallScore": 0,
            "summary": "Your closet is empty - start by adding essential basics",
            "gaps": [{
                "type": "category",
                "category": "all",
                "severity": "high",
                "description": "No items in closet",
                "recommendations": ["white t-shirt", "black pants", "jeans", "sneakers"],
                "impact": "Cannot create any outfits",
                "priorityScore": 100
            }],
            "strengths": [],
            "nextPurchases": ["White t-shirt", "Black pants", "Jeans", "Versatile sneakers", "Neutral jacket"],
            "stats": {
                "totalItems": 0,
                "categoryBreakdown": {},
                "colorBreakdown": {},
                "formalityRange": [0, 0],
                "occasionsCovered": [],
                "averageWearCount": 0
            }
        }
