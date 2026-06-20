"""Offline tests for the knowledge-rule intake pipeline (board #103.4, step B).

Proves the structural vet (NEW/DUP/INVALID), the deterministic contradiction check,
judgment wiring, and staging — all with a faked completer. No network, no LLM.

Run:  cd backend && pytest tests/test_knowledge_intake.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion import knowledge_intake as ki

# A women's denim rule — no women's rule exists in the live corpus, so it's a clean
# NEW with no contradiction (women's denim keeps the full fit range in 2026).
_GOOD = {
    "type": "directive",
    "domain": "fit",
    "rule": "womens_denim_full_fit_range_2026",
    "gender": "women",
    "guidance": "For women in 2026, denim spans skinny through wide — match the rest of the fit, don't default narrow.",
    "insight": "Unlike menswear, women's denim has no single dated cut; the range is all current.",
    "eura_voice": "Women's jeans are wide open right now — skinny to baggy all read fine, pick to the outfit.",
    "surfaces_when": ["womens jeans", "denim fit"],
    "confidence": "medium",
    "mart_rule": {
        "applies_to": {"categories": ["denim"], "gender_scope": "women"},
        "fit_default": "straight",
        "query_hint": "",
        "exclude_terms": ["maternity"],
    },
}


def _run(coro):
    return asyncio.run(coro)


def test_good_rule_is_new():
    rep = ki.review_rule_batch([_GOOD])
    assert rep["summary"]["new"] == 1
    assert rep["rows"][0]["status"] == "NEW" and not rep["rows"][0]["errors"]


def test_missing_guidance_is_invalid():
    bad = {**_GOOD, "guidance": ""}
    row = ki.review_rule_candidate(bad, existing_ids=set())
    assert row["status"] == "INVALID"
    assert any("guidance" in e for e in row["errors"])


def test_non_canonical_category_is_invalid():
    bad = {
        **_GOOD,
        "mart_rule": {**_GOOD["mart_rule"], "applies_to": {"categories": ["pantaloons"], "gender_scope": "men"}},
    }
    row = ki.review_rule_candidate(bad, existing_ids=set())
    assert row["status"] == "INVALID"
    assert any("non-canonical" in e for e in row["errors"])


def test_bad_cut_is_invalid():
    bad = {**_GOOD, "mart_rule": {**_GOOD["mart_rule"], "fit_default": "baggy"}}
    row = ki.review_rule_candidate(bad, existing_ids=set())
    assert row["status"] == "INVALID"
    assert any("cut vocab" in e for e in row["errors"])


def test_missing_mart_rule_is_invalid():
    bad = {k: v for k, v in _GOOD.items() if k != "mart_rule"}
    row = ki.review_rule_candidate(bad, existing_ids=set())
    assert row["status"] == "INVALID"


def test_dup_rule_id_is_dup():
    row = ki.review_rule_candidate(_GOOD, existing_ids={"womens_denim_full_fit_range_2026"})
    assert row["status"] == "DUP"


def test_contradiction_against_live_corpus_forces_reject():
    # Live corpus says men's denim -> straight. A men's-denim -> relaxed proposal must
    # be caught deterministically and rejected, regardless of what the LLM judge says.
    clash = {
        **_GOOD,
        "rule": "mens_denim_should_be_relaxed",
        "mart_rule": {
            "applies_to": {"categories": ["denim"], "gender_scope": "men"},
            "fit_default": "relaxed",
            "query_hint": "relaxed fit",
            "exclude_terms": ["skinny"],
        },
    }
    hits = ki.find_contradictions(clash)
    assert hits, "should detect the men's-denim fit_default clash"

    async def fake(_prompt):
        return json.dumps({"sound": True, "worth_adding": True, "recommendation": "add", "eura_take": "x"})

    j = _run(ki.judge_rule(clash, completer=fake))
    assert j["recommendation"] == "reject" and j.get("contradicts")


def test_no_contradiction_for_matching_default():
    # men's denim -> straight AGREES with the live rule; no contradiction.
    same = {
        **_GOOD,
        "rule": "mens_denim_restate_straight",
        "mart_rule": {
            "applies_to": {"categories": ["denim"], "gender_scope": "men"},
            "fit_default": "straight",
            "query_hint": "straight fit",
            "exclude_terms": ["skinny"],
        },
    }
    assert ki.find_contradictions(same) == []


def test_propose_and_vet_with_faked_completer():
    async def fake_gen(prompt):
        if "Judge it honestly" in prompt:
            return json.dumps({"sound": True, "worth_adding": True, "recommendation": "add", "eura_take": "solid"})
        return json.dumps([_GOOD])

    rep = _run(ki.propose_and_vet("men's trousers", count=1, completer=fake_gen))
    assert rep["summary"]["new"] == 1
    assert rep["rows"][0]["judgment"]["recommendation"] == "add"


def test_stage_rules_writes_add_recommendations(tmp_path):
    staging = tmp_path / "staging.jsonl"
    report = {"rows": [{"status": "NEW", "candidate": _GOOD, "judgment": {"recommendation": "add", "eura_take": "t"}}]}
    staged = ki.stage_rules(report, staging_path=staging)
    assert staged == ["womens_denim_full_fit_range_2026"]
    rec = json.loads(staging.read_text(encoding="utf-8").strip())
    assert rec["guidance"] and rec["mart_rule"]  # dual-purpose preserved
    assert rec["_review"]["status"] == "staged" and rec["_review"]["eura_take"] == "t"


def test_stage_rules_skips_non_add_when_add_only(tmp_path):
    staging = tmp_path / "staging.jsonl"
    report = {"rows": [{"status": "NEW", "candidate": _GOOD, "judgment": {"recommendation": "watch"}}]}
    assert ki.stage_rules(report, staging_path=staging) == []
    assert not staging.exists()
