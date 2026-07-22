"""The anti-rot gate: the committed model must still be true of the code.

This is the piece that makes docs/system-model/ canonical rather than
aspirational. The generator alone does not stop rot — someone has to run it, and
"someone remembers to run it" is exactly the assumption that let the docs rot in
the first place. The gate removes the assumption.

Two properties matter and both are tested here:
  * it PASSES on a checkout where the model was regenerated, and
  * it FAILS when the code moves and the model does not.
The second is the one that actually does the work, and a gate that has never
been observed failing is a gate nobody should trust.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.sysmodel import generate
from services.sysmodel.collect_static import collect
from services.sysmodel.schema_catalog import build_catalog

BACKEND = Path(__file__).resolve().parents[1]
MODEL_DIR = BACKEND.parent / "docs" / "system-model"


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not (MODEL_DIR / "static.json").exists(), reason="model not generated here")
def test_committed_model_is_current():
    """If this fails, regenerate — do not hand-edit the artifact.

        cd backend && python -m services.sysmodel.generate --static-only

    The failure text names every difference, so the diff itself is the report.
    """
    ok, report = generate.check(MODEL_DIR)
    assert ok, report


def test_gate_reports_a_missing_model_rather_than_passing(tmp_path):
    """An absent artifact must FAIL, not silently succeed.

    A gate that treats "nothing to compare" as "nothing wrong" would pass
    forever the moment someone deleted the directory.
    """
    ok, report = generate.check(tmp_path)
    assert not ok
    assert "no committed model" in report


def test_gate_fails_when_a_finding_goes_stale(tmp_path):
    """The load-bearing case, simulated: model claims something the code doesn't.

    Copies the real artifact, plants a finding that is not true of this code,
    and requires the gate to catch it.
    """
    for name in ("static.json", "findings.json"):
        (tmp_path / name).write_text((MODEL_DIR / name).read_text())

    findings = json.loads((tmp_path / "findings.json").read_text())
    findings["derived_static"].append(
        {
            "class": "derived-static",
            "severity": "write-only",
            "title": "a finding that is not true of this codebase",
            "detail": "planted by a test",
            "evidence": [],
            "subject": "nothing",
        }
    )
    (tmp_path / "findings.json").write_text(json.dumps(findings, indent=2))

    ok, report = generate.check(tmp_path)
    assert not ok
    assert "no longer true" in report
    assert "a finding that is not true of this codebase" in report


def test_gate_fails_when_a_column_verdict_drifts(tmp_path):
    """Verdict drift is the subtler rot: same columns, different truth."""
    for name in ("static.json", "findings.json"):
        (tmp_path / name).write_text((MODEL_DIR / name).read_text())

    static = json.loads((tmp_path / "static.json").read_text())
    key = next(k for k, v in static["columns"].items() if v["verdict"] == "live")
    static["columns"][key]["verdict"] = "write_only"
    (tmp_path / "static.json").write_text(json.dumps(static, indent=2))

    ok, report = generate.check(tmp_path)
    assert not ok
    assert key in report
    assert "committed says" in report


def test_gate_needs_no_database_keys_or_network():
    """Why it can be its own fast CI job.

    `check` must never reach the driven collector — that one replays real LLM
    calls against the production database. If this import ever becomes
    unconditional, the gate stops being runnable in CI at all.
    """
    source = (BACKEND / "services" / "sysmodel" / "generate.py").read_text()
    check_body = source[source.index("def check(") : source.index("def main(")]
    assert "collect_driven" not in check_body
    assert "static_only=True" in check_body


# ---------------------------------------------------------------------------
# Fresh-database reachability — the Pinterest bug as a standing check
# ---------------------------------------------------------------------------


def test_fresh_db_catalog_excludes_unregistered_migrations():
    """`registered_only` must model what a DEPLOY builds, not what we happen to have.

    Before PR #420 the difference between these two catalogs was three tables
    production code depended on.
    """
    everything = build_catalog(BACKEND)
    fresh = build_catalog(BACKEND, registered_only=True)
    assert set(fresh) <= set(everything)
    # With 003/004 now registered, the Pinterest schema is in BOTH.
    for table in ("pinterest_connections", "pinterest_board_scans", "style_signals"):
        assert table in fresh, (
            f"{table} is missing from what a fresh database builds — this is the "
            "PR #420 regression, and every Pinterest route would 500 on a clean deploy"
        )


def test_tables_created_inline_by_python_are_not_called_unreachable():
    """schema_migrations is created by the migration runner, not by a migration.

    Without this the check reported it as unreachable — a false positive on the
    one table that is guaranteed to exist, which would have undermined the whole
    finding.
    """
    model = collect(BACKEND)
    assert "schema_migrations" not in model["unreachable_tables"]
    assert "schema_migrations" in model["fresh_db_tables"]


def test_unreachable_tables_are_reported_with_a_call_site():
    """Every entry has to be actionable — a table name alone is not a finding."""
    model = collect(BACKEND)
    for table, ref in model["unreachable_tables"].items():
        assert ref["file"] and ref["line"], f"{table} reported with no location"
        assert ref["layer"] == "prod", "only the deploy path matters for this check"


def test_artifact_states_the_driven_arc_s_age_on_its_face():
    """The driven half has no CI guard and cannot have one.

    Gating on it would mean diffing live LLM output between runs, which is flaky
    by construction. So the static half stays current automatically while the
    captured arc can quietly become months old with nothing complaining. The page
    ages it AT VIEW TIME and escalates the colour past a week and past a fortnight
    — visible without running anything, which is the only way a reader finds out.
    """
    page = (MODEL_DIR / "index.html").read_text()
    assert "drivenage" in page, "the artifact must carry a driven-age banner"
    assert "Driven arc captured" in page
    assert "history rather than evidence" in page, "a stale arc must say so in words"
    assert "No driven arc in this build" in page, (
        "a static-only build must say the driven half is ABSENT, not imply it was empty"
    )


# ---------------------------------------------------------------------------
# The driven arc must survive a static-only regeneration
# ---------------------------------------------------------------------------


def test_static_only_preserves_a_committed_driven_arc(tmp_path):
    """`--static-only` used to DELETE the driven half. It was a landmine.

    Every kickoff prompt tells people to run that command after a code change.
    It substituted an empty driven payload, so following the documented procedure
    silently took the artifact from 3 driven findings to 0 — and `--check` could
    not catch it, by construction, because it deliberately compares only the
    static half. The one guard we had was blind to it and it shipped green
    (eura-board #105).
    """
    for name in ("static.json", "findings.json", "driven.json", "index.html"):
        src = MODEL_DIR / name
        if src.exists():
            (tmp_path / name).write_text(src.read_text())

    before = json.loads((tmp_path / "findings.json").read_text())["derived_driven"]
    assert before, "fixture needs a committed driven arc to be meaningful"

    generate.generate(static_only=True, out_dir=tmp_path)

    after = json.loads((tmp_path / "findings.json").read_text())["derived_driven"]
    assert after == before, "a static-only regeneration must not touch the driven half"


def test_dropping_the_driven_arc_has_to_be_asked_for(tmp_path):
    """Discarding a capture is legitimate — it just must never be the default."""
    for name in ("static.json", "findings.json", "driven.json", "index.html"):
        src = MODEL_DIR / name
        if src.exists():
            (tmp_path / name).write_text(src.read_text())

    generate.generate(static_only=True, out_dir=tmp_path, drop_driven=True)
    after = json.loads((tmp_path / "findings.json").read_text())["derived_driven"]
    assert after == [], "--drop-driven should do what it says"


def test_driven_capture_is_recoverable_from_an_artifact_with_no_sidecar(tmp_path):
    """Artifacts generated before driven.json existed must still round-trip.

    Otherwise the fix only works for artifacts created after the fix, which is
    the wrong half of the problem.
    """
    (tmp_path / "index.html").write_text((MODEL_DIR / "index.html").read_text())
    recovered = generate.committed_driven(tmp_path)
    assert recovered and recovered.get("turn_count"), "should have parsed the embedded model"


def test_write_only_findings_point_at_possible_function_argument_reads():
    """The caveat alone was not enough — it needed to name a place to look.

    `items_worn` was reported write-only while genuinely rendering in the
    coaching prompt, because the read arrives through a dict passed as a function
    argument and argument taint is not tracked. "Candidate, not proof" told the
    reader to be careful without telling them where; the finding now carries the
    sites where that name is read as a dict key.
    """
    findings_data = json.loads((MODEL_DIR / "findings.json").read_text())
    hinted = [
        f for f in findings_data["derived_static"] if f["severity"] == "write-only" and f.get("possible_arg_reads")
    ]
    assert hinted, "no write-only finding carries an argument-read lead"
    for f in hinted:
        assert "check there FIRST" in f["detail"]
        assert any(e.startswith("possible arg-read:") for e in f["evidence"])
