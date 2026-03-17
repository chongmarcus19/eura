#!/usr/bin/env python3
"""
Style Profile Extractor (Option B Implementation).

Extracts user style preferences from Pinterest pins using:
1. Marqo-FashionCLIP embeddings for all pins
2. K-Means clustering to find style themes
3. GPT-4V semantic analysis on representative images
4. Combined output: embedding + semantic preferences

Cost-optimized: ~$0.20-0.30 per user (vs $2-3 for full GPT-4V)
"""

import asyncio
import base64
import io
import logging
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass, field

import numpy as np
from sklearn.cluster import KMeans
from PIL import Image

from services.llm.openai_client import async_call_with_retry

logger = logging.getLogger(__name__)


@dataclass
class StyleCluster:
    """Represents a style theme cluster"""
    cluster_id: int
    center: np.ndarray
    pin_count: int
    representative_images: List[bytes] = field(default_factory=list)
    representative_urls: List[str] = field(default_factory=list)


@dataclass
class StyleProfile:
    """Complete user style profile"""
    # Quantitative (embedding)
    style_dna_embedding: np.ndarray  # 512-dim aggregated embedding
    
    # Qualitative (semantic)
    style_preferences: Dict[str, Any]  # GPT-4V extracted preferences
    
    # Metadata
    pin_count: int
    cluster_count: int
    confidence: float  # Based on sample size


# Fashion verification queries for filtering non-fashion pins
FASHION_VERIFICATION_QUERIES = [
    "clothing outfit",
    "fashion clothes",
    "dress shirt pants shoes",
]

# Required fields for valid GPT-4V style preferences response
REQUIRED_PREFERENCE_FIELDS = ["overall_style", "color_palette", "style_keywords"]
OPTIONAL_PREFERENCE_FIELDS = [
    "preferred_fits", "patterns", "formality_range",
    "seasonal_vibe", "brands_similar_to", "avoid", "standout_elements",
    "aesthetic_references"  # Cultural/era influences (e.g., "90s hip-hop", "Japanese workwear")
]


class StyleProfileExtractor:
    """
    Extracts comprehensive style profiles from Pinterest pins.
    
    Usage:
        extractor = StyleProfileExtractor(fashionclip, openai_client)
        
        profile = await extractor.extract_profile(
            pin_images=[(url, image_bytes), ...],
            num_clusters=6
        )
        
        # profile.style_dna_embedding -> 512-dim vector
        # profile.style_preferences -> {"overall_style": "casual minimalist", ...}
    """
    
    def __init__(
        self, 
        fashionclip,  # AsyncFashionCLIP instance
        openai_client=None,  # Optional OpenAI client for GPT-4V
        min_pins_for_clustering: int = 10,
        default_clusters: int = 6,
        representatives_per_cluster: int = 2,
        fashion_similarity_threshold: float = 0.12  # Calibrated for Marqo-FashionCLIP
    ):
        """
        Initialize style profile extractor.
        
        Args:
            fashionclip: AsyncFashionCLIP instance for embeddings
            openai_client: OpenAI client for GPT-4V (optional, skip semantic if None)
            min_pins_for_clustering: Minimum pins needed for clustering
            default_clusters: Default number of style clusters
            representatives_per_cluster: How many images per cluster for GPT-4V
            fashion_similarity_threshold: Min similarity to be considered fashion (0-1)
        """
        self.fashionclip = fashionclip
        self.openai_client = openai_client
        self.min_pins_for_clustering = min_pins_for_clustering
        self.default_clusters = default_clusters
        self.representatives_per_cluster = representatives_per_cluster
        self.fashion_similarity_threshold = fashion_similarity_threshold
    
    async def extract_profile(
        self,
        pin_images: List[Tuple[str, bytes]],  # List of (url, image_bytes)
        num_clusters: int = None,
        skip_semantic: bool = False
    ) -> StyleProfile:
        """
        Extract complete style profile from pin images.
        
        Args:
            pin_images: List of (url, image_bytes) tuples
            num_clusters: Number of clusters (auto-determined if None)
            skip_semantic: Skip GPT-4V analysis (just return embedding)
            
        Returns:
            StyleProfile with embedding and semantic preferences
        """
        if not pin_images:
            raise ValueError("No pin images provided")
        
        logger.info(f"Extracting style profile from {len(pin_images)} pins...")
        
        # Step 1: Generate embeddings for all pins
        embeddings, valid_pins = await self._generate_embeddings(pin_images)
        
        if len(embeddings) < 3:
            logger.warning(f"Only {len(embeddings)} valid embeddings, skipping clustering")
            # Just aggregate without clustering
            style_dna = self._aggregate_embeddings(embeddings)
            return StyleProfile(
                style_dna_embedding=style_dna,
                style_preferences={},
                pin_count=len(embeddings),
                cluster_count=0,
                confidence=min(1.0, len(embeddings) / 50)
            )
        
        # Step 2: Cluster embeddings
        clusters = self._cluster_embeddings(
            embeddings, 
            valid_pins,
            num_clusters or self._determine_cluster_count(len(embeddings))
        )
        
        # Step 3: Select representative images
        representatives = self._select_representatives(clusters, valid_pins, embeddings)
        
        # Step 4: GPT-4V semantic analysis (if available)
        style_preferences = {}
        if not skip_semantic and self.openai_client:
            style_preferences = await self._analyze_with_gpt4v(representatives)
        
        # Step 5: Aggregate embeddings into style DNA
        style_dna = self._aggregate_embeddings(embeddings)
        
        # Calculate confidence based on sample size
        confidence = min(1.0, len(embeddings) / 50)
        
        profile = StyleProfile(
            style_dna_embedding=style_dna,
            style_preferences=style_preferences,
            pin_count=len(embeddings),
            cluster_count=len(clusters),
            confidence=confidence
        )
        
        logger.info(
            f"Style profile extracted: {len(embeddings)} pins, "
            f"{len(clusters)} clusters, confidence={confidence:.2f}"
        )
        
        return profile
    
    async def _generate_embeddings(
        self,
        pin_images: List[Tuple[str, bytes]],
        filter_non_fashion: bool = True
    ) -> Tuple[List[np.ndarray], List[Tuple[str, bytes]]]:
        """
        Generate embeddings for all pin images, filtering non-fashion content.
        
        Args:
            pin_images: List of (url, image_bytes) tuples
            filter_non_fashion: Whether to filter out non-fashion pins
        
        Returns:
            Tuple of (embeddings list, valid pin_images list)
        """
        embeddings = []
        valid_pins = []
        filtered_count = 0
        
        logger.info(f"Generating embeddings for {len(pin_images)} images...")
        
        for i, (url, image_bytes) in enumerate(pin_images):
            try:
                embedding = await self.fashionclip.get_image_embedding(image_bytes)
                if embedding is not None:
                    # Filter non-fashion content
                    if filter_non_fashion:
                        is_fashion = await self._is_fashion_content(embedding)
                        if not is_fashion:
                            logger.debug(f"Filtered non-fashion pin: {url[:50]}...")
                            filtered_count += 1
                            continue
                    
                    embeddings.append(embedding)
                    valid_pins.append((url, image_bytes))
                    
                    if (i + 1) % 20 == 0:
                        logger.info(f"  Processed {i + 1}/{len(pin_images)} images")
            except Exception as e:
                logger.warning(f"Failed to embed image {i}: {e}")
                continue
        
        logger.info(
            f"Generated {len(embeddings)} valid embeddings "
            f"(filtered {filtered_count} non-fashion pins)"
        )
        return embeddings, valid_pins
    
    async def _is_fashion_content(
        self,
        embedding: np.ndarray
    ) -> bool:
        """
        Verify that an embedding represents fashion content.
        
        Uses FashionCLIP text similarity to check if image
        is clothing/fashion related vs food, decor, etc.
        
        Args:
            embedding: Image embedding (512-dim)
            
        Returns:
            True if content appears to be fashion-related
        """
        if not self.fashionclip:
            return True  # Can't verify without model
        
        try:
            max_similarity = 0.0
            for query in FASHION_VERIFICATION_QUERIES:
                # Get similarity between image embedding and fashion text
                similarity = await self.fashionclip.text_image_similarity(
                    query, embedding
                )
                max_similarity = max(max_similarity, similarity)
            
            is_fashion = max_similarity >= self.fashion_similarity_threshold
            
            if not is_fashion:
                logger.debug(
                    f"Non-fashion detected: max_similarity={max_similarity:.3f} "
                    f"< threshold={self.fashion_similarity_threshold}"
                )
            
            return is_fashion
            
        except Exception as e:
            logger.warning(f"Fashion verification failed: {e}")
            return True  # Include by default on error
    
    def _determine_cluster_count(self, n_samples: int) -> int:
        """Determine optimal cluster count based on sample size"""
        if n_samples < 10:
            return min(3, n_samples)
        elif n_samples < 30:
            return min(5, n_samples // 5)
        elif n_samples < 60:
            return 6
        else:
            return min(8, n_samples // 10)
    
    def _cluster_embeddings(
        self,
        embeddings: List[np.ndarray],
        pin_images: List[Tuple[str, bytes]],
        n_clusters: int
    ) -> List[StyleCluster]:
        """
        Cluster embeddings using K-Means.
        
        Returns:
            List of StyleCluster objects
        """
        logger.info(f"Clustering {len(embeddings)} embeddings into {n_clusters} groups...")
        
        # Stack embeddings
        X = np.stack(embeddings)
        
        # Fit K-Means
        kmeans = KMeans(n_clusters=n_clusters, random_state=42, n_init=10)
        labels = kmeans.fit_predict(X)
        
        # Build cluster objects
        clusters = []
        for cluster_id in range(n_clusters):
            mask = labels == cluster_id
            cluster_embeddings = X[mask]
            
            clusters.append(StyleCluster(
                cluster_id=cluster_id,
                center=kmeans.cluster_centers_[cluster_id],
                pin_count=int(mask.sum())
            ))
        
        # Sort by size (largest first)
        clusters.sort(key=lambda c: c.pin_count, reverse=True)
        
        logger.info(f"Clusters: {[c.pin_count for c in clusters]}")
        return clusters
    
    def _select_representatives(
        self,
        clusters: List[StyleCluster],
        pin_images: List[Tuple[str, bytes]],
        embeddings: List[np.ndarray]
    ) -> List[Tuple[str, bytes]]:
        """
        Select representative images closest to each cluster center.
        
        Returns:
            List of (url, image_bytes) for representative images
        """
        representatives = []
        X = np.stack(embeddings)
        
        # Refit to get labels
        n_clusters = len(clusters)
        centers = np.stack([c.center for c in clusters])
        
        # Calculate distances to each center
        for cluster in clusters:
            # Find indices of points in this cluster
            distances = np.linalg.norm(X - cluster.center, axis=1)
            
            # Get indices sorted by distance (closest first)
            closest_indices = np.argsort(distances)
            
            # Select top N representatives from this cluster
            count = 0
            for idx in closest_indices:
                if count >= self.representatives_per_cluster:
                    break
                
                url, image_bytes = pin_images[idx]
                representatives.append((url, image_bytes))
                cluster.representative_urls.append(url)
                cluster.representative_images.append(image_bytes)
                count += 1
        
        logger.info(f"Selected {len(representatives)} representative images")
        return representatives
    
    async def _analyze_with_gpt4v(
        self,
        representative_images: List[Tuple[str, bytes]]
    ) -> Dict[str, Any]:
        """
        Analyze representative images with GPT-4V to extract semantic preferences.
        
        Returns:
            Dict with style preferences
        """
        if not self.openai_client:
            logger.warning("No OpenAI client - skipping GPT-4V analysis")
            return {}
        
        logger.info(f"Analyzing {len(representative_images)} images with GPT-4V...")
        
        # Prepare images for GPT-4V
        image_contents = []
        for i, (url, image_bytes) in enumerate(representative_images[:12]):  # Limit to 12
            try:
                # Convert to base64
                base64_image = base64.b64encode(image_bytes).decode('utf-8')
                
                # Determine image type
                if image_bytes[:3] == b'\xff\xd8\xff':
                    media_type = "image/jpeg"
                elif image_bytes[:8] == b'\x89PNG\r\n\x1a\n':
                    media_type = "image/png"
                else:
                    media_type = "image/jpeg"  # Default
                
                image_contents.append({
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{media_type};base64,{base64_image}",
                        "detail": "low"  # Use low detail to reduce cost
                    }
                })
            except Exception as e:
                logger.warning(f"Failed to encode image {i}: {e}")
                continue
        
        if not image_contents:
            logger.warning("No valid images for GPT-4V")
            return {}
        
        # Build prompt
        prompt = """Analyze these fashion images from a user's Pinterest boards to understand their style preferences.

Based on these images, provide a JSON object describing the user's fashion taste:

{
    "overall_style": "2-3 word summary (e.g., 'casual minimalist', 'streetwear urban')",
    "color_palette": ["primary colors they prefer"],
    "preferred_fits": ["relaxed", "oversized", "fitted", "tailored", etc.],
    "style_keywords": ["5-8 keywords describing their aesthetic"],
    "patterns": ["solid", "striped", "graphic", etc.],
    "formality_range": "casual to formal scale (e.g., 'casual to smart-casual')",
    "seasonal_vibe": "which seasons their style suits",
    "brands_similar_to": ["2-3 brands with similar aesthetic"],
    "aesthetic_references": ["cultural/era influences, e.g., '90s hip-hop', 'Japanese workwear', 'Scandinavian minimalism'"],
    "avoid": ["styles/elements they seem to avoid"],
    "standout_elements": ["unique aspects of their style"]
}

Return ONLY the JSON object, no other text."""

        try:
            response = await async_call_with_retry(
                self.openai_client,
                model="gpt-4o",  # GPT-4V/GPT-4o for vision
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            *image_contents
                        ]
                    }
                ],
                max_tokens=500,
                temperature=0.3
            )
            
            # Parse response
            result_text = response.choices[0].message.content.strip()
            
            # Clean up JSON (remove markdown code blocks if present)
            if result_text.startswith("```"):
                result_text = result_text.split("```")[1]
                if result_text.startswith("json"):
                    result_text = result_text[4:]
            if result_text.endswith("```"):
                result_text = result_text[:-3]
            
            import json
            try:
                preferences = json.loads(result_text.strip())
            except json.JSONDecodeError as e:
                logger.error(f"GPT-4V returned invalid JSON: {e}")
                return {"error": "invalid_json", "raw_response": result_text[:200]}
            
            # Validate the response has required fields
            preferences = self._validate_preferences(preferences)
            
            logger.info(f"GPT-4V analysis complete: {preferences.get('overall_style', 'unknown')}")
            return preferences
            
        except Exception as e:
            logger.error(f"GPT-4V analysis failed: {e}")
            return {"error": str(e)}
    
    def _validate_preferences(
        self,
        preferences: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Validate and normalize GPT-4V style preferences response.
        
        Ensures required fields exist and have valid types.
        
        Args:
            preferences: Raw parsed JSON from GPT-4V
            
        Returns:
            Validated preferences dict with defaults for missing fields
        """
        validated = {}
        
        # Check required fields
        missing_required = []
        for field in REQUIRED_PREFERENCE_FIELDS:
            if field in preferences:
                validated[field] = preferences[field]
            else:
                missing_required.append(field)
        
        if missing_required:
            logger.warning(f"GPT-4V response missing required fields: {missing_required}")
            validated["_partial"] = True
            validated["_missing_fields"] = missing_required
        
        # Copy optional fields if present
        for field in OPTIONAL_PREFERENCE_FIELDS:
            if field in preferences:
                validated[field] = preferences[field]
        
        # Ensure list fields are actually lists
        list_fields = ["color_palette", "style_keywords", "preferred_fits", 
                       "patterns", "brands_similar_to", "avoid", "standout_elements",
                       "aesthetic_references"]
        for field in list_fields:
            if field in validated and not isinstance(validated[field], list):
                # Convert string to single-item list
                validated[field] = [validated[field]] if validated[field] else []
        
        # Ensure string fields are strings
        string_fields = ["overall_style", "formality_range", "seasonal_vibe"]
        for field in string_fields:
            if field in validated and not isinstance(validated[field], str):
                validated[field] = str(validated[field]) if validated[field] else ""
        
        return validated
    
    def _aggregate_embeddings(self, embeddings: List[np.ndarray]) -> np.ndarray:
        """
        Aggregate embeddings into single style DNA vector.
        
        Uses mean aggregation with L2 normalization.
        """
        if not embeddings:
            return np.zeros(512)
        
        # Stack and mean
        stacked = np.stack(embeddings)
        mean_embedding = np.mean(stacked, axis=0)
        
        # L2 normalize
        norm = np.linalg.norm(mean_embedding)
        if norm > 0:
            mean_embedding = mean_embedding / norm
        
        return mean_embedding


# Convenience function
async def extract_style_profile(
    pin_images: List[Tuple[str, bytes]],
    fashionclip,
    openai_client=None,
    num_clusters: int = 6
) -> StyleProfile:
    """
    Quick function to extract style profile.
    
    Args:
        pin_images: List of (url, image_bytes) tuples
        fashionclip: AsyncFashionCLIP instance
        openai_client: Optional OpenAI client for semantic analysis
        num_clusters: Number of style clusters
        
    Returns:
        StyleProfile with embedding and preferences
    """
    extractor = StyleProfileExtractor(fashionclip, openai_client)
    return await extractor.extract_profile(pin_images, num_clusters)
