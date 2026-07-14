#!/usr/bin/env python3
"""
Gemini flat-lay composition test — Option 2.

Instead of giving Gemini a pre-composed collage to restyle, send each
item cutout as a separate labeled image and let Gemini compose the
Pinterest-style flat-lay from scratch.

Pulls the most recent Mart-cached products from product_library,
loads their display_image_data (rembg/FASHN cutouts), sends to Gemini
as individual images with category labels.

Usage:
    cd backend && python3 -m scripts.test_gemini_flatlay
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
_project_root = _backend_root.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv

load_dotenv(_backend_root / ".env")

from google import genai
from google.genai import types

MODEL_ID = os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image")

PROMPTS = [
    (
        "01_pinterest",
        "You are given {n} individual clothing item cutouts. Arrange them into "
        "a single curated outfit flat-lay image in the style of a Pinterest "
        "outfit inspiration post. Layout rules:\n"
        "- Place items naturally as if styled on a clean white surface\n"
        "- Slight angles (5-10 degrees) on each piece for a casual, styled feel\n"
        "- Light overlap between adjacent pieces (jacket collar over shirt neckline, "
        "shirt hem near pants waistband, shoes below pant cuffs)\n"
        "- Clean white or very light background\n"
        "- Subtle shadows to anchor each item\n"
        "- Preserve each garment's EXACT appearance — same color, fabric, pattern, shape\n"
        "- Do NOT add any items that weren't provided\n"
        "- The result should look like something someone would save to their Pinterest board",
    ),
    (
        "02_depop",
        "You are given {n} individual clothing item cutouts. Compose them into "
        "a single outfit flat-lay photo like a Depop listing or outfit-of-the-day "
        "post. Rules:\n"
        "- Arrange as if someone casually but intentionally placed them on a clean surface\n"
        "- Natural overlap between pieces — not a grid, not perfectly aligned\n"
        "- Each item at a slight natural angle\n"
        "- Clean, bright, white background\n"
        "- Preserve each garment EXACTLY as shown — same color, fabric, pattern\n"
        "- Do NOT generate extra items or duplicates\n"
        "- Make it look effortless and curated, like a fashion blogger's photo",
    ),
    (
        "03_minimal",
        "You are given {n} individual clothing item cutouts. Create a minimalist "
        "outfit flat-lay composition. Rules:\n"
        "- Clean white background, lots of breathing room\n"
        "- Items arranged with intentional spacing and slight angles\n"
        "- Subtle overlap only where natural (collar over neckline, shoes near hem)\n"
        "- Preserve each garment's exact appearance\n"
        "- Do NOT add or duplicate any items\n"
        "- Think: clean, modern, the kind of image a fashion app would show",
    ),
]


def _load_recent_outfit_cutouts(limit: int = 4) -> list[dict]:
    """Load the most recent Mart-cached products with display_image_data."""
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, name, category, display_image_data
            FROM product_library
            WHERE source_type = 'mart_cached'
              AND display_image_data IS NOT NULL
            ORDER BY created_at DESC
            LIMIT %s
            """,
            (limit,),
        )
        rows = cur.fetchall()

    items = []
    for r in rows:
        items.append(
            {
                "id": str(r["id"])[:8],
                "name": r["name"],
                "category": r["category"],
                "image_data": bytes(r["display_image_data"]),
            }
        )
    return items


def run_variant(
    client: genai.Client,
    label: str,
    prompt_template: str,
    items: list[dict],
) -> Path | None:
    print(f"\n--- {label} ---")
    print(f"  model: {MODEL_ID}")
    print(f"  items: {[(i['category'], i['name'][:35]) for i in items]}")

    # Build content: labeled images + prompt
    contents = []
    for i, item in enumerate(items):
        mime = "image/png"
        contents.append(f"IMAGE {i + 1} — {item['category'].upper()} ({item['name'][:50]}):")
        contents.append(types.Part.from_bytes(data=item["image_data"], mime_type=mime))

    prompt = prompt_template.format(n=len(items))
    contents.append(prompt)

    try:
        response = client.models.generate_content(
            model=MODEL_ID,
            contents=contents,
            config=types.GenerateContentConfig(
                response_modalities=["TEXT", "IMAGE"],
                temperature=0.2,
            ),
        )
    except Exception as e:
        print(f"  FAILED: {type(e).__name__}: {e}")
        return None

    if not response.candidates:
        print("  no candidates")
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
                out_path = _project_root / f"gemini_flatlay_{label}.png"
                out_path.write_bytes(data)
                print(f"  -> {out_path.name} ({len(data):,} bytes)")
                return out_path
            text = getattr(part, "text", None)
            if text:
                print(f"  (text: {text[:150]}...)")
    return None


def main():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("GEMINI_API_KEY not set")
        sys.exit(1)

    items = _load_recent_outfit_cutouts(limit=4)
    if len(items) < 3:
        print(f"only {len(items)} items with cutouts in DB — need at least 3")
        print("run test_collage_quality.py first to populate the catalog")
        sys.exit(1)

    print(f"loaded {len(items)} item cutouts:")
    for it in items:
        print(f"  [{it['category']}] {it['name'][:50]} ({len(it['image_data']):,} bytes)")

    client = genai.Client(api_key=api_key)

    produced = []
    for label, prompt_template in PROMPTS:
        path = run_variant(client, label, prompt_template, items)
        if path:
            produced.append(path)

    print(f"\n{'=' * 60}")
    print(f"produced {len(produced)}/{len(PROMPTS)} outputs")
    for p in produced:
        print(f"  {p.name}")
    print()
    print("compare against the Pinterest reference — look for:")
    print("  - natural arrangement (not a grid)")
    print("  - item fidelity (same colors, patterns, shapes)")
    print("  - no duplicate/hallucinated items")
    print("  - clean background, subtle shadows")


if __name__ == "__main__":
    main()
