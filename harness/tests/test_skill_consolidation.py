"""The EC2 runner and the claude.ai skill must read ONE roster.

PR #571 ported the audit skill to EC2 by copying it. The shared skill then grew
to six personas with gender routing while the copy stayed at three men, and
every EC2 batch after that silently ran the stale roster — which is what put two
womenswear photos in front of male personas in the 2026-08-16 audit.

These tests pin the consolidation: harness/pipeline_audit/ keeps only EC2 glue,
and everything a run's *content* depends on is loaded from
skills/eura-pipeline-audit/.

Not run by CI — CI's pytest job is `working-directory: backend`. From the repo
root:  python -m pytest harness/tests/ -v
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from harness.pipeline_audit import personas as P  # noqa: E402,I001
from harness.pipeline_audit import scenarios as S  # noqa: E402,I001

SHARED = REPO / "skills" / "eura-pipeline-audit"
PORTED = REPO / "harness" / "pipeline_audit"


# --- no second copy ------------------------------------------------------

@pytest.mark.parametrize("name", [
    "select_photos.py", "build_report.py", "README.md",
    "references/personas.md", "references/scenarios.md",
    "references/state-schema.md", "references/SKILL.md",
])
def test_ported_copy_is_gone(name):
    """A local copy is the whole bug. It must not come back."""
    assert not (PORTED / name).exists(), (
        f"{name} reappeared under harness/pipeline_audit/. That file belongs to "
        "skills/eura-pipeline-audit/ — a second copy is how the EC2 runner drifted."
    )


def test_ec2_only_glue_stayed():
    """The runner still needs its own orchestration, MCP wrappers and state I/O."""
    for name in ("run.py", "mcp_pipeline.py", "drive_state.py",
                 "personas.py", "scenarios.py", "__init__.py"):
        assert (PORTED / name).is_file(), f"{name} should have stayed"


def test_personas_are_read_from_the_shared_skill():
    assert P.SHARED_SKILL == SHARED
    assert (SHARED / "references" / "personas.md").is_file()


# --- the roster the runner actually sees ---------------------------------

def test_six_personas_three_of_each_gender():
    rt = P.tests_roundtrip()
    assert rt["ok"], rt["problems"]
    assert rt["count"] == 6
    assert len(rt["by_gender"]["male"]) == 3
    assert len(rt["by_gender"]["female"]) == 3


def test_the_women_are_present():
    """The specific regression: EC2 could not see a female persona at all."""
    for uid in ("test_audit_elena", "test_audit_priya", "test_audit_sam"):
        assert uid in P.PERSONAS
        assert P.gender_of(uid) == "female"


def test_seed_blocks_survive_the_parse():
    """Parsed seed data must be complete, or set_profile seeds a broken persona."""
    for uid in P.PERSONAS:
        kw = P.seed_kwargs(uid)
        assert set(kw) == {"user_id", "taste_identity", "known_facts", "colors", "owns"}
        assert kw["taste_identity"]["confidence"] is not None
        assert kw["owns"], f"{uid} owns nothing"


def test_roster_metadata_never_reaches_set_profile():
    """gender/name are selector metadata; the MCP rejects unknown kwargs."""
    kw = P.seed_kwargs("test_audit_elena")
    assert "gender" not in kw
    assert "name" not in kw


# --- rotation ------------------------------------------------------------

def test_one_run_is_one_gender():
    for gender, table in P.ROTATIONS.items():
        for pair in table:
            for uid in pair:
                assert P.gender_of(uid) == gender, (
                    f"rotation[{gender}] contains {uid}, a {P.gender_of(uid)} persona"
                )


def test_pair_for_index_is_gender_scoped():
    assert P.pair_for_index(0, "male") == ("test_audit_jordan", "test_audit_miles")
    assert P.pair_for_index(0, "female") == ("test_audit_elena", "test_audit_priya")


def test_pair_for_index_wraps():
    table = P.ROTATIONS["female"]
    assert P.pair_for_index(len(table), "female") == P.pair_for_index(0, "female")


def test_unknown_gender_is_rejected_not_defaulted():
    with pytest.raises(P.PersonaError, match="unknown gender"):
        P.pair_for_index(0, "nonbinary_typo")


# --- scenarios -----------------------------------------------------------

def test_scenario_bank_comes_from_the_shared_selector():
    rt = S.tests_roundtrip()
    assert rt["ok"], rt
    assert len(S.ALL_SCENARIOS) == 20
    assert "P1" in S.ALL_SCENARIOS


def test_scenario_reference_points_at_the_shared_skill():
    assert S._REFERENCE.is_file()
    assert SHARED in S._REFERENCE.parents


# --- the womens_ prefix trap --------------------------------------------

def test_womens_prefixes_are_classified_not_uncategorized():
    """Without these, every womenswear photo collapses into one bucket and the
    stratified round-robin under-samples it while appearing to work."""
    sys.path.insert(0, str(SHARED / "scripts"))
    import select_photos as sp

    for name in ("womens_formal_x.jpg", "womens_casual_x.jpg",
                 "womens_smart_x.jpg", "womens_fit_issue_x.jpg"):
        assert sp.categorize(name) != "uncategorized", f"{name} did not classify"
    assert sp.gender_of("womens_formal_x.jpg") == "female"
    assert sp.gender_of("mens_casual_x.jpg") == "male"


# --- persona summary block (#752 enhancement 2) --------------------------
#
# A report is read days later, often by whoever did not run it. Without this,
# `test_audit_elena` in a column header tells that reader nothing about what
# Elena likes, so every taste judgement below has to be taken on faith.

def _br():
    sys.path.insert(0, str(SHARED / "scripts"))
    import build_report

    return build_report


def test_persona_cards_reads_the_shared_roster():
    br = _br()
    cards = br.persona_cards({"test_audit_elena", "test_audit_priya"})
    assert set(cards) == {"test_audit_elena", "test_audit_priya"}
    e = cards["test_audit_elena"]
    assert e["name"] == "Elena"
    assert e["gender"] == "female"
    assert "minimalist" in e["taste"]
    assert "architect" in e["build"]
    assert "ivory" in e["palette"]
    assert e["anchor"]


def test_persona_cards_returns_only_what_was_asked_for():
    br = _br()
    assert set(br.persona_cards({"test_audit_jordan"})) == {"test_audit_jordan"}


def test_low_confidence_persona_is_marked_thin():
    """Sam is deliberately thin — a degraded taste read on her is the expected
    result, not a finding, and the report has to say so where it is read."""
    br = _br()
    sam = br.persona_cards({"test_audit_sam"})["test_audit_sam"]
    assert sam["confidence"] < 0.5


def test_persona_with_no_colour_analysis_says_so():
    """Rendering an empty list beside a bare '(unknown)' reads as a bug."""
    br = _br()
    sam = br.persona_cards({"test_audit_sam"})["test_audit_sam"]
    assert sam["palette"] == "no colour analysis yet"


def test_missing_roster_degrades_instead_of_failing_the_build(monkeypatch, tmp_path):
    """A report that cannot find the roster must still render."""
    br = _br()
    monkeypatch.setattr(br, "HERE", tmp_path / "scripts")
    assert br.persona_cards({"test_audit_elena"}) == {}


def test_report_renders_the_block_in_run_order():
    br = _br()
    run = {
        "date": "2026-08-17", "gender": "female",
        "personas": ["test_audit_priya", "test_audit_elena"],
        "photos": [],
    }
    html = br.render(run, {})
    assert "class='who'" in html
    assert html.index("Priya") < html.index("Elena"), "must match the column order below"
    assert "architect" in html and "no colour analysis yet" not in html


# --- the vLLM gate belongs to scenarios, not audits ----------------------
#
# The audit drives the six inspect_* stages, which call OpenAI and Anthropic.
# The local Qwen plays the USER in a scenario run — the audit never speaks to it.
# Gating the audit on vLLM meant a slow or dead model blocked runs that did not
# need it, after a 5-minute wait to discover that.

def test_the_audit_does_not_depend_on_vllm():
    """If this ever fails, the gate below may be justified — check first."""
    import re

    hits = []
    for f in (PORTED).glob("*.py"):
        if re.search(r"vllm|qwen|:8001", f.read_text(encoding="utf-8"), re.I):
            hits.append(f.name)
    assert not hits, f"pipeline_audit now references vLLM ({hits}) — revisit the gate"


def test_the_vllm_gate_sits_on_every_tool_whose_user_is_qwen():
    src = (REPO / "harness" / "remote_mcp" / "server.py").read_text(encoding="utf-8")

    def _body(fn):
        start = src.index(f"def {fn}(")
        nxt = src.find("\n@mcp.tool()", start)
        return src[start:nxt if nxt != -1 else len(src)]

    assert "await_vllm" in _body("run_scenario"), "the scenario's user IS Qwen"
    assert "await_vllm" in _body("run_onboarding"), "onboarding's user is Qwen too — seven calls per run"
    assert "await_vllm" not in _body("run_pipeline_audit"), (
        "the audit never calls Qwen — gating it there blocks runs on an unused service"
    )


def test_a_tool_that_waits_for_vllm_also_refuses_to_start_without_it():
    """Waiting and then launching anyway is the same failure the gate exists to
    prevent, just five minutes later: a detached run that fails for its whole
    duration and still writes an artifact someone will read as a result."""
    src = (REPO / "harness" / "remote_mcp" / "server.py").read_text(encoding="utf-8")

    def _body(fn):
        start = src.index(f"def {fn}(")
        nxt = src.find("\n@mcp.tool()", start)
        return src[start : nxt if nxt != -1 else len(src)]

    for tool in ("run_scenario", "run_onboarding"):
        body = _body(tool)
        assert "vllm_serving" in body, f"{tool} waits for vLLM but never checks the answer"
