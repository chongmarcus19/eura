#!/usr/bin/env python3
"""Eura Knowledge-Rule Intake MCP — local stdio server.

The knowledge-layer mirror of brand_mcp. Exposes step B (board #103.4) so you can
drive it from Claude Desktop: Eura (on a frontier model) proposes mart-actionable
fit/silhouette rules, self-vets each (NEW / DUP / INVALID + a contradiction check
against the live corpus), and stages the keepers. Merge lands them in entries.jsonl;
open_knowledge_pr carries that to a human-reviewed PR. "Eura proposes, humans dispose".

Every proposed rule is a FULL dual-purpose entry — `guidance` (so the coaching layer
loads it) AND a `mart_rule` block (so the mart acts on it) — so no rule is born
mart-only (the board #88 "one source, multiple consumers" goal).

Tools:
  propose_rules(focus, count)        Eura proposes + vets + judges + stages keepers
  vet_rules(rules)                   vet a list of hand-authored rule dicts
  rule_generation_prompt(focus)      the raw generation prompt (no LLM)
  merge_staging(dry_run)             move staged rules into entries.jsonl
  list_rules()                       the mart rules already in the corpus
  open_knowledge_pr()                package staged rules into a PR for Marcus + Wahab
  knowledge_intake_guide()           the definitions + tool order

Run from backend/:
    cd backend && python -m knowledge_mcp.server
Needs the backend .env: ANTHROPIC_API_KEY (frontier model) for propose/vet;
rule_generation_prompt + list_rules + merge_staging need no LLM.
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

_BACKEND = Path(__file__).parent.parent
sys.path.insert(0, str(_BACKEND))
load_dotenv(_BACKEND / ".env")

with contextlib.redirect_stdout(sys.stderr):
    from services.fashion.knowledge_intake import (
        build_rule_generation_prompt,
        judge_rule,
        propose_and_vet,
        review_rule_batch,
        stage_rules,
    )
    from services.fashion.knowledge_merge import merge_knowledge_staging as _merge_staging
    from services.fashion.knowledge_rules_pr import open_knowledge_pr as _open_knowledge_pr
    from services.mart.harness.mart_rules import load_rules as _load_rules

mcp = FastMCP("eura-knowledge-intake")

_GATE_REMINDER = (
    "Eura proposes; humans dispose. Staged rules are NOT live until merged into "
    "entries.jsonl AND the open_knowledge_pr PR is reviewed + merged by Marcus + Wahab."
)


def _present_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Trim a vet report to a developer-vettable shape."""
    rows = []
    for r in report.get("rows", []):
        c = r.get("candidate", {})
        mr = c.get("mart_rule") or {}
        row: dict[str, Any] = {
            "status": r["status"],
            "rule": r.get("rule"),
            "gender": c.get("gender"),
            "categories": (mr.get("applies_to") or {}).get("categories"),
            "fit_default": mr.get("fit_default"),
            "guidance": c.get("guidance"),
        }
        if r.get("errors"):
            row["errors"] = r["errors"]
        if r.get("warnings"):
            row["warnings"] = r["warnings"]
        if r.get("judgment"):
            row["judgment"] = r["judgment"]  # sound / worth_adding / recommendation / contradicts
        rows.append(row)
    return rows


def _summarize(report: dict[str, Any]) -> str:
    """Human-readable markdown summary, grouped add / watch / skipped."""
    s = report.get("summary", {})
    title = report.get("focus", "batch")
    lines = [
        f"# Knowledge-rule intake — {title}",
        "",
        f"{s.get('total', 0)} proposed · {s.get('new', 0)} new · {s.get('dup', 0)} dup · {s.get('invalid', 0)} invalid",
        "",
        _GATE_REMINDER,
    ]
    adds, watches, skipped = [], [], []
    for r in report.get("rows", []):
        j = r.get("judgment") or {}
        rec = j.get("recommendation", "?")
        rule = r.get("rule") or "?"
        if r["status"] != "NEW":
            detail = "; ".join(r.get("errors", [])) or r["status"]
            skipped.append(f"- {rule} — {r['status']} ({detail})")
            continue
        c = r.get("candidate", {})
        mr = c.get("mart_rule") or {}
        line = f"- **{rule}** ({c.get('gender', '?')}) — {mr.get('fit_default', '?')} · {rec}"
        if j.get("contradicts"):
            line += f"\n  - ⚠ contradicts: {'; '.join(j['contradicts'])}"
        if j.get("eura_take"):
            line += f"\n  - _{j['eura_take']}_"
        (adds if rec == "add" else watches).append(line)
    if adds:
        lines += ["", f"## Add — {len(adds)} (sound, specific — stage these)", *adds]
    if watches:
        lines += ["", f"## Watch / reject — {len(watches)}", *watches]
    if skipped:
        lines += ["", f"## Skipped — {len(skipped)}", *skipped]
    return "\n".join(lines)


@mcp.tool()
async def propose_rules(focus: str, count: int = 8, stage: bool = True) -> dict[str, Any]:
    """Eura proposes `count` mart fit/silhouette rules for a focus area (e.g. "men's
    outerwear fit defaults", "women's denim 2026"), self-vets each (NEW/DUP/INVALID +
    a deterministic contradiction check against live rules), forms her take, and
    returns a markdown SUMMARY DOC.

    stage=True (default) appends the 'add' keepers to knowledge_staging.jsonl — then
    merge_staging lands them in entries.jsonl and open_knowledge_pr opens the review
    PR. Frontier model; nothing goes live without the human-reviewed PR."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            report = await propose_and_vet(focus, count)
        except Exception as e:  # never let a tool error take down the stdio server
            return {"error": f"propose_rules failed ({type(e).__name__}: {e}). Try a smaller count or retry."}
        staged = stage_rules(report) if stage else []
        return {
            "summary_doc": _summarize(report),
            "staged": staged,
            "note": _GATE_REMINDER,
            "next": "merge_staging(dry_run=True) to preview · then open_knowledge_pr() for the review PR",
        }


@mcp.tool()
async def vet_rules(rules: list[dict[str, Any]], stage: bool = False) -> dict[str, Any]:
    """Vet a LIST of hand-authored rule dicts (instead of having Eura generate them):
    structural check (NEW/DUP/INVALID) + Eura's judgment + the contradiction check on
    each NEW one. stage=True appends the 'add' keepers to staging. Use this to run your
    own drafted rules through the same gate Eura's proposals get."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            report = review_rule_batch(rules)
            for r in report.get("rows", []):
                if r["status"] == "NEW":
                    r["judgment"] = await judge_rule(r["candidate"])
        except Exception as e:
            return {"error": f"vet_rules failed ({type(e).__name__}: {e})."}
        staged = stage_rules(report) if stage else []
        return {"summary": report["summary"], "rows": _present_rows(report), "staged": staged, "note": _GATE_REMINDER}


@mcp.tool()
def rule_generation_prompt(focus: str, count: int = 8) -> str:
    """Return the raw generation prompt for a focus (canonical category vocab + cut
    vocab + gender scopes inline, existing rule ids to avoid). No LLM call — paste it
    into any chat to draft rules yourself, then feed them to vet_rules."""
    return build_rule_generation_prompt(focus, count)


@mcp.tool()
def merge_staging(dry_run: bool = True) -> dict[str, Any]:
    """Move every valid, non-duplicate staged rule into entries.jsonl (the curated
    corpus the coaching layer AND the mart read), stripping intake metadata, backing up
    first. dry_run=True (default) previews without writing. This appends to the working-
    tree entries.jsonl — open_knowledge_pr is what carries it to main for review."""
    return _merge_staging(dry_run=dry_run)


@mcp.tool()
def list_rules() -> list[dict[str, Any]]:
    """The mart fit rules already live in the corpus (entries.jsonl + any staged),
    so you can see coverage before proposing. Each: rule id, categories, gender scope,
    fit_default, exclude terms."""
    return [
        {
            "rule": r.rule_id,
            "categories": sorted(r.categories),
            "gender_scope": r.gender_scope,
            "fit_default": r.fit_default,
            "exclude_terms": list(r.exclude_terms),
            "staged": r.staged,
        }
        for r in _load_rules(force=True)
    ]


@mcp.tool()
def open_knowledge_pr() -> dict[str, Any]:
    """Package the staged fit rules into a PR for Marcus + Wahab to review. Commits the
    current entries.jsonl onto a knowledge-rules-update branch and opens a PR — or, if
    one's already open, pushes onto it so the SAME PR updates (one open PR at a time).
    Run after merge_staging. Working-tree-safe (throwaway worktree). Human-triggered."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            return _open_knowledge_pr()
        except Exception as e:
            return {"ok": False, "reason": f"PR step failed: {e}"}


@mcp.tool()
def knowledge_intake_guide() -> str:
    """How the knowledge-rule intake flow works + the exact tool order."""
    return (
        "# Knowledge-rule intake — guide\n\n"
        "Eura proposes mart fit/silhouette rules on a frontier model; you + Marcus + Wahab dispose. "
        "Every rule is dual-purpose: `guidance` (coaching loads it) + `mart_rule` (the mart acts on it). "
        "Nothing is live until it's merged into entries.jsonl AND the review PR is merged.\n\n"
        "**Tool order**\n"
        '1. `propose_rules("<focus>")` — Eura proposes + vets + judges + stages the keepers; read the summary.\n'
        "2. `merge_staging(dry_run=True)` — preview what would land in entries.jsonl.\n"
        "3. `merge_staging()` — append the staged rules to entries.jsonl (local working tree).\n"
        "4. `open_knowledge_pr()` — open/refresh the review PR for Marcus + Wahab.\n\n"
        "`vet_rules([...])` runs your own hand-authored rule dicts through the same gate. "
        "`list_rules()` shows current coverage. `rule_generation_prompt()` returns the raw prompt."
    )


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
