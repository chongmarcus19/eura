"""
Reverse Visual Search for Clothing Items

Performs reverse image lookup to find canonical product representations of user-uploaded items.
Uses SerpAPI Google Lens for visual search.
"""

import os
import json
import base64
import requests
import logging
from typing import List, Dict, Any, Optional, Tuple
from pathlib import Path
import numpy as np
from PIL import Image
import io

logger = logging.getLogger(__name__)

# Load environment variables
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from .reverse_search_config import (
    REVERSE_SEARCH_CONFIG,
    get_display_priority,
    should_use_canonical,
    get_confidence_level
)

# Import S3 uploader
try:
    import sys
    from pathlib import Path
    backend_path = Path(__file__).parent.parent
    if str(backend_path) not in sys.path:
        sys.path.insert(0, str(backend_path))
    from utils.s3_uploader import S3Uploader
    from services.llm.openai_client import OpenAIClient
except ImportError as e:
    S3Uploader = None
    OpenAIClient = None
    logger.warning(f"Optional imports not available: {e}")


class ReverseSearchService:
    """
    Reverse visual search using SerpAPI Google Lens.
    
    PRODUCTION TODO: Implement LLM normalization + Google Shopping pipeline
    -----------------------------------------------------------------------
    Current: Google Lens → return lifestyle/outfit photos (not ideal)
    
    Production approach:
    1. Google Lens (SerpAPI) - identify the item
    2. LLM normalization - extract structured product info:
       - brand (e.g., "Nike")
       - model (e.g., "Air Force 1")
       - subtype (e.g., "low-top sneaker")
       - color (e.g., "white")
    3. Google Shopping search (SerpAPI) - query with normalized product name
    4. Rank results:
       - Shopping results > Lens results
       - E-commerce domains (nike.com, zappos.com) > Social (pinterest.com)
       - Clean background heuristic (solid color, centered product)
    5. Fallback to best Lens result if no clean Shopping image found
    
    This will give us proper canonical product images instead of outfit photos.
    
    Usage:
        service = ReverseSearchService(api_key="your_serpapi_key")
        
        # From image path
        results = service.search_from_path("shoe.jpg", category="shoes")
        
        # From PIL Image
        results = service.search_from_image(pil_image, category="shoes")
        
        # From bytes
        results = service.search_from_bytes(image_bytes, category="shoes")
    """
    
    def __init__(self, api_key: str = None, s3_uploader: S3Uploader = None, openai_client: OpenAIClient = None):
        """
        Initialize reverse search service.
        
        Args:
            api_key: SerpAPI key (defaults to SERPAPI_KEY env var)
            s3_uploader: S3Uploader instance (optional, will create if needed)
            openai_client: OpenAIClient instance for LLM normalization (optional)
        """
        self.api_key = api_key or os.getenv("SERPAPI_KEY")
        if not self.api_key:
            logger.warning("No SerpAPI key provided - searches will fail")
        
        self.base_url = "https://serpapi.com/search.json"
        self.max_results = REVERSE_SEARCH_CONFIG['max_results']
        self.min_confidence = REVERSE_SEARCH_CONFIG['min_confidence']
        
        # Initialize S3 uploader
        if s3_uploader:
            self.s3_uploader = s3_uploader
        elif S3Uploader:
            try:
                self.s3_uploader = S3Uploader()
                logger.info("S3 uploader initialized")
            except Exception as e:
                logger.warning(f"Could not initialize S3 uploader: {e}")
                self.s3_uploader = None
        else:
            self.s3_uploader = None
        
        # Initialize OpenAI client for LLM normalization
        if openai_client:
            self.openai_client = openai_client
        elif OpenAIClient:
            try:
                self.openai_client = OpenAIClient(model="gpt-4o-mini")
                logger.info("OpenAI client initialized for product normalization (gpt-4o-mini)")
            except Exception as e:
                logger.warning(f"Could not initialize OpenAI client: {e}")
                self.openai_client = None
        else:
            self.openai_client = None
    
    def search_from_path(
        self, 
        image_path: str, 
        category: str = "shoes"
    ) -> Dict[str, Any]:
        """
        Reverse search from image file path.
        
        Args:
            image_path: Path to image file
            category: Item category (shoes, tops, pants, etc.)
            
        Returns:
            Search result dict with matches and metadata
        """
        image = Image.open(image_path).convert('RGB')
        return self.search_from_image(image, category)
    
    def search_from_image(
        self, 
        image: Image.Image, 
        category: str = "shoes"
    ) -> Dict[str, Any]:
        """
        Reverse search from PIL Image.
        
        Args:
            image: PIL Image object
            category: Item category
            
        Returns:
            Search result dict
        """
        # Convert to bytes
        buffer = io.BytesIO()
        image.save(buffer, format='JPEG', quality=95)
        image_bytes = buffer.getvalue()
        
        return self.search_from_bytes(image_bytes, category)
    
    def search_from_bytes(
        self, 
        image_bytes: bytes, 
        category: str = "shoes"
    ) -> Dict[str, Any]:
        """
        Reverse search from image bytes.
        
        Args:
            image_bytes: Image data as bytes
            category: Item category
            
        Returns:
            {
                'success': bool,
                'category': str,
                'matches': [
                    {
                        'product_id': str,
                        'title': str,
                        'source': str,
                        'price': str,
                        'image_url': str,
                        'product_url': str,
                        'confidence': float,
                        'is_exact_match': bool
                    }
                ],
                'best_match': dict or None,
                'recommended_display': 'canonical' or 'user_photo',
                'confidence_level': 'high', 'medium', or 'low'
            }
        """
        if not self.api_key:
            logger.error("No SerpAPI key - cannot perform search")
            return self._empty_result(category)
        
        if not self.s3_uploader:
            logger.error("No S3 uploader configured - cannot upload image for reverse search")
            return self._empty_result(category, error="S3 not configured")
        
        temp_url = None
        try:
            # Upload image to S3 and get presigned URL
            logger.info(f"Uploading image to S3...")
            temp_url = self.s3_uploader.upload_image(image_bytes, expires_in=300)
            logger.info(f"Image uploaded, got presigned URL")
            
            # SerpAPI Google Lens with image URL
            params = {
                "engine": "google_lens",
                "url": temp_url,
                "api_key": self.api_key
            }
            
            logger.info(f"Performing Google Lens search for {category}...")
            response = requests.get(self.base_url, params=params, timeout=30)
            
            # Debug: Log response details
            logger.info(f"SerpAPI Response Status: {response.status_code}")
            if response.status_code != 200:
                logger.error(f"SerpAPI Error Response: {response.text[:500]}")
            
            response.raise_for_status()
            data = response.json()
            
            # Parse Google Lens results
            lens_matches = self._parse_google_lens_results(data, category)
            logger.info(f"Found {len(lens_matches)} Google Lens matches")
            
            # Use LLM to normalize product identity and get better search query
            search_query = self._normalize_product_with_llm(data, category)
            shopping_matches = []
            if search_query:
                shopping_matches = self._search_google_shopping(search_query, category)
                logger.info(f"Found {len(shopping_matches)} Google Shopping matches")
            
            # Combine and rank results
            all_matches = self._rank_combined_results(shopping_matches, lens_matches, category)
            
            # Determine best match and display recommendation
            best_match = all_matches[0] if all_matches else None
            best_confidence = best_match['confidence'] if best_match else 0.0
            
            recommended_display = get_display_priority(category, best_confidence)
            confidence_level = get_confidence_level(best_confidence)
            
            logger.info(f"Total {len(all_matches)} ranked matches. Best confidence: {best_confidence:.2f}")
            
            return {
                'success': True,
                'category': category,
                'matches': all_matches[:self.max_results],
                'best_match': best_match,
                'recommended_display': recommended_display,
                'confidence_level': confidence_level,
                'search_query': search_query,  # Include for debugging
                'shopping_count': len(shopping_matches),
                'lens_count': len(lens_matches)
            }
        except requests.exceptions.RequestException as e:
            logger.error(f"SerpAPI request failed: {e}")
            return self._empty_result(category, error=str(e))
        except Exception as e:
            logger.error(f"Reverse search error: {e}", exc_info=True)
            return self._empty_result(category, error=str(e))
        finally:
            # Clean up: delete temporary image from S3
            if temp_url and self.s3_uploader:
                try:
                    logger.info("Cleaning up temporary S3 image...")
                    self.s3_uploader.delete_image(temp_url)
                except Exception as e:
                    logger.warning(f"Could not delete temp image: {e}")
    
    def _extract_search_query_from_lens(
        self, 
        lens_data: Dict[str, Any],
        category: str
    ) -> Optional[str]:
        """
        Extract a product search query from Google Lens results.
        
        Uses the top visual match titles to construct a search query
        for Google Shopping.
        
        Args:
            lens_data: Google Lens API response
            category: Item category (shoes, tops, etc.)
            
        Returns:
            Search query string or None
        """
        visual_matches = lens_data.get("visual_matches", [])
        if not visual_matches:
            return None
        
        # Get title from top match
        top_match = visual_matches[0]
        title = top_match.get('title', '')
        
        if not title:
            return None
        
        # Clean up title - remove site names, prices, etc.
        # Simple approach: take first part before common delimiters
        for delimiter in [' - ', ' | ', ' @ ', ' on ', ' at ']:
            if delimiter in title:
                title = title.split(delimiter)[0]
                break
        
        # Add category for better results
        query = f"{title} {category}"
        logger.info(f"Extracted search query: {query}")
        return query
    
    def _normalize_product_with_llm(
        self,
        lens_data: Dict[str, Any],
        category: str
    ) -> Optional[str]:
        """
        Use LLM to extract structured product identity from Google Lens results.
        
        Analyzes multiple Lens results to identify brand, model, and key attributes,
        then constructs a precise search query for Google Shopping.
        
        Args:
            lens_data: Google Lens API response
            category: Item category (shoes, tops, etc.)
            
        Returns:
            Normalized search query string or None
        """
        if not self.openai_client:
            logger.warning("OpenAI client not available - falling back to basic extraction")
            return self._extract_search_query_from_lens(lens_data, category)
        
        visual_matches = lens_data.get("visual_matches", [])
        if not visual_matches:
            return None
        
        # Get top 5 matches for analysis
        top_matches = visual_matches[:5]
        titles = [match.get('title', '') for match in top_matches if match.get('title')]
        sources = [match.get('source', '') for match in top_matches if match.get('source')]
        
        if not titles:
            return None
        
        # Build context for LLM
        context = f"Category: {category}\n\nTop search results:\n"
        for i, (title, source) in enumerate(zip(titles, sources), 1):
            context += f"{i}. {title} (from {source})\n"
        
        # LLM prompt for product normalization
        prompt = f"""You are analyzing reverse image search results to identify a specific product.

{context}

Based on these search results, extract the product identity:

1. **Brand**: The manufacturer/brand name (e.g., Nike, Timberland, Adidas)
2. **Model**: Specific product model/name (e.g., "Air Force 1", "6-Inch Premium Boot")
3. **Type**: Product type/silhouette (e.g., "sneaker", "work boot", "jacket")
4. **Color**: Primary color (e.g., "white", "wheat", "black")
5. **Key features**: Any notable features (e.g., "waterproof", "steel toe", "leather")

Look for consensus across multiple results. If multiple results mention the same brand/model, that's likely correct.

Return a JSON object with this structure:
{{
    "brand": "Brand name or null",
    "model": "Model name or null",
    "type": "{category}",
    "color": "Primary color or null",
    "features": ["feature1", "feature2"],
    "search_query": "Optimized Google Shopping search query"
}}

The search_query should be concise but specific enough to find the exact product.
Example: "Timberland 6 inch premium waterproof boot wheat" or "Nike Air Force 1 white low"

Return only valid JSON, no other text."""

        try:
            # Call OpenAI to normalize product info
            logger.info("Calling LLM to normalize product identity...")
            response = self.openai_client.client.chat.completions.create(
                model="gpt-4o-mini",  # Cheaper model for text-only task
                messages=[
                    {"role": "system", "content": "You are a product identification expert. Return only valid JSON."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.3,  # Low temperature for consistency
                max_tokens=300
            )
            
            response_text = response.choices[0].message.content.strip()
            
            # Parse JSON response
            # Remove markdown code blocks if present
            if response_text.startswith("```"):
                response_text = response_text.split("```")[1]
                if response_text.startswith("json"):
                    response_text = response_text[4:]
            
            product_info = json.loads(response_text)
            search_query = product_info.get('search_query')
            
            logger.info(f"LLM normalized product: {json.dumps(product_info, indent=2)}")
            logger.info(f"Generated search query: {search_query}")
            
            return search_query
            
        except Exception as e:
            logger.warning(f"LLM normalization failed: {e}, falling back to basic extraction")
            return self._extract_search_query_from_lens(lens_data, category)
    
    def _rank_combined_results(
        self,
        shopping_matches: List[Dict[str, Any]],
        lens_matches: List[Dict[str, Any]],
        category: str
    ) -> List[Dict[str, Any]]:
        """
        Rank and combine Google Shopping + Google Lens results.
        
        Ranking strategy:
        1. Shopping results first (they're product pages with clean images)
        2. E-commerce domain Lens results
        3. Other Lens results
        
        Within each group, sort by confidence.
        
        Args:
            shopping_matches: Results from Google Shopping
            lens_matches: Results from Google Lens
            category: Item category
            
        Returns:
            Ranked list of all matches
        """
        # E-commerce domains to prioritize
        ECOMMERCE_DOMAINS = [
            'nike.com', 'adidas.com', 'zappos.com', 'footlocker.com',
            'amazon.com', 'nordstrom.com', 'macys.com', 'athleta.com',
            'lululemon.com', 'gap.com', 'oldnavy.com', 'hm.com',
            'zara.com', 'uniqlo.com', 'asos.com', 'shopbop.com'
        ]
        
        # Mark result types and boost shopping results
        for match in shopping_matches:
            match['result_type'] = 'shopping'
            match['rank_score'] = match['confidence'] + 0.3  # Boost shopping results
        
        # Categorize lens results by domain
        ecommerce_lens = []
        other_lens = []
        
        for match in lens_matches:
            match['result_type'] = 'lens'
            product_url = match.get('product_url', '').lower()
            
            # Check if it's an e-commerce domain
            is_ecommerce = any(domain in product_url for domain in ECOMMERCE_DOMAINS)
            
            if is_ecommerce:
                match['rank_score'] = match['confidence'] + 0.15  # Boost e-commerce Lens results
                ecommerce_lens.append(match)
            else:
                match['rank_score'] = match['confidence']  # No boost for social/blog results
                other_lens.append(match)
        
        # Combine: Shopping → E-commerce Lens → Other Lens
        all_results = shopping_matches + ecommerce_lens + other_lens
        
        # Sort within each group by rank_score
        all_results.sort(key=lambda x: x['rank_score'], reverse=True)
        
        # Remove rank_score before returning (internal field)
        for match in all_results:
            match.pop('rank_score', None)
        
        return all_results
    
    def _search_google_shopping(
        self,
        query: str,
        category: str
    ) -> List[Dict[str, Any]]:
        """
        Search Google Shopping for product images.
        
        Args:
            query: Search query string
            category: Item category
            
        Returns:
            List of shopping result matches
        """
        if not self.api_key or not query:
            return []
        
        try:
            params = {
                "engine": "google_shopping",
                "q": query,
                "api_key": self.api_key,
                "num": min(self.max_results, 10)  # Limit shopping results
            }
            
            logger.info(f"Performing Google Shopping search: {query}")
            response = requests.get(self.base_url, params=params, timeout=30)
            response.raise_for_status()
            data = response.json()
            
            return self._parse_google_shopping_results(data, category)
            
        except Exception as e:
            logger.warning(f"Google Shopping search failed: {e}")
            return []
    
    def _parse_google_shopping_results(
        self,
        data: Dict[str, Any],
        category: str
    ) -> List[Dict[str, Any]]:
        """
        Parse Google Shopping API response.
        
        Args:
            data: SerpAPI Shopping response
            category: Item category
            
        Returns:
            List of standardized match dicts
        """
        matches = []
        shopping_results = data.get("shopping_results", [])
        
        for idx, result in enumerate(shopping_results):
            title = result.get('title', 'Unknown Product')
            source = result.get('source', '')
            link = result.get('link', '')
            thumbnail = result.get('thumbnail', '')
            price = result.get('price', '')
            
            # Shopping results are high confidence (they're actual products for sale)
            confidence = 0.85 - (idx * 0.05)  # Start at 0.85, decay slowly
            confidence = max(confidence, 0.60)  # Floor at 0.60
            
            matches.append({
                'product_id': f"shopping_{idx}",
                'title': title,
                'source': source,
                'price': price,
                'image_url': thumbnail,
                'product_url': link,
                'confidence': round(confidence, 3),
                'is_exact_match': False,  # Shopping results are category matches, not visual matches
                'result_type': 'shopping'  # Mark as shopping result for ranking
            })
        
        return matches
    
    def _parse_google_lens_results(
        self, 
        data: Dict[str, Any], 
        category: str
    ) -> List[Dict[str, Any]]:
        """
        Parse Google Lens API response into standardized matches.
        
        Args:
            data: SerpAPI response JSON
            category: Item category
            
        Returns:
            List of match dicts sorted by confidence
        """
        matches = []
        
        # Google Lens returns visual matches in different sections
        visual_matches = data.get("visual_matches", [])
        
        for idx, match in enumerate(visual_matches):
            # Skip if missing required fields
            if REVERSE_SEARCH_CONFIG['require_product_url'] and not match.get('link'):
                continue
            if REVERSE_SEARCH_CONFIG['require_image'] and not match.get('thumbnail'):
                continue
            
            # Extract data
            title = match.get('title', 'Unknown Product')
            source = match.get('source', '')
            link = match.get('link', '')
            thumbnail = match.get('thumbnail', '')
            price = match.get('price', {}).get('value', '') if isinstance(match.get('price'), dict) else ''
            
            # Calculate confidence (Google Lens doesn't provide explicit scores)
            # Use position as proxy: first results are more confident
            # Also boost if it's marked as exact match or has price
            position_score = max(0.9 - (idx * 0.1), 0.3)  # Decays from 0.9 to 0.3
            
            has_price = bool(price)
            is_shopping_result = 'shop' in link.lower() or 'buy' in link.lower()
            
            confidence = position_score
            if has_price:
                confidence = min(confidence + 0.1, 1.0)
            if is_shopping_result:
                confidence = min(confidence + 0.05, 1.0)
            
            # Check for exact match indicators
            is_exact = match.get('position', 999) == 1 or 'exact' in title.lower()
            
            # Skip low confidence matches
            if confidence < self.min_confidence:
                continue
            
            matches.append({
                'product_id': match.get('position', idx),
                'title': title,
                'source': source,
                'price': price,
                'image_url': thumbnail,
                'product_url': link,
                'confidence': round(confidence, 3),
                'is_exact_match': is_exact,
                'result_type': 'lens'  # Mark as lens result for ranking
            })
        
        # Sort by confidence descending
        matches.sort(key=lambda x: x['confidence'], reverse=True)
        
        return matches
    
    def _empty_result(self, category: str, error: str = None) -> Dict[str, Any]:
        """Return empty result structure."""
        return {
            'success': False,
            'category': category,
            'matches': [],
            'best_match': None,
            'recommended_display': 'user_photo',  # Fallback to user photo
            'confidence_level': 'low',
            'error': error
        }


def select_best_shoe(segmented_items: List[Dict]) -> Optional[Dict]:
    """
    Select the best shoe from SegFormer output for reverse search.
    
    Prioritizes:
    1. Highest weighted_score (visibility + confidence)
    2. Largest coverage (most complete shoe visible)
    3. Left shoe over right (arbitrary tiebreaker)
    
    Args:
        segmented_items: List of items from SegFormer extract_clothing_items
        
    Returns:
        Best shoe item dict or None
    """
    # Filter for shoes only
    shoes = [
        item for item in segmented_items 
        if item.get('label', '').lower() in ['left-shoe', 'right-shoe']
    ]
    
    if not shoes:
        logger.warning("No shoes found in segmented items")
        return None
    
    # Sort by weighted_score (primary) then coverage (secondary)
    shoes.sort(
        key=lambda x: (x.get('weighted_score', 0), x.get('coverage', 0)), 
        reverse=True
    )
    
    best_shoe = shoes[0]
    logger.info(
        f"Selected {best_shoe['label']} with weighted_score={best_shoe.get('weighted_score', 0):.2f}, "
        f"coverage={best_shoe.get('coverage', 0):.2f}"
    )
    
    return best_shoe


# =============================================================================
# Convenience Functions
# =============================================================================

def reverse_search_clothing_item(
    image_path: str,
    category: str = "shoes",
    api_key: str = None
) -> Dict[str, Any]:
    """
    Convenience function for quick reverse search.
    
    Args:
        image_path: Path to clothing item image
        category: Item category
        api_key: SerpAPI key (optional)
        
    Returns:
        Search results dict
    """
    service = ReverseSearchService(api_key=api_key)
    return service.search_from_path(image_path, category)
