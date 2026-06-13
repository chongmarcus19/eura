"""Unit tests for the brand-graph PR step.

Fully offline: git + gh are faked via an injected `runner` that records the command
sequence and returns canned output. No real git/GitHub calls; the worktree dir is a
real tempdir but every git command against it is faked.

Run:  cd backend && pytest tests/test_brand_graph_pr.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph_pr import _GRAPH_REL, open_brand_pr


def _fake_runner(*, open_pr_branch=None, status="M backend/.../brand_graph.jsonl", pr_url="https://gh/pull/9"):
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


def _seed_graph(tmp_path):
    (tmp_path / _GRAPH_REL).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / _GRAPH_REL).write_text('{"brand": "x"}\n', encoding="utf-8")


def test_creates_new_pr_when_none_open(tmp_path):
    _seed_graph(tmp_path)
    run = _fake_runner(open_pr_branch=None)
    out = open_brand_pr(runner=run, repo_root=tmp_path, stamp="T")
    assert out["created"] is True and out["branch"] == "brand-graph-update-T"
    assert out["pr_url"] == "https://gh/pull/9"
    cmds = [" ".join(c) for c in run.calls]
    assert any("worktree add -b brand-graph-update-T" in c for c in cmds)  # fresh branch from origin/main
    assert any(c.startswith("gh pr create") for c in cmds)


def test_reuses_open_pr_no_new_pr(tmp_path):
    _seed_graph(tmp_path)
    run = _fake_runner(open_pr_branch="brand-graph-update-OLD")
    out = open_brand_pr(runner=run, repo_root=tmp_path)
    assert out.get("updated_pr") is True and out["branch"] == "brand-graph-update-OLD"
    cmds = [" ".join(c) for c in run.calls]
    assert not any(c.startswith("gh pr create") for c in cmds)  # same PR updates, no new one
    assert any("worktree add " in c and "brand-graph-update-OLD" in c for c in cmds)


def test_noop_when_graph_unchanged(tmp_path):
    _seed_graph(tmp_path)
    run = _fake_runner(open_pr_branch=None, status="")  # git status clean -> nothing to commit
    out = open_brand_pr(runner=run, repo_root=tmp_path, stamp="T")
    assert out["changed"] is False
    cmds = [" ".join(c) for c in run.calls]
    assert not any("commit" in c for c in cmds) and not any(c.startswith("gh pr create") for c in cmds)


def test_worktree_cleaned_up_even_on_path(tmp_path):
    _seed_graph(tmp_path)
    run = _fake_runner(open_pr_branch=None)
    open_brand_pr(runner=run, repo_root=tmp_path, stamp="T")
    cmds = [" ".join(c) for c in run.calls]
    assert any("worktree remove --force" in c for c in cmds)  # always tears the worktree down
