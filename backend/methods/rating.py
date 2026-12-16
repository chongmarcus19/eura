"""
Photo outfit rating for Eura's camera-invocation "rate me" / "how do I look" path.

`score_outfit_from_photo` scores the outfit in a live camera frame (Vision). The old
closet-based rating cluster (score_outfit_from_items / score_outfit / the scorecard
wrappers / rate_item_for_occasion / check_compatibility_visual) was removed — it read a
stored closet + the dormant generation pipeline and had no live caller.
"""

import json
import logging
import os
import sys
from pathlib import Path

# Feature flag for scorecard rating integration
# ENABLED: Testing scorecard integration with real scenarios (Feb 4, 2026)
USE_SCORECARD_RATING = os.getenv("USE_SCORECARD_RATING", "true").lower() == "true"

# Confidence threshold for photo extraction (per-field)
CONFIDENCE_THRESHOLD = 0.7  # 70% per-field confidence required

# Add backend to path for imports
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from dotenv import load_dotenv

from api.schemas import normalize_outfit_reasoning
from services.llm import get_openai_client

logger = logging.getLogger(__name__)


def _load_env():
    """Load environment variables from .env -- WITHOUT clobbering the real environment.

    MERGE NOTE: two people found this independently and fixed it two ways. PR #724 landed
    `os.environ.setdefault` on the hand-rolled parser; the state-ledger round landed
    `load_dotenv`. Same diagnosis, same day. This keeps `load_dotenv` and both sets of evidence,
    because #724's own docstring gives the argument for it -- "this now matches `utils.config`
    and every other loader in the codebase, which use `load_dotenv(...)`" -- and a hand-rolled
    parser that merely behaves like `load_dotenv` today will diverge the first time a value in
    `.env` is quoted, `export`-prefixed or multiline. Checked before choosing: the two parsers
    agree on all 48 keys currently in the file, so the difference is latent rather than active.

    WHAT WAS WRONG. This assigned `os.environ[key] = value` UNCONDITIONALLY at import, and
    `methods.rating` is pulled in by `controller.eura_controller` -> `handlers.rating_handlers`,
    so merely importing the controller silently replaced every variable the caller had exported.
    Nothing could be overridden from the environment once the controller was in the process.

    HOW BOTH OF US FOUND IT. A coaching-harness run pointed DATABASE_URL at a LOCAL Postgres so
    it could not seed test users into production, and its MCP child came up holding the PROD
    URL from `.env`. The prod-write guard (5592a026, added after 1,892 `@test.local` users
    leaked into the production users table) correctly refused. The guard was right; the
    environment reaching it was wrong -- and the obvious suspects, the subprocess boundary and
    dotenv's own default, were all innocent.

    WHAT IT RISKED IS WORSE THAN WHAT IT DID. No `EURA_*` wave flag is in `.env` today, so no
    arm of any past round was contaminated. The first one written there would have silently
    beaten every arm the probes set, on BOTH sides of every comparison, with nothing raised.

    `load_dotenv` defaults to `override=False`, which is the correct precedence: a `.env` file
    supplies what the environment has not already said.
    """
    load_dotenv(backend_path / ".env")


# Load environment on module import
_load_env()

# Prompt cache to avoid repeated disk reads
_prompt_cache = {}


def _get_openai_client():
    """Get cached OpenAI client for rating (gpt-4o-mini)."""
    return get_openai_client(model="gpt-4o-mini")


def _default_structured_fields() -> dict:
    """Default values for structured reasoning fields when unavailable."""
    return {
        "verdict": "",
        "reasons": [],
        "teaching_moment": None,
        "fix": None,
    }


def _try_extract_json(raw_text: str) -> dict | None:
    """
    Attempt to extract a JSON object from raw LLM text.

    Handles common LLM quirks:
    - Markdown fences (```json ... ```)
    - Preamble text before the opening brace ("Here's my analysis: {...")
    - Trailing text after the closing brace
    """
    if not raw_text or not isinstance(raw_text, str):
        return None

    text = raw_text.strip()

    # Strip markdown fences
    if text.startswith("```json"):
        text = text[7:]
    if text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    # Try direct parse first
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Find the first { and last } — extract the JSON object
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidate = text[first_brace : last_brace + 1]
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            pass

    return None


def _normalize_and_merge(result: dict, pipeline_score: float | None = None) -> dict:
    """Normalize LLM output and merge structured reasoning fields into result."""
    # If the LLM response failed JSON parsing, openai_client wraps it as
    # {"response": "<raw text>"}.  Try to re-extract JSON from that raw text
    # before falling through to the normalizer's hardcoded fallbacks.
    is_fallback = False
    if "response" in result and isinstance(result["response"], str) and "score" not in result:
        raw_text = result["response"]
        logger.debug(f"LLM returned raw text (first 300 chars): {raw_text[:300]}")
        extracted = _try_extract_json(raw_text)
        if extracted and isinstance(extracted, dict) and "score" in extracted:
            logger.info("Successfully re-extracted JSON from raw LLM response")
            # Preserve the raw text as 'response' but merge extracted fields
            result.update(extracted)
        else:
            logger.warning(f"Could not re-extract JSON from raw LLM response. First 200 chars: {raw_text[:200]!r}")
            is_fallback = True

    try:
        normalized = normalize_outfit_reasoning(result, pipeline_score=pipeline_score)
        # Merge structured fields back, keeping any extra fields from result
        for key in ("verdict", "reasons", "teaching_moment", "fix"):
            result[key] = normalized[key]
        # Ensure score is updated if normalizer changed it
        if "score" in normalized:
            result["score"] = normalized["score"]
        if is_fallback:
            logger.warning("Rating used normalizer fallback — LLM did not return parseable JSON")
    except Exception as e:
        logger.warning(f"Reasoning normalization failed: {e}. Adding defaults.")
        result.update(_default_structured_fields())
    return result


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

    with open(prompt_path) as f:
        content = f.read()

    # Cache for future use
    _prompt_cache[prompt_name] = content

    return content


def _build_style_preferences_context(user_profile: dict | None) -> str:
    """
    Build a context string describing user's style preferences from Pinterest
    and aesthetic fingerprint (style_dna).

    Args:
        user_profile: User profile dict with style_preferences + style_dna

    Returns:
        Formatted string to append to prompts, or empty string if no preferences
    """
    if not user_profile:
        return ""

    style_dna = user_profile.get("style_dna") or {}
    style_prefs = user_profile.get("style_preferences", {})

    if not style_dna and not style_prefs:
        return ""

    style_parts = []

    # Aesthetic fingerprint — the single most important signal for "coach
    # within the user's register, not away from it". If the user is streetwear,
    # oversized fits are correct, not a fix target. If the user is quiet luxury,
    # loud prints are off-brand. Without this, the scorer drifts toward a
    # generic "more tailored = better" baseline.
    broad_category = style_dna.get("broad_category")
    flavor = style_dna.get("flavor")
    palette_lean = style_dna.get("palette_lean")
    avoid = style_dna.get("avoid") or []

    if broad_category or flavor:
        register = ", ".join(filter(None, [broad_category, flavor]))
        style_parts.append(f"Aesthetic register: {register}")
    if palette_lean:
        style_parts.append(f"Palette lean: {palette_lean}")
    if avoid:
        style_parts.append(f"User avoids: {', '.join(str(a) for a in avoid[:3])}")

    # Overall style (Pinterest: overall_style, original: preferred_style)
    overall_style = style_prefs.get("overall_style") or style_prefs.get("preferred_style")
    if overall_style:
        style_parts.append(f"Their usual style: {overall_style}")

    # Color palette (Pinterest: color_palette, original: color_preferences)
    colors = style_prefs.get("color_palette") or style_prefs.get("color_preferences", [])
    if colors:
        style_parts.append(f"Preferred colors: {', '.join(colors[:5])}")

    # Style keywords/vibes (Pinterest: style_keywords, original: vibes)
    keywords = style_prefs.get("style_keywords") or style_prefs.get("vibes", [])
    if keywords:
        style_parts.append(f"Style vibes: {', '.join(keywords[:5])}")

    # Preferred fits (Pinterest-specific)
    fits = style_prefs.get("preferred_fits", [])
    if fits:
        style_parts.append(f"Preferred fits: {', '.join(fits[:3])}")

    # Aesthetic references (Pinterest-specific)
    aesthetics = style_prefs.get("aesthetic_references", [])
    if aesthetics:
        style_parts.append(f"Style influences: {', '.join(aesthetics[:3])}")

    if not style_parts:
        return ""

    return (
        "\n\nUSER'S PERSONAL STYLE:\n"
        + "\n".join(f"- {p}" for p in style_parts)
        + "\n\nEvaluate and coach WITHIN this register. Do not drift the advice "
        "toward a different aesthetic. A streetwear user wearing an oversized fit "
        "is doing streetwear correctly — not something to 'fix'. A quiet-luxury "
        "user wearing an oversized fit may be off-register — flag it gently. "
        "The register is the north star; occasion mismatches are the only "
        "reason to recommend moving away from it."
    )


async def score_outfit_from_photo(
    image_data: bytes,
    occasion: str = "Casual",
    season: str = "All seasons",
    weather: str = "Mild",
    user_context: str | None = None,
    reference_images: list[dict] | None = None,
    comparison_mode: bool = False,
    user_profile: dict | None = None,
) -> dict:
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
            "score": 0,
            "reasoning": "Invalid image data provided",
            "strengths": [],
            "improvements": [],
            **_default_structured_fields(),
        }

    if len(image_data) > 10 * 1024 * 1024:  # 10MB limit
        return {
            "score": 0,
            "reasoning": "Image too large (max 10MB)",
            "strengths": [],
            "improvements": [],
            **_default_structured_fields(),
        }

    logger.info(f"Scoring outfit from photo ({len(image_data)} bytes, {occasion}, comparison={comparison_mode})")

    # Check if we should compare to references
    if comparison_mode and reference_images:
        # Build comparison prompt based on reference type
        ref = reference_images[0]  # Use first reference
        ref_type = ref.get("type", "unknown")
        ref_desc = ref.get("description", "reference image")

        logger.info(f"Comparing to reference: {ref_type} - {ref_desc}")

        # Build context-aware comparison prompt from templates
        if ref_type == "outfit":
            prompt = _load_prompt("compare_outfit").format(occasion=occasion, season=season, weather=weather)
        elif ref_type == "inspiration":
            prompt = _load_prompt("compare_inspiration").format(
                occasion=occasion, season=season, weather=weather, ref_desc=ref_desc
            )
        elif ref_type == "location":
            prompt = _load_prompt("compare_location").format(ref_desc=ref_desc, season=season, weather=weather)
        else:
            # Unknown type - generic comparison
            prompt = _load_prompt("compare_generic").format(occasion=occasion, season=season)

        # Add user context if provided
        if user_context:
            prompt += f"\n\nUser Context: {user_context}"

        # Add user style preferences (from Pinterest)
        style_context = _build_style_preferences_context(user_profile)
        if style_context:
            prompt += style_context
            logger.info("Including user style preferences in comparison rating")

        # Build persona system message for comparison (same voice as single-image)
        from controller.eura_persona import get_system_prompt

        comp_system_msg = get_system_prompt("rating", user_context_block=style_context)

        # Call with both images
        try:
            client = _get_openai_client()
            images = [image_data, ref["data"]]
            result = await client.analyze_with_vision_async(prompt, images, system_message=comp_system_msg)
            # Normalize structured reasoning fields for comparison result
            result = _normalize_and_merge(result)
            elapsed = time.time() - start_time
            logger.info(f"✓ Comparison scored: {result.get('score', 0)}/10 in {elapsed:.2f}s")
            return result
        except Exception as e:
            logger.error(f"Comparison failed: {e}")
            # Fall back to single image analysis
            comparison_mode = False

    if not comparison_mode or not reference_images:
        # Standard single-image analysis
        # Load and format prompt
        prompt_template = _load_prompt("score_outfit_structured_from_photo")

        # Add user context if provided
        context_text = f"\nUser Context: {user_context}" if user_context else ""

        # Add user style preferences context (from Pinterest)
        style_context = _build_style_preferences_context(user_profile)
        if style_context:
            logger.info("Including user style preferences in rating prompt")

        prompt = prompt_template.format(occasion=occasion, season=season, weather=weather) + context_text

        # Build persona system message (style context goes into system message as passthrough)
        from controller.eura_persona import get_system_prompt

        system_msg = get_system_prompt("rating", user_context_block=style_context)

        # Call OpenAI Vision API
        try:
            client = _get_openai_client()
            result = await client.analyze_with_vision_async(prompt, [image_data], system_message=system_msg)

            # Normalize structured reasoning fields
            result = _normalize_and_merge(result)

            elapsed = time.time() - start_time
            logger.info(f"✓ Outfit from photo scored: {result.get('score', 0)}/10 in {elapsed:.2f}s")
            return result
        except Exception as e:
            elapsed = time.time() - start_time
            logger.error(f"Failed to score outfit from photo: {e} (after {elapsed:.2f}s)")
            return {
                "score": 0,
                "reasoning": f"Error during analysis: {e!s}",
                "strengths": [],
                "improvements": [],
                **_default_structured_fields(),
            }
