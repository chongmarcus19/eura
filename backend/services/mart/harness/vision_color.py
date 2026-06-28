"""Vision color deep-check — board #166, the look-side image color confirmer.

The resolver confirms a pick's color from TEXT only: the SerpAPI `extensions` chip +
the title, matched against the color FAMILY vocab (`looks_resolver.color_match`). The
remaining failure mode (round 3): products that ARE on-color but whose title carries NO
color word AND have no extensions chip -> text `color_match` returns False -> the role is
wrongly flagged off-palette.

This module is the conditional fallback: when text can't confirm, LOOK at the actual
product IMAGE with gpt-4o-mini and read the garment's dominant color, then re-judge it
through the IDENTICAL `color_match` family semantics (so text and vision agree on what
"on-palette" means). It also captures wash/finish + logo-loudness — signals text and the
text-only judge are blind to — for a LATER board item to consume (captured here, not
acted on).

Cheap-and-graceful discipline (mirrors retailer_links.default_link_resolver): in a
keyless env `default_vision_checker()` returns None and `confirm_color` is a total no-op;
it never raises, never blocks resolution, and NEVER changes which product was picked — it
only confirms/flags the already-chosen pick.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import urllib.request
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

VISION_MODEL = "gpt-4o-mini"

# Cap the fetched image so a bad/huge URL can't blow memory. 8MB is generous for a
# product thumbnail; anything larger is rejected (returns None -> no-op).
_MAX_IMAGE_BYTES = 8 * 1024 * 1024

# The vision checker signature: (image_bytes, target_color) -> parsed dict.
VisionChecker = Callable[[bytes, str], dict[str, Any]]


def build_vision_prompt(target_color: str) -> str:
    """The strict-JSON prompt for the gpt-4o-mini garment color read. Asks for the
    single dominant GARMENT color (ignoring background/skin/props), plus wash/finish and
    logo-loudness for a later board item. `target_color` is given only as context — the
    model still reports what it actually sees; the family match happens in code."""
    return (
        "You are a fashion product photo analyst. Look at this ONE product image and "
        "describe ONLY the garment/product itself. IGNORE the background, the model's "
        "skin/hair, and any props.\n\n"
        f"For context, a stylist is checking whether this product reads as '{target_color}', "
        "but report the color you ACTUALLY see — do not just agree.\n\n"
        "Return STRICT JSON, nothing else:\n"
        "{\n"
        '  "color": "<single dominant garment color word, lowercase>",\n'
        '  "wash": "<e.g. \'true black\' / \'washed/faded\' / \'raw indigo\' / \'n/a\'>",\n'
        '  "logo_loudness": "<one of: none | subtle | loud>",\n'
        '  "confidence": <number 0..1>\n'
        "}"
    )


def _fetch_image(url: str, *, timeout: float = 6.0) -> bytes | None:
    """GET an image URL via stdlib urllib, size-capped. Returns the bytes, or None on
    ANY failure (network error, 404, non-image, too big). Never raises — a fetch failure
    just means the vision check no-ops for this role."""
    if not url:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Eura look resolver)"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            # Trust the declared length when present to reject big payloads before reading.
            declared = resp.headers.get("Content-Length")
            if declared is not None:
                try:
                    if int(declared) > _MAX_IMAGE_BYTES:
                        logger.info("vision_color: image too large (declared %s bytes), skipping", declared)
                        return None
                except ValueError:
                    pass
            # Read one byte past the cap so we can detect over-cap streams with no header.
            data = resp.read(_MAX_IMAGE_BYTES + 1)
        if not data or len(data) > _MAX_IMAGE_BYTES:
            if data:
                logger.info("vision_color: image exceeded %s byte cap, skipping", _MAX_IMAGE_BYTES)
            return None
        return data
    except Exception as e:  # network, HTTP error, timeout, malformed URL — all soft
        logger.info("vision_color: image fetch failed (%s): %s", type(e).__name__, e)
        return None


def default_vision_checker() -> VisionChecker | None:
    """A gpt-4o-mini-backed checker, or None when there is no OpenAI API key.

    None makes `confirm_color` a no-op — so a default-ON vision check degrades to current
    text-only behavior in keyless environments (CI, dev without a key) with no special-
    casing at the call site. Mirrors retailer_links.default_link_resolver returning None.
    """
    if not os.environ.get("OPENAI_API_KEY"):
        return None

    def _checker(image_bytes: bytes, target_color: str) -> dict[str, Any]:
        from services.llm.openai_client import OpenAIClient

        client = OpenAIClient(model=VISION_MODEL)
        result = client.analyze_with_vision(
            prompt=build_vision_prompt(target_color),
            images=[image_bytes],
            max_tokens=200,
            temperature=0,
            response_format={"type": "json_object"},
            detail="low",
        )
        # openai_client already parses JSON; on a parse miss it returns {"response": raw}.
        if isinstance(result, dict) and "color" not in result and isinstance(result.get("response"), str):
            with contextlib.suppress(json.JSONDecodeError, TypeError):
                result = json.loads(result["response"])
        return result if isinstance(result, dict) else {}

    return _checker


def confirm_color(product: dict[str, Any], target_color: str, *, checker: VisionChecker | None = None) -> dict | None:
    """Confirm the chosen pick's color from its IMAGE when text couldn't.

    Returns a result dict {vision_color, on_color, wash, logo_loudness, confidence,
    confirmed_by:"vision"} or None (no-op) when vision is unavailable/unusable. Steps:
      1. resolve the checker (injected or the default; None -> no-op)
      2. need a product image_url (else no-op)
      3. fetch the bytes (failure -> no-op)
      4. call the checker inside try/except (any error -> no-op, never breaks resolution)
      5. re-judge the vision color through looks_resolver.color_match — the SAME family
         semantics text uses — so vision and text agree on "on-palette".

    Side-effect free + dependency-injectable: pass `checker` in tests; production reads
    the env once via default_vision_checker().
    """
    checker = checker or default_vision_checker()
    if checker is None:
        return None

    image_url = (product or {}).get("image_url")
    if not image_url:
        return None

    image_bytes = _fetch_image(image_url)
    if image_bytes is None:
        return None

    try:
        raw = checker(image_bytes, target_color)
    except Exception as e:  # vision must never break resolution
        logger.info("vision_color: checker failed (%s): %s", type(e).__name__, e)
        return None
    if not isinstance(raw, dict):
        return None

    vision_color = str(raw.get("color") or "").strip().lower()
    # Reuse the EXACT family logic the resolver/grader use, so vision uses identical
    # COLOR_FAMILY semantics as text. Local import avoids any import cycle.
    from services.mart.harness.looks_resolver import color_match

    synthetic = {"extensions": [vision_color] if vision_color else [], "title": vision_color}
    on_color = bool(vision_color) and color_match(synthetic, target_color)

    try:
        confidence = float(raw.get("confidence"))
    except (TypeError, ValueError):
        confidence = 0.0

    return {
        "vision_color": vision_color,
        "on_color": on_color,
        "wash": str(raw.get("wash") or "n/a"),
        "logo_loudness": str(raw.get("logo_loudness") or "none"),
        "confidence": confidence,
        "confirmed_by": "vision",
    }
