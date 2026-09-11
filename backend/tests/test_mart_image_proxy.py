"""Tests for the /mart/image-proxy endpoint — SSRF guard, content-type
validation, size limits, upstream errors, and happy-path caching.

Uses a minimal FastAPI app (mart router only) to avoid full app lifespan."""

import sys
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_FAKE_USER = {"user_id": "test-user-123"}


def _make_streaming_response(
    status_code: int = 200,
    content_type: str = "image/jpeg",
    body: bytes = b"\xff\xd8\xff\xe0" + b"\x00" * 100,
):
    """Build a mock requests.Response suitable for streaming context manager."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = {"Content-Type": content_type}
    resp.iter_content = MagicMock(return_value=iter([body]))
    resp.__enter__ = MagicMock(return_value=resp)
    resp.__exit__ = MagicMock(return_value=False)
    return resp


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path):
    """Create a TestClient with a minimal app (mart router only)."""
    from api.auth import get_current_user
    from api.routes import mart as mart_module
    from api.routes.mart import router as mart_router

    app = FastAPI()
    app.include_router(mart_router)
    app.dependency_overrides[get_current_user] = lambda: _FAKE_USER

    original_cache_dir = mart_module.IMAGE_CACHE_DIR
    mart_module.IMAGE_CACHE_DIR = tmp_path
    try:
        with TestClient(app) as c:
            yield c
    finally:
        app.dependency_overrides.clear()
        mart_module.IMAGE_CACHE_DIR = original_cache_dir


# ---------------------------------------------------------------------------
# 1. Happy path
# ---------------------------------------------------------------------------


class TestImageProxyHappyPath:
    @patch("api.routes.mart.http_requests.get")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_valid_url_returns_image(self, _mock_safe, mock_get, client):
        body = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
        mock_get.return_value = _make_streaming_response(
            status_code=200,
            content_type="image/png",
            body=body,
        )
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/img.png"})
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/png"
        assert resp.content == body

    @patch("api.routes.mart.http_requests.get")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_content_type_charset_stripped(self, _mock_safe, mock_get, client):
        mock_get.return_value = _make_streaming_response(
            content_type="image/jpeg; charset=utf-8",
            body=b"\xff\xd8" * 50,
        )
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/photo.jpg"})
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/jpeg"

    @patch("api.routes.mart.http_requests.get")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_image_fit_downloads_when_replica_cache_is_cold(self, _mock_safe, mock_get, client):
        output = BytesIO()
        Image.new("RGB", (80, 80), (245, 245, 243)).save(output, format="PNG")
        mock_get.return_value = _make_streaming_response(
            content_type="image/png",
            body=output.getvalue(),
        )

        resp = client.get("/mart/image-fit", params={"url": "https://example.com/shoe.png"})

        assert resp.status_code == 200
        assert resp.json()["data"]["fit"] == "studio"
        mock_get.assert_called_once()


# ---------------------------------------------------------------------------
# 2. SSRF guard
# ---------------------------------------------------------------------------


class TestSSRFGuard:
    @patch("api.routes.mart._is_safe_url", return_value=False)
    def test_private_ip_blocked(self, _mock_safe, client):
        for url in [
            "https://192.168.1.1/img.png",
            "https://10.0.0.1/img.png",
            "http://127.0.0.1/img.png",
        ]:
            resp = client.get("/mart/image-proxy", params={"url": url})
            assert resp.status_code == 400, f"Expected 400 for {url}"

    @patch("api.routes.mart._is_safe_url", return_value=False)
    def test_cloud_metadata_blocked(self, _mock_safe, client):
        resp = client.get("/mart/image-proxy", params={"url": "http://169.254.169.254/latest/meta-data/"})
        assert resp.status_code == 400

    def test_non_http_scheme_blocked(self, client):
        resp = client.get("/mart/image-proxy", params={"url": "file:///etc/passwd"})
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 3. Bad content-type
# ---------------------------------------------------------------------------


class TestBadContentType:
    @patch("api.routes.mart.http_requests.get")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_html_rejected(self, _mock_safe, mock_get, client):
        mock_get.return_value = _make_streaming_response(content_type="text/html", body=b"<html></html>")
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/page"})
        assert resp.status_code == 400

    @patch("api.routes.mart.http_requests.get")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_json_rejected(self, _mock_safe, mock_get, client):
        mock_get.return_value = _make_streaming_response(content_type="application/json", body=b"{}")
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/api"})
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 4. Oversized image
# ---------------------------------------------------------------------------


class TestOversizedImage:
    @patch("api.routes.mart.http_requests.get")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_exceeds_max_returns_413(self, _mock_safe, mock_get, client):
        from api.routes.mart import MAX_IMAGE_BYTES

        oversized = b"\x00" * (MAX_IMAGE_BYTES + 1)
        mock_get.return_value = _make_streaming_response(content_type="image/jpeg", body=oversized)
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/huge.jpg"})
        assert resp.status_code == 413


# ---------------------------------------------------------------------------
# 5. Upstream error
# ---------------------------------------------------------------------------


class TestUpstreamError:
    @patch("api.routes.mart.http_requests.get")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_non_200_returns_502(self, _mock_safe, mock_get, client):
        mock_get.return_value = _make_streaming_response(status_code=404, body=b"not found")
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/gone.jpg"})
        assert resp.status_code == 502

    @patch("api.routes.mart.http_requests.get")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_upstream_500_returns_502(self, _mock_safe, mock_get, client):
        mock_get.return_value = _make_streaming_response(status_code=500, body=b"error")
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/err.jpg"})
        assert resp.status_code == 502


# ---------------------------------------------------------------------------
# 6. Missing URL
# ---------------------------------------------------------------------------


class TestMissingURL:
    def test_no_url_param_returns_422(self, client):
        resp = client.get("/mart/image-proxy")
        assert resp.status_code == 422

    def test_empty_url_returns_400(self, client):
        resp = client.get("/mart/image-proxy", params={"url": ""})
        assert resp.status_code in (400, 422)


# ---------------------------------------------------------------------------
# 7. The cache write never costs the response (Round 2, L6)
# ---------------------------------------------------------------------------


class TestTheCacheWriteNeverCostsTheResponse:
    """Prod 2026-09-10: the gallery requested each image twice at once; both writers shared a
    URL-derived tmp name, the second rename hit ENOENT, and the generic except served a 502 for
    an image that had already downloaded — 6 of 12 gallery images."""

    _BODY = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200

    @patch("api.routes.mart.http_requests.get")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_a_lost_rename_still_serves_the_image(self, _mock_safe, mock_get, client, tmp_path):
        mock_get.return_value = _make_streaming_response(content_type="image/png", body=self._BODY)
        with patch("api.routes.mart.os.replace", side_effect=FileNotFoundError("tmp already moved")):
            resp = client.get("/mart/image-proxy", params={"url": "https://example.com/race.png"})
        assert resp.status_code == 200
        assert resp.content == self._BODY
        assert not list(tmp_path.glob("*.tmp")), "a failed write must not leave its tmp behind"

    @patch("api.routes.mart.http_requests.get")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_two_writes_of_one_url_use_two_tmp_files(self, _mock_safe, mock_get, client, tmp_path):
        import os as _os

        seen: list[str] = []
        real_replace = _os.replace

        def _record(src, dst):
            seen.append(str(src))
            real_replace(src, dst)

        url = "https://example.com/twice.png"
        with patch("api.routes.mart.os.replace", side_effect=_record):
            for _ in range(2):
                mock_get.return_value = _make_streaming_response(content_type="image/png", body=self._BODY)
                for f in tmp_path.iterdir():  # force a cache miss so both requests write
                    f.unlink()
                assert client.get("/mart/image-proxy", params={"url": url}).status_code == 200
        assert len(seen) == 2 and seen[0] != seen[1]

    def test_eviction_skips_an_in_flight_tmp_and_sweeps_an_abandoned_one(self, tmp_path):
        import os as _os
        import time as _time

        from api.routes import mart as mart_module

        fresh = tmp_path / "abc.1111.tmp"
        stale = tmp_path / "abc.2222.tmp"
        fresh.write_bytes(b"x")
        stale.write_bytes(b"x")
        old = _time.time() - 3600
        _os.utime(stale, (old, old))
        original = mart_module.IMAGE_CACHE_DIR
        mart_module.IMAGE_CACHE_DIR = tmp_path
        try:
            mart_module._evict_stale_cache()
        finally:
            mart_module.IMAGE_CACHE_DIR = original
        assert fresh.exists()
        assert not stale.exists()
