"""The system-model lookup surface.

These test `sysmodel_mcp.lookups` rather than the MCP server, because the server
is a thin `@mcp.tool()` wrapper and the answers are the part that has to be
right. The wiring is covered by `test_every_tool_is_exposed`.

The bar for this surface is higher than for a normal helper. Its whole purpose is
that someone can act on an answer WITHOUT re-deriving it — CD asking about
mart_events should not have to become a board round-trip and six tool calls. An
answer that is subtly wrong here is worse than no tool, because it will be
believed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sysmodel_mcp import lookups

MODEL_DIR = Path(__file__).resolve().parents[2] / "docs" / "system-model"
pytestmark = pytest.mark.skipif(not (MODEL_DIR / "static.json").exists(), reason="model not generated in this checkout")


# ---------------------------------------------------------------------------
# Columns
# ---------------------------------------------------------------------------


def test_answers_the_question_that_cost_a_board_round_trip():
    """Board #89 item 1: is mart_events read anywhere? One call, not six."""
    out = lookups.check_column("mart_events.event_type")
    assert out["found"]
    assert out["verdict"] == "write_only"
    assert out["read_by"] == ["nothing in production"]
    assert "api" in out["written_by"]


def test_write_only_answers_carry_the_candidate_caveat():
    """Board #88/#89. The caveat must ride on the ANSWER, not live in a doc.

    Someone about to delete a column is looking at this response, not at the
    README.
    """
    out = lookups.check_column("mart_events.event_type")
    assert "CANDIDATE" in out["caveat"]
    assert "function argument" in out["caveat"]


def test_select_star_reachability_is_spelled_out_not_left_as_a_field():
    """`taste_signals` is the case the whole model exists to express.

    Written by memory; now read by Mart AND the identity-review reader (taste
    identity evolution v1, board #119 — closing board #106's asserted gap); and
    pulled into the coaching prompt's snapshot by a SELECT * that never keys it.
    "Reachable is not read" still has to be said in words FOR THE LIVE COACHING
    PATH, or the field name gets misread as a turn-time read — even though the
    memory layer does now consume it post-session.
    """
    out = lookups.check_column("distilled_sessions.taste_signals")
    assert out["written_by"] == ["memory"]
    assert set(out["read_by"]) == {"mart", "memory"}
    assert "coaching" not in out["read_by"]
    assert "Reachable is not read" in out["careful"]


def test_ambiguous_bare_column_name_asks_rather_than_guesses():
    """Three tables have a `confidence` column. Picking one would be a lie."""
    out = lookups.check_column("confidence")
    assert not out["found"]
    assert len(out["ambiguous"]) > 1
    assert "qualify it as table.column" in out["note"]


def test_unqualified_unique_column_still_resolves():
    out = lookups.check_column("taste_signals")
    assert out["found"]
    assert out["column"] == "distilled_sessions.taste_signals"


def test_unknown_column_offers_near_matches_rather_than_an_empty_answer():
    out = lookups.check_column("taste_signal")
    assert not out["found"]
    assert any("taste_signals" in c for c in out["did_you_mean"])


def test_every_answer_states_how_old_the_model_is():
    """A lookup silently returning three-week-old facts is a stale document."""
    for out in (
        lookups.check_column("distilled_sessions.taste_signals"),
        lookups.check_table("distilled_sessions"),
        lookups.check_function("get_current_user"),
        lookups.findings("write-only", limit=1),
    ):
        assert out["model_age"]


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------


def test_table_reports_whether_a_clean_deploy_builds_it():
    out = lookups.check_table("pinterest_connections")
    assert out["found"]
    assert out["built_by_a_clean_deploy"] is True, (
        "PR #420 registered 003; if this is False, a fresh database has no Pinterest schema"
    )


def test_a_table_nothing_creates_explains_itself_instead_of_saying_not_found(tmp_path, monkeypatch):
    """The most important lookup must not answer like a typo.

    A table production code queries and no schema defines is not a spelling
    mistake — it is the Pinterest failure mode, and the answer has to say so.

    HERMETIC ON PURPOSE. This used to assert against the real `pinterest_boards`,
    which worked right up until the dead code querying it was deleted (because
    this tool reported it), at which point the test lost its fixture. A test for
    "how do we explain an unreachable table" must not depend on the codebase
    currently HAVING one — the healthy state is zero.
    """
    (tmp_path / "static.json").write_text(
        json.dumps(
            {
                "counts": {"tables": 1, "columns": 1, "files_parsed": 1},
                "schema": {"widgets": {"columns": ["id"], "defined_in": "schema.sql"}},
                "columns": {},
                "fresh_db_tables": ["widgets"],
                "unreachable_tables": {"ghost_table": {"file": "services/somewhere.py", "line": 42, "layer": "prod"}},
            }
        )
    )
    monkeypatch.setattr(lookups, "MODEL_DIR", tmp_path)

    out = lookups.check_table("ghost_table")
    assert out["verdict"] == "unreachable"
    assert "services/somewhere.py:42" == out["queried_by_production"]
    assert "relation does not exist" in out["means"]

    # A genuine typo still gets typo treatment, not the scary explanation.
    assert lookups.check_table("widget")["did_you_mean"] == ["widgets"]


def test_unknown_table_offers_near_matches():
    out = lookups.check_table("distilled_session")
    assert not out["found"]
    assert "distilled_sessions" in out["did_you_mean"]


# ---------------------------------------------------------------------------
# Functions
# ---------------------------------------------------------------------------


def test_dependency_injected_function_reads_as_live_not_orphan():
    """`Depends(get_current_user)` is a reference, not a call."""
    out = lookups.check_function("get_current_user")
    assert out["found"]
    assert out["definitions"][0]["verdict"] == "live"


def test_orphans_are_reported_and_say_what_orphan_means():
    """Orphan detection reaches the lookup surface, and explains itself.

    This deliberately names NO specific function. The previous version asserted
    `sync_user_pinterest` was an orphan — and then that function was deleted
    precisely BECAUSE the tool said so, which broke the test. A test that pins
    dead production code becomes an obstacle to removing it. The mechanism it
    was really checking (a docstring mention is not a call site) is pinned
    hermetically in test_sysmodel_static.py's synthetic-repo wiring tests.
    """
    rows = json.loads((MODEL_DIR / "functions.json").read_text())
    orphan_key = next((k for k, v in rows.items() if k != "_format" and v.startswith("orphan|prod|")), None)
    assert orphan_key, "no production orphans at all — suspicious; the detector may be broken"

    out = lookups.check_function(orphan_key.rsplit("::", 1)[-1])
    assert out["found"]
    verdicts = {d["verdict"] for d in out["definitions"]}
    assert "orphan" in verdicts
    orphan = next(d for d in out["definitions"] if d["verdict"] == "orphan")
    assert "not imported" in orphan["means"], "the answer must say what orphan rules out"


def test_unknown_function_offers_near_matches():
    out = lookups.check_function("load_proactive")
    assert not out["found"]
    assert any("load_proactive_context" in c for c in out["did_you_mean"])


# ---------------------------------------------------------------------------
# Findings and status
# ---------------------------------------------------------------------------


def test_findings_can_be_filtered_by_class_and_by_severity():
    by_class = lookups.findings("asserted")
    assert by_class["count"] >= 1
    assert all(f["class"] == "asserted" for f in by_class["findings"])

    by_severity = lookups.findings("write-only")
    assert by_severity["count"] >= 1
    assert all(f["severity"] == "write-only" for f in by_severity["findings"])


def test_findings_always_explains_what_each_class_licenses():
    """Board #81: the class IS the finding's warranty.

    Someone reading a derived-driven result must be told that its ABSENCE proves
    nothing, or they will read one run as a survey.
    """
    out = lookups.findings("all", limit=1)
    assert "ABSENCE" in out["classes"]["derived-driven"]
    assert "human judgement" in out["classes"]["asserted"]


def test_model_status_matches_the_ci_gate():
    out = lookups.model_status()
    assert out["current"] is True, out["report"]
    assert out["counts"]["tables"] > 0


def test_missing_model_is_reported_not_silently_empty(tmp_path, monkeypatch):
    """An absent artifact must never look like "nothing to report"."""
    monkeypatch.setattr(lookups, "MODEL_DIR", tmp_path)
    with pytest.raises(lookups.ModelMissing):
        lookups.check_column("users.taste_identity")


# ---------------------------------------------------------------------------
# Wiring
# ---------------------------------------------------------------------------


def test_every_tool_is_exposed_and_guarded():
    """A missing model must be an ANSWER at the MCP boundary, never a crash."""
    from sysmodel_mcp import server

    for name in (
        "check_column",
        "check_table",
        "check_function",
        "findings",
        "model_status",
        "regenerate",
        "open_model",
        "model_guide",
    ):
        assert hasattr(server, name), f"{name} is not exposed as a tool"

    def _boom():
        raise lookups.ModelMissing("nope")

    assert server._guarded(_boom)["error"] == "nope"


def test_regenerate_defaults_to_the_cheap_path():
    """driven=True costs LLM calls and writes to the production database.

    It must never be what a casual call does.
    """
    import inspect

    from sysmodel_mcp import server

    fn = getattr(server.regenerate, "fn", server.regenerate)
    assert inspect.signature(fn).parameters["driven"].default is False


def test_functions_sidecar_declares_its_row_format():
    """The compact encoding is only safe if the file says what it is."""
    rows = json.loads((MODEL_DIR / "functions.json").read_text())
    assert rows["_format"] == "file::name -> verdict|layer|subsystem|line"
