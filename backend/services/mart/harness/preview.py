"""Image fetching for the Mart preview tool — turn a result's image_url into raw
bytes the MCP can show inline. Handles two shapes SerpAPI returns:
  - base64 data URIs ("data:image/jpeg;base64,...") — common for Google thumbnails
  - normal http(s) thumbnail URLs

Best-effort and defensive: returns None on any failure so a missing image never
breaks the board. Local dev/test tool (founder-driven), so no SSRF hardening here —
unlike the production image proxy in api/routes/mart.py.
"""

from __future__ import annotations

import base64
import binascii
import re

_DATA_URI_RE = re.compile(r"^data:image/([a-zA-Z0-9.+-]+);base64,(.*)$", re.DOTALL)

_CONTENT_TYPE_FORMAT = {
    "image/jpeg": "jpeg",
    "image/jpg": "jpeg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
}


def fetch_image_bytes(url: str, *, timeout: float = 6.0, max_bytes: int = 4_000_000) -> tuple[bytes, str] | None:
    """Return (raw_bytes, format) for an image URL, or None if it can't be fetched.
    `format` is a short token ('jpeg'/'png'/'webp') for the MCP image mime type."""
    if not isinstance(url, str) or not url.strip():
        return None

    m = _DATA_URI_RE.match(url.strip())
    if m:
        fmt = m.group(1).lower()
        fmt = "jpeg" if fmt == "jpg" else fmt
        try:
            return base64.b64decode(m.group(2), validate=False), fmt
        except (binascii.Error, ValueError):
            return None

    if not url.lower().startswith(("http://", "https://")):
        return None

    try:
        import requests

        resp = requests.get(url, timeout=timeout, stream=True)
        resp.raise_for_status()
        ctype = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
        fmt = _CONTENT_TYPE_FORMAT.get(ctype, "jpeg")
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                return None  # oversized; skip rather than balloon the response
            chunks.append(chunk)
        data = b"".join(chunks)
        return (data, fmt) if data else None
    except Exception:
        return None


def downscale_image(data: bytes, *, max_px: int = 200, quality: int = 55) -> tuple[bytes, str] | None:
    """Downscale + re-encode raw image bytes to a small JPEG, so base64-embedded report
    thumbnails stay tiny. A calibration report's HTML has to be emittable into a sandboxed
    artifact, and full-size thumbnails blow past the model's regurgitation wall (~93KB of
    base64 / ~23k tokens for 4 items) — 200px/q55 cuts that ~4x (board #80-82). `max_px`
    caps the longest side (never upscales); JPEG quality trades size for sharpness.

    Returns (jpeg_bytes, "jpeg"), or None if Pillow is missing or the bytes aren't a
    decodable image — callers fall back to the original so a thumbnail is never lost."""
    try:
        import io

        from PIL import Image
    except Exception:
        return None
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        im.thumbnail((max_px, max_px))  # in place, preserves aspect ratio, shrink-only
        out = io.BytesIO()
        im.save(out, format="JPEG", quality=quality, optimize=True)
        return out.getvalue(), "jpeg"
    except Exception:
        return None
