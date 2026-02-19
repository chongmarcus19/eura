"""
Style DNA Drift Calculator

Calculates how much a user's wardrobe has changed since their last Style DNA snapshot.
Used to intelligently trigger automatic snapshots only when meaningful changes occur.
"""

from typing import Dict, List, Optional, Tuple
from datetime import datetime, timedelta, timezone
from collections import Counter
import math


class StyleDriftCalculator:
    """Calculates style drift score between current wardrobe and last snapshot"""
    
    # Weights for different drift components (must sum to 1.0)
    CATEGORY_WEIGHT = 0.35
    COLOR_WEIGHT = 0.30
    BRAND_WEIGHT = 0.15
    FORMALITY_WEIGHT = 0.20
    
    # Drift threshold for triggering snapshot (0-100 scale)
    DRIFT_THRESHOLD = 25.0  # Trigger if drift score >= 25
    
    def calculate_drift(
        self,
        current_items: List[Dict],
        last_snapshot: Dict
    ) -> Tuple[float, Dict]:
        """
        Calculate drift score between current wardrobe and last snapshot.
        
        Args:
            current_items: List of current closet items (from get_user_items)
            last_snapshot: Last Style DNA snapshot dict with style_dials field
        
        Returns:
            Tuple of (drift_score, breakdown_dict)
            - drift_score: 0-100 scale, higher = more drift
            - breakdown: Dict with individual component scores
        """
        if not last_snapshot or 'style_dials' not in last_snapshot:
            return 100.0, {"reason": "no_previous_snapshot"}
        
        # Extract snapshot data from the old table structure
        style_dials_data = last_snapshot['style_dials']
        color_palette_data = last_snapshot.get('color_palette', {})
        colors_i_like_data = last_snapshot.get('colors_i_like', {})
        
        # Build a snapshot_data dict compatible with our drift calculations
        snapshot_data = {
            'total_items': style_dials_data.get('total_items', last_snapshot.get('items_count', 0)),
            'category_distribution': style_dials_data.get('category_distribution', {}),
            'color_distribution': color_palette_data.get('color_distribution', {}),
            'top_brands': colors_i_like_data.get('top_brands', []),
            'avg_formality': style_dials_data.get('avg_formality', 5.0)
        }
        
        # Extract distributions
        category_drift = self._calculate_category_drift(current_items, snapshot_data)
        color_drift = self._calculate_color_drift(current_items, snapshot_data)
        brand_drift = self._calculate_brand_drift(current_items, snapshot_data)
        formality_drift = self._calculate_formality_drift(current_items, snapshot_data)
        
        # Weighted total
        total_drift = (
            category_drift * self.CATEGORY_WEIGHT +
            color_drift * self.COLOR_WEIGHT +
            brand_drift * self.BRAND_WEIGHT +
            formality_drift * self.FORMALITY_WEIGHT
        )
        
        breakdown = {
            "total_drift": round(total_drift, 2),
            "category_drift": round(category_drift, 2),
            "color_drift": round(color_drift, 2),
            "brand_drift": round(brand_drift, 2),
            "formality_drift": round(formality_drift, 2),
            "items_added": len(current_items) - snapshot_data.get('total_items', 0),
            "current_item_count": len(current_items),
            "snapshot_item_count": snapshot_data.get('total_items', 0)
        }
        
        return total_drift, breakdown
    
    def should_snapshot(
        self,
        drift_score: float,
        last_snapshot_date: Optional[datetime],
        now: Optional[datetime] = None
    ) -> Tuple[bool, str]:
        """
        Decide if a snapshot should be triggered based on drift and timing.
        
        Rules:
        - Max 30 days: Force snapshot if 30+ days since last
        - Min 3 days: Don't snapshot if <3 days since last (unless first snapshot)
        - Drift threshold: Snapshot if drift >= 25 AND at least 3 days passed
        
        Args:
            drift_score: Calculated drift score (0-100)
            last_snapshot_date: Timestamp of last snapshot (None if first)
            now: Current time (for testing)
        
        Returns:
            Tuple of (should_snapshot, reason)
        """
        if now is None:
            # Use timezone-aware UTC time to match PostgreSQL TIMESTAMP WITH TIME ZONE
            now = datetime.now(timezone.utc)
        
        # First snapshot ever
        if last_snapshot_date is None:
            return True, "first_snapshot"
        
        # Ensure last_snapshot_date is timezone-aware
        if last_snapshot_date.tzinfo is None:
            last_snapshot_date = last_snapshot_date.replace(tzinfo=timezone.utc)
        
        # Calculate days since last snapshot
        days_since_last = (now - last_snapshot_date).total_seconds() / 86400
        
        # Max 30 days rule - force snapshot
        if days_since_last >= 30:
            return True, f"max_interval_reached_{int(days_since_last)}_days"
        
        # Min 3 days rule - don't spam
        if days_since_last < 3:
            return False, f"too_soon_{round(days_since_last, 1)}_days"
        
        # Drift-based decision (between 3-30 days)
        if drift_score >= self.DRIFT_THRESHOLD:
            return True, f"drift_threshold_exceeded_{drift_score:.1f}"
        
        return False, f"insufficient_drift_{drift_score:.1f}"
    
    def _calculate_category_drift(
        self,
        current_items: List[Dict],
        snapshot_data: Dict
    ) -> float:
        """
        Compare category distribution using Jensen-Shannon divergence.
        Returns 0-100 score (0 = identical, 100 = completely different)
        """
        current_dist = self._get_distribution(current_items, 'category')
        snapshot_dist = snapshot_data.get('category_distribution', {})
        
        return self._jensen_shannon_distance(current_dist, snapshot_dist) * 100
    
    def _calculate_color_drift(
        self,
        current_items: List[Dict],
        snapshot_data: Dict
    ) -> float:
        """Compare color distribution"""
        current_dist = self._get_distribution(current_items, 'color')
        snapshot_dist = snapshot_data.get('color_distribution', {})
        
        return self._jensen_shannon_distance(current_dist, snapshot_dist) * 100
    
    def _calculate_brand_drift(
        self,
        current_items: List[Dict],
        snapshot_data: Dict
    ) -> float:
        """
        Measure brand novelty: % of current brands that weren't in snapshot.
        High drift = many new brands added
        """
        current_brands = {
            item.get('brand') 
            for item in current_items 
            if item.get('brand')
        }
        
        snapshot_brands = set(snapshot_data.get('top_brands', []))
        
        if not current_brands:
            return 0.0
        
        new_brands = current_brands - snapshot_brands
        novelty_ratio = len(new_brands) / len(current_brands)
        
        return novelty_ratio * 100
    
    def _calculate_formality_drift(
        self,
        current_items: List[Dict],
        snapshot_data: Dict
    ) -> float:
        """
        Compare average formality score.
        Uses absolute difference scaled to 0-100.
        """
        current_formality_scores = [
            item.get('formality', 5)  # Default to mid-formality
            for item in current_items
            if item.get('formality') is not None
        ]
        
        if not current_formality_scores:
            return 0.0
        
        current_avg = sum(current_formality_scores) / len(current_formality_scores)
        snapshot_avg = snapshot_data.get('avg_formality', 5.0)
        
        # Formality is 1-10 scale, so max difference is 9
        abs_diff = abs(current_avg - snapshot_avg)
        normalized_diff = (abs_diff / 9.0) * 100
        
        return normalized_diff
    
    def _get_distribution(
        self,
        items: List[Dict],
        field: str
    ) -> Dict[str, float]:
        """
        Get normalized distribution of a field across items.
        Returns dict with proportions (sums to 1.0)
        """
        if not items:
            return {}
        
        counts = Counter(item.get(field, 'unknown') for item in items)
        total = len(items)
        
        return {key: count / total for key, count in counts.items()}
    
    def _jensen_shannon_distance(
        self,
        dist1: Dict[str, float],
        dist2: Dict[str, float]
    ) -> float:
        """
        Calculate Jensen-Shannon distance between two probability distributions.
        Returns value between 0 (identical) and 1 (completely different).
        
        More stable than KL divergence, symmetric, and bounded.
        """
        # All unique keys from both distributions
        all_keys = set(dist1.keys()) | set(dist2.keys())
        
        if not all_keys:
            return 0.0
        
        # Convert to aligned probability vectors
        p = [dist1.get(k, 0.0) for k in all_keys]
        q = [dist2.get(k, 0.0) for k in all_keys]
        
        # Add small epsilon to avoid log(0)
        epsilon = 1e-10
        p = [x + epsilon for x in p]
        q = [x + epsilon for x in q]
        
        # Normalize to ensure they sum to 1
        p_sum = sum(p)
        q_sum = sum(q)
        p = [x / p_sum for x in p]
        q = [x / q_sum for x in q]
        
        # Calculate M = (P + Q) / 2
        m = [(p[i] + q[i]) / 2 for i in range(len(all_keys))]
        
        # Calculate KL(P||M) and KL(Q||M)
        kl_pm = sum(p[i] * math.log(p[i] / m[i]) for i in range(len(all_keys)))
        kl_qm = sum(q[i] * math.log(q[i] / m[i]) for i in range(len(all_keys)))
        
        # JS divergence = (KL(P||M) + KL(Q||M)) / 2
        js_divergence = (kl_pm + kl_qm) / 2
        
        # JS distance = sqrt(JS divergence)
        return math.sqrt(max(0, js_divergence))  # max(0, ...) handles numerical errors
