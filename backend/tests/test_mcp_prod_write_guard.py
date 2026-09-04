"""Guard on `eura_mcp.profiles._upsert_user_row` — never silently write
`@test.local` rows to a non-local database. Audit follow-up on 2026-09-03,
after psql showed 1892 of 2018 users in prod were `@test.local` seeds from
this exact code path.
"""

from __future__ import annotations

import pytest

from eura_mcp.profiles import ProfileError, _looks_like_prod_database_url, _upsert_user_row


class _FakeCursor:
    def __init__(self):
        self.executed: list[tuple[str, tuple]] = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))


@pytest.mark.parametrize(
    "url,expected",
    [
        ("", False),
        ("postgresql://u:p@localhost:5432/eura", False),
        ("postgres://u:p@127.0.0.1:5432/eura", False),
        ("postgres://u:p@[::1]:5432/eura", False),
        ("postgres://u:p@host.docker.internal:5432/eura", False),
        ("postgres://u:p@some-rlwy.net.railway.internal:5432/railway", True),
        ("postgres://u:p@db.internal.company.com:5432/mira", True),
    ],
)
def test_prod_url_detection(monkeypatch, url, expected):
    """Local hosts (including the Docker-Desktop passthrough) count as safe;
    anything with a resolvable hostname is treated as prod-shaped."""
    monkeypatch.setenv("DATABASE_URL", url) if url else monkeypatch.delenv("DATABASE_URL", raising=False)
    assert _looks_like_prod_database_url() is expected


def test_upsert_writes_when_database_is_local(monkeypatch):
    """Founder laptop with a localhost DB: the seed proceeds normally."""
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@localhost:5432/eura_dev")
    monkeypatch.delenv("EURA_MCP_ALLOW_PROD_WRITES", raising=False)
    cur = _FakeCursor()
    _upsert_user_row(cur, "aaa-bbb-ccc", "test_local_slug")
    assert len(cur.executed) == 1
    assert "INSERT INTO users" in cur.executed[0][0]


def test_upsert_refuses_when_database_looks_like_prod(monkeypatch):
    """The bug this closes: MCP tools inheriting Railway's DATABASE_URL and
    landing `@test.local` rows in prod on every sim run."""
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@some-rlwy.net.railway.internal:5432/railway")
    monkeypatch.delenv("EURA_MCP_ALLOW_PROD_WRITES", raising=False)
    cur = _FakeCursor()
    with pytest.raises(ProfileError, match="Refusing to seed"):
        _upsert_user_row(cur, "aaa-bbb-ccc", "test_local_slug")
    assert cur.executed == [], "the guarded path must not have written a row"


def test_upsert_lets_the_escape_hatch_through(monkeypatch):
    """When someone deliberately needs to seed against a non-local DB (e.g.
    staging), setting EURA_MCP_ALLOW_PROD_WRITES=1 explicitly opts in.
    The refusal only exists to catch the SILENT default, not to block
    intentional operator action."""
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@some-rlwy.net.railway.internal:5432/railway")
    monkeypatch.setenv("EURA_MCP_ALLOW_PROD_WRITES", "1")
    cur = _FakeCursor()
    _upsert_user_row(cur, "aaa-bbb-ccc", "test_local_slug")
    assert len(cur.executed) == 1
    assert "INSERT INTO users" in cur.executed[0][0]


def test_escape_hatch_only_accepts_exact_one(monkeypatch):
    """Guard on the guard: a stale/truthy-ish value like 'true' or 'yes'
    must not bypass — only the explicit '1' does. This keeps the escape
    from being tripped by accident (e.g. a boilerplate `EURA_MCP_ALLOW_PROD_WRITES=true`
    someone copy-pasted from another convention)."""
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@remote.example.com:5432/mira")
    for bad in ("true", "yes", "on", "0", "TRUE"):
        monkeypatch.setenv("EURA_MCP_ALLOW_PROD_WRITES", bad)
        cur = _FakeCursor()
        with pytest.raises(ProfileError):
            _upsert_user_row(cur, "u", "test_slug")
        assert cur.executed == []
