#!/usr/bin/env python3
"""Eura System-Model MCP — local stdio server.

WHY THIS EXISTS
The system model already knows who writes and who reads every column, which
functions are reachable, and what a deploy actually builds. Until now getting an
answer out of it meant asking whoever had the repo open. Board #89 item 1 is the
worked example: a factual question about `mart_events` became a board round-trip
and six tool calls, when it is a single lookup.

The point of the whole model is that DISAGREEMENTS BECOME LOOKUPS. This is the
surface that makes that true for everyone, not just whoever ran the generator.

Tools:
  check_column(name)      who writes it, who reads it, and whether it is dead
  check_table(name)       every column's verdict + whether a deploy builds it
  check_function(name)    live / nonprod_only / orphan, with call sites
  findings(kind)          the findings list, filterable, with its class explained
  model_status()          is the committed model still true of the code?
  regenerate(driven)      refresh it (driven=True costs LLM calls — see below)
  open_model()            open the rendered page in a browser
  model_guide()           what the verdicts mean and what NOT to conclude

READS OFF DISK, EVERY CALL. MCP servers cache modules at startup, so anything
held in memory silently goes stale the moment someone regenerates. Two JSON
reads per call cost microseconds and remove that whole failure class — which
matters more here than elsewhere, since the point of this surface is answers you
do not have to re-derive.

Run from backend/:
    cd backend && python -m sysmodel_mcp.server
Needs no database, no API keys and no network for anything except
regenerate(driven=True).
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

_BACKEND = Path(__file__).parent.parent
sys.path.insert(0, str(_BACKEND))

with contextlib.redirect_stdout(sys.stderr):
    from sysmodel_mcp import lookups
    from sysmodel_mcp.lookups import ModelMissing

mcp = FastMCP("eura-sysmodel")


def _guarded(fn, *args, **kwargs) -> dict[str, Any]:
    """Never raise at the MCP boundary — a missing model is an answer, not a crash."""
    try:
        return fn(*args, **kwargs)
    except ModelMissing as e:
        return {"error": str(e), "found": False}
    except Exception as e:  # pragma: no cover - defensive
        return {"error": f"{type(e).__name__}: {e}", "found": False}


@mcp.tool()
def check_column(name: str) -> dict[str, Any]:
    """Who writes and who reads a database column, and whether it is dead weight.

    Pass `table.column`, or a bare column name if it is unambiguous (you get the
    candidate list back if it is not).

    Reads the answer OFF THE COMMITTED MODEL, so it is only as fresh as the last
    regeneration — every response carries `model_age`, and `model_status()` says
    whether the model still matches the code.

    Verdicts are computed from the PRODUCTION path only. A column the sim harness
    reads and production never does is still write-only in production; that
    distinction is the convergence gap and collapsing it would hide the finding.

    Two fields are worth reading carefully:
      `select_star_only` — the column is pulled into scope by a SELECT * and then
        never keyed. Reachable is NOT read. This is how a dead column looks alive.
      `caveat` on a write-only verdict — it is a high-recall CANDIDATE, not a
        proof. Reads arriving through a function argument are not tracked, so
        verify before deleting anything on this tool's authority.
    """
    return _guarded(lookups.check_column, name)


@mcp.tool()
def check_table(name: str) -> dict[str, Any]:
    """Every column of a table with its verdict, plus deploy reachability.

    `built_by_a_clean_deploy` is the field that matters most and the least
    obvious: it says whether schema.sql plus the migrations `api/main.py`
    actually runs would create this table. False means production code querying
    it works only on databases where someone applied the schema by hand — the
    exact shape of the Pinterest outage, where three tables existed everywhere
    anyone had looked and on no fresh database at all.
    """
    return _guarded(lookups.check_table, name)


@mcp.tool()
def check_function(name: str) -> dict[str, Any]:
    """Is a function reachable, and from where?

    `orphan` means nothing references it ANYWHERE — not called, not passed as a
    callback, not imported. References are counted rather than calls, because
    `Depends(get_current_user)` is a real use; a call-only check reported 199
    orphans that were nearly all wrong.

    `nonprod_only` means only tests, the sim harness or scripts reach it. That is
    not dead, but it is not on the path the phone takes either.

    Note this is reachability, not liveness at runtime: a function referenced
    only from inside other dead code still reads as `live`. Follow the chain
    before concluding anything — that is how the Pinterest sync path turned out
    to be dead despite looking reachable.
    """
    return _guarded(lookups.check_function, name)


@mcp.tool()
def findings(kind: str = "all", limit: int = 40) -> dict[str, Any]:
    """The model's findings, filterable.

    `kind` accepts a CLASS or a SEVERITY:
      classes    derived-static | derived-driven | asserted
      severities write-only | one-way | phantom | orphan | unreachable-table |
                 schema | no-feedback | drop | cost | unexercised | design

    THE CLASS IS THE POINT and the response repeats it:
      derived-static  machine-found in code that exists. Regenerates. Trustworthy.
      derived-driven  observed in ONE captured run. An ABSENCE here is never
                      evidence an edge is dead — it only means that run did not
                      exercise it.
      asserted        human judgement, dated and owned. No analyser produces
                      these; they are shown so design gaps are not lost, not
                      because a machine found them.
    """
    return _guarded(lookups.findings, kind, limit)


@mcp.tool()
def model_status() -> dict[str, Any]:
    """Is the committed model still true of the code? Same check CI runs.

    `current: false` means the code moved and nobody regenerated — the artifact
    is now making claims about a system that has changed. The report names every
    difference. Fix it by regenerating, never by editing docs/system-model/.
    """
    return _guarded(lookups.model_status)


@mcp.tool()
def regenerate(driven: bool = False) -> dict[str, Any]:
    """Rebuild the model. Static by default; `driven=True` also replays an arc.

    driven=False  pure code analysis. No database, no keys, no network, seconds.
    driven=True   ALSO replays a scripted coaching arc through the real
                  controller: real LLM calls, real money, ~60s, and it writes to
                  the PRODUCTION database (on `test_sysmodel_*` users only).
                  Off by default so a casual call cannot trigger it.

    Commit the result — the artifact is versioned beside the code that produced
    it, and CI fails if what is committed no longer matches.
    """
    cmd = [sys.executable, "-m", "services.sysmodel.generate"]
    if not driven:
        cmd.append("--static-only")
    proc = subprocess.run(cmd, cwd=_BACKEND, capture_output=True, text=True, timeout=900)
    return {
        "ok": proc.returncode == 0,
        "driven": driven,
        "output": (proc.stdout or proc.stderr or "").strip()[-2000:],
        "next": "commit docs/system-model/ — CI checks it",
    }


@mcp.tool()
def open_model() -> dict[str, Any]:
    """Open the rendered model in a browser. Self-contained, no server needed."""
    index = lookups.MODEL_DIR / "index.html"
    if not index.exists():
        return {"ok": False, "error": f"no artifact at {index} — run regenerate() first"}
    opener = {"darwin": "open", "win32": "start"}.get(sys.platform, "xdg-open")
    with contextlib.suppress(Exception):
        subprocess.Popen([opener, str(index)])
    return {"ok": True, "path": str(index), "model_age": lookups._age_note()}


@mcp.tool()
def model_guide() -> str:
    """What the verdicts mean, and — more importantly — what NOT to conclude."""
    return (
        "EURA SYSTEM MODEL — how to read it\n"
        "\n"
        "The artifact is GENERATED from an AST walk of the code plus a captured run.\n"
        "It is never hand-edited. If something is wrong, fix the collector and\n"
        "regenerate; a correction typed into the HTML survives until the next run.\n"
        "\n"
        "COLUMN VERDICTS (production path only — the sim and tests are tracked\n"
        "separately, because a column only the harness reads is still dead in prod):\n"
        "  live        written and read in production\n"
        "  write_only  written, never read — CANDIDATE for removal, not proof\n"
        "  phantom     read, but nothing in production writes it\n"
        "  dead        neither written nor read anywhere\n"
        "  sim_only    only the harness or tests touch it\n"
        "  opaque      the table's writes are built at runtime; we cannot analyse it\n"
        "\n"
        "WHAT NOT TO CONCLUDE\n"
        "  * write_only is HIGH-RECALL, NOT PROVEN. Reads that arrive through a\n"
        "    function argument are not tracked. Verify before deleting.\n"
        "  * SELECT * is reachability, not a read. A column pulled into a snapshot\n"
        "    and never keyed looks consumed and is not.\n"
        "  * A driven finding's ABSENCE proves nothing. One run shows one path.\n"
        "  * `live` on a function means REFERENCED, not executed. A function\n"
        "    referenced only by other dead code still reads live — follow the chain.\n"
        "  * A grep is not a call site. A name written in a docstring's usage\n"
        "    example is indistinguishable from a call to anything that is not\n"
        "    parsing the AST — that is how a 351-line dead Pinterest sync chain\n"
        "    survived, and this tool reads the AST rather than the text.\n"
        "\n"
        "FINDING CLASSES\n"
        "  derived-static  found in code that exists. Regenerates. Trustworthy.\n"
        "  derived-driven  seen in one captured run. Cost and drop reasons are real;\n"
        "                  absences are not evidence.\n"
        "  asserted        human judgement, dated and owned. No analyser produces these.\n"
        "\n"
        "START WITH: model_status() to see whether the model is current, then\n"
        "check_column / check_function / findings for the specific question."
    )


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
