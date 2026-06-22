"""Merge approved edge proposals INTO the curated brand graph (in place).

The last mile of the edge-normalization flow (CD #118): brand_edge_intake staged
three-direction edges (+ rich block for base-only brands) to brand_edge_staging.jsonl;
Marcus scans the X->Y table and edits/keeps rows; this folds the approved rows onto the
MATCHING existing brand records and normalizes every entry to one uniform shape. The
result is the local brand_graph.jsonl that open_brand_pr() pushes onto the open
brand-graph PR (#215), updating it in place.

Unlike brand_graph_merge (which APPENDS new brands), this UPDATES existing brands:
  - aspiration_alternatives / budget_alternatives / adjacencies <- set from the staged
    record (which already preserved the curator's existing edges + unioned adjacencies).
  - audience / vibe_sentence / avoid_for <- filled ONLY when the brand is currently
    missing them (never clobbers authored content); never touches eura_take/quality_note.
Then every entry is normalized (brand_graph_normalize) so all 104 share the key set.

Human-gated, backed up, validated. Edges to unknown slugs never reach here (intake
validated against the roster), and a staged brand with no graph match is reported.

CLI:
  cd backend && python -m services.fashion.brand_edge_merge --dry-run   # preview
  cd backend && python -m services.fashion.brand_edge_merge             # apply
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from services.fashion.brand_graph_normalize import normalize_entry
from services.fashion.brand_graph_schema import validate_entry

_DATA = Path(__file__).parent / "data"
_EDGE_STAGING = _DATA / "brand_edge_staging.jsonl"
_GRAPH = _DATA / "brand_graph.jsonl"

_EDGE_FIELDS = ("aspiration_alternatives", "budget_alternatives", "adjacencies")
_FILL_IF_EMPTY = ("audience", "vibe_sentence", "avoid_for")  # never clobber authored content


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")


def _backup(path: Path) -> None:
    if path.exists():
        path.with_suffix(path.suffix + ".bak").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")


def apply_edges(entry: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    """Return `entry` with the staged edges set and missing rich fields filled. Pure."""
    out = dict(entry)
    for f in _EDGE_FIELDS:
        if f in rec:
            out[f] = list(rec.get(f) or [])
    for f in _FILL_IF_EMPTY:
        if rec.get(f) and not out.get(f):  # fill only when the brand lacks it
            out[f] = rec[f]
    return out


def merge_edges(
    staging_path: str | Path = _EDGE_STAGING,
    graph_path: str | Path = _GRAPH,
    *,
    dry_run: bool = False,
    normalize: bool = True,
) -> dict[str, Any]:
    """Fold every approved edge record onto its matching graph brand, then normalize the
    whole file to one uniform shape. Backs up the graph. Returns a categorized report:
    updated / not_found / invalid (a merge that would break schema validation is skipped
    so a bad row can never corrupt the curated file)."""
    staging_path, graph_path = Path(staging_path), Path(graph_path)
    staging = _read_jsonl(staging_path)
    graph = _read_jsonl(graph_path)
    by_slug = {str(r.get("brand", "")).strip().lower(): i for i, r in enumerate(graph)}

    report: dict[str, Any] = {"updated": [], "not_found": [], "invalid": []}
    for rec in staging:
        slug = str(rec.get("brand", "")).strip().lower()
        idx = by_slug.get(slug)
        if idx is None:
            report["not_found"].append(slug)
            continue
        merged = apply_edges(graph[idx], rec)
        res = validate_entry(merged)
        if res["errors"]:
            report["invalid"].append(f"{slug} ({'; '.join(res['errors'])})")
            continue
        graph[idx] = merged
        report["updated"].append(slug)

    if normalize:
        graph = [normalize_entry(e) for e in graph]

    if (report["updated"] or normalize) and not dry_run:
        _backup(graph_path)
        _write_jsonl(graph_path, graph)

    report["dry_run"] = dry_run
    report["normalized"] = normalize
    report["counts"] = {k: len(report[k]) for k in ("updated", "not_found", "invalid")}
    return report


def main() -> None:
    dry = "--dry-run" in sys.argv
    report = merge_edges(dry_run=dry)
    print(json.dumps({k: report[k] for k in ("counts", "not_found", "invalid", "dry_run")}, indent=2))
    if not dry:
        print(f"graph updated + normalized -> {_GRAPH}")
        print("next: open_brand_pr() to push onto the brand-graph PR (#215)")


if __name__ == "__main__":
    main()
