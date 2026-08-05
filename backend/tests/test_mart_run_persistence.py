"""R4 Pass A, Problem 6 — run-document persistence (6a), the state-reset seam (6a-bis),
the run label (6b), and the digest read (6c).

The mechanism was never the problem. Three sequential drops in ONE process already accumulated into
one document. Its LIFETIME was the problem: 96 feed_report_run_*.html on disk, exactly two holding
more than one week, because `_MART_RUNS` is a module-level dict.

The dangerous half of the fix is the seam. Mart sessions are in-process and nothing hydrates them
from disk, so a run that survives a restart survives WITHOUT its ledger. A resumed document that
does not say so reads as one continuous arc and is two arcs stitched at a state reset — worse than
the eleven files, because the founder would judge steering across a break that is not on the page.

Offline — no network, no LLM.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from mart_mcp import server


@pytest.fixture
def run_dir(tmp_path, monkeypatch):
    """Redirect BOTH the report writes and the manifests, which is one monkeypatch because
    `_run_state_dir()` derives from `_BACKEND` per call rather than at import."""
    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    return tmp_path


def _week(n, *, change_rate=None):
    return {
        "who": {"name": "Richard"},
        "profile": {"taste_identity": "workwear"},
        "items": [{"title": f"Week {n} Jacket", "brand": "Filson", "price": "$250", "source": "Filson"}],
        "week": n,
        "change_rate": change_rate,
    }


# --- 6a: the manifest ---------------------------------------------------------------------------


def test_manifest_round_trips(run_dir):
    key = "inline:abc123:eura_mart_looks"
    run = {"run_id": "RUN1", "session_key": key, "boot_id": "boot-a", "weeks": [_week(1)], "seams": []}
    server._save_run(key, run)
    assert server._load_run(key)["run_id"] == "RUN1"
    assert len(server._load_run(key)["weeks"]) == 1


def test_missing_manifest_is_not_an_error(run_dir):
    assert server._load_run("inline:nothing:here") is None


def test_corrupt_manifest_starts_a_fresh_run_rather_than_crashing_a_drop(run_dir):
    key = "inline:corrupt:x"
    server._save_run(key, {"run_id": "RUN1", "weeks": [], "seams": []})
    server._manifest_path(key).write_text("{not json", encoding="utf-8")
    assert server._load_run(key) is None


def test_reset_drops_the_manifest(run_dir):
    """Otherwise 6a resurrects the very run the reset was asked to end."""
    key = "dev:cold:eura_mart_looks"
    server._save_run(key, {"run_id": "RUN1", "weeks": [_week(1)], "seams": []})
    server._drop_run_manifest(key)
    assert server._load_run(key) is None


def test_the_manifest_is_keyed_by_the_session_key_not_the_persona(run_dir):
    """Keying on persona+set_id was the rejected design: editing one rejection mid-arc would merge
    two different users' ledgers into a single document that reads as continuous evolution."""
    a = server._manifest_path("inline:profilehash_a:eura_mart_looks")
    b = server._manifest_path("inline:profilehash_b:eura_mart_looks")
    assert a != b


# --- 6a-bis: the seam ---------------------------------------------------------------------------


def test_seam_records_the_ledger_on_both_sides():
    run = {"weeks": [_week(1), _week(2)], "last_state": {"toward": {"workwear": 2}, "away": {}}}
    seam = server._seam_for_restart(run, {"toward": {}, "away": {}})
    assert seam["after_week"] == 2  # lands at the top of week 3
    assert seam["kind"] == "process_restart"
    assert seam["before_state"] == {"toward": {"workwear": 2}, "away": {}}
    assert seam["after_state"] == {"toward": {}, "away": {}}


def test_seam_banner_names_the_reset_and_both_ledgers():
    seam = {
        "after_week": 1,
        "kind": "process_restart",
        "before_state": {"toward": {"a": 1, "b": 2}, "away": {"c": 1}},
        "after_state": {},
    }
    html = server._seam_banner_html(seam)
    assert "STATE RESET" in html
    assert "toward 2" in html and "away 1" in html  # the before side had steering
    assert "no ledger recorded" in html  # the after side woke up cold
    assert "not one continuous arc" in html


def test_the_document_draws_the_break_between_the_right_weeks(run_dir):
    weeks = [_week(1), _week(2), _week(3)]
    seams = [{"after_week": 2, "kind": "process_restart", "before_state": {"toward": {"x": 1}}, "after_state": {}}]
    path = Path(server.write_run_report(weeks, "richard", run_id="RUN1", seams=seams))
    html = path.read_text(encoding="utf-8")
    assert html.count("STATE RESET") == 1
    # the banner must sit inside week 3's block, not week 2's
    w2, w3 = html.index("Week 2 Jacket"), html.index("Week 3 Jacket")
    assert w2 < html.index("STATE RESET") < w3


def test_a_run_with_no_seam_renders_no_banner(run_dir):
    path = Path(server.write_run_report([_week(1), _week(2)], "richard", run_id="RUN1"))
    assert "STATE RESET" not in path.read_text(encoding="utf-8")


# --- 6b: the label ------------------------------------------------------------------------------


def test_run_label_names_a_non_roster_persona(run_dir):
    """`who` is {"source": "inline"} on the profile path, so Richard's whole arc was called
    `inline` — indistinguishable from every other inline run on disk."""
    path = Path(server.write_run_report([_week(1)], "richard", run_id="RUN1"))
    assert path.name == "feed_report_run_richard_RUN1.html"


def test_label_is_slugged_not_trusted(run_dir):
    path = Path(server.write_run_report([_week(1)], "../../etc/passwd", run_id="RUN1"))
    assert path.parent.name == "evals"
    assert "/" not in path.name.removeprefix("feed_report_run_")


# --- 6c: the digest read ------------------------------------------------------------------------


def test_stripping_images_leaves_the_structure_and_cuts_the_payload():
    html = (
        "<div class='card'><img src='data:image/jpeg;base64,"
        + ("A" * 4000)
        + "'><div class='title'>Filson Cruiser</div></div>"
    )
    out = server._strip_report_images(html)
    assert "Filson Cruiser" in out  # the reviewable content survives
    assert "base64" not in out  # the payload does not
    assert len(out) < len(html) / 10


def test_strip_is_idempotent():
    once = server._strip_report_images("<img src='data:image/png;base64,AAAA'>")
    assert server._strip_report_images(once) == once


def test_a_title_that_is_entirely_spec_falls_back_to_the_raw_title():
    """Peeling everything would render a card with no title and an empty link — strictly worse
    than the noisy title the normalizer exists to tidy."""
    from mart_mcp.server import _display_title

    for raw in ("- XXXL", "| END Clothing", ", Size L"):
        assert _display_title(raw) == raw
