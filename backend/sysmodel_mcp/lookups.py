"""The lookups behind the MCP tools, with no MCP dependency.

Separated from server.py so the answers are testable without standing up a
stdio server — and so a future CLI or CI step can reuse them.

READS THE COMMITTED MODEL OFF DISK, EVERY CALL.
MCP servers cache their modules at startup, so anything held in memory goes
stale the moment someone regenerates and nobody notices until a developer
reload. Re-reading two JSON files per call costs microseconds and removes a
whole class of "the tool told me something that stopped being true an hour ago".
That failure would be especially bad here, since the entire point of this
surface is that its answers can be trusted without re-deriving them.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
MODEL_DIR = BACKEND.parent / "docs" / "system-model"


class ModelMissing(RuntimeError):
    """The committed model is not present — say so rather than answering emptily."""


def _load(name: str) -> dict:
    path = MODEL_DIR / name
    if not path.exists():
        raise ModelMissing(
            f"no committed model at {path}. Generate it first:\n"
            "    cd backend && python -m services.sysmodel.generate --static-only"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def _static() -> dict:
    return _load("static.json")


def _findings() -> dict:
    return _load("findings.json")


def _age_note() -> str:
    """How old the committed model is, in plain words.

    Every answer carries it. A lookup that silently returns three-week-old facts
    is the same failure as a stale document, just faster.
    """
    path = MODEL_DIR / "static.json"
    if not path.exists():
        return "no model on disk"
    hours = (time.time() - path.stat().st_mtime) / 3600
    if hours < 1:
        return "regenerated less than an hour ago"
    if hours < 48:
        return f"regenerated ~{round(hours)}h ago"
    return f"regenerated ~{round(hours / 24)} days ago — consider regenerating"


# --------------------------------------------------------------------------
# Columns
# --------------------------------------------------------------------------

_VERDICT_MEANING = {
    "live": "written and read on the production path",
    "write_only": "written, never read in production — dead weight (CANDIDATE, see caveat)",
    "phantom": "read, but nothing in production writes it",
    "dead": "neither written nor read anywhere",
    "sim_only": "touched only by the harness/tests, never by production",
    "opaque": "the table's writes are built at runtime and cannot be analysed",
}


def check_column(name: str) -> dict[str, Any]:
    """`table.column`, or a bare column name if it is unambiguous."""
    columns = _static()["columns"]

    key = name.strip().lower()
    if key not in columns:
        matches = sorted(k for k in columns if k.split(".")[-1] == key)
        if not matches:
            near = sorted(k for k in columns if key in k)[:10]
            return {
                "found": False,
                "query": name,
                "did_you_mean": near,
                "note": "no such column in the model" + (" (see did_you_mean)" if near else ""),
            }
        if len(matches) > 1:
            return {
                "found": False,
                "query": name,
                "ambiguous": matches,
                "note": f"{len(matches)} tables have a column called {key!r} — qualify it as table.column",
            }
        key = matches[0]

    info = columns[key]
    out = {
        "found": True,
        "column": key,
        "verdict": info["verdict"],
        "means": _VERDICT_MEANING.get(info["verdict"], ""),
        "written_by": info["written_by"] or ["nothing in production"],
        "read_by": info["read_by"] or ["nothing in production"],
        "writers": info["writers"],
        "readers": info["readers"],
        "model_age": _age_note(),
    }

    # Reachable-but-unread. This is the distinction that made
    # distilled_sessions.taste_signals findable at all, so it is stated in
    # words rather than left as a field name to interpret.
    if info.get("star_only_in"):
        out["select_star_only"] = info["star_only_in"]
        out["careful"] = (
            f"Pulled into scope by a SELECT * in {', '.join(info['star_only_in'])} and then never "
            "keyed. Reachable is not read — this looks consumed at a glance and is not."
        )
    if info["verdict"] == "write_only":
        out["caveat"] = (
            "CANDIDATE, not proof — verify before removal. Reads arriving through a "
            "function argument are not tracked, so the collector under-reports reads."
        )
    return out


def check_table(name: str) -> dict[str, Any]:
    """Every column of a table with its verdict, plus deploy reachability."""
    static = _static()
    table = name.strip().lower()
    if table not in static["schema"]:
        # "Not found" is a poor answer for the most interesting case. A table
        # production code queries but no schema defines is not a typo — it is
        # the Pinterest failure mode, and saying so is the whole point.
        unreachable = (static.get("unreachable_tables") or {}).get(table)
        if unreachable:
            return {
                "found": False,
                "query": name,
                "exists_in_schema": False,
                "queried_by_production": f"{unreachable['file']}:{unreachable['line']}",
                "verdict": "unreachable",
                "means": (
                    "Production code queries this table and NOTHING creates it — not "
                    "schema.sql, not any migration, not application code. It would raise "
                    "'relation does not exist' the moment that path executed. Either the "
                    "table needs creating or the code that queries it is dead."
                ),
                "model_age": _age_note(),
            }
        return {
            "found": False,
            "query": name,
            "did_you_mean": sorted(t for t in static["schema"] if table in t)[:10],
        }

    cols = {k: v for k, v in static["columns"].items() if v.get("table", k.split(".")[0]) == table}
    by_verdict: dict[str, list[str]] = {}
    for key, info in sorted(cols.items()):
        by_verdict.setdefault(info["verdict"], []).append(key.split(".")[-1])

    return {
        "found": True,
        "table": table,
        "defined_in": static["schema"][table]["defined_in"],
        "column_count": len(cols),
        "by_verdict": by_verdict,
        "built_by_a_clean_deploy": table in set(static.get("fresh_db_tables") or []),
        "model_age": _age_note(),
    }


# --------------------------------------------------------------------------
# Functions
# --------------------------------------------------------------------------


def check_function(name: str) -> dict[str, Any]:
    """Is this function reachable, and from where?

    `orphan` means nothing references it ANYWHERE — not called, not passed as a
    callback, not imported. References are counted, not just calls, because
    `Depends(get_current_user)` is a real use and a call-only check reported 199
    orphans that were almost all wrong.
    """
    rows = {k: v for k, v in _load("functions.json").items() if k != "_format"}

    want = name.strip()
    matches = {k: v for k, v in rows.items() if k.rsplit("::", 1)[-1] == want or k == want}
    if not matches:
        near = sorted(k for k in rows if want.lower() in k.rsplit("::", 1)[-1].lower())[:10]
        return {"found": False, "query": name, "did_you_mean": near}

    return {
        "found": True,
        "query": name,
        "definitions": [_decode_function(key, row) for key, row in sorted(matches.items())],
        "model_age": _age_note(),
    }


_FUNCTION_MEANING = {
    "live": "referenced from production code, or an entrypoint",
    "nonprod_only": "reachable only from tests / the harness / scripts — not on the phone's path",
    "orphan": "nothing references it anywhere: not called, not passed, not imported",
}


def _decode_function(key: str, row: str) -> dict[str, Any]:
    verdict, layer, subsystem, line = [*row.split("|"), "", "", "", ""][:4]
    file = key.rsplit("::", 1)[0]
    return {
        "where": f"{file}:{line}",
        "verdict": verdict,
        "means": _FUNCTION_MEANING.get(verdict, ""),
        "layer": layer,
        "subsystem": subsystem or None,
    }


# --------------------------------------------------------------------------
# Findings
# --------------------------------------------------------------------------


def findings(kind: str = "all", limit: int = 40) -> dict[str, Any]:
    """Findings, filterable. `kind` is a class or a severity.

    Classes: derived-static | derived-driven | asserted.
    Severities: write-only | one-way | phantom | orphan | unreachable-table |
                schema | no-feedback | drop | cost | unexercised | design.
    """
    data = _findings()
    rows: list[dict] = []
    for bucket in ("derived_static", "derived_driven", "asserted"):
        rows.extend(data.get(bucket) or [])

    want = (kind or "all").strip().lower()
    if want not in ("", "all"):
        rows = [r for r in rows if r.get("class") == want or r.get("severity") == want]

    return {
        "kind": want or "all",
        "count": len(rows),
        "showing": min(len(rows), limit),
        "findings": rows[:limit],
        "classes": {
            "derived-static": "machine-found in the code; regenerates; trustworthy",
            "derived-driven": "observed in one captured run; an ABSENCE here is not evidence",
            "asserted": "human judgement, dated and owned; no analyser produces these",
        },
        "model_age": _age_note(),
    }


# --------------------------------------------------------------------------
# Status
# --------------------------------------------------------------------------


def model_status() -> dict[str, Any]:
    """Is the committed model still true of the code? Same check CI runs."""
    from services.sysmodel.generate import check

    ok, report = check(MODEL_DIR)
    static = _static() if (MODEL_DIR / "static.json").exists() else {"counts": {}}
    driven_age = None
    findings_data = _findings() if (MODEL_DIR / "findings.json").exists() else {}
    return {
        "current": ok,
        "report": report,
        "model_age": _age_note(),
        "counts": static.get("counts", {}),
        "findings": {k: len(v) for k, v in findings_data.items()},
        "driven_arc": driven_age,
        "artifact": str(MODEL_DIR / "index.html"),
        "how_to_refresh": "cd backend && python -m services.sysmodel.generate --static-only",
    }
