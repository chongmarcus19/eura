"""
Color Palette Analyzer using GPT-4o Vision.

Analyzes selfie images to determine a user's seasonal color palette.
Uses the existing OpenAIClient for Vision API calls, with structured
JSON output and validation against the 13 known seasonal palettes.
"""

import logging
import io
import json
from pathlib import Path
from typing import Dict, Optional
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)


# 13 seasonal color palettes
VALID_SEASONS = {
    "Warm Spring", "Cool Spring", "Light Spring", "Bright Spring",
    "Soft Summer", "Cool Summer", "Light Summer",
    "Soft Autumn", "Warm Autumn", "Deep Autumn",
    "Cool Winter", "Deep Winter", "Bright Winter"
}

# Case-insensitive lookup: "cool winter" → "Cool Winter"
_SEASON_LOOKUP = {s.lower(): s for s in VALID_SEASONS}

_PROMPT_PATH = Path(__file__).parent / "prompts" / "color_palette_analysis.txt"


def _load_analysis_prompt() -> str:
    """Load the analysis prompt from the external text file."""
    with open(_PROMPT_PATH, 'r') as f:
        return f.read().strip()


def preprocess_image(image_data: bytes) -> bytes:
    """
    Preprocess selfie image before sending to GPT-4o Vision.

    - Resize to max 1024px on longest edge
    - Convert to JPEG at 85% quality
    - Validate minimum size (200x200)

    Args:
        image_data: Raw image bytes

    Returns:
        Preprocessed JPEG bytes

    Raises:
        ValueError: If image is too small or invalid
    """
    try:
        img = Image.open(io.BytesIO(image_data))
    except Exception:
        raise ValueError("Invalid image data. Please provide a valid JPEG or PNG image.")

    # Log source format for debugging (AVIF, HEIC, etc. may have rendering issues)
    src_format = img.format or 'unknown'
    if src_format.upper() in ('AVIF', 'HEIF', 'HEIC'):
        logger.info(f"Converting from {src_format} format — color rendering may vary")

    # Apply EXIF orientation (phones store raw sensor data + EXIF rotation tag)
    img = ImageOps.exif_transpose(img)

    # Convert RGBA/palette/any non-RGB to RGB
    if img.mode != 'RGB':
        img = img.convert('RGB')

    width, height = img.size

    # Reject too-small images
    if width < 200 or height < 200:
        raise ValueError(
            f"Image too small ({width}x{height}). "
            "Please provide an image at least 200x200 pixels for reliable color extraction."
        )

    # Resize to max 1024px on longest edge
    max_dim = 1024
    if max(width, height) > max_dim:
        if width > height:
            new_width = max_dim
            new_height = int(height * (max_dim / width))
        else:
            new_height = max_dim
            new_width = int(width * (max_dim / height))
        img = img.resize((new_width, new_height), Image.LANCZOS)
        logger.info(f"Resized image from {width}x{height} to {new_width}x{new_height}")

    # Convert to JPEG at 85% quality
    buffer = io.BytesIO()
    img.save(buffer, format='JPEG', quality=85)
    result = buffer.getvalue()

    logger.info(f"Preprocessed image: {len(image_data)} -> {len(result)} bytes")
    return result


def analyze_color_palette(image_data: bytes) -> Dict:
    """
    Analyze a selfie to determine the user's seasonal color palette.

    Uses GPT-4o Vision with temperature=0 for maximum determinism.
    Validates the returned season against known palettes.
    Retries once if the response is invalid.

    Args:
        image_data: Raw image bytes (JPEG or PNG)

    Returns:
        Dict with season, undertone, depth, contrast, best_colors,
        avoid_colors, confidence, and reasoning.

    Raises:
        ValueError: If image is invalid or too small
        RuntimeError: If GPT-4o fails to return valid results after retry
    """
    from services.llm.openai_client import OpenAIClient

    # Preprocess image
    processed_image = preprocess_image(image_data)

    # Load prompt from file each call so edits take effect without restart
    prompt = _load_analysis_prompt()

    client = OpenAIClient(model="gpt-4o")

    # Try up to 2 times
    for attempt in range(2):
        try:
            result = client.analyze_with_vision(
                prompt=prompt,
                images=[processed_image],
                max_tokens=2000,
                temperature=0,
                response_format={"type": "json_object"}
            )

            logger.info(f"Attempt {attempt + 1}: Raw GPT-4o result: {result}")

            # Validate the result has required fields
            if not isinstance(result, dict):
                logger.warning(f"Attempt {attempt + 1}: GPT-4o returned non-dict response: {type(result)}")
                continue

            # If JSON parsing failed in openai_client, it returns {"response": raw_text}
            # Try to extract JSON from the raw text
            if 'response' in result and 'season' not in result:
                raw_text = result['response']
                if not raw_text:
                    logger.warning(f"Attempt {attempt + 1}: GPT-4o returned empty response (possibly truncated or refused)")
                    continue
                logger.info(f"Attempt {attempt + 1}: Got raw text response, trying to extract JSON")
                try:
                    # Try to find JSON in the raw text
                    cleaned = raw_text.strip()
                    # Remove markdown code blocks
                    if '```json' in cleaned:
                        cleaned = cleaned.split('```json')[1].split('```')[0].strip()
                    elif '```' in cleaned:
                        cleaned = cleaned.split('```')[1].split('```')[0].strip()
                    # Find JSON object
                    start = cleaned.find('{')
                    end = cleaned.rfind('}')
                    if start >= 0 and end > start:
                        cleaned = cleaned[start:end + 1]
                    result = json.loads(cleaned)
                except (json.JSONDecodeError, IndexError) as e:
                    logger.warning(f"Attempt {attempt + 1}: Could not extract JSON from raw text: {e}")
                    continue

            raw_season = result.get('season', '')
            # Case-insensitive season matching
            season = _SEASON_LOOKUP.get(raw_season.lower().strip()) if raw_season else None
            if season is None:
                logger.warning(
                    f"Attempt {attempt + 1}: Invalid season '{raw_season}'. "
                    f"Valid seasons: {VALID_SEASONS}"
                )
                continue

            # Ensure all required fields exist with defaults
            validated = {
                'season': season,
                'undertone': result.get('undertone', 'neutral-warm'),
                'depth': result.get('depth', 'medium'),
                'chroma': result.get('chroma', 'clear'),
                'best_colors': result.get('best_colors', []),
                'avoid_colors': result.get('avoid_colors', []),
                'confidence': min(1.0, max(0.0, float(result.get('confidence', 0.7)))),
                'quality_note': result.get('quality_note', 'clean_image'),
                'reasoning': result.get('reasoning', ''),
            }

            logger.info(
                f"Color palette analysis complete: {validated['season']} "
                f"(confidence: {validated['confidence']:.2f})"
            )
            return validated

        except Exception as e:
            logger.error(f"Attempt {attempt + 1} failed: {e}")
            if attempt == 1:
                raise

    raise RuntimeError(
        "Could not determine color palette after 2 attempts. "
        "The image may not contain a clear face, or lighting conditions may be too unusual. "
        "Please try with a well-lit, front-facing selfie, or choose your palette manually."
    )
