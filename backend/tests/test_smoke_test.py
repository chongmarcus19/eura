"""Tests for smoke_test.py — verify _warn / _check branching and status-code handling."""

import types
import pytest

# Import the SmokeTest class from scripts/
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from smoke_test import SmokeTest, safe_json


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fake_response(status_code: int, body: str = "", json_obj=None):
    """Create a minimal fake response object for unit tests."""
    resp = types.SimpleNamespace()
    resp.status_code = status_code
    resp.text = body or str(json_obj or "")
    if json_obj is not None:
        resp.json = lambda: json_obj
    else:
        resp.json = lambda: (_ for _ in ()).throw(ValueError("No JSON"))
    return resp


# ---------------------------------------------------------------------------
# safe_json
# ---------------------------------------------------------------------------

class TestSafeJson:
    def test_returns_dict(self):
        resp = _fake_response(200, json_obj={"data": "ok"})
        assert safe_json(resp) == {"data": "ok"}

    def test_returns_empty_on_list(self):
        resp = _fake_response(200, json_obj=[1, 2, 3])
        assert safe_json(resp) == {}

    def test_returns_empty_on_string(self):
        resp = _fake_response(200, json_obj="just a string")
        assert safe_json(resp) == {}

    def test_returns_empty_on_none(self):
        resp = _fake_response(200, json_obj=None)
        assert safe_json(resp) == {}

    def test_returns_empty_on_non_json(self):
        resp = _fake_response(200, body="not json")
        assert safe_json(resp) == {}


# ---------------------------------------------------------------------------
# _warn — strict mode vs --allow-degraded-ai
# ---------------------------------------------------------------------------

class TestWarnBehavior:
    def test_warn_strict_mode_increments_failed(self):
        """In strict mode (default), _warn should count as a failure."""
        st = SmokeTest("http://localhost:8000", allow_degraded_ai=False)
        resp = _fake_response(502, body="AI unavailable")
        st._warn("test endpoint", resp, "AI down")

        assert st.failed == 1
        assert st.warnings == 0
        assert len(st.errors) == 1

    def test_warn_degraded_mode_increments_warning(self):
        """With --allow-degraded-ai, _warn should count as a warning, not failure."""
        st = SmokeTest("http://localhost:8000", allow_degraded_ai=True)
        resp = _fake_response(502, body="AI unavailable")
        st._warn("test endpoint", resp, "AI down")

        assert st.failed == 0
        assert st.warnings == 1
        assert len(st.errors) == 0


# ---------------------------------------------------------------------------
# _check — status code matching
# ---------------------------------------------------------------------------

class TestCheckBehavior:
    def test_check_pass(self):
        st = SmokeTest("http://localhost:8000")
        resp = _fake_response(200)
        assert st._check("test", resp) is True
        assert st.passed == 1
        assert st.failed == 0

    def test_check_wrong_status(self):
        st = SmokeTest("http://localhost:8000")
        resp = _fake_response(404, body="not found")
        assert st._check("test", resp, 200) is False
        assert st.passed == 0
        assert st.failed == 1

    def test_check_connection_error(self):
        st = SmokeTest("http://localhost:8000")
        resp = _fake_response(0, body="Connection refused")
        assert st._check("test", resp) is False
        assert st.failed == 1
        assert "connection error" in st.errors[0]


# ---------------------------------------------------------------------------
# generate outfit — 400 vs 500/502 handling
# ---------------------------------------------------------------------------

class TestGenerateOutfitStatusCodes:
    """Verify that 400 (business logic) is NOT routed through _warn,
    while 500/502 (AI degradation) ARE routed through _warn."""

    def _run_generate(self, status_code: int, allow_degraded: bool = False):
        st = SmokeTest("http://localhost:8000", allow_degraded_ai=allow_degraded)
        st.access_token = "fake-token"
        # Monkey-patch _request to return a canned response
        resp = _fake_response(status_code, json_obj={"detail": "test"})
        st._request = lambda *a, **kw: resp
        st.test_generate_outfit()
        return st

    def test_200_passes(self):
        st = self._run_generate(200)
        assert st.passed == 1
        assert st.failed == 0

    def test_400_always_passes(self):
        """400 = not enough items — expected, always a pass regardless of mode."""
        st = self._run_generate(400, allow_degraded=False)
        assert st.passed == 1
        assert st.failed == 0
        assert st.warnings == 0

    def test_500_strict_fails(self):
        """500 in strict mode should fail."""
        st = self._run_generate(500, allow_degraded=False)
        assert st.failed == 1
        assert st.warnings == 0

    def test_500_degraded_warns(self):
        """500 with --allow-degraded-ai should warn, not fail."""
        st = self._run_generate(500, allow_degraded=True)
        assert st.failed == 0
        assert st.warnings == 1

    def test_502_strict_fails(self):
        st = self._run_generate(502, allow_degraded=False)
        assert st.failed == 1

    def test_502_degraded_warns(self):
        st = self._run_generate(502, allow_degraded=True)
        assert st.warnings == 1
        assert st.failed == 0


# ---------------------------------------------------------------------------
# send message — 502 handling
# ---------------------------------------------------------------------------

class TestSendMessageStatusCodes:
    def _run_message(self, status_code: int, allow_degraded: bool = False):
        st = SmokeTest("http://localhost:8000", allow_degraded_ai=allow_degraded)
        st.access_token = "fake-token"
        st.conversation_id = "fake-conv-id"
        resp = _fake_response(status_code, json_obj={})
        st._request = lambda *a, **kw: resp
        st.test_send_message()
        return st

    def test_200_passes(self):
        st = self._run_message(200)
        assert st.passed == 1

    def test_502_strict_fails(self):
        st = self._run_message(502, allow_degraded=False)
        assert st.failed == 1

    def test_502_degraded_warns(self):
        st = self._run_message(502, allow_degraded=True)
        assert st.warnings == 1
        assert st.failed == 0

    def test_skips_without_conversation(self):
        st = SmokeTest("http://localhost:8000")
        st.conversation_id = None
        st.test_send_message()
        assert st.passed == 0
        assert st.failed == 0
