"""Acceptance tests for the system-model static collector.

The headline test is `test_taste_signals_column_is_not_confused_with_the_dict_key`.
`taste_signals` exists twice in this codebase with completely different meanings:

  * a JSONB COLUMN on `distilled_sessions`, and
  * a dict key in the LLM extraction payloads handled by
    `controller/taste_context.py` and `methods/rejection_extractor.py`.

A collector that matches on the bare name sees the dict key, concludes the column
is read, and misses a real dead-storage finding. That is the precise failure this
suite exists to prevent — the collector's whole value is that its findings can be
trusted without re-deriving them by hand.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from services.sysmodel import collect_static
from services.sysmodel.schema_catalog import build_catalog

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def model() -> dict:
    return collect_static.collect(BACKEND)


# ---------------------------------------------------------------------------
# Schema catalog
# ---------------------------------------------------------------------------


def test_catalog_replays_drops_so_removed_columns_are_not_reported_as_dead():
    """migrations 044-051 drop tables/columns the base schema still declares.

    If the catalog only read schema.sql, every dropped column would show up as
    dead weight — noise that would bury the real findings.
    """
    catalog = build_catalog(BACKEND)
    assert "conversational_entries" not in catalog, (
        "migration 049 drops conversational_entries; the catalog must replay DROPs"
    )
    assert "distilled_sessions" in catalog
    assert "taste_signals" in catalog["distilled_sessions"].columns


def test_catalog_marks_db_filled_columns_as_db_managed():
    """PK / DEFAULT columns have no application writer by design.

    Reporting them as phantoms produced 40+ false findings before this existed.
    """
    catalog = build_catalog(BACKEND)
    assert "id" in catalog["distilled_sessions"].db_managed
    assert "distilled_at" in catalog["distilled_sessions"].db_managed


# ---------------------------------------------------------------------------
# The acceptance test (board #81 / #83)
# ---------------------------------------------------------------------------


def test_taste_signals_dict_key_handlers_are_not_miscounted_as_column_reads(model):
    """THE TRAP (rewritten for taste identity evolution v1 — board #119 triage).

    Bare-name matching on `taste_signals` must not count a file that merely
    handles the LLM-payload KEY as a reader of the distilled_sessions COLUMN.
    `methods/rejection_extractor.py` builds a taste_signals dict key and never
    touches the column — it must stay out of the readers.

    `controller/taste_context.py` USED to be the headline example here on the
    same "handles the key, not the column" grounds. That is no longer true: the
    cadence-review reader (_fetch_signals_since_review) issues a genuine SELECT
    of the column, so taste_context.py is now a REAL reader. The precision guard
    is unchanged; the specific example moved.
    """
    info = model["columns"]["distilled_sessions.taste_signals"]
    reader_files = {r["file"] for r in info["readers"]}

    assert "methods/rejection_extractor.py" not in reader_files, (
        "rejection_extractor.py builds a taste_signals dict key, not a column read"
    )
    assert "controller/taste_context.py" in reader_files, (
        "taste_context.py is now a genuine column reader via the identity review "
        "(_fetch_signals_since_review); if it dropped out, the review reader broke"
    )


def test_taste_signals_column_is_written_by_distillation(model):
    info = model["columns"]["distilled_sessions.taste_signals"]
    writers = {(w["file"], w["layer"]) for w in info["writers"]}
    assert ("services/memory/distillation_service.py", "prod") in writers


def test_taste_signals_is_never_read_by_the_live_coaching_prompt(model):
    """The LIVE coaching-prompt path still never reads this column directly.

    Updated for taste identity evolution v1 (board #119): the column is no
    longer dead to the conversation loop — the cadence-review reader in the
    MEMORY layer now consumes it to re-extract taste_identity (see
    `test_taste_signals_now_read_by_mart_and_the_identity_review`). But that is
    the memory layer reading post-session, NOT the live coaching prompt reading
    the column at turn time. The 'coaching' subsystem is still absent from
    read_by: the prompt reaches taste_signals only via SELECT * into the Tier-1
    snapshot and then never keys it. Reachable is not read.
    """
    info = model["columns"]["distilled_sessions.taste_signals"]
    assert "coaching" not in info["read_by"], f"expected no live-coaching reader, got {info['readers']}"
    star_files = {r["file"] for r in info["select_star"]}
    assert "services/memory/session_memory.py" in star_files


def test_taste_signals_now_read_by_mart_and_the_identity_review(model):
    """REWRITTEN for taste identity evolution v1 (board #119 triage).

    Old premise: Mart's feed profile is the SOLE consumer — the encoded form of
    board #106's asserted finding "coaching never reads the taste signals its
    own sessions produce". This build CLOSES that gap: the cadence-review reader
    (_fetch_signals_since_review) consumes the column to re-extract
    taste_identity, so the memory layer reads its own signals. Deleting the test
    would silently drop the coverage that proves the gap is closed.
    """
    info = model["columns"]["distilled_sessions.taste_signals"]
    assert set(info["read_by"]) == {"mart", "memory"}, (
        f"expected both Mart and the identity-review (memory) consumer, got {info['read_by']}"
    )
    reader_files = {r["file"] for r in info["readers"]}
    assert "services/closet/profile.py" in reader_files, (
        "the Mart reader is DbProfileReader._read_recent_distilled_signals"
    )
    assert "controller/taste_context.py" in reader_files, (
        "the new reader is TasteContextMixin._fetch_signals_since_review"
    )


def test_sibling_distilled_columns_are_genuinely_write_only(model):
    """items_worn / decisions_made are the same shape with no Mart rescue."""
    for column in ("items_worn", "decisions_made"):
        info = model["columns"][f"distilled_sessions.{column}"]
        assert info["verdict"] == "write_only", (
            f"distilled_sessions.{column}: {info['verdict']} (read_by={info['read_by']})"
        )


# ---------------------------------------------------------------------------
# Wiring — these fail if the mechanism is removed, not just the pure function
# ---------------------------------------------------------------------------


def _collect_synthetic(tmp_path: Path, files: dict[str, str]) -> dict:
    (tmp_path / "services" / "storage").mkdir(parents=True)
    (tmp_path / "api").mkdir(parents=True)
    (tmp_path / "migrations").mkdir(parents=True)
    (tmp_path / "api" / "main.py").write_text("migration_files = []")
    (tmp_path / "services" / "storage" / "schema.sql").write_text(
        "CREATE TABLE IF NOT EXISTS widgets (\n"
        "    widget_id UUID PRIMARY KEY,\n"
        "    payload JSONB,\n"
        "    tally INTEGER\n"
        ");"
    )
    for name, body in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body))
    return collect_static.collect(tmp_path)


def test_wiring_untainted_dict_key_is_not_a_column_read(tmp_path):
    """A dict key that never came from a cursor must not count as a read.

    This is the trap in miniature. Delete the taint check in `_resolve_key` and
    this test goes red.
    """
    model = _collect_synthetic(
        tmp_path,
        {
            "services/writer.py": """
                def save(cursor, blob):
                    cursor.execute("INSERT INTO widgets (widget_id, payload) VALUES (%s, %s)", (1, blob))
            """,
            "services/decoy.py": """
                import json

                def parse(raw):
                    # Same NAME as the column, but this dict came from an LLM,
                    # not from a database row.
                    summary = json.loads(raw)
                    return summary.get("payload")
            """,
        },
    )
    info = model["columns"]["widgets.payload"]
    assert info["verdict"] == "write_only", f"decoy dict key was counted: {info['readers']}"


def test_wiring_cursor_derived_key_access_is_a_column_read(tmp_path):
    """The positive half: a key read off a real cursor row IS a read.

    Without this, `test_wiring_untainted_dict_key_is_not_a_column_read` could be
    passed by a collector that simply never detects keyed reads at all.
    """
    model = _collect_synthetic(
        tmp_path,
        {
            "services/writer.py": """
                def save(cursor, blob):
                    cursor.execute("INSERT INTO widgets (widget_id, payload) VALUES (%s, %s)", (1, blob))
            """,
            "services/reader.py": """
                def load(cursor):
                    cursor.execute("SELECT * FROM widgets WHERE widget_id = %s", (1,))
                    row = cursor.fetchone()
                    return row["payload"]
            """,
        },
    )
    info = model["columns"]["widgets.payload"]
    assert info["verdict"] == "live", f"cursor-derived read was missed: {info}"


def test_wiring_select_star_alone_is_not_a_read(tmp_path):
    """SELECT * puts a row in scope; it does not read any particular column.

    This distinction is the entire reason `distilled_sessions.taste_signals`
    could be missed by a cruder collector.
    """
    model = _collect_synthetic(
        tmp_path,
        {
            "services/writer.py": """
                def save(cursor, n):
                    cursor.execute("INSERT INTO widgets (widget_id, tally) VALUES (%s, %s)", (1, n))

                def load(cursor):
                    cursor.execute("SELECT * FROM widgets")
                    return cursor.fetchall()
            """,
        },
    )
    info = model["columns"]["widgets.tally"]
    assert info["verdict"] == "write_only"
    assert info["select_star"], "the SELECT * should still be recorded as reachability"


def test_wiring_dynamic_column_list_is_declared_opaque_not_phantom(tmp_path):
    """A runtime-built column list is a blind spot; say so rather than guess.

    `services/product_library/products.py` writes this way. Before this was
    handled the collector reported seven of that table's columns as phantoms —
    all false.
    """
    model = _collect_synthetic(
        tmp_path,
        {
            "services/dyn.py": """
                def save(cursor, cols, values):
                    sql = f"INSERT INTO widgets ({', '.join(cols)}) VALUES (%s)"
                    cursor.execute(sql, values)

                def load(cursor):
                    cursor.execute("SELECT tally FROM widgets")
                    return cursor.fetchall()
            """,
        },
    )
    assert "widgets" in model["opaque_write_tables"]
    assert model["columns"]["widgets.tally"]["verdict"] == "opaque", (
        "a column on a table we cannot see the writes of must not be called phantom"
    )


def test_wiring_taint_follows_a_function_return_across_modules(tmp_path):
    """load_tier1 -> caller is a real two-hop chain in this repo.

    If cross-module return taint is dropped, every column consumed one call away
    from the cursor silently becomes write-only.
    """
    model = _collect_synthetic(
        tmp_path,
        {
            "services/writer.py": """
                def save(cursor, blob):
                    cursor.execute("INSERT INTO widgets (widget_id, payload) VALUES (%s, %s)", (1, blob))
            """,
            "services/loader.py": """
                def load_snapshot(cursor):
                    cursor.execute("SELECT * FROM widgets")
                    rows = cursor.fetchall()
                    return {"widgets": [dict(r) for r in rows]}
            """,
            "services/consumer.py": """
                from services.loader import load_snapshot

                def render(cursor):
                    snap = load_snapshot(cursor)
                    return [w["payload"] for w in snap["widgets"]]
            """,
        },
    )
    info = model["columns"]["widgets.payload"]
    assert info["verdict"] == "live", f"cross-module taint lost: {info}"
    assert any(r["file"] == "services/consumer.py" for r in info["readers"])


# ---------------------------------------------------------------------------
# Function reachability
# ---------------------------------------------------------------------------


def test_dependency_injected_functions_are_not_orphans(model):
    """`Depends(get_current_user)` is a reference, not a call.

    A call-only orphan detector reported 199 orphans, nearly all wrong.
    """
    info = model["functions"]["api/auth.py::get_current_user"]
    assert info["verdict"] == "live"


def test_proactive_context_is_wired_to_production(model):
    """Hypothesis #4 from the prototype ("load_proactive_context stub") is stale.

    It is implemented and reachable from the production voice door:
    api/routes/hume.py -> refresh_ambient_if_stale -> load_ambient_context ->
    load_proactive_context. Pinning it here so the refutation cannot quietly rot
    back into the artifact.
    """
    info = model["functions"]["services/agent/proactive_context.py::load_proactive_context"]
    assert info["verdict"] == "live"
    assert model["functions"]["controller/ambient_context.py::refresh_ambient_if_stale"]["verdict"] == "live"
