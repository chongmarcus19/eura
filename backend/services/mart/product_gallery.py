"""Lazy product-gallery discovery for retailer pages.

Search providers often return only a card thumbnail.  On detail open we can cheaply
ask a Shopify product endpoint, then fall back to structured Product JSON-LD already
embedded in most commerce pages.  Network policy is supplied by the route so every
initial URL and redirect receives the same SSRF validation as the image proxy.
"""

from __future__ import annotations

import json
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests

MAX_HTML_BYTES = 2 * 1024 * 1024
MAX_IMAGES = 12


def _image_urls(value: Any) -> list[str]:
    values = value if isinstance(value, list) else [value]
    out: list[str] = []
    for item in values:
        candidate: Any = item
        if isinstance(item, dict):
            candidate = item.get("url") or item.get("src") or item.get("contentUrl")
        if isinstance(candidate, str):
            clean = candidate.strip()
            if clean.startswith("//"):
                clean = "https:" + clean
            if clean.startswith(("http://", "https://")) and clean not in out:
                out.append(clean)
    return out


class _StructuredProductParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._capture = False
        self._parts: list[str] = []
        self.scripts: list[str] = []
        self.meta_images: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {k.lower(): v for k, v in attrs}
        if tag.lower() == "script" and "ld+json" in (values.get("type") or "").lower():
            self._capture = True
            self._parts = []
        if tag.lower() == "meta" and (values.get("property") or values.get("name")) in {
            "og:image",
            "og:image:url",
            "twitter:image",
        }:
            if values.get("content"):
                self.meta_images.append(values["content"] or "")

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._capture:
            self.scripts.append("".join(self._parts))
            self._capture = False
            self._parts = []


def _product_nodes(value: Any):
    if isinstance(value, list):
        for item in value:
            yield from _product_nodes(item)
    elif isinstance(value, dict):
        type_value = value.get("@type")
        types = type_value if isinstance(type_value, list) else [type_value]
        if any(str(item).lower() == "product" for item in types):
            yield value
        if "@graph" in value:
            yield from _product_nodes(value["@graph"])


def extract_product_images(html: str, base_url: str) -> list[str]:
    parser = _StructuredProductParser()
    parser.feed(html)
    images: list[str] = []
    for script in parser.scripts:
        try:
            payload = json.loads(script)
        except (TypeError, ValueError):
            continue
        for product in _product_nodes(payload):
            for url in _image_urls(product.get("image")):
                absolute = urljoin(base_url, url)
                if absolute not in images:
                    images.append(absolute)
    for url in parser.meta_images:
        absolute = urljoin(base_url, url)
        if absolute.startswith(("http://", "https://")) and absolute not in images:
            images.append(absolute)
    return images[:MAX_IMAGES]


def _shopify_json_url(product_url: str) -> str | None:
    parsed = urlsplit(product_url)
    marker = "/products/"
    if marker not in parsed.path:
        return None
    prefix, handle = parsed.path.split(marker, 1)
    handle = handle.split("/", 1)[0].removesuffix(".js").removesuffix(".json")
    if not handle:
        return None
    return urlunsplit((parsed.scheme, parsed.netloc, f"{prefix}{marker}{handle}.js", "", ""))


def _get(url: str, is_safe_url: Callable[[str], bool], *, accept: str) -> requests.Response | None:
    current = url
    for _ in range(4):
        if not is_safe_url(current):
            return None
        response = requests.get(
            current,
            timeout=8,
            allow_redirects=False,
            headers={"User-Agent": "Mozilla/5.0 (compatible; EuraBot/1.0)", "Accept": accept},
        )
        if response.status_code in {301, 302, 303, 307, 308}:
            location = response.headers.get("Location")
            if not location:
                return None
            current = urljoin(current, location)
            continue
        return response if response.status_code == 200 else None
    return None


def discover_product_images(product_url: str, is_safe_url: Callable[[str], bool]) -> list[str]:
    """Return retailer gallery URLs, gracefully yielding [] for blocked/unsupported pages."""
    shopify_url = _shopify_json_url(product_url)
    if shopify_url:
        try:
            response = _get(shopify_url, is_safe_url, accept="application/json")
            if response is not None:
                payload = response.json()
                images = _image_urls(payload.get("images"))
                if images:
                    return images[:MAX_IMAGES]
        except (requests.RequestException, ValueError):
            pass

    try:
        response = _get(product_url, is_safe_url, accept="text/html,application/xhtml+xml")
        if response is None:
            return []
        content_type = response.headers.get("Content-Type", "").lower()
        if "html" not in content_type or len(response.content) > MAX_HTML_BYTES:
            return []
        return extract_product_images(response.text, response.url or product_url)
    except (requests.RequestException, UnicodeError):
        return []
