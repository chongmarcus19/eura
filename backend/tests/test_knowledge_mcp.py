"""Smoke tests for the knowledge-rule intake MCP glue (board #103.4). No network —
covers tool registration + the offline presenters/no-LLM tools. The pipeline itself
is covered by test_knowledge_intake / test_knowledge_merge / test_knowledge_rules_pr.

Run:  cd backend && pytest tests/test_knowledge_mcp.py -q
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from knowledge_mcp import server as s

_EXPECTED_TOOLS = {
    "propose_rules",
    "vet_rules",
    "rule_generation_prompt",
    "merge_staging",
    "list_rules",
    "open_knowledge_pr",
    "knowledge_intake_guide",
}


def test_all_tools_registered():
    names = {t.name for t in asyncio.run(s.mcp.list_tools())}
    assert names >= _EXPECTED_TOOLS


def test_summarize_groups_add_and_skipped():
    report = {
        "focus": "test",
        "summary": {"total": 2, "new": 1, "dup": 0, "invalid": 1},
        "rows": [
            {
                "status": "NEW",
                "rule": "good_rule",
                "candidate": {"gender": "men", "mart_rule": {"fit_default": "relaxed"}},
                "judgment": {"recommendation": "add", "eura_take": "solid take"},
            },
            {"status": "INVALID", "rule": "bad_rule", "errors": ["missing `mart_rule` block"]},
        ],
    }
    out = s._summarize(report)
    assert "## Add — 1" in out
    assert "good_rule" in out and "solid take" in out
    assert "## Skipped — 1" in out and "bad_rule" in out


def test_summarize_flags_contradiction():
    report = {
        "summary": {"total": 1, "new": 1, "dup": 0, "invalid": 0},
        "rows": [
            {
                "status": "NEW",
                "rule": "clash",
                "candidate": {"gender": "men", "mart_rule": {"fit_default": "relaxed"}},
                "judgment": {"recommendation": "reject", "contradicts": ["denim men: relaxed vs straight"]},
            }
        ],
    }
    out = s._summarize(report)
    assert "contradicts" in out and "## Watch / reject" in out


def test_no_llm_tools_callable():
    assert isinstance(s.rule_generation_prompt("mens outerwear", 2), str)
    assert s.knowledge_intake_guide().startswith("# Knowledge-rule intake")
    assert isinstance(s.list_rules(), list)
