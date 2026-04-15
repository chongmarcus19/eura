"""
Product attribute tagger using Gemini Vision.

Extracts structured fashion attributes from a product image + title in
ONE multimodal call. Result becomes the `attributes` JSONB on
product_library — used by inspo discovery to filter products by user
style preferences (aesthetic, colors, vibe) without going through the
weaker cross-modal CLIP similarity path.

Designed to run async at Mart cache time. ~$0.0003 per product, one-time
per cached item. For a 10K product catalog: ~$3 total.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path

backend_path = Path(__file__).parent.parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

logger = logging.getLogger(__name__)


# Fixed taxonomies — mirror what onboarding StyleStep + style_dna use,
# so user prefs and product tags match cleanly.
ALLOWED_AESTHETICS = [
    "minimalist",
    "streetwear",
    "classic",
    "bohemian",
    "edgy",
    "preppy",
    "athleisure",
    "rugged",
    "smart-casual",
]

ALLOWED_VIBES = [
    "clean",
    "monochrome",
    "structured",
    "relaxed",
    "luxury",
    "casual",
    "sporty",
    "elegant",
    "edgy",
    "vintage",
    "playful",
    "professional",
    "earthy",
    "bold",
    "subdued",
]

ALLOWED_PATTERNS = ["solid", "stripe", "plaid", "graphic", "floral", "abstract", "other"]

ALLOWED_SEASONS = ["spring", "summer", "fall", "winter", "all"]


TAGGER_PROMPT = f"""You are a fashion attribute extractor. Look at this product image and title.
Return EXACTLY ONE valid JSON object with these fields. NOTHING ELSE.

{{
  "single_garment": "true if the photo shows ONE wearable garment (on white, on hanger, flat-lay, or worn by a single model). false if it shows multiple stacked/folded items, a collection grid, a lifestyle scene with several pieces visible, or no garment at all",
  "aesthetic": "one of: {", ".join(ALLOWED_AESTHETICS)}",
  "colors": ["primary garment colors, e.g. 'navy', 'white', 'olive'"],
  "vibe": ["1-3 of: {", ".join(ALLOWED_VIBES)}"],
  "formality": "integer 1-10 (1=very casual sleepwear, 10=black tie)",
  "pattern": "one of: {", ".join(ALLOWED_PATTERNS)}",
  "season": ["any of: {", ".join(ALLOWED_SEASONS)}"],
  "fit": "garment fit descriptor (e.g., 'relaxed', 'slim', 'oversized', 'tailored')"
}}

CRITICAL:
- JSON only. No markdown fences. No commentary.
- Use lowercase strings.
- single_garment is the FIRST gate — be strict. A stack of 3 folded jeans = false.
  Two pairs of shoes side-by-side = false. One shirt on a hanger = true.
- For colors: 1-3 most prominent colors visible on the garment itself (ignore background).
- For aesthetic: pick the SINGLE best fit.
- If you genuinely cannot determine a field (other than single_garment), omit it."""


def _extract_first_json_object(text: str) -> str:
    """Extract first balanced {...} block. Same helper as research_service."""
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
    start = text.find("{")
    if start == -1:
        return text
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return text[start:]


def _validate_and_clean(attrs: dict) -> dict:
    """Coerce LLM output into our schema. Drop fields that don't fit the taxonomy."""
    cleaned: dict = {}

    sg = attrs.get("single_garment")
    if isinstance(sg, bool):
        cleaned["single_garment"] = sg
    elif isinstance(sg, str):
        cleaned["single_garment"] = sg.strip().lower() in ("true", "yes", "1")

    aesthetic = (attrs.get("aesthetic") or "").lower().strip()
    if aesthetic in ALLOWED_AESTHETICS:
        cleaned["aesthetic"] = aesthetic

    colors = attrs.get("colors") or []
    if isinstance(colors, list):
        cleaned["colors"] = [str(c).lower().strip() for c in colors[:5] if c]

    vibe = attrs.get("vibe") or []
    if isinstance(vibe, list):
        valid = [str(v).lower().strip() for v in vibe if str(v).lower().strip() in ALLOWED_VIBES]
        if valid:
            cleaned["vibe"] = valid[:3]

    formality = attrs.get("formality")
    if isinstance(formality, (int, float)) and 1 <= formality <= 10:
        cleaned["formality"] = int(formality)

    pattern = (attrs.get("pattern") or "").lower().strip()
    if pattern in ALLOWED_PATTERNS:
        cleaned["pattern"] = pattern

    season = attrs.get("season") or []
    if isinstance(season, list):
        valid = [str(s).lower().strip() for s in season if str(s).lower().strip() in ALLOWED_SEASONS]
        if valid:
            cleaned["season"] = valid[:4]

    fit = (attrs.get("fit") or "").lower().strip()
    if fit:
        cleaned["fit"] = fit[:30]  # bound length

    return cleaned


async def tag_product_image(image_url: str, title: str = "") -> dict:
    """
    Extract structured attributes from a product image + title via Gemini Vision.

    Args:
        image_url: external URL of product image
        title: product title from Mart / catalog (helps Gemini disambiguate)

    Returns:
        {} on any failure (network, parse, validation).
        On success: dict with subset of {aesthetic, colors, vibe, formality,
        pattern, season, fit} — only fields Gemini was confident about.
    """
    if not GEMINI_API_KEY:
        logger.warning("GEMINI_API_KEY not set — product tagging disabled")
        return {}
    if not image_url:
        return {}

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=GEMINI_API_KEY)

        # Download the image inline so Gemini can see it. Could also pass
        # the URL via image_uri but inline is more reliable across CDNs.
        import httpx

        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as http:
            resp = await http.get(image_url)
            resp.raise_for_status()
            image_bytes = resp.content

        # Detect mime type — Gemini needs it. Default to jpeg.
        mime = "image/jpeg"
        if image_url.lower().endswith(".png") or image_bytes[:8] == b"\x89PNG\r\n\x1a\n":
            mime = "image/png"
        elif image_url.lower().endswith(".webp") or image_bytes[:4] == b"RIFF":
            mime = "image/webp"

        contents = [
            types.Part.from_bytes(data=image_bytes, mime_type=mime),
            f"Product title: {title}" if title else "Product title: (none)",
        ]

        # max_output_tokens=1500 because Gemini 2.5 Flash uses tokens for
        # internal reasoning before writing the JSON. 400 was too tight —
        # responses were truncated mid-object (missing closing braces),
        # causing json.loads() to fail. 1500 leaves generous headroom.
        response = await client.aio.models.generate_content(
            model="gemini-2.5-flash",
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=TAGGER_PROMPT,
                temperature=0.1,
                max_output_tokens=1500,
            ),
        )

        text = response.text.strip()
        json_block = _extract_first_json_object(text)
        json_block = re.sub(r"\[cite:\s*[\d,\s]*\]", "", json_block)
        raw = json.loads(json_block)
        return _validate_and_clean(raw)

    except json.JSONDecodeError:
        logger.warning(f"tagger returned non-JSON for {image_url[:60]}")
        return {}
    except Exception as e:
        logger.warning(f"tagger failed ({type(e).__name__}): {image_url[:60]}: {e}")
        return {}
