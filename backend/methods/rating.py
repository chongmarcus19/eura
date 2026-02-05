"""
Rating methods for Mira closet system.
Provides outfit scoring, item-occasion matching, and compatibility checking.
"""

import json
import logging
import os
from typing import List, Dict, Optional
from pathlib import Path
import sys

# Feature flag for scorecard rating integration
# ENABLED: Testing scorecard integration with real scenarios (Feb 4, 2026)
USE_SCORECARD_RATING = os.getenv('USE_SCORECARD_RATING', 'true').lower() == 'true'

# Confidence threshold for photo extraction (per-field)
CONFIDENCE_THRESHOLD = 0.7  # 70% per-field confidence required

# Add backend to path for imports
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from methods.retrieval import get_items_by_ids, get_item_by_id
from services.llm import OpenAIClient

# Import structural scoring from generation module (lazy to avoid circular imports)
_score_outfit_against_targets = None

def _get_score_outfit_against_targets():
    """Lazy import to avoid circular dependency"""
    global _score_outfit_against_targets
    if _score_outfit_against_targets is None:
        from methods.generation import score_outfit_against_targets
        _score_outfit_against_targets = score_outfit_against_targets
    return _score_outfit_against_targets

logger = logging.getLogger(__name__)

# Load .env file if it exists
def _load_env():
    """Load environment variables from .env file"""
    env_path = backend_path / ".env"
    if env_path.exists():
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, value = line.split('=', 1)
                    os.environ[key] = value

# Load environment on module import
_load_env()

# Lazy-loaded OpenAI client
_openai_client = None

# Prompt cache to avoid repeated disk reads
_prompt_cache = {}

def _get_openai_client():
    """Get or create OpenAI client"""
    global _openai_client
    if _openai_client is None:
        _openai_client = OpenAIClient()
    return _openai_client


def _format_item_details(item: Dict, include_fit: bool = False, include_occasion: bool = False, include_semantics: bool = True) -> str:
    """
    Format item details for prompt inclusion.
    
    Args:
        item: Item dictionary with category, color, style, semantic_data
        include_fit: Include fit information
        include_occasion: Include occasion tags
        include_semantics: Include formality, vibes, tone for better rating context
        
    Returns:
        Formatted string with item details
    """
    semantic = item.get('semantic_data', {})
    
    # Get display name if available
    display_name = semantic.get('display_name', item.get('category', 'Unknown item'))
    
    details = f"""Name: {display_name}
Category: {item.get('category', 'Unknown')}
Color: {item.get('color', semantic.get('color', 'Unknown'))}
Style: {item.get('style', semantic.get('style', 'Unknown'))}
Material: {semantic.get('material', 'Unknown')}
Pattern: {semantic.get('pattern', 'Unknown')}"""
    
    # Add formality, vibes, tone for better rating context
    if include_semantics:
        formality = semantic.get('formality')
        if formality is not None:
            details += f"\nFormality: {formality}/10"
        
        vibes = semantic.get('vibes')
        if vibes and isinstance(vibes, list):
            details += f"\nVibes: {', '.join(vibes)}"
        
        tone = semantic.get('tone')
        if tone:
            details += f"\nTone: {tone}"
        
        seasonality = semantic.get('seasonality')
        if seasonality:
            details += f"\nSeasonality: {seasonality}"
    
    if include_fit:
        details += f"\nFit: {semantic.get('fit', 'Unknown')}"
    
    if include_occasion:
        details += f"\nOccasion tags: {semantic.get('occasion', 'Unknown')}"
    
    return details


def _load_prompt(prompt_name: str) -> str:
    """
    Load prompt template from prompts/ folder (with caching)
    
    Args:
        prompt_name: Name of prompt file (without .txt extension)
        
    Returns:
        Prompt template string
    """
    # Check cache first
    if prompt_name in _prompt_cache:
        return _prompt_cache[prompt_name]
    
    # Load from disk
    prompts_dir = Path(__file__).parent / "prompts"
    prompt_path = prompts_dir / f"{prompt_name}.txt"
    
    if not prompt_path.exists():
        raise FileNotFoundError(f"Prompt file not found: {prompt_path}")
    
    with open(prompt_path, 'r') as f:
        content = f.read()
    
    # Cache for future use
    _prompt_cache[prompt_name] = content
    
    return content


def _build_style_preferences_context(user_profile: Optional[Dict]) -> str:
    """
    Build a context string describing user's style preferences from Pinterest.
    
    Args:
        user_profile: User profile dict with style_preferences
        
    Returns:
        Formatted string to append to prompts, or empty string if no preferences
    """
    if not user_profile:
        return ""
    
    style_prefs = user_profile.get('style_preferences', {})
    if not style_prefs:
        return ""
    
    style_parts = []
    
    # Overall style (Pinterest: overall_style, original: preferred_style)
    overall_style = style_prefs.get('overall_style') or style_prefs.get('preferred_style')
    if overall_style:
        style_parts.append(f"Their usual style: {overall_style}")
    
    # Color palette (Pinterest: color_palette, original: color_preferences)
    colors = style_prefs.get('color_palette') or style_prefs.get('color_preferences', [])
    if colors:
        style_parts.append(f"Preferred colors: {', '.join(colors[:5])}")
    
    # Style keywords/vibes (Pinterest: style_keywords, original: vibes)
    keywords = style_prefs.get('style_keywords') or style_prefs.get('vibes', [])
    if keywords:
        style_parts.append(f"Style vibes: {', '.join(keywords[:5])}")
    
    # Preferred fits (Pinterest-specific)
    fits = style_prefs.get('preferred_fits', [])
    if fits:
        style_parts.append(f"Preferred fits: {', '.join(fits[:3])}")
    
    # Aesthetic references (Pinterest-specific)
    aesthetics = style_prefs.get('aesthetic_references', [])
    if aesthetics:
        style_parts.append(f"Style influences: {', '.join(aesthetics[:3])}")
    
    if not style_parts:
        return ""
    
    return "\n\nUSER'S PERSONAL STYLE (from their Pinterest):\n" + "\n".join(f"- {p}" for p in style_parts) + "\n\nConsider how well this outfit aligns with their personal style preferences."


def score_outfit_from_photo(
    image_data: bytes,
    occasion: str = "Casual",
    season: str = "All seasons",
    weather: str = "Mild",
    user_context: Optional[str] = None,
    reference_images: Optional[List[Dict]] = None,
    comparison_mode: bool = False,
    user_profile: Optional[Dict] = None
) -> Dict:
    """
    Rate an outfit from a photo of person wearing it (Detectron workflow).
    
    Args:
        image_data: Raw image bytes (person wearing outfit)
        occasion: Event or occasion (e.g., "Business Meeting", "Date Night")
        season: Season context (e.g., "Summer", "Winter")
        weather: Weather conditions (e.g., "Hot", "Cold", "Rainy")
        user_context: Optional context (e.g., "Prefer bright colors", "Athletic build")
        reference_images: Optional list of reference image dicts for comparison
        comparison_mode: If True, compare outfit to reference images
        user_profile: Optional user profile with style_preferences from Pinterest
    
    Returns:
        Dictionary with:
        {
            'score': float (0-10),
            'reasoning': str,
            'strengths': List[str],
            'improvements': List[str]
        }
    
    Use Cases:
        - User takes photo of current outfit: "How do I look?"
        - Rate outfit before leaving house
        - Get real-time styling feedback
        - Try-on analysis
    """
    import time
    start_time = time.time()
    
    # Input validation
    if not image_data or not isinstance(image_data, bytes):
        return {
            'score': 0,
            'reasoning': "Invalid image data provided",
            'strengths': [],
            'improvements': []
        }
    
    if len(image_data) > 10 * 1024 * 1024:  # 10MB limit
        return {
            'score': 0,
            'reasoning': "Image too large (max 10MB)",
            'strengths': [],
            'improvements': []
        }
    
    logger.info(f"Scoring outfit from photo ({len(image_data)} bytes, {occasion}, comparison={comparison_mode})")
    
    # Check if we should compare to references
    if comparison_mode and reference_images:
        # Build comparison prompt based on reference type
        ref = reference_images[0]  # Use first reference
        ref_type = ref.get('type', 'unknown')
        ref_desc = ref.get('description', 'reference image')
        
        logger.info(f"Comparing to reference: {ref_type} - {ref_desc}")
        
        # Build context-aware comparison prompt
        if ref_type == 'outfit':
            prompt = f"""Compare these two outfits (Image 1 is current, Image 2 is reference).

CONTEXT:
- Occasion: {occasion}
- Season: {season}
- Weather: {weather}

Analyze:
1. How well does the current outfit match the reference style?
2. Color palette comparison
3. Formality level alignment
4. What works well in the comparison?
5. What could be adjusted to match better?

Provide a rating (0-10) for how well the current outfit captures the reference style.

Respond in JSON format:
{{
  "score": <number 0-10>,
  "reasoning": "<detailed comparison>",
  "strengths": ["<what matches well>", "<another strength>"],
  "improvements": ["<how to match reference better>", "<another suggestion>"]
}}
"""
        elif ref_type == 'inspiration':
            prompt = f"""Compare the current outfit (Image 1) to the style inspiration (Image 2).

CONTEXT:
- Occasion: {occasion}
- Season: {season}
- Weather: {weather}
- Inspiration: {ref_desc}

Analyze:
1. Does the outfit capture the vibe/aesthetic of the inspiration?
2. Color palette alignment
3. Mood and energy match
4. Style coherence
5. How to better embody the inspiration

Provide a rating (0-10) for how well the outfit captures the inspiration.

Respond in JSON format:
{{
  "score": <number 0-10>,
  "reasoning": "<detailed vibe comparison>",
  "strengths": ["<what captures the vibe>", "<another strength>"],
  "improvements": ["<how to match inspiration better>", "<another suggestion>"]
}}
"""
        elif ref_type == 'location':
            prompt = f"""Evaluate if the current outfit (Image 1) is appropriate for the destination shown (Image 2).

CONTEXT:
- Destination: {ref_desc}
- Season: {season}
- Weather: {weather}

Analyze:
1. Does the outfit fit the location's climate and vibe?
2. Appropriate for local culture/style?
3. Practical for activities at this destination?
4. Color palette matches environment?
5. Suggestions to better fit the destination

Provide a rating (0-10) for destination appropriateness.

Respond in JSON format:
{{
  "score": <number 0-10>,
  "reasoning": "<detailed destination fit analysis>",
  "strengths": ["<what works for this location>", "<another strength>"],
  "improvements": ["<how to fit destination better>", "<another suggestion>"]
}}
"""
        else:
            # Unknown type - generic comparison
            prompt = f"""Compare the outfit in Image 1 to Image 2.

CONTEXT:
- Occasion: {occasion}
- Season: {season}

Provide styling feedback on how well they align.

Respond in JSON format:
{{
  "score": <number 0-10>,
  "reasoning": "<comparison details>",
  "strengths": ["<strength 1>", "<strength 2>"],
  "improvements": ["<suggestion 1>", "<suggestion 2>"]
}}
"""
        
        # Add user context if provided
        if user_context:
            prompt += f"\n\nUser Context: {user_context}"
        
        # Add user style preferences (from Pinterest)
        style_context = _build_style_preferences_context(user_profile)
        if style_context:
            prompt += style_context
            logger.info("Including user style preferences in comparison rating")
        
        # Call with both images
        try:
            client = _get_openai_client()
            images = [image_data, ref['data']]
            result = client.analyze_with_vision(prompt, images)
        except Exception as e:
            logger.error(f"Comparison failed: {e}")
            # Fall back to single image analysis
            comparison_mode = False
    
    if not comparison_mode or not reference_images:
        # Standard single-image analysis
        # Load and format prompt
        prompt_template = _load_prompt("score_outfit_from_photo")
        
        # Add user context if provided
        context_text = f"\nUser Context: {user_context}" if user_context else ""
        
        # Add user style preferences context (from Pinterest)
        style_context = _build_style_preferences_context(user_profile)
        if style_context:
            logger.info("Including user style preferences in rating prompt")
        
        prompt = prompt_template.format(
            occasion=occasion,
            season=season,
            weather=weather
        ) + context_text + style_context
        
        # Call OpenAI Vision API
        try:
            client = _get_openai_client()
            result = client.analyze_with_vision(prompt, [image_data])
        
            elapsed = time.time() - start_time
            logger.info(f"✓ Outfit from photo scored: {result.get('score', 0)}/10 in {elapsed:.2f}s")
            return result
        except Exception as e:
            elapsed = time.time() - start_time
            logger.error(f"Failed to score outfit from photo: {e} (after {elapsed:.2f}s)")
            return {
                'score': 0,
                'reasoning': f"Error during analysis: {str(e)}",
                'strengths': [],
                'improvements': []
            }


def score_outfit_from_items(
    item_ids: List[str],
    occasion: str = "Casual",
    season: str = "All seasons",
    weather: str = "Mild",
    targets: Optional[Dict] = None,
    user_profile: Optional[Dict] = None
) -> Dict:
    """
    Rate an outfit from closet items (saved outfit combinations).
    
    Combines deterministic structural scoring with GPT-4 natural language feedback.
    When targets are provided, pre-computes scores that GPT-4 can reference for
    consistent, rule-based feedback.
    
    Args:
        item_ids: List of clothing item IDs that make up the outfit
        occasion: Event or occasion (e.g., "Business Meeting", "Date Night")
        season: Season context (e.g., "Summer", "Winter")
        weather: Weather conditions (e.g., "Hot", "Cold", "Rainy")
        targets: Optional target spec from infer_outfit_targets() for structural scoring
        user_profile: Optional user profile with style/color preferences
    
    Returns:
        Dictionary with:
        {
            'score': float (0-10),
            'reasoning': str,
            'strengths': List[str],
            'improvements': List[str],
            'structural_scores': Dict (if targets provided)
        }
    
    Use Cases:
        - Rate AI-generated outfit suggestions (with targets for context-aware feedback)
        - Score user's saved outfits
        - Compare multiple outfit options
        - Get styling feedback grounded in deterministic rules
    """
    import time
    start_time = time.time()
    
    # Input validation
    if not item_ids or not isinstance(item_ids, list):
        logger.warning("Empty or invalid item_ids provided")
        return {
            'score': 0,
            'reasoning': "No items provided",
            'strengths': [],
            'improvements': ["Add clothing items to the outfit"]
        }
    
    if len(item_ids) > 10:
        logger.warning(f"Too many items: {len(item_ids)}")
        return {
            'score': 0,
            'reasoning': "Too many items (maximum 10 items per outfit)",
            'strengths': [],
            'improvements': ["Reduce number of items"]
        }
    
    logger.info(f"Scoring outfit with {len(item_ids)} items for {occasion}")
    
    # Get items from database (with images)
    items = get_items_by_ids(item_ids, include_images=True)
    
    if not items:
        logger.error("No items found in database")
        return {
            'score': 0,
            'reasoning': "Items not found in database",
            'strengths': [],
            'improvements': []
        }
    
    # Format item details for prompt
    items_text = ""
    for i, item in enumerate(items, 1):
        items_text += f"\nItem {i}:\n"
        items_text += _format_item_details(item).replace('\n', '\n  ') + "\n"
    
    # Compute structural scores if targets provided
    structural_scores = None
    structural_context = ""
    if targets:
        try:
            score_fn = _get_score_outfit_against_targets()
            structural_scores = score_fn(items, targets, user_profile)
            
            # Format scores for prompt context (internal use only - GPT should not expose these numbers)
            structural_context = f"""

INTERNAL ANALYSIS (use to guide your feedback, but DO NOT mention percentages, scores, or "formality spread" to the user):
- Formality alignment: {'good' if structural_scores.get('avg_formality_score', 0) >= 0.7 else 'needs attention'}
- Style vibe match: {'strong' if structural_scores.get('avg_vibe_score', 0) >= 0.7 else 'could be better'}
- Color harmony: {'cohesive' if structural_scores.get('avg_palette_score', 0) >= 0.7 else 'mixed'}
- Matches their style: {'yes' if structural_scores.get('avg_profile_score', 0) >= 0.7 else 'somewhat'}
- Items work together: {'yes' if structural_scores.get('coherence_score', 0) >= 0.7 else 'some tension'}

IMPORTANT: Give natural, conversational feedback like a stylist friend would. 
DO NOT mention scores, percentages, "formality spread", or any numbers from this analysis.
Instead of "6-point formality spread", say something like "the t-shirt feels more casual than the trousers"."""
            
            logger.info(f"Structural scores computed: composite={structural_scores.get('composite_score', 0):.2f}")
        except Exception as e:
            logger.warning(f"Failed to compute structural scores: {e}")
    
    # Load and format prompt
    prompt_template = _load_prompt("score_outfit_from_items")
    prompt = prompt_template.format(
        items=items_text,
        occasion=occasion,
        season=season,
        weather=weather
    )
    
    # Append structural context if available
    if structural_context:
        prompt = prompt.replace(
            "Respond in JSON format:",
            structural_context + "\n\nRespond in JSON format:"
        )
    
    # Extract images
    images = [item['image_data'] for item in items if item.get('image_data')]
    
    if not images:
        logger.warning("No images available for items")
        return {
            'score': 0,
            'reasoning': "No images available for analysis",
            'strengths': [],
            'improvements': []
        }
    
    # Call OpenAI Vision API
    try:
        client = _get_openai_client()
        result = client.analyze_with_vision(prompt, images)
        raw_score = result.get('score', 0)
        
        # Apply scorecard adjustments (gated by feature flag)
        if USE_SCORECARD_RATING and targets:
            try:
                from methods.scorecard_gates import ScorecardGates
                from methods.scorecard_penalties import ScorecardPenalties
                from methods.scorecard_adapter import normalize_outfit, build_canonical_targets
                
                # Normalize items for scorecard
                # Items already have semantic_data with formality/warmth - pass through
                normalized_items = normalize_outfit([{
                    'item_id': item.get('item_id', item.get('id', f'temp-{idx}')),
                    'category': item.get('category'),
                    'semantic_data': item.get('semantic_data', {})
                } for idx, item in enumerate(items)])
                
                # Build targets from occasion/season/weather
                canonical_targets = build_canonical_targets(occasion, season, weather)
                
                # Check gates and penalties
                gates = ScorecardGates()
                penalties = ScorecardPenalties()
                
                gate_results = gates.check_all_gates(normalized_items, canonical_targets)
                penalty_results = penalties.check_all_penalties(normalized_items, canonical_targets)
                
                gate_cap = min((g.score_cap for g in gate_results), default=10.0)
                total_penalty = sum(p.penalty_amount for p in penalty_results if p.triggered)
                
                # Apply formula: penalty first, then cap
                final_score = max(0, min(gate_cap, raw_score - total_penalty))
                
                # Log adjustment
                if abs(final_score - raw_score) > 0.1:
                    triggered_gates = [g.gate_name.value for g in gate_results if g.triggered]
                    triggered_penalties = [p.penalty_name.value for p in penalty_results if p.triggered]
                    logger.info(
                        f"Scorecard adjusted: {raw_score:.1f} → {final_score:.1f} "
                        f"(cap={gate_cap:.1f}, penalty={total_penalty:.1f}, "
                        f"gates={triggered_gates}, penalties={triggered_penalties})"
                    )
                
                # Update result with scorecard metadata
                result['score'] = final_score
                result['raw_llm_score'] = raw_score
                result['gate_cap'] = gate_cap
                result['total_penalty'] = total_penalty
                result['triggered_gates'] = [g.gate_name.value for g in gate_results if g.triggered]
                result['triggered_penalties'] = [p.penalty_name.value for p in penalty_results if p.triggered]
                
            except Exception as e:
                logger.error(f"Scorecard adjustment failed, using raw score: {e}")
                # Fall through to use raw_score
        
        # Include structural scores in result if computed
        if structural_scores:
            result['structural_scores'] = structural_scores
        
        elapsed = time.time() - start_time
        logger.info(f"✓ Outfit scored: {result.get('score', 0)}/10 in {elapsed:.2f}s")
        return result
    except Exception as e:
        elapsed = time.time() - start_time
        logger.error(f"Failed to score outfit: {e} (after {elapsed:.2f}s)")
        return {
            'score': 0,
            'reasoning': f"Error during analysis: {str(e)}",
            'strengths': [],
            'improvements': []
        }


def rate_item_for_occasion(
    item_id: str,
    occasion: str
) -> Dict:
    """
    Rate how appropriate a single item is for a specific occasion.
    
    Args:
        item_id: UUID of the clothing item
        occasion: Event or occasion (e.g., "Job Interview", "Wedding", "Gym")
    
    Returns:
        Dictionary with:
        {
            'score': float (0-10),
            'appropriate': bool,
            'reasoning': str,
            'suggestions': str (styling tips)
        }
    
    Use Cases:
        - "Can I wear this to a business meeting?"
        - Filter closet by occasion appropriateness
        - Smart outfit suggestions for events
    """
    import time
    start_time = time.time()
    
    # Input validation
    if not item_id or not isinstance(item_id, str):
        return {
            'score': 0,
            'appropriate': False,
            'reasoning': "Invalid item_id provided",
            'suggestions': ""
        }
    
    if not occasion or not isinstance(occasion, str):
        return {
            'score': 0,
            'appropriate': False,
            'reasoning': "Invalid occasion provided",
            'suggestions': ""
        }
    
    logger.info(f"Rating item {item_id[:8]}... for occasion: {occasion}")
    
    # Get item from database (with image)
    item = get_item_by_id(item_id, include_image=True)
    
    if not item:
        logger.error(f"Item not found: {item_id}")
        return {
            'score': 0,
            'appropriate': False,
            'reasoning': "Item not found in database",
            'suggestions': ""
        }
    
    # Format item details
    item_text = _format_item_details(item, include_fit=True, include_occasion=True)
    
    # Load and format prompt
    prompt_template = _load_prompt("rate_item_occasion")
    prompt = prompt_template.format(
        item=item_text,
        occasion=occasion
    )
    
    # Get image
    image_data = item.get('image_data')
    if not image_data:
        logger.warning("No image available for item")
        return {
            'score': 0,
            'appropriate': False,
            'reasoning': "No image available for analysis",
            'suggestions': ""
        }
    
    # Call OpenAI Vision API
    try:
        client = _get_openai_client()
        result = client.analyze_with_vision(prompt, [image_data])
        
        elapsed = time.time() - start_time
        logger.info(f"✓ Item rated: {result.get('score', 0)}/10 for {occasion} in {elapsed:.2f}s")
        return result
    except Exception as e:
        elapsed = time.time() - start_time
        logger.error(f"Failed to rate item: {e} (after {elapsed:.2f}s)")
        return {
            'score': 0,
            'appropriate': False,
            'reasoning': f"Error during analysis: {str(e)}",
            'suggestions': ""
        }


def check_compatibility_visual(
    item1_id: str,
    item2_id: str
) -> Dict:
    """
    Check if two specific items are visually compatible.
    
    Args:
        item1_id: UUID of first item
        item2_id: UUID of second item
    
    Returns:
        Dictionary with:
        {
            'compatible': bool,
            'score': float (0-10),
            'reasoning': str,
            'styling_tips': str
        }
    
    Use Cases:
        - "Does this shirt go with these pants?"
        - User building outfit manually
        - Smart pairing suggestions
    
    Note: For "what matches this item from my closet",
    use get_matching_items() from retrieval instead.
    """
    import time
    start_time = time.time()
    
    # Input validation
    if not item1_id or not isinstance(item1_id, str):
        return {
            'compatible': False,
            'score': 0,
            'reasoning': "Invalid item1_id provided",
            'styling_tips': ""
        }
    
    if not item2_id or not isinstance(item2_id, str):
        return {
            'compatible': False,
            'score': 0,
            'reasoning': "Invalid item2_id provided",
            'styling_tips': ""
        }
    
    if item1_id == item2_id:
        return {
            'compatible': False,
            'score': 0,
            'reasoning': "Cannot compare item with itself",
            'styling_tips': ""
        }
    
    logger.info(f"Checking compatibility: {item1_id[:8]}... + {item2_id[:8]}...")
    
    # Get both items (with images)
    item1 = get_item_by_id(item1_id, include_image=True)
    item2 = get_item_by_id(item2_id, include_image=True)
    
    if not item1 or not item2:
        logger.error("One or both items not found")
        return {
            'compatible': False,
            'score': 0,
            'reasoning': "One or both items not found in database",
            'styling_tips': ""
        }
    
    # Format item details using helper function
    item1_text = _format_item_details(item1)
    item2_text = _format_item_details(item2)
    
    # Load and format prompt
    prompt_template = _load_prompt("check_compatibility")
    prompt = prompt_template.format(
        item1=item1_text,
        item2=item2_text
    )
    
    # Get images
    image1 = item1.get('image_data')
    image2 = item2.get('image_data')
    
    if not image1 or not image2:
        logger.warning("Missing images for one or both items")
        return {
            'compatible': False,
            'score': 0,
            'reasoning': "Images not available for analysis",
            'styling_tips': ""
        }
    
    # Call OpenAI Vision API with both images
    try:
        client = _get_openai_client()
        result = client.analyze_with_vision(prompt, [image1, image2])
        
        elapsed = time.time() - start_time
        logger.info(f"✓ Compatibility checked: {result.get('score', 0)}/10 in {elapsed:.2f}s")
        return result
    except Exception as e:
        elapsed = time.time() - start_time
        logger.error(f"Failed to check compatibility: {e} (after {elapsed:.2f}s)")
        return {
            'compatible': False,
            'score': 0,
            'reasoning': f"Error during analysis: {str(e)}",
            'styling_tips': ""
        }


# Convenience wrapper for backward compatibility
def score_outfit(
    item_ids_or_image: any,
    occasion: str = "Casual",
    season: str = "All seasons",
    weather: str = "Mild",
    user_context: Optional[str] = None
) -> Dict:
    """
    Smart wrapper that routes to appropriate scoring function.
    
    Args:
        item_ids_or_image: Either List[str] of item IDs, or bytes of image data
        occasion: Event or occasion
        season: Season context
        weather: Weather conditions
        user_context: Optional user context (only used for photo scoring)
    
    Returns:
        Rating dictionary with score, reasoning, strengths, improvements
    
    Example:
        # Score from photo
        score_outfit(image_bytes, "Office", "Winter")
        
        # Score from closet items
        score_outfit(["item-id-1", "item-id-2"], "Date Night")
    """
    if isinstance(item_ids_or_image, bytes):
        # Photo workflow
        return score_outfit_from_photo(
            item_ids_or_image, 
            occasion, 
            season, 
            weather, 
            user_context
        )
    elif isinstance(item_ids_or_image, list):
        # Item IDs workflow
        return score_outfit_from_items(
            item_ids_or_image,
            occasion,
            season,
            weather
        )
    else:
        raise TypeError("First argument must be either bytes (image) or List[str] (item_ids)")


async def score_outfit_with_scorecard_shadow(
    item_ids: List[str],
    occasion: str = "Casual",
    season: str = "All seasons", 
    weather: str = "Mild",
    targets: Optional[Dict] = None,
    user_profile: Optional[Dict] = None,
    openai_client = None  # Reuse existing client
) -> Dict:
    """
    Shadow mode: Compute BOTH old and new scores, log both, return OLD.
    
    This allows comparison without user impact.
    GATED: Only runs scorecard if USE_SCORECARD_SHADOW=true.
    
    Args:
        item_ids: List of item IDs
        occasion: Event type
        season: Season context
        weather: Weather description
        targets: Optional pre-built targets dict
        user_profile: User preferences
        openai_client: Async OpenAI client to reuse
        
    Returns:
        Legacy format dict (same as score_outfit_from_items)
    """
    import os
    import logging
    from methods.retrieval import get_items_by_ids
    from methods.outfit_scorecard import OutfitScorecard
    from methods.scorecard_adapter import scorecard_to_legacy_response, build_canonical_targets
    
    logger = logging.getLogger(__name__)
    
    # 1. Fetch items in batch
    items = get_items_by_ids(item_ids, include_images=True)
    if not items:
        return {
            'score': 0,
            'reasoning': "No valid items found",
            'strengths': [],
            'improvements': []
        }
    
    # 2. Build canonical targets
    if not targets:
        targets = build_canonical_targets(occasion, season, weather)
    
    # 3. Compute OLD score (what we return) - SYNC function
    old_result = score_outfit_from_items(
        item_ids=item_ids,
        occasion=occasion,
        season=season,
        weather=weather,
        user_profile=user_profile
    )
    
    # 4. GATED: Only compute NEW score if shadow mode enabled
    USE_SCORECARD_SHADOW = os.getenv('USE_SCORECARD_SHADOW', 'false').lower() == 'true'
    
    if USE_SCORECARD_SHADOW:
        try:
            # Reuse existing OpenAI client (dependency injection)
            if openai_client is None:
                from services.llm import OpenAIClient
                openai_client = OpenAIClient().async_client
                
            scorecard = OutfitScorecard(openai_client=openai_client)
            scorecard_result = await scorecard.evaluate(items, targets, include_fix=True)
            new_result = scorecard_to_legacy_response(scorecard_result)
            
            # 5. Log comparison for analysis
            logger.info(f"[SCORECARD_SHADOW] old={old_result.get('score'):.1f} "
                       f"new={new_result.get('score'):.1f} "
                       f"delta={new_result.get('score') - old_result.get('score'):.1f} "
                       f"gates={[g['name'] for g in new_result['gates'] if g['triggered']]} "
                       f"penalties={new_result['total_penalty']:.1f}")
        except Exception as e:
            logger.error(f"[SCORECARD_SHADOW] Failed: {e}", exc_info=True)
    
    # 6. Return OLD result (no user impact, no extra cost unless gated on)
    return old_result


async def score_outfit_with_scorecard(
    item_ids: List[str],
    occasion: str = "Casual",
    season: str = "All seasons",
    weather: str = "Mild",
    targets: Optional[Dict] = None,
    user_profile: Optional[Dict] = None,
    openai_client = None
) -> Dict:
    """
    Score outfit using scorecard (non-shadow - for analyze endpoint).
    
    Returns scorecard-based result with full dimensional breakdown.
    
    Args:
        item_ids: List of item IDs
        occasion: Event type
        season: Season context
        weather: Weather description
        targets: Optional pre-built targets dict
        user_profile: User preferences
        openai_client: Async OpenAI client to reuse
        
    Returns:
        Scorecard response dict with dimensions, gates, penalties
    """
    import logging
    from methods.retrieval import get_items_by_ids
    from methods.outfit_scorecard import OutfitScorecard
    from methods.scorecard_adapter import scorecard_to_legacy_response, build_canonical_targets
    
    logger = logging.getLogger(__name__)
    
    # 1. Fetch items
    items = get_items_by_ids(item_ids, include_images=True)
    if not items:
        return {
            'score': 0,
            'reasoning': "No valid items found",
            'strengths': [],
            'improvements': []
        }
    
    # 2. Build targets
    if not targets:
        targets = build_canonical_targets(occasion, season, weather)
    
    # 3. Run scorecard
    if openai_client is None:
        from services.llm import OpenAIClient
        openai_client = OpenAIClient().async_client
        
    scorecard = OutfitScorecard(openai_client=openai_client)
    scorecard_result = await scorecard.evaluate(items, targets, include_fix=True)
    
    # 4. Convert to legacy format
    return scorecard_to_legacy_response(scorecard_result)

