"""Merge accepted staging entries into the curated brand graph.

The last mile of "Eura proposes, humans dispose": Eura staged candidates with blank
voice; Marcus authors the voice on the keepers and runs this to move them into
brand_graph.jsonl. The ONE place automation writes the curated file — and it's gated
entirely behind the human's authored-voice decision. This tool never invents voice.

Policy: ADD-ONLY. A brand whose `_review.recommendation` is 'add' (a vouch) requires
an authored `eura_take` before it merges; a 'watch' brand (a known staple Eura just
needs to recognize) merges with blank voice. Every record must also validate (schema)
and not already be in the graph.

  merge_staging()  batch: move every ready record; leave pending/invalid/dup behind.
  accept_brand()   one record: author its voice, then merge just it.

CLI:
  cd backend && python -m services.fashion.brand_graph_merge            # merge ready
  cd backend && python -m services.fashion.brand_graph_merge --dry-run  # preview only
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from services.fashion.brand_graph_schema import validate_entry

_DATA = Path(__file__).parent / "data"
_STAGING = _DATA / "brand_graph_staging.jsonl"
_GRAPH = _DATA / "brand_graph.jsonl"

# Intake/vetting metadata that must NOT land in the curated graph.
_DROP_KEYS = frozenset(
    {"_review", "editorial_sources", "sources", "grounded", "needs_deep_check", "confidence", "source_why"}
)


def _strip_metadata(rec: dict[str, Any]) -> dict[str, Any]:
    """Return the record with intake/vetting metadata removed (graph-shaped only)."""
    return {k: v for k, v in rec.items() if k not in _DROP_KEYS}


def _recommendation(rec: dict[str, Any]) -> str:
    review = rec.get("_review") or {}
    return str(review.get("recommendation", "watch")).strip().lower()


def _readiness(rec: dict[str, Any]) -> tuple[str, str]:
    """Classify a staging record: 'ready' | 'pending' | 'invalid'. Add-only policy:
    an 'add' brand needs an authored eura_take; 'watch' merges with blank voice."""
    res = validate_entry(rec)
    if res["errors"]:
        return "invalid", "; ".join(res["errors"])
    if _recommendation(rec) == "add" and not str(rec.get("eura_take", "")).strip():
        return "pending", "vouch ('add') awaiting eura_take"
    return "ready", ""


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def _existing_slugs(graph_path: Path) -> set[str]:
    return {str(r.get("brand", "")).strip().lower() for r in _read_jsonl(graph_path)}


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def merge_staging(
    staging_path: str | Path = _STAGING,
    graph_path: str | Path = _GRAPH,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Move every ready staging record into the graph; leave the rest in staging.

    Ready = valid + not a duplicate + (vouch has eura_take). Backs up the graph
    before writing. Returns a report categorizing every record."""
    staging_path, graph_path = Path(staging_path), Path(graph_path)
    staging = _read_jsonl(staging_path)
    existing = _existing_slugs(graph_path)

    merged, kept = [], []
    report: dict[str, list[str]] = {"merged": [], "pending": [], "invalid": [], "dup": []}
    for rec in staging:
        slug = str(rec.get("brand", "")).strip().lower()
        if slug in existing:
            report["dup"].append(slug)
            kept.append(rec)
            continue
        state, why = _readiness(rec)
        if state == "ready":
            merged.append(_strip_metadata(rec))
            report["merged"].append(slug)
            existing.add(slug)  # guard against intra-batch duplicate slugs
        else:
            report["pending" if state == "pending" else "invalid"].append(f"{slug} ({why})")
            kept.append(rec)

    if merged and not dry_run:
        if graph_path.exists():  # backup before touching the curated file
            graph_path.with_suffix(graph_path.suffix + ".bak").write_text(
                graph_path.read_text(encoding="utf-8"), encoding="utf-8"
            )
        with graph_path.open("a", encoding="utf-8") as f:
            for rec in merged:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        _write_jsonl(staging_path, kept)

    report["dry_run"] = dry_run
    report["counts"] = {k: len(report[k]) for k in ("merged", "pending", "invalid", "dup")}
    return report


def accept_brand(
    slug: str,
    eura_take: str = "",
    quality_note: str = "",
    *,
    staging_path: str | Path = _STAGING,
    graph_path: str | Path = _GRAPH,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Author the voice on ONE staging record (by slug) and merge just it. Returns
    the merge result for that brand, or an error if it isn't ready."""
    staging_path = Path(staging_path)
    staging = _read_jsonl(staging_path)
    target = next((r for r in staging if str(r.get("brand", "")).strip().lower() == slug.strip().lower()), None)
    if target is None:
        return {"error": f"no staging record for {slug!r}"}
    if eura_take:
        target["eura_take"] = eura_take
    if quality_note:
        target["quality_note"] = quality_note
    if overrides:
        target.update(overrides)
    _write_jsonl(staging_path, staging)  # persist the authored voice first

    report = merge_staging(staging_path, graph_path)
    if slug.strip().lower() in report["merged"]:
        return {"ok": True, "merged": slug, "report": report["counts"]}
    detail = next((x for k in ("pending", "invalid", "dup") for x in report[k] if x.startswith(slug)), "not ready")
    return {"ok": False, "brand": slug, "reason": detail, "report": report["counts"]}


def stage_report(report: dict[str, Any], *, staging_path: str | Path = _STAGING) -> dict[str, Any]:
    """Write a vet report's keepers (NEW + is_real + add/watch) to the staging
    buffer with a `_review` block (sources / eura_view) for fast human triage.
    Deduped against what's already staged. This is what 'make entries for them'
    does — candidates land in STAGING, never the graph."""
    from services.fashion.brand_graph_intake import to_staging_record

    staging_path = Path(staging_path)
    existing = _read_jsonl(staging_path)
    seen = {str(r.get("brand", "")).strip().lower() for r in existing}
    added: list[str] = []
    for r in report.get("rows", []):
        if r.get("status") != "NEW":
            continue
        j = r.get("judgment") or {}
        if not (j.get("is_real") and j.get("recommendation") in ("add", "watch")):
            continue
        c = r.get("candidate", {})
        slug = str(c.get("brand", "")).strip().lower()
        if not slug or slug in seen:
            continue
        rec = to_staging_record(c)
        rec["_review"] = {
            "recommendation": j.get("recommendation"),
            "editorial_sources": c.get("editorial_sources"),
            "sources": (c.get("sources") or [])[:3],
            "eura_view": j.get("eura_view"),
            "needs_deep_check": c.get("needs_deep_check", False),
        }
        existing.append(rec)
        seen.add(slug)
        added.append(slug)
    if added:
        _write_jsonl(staging_path, existing)
    return {"staged": len(added), "brands": added}


def list_pending_vouches(*, staging_path: str | Path = _STAGING) -> list[dict[str, Any]]:
    """The 'add' brands awaiting an eura_take, each with the grounded context
    (sources + Eura's hedged view) so you author from real info, not blind. Drives
    the 'Eura asks you each vouch' loop."""
    out: list[dict[str, Any]] = []
    for rec in _read_jsonl(Path(staging_path)):
        if _recommendation(rec) != "add" or str(rec.get("eura_take", "")).strip():
            continue
        review = rec.get("_review") or {}
        out.append(
            {
                "brand": rec.get("brand"),
                "full_name": rec.get("full_name"),
                "tier": rec.get("tier"),
                "price_range": rec.get("price_range"),
                "best_categories": rec.get("best_categories"),
                "editorial_sources": review.get("editorial_sources"),
                "sources": review.get("sources", []),
                "eura_view": review.get("eura_view"),
            }
        )
    return out


def main() -> None:
    dry = "--dry-run" in sys.argv
    report = merge_staging(dry_run=dry)
    c = report["counts"]
    tag = "(dry-run) " if dry else ""
    print(f"{tag}merge -- merged {c['merged']} | pending {c['pending']} | invalid {c['invalid']} | dup {c['dup']}")
    if report["merged"]:
        print(f"  merged: {report['merged']}")
    for label in ("pending", "invalid", "dup"):
        for item in report[label]:
            print(f"  [{label}] {item}")


if __name__ == "__main__":
    main()
