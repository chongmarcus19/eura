from __future__ import annotations

from io import BytesIO
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.image_fit import classify_image_fit


def _png(image: Image.Image) -> bytes:
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def test_uniform_neutral_background_is_studio():
    image = Image.new("RGB", (120, 120), (244, 244, 242))
    assert classify_image_fit(_png(image)) == "studio"


def test_varied_full_bleed_background_is_editorial():
    image = Image.new("RGB", (120, 120), (55, 60, 65))
    for y in range(70, 120):
        for x in range(120):
            image.putpixel((x, y), (135 + x // 4, 78 + y // 5, 35))
    assert classify_image_fit(_png(image)) == "editorial"


def test_transparent_cutout_is_studio():
    image = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
    assert classify_image_fit(_png(image)) == "studio"


def test_uniform_dark_background_is_not_mistaken_for_studio_packshot():
    image = Image.new("RGB", (120, 120), (48, 51, 53))
    assert classify_image_fit(_png(image)) == "unknown"
