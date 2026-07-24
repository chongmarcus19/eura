"""Merge accepted staging entries into the curated brand graph.

The last mile of "Eura proposes, humans dispose": Eura staged candidates with blank
voice; Marcus authors the voice on the keepers and runs this to move them into
brand_graph.jsonl. The ONE place automation writes the curated file — and it's gated
entirely behind the human's authored-voice decision. This tool never invents voice.

Policy: ADD-ONLY. A brand whose `_review.recommendation` is 'add' (a vouch) requires
an authored `eura_take` before it merges; a 'watch' brand (a known staple Eura just
needs to recognize) merges with blank voice. Every record must also validate (schema)
and not already be in the graph.

PROVENANCE: because this is the one place automation writes the curated file, it is
also the one place a new brand gets LABELLED — every record is stamped (see
brand_provenance) on its way in, and assert_stamped is the last gate before the append.
A brand cannot land here unlabelled, which is what made the 74 unvouched brands of
f9a9192 indistinguishable from curated ones. Vetting is NOT recorded here: a row is
written unvetted, and only a human's mark_vetted ever says otherwise.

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
from services.fashion.brand_provenance import (
    DEFAULT_SOURCE,
    FOUNDER,
    assert_stamped,
    is_vetted,
    mark_vetted,
    source_of,
    stamp,
)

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


def _graph_ready(rec: dict[str, Any], source: str | None) -> dict[str, Any]:
    """Strip intake metadata and stamp provenance — the exact shape that lands in the
    curated file. `source` overrides the label; without one, a record carrying a
    human-authored `user_take` is founder_authored (a person wrote that text) and
    everything else is DEFAULT_SOURCE. That is an observation about THIS record at
    write time, not an inference about history."""
    if source is None:
        source = FOUNDER if str(rec.get("user_take", "")).strip() else DEFAULT_SOURCE
    return stamp(_strip_metadata(rec), source)


def _readiness(rec: dict[str, Any]) -> tuple[str, str]:
    """Classify a staging record: 'ready' | 'invalid'. Vouching is now a SEPARATE
    human-initiated action (vouch_brand), so a valid record always merges as KNOWN
    (blank voice ok) — Eura's add/watch tag no longer gates the merge."""
    res = validate_entry(rec)
    if res["errors"]:
        return "invalid", "; ".join(res["errors"])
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


def _backup(path: Path) -> None:
    """Back up a file before we modify it — git is the other net, this is belt."""
    if path.exists():
        path.with_suffix(path.suffix + ".bak").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")


def find_in_graph(slug: str, graph_path: str | Path = _GRAPH) -> dict[str, Any] | None:
    """Return the curated graph record for a slug, or None."""
    key = str(slug).strip().lower()
    return next((r for r in _read_jsonl(Path(graph_path)) if str(r.get("brand", "")).strip().lower() == key), None)


def merge_staging(
    staging_path: str | Path = _STAGING,
    graph_path: str | Path = _GRAPH,
    *,
    dry_run: bool = False,
    source: str | None = None,
) -> dict[str, Any]:
    """Move every valid, non-duplicate staging record into the graph as KNOWN
    coverage (blank voice ok — vouching is separate). Leaves invalid/dup behind,
    backs up the graph, strips vetting metadata, stamps provenance (`source` labels
    the whole batch; None labels per record). Returns a categorized report."""
    staging_path, graph_path = Path(staging_path), Path(graph_path)
    staging = _read_jsonl(staging_path)
    existing = _existing_slugs(graph_path)

    merged, kept = [], []
    report: dict[str, Any] = {"merged": [], "invalid": [], "dup": []}
    for rec in staging:
        slug = str(rec.get("brand", "")).strip().lower()
        if slug in existing:
            report["dup"].append(slug)
            kept.append(rec)
            continue
        state, why = _readiness(rec)
        if state == "ready":
            merged.append(_graph_ready(rec, source))
            report["merged"].append(slug)
            existing.add(slug)  # guard against intra-batch duplicate slugs
        else:
            report["invalid"].append(f"{slug} ({why})")
            kept.append(rec)

    if merged and not dry_run:
        for rec in merged:
            assert_stamped(rec)  # last gate: nothing lands in the curated file unlabelled
        _backup(graph_path)
        with graph_path.open("a", encoding="utf-8") as f:
            for rec in merged:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        _write_jsonl(staging_path, kept)

    report["dry_run"] = dry_run
    report["counts"] = {k: len(report[k]) for k in ("merged", "invalid", "dup")}
    return report


def vouch_staged(
    slug: str,
    user_take: str,
    *,
    staging_path: str | Path = _STAGING,
    graph_path: str | Path = _GRAPH,
) -> dict[str, Any]:
    """Add YOUR user_take to a staged brand (Case B) and merge it (carrying both
    Eura's eura_take and your user_take). Returns {'error': ...} if the slug isn't in
    staging, so the caller can fall through to the brand-new path."""
    staging_path = Path(staging_path)
    staging = _read_jsonl(staging_path)
    target = next((r for r in staging if str(r.get("brand", "")).strip().lower() == slug.strip().lower()), None)
    if target is None:
        return {"error": f"no staging record for {slug!r}"}
    if user_take.strip():
        target["user_take"] = user_take
    _write_jsonl(staging_path, staging)  # persist the user_take first

    report = merge_staging(staging_path, graph_path)
    if slug.strip().lower() in report["merged"]:
        return {"ok": True, "merged": slug, "case": "staging_merge", "report": report["counts"]}
    detail = next((x for k in ("invalid", "dup") for x in report[k] if x.startswith(slug)), "not ready")
    return {"ok": False, "brand": slug, "reason": detail, "report": report["counts"]}


def add_user_take(
    slug: str,
    user_take: str,
    *,
    graph_path: str | Path = _GRAPH,
    force: bool = False,
    vetted_by: str = "",
) -> dict[str, Any]:
    """Add YOUR (developer) take to a brand already in the graph (Case A). user_take
    is your personal POV — separate from eura_take (Eura's own opinion), which we
    never touch here. No-clobber: refuses to overwrite an existing user_take unless
    force=True. Backs the file up, rewrites only the matched record.

    Pass `vetted_by` to also record this as a human vetting pass on the row — writing
    your own POV onto a brand IS looking at it, and that is worth capturing while
    you're here. Omitted, the row's vetted state is left untouched."""
    graph_path = Path(graph_path)
    records = _read_jsonl(graph_path)
    key = str(slug).strip().lower()
    idx = next((i for i, r in enumerate(records) if str(r.get("brand", "")).strip().lower() == key), None)
    if idx is None:
        return {"ok": False, "reason": f"{slug!r} not in the graph"}
    if not user_take.strip():
        return {"ok": False, "reason": "a vouch needs a user_take (your POV)"}
    if str(records[idx].get("user_take", "")).strip() and not force:
        return {"ok": False, "reason": f"{slug!r} already has a user_take — pass force=True to overwrite"}
    _backup(graph_path)
    records[idx]["user_take"] = user_take
    _write_jsonl(graph_path, records)
    if vetted_by.strip():
        mark_vetted(key, vetted_by, graph_path=graph_path)
    return {"ok": True, "vouched": key, "case": "graph_update"}


def merge_record(rec: dict[str, Any], *, graph_path: str | Path = _GRAPH, source: str | None = None) -> dict[str, Any]:
    """Validate + dedup + strip + stamp + APPEND one ready record to the graph (Case C:
    a brand vouched straight in, never staged). Backs up the graph first."""
    graph_path = Path(graph_path)
    res = validate_entry(rec)
    if res["errors"]:
        return {"ok": False, "reason": "; ".join(res["errors"])}
    slug = str(rec.get("brand", "")).strip().lower()
    if slug in _existing_slugs(graph_path):
        return {"ok": False, "reason": f"{slug!r} already in the graph"}
    entry = _graph_ready(rec, source)
    assert_stamped(entry)  # last gate: nothing lands in the curated file unlabelled
    _backup(graph_path)
    with graph_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return {"ok": True, "merged": slug, "case": "new_merge"}


def stage_report(report: dict[str, Any], *, staging_path: str | Path = _STAGING) -> dict[str, Any]:
    """Write a vet report's keepers (NEW + is_real) to the staging buffer, each
    carrying EURA'S OWN take (she generates it when she vets) plus a `_review` block
    for triage. user_take stays blank — that's yours to add later. Deduped against
    what's already staged. Candidates land in STAGING, never the graph."""
    from services.fashion.brand_graph_intake import to_staging_record

    staging_path = Path(staging_path)
    existing = _read_jsonl(staging_path)
    seen = {str(r.get("brand", "")).strip().lower() for r in existing}
    added: list[str] = []
    for r in report.get("rows", []):
        if r.get("status") != "NEW":
            continue
        j = r.get("judgment") or {}
        if not j.get("is_real"):
            continue
        c = r.get("candidate", {})
        slug = str(c.get("brand", "")).strip().lower()
        if not slug or slug in seen:
            continue
        rec = to_staging_record(c)
        rec["eura_take"] = j.get("eura_take", "")  # Eura's own opinion, generated at sourcing
        rec["_review"] = {
            "recommendation": j.get("recommendation"),  # add/watch — a hint only
            "editorial_sources": c.get("editorial_sources"),
            "sources": (c.get("sources") or [])[:3],
            "needs_deep_check": c.get("needs_deep_check", False),
        }
        existing.append(rec)
        seen.add(slug)
        added.append(slug)
    if added:
        _write_jsonl(staging_path, existing)
    return {"staged": len(added), "brands": added}


def list_brands(*, graph_path: str | Path = _GRAPH) -> list[dict[str, Any]]:
    """The names of brands in the graph, so you can pick one to add your take to.
    Flags whether each already has YOUR user_take (so you know what's left to vouch)
    and a one-line `tier` for context. Eura's eura_take is on every brand (she vets
    them) — this list is about where YOUR POV is or isn't.

    Also carries each row's provenance `source` and whether a human has vetted it, so
    the same listing drives the by-hand vetting pass (see brand_provenance)."""
    out: list[dict[str, Any]] = []
    for rec in _read_jsonl(Path(graph_path)):
        out.append(
            {
                "brand": rec.get("brand"),
                "full_name": rec.get("full_name"),
                "tier": rec.get("tier"),
                "has_user_take": bool(str(rec.get("user_take", "")).strip()),
                "provenance": source_of(rec),
                "vetted": is_vetted(rec),
            }
        )
    return out


def main() -> None:
    dry = "--dry-run" in sys.argv
    report = merge_staging(dry_run=dry)
    c = report["counts"]
    tag = "(dry-run) " if dry else ""
    print(f"{tag}merge -- merged {c['merged']} | invalid {c['invalid']} | dup {c['dup']}")
    if report["merged"]:
        print(f"  merged: {report['merged']}")
    for label in ("invalid", "dup"):
        for item in report[label]:
            print(f"  [{label}] {item}")


if __name__ == "__main__":
    main()
