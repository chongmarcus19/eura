#!/usr/bin/env python3
"""
Eura API Smoke Test
===================
Validates the critical happy path against a running backend.
Run before every TestFlight build to catch regressions.

Usage:
    python scripts/smoke_test.py                         # default: http://localhost:8000
    python scripts/smoke_test.py --base-url https://api.eura.style
    python scripts/smoke_test.py --keep-user              # don't delete test user after run
    python scripts/smoke_test.py --allow-degraded-ai      # treat AI 500/502 as warnings not failures

Covers:
    1. Health check
    2. Register → Login → Token refresh
    3. Get profile / onboarding status
    4. Upload closet item (photo)
    5. List closet items
    6. Generate outfit
    7. List outfits
    8. Start conversation → Send message
    9. Delete test user (cleanup)
"""

import argparse
import os
import sys
import time
import uuid

try:
    import requests
except ImportError:
    print("ERROR: 'requests' package required. Run: pip install requests")
    sys.exit(1)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

DEFAULT_BASE_URL = "http://localhost:8000"
TEST_EMAIL = f"smoketest_{uuid.uuid4().hex[:8]}@test.eura.style"
TEST_PASSWORD = "SmokeTest_2026!"
TEST_NAME = "Smoke Tester"
REQUEST_TIMEOUT = 30  # seconds per request

# Minimal 1x1 red PNG for upload tests (89 bytes)
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
    b"\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00"
    b"\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00"
    b"\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


def safe_json(resp: requests.Response) -> dict:
    """Parse JSON response, returning {} on non-JSON or non-dict bodies."""
    try:
        obj = resp.json()
        return obj if isinstance(obj, dict) else {}
    except (ValueError, TypeError):
        return {}


class SmokeTest:
    def __init__(self, base_url: str, keep_user: bool = False, allow_degraded_ai: bool = False):
        self.base_url = base_url.rstrip("/")
        self.keep_user = keep_user
        self.allow_degraded_ai = allow_degraded_ai
        self.session = requests.Session()
        self.access_token = None
        self.refresh_token = None
        self.user_id = None
        self.item_id = None
        self.outfit_id = None
        self.conversation_id = None
        self.passed = 0
        self.failed = 0
        self.warnings = 0
        self.errors = []

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.access_token:
            h["Authorization"] = f"Bearer {self.access_token}"
        return h

    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        """Make an HTTP request with timeout and error handling."""
        kwargs.setdefault("timeout", REQUEST_TIMEOUT)
        try:
            return self.session.request(method, url, **kwargs)
        except requests.RequestException as e:
            # Create a fake response for the checker
            fake = requests.Response()
            fake.status_code = 0
            fake._content = str(e).encode()
            return fake

    def _check(self, name: str, resp: requests.Response, expected_status: int = 200):
        if resp.status_code == expected_status:
            self.passed += 1
            print(f"  ✓ {name} ({resp.status_code})")
            return True
        elif resp.status_code == 0:
            self.failed += 1
            msg = f"  ✗ {name} — connection error: {resp.text[:200]}"
            print(msg)
            self.errors.append(msg)
            return False
        else:
            self.failed += 1
            body = resp.text[:200]
            msg = f"  ✗ {name} — expected {expected_status}, got {resp.status_code}: {body}"
            print(msg)
            self.errors.append(msg)
            return False

    def _warn(self, name: str, resp: requests.Response, reason: str):
        """Record an AI-degraded warning (pass if --allow-degraded-ai, fail otherwise)."""
        if self.allow_degraded_ai:
            self.warnings += 1
            print(f"  ⚠ {name} ({resp.status_code} — {reason})")
        else:
            self.failed += 1
            msg = f"  ✗ {name} — {reason} ({resp.status_code}). Pass --allow-degraded-ai to treat as warning."
            print(msg)
            self.errors.append(msg)

    # ------------------------------------------------------------------
    # Tests
    # ------------------------------------------------------------------

    def test_health(self):
        print("\n[1] Health check")
        resp = self._request("GET", f"{self.base_url}/health")
        self._check("GET /health", resp)

    def test_register(self):
        print("\n[2] Register")
        resp = self._request(
            "POST",
            f"{self.base_url}/auth/register",
            json={"email": TEST_EMAIL, "password": TEST_PASSWORD, "name": TEST_NAME},
        )
        if self._check("POST /auth/register", resp, 201):
            data = safe_json(resp).get("data", {})
            self.access_token = data.get("accessToken") or data.get("access_token")
            self.refresh_token = data.get("refreshToken") or data.get("refresh_token")
            self.user_id = data.get("user", {}).get("id") or data.get("user", {}).get("user_id")

    def test_login(self):
        print("\n[3] Login")
        resp = self._request(
            "POST",
            f"{self.base_url}/auth/login",
            json={"email": TEST_EMAIL, "password": TEST_PASSWORD},
        )
        if self._check("POST /auth/login", resp):
            data = safe_json(resp).get("data", {})
            self.access_token = data.get("accessToken") or data.get("access_token")
            self.refresh_token = data.get("refreshToken") or data.get("refresh_token")

    def test_refresh_token(self):
        print("\n[4] Token refresh")
        if not self.refresh_token:
            print("  ⊘ Skipped (no refresh token)")
            return
        resp = self._request(
            "POST",
            f"{self.base_url}/auth/refresh",
            json={"refreshToken": self.refresh_token},
        )
        if self._check("POST /auth/refresh", resp):
            data = safe_json(resp).get("data", {})
            self.access_token = data.get("accessToken") or data.get("access_token")
            self.refresh_token = data.get("refreshToken") or data.get("refresh_token", self.refresh_token)

    def test_profile(self):
        print("\n[5] Get profile")
        resp = self._request("GET", f"{self.base_url}/user/profile", headers=self._headers())
        self._check("GET /user/profile", resp)

    def test_onboarding_status(self):
        print("\n[6] Onboarding status")
        resp = self._request("GET", f"{self.base_url}/user/onboarding-status", headers=self._headers())
        self._check("GET /user/onboarding-status", resp)

    def test_upload_item(self):
        print("\n[7] Upload closet item")
        headers = {"Authorization": f"Bearer {self.access_token}"}
        files = {"file": ("test_item.png", TINY_PNG, "image/png")}
        data = {"name": "Smoke Test Shirt", "category": "tops"}
        resp = self._request(
            "POST",
            f"{self.base_url}/closet/items/upload",
            headers=headers,
            files=files,
            data=data,
        )
        if resp.status_code == 201:
            self.passed += 1
            print(f"  ✓ POST /closet/items/upload ({resp.status_code})")
            item_data = safe_json(resp).get("data", {})
            self.item_id = item_data.get("item_id") or item_data.get("id")
        elif resp.status_code == 500:
            self._warn("POST /closet/items/upload", resp, "AI analysis failed on test image")
        else:
            self._check("POST /closet/items/upload", resp, 201)

    def test_list_items(self):
        print("\n[8] List closet items")
        resp = self._request("GET", f"{self.base_url}/closet/items", headers=self._headers())
        if self._check("GET /closet/items", resp):
            data = safe_json(resp).get("data", [])
            items = data if isinstance(data, list) else data.get("items", [])
            print(f"       → {len(items)} item(s) in closet")

    def test_generate_outfit(self):
        print("\n[9] Generate outfit")
        resp = self._request(
            "POST",
            f"{self.base_url}/outfits/generate",
            headers=self._headers(),
            json={"occasion": "casual", "count": 1},
        )
        if resp.status_code == 200:
            self.passed += 1
            print(f"  ✓ POST /outfits/generate ({resp.status_code})")
        elif resp.status_code == 400:
            # 400 = not enough items — expected with empty/tiny closet, always pass
            self.passed += 1
            print("  ✓ POST /outfits/generate (400 — not enough items, expected)")
        elif resp.status_code in (500, 502):
            # AI availability issue — only degraded if flag set
            self._warn("POST /outfits/generate", resp, "AI unavailable")
        else:
            self._check("POST /outfits/generate", resp)

    def test_list_outfits(self):
        print("\n[10] List outfits")
        resp = self._request("GET", f"{self.base_url}/outfits", headers=self._headers())
        if self._check("GET /outfits", resp):
            data = safe_json(resp).get("data", [])
            outfits = data if isinstance(data, list) else data.get("outfits", [])
            print(f"       → {len(outfits)} outfit(s)")

    def test_start_conversation(self):
        print("\n[11] Start conversation")
        resp = self._request(
            "POST",
            f"{self.base_url}/conversation/start",
            headers=self._headers(),
            json={},
        )
        if self._check("POST /conversation/start", resp, 201):
            data = safe_json(resp).get("data", {})
            conv = data.get("conversation", {})
            self.conversation_id = conv.get("id") or data.get("conversation_id")

    def test_send_message(self):
        print("\n[12] Send message")
        if not self.conversation_id:
            print("  ⊘ Skipped (no conversation)")
            return
        resp = self._request(
            "POST",
            f"{self.base_url}/conversation/{self.conversation_id}/message",
            headers=self._headers(),
            json={"content": "What should I wear today?"},
        )
        if resp.status_code == 200:
            self.passed += 1
            print(f"  ✓ POST /conversation/message ({resp.status_code})")
        elif resp.status_code == 502:
            self._warn("POST /conversation/message", resp, "AI unavailable")
        else:
            self._check("POST /conversation/message", resp)

    def test_delete_user(self):
        print("\n[13] Cleanup — delete test user")
        if self.keep_user:
            print("  ⊘ Skipped (--keep-user)")
            return
        resp = self._request("DELETE", f"{self.base_url}/user/account", headers=self._headers())
        self._check("DELETE /user/account", resp)

    # ------------------------------------------------------------------
    # Runner
    # ------------------------------------------------------------------

    def run(self):
        print("═══ Eura Smoke Test ═══")
        print(f"Target: {self.base_url}")
        print(f"Test user: {TEST_EMAIL}")
        if self.allow_degraded_ai:
            print("Mode: --allow-degraded-ai (AI failures are warnings)")
        start = time.time()

        self.test_health()
        self.test_register()

        if not self.access_token:
            print("\n✗ Registration failed — cannot continue.")
            return False

        self.test_login()
        self.test_refresh_token()
        self.test_profile()
        self.test_onboarding_status()
        self.test_upload_item()
        self.test_list_items()
        self.test_generate_outfit()
        self.test_list_outfits()
        self.test_start_conversation()
        self.test_send_message()
        self.test_delete_user()

        elapsed = time.time() - start
        total = self.passed + self.failed
        warning_str = f", {self.warnings} warning(s)" if self.warnings else ""
        print(f"\n═══ Results: {self.passed}/{total} passed{warning_str} in {elapsed:.1f}s ═══")

        if self.errors:
            print("\nFailures:")
            for e in self.errors:
                print(e)

        return self.failed == 0


def main():
    parser = argparse.ArgumentParser(description="Eura API Smoke Test")
    parser.add_argument(
        "--base-url",
        default=os.getenv("SMOKE_TEST_URL", DEFAULT_BASE_URL),
        help=f"Backend URL (default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--keep-user",
        action="store_true",
        help="Don't delete the test user after the run",
    )
    parser.add_argument(
        "--allow-degraded-ai",
        action="store_true",
        help="Treat AI-related 500/502 as warnings instead of failures",
    )
    args = parser.parse_args()

    test = SmokeTest(args.base_url, args.keep_user, args.allow_degraded_ai)
    success = test.run()
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
