#!/usr/bin/env python3
"""Eura Brand-Graph Intake MCP — local stdio server.

Exposes "Eura's vetting process" so you can drive it from Claude Desktop:
Eura's routed model proposes brand candidates for an aesthetic (or enriches bare
brand names), and the deterministic vetter reports each as NEW / DUP / INVALID
with reasons you can eyeball.

HARD BOUNDARY — Eura proposes, humans dispose. These tools NEVER write to the
curated brand_graph.jsonl and NEVER author Eura's voice. `eura_take` /
`quality_note` (the moat) are left blank on every staging record for a human to
author, and the final merge into the graph is a manual human step. What Eura
produces here is an unvetted, hedged candidate — not a vouch.

Tools:
  propose_brands(aesthetic, count)  Eura generates a batch + self-vets it
  vet_brands(brands)                vet a list of NAMES (Eura enriches) or dicts
  brand_generation_prompt(...)      the raw prompt (drive generation yourself, no LLM)
  record_decision(brand, decision)  log your accept/reject (training-data tap)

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
    from services.fashion.brand_graph_merge import accept_brand as _accept_brand
    from services.fashion.brand_graph_merge import list_pending_vouches as _list_pending_vouches
    from services.fashion.brand_graph_merge import merge_staging as _merge_staging
    from services.fashion.brand_graph_merge import stage_report as _stage_report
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

mcp = FastMCP("eura-brand-intake")

_VOICE_REMINDER = "Eura's take only — unvetted/hedged. Author eura_take + quality_note and merge by hand."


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
    'rugged heritage', 'old-money knitwear'), self-vets the batch (NEW / DUP /
    INVALID, with add/watch + her hedged view), and returns a markdown SUMMARY DOC.

    stage=True (default) writes the keepers (NEW + real + add/watch) to the staging
    buffer, so you can then accept the 'watch' staples (merge_staging) and author
    the 'add' vouches (list_pending_vouches -> accept_brand). LLM-only here (cheap,
    no batch web-grounding) — grounding happens when you vet/accept specific brands.
    Eura never writes the graph; she fills the staging buffer (blank voice)."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            report = await propose_and_vet(aesthetic, count)
        except (ValueError, NotImplementedError) as e:
            return {"error": f"LLM unavailable ({e}). Use brand_generation_prompt to generate manually."}
        log_rows(report, source=f"propose:{aesthetic}")
        staged = _stage_report(report) if stage else {"staged": 0, "brands": []}
        return {
            "summary_doc": summarize_report(report),
            "staged": staged,
            "next": "merge_staging(dry_run=True) to preview · list_pending_vouches() to author the add vouches",
        }


@mcp.tool()
async def vet_brands(brands: list[Any], include_staging: bool = True) -> dict[str, Any]:
    """Vet a list of brands. Items may be bare NAMES (Eura enriches each into a
    full candidate via her model) or full candidate dicts (validated as-is). Each
    is reported NEW / DUP / INVALID with reasons. Same boundary: NEW rows carry a
    blank-voice staging_record; nothing is written to the graph."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            report = await _vet_brands(brands)
        except (ValueError, NotImplementedError) as e:
            return {"error": f"LLM unavailable ({e}). Pass full candidate dicts to vet without enrichment."}
        log_rows(report, source="vet_brands")
        return _present(report, include_staging=include_staging)


@mcp.tool()
def brand_intake_guide() -> str:
    """How the brand-intake flow works: what Vouch (add) / Known (watch) / Skipped /
    needs-deep-check mean, and the exact order to call the tools. Call this first if
    you're unsure how to drive propose_brands -> merge_staging -> accept_brand."""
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
    """Move READY staging entries into the curated brand graph (add-only policy: a
    'watch' staple merges with blank voice; an 'add' vouch needs an authored
    eura_take). Validates + dedups + strips vetting metadata + backs up the graph.
    dry_run=True (default) previews without writing — set dry_run=False to commit.
    This is the ONE tool that writes brand_graph.jsonl; it never invents voice."""
    return _merge_staging(dry_run=dry_run)


@mcp.tool()
def list_pending_vouches() -> list[dict[str, Any]]:
    """The 'add' vouches sitting in staging that still need an eura_take, each with
    its grounded context (price, tier, editorial sources, Eura's hedged view). Walk
    these one at a time with the user, then call accept_brand for each. The 'watch'
    staples don't appear here — they merge as-is via merge_staging."""
    return _list_pending_vouches()


@mcp.tool()
def accept_brand(slug: str, eura_take: str = "", quality_note: str = "") -> dict[str, Any]:
    """Author the voice on ONE staged brand and merge just it into the graph. Use
    for the 'add' vouches that need an eura_take (e.g. accept_brand('filson',
    eura_take='...')). 'watch' staples don't need voice — merge_staging takes them.
    You author the words; the tool does the validation + file move."""
    return _accept_brand(slug, eura_take=eura_take, quality_note=quality_note)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
