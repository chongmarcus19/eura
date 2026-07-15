"""Contract guard for the camera sim's closet reader (eura_mcp.server._owned_closet_names).

It feeds closet_matches / cold_identified (Phase 3). Its documented contract is "never raises: a
closet read failing must cost the match signal, not the whole turn." Pin that here so a future
refactor that drops the try/except fails in CI, not on a live build-loop turn.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


def test_owned_closet_names_returns_empty_on_db_failure(monkeypatch):
    from eura_mcp import server

    def boom(*args, **kwargs):
        raise RuntimeError("closet read exploded")

    # Replace the DB read with one that throws; the reader must swallow it and yield [].
    monkeypatch.setattr(server._db, "get_user_items", boom)
    assert server._owned_closet_names("test-uuid-does-not-matter") == []


def test_owned_closet_names_skips_rows_without_a_name(monkeypatch):
    from eura_mcp import server

    rows = [{"name": "navy blazer"}, {"name": None}, {"other": "x"}, {"name": "white tee"}]
    monkeypatch.setattr(server._db, "get_user_items", lambda *a, **k: rows)
    # Only real names survive — a NULL/absent name must not become an empty-string closet entry
    # that would then match nothing (or, worse, everything) in _match_closet.
    assert server._owned_closet_names("test-uuid") == ["navy blazer", "white tee"]
