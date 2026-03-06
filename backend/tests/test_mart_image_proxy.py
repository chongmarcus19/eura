"""Tests for the /mart/image-proxy endpoint — SSRF guard, content-type
validation, size limits, upstream errors, and happy-path caching."""

import sys
from pathlib import Path
from unittest.mock import patch, MagicMock
import types

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi.testclient import TestClient


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fake_user(user_id: str = "test-user-123"):
    """Override get_current_user dependency."""
    return {"user_id": user_id}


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
    # Support `with ... as resp:` context manager
    resp.__enter__ = MagicMock(return_value=resp)
    resp.__exit__ = MagicMock(return_value=False)
    return resp


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def client(tmp_path):
    """Create a TestClient with auth bypassed and cache dir isolated."""
    from api.main import app
    from api.auth import get_current_user
    from api.routes import mart as mart_module

    # Override auth
    app.dependency_overrides[get_current_user] = _fake_user

    # Redirect cache to tmp dir so tests don't touch real cache
    original_cache_dir = mart_module.IMAGE_CACHE_DIR
    mart_module.IMAGE_CACHE_DIR = tmp_path
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        mart_module.IMAGE_CACHE_DIR = original_cache_dir


# ---------------------------------------------------------------------------
# 1. Happy path
# ---------------------------------------------------------------------------

class TestImageProxyHappyPath:
    @patch("api.routes.mart.http_requests")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_valid_url_returns_image(self, _mock_safe, mock_requests, client):
        """Valid URL returns image bytes with correct content-type."""
        body = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
        mock_requests.get.return_value = _make_streaming_response(
            status_code=200,
            content_type="image/png",
            body=body,
        )
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/img.png"})
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/png"
        assert resp.content == body

    @patch("api.routes.mart.http_requests")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_content_type_with_charset_stripped(self, _mock_safe, mock_requests, client):
        """Content-Type 'image/jpeg; charset=utf-8' should be accepted as image/jpeg."""
        mock_requests.get.return_value = _make_streaming_response(
            content_type="image/jpeg; charset=utf-8",
            body=b"\xff\xd8" * 50,
        )
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/photo.jpg"})
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/jpeg"


# ---------------------------------------------------------------------------
# 2. SSRF guard — private IPs
# ---------------------------------------------------------------------------

class TestSSRFGuard:
    @patch("api.routes.mart._is_safe_url", return_value=False)
    def test_private_ip_blocked(self, _mock_safe, client):
        """Private/internal IPs are rejected with 400."""
        for url in [
            "https://192.168.1.1/img.png",
            "https://10.0.0.1/img.png",
            "http://127.0.0.1/img.png",
        ]:
            resp = client.get("/mart/image-proxy", params={"url": url})
            assert resp.status_code == 400, f"Expected 400 for {url}, got {resp.status_code}"

    @patch("api.routes.mart._is_safe_url", return_value=False)
    def test_cloud_metadata_blocked(self, _mock_safe, client):
        """Cloud metadata endpoints are rejected."""
        resp = client.get(
            "/mart/image-proxy",
            params={"url": "http://169.254.169.254/latest/meta-data/"},
        )
        assert resp.status_code == 400

    def test_non_http_scheme_blocked(self, client):
        """Non-http/https schemes are rejected by _is_safe_url."""
        resp = client.get("/mart/image-proxy", params={"url": "file:///etc/passwd"})
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 3. Bad content-type
# ---------------------------------------------------------------------------

class TestBadContentType:
    @patch("api.routes.mart.http_requests")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_html_content_type_rejected(self, _mock_safe, mock_requests, client):
        """text/html response is rejected with 400."""
        mock_requests.get.return_value = _make_streaming_response(
            content_type="text/html",
            body=b"<html></html>",
        )
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/page"})
        assert resp.status_code == 400

    @patch("api.routes.mart.http_requests")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_json_content_type_rejected(self, _mock_safe, mock_requests, client):
        """application/json response is rejected with 400."""
        mock_requests.get.return_value = _make_streaming_response(
            content_type="application/json",
            body=b'{"error": "no"}',
        )
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/api"})
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 4. Oversized image
# ---------------------------------------------------------------------------

class TestOversizedImage:
    @patch("api.routes.mart.http_requests")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_exceeds_max_bytes_returns_413(self, _mock_safe, mock_requests, client):
        """Image larger than MAX_IMAGE_BYTES returns 413."""
        from api.routes.mart import MAX_IMAGE_BYTES

        oversized = b"\x00" * (MAX_IMAGE_BYTES + 1)
        mock_requests.get.return_value = _make_streaming_response(
            content_type="image/jpeg",
            body=oversized,
        )
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/huge.jpg"})
        assert resp.status_code == 413


# ---------------------------------------------------------------------------
# 5. Upstream error
# ---------------------------------------------------------------------------

class TestUpstreamError:
    @patch("api.routes.mart.http_requests")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_non_200_returns_502(self, _mock_safe, mock_requests, client):
        """Non-200 upstream response returns 502."""
        mock_requests.get.return_value = _make_streaming_response(
            status_code=404,
            body=b"not found",
        )
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/gone.jpg"})
        assert resp.status_code == 502

    @patch("api.routes.mart.http_requests")
    @patch("api.routes.mart._is_safe_url", return_value=True)
    def test_upstream_500_returns_502(self, _mock_safe, mock_requests, client):
        """Upstream 500 returns 502."""
        mock_requests.get.return_value = _make_streaming_response(
            status_code=500,
            body=b"server error",
        )
        resp = client.get("/mart/image-proxy", params={"url": "https://example.com/err.jpg"})
        assert resp.status_code == 502


# ---------------------------------------------------------------------------
# 6. Missing URL parameter
# ---------------------------------------------------------------------------

class TestMissingURL:
    def test_no_url_param_returns_422(self, client):
        """Missing required url query param returns 422 (FastAPI validation)."""
        resp = client.get("/mart/image-proxy")
        assert resp.status_code == 422

    def test_empty_url_param_returns_400(self, client):
        """Empty string url triggers SSRF guard or explicit 400."""
        resp = client.get("/mart/image-proxy", params={"url": ""})
        assert resp.status_code in (400, 422)
