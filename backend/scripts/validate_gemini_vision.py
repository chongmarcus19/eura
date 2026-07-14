#!/usr/bin/env python3
"""
Validate Gemini 2.5 Flash for vision-based outfit scoring vs gpt-4o.

Runs score_outfit_from_photo on the same frame with both models, dumps
the structured JSON side-by-side for human comparison.

Pass criteria:
  - Scores within ±1
  - Verdict quality (specific to outfit, not generic)
  - Fix suggestions within-intent (not formality bias)
  - Fit vocabulary consistency

Usage:
  cd backend && python3 scripts/validate_gemini_vision.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from io import BytesIO
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_backend_root / ".env")

from PIL import Image  # noqa: E402


def _load_frame(path: str) -> bytes:
    img = Image.open(path).convert("RGB")
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


async def _score_with_model(frame: bytes, model: str, occasion: str) -> tuple[dict, float]:
    """Run score_outfit_from_photo with a specific model override."""
    from services.llm.openai_client import OpenAIClient

    # Create a client with the target model
    if "gemini" in model:
        from openai import AsyncOpenAI

        client = OpenAIClient()
        client._async_client = AsyncOpenAI(
            api_key=os.getenv("GEMINI_API_KEY"),
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            timeout=30.0,
        )
        client.model = model
    else:
        client = OpenAIClient(model=model)

    # Load the scoring prompt
    prompt_path = _backend_root / "methods" / "prompts" / "score_outfit_structured_from_photo.txt"
    prompt_template = prompt_path.read_text()
    prompt = prompt_template.format(occasion=occasion, season="current", weather="mild")

    from controller.eura_persona import get_system_prompt

    system_msg = get_system_prompt("rating")

    t0 = time.monotonic()
    result = await client.analyze_with_vision_async(
        prompt=prompt,
        images=[frame],
        max_tokens=800,
        temperature=0.5,
        system_message=system_msg,
    )
    elapsed = (time.monotonic() - t0) * 1000

    return result, elapsed


async def main():
    frames = {
        "striped shirt + shorts (casual)": "data/clothing_images/striped shirt.avif",
    }

    # Add more if they exist
    for name, path in [
        ("blazer (formal)", "data/clothing_images/blue_jacket.jpg"),
        ("80s fit (bold)", "data/clothing_images/80s_fit.jpg"),
    ]:
        full_path = _backend_root / path
        if full_path.exists():
            frames[name] = path

    models = {
        "gpt-4o": "gpt-4o",
        "gemini-2.5-flash": "gemini-2.5-flash",
    }

    results = {}
    for frame_name, frame_path in frames.items():
        full_path = _backend_root / frame_path
        if not full_path.exists():
            print(f"  Skipping {frame_name}: file not found at {full_path}")
            continue

        frame = _load_frame(str(full_path))
        print(f"\n{'=' * 60}")
        print(f"Frame: {frame_name} ({len(frame)} bytes)")
        print("=" * 60)

        for model_name, model_id in models.items():
            try:
                result, elapsed = await _score_with_model(frame, model_id, "casual")
                score = result.get("score", "?")
                verdict = result.get("verdict", result.get("response", ""))[:200]
                fix = result.get("fix", {})
                fix_str = fix.get("suggestion", str(fix))[:150] if isinstance(fix, dict) else str(fix)[:150]
                improvements = result.get("improvements", [])

                print(f"\n  {model_name} ({elapsed:.0f}ms):")
                print(f"    Score: {score}")
                print(f"    Verdict: {verdict}")
                print(f"    Fix: {fix_str}")
                print(f"    Improvements: {improvements[:2]}")

                results.setdefault(frame_name, {})[model_name] = {
                    "score": score,
                    "verdict": verdict,
                    "fix": fix_str,
                    "improvements": improvements[:2],
                    "latency_ms": elapsed,
                    "full": result,
                }
            except Exception as e:
                print(f"\n  {model_name}: ERROR — {type(e).__name__}: {e}")
                results.setdefault(frame_name, {})[model_name] = {"error": str(e)}

    # Summary comparison
    print(f"\n\n{'=' * 60}")
    print("COMPARISON SUMMARY")
    print("=" * 60)
    for frame_name, model_results in results.items():
        print(f"\n{frame_name}:")
        gpt = model_results.get("gpt-4o", {})
        gem = model_results.get("gemini-2.5-flash", {})
        if "error" in gpt or "error" in gem:
            print(f"  ⚠ Error in one or both models. Check above.")
            continue
        score_delta = abs(float(gpt.get("score", 0)) - float(gem.get("score", 0)))
        latency_delta = float(gpt.get("latency_ms", 0)) - float(gem.get("latency_ms", 0))
        print(f"  Score: gpt-4o={gpt.get('score')}  gemini={gem.get('score')}  delta={score_delta:.1f}")
        print(
            f"  Latency: gpt-4o={gpt.get('latency_ms', 0):.0f}ms  gemini={gem.get('latency_ms', 0):.0f}ms  (gpt is {latency_delta:.0f}ms {'slower' if latency_delta > 0 else 'faster'})"
        )
        if score_delta <= 1:
            print(f"  ✓ Scores within ±1 threshold")
        else:
            print(f"  ✗ Score delta too large ({score_delta:.1f})")


if __name__ == "__main__":
    asyncio.run(main())
