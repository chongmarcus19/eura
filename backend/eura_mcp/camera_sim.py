"""Test-only camera SIMULATION for the build-loop harness.

Feeds a SCRIPTED on-body read into the real analyze/rate path with NO camera and NO
CV, so we can exercise Eura's invite -> see -> verdict loop and script good vs bad
reads. Mechanism (no edits to the CRITICAL rating/CV files):
  * monkeypatch the handler's `score_outfit_from_photo` to return a canned score_result
    built from the scripted read (this is the user's "read the file content instead of
    the frame" idea — the file content IS the analyze-outfit output);
  * provide a tiny valid stub frame so the rating handler's frame-gate passes and it
    takes the camera-OFF sequential path straight to the (patched) scorer.
Behavior-preserving when disabled.
"""

from __future__ import annotations

import base64

# 1x1 white PNG — a valid image so _compress_frame_for_vision (PIL) doesn't choke on
# the stub. The bytes are never actually scored (the patched scorer ignores them).
_STUB_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)

_state = {"enabled": False, "read": None}


def stub_frame() -> bytes:
    return _STUB_PNG


def enable(read) -> None:
    """Arm the sim with a read: a free-text on-body description, OR a dict
    {score, reasoning, strengths, improvements} to script a good/bad verdict."""
    _state.update(enabled=True, read=read)


def disable() -> dict:
    _state.update(enabled=False, read=None)
    return {"enabled": False}


def _canned_result(read) -> dict:
    try:
        from methods.rating import _default_structured_fields

        base = _default_structured_fields()
    except Exception:
        base = {}
    if isinstance(read, dict):
        base.update(read)
        base.setdefault("score", 7)
        base.setdefault("reasoning", "")
        base.setdefault("strengths", [])
        base.setdefault("improvements", [])
    else:
        base.update(score=7, reasoning=str(read), strengths=[], improvements=[])
    return base


def install() -> bool:
    """Idempotently wrap the handler's score_outfit_from_photo so it returns the scripted
    read instead of running vision. Returns True if newly installed."""
    import controller.handlers.rating_handlers as rh

    if getattr(rh.score_outfit_from_photo, "_camera_sim_wrapped", False):
        return False
    orig = rh.score_outfit_from_photo

    async def wrapper(*args, **kwargs):
        if _state["enabled"]:
            return _canned_result(_state["read"])
        return await orig(*args, **kwargs)

    wrapper._camera_sim_wrapped = True
    rh.score_outfit_from_photo = wrapper
    return True
