"""A readable slug and its UUID must name the same user everywhere (board #698).

The bug: the seeding tools speak slugs (set_profile takes `test_audit_jordan` and returns
`resolved_uuid`), but the read-only inspect tools queried `users` by UUID directly, so the natural
next call died on a raw Postgres error that named neither the fix nor `resolved_uuid`.

Offline: `resolve_user_id` is pure derivation (uuid5 over a fixed namespace), and the pipeline
wiring is checked with a stubbed run_c rather than a real ~35s pipeline run.

Run:  cd backend && pytest tests/test_user_id_resolution.py -q
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from eura_mcp.profiles import resolve_user_id, slug_to_uuid

# The pair from the live run in board #698, so a change to the namespace fails HERE rather than by
# silently pointing the audit skill at a different (empty) user.
JORDAN_SLUG = "test_audit_jordan"
JORDAN_UUID = "e0fda843-8085-5a4c-8062-0eccab7ebd45"


def test_the_slug_from_the_live_run_resolves_to_its_known_uuid():
    assert resolve_user_id(JORDAN_SLUG) == JORDAN_UUID
    assert slug_to_uuid(JORDAN_SLUG) == JORDAN_UUID


def test_a_uuid_passes_through_unchanged():
    """Idempotence is the whole point: callers that already carry UUIDs (the audit manifest does)
    must keep working, and must not have their UUID hashed into a second, different UUID."""
    assert resolve_user_id(JORDAN_UUID) == JORDAN_UUID
    assert resolve_user_id(resolve_user_id(JORDAN_SLUG)) == JORDAN_UUID


def test_uuid_spellings_normalise_to_one_form():
    """Upper case, braces and the hyphenless form are the same row; the cache key must agree."""
    assert resolve_user_id(JORDAN_UUID.upper()) == JORDAN_UUID
    assert resolve_user_id("{" + JORDAN_UUID + "}") == JORDAN_UUID
    assert resolve_user_id(JORDAN_UUID.replace("-", "")) == JORDAN_UUID


def test_different_slugs_do_not_collide():
    assert resolve_user_id("test_audit_jordan") != resolve_user_id("test_audit_sam")


def test_a_non_test_slug_is_still_resolved_not_refused():
    """resolve_user_id deliberately does not apply require_test_slug: that guard protects WRITES,
    and these callers only read. Refusing the slug form of a user whose UUID was already accepted
    would be a new restriction wearing a bug fix's clothes."""
    out = resolve_user_id("marcus")
    assert out == str(uuid.UUID(out))  # a real UUID came back, no exception


def test_inspect_resolves_before_the_cache_key_so_slug_and_uuid_share_one_run(monkeypatch):
    """The reason resolution lives in _run_full and not in the two tools: one fix instead of two,
    and the slug and the UUID address the SAME cache entry instead of paying for two identical
    ~35s runs and then inviting a comparison between them.

    H6 (audit): the raw-UUID branch is now gated behind EURA_MCP_INSPECT_REAL_USER=1 to keep a
    typo from silently reading a real user; the cache-key invariance this test guards is unchanged
    on either side of that gate. Set the env var for the UUID branch and assert the same property."""
    from board_mcp import pipeline_inspect as pi

    calls: list[str] = []

    async def _fake_run_ab(image, occasion, weather, said, verdict_model=None):
        return ("AB", "SUBJECT")

    async def _fake_run_c(ab, *, session_id, turn_index, base_subject, user_id, fit_model=None):
        calls.append(user_id)
        return f"artifact-for-{user_id}"

    monkeypatch.setattr(pi, "_run_ab", _fake_run_ab)
    monkeypatch.setitem(sys.modules, "services.reasoner", type(sys)("services.reasoner"))
    sys.modules["services.reasoner"].run_c = _fake_run_c
    monkeypatch.setenv("EURA_MCP_INSPECT_REAL_USER", "1")
    pi._art_cache.clear()

    first = asyncio.run(pi._run_full(b"photo-bytes", JORDAN_SLUG, "work", None, None))
    second = asyncio.run(pi._run_full(b"photo-bytes", JORDAN_UUID, "work", None, None))

    assert first == second == f"artifact-for-{JORDAN_UUID}"
    assert calls == [JORDAN_UUID], "the second call must be a cache hit, not a second pipeline run"


def test_inspect_refuses_a_raw_uuid_by_default(monkeypatch):
    """H6 (audit): the gate this test guards. A raw UUID without the escape env var is refused,
    so a founder pasting a real user's id in place of a test slug does not silently return their
    private taste + coaching state. The mirror of the test above."""
    import pytest

    from board_mcp import pipeline_inspect as pi

    async def _fake_run_ab(image, occasion, weather, said, verdict_model=None):
        return ("AB", "SUBJECT")

    monkeypatch.setattr(pi, "_run_ab", _fake_run_ab)
    monkeypatch.delenv("EURA_MCP_INSPECT_REAL_USER", raising=False)
    pi._art_cache.clear()

    with pytest.raises(ValueError, match="refuses a raw UUID"):
        asyncio.run(pi._run_full(b"photo-bytes", JORDAN_UUID, "work", None, None))
