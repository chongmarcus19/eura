"""Turn photo bytes into a chat content part the persona model can SEE.

Qwen3-VL replaced the text-only Qwen3-8B on the box (PR #607), so the persona can now look
at the photo it is about to send Eura rather than being told what is in it. This module is
the seam that carries the pixels.

WHY THERE IS NO CHANGE TO `VLLMClient.generate`. It already takes `messages: list[dict]` and
hands them to `json.dumps` verbatim, so a `content` that is a LIST of parts serialises and is
accepted as-is — verified live against the box, not assumed. Widening that signature would
have been the more obvious move and the wrong one: every test fake in harness/tests implements
`generate(messages, max_tokens, temperature)`, and a fake whose signature has drifted from the
real client is exactly the defect that let three mart failures pass their tests (board #767).
So the client stays untouched and the new capability lives here.

WHAT THE PERSONA SEES IS NOT WHAT EURA SEES. This downscale applies ONLY to the copy handed to
the persona model, for its own read. Eura is sent the photo through her own path
(`send_message(verdict_photo=...)`) at whatever resolution that path uses. Keeping them
separate is deliberate: the sim user squinting at a phone-sized image is closer to a real user
than one studying a full-resolution frame, and degrading Eura's input to save persona tokens
would be measuring the wrong system.
"""

from __future__ import annotations

import base64
from io import BytesIO
from typing import Any

__all__ = ["MAX_IMAGE_PX", "JPEG_QUALITY", "downscale", "image_data_uri", "image_user_turn"]

#: Longest edge, in pixels, of the copy handed to the persona model.
#:
#: A COST/QUALITY KNOB, not a magic number. Qwen3-VL tokenises by pixel area, so this sets
#: both the token bill and how much detail the persona can resolve. MEASURED on the box at
#: 896: 625 prompt tokens for a full-length outfit photo, and a read that correctly named
#: rolled sleeves, rolled cuffs, a silver rectangular belt buckle and boot stitching —
#: confirmed accurate by eye against the original.
#:
#: If a read comes back vague, RAISE THIS BEFORE BLAMING THE MODEL. The encoder cache is
#: budgeted at 16384 tokens for one image, so there is a lot of headroom above 896.
MAX_IMAGE_PX = 896

#: Re-encode quality. High enough that fabric texture and stitching survive — those are
#: exactly the details a stylist read turns on — while keeping the base64 payload small.
JPEG_QUALITY = 88


def downscale(image_bytes: bytes, max_px: int = MAX_IMAGE_PX) -> bytes:
    """Shrink to `max_px` on the longest edge and re-encode as JPEG.

    NEVER UPSCALES: `Image.thumbnail` is a no-op on an image already smaller than the box, so
    a small source photo is passed through at its own size rather than being inflated into
    tokens that carry no extra information.

    Converts to RGB because a PNG with an alpha channel cannot be saved as JPEG, and the Drive
    pools contain both formats. Doing it here rather than at the call site means a PNG in the
    bank fails at no point in the run.
    """
    from PIL import Image

    im = Image.open(BytesIO(image_bytes))
    im.thumbnail((max_px, max_px))
    buf = BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=JPEG_QUALITY)
    return buf.getvalue()


def image_data_uri(image_bytes: bytes, max_px: int = MAX_IMAGE_PX) -> str:
    """A `data:image/jpeg;base64,...` URI for the OpenAI-shaped `image_url` part.

    A data URI rather than an http link on purpose: the vLLM server is bound to localhost on
    the box and has no route to Drive, so a URL it cannot fetch would fail at request time —
    and the bytes are already in hand by the time we get here.
    """
    return "data:image/jpeg;base64," + base64.b64encode(downscale(image_bytes, max_px)).decode()


def image_user_turn(text: str, image_bytes: bytes, max_px: int = MAX_IMAGE_PX) -> dict[str, Any]:
    """One `user` message carrying a photo and a question about it.

    IMAGE FIRST, THEN TEXT. The instruction refers to the photo ("this is what you are about to
    send her"), so the model should have the image in context before it reads what to do with
    it. This is also the order the live smoke test used, and it is the order Qwen's own examples
    use — worth not diverging from on taste alone.
    """
    return {
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": image_data_uri(image_bytes, max_px)}},
            {"type": "text", "text": text},
        ],
    }
