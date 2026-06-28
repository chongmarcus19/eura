"""Unit tests for the vision color deep-check (board #166).

Fully offline + deterministic: a FAKE checker stands in for the gpt-4o-mini call and
`_fetch_image` is monkeypatched, so there is NO network and NO OpenAI. We test
confirm_color's control flow (no-op gates), the family re-judge (vision color -> on_color
via the resolver's COLOR_FAMILY), and the keyless-env no-op of default_vision_checker.

Run:  cd backend && pytest tests/test_vision_color.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness import vision_color
from services.mart.harness.vision_color import (
    VISION_MODEL,
    build_vision_prompt,
    confirm_color,
    default_vision_checker,
)


def _fake_checker(color, *, wash="n/a", logo="none", confidence=0.9):
    """A stand-in for the gpt-4o-mini call: ignores the bytes, reports a fixed read."""

    def _fn(image_bytes, target_color):
        return {"color": color, "wash": wash, "logo_loudness": logo, "confidence": confidence}

    return _fn


def _prod(image_url="https://img/p.jpg", title="AE Heavyweight Tee"):
    return {"title": title, "image_url": image_url, "extensions": []}


# === no-op gates ================================================================


def test_confirm_color_none_when_no_checker(monkeypatch):
    # injected checker None AND default is None in the test env -> total no-op.
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert confirm_color(_prod(), "brown", checker=None) is None


def test_confirm_color_none_when_no_image_url():
    assert confirm_color({"title": "x", "image_url": ""}, "brown", checker=_fake_checker("brown")) is None
    assert confirm_color({"title": "x"}, "brown", checker=_fake_checker("brown")) is None


def test_confirm_color_none_when_fetch_fails(monkeypatch):
    monkeypatch.setattr(vision_color, "_fetch_image", lambda url, **k: None)
    assert confirm_color(_prod(), "brown", checker=_fake_checker("brown")) is None


def test_confirm_color_none_when_checker_raises(monkeypatch):
    monkeypatch.setattr(vision_color, "_fetch_image", lambda url, **k: b"IMG")

    def _boom(image_bytes, target_color):
        raise RuntimeError("vision exploded")

    # never breaks resolution -> swallowed to None
    assert confirm_color(_prod(), "brown", checker=_boom) is None


# === the family re-judge ========================================================


def test_confirm_color_on_family_flips_on_color(monkeypatch):
    # target "brown", vision sees "cognac" -> cognac is in the brown family -> on_color True.
    monkeypatch.setattr(vision_color, "_fetch_image", lambda url, **k: b"IMG")
    out = confirm_color(_prod(), "brown", checker=_fake_checker("cognac", wash="rich brown", logo="subtle"))
    assert out is not None
    assert out["on_color"] is True
    assert out["vision_color"] == "cognac"
    assert out["wash"] == "rich brown"
    assert out["logo_loudness"] == "subtle"
    assert out["confidence"] == 0.9
    assert out["confirmed_by"] == "vision"


def test_confirm_color_off_family_stays_off(monkeypatch):
    # target "brown", vision sees "black" -> not in the brown family -> on_color False
    # (but a vision result still comes back so wash/logo are captured).
    monkeypatch.setattr(vision_color, "_fetch_image", lambda url, **k: b"IMG")
    out = confirm_color(_prod(), "brown", checker=_fake_checker("black"))
    assert out is not None
    assert out["on_color"] is False
    assert out["vision_color"] == "black"
    assert out["confirmed_by"] == "vision"


def test_confirm_color_empty_vision_color_is_off(monkeypatch):
    monkeypatch.setattr(vision_color, "_fetch_image", lambda url, **k: b"IMG")
    out = confirm_color(_prod(), "brown", checker=_fake_checker(""))
    assert out is not None and out["on_color"] is False


def test_confirm_color_bad_confidence_defaults_zero(monkeypatch):
    monkeypatch.setattr(vision_color, "_fetch_image", lambda url, **k: b"IMG")

    def _fn(image_bytes, target_color):
        return {"color": "tan", "confidence": "high"}  # non-numeric

    out = confirm_color(_prod(), "brown", checker=_fn)
    assert out["confidence"] == 0.0
    assert out["wash"] == "n/a" and out["logo_loudness"] == "none"  # missing -> defaults


# === default_vision_checker keyless-env no-op ===================================


def test_default_vision_checker_none_without_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert default_vision_checker() is None


def test_default_vision_checker_returns_callable_with_key(monkeypatch):
    # with a key present it returns a callable (NOT invoked here -> no real API call).
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    checker = default_vision_checker()
    assert callable(checker)


# === prompt + constants =========================================================


def test_vision_model_is_mini():
    assert VISION_MODEL == "gpt-4o-mini"


def test_prompt_asks_for_strict_json_and_garment_only():
    p = build_vision_prompt("brown")
    assert "brown" in p
    assert '"color"' in p and '"wash"' in p and '"logo_loudness"' in p and '"confidence"' in p
    assert "IGNORE the background" in p


# === _fetch_image size cap (no real network) ====================================


class _FakeResp:
    def __init__(self, data, content_length=None):
        self._data = data
        self.headers = {}
        if content_length is not None:
            self.headers["Content-Length"] = str(content_length)

    def read(self, n=-1):
        return self._data[:n] if n and n > 0 else self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_fetch_image_rejects_oversize_by_header(monkeypatch):
    monkeypatch.setattr(
        vision_color.urllib.request, "urlopen", lambda *a, **k: _FakeResp(b"x", content_length=99 * 1024 * 1024)
    )
    assert vision_color._fetch_image("https://img/big.jpg") is None


def test_fetch_image_rejects_oversize_stream(monkeypatch):
    big = b"x" * (vision_color._MAX_IMAGE_BYTES + 5)
    monkeypatch.setattr(vision_color.urllib.request, "urlopen", lambda *a, **k: _FakeResp(big))
    assert vision_color._fetch_image("https://img/big.jpg") is None


def test_fetch_image_returns_bytes(monkeypatch):
    monkeypatch.setattr(vision_color.urllib.request, "urlopen", lambda *a, **k: _FakeResp(b"PNGDATA"))
    assert vision_color._fetch_image("https://img/ok.jpg") == b"PNGDATA"


def test_fetch_image_none_on_error(monkeypatch):
    def _boom(*a, **k):
        raise OSError("dns")

    monkeypatch.setattr(vision_color.urllib.request, "urlopen", _boom)
    assert vision_color._fetch_image("https://img/x.jpg") is None


def test_fetch_image_empty_url():
    assert vision_color._fetch_image("") is None
