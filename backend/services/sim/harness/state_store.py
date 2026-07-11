"""StateStore — persist a sandbox user's Mart ledger across sessions (CD #294).

The persistent sandbox splits its state deliberately:
  - closet + taste live in the REAL DB (eura_mcp seeds them; capture writes `source='seen'`
    rows) — durable product state coaching AND the feed both read.
  - the Mart ledger + feed snapshot live HERE, one JSON file per user slug, behind this seam.

CD #294 chose LOCAL JSON now, DB later = a ONE-FILE swap: prod re-implements this same tiny
protocol over Marcus's tables and nothing above it changes. The payload is exactly the Mart's
serializable `snapshot()["ledger"]` (which, since mart.py fix (a), carries feed + turn + dirty),
wrapped with a little sandbox metadata (persona, variant, last delta).

BINDING CONDITION (CD #294 fix b): this store tears down IN LOCKSTEP with `eura_mcp.reset`
(which cascades the DB user). The sandbox's `reset` verb calls `delete(slug)` whenever it resets
the DB user — otherwise the local store desyncs into a split-brain (a live ledger for a user whose
DB rows are gone). Every sandbox slug is `test_sim_*`: the isolation namespace `require_test_slug`
already protects, and the guard below refuses to write/read/delete any slug that is not `test_`-
prefixed (mirroring `eura_mcp.profiles.require_test_slug`) and rejects path-unsafe slugs so a slug
can never escape the store directory.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Protocol

# The sandbox namespace. `test_sim_*` is the slug family reset can reach; the store refuses
# anything outside `test_` so a stray real-user id can never land a file here.
_SLUG_RE = re.compile(r"^test_[A-Za-z0-9_]+$")

# The default on-disk home. Under the sim harness fixtures tree (NOT `data/`) so it never
# collides with the #270-owned looks registry, and a whole sandbox wipes with one `rm -rf`.
DEFAULT_STORE_DIR = Path(__file__).resolve().parent / "fixtures" / "sandbox_state"


class StateStoreError(ValueError):
    """Raised on misuse (a non-test / path-unsafe slug). Surfaced to the caller."""


def require_sandbox_slug(slug: str) -> str:
    """Guardrail: only a `test_`-prefixed, path-safe slug may touch the store. Mirrors
    `eura_mcp.profiles.require_test_slug` so the DB and the local store share ONE namespace,
    and additionally forbids `/`, `\\`, `..`, and other filename-unsafe characters (the slug
    IS the filename) so a slug can never traverse out of the store directory."""
    if not isinstance(slug, str) or not _SLUG_RE.match(slug):
        raise StateStoreError(
            f"Refusing to operate on {slug!r}: the sandbox StateStore only touches "
            f"'test_'-prefixed, [A-Za-z0-9_] slugs (isolation + path safety)."
        )
    return slug


class StateStore(Protocol):
    """The persistence seam the sandbox drives. LOCAL JSON today (`JsonStateStore`), Marcus's
    DB later — same five methods, so the swap never reaches the sandbox driver."""

    def save(self, slug: str, payload: dict[str, Any]) -> None: ...

    def load(self, slug: str) -> dict[str, Any] | None:
        """The persisted payload, or None if the user has no saved state yet."""
        ...

    def delete(self, slug: str) -> bool:
        """Tear down one user's state. True if something was removed (idempotent — a missing
        user is a clean False, never an error). Called in lockstep with `eura_mcp.reset`."""
        ...

    def exists(self, slug: str) -> bool: ...

    def list_slugs(self) -> list[str]:
        """Every slug with persisted state — the sandbox roster (and the sweep list for a
        full teardown)."""
        ...


class JsonStateStore:
    """LOCAL-JSON `StateStore`: one `<slug>.json` per user under `root`. Atomic writes (temp
    file + replace) so a crash mid-write never leaves a half-written ledger. Import-light,
    keyless, offline — safe in unit tests (point `root` at a tmp dir)."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root is not None else DEFAULT_STORE_DIR

    def _path(self, slug: str) -> Path:
        require_sandbox_slug(slug)
        return self.root / f"{slug}.json"

    def save(self, slug: str, payload: dict[str, Any]) -> None:
        path = self._path(slug)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")
        tmp.replace(path)  # atomic on the same filesystem

    def load(self, slug: str) -> dict[str, Any] | None:
        path = self._path(slug)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            # A corrupt file reads as "no state" rather than crashing the sandbox — the user
            # re-onboards from the DB (closet + taste are still there); only the ledger is lost.
            return None

    def delete(self, slug: str) -> bool:
        path = self._path(slug)
        existed = path.exists()
        path.unlink(missing_ok=True)
        # sweep any leftover temp file too (a crash between write and replace)
        path.with_suffix(".json.tmp").unlink(missing_ok=True)
        return existed

    def exists(self, slug: str) -> bool:
        return self._path(slug).exists()

    def list_slugs(self) -> list[str]:
        if not self.root.exists():
            return []
        return sorted(p.stem for p in self.root.glob("test_*.json") if _SLUG_RE.match(p.stem))


class DbStateStore:
    """DB-backed `StateStore` (CD #294 "DB later"): the sandbox ledger persists to a `sandbox_state`
    table (slug PK + JSONB payload) instead of a local JSON file, so it SURVIVES a Railway redeploy —
    the fixtures dir has no mounted volume and resets on every deploy, silently wiping evolution
    state. Same five methods + the same `require_sandbox_slug` guard as `JsonStateStore`, so the swap
    never reaches the sandbox driver.

    Lazy DB handle (import-light, like `DbProfileReader`). Self-bootstraps the table with a
    `CREATE TABLE IF NOT EXISTS`, so it works whether or not migration 050 has been applied on the
    target DB (the app's migration runner only auto-applies a hardcoded list). Payload is serialized
    with `default=str` to match `JsonStateStore` (a datetime in the ledger stringifies, never raises)."""

    def __init__(self, db: Any = None) -> None:
        self._db = db
        self._ensured = False

    def _database(self):
        if self._db is None:
            from services.storage.closet_db import ClosetDatabase

            self._db = ClosetDatabase()
        return self._db

    def _ensure_table(self, cursor) -> None:
        if self._ensured:
            return
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS sandbox_state (
                slug TEXT PRIMARY KEY,
                payload JSONB NOT NULL,
                updated_at TIMESTAMPTZ DEFAULT NOW()
            )
            """
        )
        self._ensured = True

    def save(self, slug: str, payload: dict[str, Any]) -> None:
        require_sandbox_slug(slug)
        from psycopg2.extras import Json

        wrapped = Json(payload, dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str))
        with self._database().get_connection() as conn:
            cursor = conn.cursor()
            self._ensure_table(cursor)
            cursor.execute(
                """
                INSERT INTO sandbox_state (slug, payload, updated_at)
                VALUES (%s, %s, NOW())
                ON CONFLICT (slug) DO UPDATE SET payload = EXCLUDED.payload, updated_at = NOW()
                """,
                (slug, wrapped),
            )

    def load(self, slug: str) -> dict[str, Any] | None:
        require_sandbox_slug(slug)
        with self._database().get_connection() as conn:
            cursor = conn.cursor()
            self._ensure_table(cursor)
            cursor.execute("SELECT payload FROM sandbox_state WHERE slug = %s", (slug,))
            row = cursor.fetchone()
        if not row:
            return None
        payload = row["payload"]  # JSONB comes back already parsed
        return payload if isinstance(payload, dict) else None

    def delete(self, slug: str) -> bool:
        require_sandbox_slug(slug)
        with self._database().get_connection() as conn:
            cursor = conn.cursor()
            self._ensure_table(cursor)
            cursor.execute("DELETE FROM sandbox_state WHERE slug = %s", (slug,))
            return cursor.rowcount > 0

    def exists(self, slug: str) -> bool:
        require_sandbox_slug(slug)
        with self._database().get_connection() as conn:
            cursor = conn.cursor()
            self._ensure_table(cursor)
            cursor.execute("SELECT 1 FROM sandbox_state WHERE slug = %s", (slug,))
            return cursor.fetchone() is not None

    def list_slugs(self) -> list[str]:
        with self._database().get_connection() as conn:
            cursor = conn.cursor()
            self._ensure_table(cursor)
            cursor.execute("SELECT slug FROM sandbox_state ORDER BY slug")
            rows = cursor.fetchall()
        # Only test_ slugs can ever be written (require_sandbox_slug on save); filter defensively.
        return [r["slug"] for r in rows if _SLUG_RE.match(r["slug"])]
