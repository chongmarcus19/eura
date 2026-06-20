"""Open / update a PR for knowledge-rule additions — so Eura-sourced fit rules reach
main through Marcus + Wahab's review, not a silent write. The knowledge-layer mirror
of brand_graph_pr.open_brand_pr.

ONE open PR at a time: merge staged rules locally (which append to entries.jsonl in
your working tree), then call open_knowledge_pr() — it commits the current entries.jsonl
onto a `knowledge-rules-update-*` branch and opens a PR. If such a PR is already open,
it pushes onto the SAME branch so that one PR just updates. When the reviewers merge it,
the next open_knowledge_pr() starts a fresh branch + PR.

Working-tree-safe: all git work happens in a throwaway WORKTREE, so your checked-out
branch and uncommitted state are never touched. git + gh are shelled out through an
injectable `runner` (real subprocess by default; faked in tests). This operates on the
real repo and opens real PRs, so it is a HUMAN-TRIGGERED step — never automatic.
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

# Per-command ceiling so a hung git/gh (e.g. a credential prompt) fails fast instead
# of blocking the caller forever.
_CMD_TIMEOUT_SEC = 60

# Repo root is four up from this file: fashion -> services -> backend -> <repo>.
_REPO_ROOT = Path(__file__).resolve().parents[3]
_ENTRIES_REL = "backend/services/fashion/data/entries.jsonl"
_BRANCH_PREFIX = "knowledge-rules-update"

# runner(cmd, *, cwd=None) -> stdout. Injected in tests; real subprocess by default.
Runner = Callable[..., str]

_PR_TITLE = "Knowledge-rule additions (Eura-sourced fit rules, awaiting editorial vet)"
_PR_BODY = (
    "Mart-actionable fit/silhouette rules added to entries.jsonl via the knowledge "
    "intake flow — Eura proposed + vetted them against the existing corpus, canonical "
    "category slugs, and the locked cut vocabulary. This PR is the review gate before "
    "the rules land on main: Marcus + Wahab sharpen the editorial quality (conditionals, "
    "exceptions, opinions) and approve. It updates in place as more rules are merged, "
    "until merged. Mirrors the brand-graph PR flow.\n\n"
    "🤖 Generated with [Claude Code](https://claude.com/claude-code)"
)


def _default_runner(cmd: list[str], *, cwd: Path | None = None) -> str:
    # GIT_TERMINAL_PROMPT=0 makes git FAIL instead of blocking on a credential prompt;
    # gh uses its keyring token non-interactively. Plus a hard timeout.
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


def _open_rules_branch(run: Runner) -> str | None:
    """The head branch of an already-open knowledge-rules PR, or None."""
    out = run(["gh", "pr", "list", "--state", "open", "--json", "number,headRefName", "--limit", "100"])
    for pr in json.loads(out or "[]"):
        if str(pr.get("headRefName", "")).startswith(_BRANCH_PREFIX):
            return str(pr["headRefName"])
    return None


def open_knowledge_pr(
    *,
    base: str = "main",
    stamp: str = "",
    runner: Runner | None = None,
    repo_root: str | Path | None = None,
    entries_rel: str = _ENTRIES_REL,
) -> dict[str, Any]:
    """Commit the current entries.jsonl onto the knowledge-rules PR branch and
    open/refresh the PR. Reuses an open knowledge-rules PR if one exists, else creates
    a fresh `knowledge-rules-update-<stamp>` branch from origin/`base`. No-op
    (changed=False) if entries.jsonl already matches the PR branch."""
    run = runner or _default_runner
    root = Path(repo_root) if repo_root else _REPO_ROOT
    stamp = stamp or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

    existing = _open_rules_branch(run)
    branch = existing or f"{_BRANCH_PREFIX}-{stamp}"
    worktree = Path(tempfile.mkdtemp(prefix="knowledgepr-"))
    try:
        if existing:
            run(["git", "fetch", "origin", branch])
            run(["git", "worktree", "add", str(worktree), branch])
        else:
            run(["git", "fetch", "origin", base])
            run(["git", "worktree", "add", "-b", branch, str(worktree), f"origin/{base}"])

        dest = worktree / entries_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / entries_rel, dest)
        run(["git", "add", entries_rel], cwd=worktree)

        if not run(["git", "status", "--porcelain"], cwd=worktree).strip():
            return {"ok": True, "branch": branch, "changed": False, "note": "entries already match the PR branch"}

        run(
            ["git", "commit", "-m", "chore(knowledge): add Eura-sourced fit rules (awaiting editorial vet)"],
            cwd=worktree,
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
