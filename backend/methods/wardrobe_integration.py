"""
Wardrobe Integration Logic

Provides holistic wardrobe analysis treating closet as a coordinated system:
1. Integration Scoring - "Can I make 5+ outfits with this item?"
2. Orphan Detection - Which items are underused?
3. Strategic Gap Recommendations - What to buy to unlock most outfits?

All scoring is deterministic (no LLM calls) for <100ms latency.
"""

import logging
from typing import Dict, List, Optional, Tuple
from collections import Counter
from statistics import mean

logger = logging.getLogger(__name__)

from utils.cache import (
    integration_cache,
    get_closet_version,
    compute_item_hash,
    build_integration_cache_key,
)

# Complementary category mappings (top ↔ bottom pairing)
COMPLEMENTARY_CATEGORIES = {
    "top": ["pants", "skirt", "shorts", "jeans"],
    "pants": ["top", "shoes"],
    "skirt": ["top", "shoes"],
    "shorts": ["top", "shoes"],
    "jeans": ["top", "shoes"],
    "dress": ["shoes"],
    "shoes": ["pants", "skirt", "shorts", "jeans", "dress"],
}


class IntegrationScorer:
    """
    Scores how well a candidate item integrates with existing closet.
    
    Algorithm:
    1. Identify complementary categories (top → pants, pants → top)
    2. Fetch complementary items from DB
    3. Test pairings with quick filters (tone, formality)
    4. Score viable outfits using existing generation.py functions
    5. Return integration score + outfit previews
    """
    
    def __init__(self):
        # Lazy import to avoid circular dependencies
        from methods.generation import score_outfit_against_targets, infer_formality_from_semantics
        self.score_outfit = score_outfit_against_targets
        self.infer_formality = infer_formality_from_semantics
    
    def score_item_integration(
        self,
        candidate_item: Dict,
        user_id: str,
        db,  # ClosetDatabase instance
        user_profile: Optional[Dict] = None,
        target_outfit_count: int = 5,
        max_pairs_to_test: int = 50,
        context: str = "shopping",  # shopping | orphan_rescue | gap_projection
        use_cache: bool = True
    ) -> Dict:
        """
        Score how well candidate item integrates with user's closet.
        
        Args:
            candidate_item: Item dict with category, color, semantic_data
            user_id: User's UUID
            db: ClosetDatabase instance
            user_profile: Optional user profile for personalized scoring
            target_outfit_count: Minimum viable outfits needed (default: 5)
            max_pairs_to_test: Performance limit (default: 50)
            context: Scoring context (affects thresholds)
        
        Returns:
            {
                "integrationScore": 0.0-1.0,
                "viableOutfitCount": int,
                "targetMet": bool,
                "confidence": "low" | "medium" | "high" | "insufficient_data",
                "confidenceReason": str,
                "viableOutfits": [outfit_preview, ...],  # Top 5
                "bestPairings": [item_summary, ...],     # Top 3 partners
                "verdict": str,
                "conflicts": [str, ...],      # Only if score < 0.5
                "alternatives": [str, ...]     # Only if score < 0.5
            }
        """
        
        # Cache lookup (skip for errors or if disabled)
        cache_key = None
        if use_cache:
            item_hash = compute_item_hash(candidate_item)
            closet_version = get_closet_version(user_id)
            cache_key = build_integration_cache_key(user_id, item_hash, closet_version)
            cached = integration_cache.get(cache_key)
            if cached is not None:
                return cached

        # Extract candidate properties
        candidate_category = candidate_item.get("category", "").lower()
        semantic_data = candidate_item.get("semantic_data", {})
        
        # Edge case: Dress (standalone item)
        if candidate_category == "dress":
            result = {
                "integrationScore": 1.0,
                "viableOutfitCount": 1,
                "targetMet": True,
                "confidence": "high",
                "confidenceReason": "Dresses are standalone items",
                "viableOutfits": [],
                "bestPairings": [],
                "verdict": "Dresses are standalone items — no pairing analysis needed",
                "note": "This dress can be worn on its own or with accessories/outerwear"
            }
            if cache_key:
                integration_cache.set(cache_key, result)
            return result
        
        # Get complementary categories
        complementary_categories = COMPLEMENTARY_CATEGORIES.get(candidate_category, [])
        if not complementary_categories:
            logger.warning(f"No complementary categories for {candidate_category}")
            result = self._build_error_response(
                "unsupported_category",
                f"Category '{candidate_category}' not supported for integration scoring"
            )
            if cache_key:
                integration_cache.set(cache_key, result)
            return result
        
        # Fetch all complementary items (lightweight query)
        all_partners = []
        for comp_category in complementary_categories:
            try:
                items = db.get_items_by_category(user_id, comp_category, lifecycle_states=["ACTIVE"])
                all_partners.extend(items)
            except Exception as e:
                logger.error(f"DB query failed for {comp_category}: {e}")
                raise
        
        # Edge case: No complementary items
        if not all_partners:
            complementary_str = " or ".join(complementary_categories)
            result = {
                "integrationScore": 0.0,
                "viableOutfitCount": 0,
                "targetMet": False,
                "confidence": "low",
                "confidenceReason": f"No {complementary_str} in closet",
                "viableOutfits": [],
                "bestPairings": [],
                "verdict": f"No {complementary_str} in your closet to pair with this {candidate_category}",
                "recommendation": f"Add some {complementary_str} to unlock outfit combinations"
            }
            if cache_key:
                integration_cache.set(cache_key, result)
            return result
        
        # Sort by formality proximity (cheap heuristic for better early results)
        candidate_formality = semantic_data.get("formality")
        if not candidate_formality:
            candidate_formality = self.infer_formality(semantic_data) or 5
        
        all_partners.sort(key=lambda p: abs(
            p.get("semantic_data", {}).get("formality", 5) - candidate_formality
        ))
        
        # Generate neutral targets (no LLM)
        targets = self._build_neutral_targets(candidate_item)
        
        # Context-dependent thresholds
        thresholds = self._get_thresholds(context, candidate_item)
        
        # Test pairings with quick filters
        viable_outfits = []
        tested_count = 0
        
        for partner in all_partners[:max_pairs_to_test]:
            tested_count += 1
            
            # Quick filter 1: Tone compatibility
            if not self._tones_compatible(candidate_item, partner):
                continue
            
            # Quick filter 2: Formality spread
            partner_formality = partner.get("semantic_data", {}).get("formality", 5)
            if abs(candidate_formality - partner_formality) > 4:
                continue
            
            # Full scoring (reuses existing function)
            try:
                outfit_score = self.score_outfit(
                    [candidate_item, partner],
                    targets,
                    user_profile
                )
                
                if (outfit_score.get("composite_score", 0) >= thresholds["min_composite"] and
                    outfit_score.get("coherence_score", 0) >= thresholds["min_coherence"]):
                    
                    viable_outfits.append({
                        "items": [candidate_item, partner],
                        "score": outfit_score.get("composite_score", 0),
                        "coherence": outfit_score.get("coherence_score", 0),
                        "partner_id": partner.get("item_id")
                    })
                
                # Early termination
                if len(viable_outfits) >= target_outfit_count * 2:
                    break
                    
            except Exception as e:
                logger.warning(f"Scoring failed for pair: {e}")
                continue
        
        # Calculate integration score
        viable_count = len(viable_outfits)
        integration_score = min(1.0, viable_count / target_outfit_count)
        target_met = viable_count >= target_outfit_count
        
        # Calculate confidence
        # Get total closet size (all active items, not just complementary)
        try:
            total_items = len(db.get_user_items(user_id, lifecycle_states=["ACTIVE"]))
        except Exception:
            total_items = len(all_partners)  # Fallback to complementary count
        confidence, confidence_reason = self._calculate_confidence(total_items, len(all_partners))
        
        # Sort outfits by score
        viable_outfits.sort(key=lambda x: x["score"], reverse=True)
        
        # Extract best pairings (top 3 unique partners)
        best_pairings = self._extract_best_pairings(viable_outfits[:5])
        
        # Generate verdict
        verdict = self._generate_verdict(viable_count, target_outfit_count, candidate_category)
        
        # Build response
        response = {
            "integrationScore": round(integration_score, 2),
            "viableOutfitCount": viable_count,
            "targetMet": target_met,
            "confidence": confidence,
            "confidenceReason": confidence_reason,
            "viableOutfits": self._format_outfit_previews(viable_outfits[:5]),
            "bestPairings": best_pairings,
            "verdict": verdict
        }
        
        # Add conflict analysis for low scores
        if integration_score < 0.5:
            conflicts, alternatives = self._analyze_conflicts(
                candidate_item, all_partners, viable_count, target_outfit_count
            )
            response["conflicts"] = conflicts
            response["alternatives"] = alternatives
        
        if cache_key:
            integration_cache.set(cache_key, response)
        return response
    
    def _build_neutral_targets(self, candidate_item: Dict) -> Dict:
        """Build neutral targets from candidate item properties (no LLM)."""
        semantic_data = candidate_item.get("semantic_data", {})
        
        return {
            "target_formality": semantic_data.get("formality", 5),
            "target_vibes": semantic_data.get("vibes", ["versatile"]),
            "target_palette": [
                candidate_item.get("color", ""),
                "black", "white", "gray"  # Neutral fallbacks
            ],
            "occasion": self._infer_occasion(semantic_data.get("formality", 5)),
            "season": "All seasons",
            "weather": "Mild"
        }
    
    def _infer_occasion(self, formality: int) -> str:
        """Infer occasion from formality level."""
        if formality >= 7:
            return "formal"
        elif formality >= 5:
            return "business casual"
        elif formality >= 3:
            return "casual"
        else:
            return "athletic"
    
    def _tones_compatible(self, item1: Dict, item2: Dict) -> bool:
        """Check if two items have compatible tones."""
        tone1 = item1.get("semantic_data", {}).get("tone", "neutral")
        tone2 = item2.get("semantic_data", {}).get("tone", "neutral")
        
        # Neutral tones work with anything
        if tone1 == "neutral" or tone2 == "neutral":
            return True
        
        # Warm and cool clash
        if (tone1 == "warm" and tone2 == "cool") or (tone1 == "cool" and tone2 == "warm"):
            return False
        
        return True
    
    def _get_thresholds(self, context: str, item: Dict) -> Dict:
        """Get context-dependent scoring thresholds."""
        # Base thresholds
        thresholds = {
            "min_composite": 0.45,
            "min_coherence": 0.50
        }
        
        # Context adjustments
        if context == "shopping":
            # Stricter for buying decisions
            thresholds["min_composite"] = 0.50
            thresholds["min_coherence"] = 0.55
        elif context == "orphan_rescue":
            # More permissive to help underused items
            thresholds["min_composite"] = 0.40
            thresholds["min_coherence"] = 0.45
        
        # Seasonal item adjustment
        season = item.get("semantic_data", {}).get("season", "")
        category = item.get("category", "")
        if season in ["winter", "summer"] and category in ["outerwear", "top"]:
            # Lower bar for seasonal items (naturally fewer pairings)
            thresholds["min_composite"] = 0.35
        
        return thresholds
    
    def _calculate_confidence(self, closet_size: int, complementary_count: int) -> Tuple[str, str]:
        """Calculate confidence level based on closet size."""
        if closet_size < 15 or complementary_count < 5:
            return "low", f"Based on {closet_size} items in closet ({complementary_count} complementary)"
        elif closet_size < 40:
            return "medium", f"Based on {closet_size} items in closet ({complementary_count} complementary)"
        else:
            return "high", f"Based on {closet_size} items in closet ({complementary_count} complementary)"
    
    def _extract_best_pairings(self, top_outfits: List[Dict]) -> List[Dict]:
        """Extract top 3 unique partner items from viable outfits."""
        seen_partners = set()
        best_pairings = []
        
        for outfit in top_outfits:
            partner_id = outfit.get("partner_id")
            if partner_id and partner_id not in seen_partners:
                partner = outfit["items"][1]  # Second item is the partner
                best_pairings.append({
                    "id": partner.get("item_id", ""),
                    "category": partner.get("category", ""),
                    "color": partner.get("color", ""),
                    "name": partner.get("name", "Unnamed Item"),
                    "formality": partner.get("semantic_data", {}).get("formality")
                })
                seen_partners.add(partner_id)
                
                if len(best_pairings) >= 3:
                    break
        
        return best_pairings
    
    def _generate_verdict(self, viable_count: int, target: int, category: str) -> str:
        """Generate human-readable verdict."""
        if viable_count == 0:
            return f"Limited versatility. This {category} doesn't pair well with your current closet."
        elif viable_count < target:
            return f"Moderate versatility. Pairs with {viable_count} items in your closet."
        elif viable_count >= target * 2:
            return f"Excellent choice! Pairs well with {viable_count} items in your closet."
        else:
            return f"Great addition! Pairs well with {viable_count} items in your closet."
    
    def _format_outfit_previews(self, outfits: List[Dict]) -> List[Dict]:
        """Format outfits for API response."""
        previews = []
        for outfit in outfits:
            previews.append({
                "items": [
                    {
                        "id": item.get("item_id", ""),
                        "category": item.get("category", ""),
                        "color": item.get("color", ""),
                        "name": item.get("name", "Unnamed Item"),
                        "imageUrl": item.get("image_url"),
                        "formality": item.get("semantic_data", {}).get("formality")
                    }
                    for item in outfit["items"]
                ],
                "score": round(outfit["score"], 2),
                "coherence": round(outfit["coherence"], 2)
            })
        return previews
    
    def _analyze_conflicts(
        self, 
        candidate: Dict, 
        closet_items: List[Dict],
        viable_count: int,
        target_count: int
    ) -> Tuple[List[str], List[str]]:
        """Analyze why integration score is low and suggest alternatives."""
        conflicts = []
        alternatives = []
        
        # Tone analysis
        candidate_tone = candidate.get("semantic_data", {}).get("tone", "neutral")
        if candidate_tone != "neutral":
            closet_tones = [
                item.get("semantic_data", {}).get("tone", "neutral") 
                for item in closet_items
            ]
            tone_counts = Counter(closet_tones)
            opposite_tone = "cool" if candidate_tone == "warm" else "warm"
            
            if tone_counts.get(opposite_tone, 0) / len(closet_tones) > 0.6:
                conflicts.append(
                    f"{candidate_tone.capitalize()}-toned item — most of your closet is {opposite_tone}-toned"
                )
                # Suggest opposite tone
                alternatives.append(
                    f"Try a {opposite_tone}-toned version → pairs with {int(len(closet_items) * 0.6)} more items"
                )
        
        # Formality gap
        candidate_formality = candidate.get("semantic_data", {}).get("formality", 5)
        closet_formalities = [
            item.get("semantic_data", {}).get("formality", 5)
            for item in closet_items
        ]
        avg_formality = mean(closet_formalities) if closet_formalities else 5
        
        if abs(candidate_formality - avg_formality) > 3:
            if candidate_formality > avg_formality:
                conflicts.append(
                    f"Very formal ({candidate_formality}/10) — you have mostly casual items ({avg_formality:.0f}/10)"
                )
                alternatives.append(
                    f"Try a more casual version (formality 4-5) → matches your closet better"
                )
            else:
                conflicts.append(
                    f"Very casual ({candidate_formality}/10) — you have mostly formal items ({avg_formality:.0f}/10)"
                )
                alternatives.append(
                    f"Try a more formal version (formality 6-7) → matches your closet better"
                )
        
        # Color isolation (if viable count is very low)
        if viable_count < target_count * 0.3:
            candidate_color = candidate.get("color", "").lower()
            closet_colors = Counter([item.get("color", "").lower() for item in closet_items])
            
            if candidate_color not in closet_colors or closet_colors[candidate_color] < 2:
                # Suggest most common closet color
                most_common = closet_colors.most_common(1)
                if most_common:
                    common_color = most_common[0][0]
                    alternatives.append(
                        f"Try {common_color} instead of {candidate_color} → more common in your closet"
                    )
        
        return conflicts, alternatives
    
    def _build_error_response(self, error_type: str, message: str) -> Dict:
        """Build standardized error response."""
        return {
            "integrationScore": 0.0,
            "viableOutfitCount": 0,
            "targetMet": False,
            "confidence": "error",
            "confidenceReason": error_type,
            "viableOutfits": [],
            "bestPairings": [],
            "verdict": message,
            "error": error_type
        }


class OrphanDetector:
    """
    Detects orphan items (appearing in <threshold saved outfits).
    Optionally generates rescue pairing suggestions.
    """
    
    def __init__(self):
        self.integration_scorer = IntegrationScorer()
    
    def detect_orphans(
        self,
        user_id: str,
        db,  # ClosetDatabase instance
        threshold: int = 2,
        include_rescue_suggestions: bool = True,
        max_rescue_per_item: int = 3,
        user_profile: Optional[Dict] = None
    ) -> Dict:
        """
        Detect orphan items and optionally suggest rescue pairings.
        
        Args:
            user_id: User's UUID
            db: ClosetDatabase instance
            threshold: Items in <threshold outfits are orphans (default: 2)
            include_rescue_suggestions: Whether to generate rescue outfits
            max_rescue_per_item: Max rescue suggestions per orphan
            user_profile: Optional user profile
        
        Returns:
            {
                "orphanCount": int,
                "totalItems": int,
                "orphanPercentage": float,
                "healthVerdict": str,
                "orphans": [
                    {
                        "item": item_summary,
                        "outfitCount": int,
                        "rescueOutfits": [outfit_preview, ...]
                    }
                ]
            }
        """
        
        # Query outfit appearance counts
        try:
            items_with_counts = db.get_item_outfit_counts(user_id)
        except Exception as e:
            logger.error(f"Failed to get outfit counts for {user_id}: {e}")
            raise
        
        total_items = len(items_with_counts)
        
        # Edge case: No items
        if total_items == 0:
            return {
                "orphanCount": 0,
                "totalItems": 0,
                "orphanPercentage": 0.0,
                "healthVerdict": "Add items to your closet to begin analysis",
                "orphans": []
            }
        
        # Filter orphans
        orphans = [item for item in items_with_counts if item.get("outfit_count", 0) < threshold]
        orphan_count = len(orphans)
        orphan_percentage = (orphan_count / total_items) * 100 if total_items > 0 else 0
        
        # Generate health verdict
        if orphan_percentage < 10:
            verdict = "Healthy closet! Most items are well-utilized."
        elif orphan_percentage < 25:
            verdict = f"{orphan_count} items ({orphan_percentage:.0f}%) are underused — consider these outfit pairings"
        else:
            verdict = f"High orphan rate ({orphan_percentage:.0f}%) — review items for donation or try new pairings"
        
        # Format orphans
        formatted_orphans = []
        for orphan in orphans:
            orphan_data = {
                "item": {
                    "id": orphan.get("item_id", ""),
                    "category": orphan.get("category", ""),
                    "color": orphan.get("color", ""),
                    "name": orphan.get("name", "Unnamed Item"),
                    "imageUrl": orphan.get("image_url"),
                    "formality": orphan.get("semantic_data", {}).get("formality")
                },
                "outfitCount": orphan.get("outfit_count", 0),
                "rescueOutfits": []
            }
            
            # Generate rescue suggestions if requested
            if include_rescue_suggestions:
                try:
                    integration_result = self.integration_scorer.score_item_integration(
                        orphan,
                        user_id,
                        db,
                        user_profile,
                        target_outfit_count=3,
                        context="orphan_rescue"
                    )
                    
                    orphan_data["rescueOutfits"] = integration_result.get("viableOutfits", [])[:max_rescue_per_item]
                except Exception as e:
                    logger.warning(f"Failed to generate rescue for orphan {orphan.get('item_id')}: {e}")
            
            formatted_orphans.append(orphan_data)
        
        return {
            "orphanCount": orphan_count,
            "totalItems": total_items,
            "orphanPercentage": round(orphan_percentage, 1),
            "healthVerdict": verdict,
            "orphans": formatted_orphans
        }


class StrategicGapRecommender:
    """
    Enriches gap analysis with outfit unlock projections.
    Uses hypothetical prototype items to estimate outfit potential.
    """
    
    def __init__(self):
        self.integration_scorer = IntegrationScorer()
        self.prototypes = self._build_prototypes()
        self.generic_prototypes = {
            "pants": ("pants", "casual"),
            "top": ("top", "tees"),
            "dress": ("dress", "casual"),
            "skirt": ("skirt", "casual"),
            "shoes": ("shoes", "casual"),
        }
    
    def enrich_gaps_with_outfit_projections(
        self,
        gap_report: Dict,
        user_id: str,
        db,
        user_profile: Optional[Dict] = None,
        max_gaps_to_enrich: int = 5
    ) -> Dict:
        """
        Add outfit unlock counts to gap analysis.
        
        Args:
            gap_report: Output from ClosetGapAnalyzer
            user_id: User's UUID
            db: ClosetDatabase instance
            user_profile: Optional user profile
            max_gaps_to_enrich: Limit enrichment to top N gaps
        
        Returns:
            Modified gap_report with outfitUnlockCount and previewOutfits fields
        """
        
        gaps = gap_report.get("gaps", [])
        
        # Enrich top gaps only
        for i, gap in enumerate(gaps[:max_gaps_to_enrich]):
            gap_category = gap.get("category")
            gap_subcategory = gap.get("subcategory")
            
            # Look up prototype
            prototype_key = (gap_category, gap_subcategory) if gap_subcategory else None
            prototype = self.prototypes.get(prototype_key)
            
            # Fall back to generic if no specific prototype
            if not prototype and gap_category in self.generic_prototypes:
                fallback_key = self.generic_prototypes[gap_category]
                prototype = self.prototypes.get(fallback_key)
            
            # Skip if no prototype available
            if not prototype:
                logger.warning(f"No prototype for gap: {gap_category}/{gap_subcategory}")
                gap["outfitUnlockCount"] = 0
                gap["integrationScore"] = 0.0
                gap["previewOutfits"] = []
                continue
            
            # Score prototype integration
            try:
                integration_result = self.integration_scorer.score_item_integration(
                    prototype,
                    user_id,
                    db,
                    user_profile,
                    target_outfit_count=10,
                    context="gap_projection"
                )
                
                gap["outfitUnlockCount"] = integration_result.get("viableOutfitCount", 0)
                gap["integrationScore"] = integration_result.get("integrationScore", 0.0)
                gap["previewOutfits"] = integration_result.get("viableOutfits", [])[:3]
                
            except Exception as e:
                logger.error(f"Failed to score gap prototype: {e}")
                gap["outfitUnlockCount"] = 0
                gap["integrationScore"] = 0.0
                gap["previewOutfits"] = []
        
        return gap_report
    
    def _build_prototypes(self) -> Dict[Tuple[str, str], Dict]:
        """Build comprehensive prototype table (25+ entries)."""
        return {
            # PANTS
            ("pants", "formal"): {
                "category": "pants",
                "color": "navy",
                "semantic_data": {
                    "formality": 7,
                    "vibes": ["polished", "classic", "professional"],
                    "tone": "cool",
                    "pattern": "solid",
                    "material": "wool blend",
                    "base_type": "dress pants"
                }
            },
            ("pants", "casual"): {
                "category": "pants",
                "color": "indigo",
                "semantic_data": {
                    "formality": 4,
                    "vibes": ["casual", "versatile", "everyday"],
                    "tone": "cool",
                    "pattern": "solid",
                    "material": "denim",
                    "base_type": "jeans"
                }
            },
            ("pants", "athletic"): {
                "category": "pants",
                "color": "black",
                "semantic_data": {
                    "formality": 2,
                    "vibes": ["athletic", "comfortable", "casual"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "polyester blend",
                    "base_type": "joggers"
                }
            },
            ("pants", "shorts"): {
                "category": "pants",
                "color": "khaki",
                "semantic_data": {
                    "formality": 3,
                    "vibes": ["casual", "summer", "relaxed"],
                    "tone": "warm",
                    "pattern": "solid",
                    "material": "cotton",
                    "base_type": "chino shorts"
                }
            },
            ("pants", "chinos"): {
                "category": "pants",
                "color": "khaki",
                "semantic_data": {
                    "formality": 5,
                    "vibes": ["smart casual", "versatile", "clean"],
                    "tone": "warm",
                    "pattern": "solid",
                    "material": "cotton",
                    "base_type": "chinos"
                }
            },
            ("pants", "cargo"): {
                "category": "pants",
                "color": "olive",
                "semantic_data": {
                    "formality": 3,
                    "vibes": ["utility", "casual", "street"],
                    "tone": "warm",
                    "pattern": "solid",
                    "material": "cotton",
                    "base_type": "cargo pants"
                }
            },
            ("pants", "wide_leg"): {
                "category": "pants",
                "color": "black",
                "semantic_data": {
                    "formality": 6,
                    "vibes": ["polished", "modern", "flowy"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "crepe",
                    "base_type": "wide-leg trousers"
                }
            },
            
            # TOPS
            ("top", "shirts"): {
                "category": "top",
                "color": "white",
                "semantic_data": {
                    "formality": 6,
                    "vibes": ["classic", "versatile", "polished"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "cotton",
                    "base_type": "dress shirt"
                }
            },
            ("top", "tees"): {
                "category": "top",
                "color": "black",
                "semantic_data": {
                    "formality": 3,
                    "vibes": ["casual", "minimal", "versatile"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "cotton",
                    "base_type": "t-shirt"
                }
            },
            ("top", "tanks"): {
                "category": "top",
                "color": "white",
                "semantic_data": {
                    "formality": 2,
                    "vibes": ["casual", "athletic", "summer"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "cotton",
                    "base_type": "tank top"
                }
            },
            ("top", "knitwear"): {
                "category": "top",
                "color": "gray",
                "semantic_data": {
                    "formality": 5,
                    "vibes": ["cozy", "casual", "layered"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "cotton blend",
                    "base_type": "sweater"
                }
            },
            ("top", "outerwear"): {
                "category": "top",
                "color": "navy",
                "semantic_data": {
                    "formality": 6,
                    "vibes": ["polished", "professional", "classic"],
                    "tone": "cool",
                    "pattern": "solid",
                    "material": "wool blend",
                    "base_type": "blazer"
                }
            },
            ("top", "blouse"): {
                "category": "top",
                "color": "ivory",
                "semantic_data": {
                    "formality": 6,
                    "vibes": ["polished", "feminine", "work"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "silk",
                    "base_type": "blouse"
                }
            },
            ("top", "hoodie"): {
                "category": "top",
                "color": "charcoal",
                "semantic_data": {
                    "formality": 2,
                    "vibes": ["casual", "relaxed", "street"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "fleece",
                    "base_type": "hoodie"
                }
            },
            
            # Add more prototypes as needed (shoes, dresses, etc.)
            # DRESSES
            ("dress", "casual"): {
                "category": "dress",
                "color": "navy",
                "semantic_data": {
                    "formality": 4,
                    "vibes": ["casual", "feminine", "comfortable"],
                    "tone": "cool",
                    "pattern": "solid",
                    "material": "cotton",
                    "base_type": "sundress"
                }
            },
            ("dress", "formal"): {
                "category": "dress",
                "color": "black",
                "semantic_data": {
                    "formality": 8,
                    "vibes": ["elegant", "sophisticated", "classic"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "polyester",
                    "base_type": "cocktail dress"
                }
            },
            ("dress", "work"): {
                "category": "dress",
                "color": "charcoal",
                "semantic_data": {
                    "formality": 7,
                    "vibes": ["professional", "polished", "classic"],
                    "tone": "cool",
                    "pattern": "solid",
                    "material": "ponte knit",
                    "base_type": "sheath dress"
                }
            },
            ("dress", "maxi"): {
                "category": "dress",
                "color": "olive",
                "semantic_data": {
                    "formality": 5,
                    "vibes": ["flowy", "boho", "easy"],
                    "tone": "warm",
                    "pattern": "solid",
                    "material": "viscose",
                    "base_type": "maxi dress"
                }
            },

            # SKIRTS
            ("skirt", "casual"): {
                "category": "skirt",
                "color": "denim",
                "semantic_data": {
                    "formality": 3,
                    "vibes": ["casual", "relaxed", "everyday"],
                    "tone": "cool",
                    "pattern": "solid",
                    "material": "denim",
                    "base_type": "denim skirt"
                }
            },
            ("skirt", "formal"): {
                "category": "skirt",
                "color": "black",
                "semantic_data": {
                    "formality": 7,
                    "vibes": ["professional", "polished", "classic"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "wool blend",
                    "base_type": "pencil skirt"
                }
            },
            ("skirt", "midi"): {
                "category": "skirt",
                "color": "taupe",
                "semantic_data": {
                    "formality": 5,
                    "vibes": ["elegant", "versatile", "modern"],
                    "tone": "warm",
                    "pattern": "solid",
                    "material": "satin",
                    "base_type": "midi skirt"
                }
            },

            # SHOES
            ("shoes", "athletic"): {
                "category": "shoes",
                "color": "white",
                "semantic_data": {
                    "formality": 2,
                    "vibes": ["athletic", "casual", "comfortable"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "synthetic",
                    "base_type": "sneakers"
                }
            },
            ("shoes", "casual"): {
                "category": "shoes",
                "color": "brown",
                "semantic_data": {
                    "formality": 4,
                    "vibes": ["casual", "versatile", "everyday"],
                    "tone": "warm",
                    "pattern": "solid",
                    "material": "leather",
                    "base_type": "loafers"
                }
            },
            ("shoes", "formal"): {
                "category": "shoes",
                "color": "black",
                "semantic_data": {
                    "formality": 8,
                    "vibes": ["professional", "polished", "formal"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "leather",
                    "base_type": "dress shoes"
                }
            },
            ("shoes", "boots"): {
                "category": "shoes",
                "color": "brown",
                "semantic_data": {
                    "formality": 5,
                    "vibes": ["versatile", "classic", "layered"],
                    "tone": "warm",
                    "pattern": "solid",
                    "material": "leather",
                    "base_type": "ankle boots"
                }
            },
            ("shoes", "sandals"): {
                "category": "shoes",
                "color": "tan",
                "semantic_data": {
                    "formality": 3,
                    "vibes": ["summer", "easy", "casual"],
                    "tone": "warm",
                    "pattern": "solid",
                    "material": "leather",
                    "base_type": "sandals"
                }
            },

            # SEASONAL
            ("top", "winter_outerwear"): {
                "category": "top",
                "color": "black",
                "semantic_data": {
                    "formality": 5,
                    "vibes": ["warm", "layered", "winter"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "down",
                    "base_type": "puffer coat",
                    "season": "winter"
                }
            },
            ("top", "summer_light"): {
                "category": "top",
                "color": "white",
                "semantic_data": {
                    "formality": 3,
                    "vibes": ["light", "summer", "casual"],
                    "tone": "neutral",
                    "pattern": "solid",
                    "material": "linen",
                    "base_type": "linen shirt",
                    "season": "summer"
                }
            },
            ("top", "rain_outerwear"): {
                "category": "top",
                "color": "olive",
                "semantic_data": {
                    "formality": 5,
                    "vibes": ["practical", "layered", "rain"],
                    "tone": "warm",
                    "pattern": "solid",
                    "material": "nylon",
                    "base_type": "raincoat",
                    "season": "spring"
                }
            },
        }
