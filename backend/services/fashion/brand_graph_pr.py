"""Open / update a PR for brand-graph additions — so changes reach main through
Marcus's review, not a silent write.

ONE open PR at a time: vouch/merge brands locally (which edit brand_graph.jsonl in
your working tree), then call open_brand_pr() — it commits the current graph onto a
`brand-graph-update-*` branch and opens a PR. If such a PR is already open, it pushes
onto the SAME branch so that one PR just updates. When Marcus merges it, the next
open_brand_pr() starts a fresh branch + PR.

Working-tree-safe: all git work happens in a throwaway WORKTREE, so your checked-out
branch and uncommitted state are never touched. git + gh are shelled out through an
injectable `runner` (real subprocess by default; faked in tests). This operates on
the real repo and opens real PRs, so it is a HUMAN-TRIGGERED step — never automatic.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Per-command ceiling. A git/gh call that hangs (e.g. waiting on a credential
# prompt) would otherwise block forever and drop the stdio MCP server — this fails
# fast instead, and the tool wrapper turns it into a clean error.
_CMD_TIMEOUT_SEC = 60

# Repo root is four up from this file: fashion -> services -> backend -> <repo>.
_REPO_ROOT = Path(__file__).resolve().parents[3]
_GRAPH_REL = "backend/services/fashion/data/brand_graph.jsonl"
_BRANCH_PREFIX = "brand-graph-update"

# runner(cmd, *, cwd=None) -> stdout. Injected in tests; real subprocess by default.
Runner = Callable[..., str]

_PR_TITLE = "Brand-graph additions (Eura-sourced, human-vouched)"
_PR_BODY = (
    "Brands added to the curated graph via the intake flow — Eura sourced + vetted "
    "them and formed her own `eura_take`; a human added their `user_take` where they "
    "vouched. This PR is the review gate before the moat changes land on main; it "
    "updates in place as more brands are vouched, until merged.\n\n"
    "🤖 Generated with [Claude Code](https://claude.com/claude-code)"
)


def _default_runner(cmd: list[str], *, cwd: Path | None = None) -> str:
    # GIT_TERMINAL_PROMPT=0 makes git FAIL instead of blocking on a credential
    # prompt; gh uses its keyring token non-interactively. Plus a hard timeout.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"}
    try:
        return subprocess.run(
            cmd,
            cwd=str(cwd or _REPO_ROOT),
            check=True,
            capture_output=True,
            text=True,
            timeout=_CMD_TIMEOUT_SEC,
            env=env,
        ).stdout
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"`{' '.join(cmd[:3])}` timed out after {_CMD_TIMEOUT_SEC}s") from e
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"`{' '.join(cmd[:3])}` failed: {(e.stderr or e.stdout or '').strip()[:300]}") from e


def _open_brand_branch(run: Runner) -> str | None:
    """The head branch of an already-open brand-graph PR, or None."""
    out = run(["gh", "pr", "list", "--state", "open", "--json", "number,headRefName", "--limit", "100"])
    for pr in json.loads(out or "[]"):
        if str(pr.get("headRefName", "")).startswith(_BRANCH_PREFIX):
            return str(pr["headRefName"])
    return None


def open_brand_pr(
    *,
    base: str = "main",
    stamp: str = "",
    runner: Runner | None = None,
    repo_root: str | Path | None = None,
    graph_rel: str = _GRAPH_REL,
) -> dict[str, Any]:
    """Commit the current brand_graph.jsonl onto the brand-graph PR branch and
    open/refresh the PR. Reuses an open brand-graph PR if one exists, else creates a
    fresh `brand-graph-update-<stamp>` branch from origin/`base`. No-op (changed=False)
    if the graph already matches the PR branch."""
    run = runner or _default_runner
    root = Path(repo_root) if repo_root else _REPO_ROOT
    stamp = stamp or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

    existing = _open_brand_branch(run)
    branch = existing or f"{_BRANCH_PREFIX}-{stamp}"
    worktree = Path(tempfile.mkdtemp(prefix="brandpr-"))
    try:
        if existing:
            run(["git", "fetch", "origin", branch])
            run(["git", "worktree", "add", str(worktree), branch])
        else:
            run(["git", "fetch", "origin", base])
            run(["git", "worktree", "add", "-b", branch, str(worktree), f"origin/{base}"])

        dest = worktree / graph_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / graph_rel, dest)
        run(["git", "add", graph_rel], cwd=worktree)

        if not run(["git", "status", "--porcelain"], cwd=worktree).strip():
            return {"ok": True, "branch": branch, "changed": False, "note": "graph already matches the PR branch"}

        run(
            ["git", "commit", "-m", "chore(brand-graph): add vetted brands (Eura-sourced, human-vouched)"], cwd=worktree
        )
        run(["git", "push", "-u", "origin", branch], cwd=worktree)
        if existing:
            return {"ok": True, "branch": branch, "updated_pr": True}
        url = run(["gh", "pr", "create", "--base", base, "--head", branch, "--title", _PR_TITLE, "--body", _PR_BODY])
        return {"ok": True, "branch": branch, "created": True, "pr_url": url.strip()}
    finally:
        try:
            run(["git", "worktree", "remove", "--force", str(worktree)])
        except Exception:
            shutil.rmtree(worktree, ignore_errors=True)
