#!/usr/bin/env python3
"""Eura Brand-Graph Intake MCP — local stdio server.

Exposes "Eura's vetting process" so you can drive it from Claude Desktop:
Eura's routed model proposes brand candidates for an aesthetic (or enriches bare
brand names), and the deterministic vetter reports each as NEW / DUP / INVALID
with reasons you can eyeball.

TWO opinions per brand, two authors:
  - eura_take — Eura's OWN genuine opinion, which she forms when she vets the brand.
  - user_take — YOUR developer POV ("I wear this and why"), added via vouch_brand.
Eura forms her take; you add yours. The merge tools write brand_graph.jsonl (backed
up, validated) — that's the human-gated step.

Tools:
  propose_brands(aesthetic, count)  Eura sources + vets + forms her take + stages
  merge_staging(dry_run)            move staged coverage into the graph
  list_brands()                     the names (flags which have YOUR user_take)
  vouch_brand(name, user_take)      add YOUR POV (in-graph / staging / brand-new)
  open_brand_pr()                   package your additions into a PR for Marcus
  vet_brands(brands)                vet a list of NAMES (Eura enriches) or dicts
  brand_intake_guide()              the definitions + tool order

Run from backend/:
    cd backend && python -m brand_mcp.server
Needs the backend .env: the research provider key (OpenAI for gpt-4o-mini) for
propose/vet; brand_generation_prompt + record_decision need no LLM.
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
    from services.fashion.brand_graph_intake import build_generation_prompt, to_staging_record
    from services.fashion.brand_graph_merge import list_brands as _list_brands
    from services.fashion.brand_graph_merge import merge_staging as _merge_staging
    from services.fashion.brand_graph_merge import stage_report as _stage_report
    from services.fashion.brand_graph_pr import open_brand_pr as _open_brand_pr
    from services.fashion.brand_graph_research import (
        intake_guide,
        log_rows,
        propose_and_vet,
        summarize_report,
    )
    from services.fashion.brand_graph_research import (
        record_decision as _record_decision,
    )
    from services.fashion.brand_graph_research import (
        vet_brands as _vet_brands,
    )
    from services.fashion.brand_graph_research import vouch_brand as _vouch_brand

mcp = FastMCP("eura-brand-intake")

_VOICE_REMINDER = (
    "eura_take is Eura's own opinion (she forms it); add YOUR user_take via vouch_brand. Merge is human-gated."
)


def _present(report: dict[str, Any], *, include_staging: bool) -> dict[str, Any]:
    """Trim the raw review report to a developer-vettable shape. For NEW rows,
    attach a staging record with BLANK voice fields (human authors + merges)."""
    rows_out = []
    for r in report.get("rows", []):
        c = r.get("candidate", {})
        row: dict[str, Any] = {
            "status": r["status"],
            "brand": r.get("brand"),
            "full_name": r.get("full_name"),
            "tier": c.get("tier"),
            "price_range": c.get("price_range"),
            "confidence": c.get("confidence"),
            "url": c.get("url"),
            "why": c.get("source_why"),
            "best_categories": c.get("best_categories"),
            "taste_directions": c.get("taste_directions"),
        }
        if r["errors"]:
            row["errors"] = r["errors"]
        if r["dedup"] != "new":
            row["dedup"] = r["dedup_detail"]
        if r.get("judgment"):
            # Eura's quality judgment: is it real, is it worth adding, her hedged take.
            row["judgment"] = r["judgment"]
        if include_staging and r["status"] == "NEW":
            row["staging_record"] = to_staging_record(c)  # eura_take/quality_note blank
        rows_out.append(row)
    return {
        "summary": report.get("summary"),
        "aesthetic": report.get("aesthetic"),
        "note": _VOICE_REMINDER,
        "rows": rows_out,
    }


@mcp.tool()
async def propose_brands(aesthetic: str, count: int = 20, stage: bool = True) -> dict[str, Any]:
    """Eura proposes `count` menswear brand candidates for an aesthetic (e.g.
    'rugged heritage', 'old-money knitwear'), self-vets each (NEW / DUP / INVALID),
    forms HER OWN take on the real ones, and returns a markdown SUMMARY DOC.

    stage=True (default) writes the real keepers to the staging buffer — each
    carrying Eura's own take — so you can then `merge_staging` them as coverage and,
    for brands YOU wear, add your `user_take` via `vouch_brand`. LLM-only here (cheap,
    no batch web-grounding) — grounding happens when you vouch a specific brand."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            report = await propose_and_vet(aesthetic, count)
        except Exception as e:  # never let a tool error take down the stdio server
            return {"error": f"propose_brands failed ({type(e).__name__}: {e}). Try a smaller count or retry."}
        log_rows(report, source=f"propose:{aesthetic}")
        staged = _stage_report(report) if stage else {"staged": 0, "brands": []}
        return {
            "summary_doc": summarize_report(report),
            "staged": staged,
            "next": "merge_staging(dry_run=True) to preview · then vouch_brand(name, user_take) for ones you wear",
        }


@mcp.tool()
async def vet_brands(brands: list[Any], stage: bool = False) -> dict[str, Any]:
    """Vet a LIST of brands you name — Eura enriches each (bare names) or validates
    full dicts, and reports NEW / DUP / INVALID with her take. This is how you cover
    SPECIFIC household names you choose (Dr. Martens, BAPE, Supreme, ...), versus
    propose_brands where Eura picks for an aesthetic.

    stage=True writes the real keepers to the staging buffer (each carrying Eura's
    own take) — then `merge_staging()` lands them as coverage. Leave stage=False to
    just see the verdicts first."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            report = await _vet_brands(brands, stage=stage)
        except Exception as e:  # never let a tool error take down the stdio server
            return {"error": f"vet_brands failed ({type(e).__name__}: {e}). Try fewer brands or retry."}
        log_rows(report, source="vet_brands")
        result = _present(report, include_staging=False)
        if "staged" in report:
            result["staged"] = report["staged"]
        return result


@mcp.tool()
def brand_intake_guide() -> str:
    """How the brand-intake flow works: the two takes (eura_take = Eura's own opinion,
    user_take = your POV), what add/watch/skipped/needs-deep-check mean, and the exact
    tool order (propose_brands -> merge_staging -> list_brands -> vouch_brand)."""
    return intake_guide()


@mcp.tool()
def brand_generation_prompt(aesthetic: str, count: int = 50) -> str:
    """Return the raw generation prompt for an aesthetic (controlled vocab inline,
    existing slugs to avoid, voice fields off-limits). No LLM call — paste it into
    any chat to generate candidates yourself, then feed them to vet_brands."""
    return build_generation_prompt(aesthetic, count)


@mcp.tool()
def record_decision(brand: str, decision: str, note: str = "") -> dict[str, Any]:
    """Log your human accept/reject on a proposed brand to the vetting log. Builds
    the labeled (candidate -> decision) set to train an Eura vetting model later.
    This records a decision only — it does NOT add the brand to the graph."""
    return _record_decision(brand, decision, note=note)


@mcp.tool()
def merge_staging(dry_run: bool = True) -> dict[str, Any]:
    """Move every valid, non-duplicate staging entry into the graph as KNOWN coverage
    (blank voice — so Eura recognizes the brand when named). Vouching is separate and
    human-initiated (vouch_brand). Validates + dedups + strips vetting metadata + backs
    up the graph. dry_run=True (default) previews without writing — set dry_run=False to
    commit. One of the tools that writes brand_graph.jsonl; it never invents voice."""
    return _merge_staging(dry_run=dry_run)


@mcp.tool()
def list_brands() -> list[dict[str, Any]]:
    """The names of brands in the graph (with tier + whether each has YOUR user_take
    yet), so you can pick one to vouch. Every brand already carries Eura's own take;
    this is about where your developer POV is or isn't."""
    return _list_brands()


@mcp.tool()
def open_brand_pr() -> dict[str, Any]:
    """Package your brand-graph additions into a PR for Marcus to review. Commits the
    current graph onto a brand-graph-update branch and opens a PR — or, if one's
    already open, pushes onto it so the SAME PR updates (one open PR at a time; a
    fresh one starts after it merges). Run after you've vouched/merged a batch.
    Working-tree-safe (uses a throwaway worktree). Human-triggered — opens a real PR."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            return _open_brand_pr()
        except Exception as e:
            return {"ok": False, "reason": f"PR step failed: {e}"}


@mcp.tool()
async def vouch_brand(name: str, user_take: str, force: bool = False) -> dict[str, Any]:
    """Add YOUR (developer) take to a brand you wear. user_take is your personal POV
    — 'I wear this and why' — kept SEPARATE from Eura's own eura_take (she forms that
    herself when she vets a brand). Works whether the brand is already in the graph
    (adds your take in place; won't overwrite an existing user_take without force),
    sitting in staging (adds it + merges), or brand-new (Eura sources it + forms her
    take, then merges with yours). Vouching is yours to choose — Eura never nominates it."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            return await _vouch_brand(name, user_take, force=force)
        except (ValueError, NotImplementedError) as e:
            return {"ok": False, "reason": f"could not vouch {name!r}: {e}"}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
