"""The persona can be handed a photo, and the client carries it unchanged.

The second half is the one that matters. `VLLMClient.generate` was deliberately NOT widened to
know about images, on the grounds that it already passes `messages` through verbatim — so that
pass-through is an assumption the rest of the vision work rests on, and an assumption load-
bearing enough to build on is one worth pinning with a test rather than re-verifying by hand.
"""

from __future__ import annotations

import base64
import json
from io import BytesIO

import pytest

from harness.image_turn import (
    JPEG_QUALITY,
    MAX_IMAGE_PX,
    downscale,
    image_data_uri,
    image_user_turn,
)
from harness.vllm_client import VLLMClient


def _png(width: int, height: int) -> bytes:
    """A real PNG, with an alpha channel — the format JPEG cannot hold."""
    from PIL import Image

    buf = BytesIO()
    Image.new("RGBA", (width, height), (120, 90, 60, 255)).save(buf, "PNG")
    return buf.getvalue()


def _size(image_bytes: bytes) -> tuple[int, int]:
    from PIL import Image

    return Image.open(BytesIO(image_bytes)).size


# --------------------------------------------------------------------------
# downscale
# --------------------------------------------------------------------------


def test_a_large_photo_is_shrunk_to_the_budget_on_its_longest_edge():
    out = downscale(_png(3000, 2000))
    assert max(_size(out)) == MAX_IMAGE_PX


def test_aspect_ratio_survives_the_shrink():
    # 3:2 in, 3:2 out. A stretched photo would change the fit read, which is most of what
    # the persona is being asked to look at.
    w, h = _size(downscale(_png(3000, 2000)))
    assert round(w / h, 2) == 1.5


def test_a_small_photo_is_not_inflated():
    # Upscaling would spend tokens on pixels carrying no extra information.
    out = downscale(_png(320, 240))
    assert _size(out) == (320, 240)


def test_a_png_with_alpha_survives_the_jpeg_re_encode():
    # Both Drive pools contain PNGs. Without the RGB conversion this raises OSError deep in
    # PIL, mid-run, on whichever photo happened to be a PNG.
    out = downscale(_png(1200, 1200))
    from PIL import Image

    assert Image.open(BytesIO(out)).format == "JPEG"


def test_the_knob_is_honoured_rather_than_hardcoded():
    # MAX_IMAGE_PX is expected to be tuned; a caller override that silently did nothing would
    # make that tuning invisible.
    assert max(_size(downscale(_png(2000, 2000), max_px=256))) == 256


# --------------------------------------------------------------------------
# the content part
# --------------------------------------------------------------------------


def test_the_data_uri_is_decodable_jpeg_and_not_merely_well_formed():
    uri = image_data_uri(_png(1000, 1000))
    assert uri.startswith("data:image/jpeg;base64,")
    raw = base64.b64decode(uri.split(",", 1)[1])
    from PIL import Image

    assert Image.open(BytesIO(raw)).format == "JPEG"


def test_the_image_precedes_the_text_in_the_turn():
    # The instruction refers to the photo, so the model should hold the image before it reads
    # what to do with it.
    turn = image_user_turn("what is this", _png(400, 400))
    assert turn["role"] == "user"
    assert [p["type"] for p in turn["content"]] == ["image_url", "text"]
    assert turn["content"][1]["text"] == "what is this"


# --------------------------------------------------------------------------
# the pass-through the whole design rests on
# --------------------------------------------------------------------------


class _CapturingResponse:
    status_code = 200

    def __init__(self, captured: dict):
        self._captured = captured

    def json(self) -> dict:
        return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}


class _CapturingClient:
    """Stands in for httpx.AsyncClient and keeps the body that would have gone over the wire."""

    captured: dict = {}

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, headers=None, content=None):
        _CapturingClient.captured = json.loads(content)
        return _CapturingResponse(_CapturingClient.captured)


@pytest.mark.asyncio
async def test_generate_carries_structured_content_through_untouched(monkeypatch):
    """A list-valued `content` must reach the server exactly as built.

    This is why `generate` did not need widening for vision. If someone later "helpfully"
    coerces messages to strings, every image turn silently becomes a text turn describing
    nothing — the persona would answer about a photo it never received, and the transcript
    would look fine.
    """
    monkeypatch.setattr("harness.vllm_client.httpx.AsyncClient", _CapturingClient)

    client = VLLMClient(api_key="test-key")
    turn = image_user_turn("does this work for dinner", _png(600, 800))
    await client.generate(messages=[turn], max_tokens=50)

    sent = _CapturingClient.captured["messages"][0]
    assert isinstance(sent["content"], list), "content was flattened; the image is gone"
    assert sent["content"][0]["type"] == "image_url"
    assert sent["content"][0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert sent["content"][1] == {"type": "text", "text": "does this work for dinner"}


@pytest.mark.asyncio
async def test_thinking_stays_disabled_on_an_image_turn(monkeypatch):
    """The <think> block would eat a small max_tokens budget before reaching an answer — the
    same failure the text path already guards against, and nothing about an image changes it.
    """
    monkeypatch.setattr("harness.vllm_client.httpx.AsyncClient", _CapturingClient)

    client = VLLMClient(api_key="test-key")
    await client.generate(messages=[image_user_turn("hi", _png(200, 200))])

    assert _CapturingClient.captured["chat_template_kwargs"] == {"enable_thinking": False}


def test_the_quality_constant_is_high_enough_to_keep_texture():
    # Fabric texture and stitching are most of a stylist read. Dropping this to save bytes
    # would quietly degrade what the persona can see.
    assert JPEG_QUALITY >= 80
