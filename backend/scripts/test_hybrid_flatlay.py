#!/usr/bin/env python3
"""
Hybrid flat-lay test: Gemini plans layout, Python/PIL composites originals.

Gemini (text model) returns JSON coordinates for each item.
PIL pastes the original cutout bytes at those positions.
Zero distortion — original pixels preserved exactly.

Usage:
    cd backend && python3 -m scripts.test_hybrid_flatlay
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
_project_root = _backend_root.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv

load_dotenv(_backend_root / ".env")

from google import genai
from google.genai import types
from PIL import Image, ImageFilter

CANVAS_W, CANVAS_H = 800, 1000
MODEL_ID = "gemini-2.5-flash"  # Text model, NOT image model

LAYOUT_PROMPT = """You are a fashion flat-lay stylist. I'm giving you {n} clothing items with their categories and image dimensions. Plan a Pinterest/Depop-style flat-lay layout on a {w}x{h} canvas.

Return ONLY a JSON array. Each element:
{{
  "item_index": 0,
  "x_center": 400,
  "y_center": 200,
  "rotation_deg": -5,
  "scale": 0.85
}}

Layout rules:
- Arrange as a natural outfit flat-lay (not a grid)
- Order top-to-bottom: outerwear -> top -> pants -> shoes
- Slight overlap between adjacent pieces (jacket collar over shirt neckline, shirt hem near pants waist)
- Each item at a slight angle (5-15 degrees, vary direction)
- Shoes bottom-right or bottom-center, smaller scale
- Leave margins (items shouldn't touch canvas edges)
- Keep items within canvas bounds after rotation

Items:
{items_desc}

Return ONLY the JSON array, no markdown fences, no commentary."""


def _load_cutouts(limit: int = 4) -> list[dict]:
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """SELECT id, name, category, display_image_data
            FROM product_library
            WHERE source_type = 'mart_cached' AND display_image_data IS NOT NULL
            ORDER BY created_at DESC LIMIT %s""",
            (limit,),
        )
        rows = cur.fetchall()
    items = []
    for r in rows:
        img_bytes = bytes(r["display_image_data"])
        img = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
        items.append(
            {
                "id": str(r["id"])[:8],
                "name": r["name"],
                "category": r["category"],
                "image_data": img_bytes,
                "pil": img,
                "w": img.width,
                "h": img.height,
            }
        )
    return items


def _autocrop(img: Image.Image, padding: int = 5) -> Image.Image:
    if img.mode != "RGBA":
        return img
    bbox = img.getchannel("A").getbbox()
    if not bbox:
        return img
    l, t, r, b = bbox
    return img.crop(
        (max(0, l - padding), max(0, t - padding), min(img.width, r + padding), min(img.height, b + padding))
    )


def _add_shadow(img: Image.Image, opacity: float = 0.12) -> Image.Image:
    if img.mode != "RGBA":
        return img
    expand = 20
    result = Image.new("RGBA", (img.width + expand * 2, img.height + expand * 2), (0, 0, 0, 0))
    shadow_alpha = img.getchannel("A").point(lambda p: int(p * opacity))
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 255))
    shadow.putalpha(shadow_alpha)
    result.paste(shadow, (expand + 4, expand + 4), shadow)
    result = result.filter(ImageFilter.GaussianBlur(radius=8))
    result.paste(img, (expand, expand), img)
    return result


def _get_layout_from_gemini(client: genai.Client, items: list[dict]) -> list[dict] | None:
    items_desc = "\n".join(
        f'  {i}: [{it["category"]}] "{it["name"][:40]}" — {it["w"]}x{it["h"]}px' for i, it in enumerate(items)
    )
    prompt = LAYOUT_PROMPT.format(n=len(items), w=CANVAS_W, h=CANVAS_H, items_desc=items_desc)

    # Send item images so Gemini can see what they look like
    contents = []
    for i, it in enumerate(items):
        contents.append(f"Item {i} [{it['category']}]:")
        contents.append(types.Part.from_bytes(data=it["image_data"], mime_type="image/png"))
    contents.append(prompt)

    try:
        response = client.models.generate_content(
            model=MODEL_ID,
            contents=contents,
            config=types.GenerateContentConfig(
                temperature=0.1,
                max_output_tokens=8192,
            ),
        )
        text = response.text.strip()
        # Strip markdown fences and any trailing content
        text = re.sub(r"```\w*\n?", "", text).strip()
        # Find the JSON array
        start = text.find("[")
        end = text.rfind("]")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        return json.loads(text)
    except Exception as e:
        print(f"  Gemini layout failed: {type(e).__name__}: {e}")
        if hasattr(response, "text"):
            print(f"  Raw response ({len(response.text)} chars): {response.text}")
        return None


def _composite(items: list[dict], layout: list[dict]) -> Image.Image:
    canvas = Image.new("RGBA", (CANVAS_W, CANVAS_H), (250, 250, 248, 255))

    # Sort by y_center so items higher up are pasted first (back layer)
    layout_sorted = sorted(layout, key=lambda l: l.get("y_center", 0))

    for spec in layout_sorted:
        idx = spec["item_index"]
        if idx < 0 or idx >= len(items):
            continue
        item = items[idx]
        img = _autocrop(item["pil"].copy())

        # Scale
        scale = spec.get("scale", 1.0)
        new_w = max(1, int(img.width * scale))
        new_h = max(1, int(img.height * scale))
        img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

        # Rotate
        angle = spec.get("rotation_deg", 0)
        if angle != 0:
            img = img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)

        # Shadow
        img = _add_shadow(img)

        # Paste centered at (x, y)
        cx = int(spec.get("x_center", CANVAS_W // 2))
        cy = int(spec.get("y_center", CANVAS_H // 2))
        x = cx - img.width // 2
        y = cy - img.height // 2
        canvas.paste(img, (x, y), img)

    return canvas


def main():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("GEMINI_API_KEY not set")
        sys.exit(1)

    items = _load_cutouts(limit=4)
    if len(items) < 3:
        print(f"only {len(items)} cutouts in DB — run test_collage_quality first")
        sys.exit(1)

    print(f"loaded {len(items)} cutouts:")
    for it in items:
        print(f"  [{it['category']}] {it['name'][:45]} ({it['w']}x{it['h']})")

    client = genai.Client(api_key=api_key)

    print("\n--- Getting layout from Gemini (text model) ---")
    layout = _get_layout_from_gemini(client, items)
    if not layout:
        print("failed to get layout")
        sys.exit(1)

    print(f"layout ({len(layout)} items):")
    for spec in layout:
        print(
            f"  item {spec['item_index']}: ({spec['x_center']}, {spec['y_center']}) "
            f"rot={spec.get('rotation_deg', 0)}° scale={spec.get('scale', 1.0)}"
        )

    print("\n--- Compositing with PIL ---")
    result = _composite(items, layout)
    out_path = _project_root / "hybrid_flatlay.png"
    result.save(out_path, format="PNG", optimize=True)
    print(f"-> {out_path.name} ({out_path.stat().st_size:,} bytes)")
    print("compare against gemini_flatlay_02_depop.png — items should be identical (no distortion)")


if __name__ == "__main__":
    main()
