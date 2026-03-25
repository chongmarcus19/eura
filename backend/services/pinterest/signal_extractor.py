"""
Signal Extractor — Per-image style attribute extraction + thumbnail compression.

Single extraction module for both Pinterest onboarding and non-Pinterest uploads.
Each image produces one style_signal with GPT-4V-extracted attributes:
  { colors, formality, vibes, tone, season, patterns, aesthetic_notes }

Uses FashionCLIP pre-filter (via style_extractor._is_fashion_content) to skip
non-fashion pins before sending to GPT-4V, saving ~$0.02 per irrelevant image.
"""

import asyncio
import base64
import io
import json
import logging
from typing import Dict, List, Optional, Tuple

from PIL import Image

logger = logging.getLogger(__name__)

# GPT-4V prompt for per-image style signal extraction
SIGNAL_EXTRACTION_PROMPT = """Analyze this fashion image and extract style attributes.

Return ONLY valid JSON with these fields:
{
  "colors": ["list of 2-4 dominant colors in the outfit"],
  "formality": 5,
  "vibes": ["2-3 aesthetic/mood keywords, e.g. minimalist, streetwear, preppy"],
  "tone": "warm | cool | neutral",
  "season": "spring | summer | fall | winter | all-season",
  "patterns": ["solid", "striped", "plaid", "graphic", "floral", etc.],
  "aesthetic_notes": "One sentence describing the overall aesthetic"
}

Rules:
- "formality" is an integer 1-10 (1=loungewear, 3=casual, 5=smart-casual, 7=business casual, 10=black tie)
- "colors" should be common color names (e.g. "navy", "cream", "olive"), not hex codes
- "vibes" should be style-descriptive words (e.g. "relaxed", "edgy", "classic", "bohemian")
- If the image shows a full outfit, describe the ensemble. If a single item, describe that item.
- Return ONLY the JSON object, no other text."""


def compress_thumbnail(image_data: bytes, size: Tuple[int, int] = (100, 100), quality: int = 75) -> bytes:
    """
    Compress image to a small JPEG thumbnail (~3-5KB).

    Args:
        image_data: Raw image bytes (any format PIL can read)
        size: Max dimensions (width, height) — aspect ratio preserved
        quality: JPEG quality (1-95)

    Returns:
        Compressed JPEG bytes
    """
    img = Image.open(io.BytesIO(image_data))
    img.thumbnail(size, Image.Resampling.LANCZOS)

    # Convert to RGB if necessary (remove alpha channel)
    if img.mode in ('RGBA', 'LA', 'P'):
        background = Image.new('RGB', img.size, (255, 255, 255))
        if img.mode == 'P':
            img = img.convert('RGBA')
        background.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
        img = background
    elif img.mode != 'RGB':
        img = img.convert('RGB')

    buffer = io.BytesIO()
    img.save(buffer, format='JPEG', quality=quality, optimize=True)
    return buffer.getvalue()


def extract_signal_attributes_sync(image_data: bytes, openai_client=None) -> Optional[Dict]:
    """
    Extract style attributes from a single image using GPT-4V (synchronous).

    Uses the existing OpenAIClient wrapper (synchronous). For async callers,
    wrap with asyncio.to_thread().

    Args:
        image_data: Raw image bytes
        openai_client: OpenAIClient instance (from services.llm)

    Returns:
        Dict with { colors, formality, vibes, tone, season, patterns, aesthetic_notes }
        or None on failure
    """
    if openai_client is None:
        try:
            from services.llm import OpenAIClient
            openai_client = OpenAIClient()
        except Exception as e:
            logger.error(f"Failed to create OpenAI client: {e}")
            return None

    try:
        result = openai_client.analyze_with_vision(
            prompt=SIGNAL_EXTRACTION_PROMPT,
            images=[image_data],
            max_tokens=400,
            temperature=0.3,
        )

        # analyze_with_vision already parses JSON and strips markdown fences
        if not isinstance(result, dict):
            logger.warning(f"Unexpected response type: {type(result)}")
            return None

        # If the wrapper returned a raw text fallback, try parsing it
        if 'response' in result and isinstance(result['response'], str):
            try:
                result = json.loads(result['response'])
            except json.JSONDecodeError:
                logger.warning("GPT-4V returned non-JSON text for signal extraction")
                return None

        # Validate required fields
        validated = _validate_signal_attributes(result)
        if validated:
            logger.info(
                f"Signal extracted: {validated.get('vibes', [])}, "
                f"formality={validated.get('formality')}"
            )
        return validated

    except Exception as e:
        logger.error(f"Signal extraction failed: {e}")
        return None


async def extract_signal_attributes(image_data: bytes, openai_client=None) -> Optional[Dict]:
    """
    Native async signal extraction using AsyncOpenAI.
    """
    if openai_client is None:
        try:
            from services.llm import OpenAIClient
            openai_client = OpenAIClient()
        except Exception as e:
            logger.error(f"Failed to create OpenAI client: {e}")
            return None

    try:
        result = await openai_client.analyze_with_vision_async(
            prompt=SIGNAL_EXTRACTION_PROMPT,
            images=[image_data],
            max_tokens=400,
            temperature=0.3,
        )

        if not isinstance(result, dict):
            logger.warning(f"Unexpected response type: {type(result)}")
            return None

        if 'response' in result and isinstance(result['response'], str):
            try:
                result = json.loads(result['response'])
            except json.JSONDecodeError:
                logger.warning("GPT-4V returned non-JSON text for signal extraction")
                return None

        validated = _validate_signal_attributes(result)
        if validated:
            logger.info(
                f"Signal extracted: {validated.get('vibes', [])}, "
                f"formality={validated.get('formality')}"
            )
        return validated

    except Exception as e:
        logger.error(f"Signal extraction failed: {e}")
        return None


def _validate_signal_attributes(attrs: Dict) -> Optional[Dict]:
    """
    Validate and normalize GPT-4V signal attributes.
    Returns cleaned dict or None if the response is unusable.
    """
    validated = {}

    # colors — required, must be a list
    colors = attrs.get('colors')
    if isinstance(colors, list) and len(colors) > 0:
        validated['colors'] = [str(c).lower().strip() for c in colors[:6]]
    else:
        # Unusable without colors
        logger.warning("Signal missing 'colors' field")
        return None

    # formality — required, int 1-10
    formality = attrs.get('formality')
    if isinstance(formality, (int, float)):
        validated['formality'] = max(1, min(10, int(formality)))
    else:
        validated['formality'] = 5  # neutral default

    # vibes — required, list of strings
    vibes = attrs.get('vibes')
    if isinstance(vibes, list) and len(vibes) > 0:
        validated['vibes'] = [str(v).lower().strip() for v in vibes[:5]]
    else:
        validated['vibes'] = ['versatile']

    # tone — optional
    tone = attrs.get('tone', 'neutral')
    if isinstance(tone, str) and tone.lower() in ('warm', 'cool', 'neutral'):
        validated['tone'] = tone.lower()
    else:
        validated['tone'] = 'neutral'

    # season — optional
    season = attrs.get('season', 'all-season')
    valid_seasons = ('spring', 'summer', 'fall', 'winter', 'all-season')
    if isinstance(season, str) and season.lower() in valid_seasons:
        validated['season'] = season.lower()
    else:
        validated['season'] = 'all-season'

    # patterns — optional
    patterns = attrs.get('patterns')
    if isinstance(patterns, list) and len(patterns) > 0:
        validated['patterns'] = [str(p).lower().strip() for p in patterns[:5]]
    else:
        validated['patterns'] = ['solid']

    # aesthetic_notes — optional
    notes = attrs.get('aesthetic_notes', '')
    if isinstance(notes, str):
        validated['aesthetic_notes'] = notes.strip()[:300]
    else:
        validated['aesthetic_notes'] = ''

    return validated


async def download_image(url: str, timeout: float = 5.0) -> Optional[bytes]:
    """
    Download an image from a URL with timeout.

    Args:
        url: Image URL
        timeout: Seconds before giving up

    Returns:
        Image bytes or None on failure
    """
    try:
        import httpx
        async with httpx.AsyncClient(follow_redirects=True) as client:
            response = await client.get(url, timeout=timeout)
            if response.status_code == 200:
                return response.content
            logger.warning(f"Image download failed ({response.status_code}): {url[:80]}")
            return None
    except Exception as e:
        logger.warning(f"Image download error: {e} — {url[:80]}")
        return None


async def download_images_parallel(
    urls: List[str],
    concurrency: int = 10,
    timeout: float = 5.0,
) -> List[Tuple[str, Optional[bytes]]]:
    """
    Download multiple images in parallel with bounded concurrency.

    Args:
        urls: List of image URLs
        concurrency: Max simultaneous downloads
        timeout: Per-image timeout in seconds

    Returns:
        List of (url, image_bytes_or_None) in the same order as input
    """
    semaphore = asyncio.Semaphore(concurrency)

    async def _download(url: str) -> Tuple[str, Optional[bytes]]:
        async with semaphore:
            data = await download_image(url, timeout=timeout)
            return (url, data)

    tasks = [_download(url) for url in urls]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    out = []
    for r in results:
        if isinstance(r, Exception):
            logger.warning(f"Download task exception: {r}")
            out.append(("", None))
        else:
            out.append(r)

    downloaded = sum(1 for _, data in out if data is not None)
    logger.info(f"Downloaded {downloaded}/{len(urls)} images")
    return out
