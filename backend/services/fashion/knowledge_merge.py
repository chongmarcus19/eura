"""Merge staged knowledge rules into the curated corpus — the knowledge-layer mirror
of brand_graph_merge.

The mart's fit rules live in entries.jsonl, the SAME curated file the coaching layer
reads (board #103). knowledge_staging.jsonl is a TRANSIENT intake buffer, not a live
source: Eura's rule sourcer (step B) proposes into it, this step lands the valid ones
into entries.jsonl, and they leave staging. This is the exact shape brand intake uses
(propose -> staging buffer -> merge_staging appends to brand_graph.jsonl -> open PR);
the mart loads only entries.jsonl, just as brand_graph.py loads only brand_graph.jsonl.

Like the brand merge, this is the ONE place automation appends to the curated file,
it backs up first, strips intake metadata, and leaves invalid/dup records in staging.
Getting them onto main + the editorial review is open_knowledge_pr's job (human-gated).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from services.mart.harness.mart_rules import _coerce_rule

_DATA = Path(__file__).parent / "data"
_STAGING = _DATA / "knowledge_staging.jsonl"
_ENTRIES = _DATA / "entries.jsonl"


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def _backup(path: Path) -> None:
    """Back up before we modify — git is the other net, this is belt."""
    if path.exists():
        path.with_suffix(path.suffix + ".bak").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")


def _strip_metadata(rec: dict[str, Any]) -> dict[str, Any]:
    """Drop intake/review metadata (any _-prefixed key, e.g. _review) so only the
    corpus-shaped entry lands. Unlike the brand merge we KEEP `confidence` — it's a
    real knowledge-entry field, not vetting metadata."""
    return {k: v for k, v in rec.items() if not k.startswith("_")}


def _readiness(rec: dict[str, Any]) -> tuple[str, str]:
    """Classify a staged rule: 'ready' | 'invalid'. A rule must carry a non-empty
    `rule` id and, if it has a mart_rule block, that block must coerce (valid cuts /
    gender scope / categories). Editorial quality is the human reviewers' call on the
    PR — this only guards the machine-usable fields, mirroring brand validate_entry."""
    rule_id = str(rec.get("rule") or "").strip()
    if not rule_id:
        return "invalid", "missing `rule` id"
    if "mart_rule" in rec and _coerce_rule(rec, staged=True) is None:
        return "invalid", "mart_rule block is malformed (bad categories/gender/cut)"
    return "ready", ""


def merge_knowledge_staging(
    staging_path: str | Path = _STAGING,
    entries_path: str | Path = _ENTRIES,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Append every valid, non-duplicate staged rule into entries.jsonl, leave
    invalid/dup behind in staging, back up entries first, strip intake metadata.
    Dedup key is the `rule` id (entries.jsonl's stable identifier). Returns a report."""
    staging_path, entries_path = Path(staging_path), Path(entries_path)
    staging = _read_jsonl(staging_path)
    existing = {str(r.get("rule", "")).strip().lower() for r in _read_jsonl(entries_path)}

    merged, kept = [], []
    report: dict[str, Any] = {"merged": [], "invalid": [], "dup": []}
    for rec in staging:
        rule_id = str(rec.get("rule", "")).strip().lower()
        if rule_id and rule_id in existing:
            report["dup"].append(rule_id)
            kept.append(rec)
            continue
        state, why = _readiness(rec)
        if state == "ready":
            merged.append(_strip_metadata(rec))
            report["merged"].append(rule_id)
            existing.add(rule_id)  # guard against intra-batch duplicate ids
        else:
            report["invalid"].append(f"{rule_id or '<no id>'} ({why})")
            kept.append(rec)

    if merged and not dry_run:
        _backup(entries_path)
        with entries_path.open("a", encoding="utf-8") as f:
            for rec in merged:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        _write_jsonl(staging_path, kept)

    report["dry_run"] = dry_run
    report["counts"] = {k: len(report[k]) for k in ("merged", "invalid", "dup")}
    return report
