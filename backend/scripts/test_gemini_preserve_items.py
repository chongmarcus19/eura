#!/usr/bin/env python3
"""
Gemini "preserve items" probe.

Question we're answering BEFORE committing to a 1-week visual-layer rebuild:
    Can Gemini 2.5 Flash Image ("Nano Banana") take a rendered collage of
    cleanly cut-out items and POLISH it — balance lighting, add subtle
    shadow, improve composition — WITHOUT drifting the garments themselves?

If items survive with conservative prompts → proceed:
    Python compositional renderer → Gemini light-touch polish on top.
If items drift even on conservative prompts → drop Gemini, rely on the
Python compositional renderer alone.

Inputs:  /collage_02_elevated.png
Outputs: /gemini_polish_<variant>.png  (for side-by-side review)

Usage:
    cd backend && python3 -m scripts.test_gemini_preserve_items
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
_project_root = _backend_root.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_backend_root / ".env")

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

PROMPTS = [
    (
        "01_pinterest_clean",
        "Arrange these clothing items as a curated outfit flat-lay in the style "
        "of a Pinterest outfit inspiration post. Lay each piece out naturally "
        "with slight angles and casual overlap between adjacent items — like "
        "clothes styled on a clean white surface. Keep each garment's exact "
        "appearance (color, fabric, pattern, shape). Clean white or very light "
        "background. Subtle shadows to anchor items. The goal is a layout "
        "someone would screenshot and save.",
    ),
    (
        "02_depop_natural",
        "Restyle this as a Depop-style outfit flat-lay photo. Natural "
        "arrangement — items slightly overlapping, casual angles (5-10 degrees), "
        "like someone laid them out on their bed for a photo. Clean bright "
        "lighting, white/off-white background. Preserve every garment exactly "
        "as shown — same color, pattern, fabric. Make it look effortless and "
        "curated, not like a product grid.",
    ),
    (
        "03_styled_flatlay",
        "Create a styled outfit flat-lay composition from these items. "
        "Arrange them with intentional overlap — jacket collar over the shirt "
        "neckline, shirt hem touching the pants waistband, shoes below the pant "
        "cuffs. Slight rotation on each piece for a natural, editorial feel. "
        "Clean minimal background. Preserve each garment's exact appearance. "
        "This should look like a fashion blogger's outfit-of-the-day post.",
    ),
]

MODEL_ID = os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image")
INPUT_PATH = _project_root / os.getenv("PRESERVE_INPUT", "collage_01_casual_mixed.png")
INPUT_PATH_2 = _project_root / "collage_03_sporty.png"  # Second outfit for variety


def run_variant(client: genai.Client, label: str, prompt: str, image_bytes: bytes) -> Path | None:
    print(f"\n--- {label} ---")
    print(f"  model:  {MODEL_ID}")
    print(f"  prompt: {prompt[:110]}...")
    try:
        response = client.models.generate_content(
            model=MODEL_ID,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type="image/png"),
                prompt,
            ],
            config=types.GenerateContentConfig(
                response_modalities=["TEXT", "IMAGE"],
                temperature=0.2,
            ),
        )
    except Exception as e:
        print(f"  FAILED: {type(e).__name__}: {e}")
        return None

    if not response.candidates:
        print("  no candidates returned")
        return None
    for candidate in response.candidates:
        content = getattr(candidate, "content", None)
        if not content or not content.parts:
            continue
        for part in content.parts:
            inline = getattr(part, "inline_data", None)
            if inline and inline.data:
                data = inline.data
                if isinstance(data, str):
                    import base64

                    data = base64.b64decode(data)
                out_path = _project_root / f"gemini_polish_{label}.png"
                out_path.write_bytes(data)
                print(f"  -> {out_path.name} ({len(data):,} bytes)")
                return out_path
            text = getattr(part, "text", None)
            if text:
                print(f"  (text-only: {text[:200]}...)")
    return None


def main():
    if not INPUT_PATH.exists():
        print(f"missing input collage at {INPUT_PATH}")
        print("run `python3 -m scripts.test_collage_quality` first")
        sys.exit(1)

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("GEMINI_API_KEY not set")
        sys.exit(1)

    image_bytes = INPUT_PATH.read_bytes()
    print(f"input: {INPUT_PATH.name} ({len(image_bytes):,} bytes)")
    print(f"model: {MODEL_ID}")

    client = genai.Client(api_key=api_key)

    produced = []
    for label, prompt in PROMPTS:
        path = run_variant(client, label, prompt, image_bytes)
        if path:
            produced.append(path)

    print("\n" + "=" * 60)
    print(f"produced {len(produced)}/{len(PROMPTS)} outputs")
    for p in produced:
        print(f"  {p.name}")
    print()
    print("compare each against collage_02_elevated.png — look for:")
    print("  - color shift on chambray shirt / dark jeans / brown loafers")
    print("  - fabric / pattern drift (chambray weave, leather grain)")
    print("  - silhouette changes (sleeve length, pant taper, shoe shape)")
    print()
    print("if any variant holds items stable -> proceed with Gemini polish layer")
    print("if all drift -> drop Gemini, rely on Python compositional renderer")


if __name__ == "__main__":
    main()
