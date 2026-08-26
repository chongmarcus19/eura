"""CLIPSeg frame handling — audit S4.

Both CLIPSeg fallbacks in controller/image_processing.py used to write the frame
to a FIXED path, "/tmp/mira_temp_frame.jpg", and never delete it:

    temp_path = "/tmp/mira_temp_frame.jpg"
    cv2.imwrite(temp_path, frame)

Two problems, one of which the audit did not name. The retention problem is that
the last user's full-body photo sat on server disk indefinitely, contradicting
the disclosure that full frames are discarded and only per-garment crops persist.
The correctness problem is worse: the path is a shared constant, so two camera
invocations in flight at once race, and CLIPSeg can segment a frame belonging to
a different user.

The fix passes the already-decoded frame in memory. These tests hold that line:
the in-memory path must not touch the filesystem, must not mangle the colour
channels, must be safe under concurrency, and the fixed path must not come back.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import numpy as np
import pytest
import torch

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.computer_vision.clipseg_segmentor import CLIPSegClothingSegmentor


class _FakeProcessor:
    """Stands in for CLIPSegProcessor — the model itself is not under test."""

    def __call__(self, text, images, padding, return_tensors):
        return {"pixel_values": torch.zeros(1, 3, 4, 4)}


class _FakeOutputs:
    def __init__(self, size):
        # Uniform logits: sigmoid(1.0) = 0.73, above the 0.4 threshold, so the
        # whole frame comes back as mask rather than an empty one.
        self.logits = torch.ones(size, size)


class _FakeModel:
    def __call__(self, **kwargs):
        return _FakeOutputs(8)


def _segmentor() -> CLIPSegClothingSegmentor:
    """A segmentor with the model bits faked out — no weights, no network."""
    seg = object.__new__(CLIPSegClothingSegmentor)
    seg.processor = _FakeProcessor()
    seg.model = _FakeModel()
    seg.device = "cpu"
    return seg


def _frame(h: int, w: int, rgb: tuple[int, int, int]) -> np.ndarray:
    frame = np.zeros((h, w, 3), dtype=np.uint8)
    frame[:, :] = rgb
    return frame


def test_requires_exactly_one_image_source():
    seg = _segmentor()

    with pytest.raises(ValueError, match="exactly one"):
        seg.segment_with_prompt(text_prompt="a shirt")

    with pytest.raises(ValueError, match="exactly one"):
        seg.segment_with_prompt(image_path="/tmp/x.jpg", text_prompt="a shirt", image_rgb=_frame(8, 8, (1, 2, 3)))


def test_requires_a_prompt():
    seg = _segmentor()

    with pytest.raises(ValueError, match="text_prompt"):
        seg.segment_with_prompt(image_rgb=_frame(8, 8, (1, 2, 3)), text_prompt="")


def test_in_memory_frame_never_touches_the_filesystem(monkeypatch):
    """The whole point of S4: no disk round-trip, so nothing is left behind."""
    import PIL.Image

    def _explode(*args, **kwargs):
        raise AssertionError("segment_with_prompt opened a file on the in-memory path")

    monkeypatch.setattr(PIL.Image, "open", _explode)

    seg = _segmentor()
    original, mask = seg.segment_with_prompt(image_rgb=_frame(12, 10, (200, 100, 50)), text_prompt="a shirt")

    assert original.shape == (12, 10, 3)
    assert mask.shape == (12, 10)


def test_frame_is_used_verbatim_without_a_channel_swap():
    """cv2 decodes BGR; CLIPSeg wants RGB. A silent swap here would degrade every
    fallback segmentation without failing anything, so pin the pixels."""
    seg = _segmentor()
    frame = _frame(6, 6, (200, 100, 50))

    original, _ = seg.segment_with_prompt(image_rgb=frame, text_prompt="a shirt")

    assert np.array_equal(original, frame)
    assert tuple(original[0, 0]) == (200, 100, 50)


def test_concurrent_invocations_do_not_collide():
    """The defect the fixed path caused: user A's frame segmented for user B.

    Eight threads, eight distinguishable frames, all in flight together. Each
    call must get its own frame back.
    """
    seg = _segmentor()
    frames = {i: _frame(8, 8, (i * 10, 255 - i * 10, i * 3)) for i in range(8)}
    results: dict[int, np.ndarray] = {}
    errors: list[BaseException] = []
    start = threading.Barrier(len(frames))

    def run(i: int) -> None:
        try:
            start.wait(timeout=10)
            original, _ = seg.segment_with_prompt(image_rgb=frames[i], text_prompt=f"item {i}")
            results[i] = original
        except BaseException as exc:  # surfaced in the assertions below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(i,)) for i in frames]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, f"concurrent segmentation raised: {errors}"
    assert len(results) == len(frames)
    for i, frame in frames.items():
        assert np.array_equal(results[i], frame), f"thread {i} got another thread's frame"


def test_image_processing_has_no_fixed_temp_path():
    """Regression guard. The bug was a shared constant path, so assert it is gone
    rather than trusting that nobody reintroduces one."""
    source = (Path(__file__).parent.parent / "controller" / "image_processing.py").read_text()

    assert "/tmp/mira_temp_frame.jpg" not in source
    assert "cv2.imwrite" not in source, "frames must not be written to disk on the CLIPSeg fallback"
    assert source.count("image_rgb=frame_rgb") == 2, "both CLIPSeg fallbacks should pass the frame in memory"
