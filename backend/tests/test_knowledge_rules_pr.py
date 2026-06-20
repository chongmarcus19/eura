"""Unit tests for the knowledge-rule PR step — the mirror of test_brand_graph_pr.

Fully offline: git + gh are faked via an injected `runner` that records the command
sequence and returns canned output. No real git/GitHub calls; the worktree dir is a
real tempdir but every git command against it is faked.

Run:  cd backend && pytest tests/test_knowledge_rules_pr.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.knowledge_rules_pr import _ENTRIES_REL, open_knowledge_pr


def _fake_runner(*, open_pr_branch=None, status="M backend/.../entries.jsonl", pr_url="https://gh/pull/9"):
    calls: list[list[str]] = []

    def run(cmd, *, cwd=None):
        calls.append(cmd)
        if cmd[:3] == ["gh", "pr", "list"]:
            return json.dumps([{"number": 9, "headRefName": open_pr_branch}] if open_pr_branch else [])
        if cmd[:2] == ["git", "status"]:
            return status
        if cmd[:3] == ["gh", "pr", "create"]:
            return pr_url + "\n"
        return ""

    run.calls = calls
    return run


def _seed_entries(tmp_path):
    (tmp_path / _ENTRIES_REL).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / _ENTRIES_REL).write_text('{"rule": "x", "type": "directive"}\n', encoding="utf-8")


def test_creates_new_pr_when_none_open(tmp_path):
    _seed_entries(tmp_path)
    run = _fake_runner(open_pr_branch=None)
    out = open_knowledge_pr(runner=run, repo_root=tmp_path, stamp="T")
    assert out["created"] is True and out["branch"] == "knowledge-rules-update-T"
    assert out["pr_url"] == "https://gh/pull/9"
    cmds = [" ".join(c) for c in run.calls]
    assert any("worktree add -b knowledge-rules-update-T" in c for c in cmds)  # fresh branch from origin/main
    assert any(c.startswith("gh pr create") for c in cmds)


def test_reuses_open_pr_no_new_pr(tmp_path):
    _seed_entries(tmp_path)
    run = _fake_runner(open_pr_branch="knowledge-rules-update-OLD")
    out = open_knowledge_pr(runner=run, repo_root=tmp_path)
    assert out.get("updated_pr") is True and out["branch"] == "knowledge-rules-update-OLD"
    cmds = [" ".join(c) for c in run.calls]
    assert not any(c.startswith("gh pr create") for c in cmds)  # same PR updates, no new one
    assert any("worktree add " in c and "knowledge-rules-update-OLD" in c for c in cmds)


def test_noop_when_entries_unchanged(tmp_path):
    _seed_entries(tmp_path)
    run = _fake_runner(open_pr_branch=None, status="")  # git status clean -> nothing to commit
    out = open_knowledge_pr(runner=run, repo_root=tmp_path, stamp="T")
    assert out["changed"] is False
    cmds = [" ".join(c) for c in run.calls]
    assert not any("commit" in c for c in cmds) and not any(c.startswith("gh pr create") for c in cmds)


def test_worktree_cleaned_up(tmp_path):
    _seed_entries(tmp_path)
    run = _fake_runner(open_pr_branch=None)
    open_knowledge_pr(runner=run, repo_root=tmp_path, stamp="T")
    cmds = [" ".join(c) for c in run.calls]
    assert any("worktree remove --force" in c for c in cmds)  # always tears the worktree down
