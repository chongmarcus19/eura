from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.product_gallery import extract_product_images


def test_extracts_and_deduplicates_product_json_ld_images():
    html = """
    <html><head>
      <meta property="og:image" content="https://img/primary.jpg">
      <script type="application/ld+json">
        {"@context":"https://schema.org","@type":"Product","image":[
          "https://img/primary.jpg", {"url":"https://img/side.jpg"},
          {"contentUrl":"https://img/back.jpg"}
        ]}
      </script>
    </head></html>
    """
    assert extract_product_images(html, "https://shop.test/products/item") == [
        "https://img/primary.jpg",
        "https://img/side.jpg",
        "https://img/back.jpg",
    ]


def test_ignores_non_product_json_ld_images():
    html = """
      <script type="application/ld+json">
        {"@type":"Organization","image":"https://img/logo.jpg"}
      </script>
    """
    assert extract_product_images(html, "https://shop.test/products/item") == []
