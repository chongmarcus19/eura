"""brand_provenance — every brand in the curated graph says where it came from,
and whether a human has actually looked at it.

WHY THIS EXISTS (2026-07-23):
brand_graph.jsonl carried 18 fields and no provenance of any kind, so there was no way
to look at a row and tell whether a human vouched it or automation produced it. That is
exactly how f9a9192 put 74 unvouched brands into production for eight days: once they
were in the file they were indistinguishable from the curated ones. A brand that lands
unlabelled is permanently unvettable, so labelling at write time is the precondition
for sourcing new brands at all.

THE SHAPE — one `provenance` block per record, appended last so the curated content
above it reads unchanged:

    "provenance": {
      "source":    "unvetted",   # where the row came from (SOURCES below)
      "added_at":  "",           # ISO date automation wrote it; "" = unknown/pre-existing
      "vetted_by": "",           # human handle; NON-EMPTY IS THE VETTED FLAG
      "vetted_at": ""            # ISO date of that human pass
    }

TWO AXES, DELIBERATELY SEPARATE. `source` is ORIGIN (who produced the row);
`vetted_by`/`vetted_at` are the HUMAN PASS (who checked it, when). A row can be
auto_imported AND vetted — that is the normal end state for a sourced brand.

PROVENANCE IS NOT A CLASSIFIER. It never infers history. Every row that predates this
module backfills to `unvetted` — not "probably founder_authored because it's old", not
"auto_imported because it came in on PR #215". Wrongly stamping a row vouched is worse
than leaving all 105 unvetted, because the whole point is that Wahab and Marcus re-vet
them BY HAND. This module is the scaffolding for that pass, not a shortcut past it.

Read side (the vetting worklist — a CLI, not a UI; it is resumable because the state
lives in the file itself):

    cd backend && python -m services.fashion.brand_provenance             # progress summary
    cd backend && python -m services.fashion.brand_provenance --list      # slugs still to vet
    cd backend && python -m services.fashion.brand_provenance --vet uniqlo --by wahab
    cd backend && python -m services.fashion.brand_provenance --backfill  # stamp unstamped rows

CURATED-DATA GUARD: --backfill and --vet WRITE the guarded brand_graph.jsonl. Commit
that file only from a `brand-graph-update-*` branch (see the root CLAUDE.md); data
travels alone.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

_DATA = Path(__file__).resolve().parent / "data"
_GRAPH = _DATA / "brand_graph.jsonl"

# The provenance key on a graph record. Not underscore-prefixed on purpose: the merge
# tools treat leading-underscore keys as intake metadata to strip, and this must SURVIVE
# the write, not be cleaned off it.
FIELD = "provenance"

#: Where a row came from. `unvetted` means "origin not recorded" — the honest state for
#: every row that predates provenance, and the only value the backfill ever writes.
SOURCES: tuple[str, ...] = ("founder_authored", "auto_imported", "cc_generated", "unvetted")

UNVETTED = "unvetted"
FOUNDER = "founder_authored"

#: What the merge tools stamp when the caller doesn't say. Automation is the default
#: assumption because automation is what calls the merge tools.
DEFAULT_SOURCE = "auto_imported"


def _today() -> str:
    return date.today().isoformat()


def new_block(source: str = DEFAULT_SOURCE, *, added_at: str | None = None) -> dict[str, str]:
    """A fresh provenance block for a row being written now. Never pre-vetted — a human
    pass is recorded by mark_vetted, never by the code that writes the row."""
    if source not in SOURCES:
        raise ValueError(f"provenance source {source!r} not in {list(SOURCES)}")
    return {"source": source, "added_at": _today() if added_at is None else added_at, "vetted_by": "", "vetted_at": ""}


def block_of(record: dict[str, Any]) -> dict[str, Any]:
    """The record's provenance block, or {} if it has none."""
    blk = record.get(FIELD)
    return blk if isinstance(blk, dict) else {}


def source_of(record: dict[str, Any]) -> str:
    """The record's origin. A row with no (or a corrupt) block reads `unvetted` — an
    unlabelled row is treated as unvetted, never as vouched."""
    src = str(block_of(record).get("source", "")).strip()
    return src if src in SOURCES else UNVETTED


def is_vetted(record: dict[str, Any]) -> bool:
    """Has a human signed off on this row? `vetted_by` is the flag."""
    return bool(str(block_of(record).get("vetted_by", "")).strip())


def stamp(record: dict[str, Any], source: str = DEFAULT_SOURCE, *, added_at: str | None = None) -> dict[str, Any]:
    """Return a copy of `record` carrying a fresh provenance block (appended last).

    Authoritative: any provenance already on the record is REPLACED, so an intake
    record can't smuggle in a forged `founder_authored` or a fake vetting. The writer
    decides, not the payload."""
    out = {k: v for k, v in record.items() if k != FIELD}
    out[FIELD] = new_block(source, added_at=added_at)
    return out


def assert_stamped(record: dict[str, Any]) -> None:
    """Raise unless `record` carries a usable provenance block. The last gate before an
    append to the curated file — a brand physically cannot land unlabelled."""
    blk = block_of(record)
    slug = record.get("brand", "?")
    if not blk:
        raise ValueError(f"refusing to write brand {slug!r} with no {FIELD} block")
    if blk.get("source") not in SOURCES:
        raise ValueError(
            f"refusing to write brand {slug!r}: {FIELD}.source {blk.get('source')!r} not in {list(SOURCES)}"
        )


# --- file-level operations ------------------------------------------------------


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")


def _backup(path: Path) -> None:
    if path.exists():
        path.with_suffix(path.suffix + ".bak").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")


def backfill(graph_path: str | Path = _GRAPH, *, dry_run: bool = False) -> dict[str, Any]:
    """Give every row that has no provenance block one reading `unvetted`, with a BLANK
    `added_at` (we don't know when it landed, and we don't guess).

    Touches nothing else: rows that already carry a block are left exactly as they are,
    and no other field on any row is read or rewritten."""
    graph_path = Path(graph_path)
    records = _read_jsonl(graph_path)
    stamped: list[str] = []
    for rec in records:
        if block_of(rec):
            continue
        rec[FIELD] = {"source": UNVETTED, "added_at": "", "vetted_by": "", "vetted_at": ""}
        stamped.append(str(rec.get("brand", "?")))
    if stamped and not dry_run:
        _backup(graph_path)
        _write_jsonl(graph_path, records)
    return {"total": len(records), "stamped": len(stamped), "brands": stamped, "dry_run": dry_run}


def mark_vetted(
    slug: str,
    by: str,
    *,
    source: str | None = None,
    at: str | None = None,
    graph_path: str | Path = _GRAPH,
) -> dict[str, Any]:
    """Record that a human vetted this row: who, and when. This is the ONLY way a row
    becomes vetted — and it is what makes the 105-row pass resumable and auditable.

    `source` lets the vetter also state the row's true origin. A row still reading
    `unvetted` becomes `founder_authored` by default, because a founder who read it and
    kept it has vouched for it; pass `source` explicitly to say otherwise."""
    graph_path = Path(graph_path)
    if not by.strip():
        raise ValueError("a vetting record needs a human: pass `by`")
    if source is not None and source not in SOURCES:
        raise ValueError(f"provenance source {source!r} not in {list(SOURCES)}")

    records = _read_jsonl(graph_path)
    key = str(slug).strip().lower()
    idx = next((i for i, r in enumerate(records) if str(r.get("brand", "")).strip().lower() == key), None)
    if idx is None:
        return {"ok": False, "reason": f"{slug!r} not in the graph"}

    blk = dict(block_of(records[idx])) or {"added_at": ""}
    resolved = source or (FOUNDER if source_of(records[idx]) == UNVETTED else source_of(records[idx]))
    blk.update(
        {
            "source": resolved,
            "added_at": blk.get("added_at", ""),
            "vetted_by": by.strip(),
            "vetted_at": at or _today(),
        }
    )
    records[idx][FIELD] = blk
    _backup(graph_path)
    _write_jsonl(graph_path, records)
    return {"ok": True, "brand": key, "provenance": blk}


def report(graph_path: str | Path = _GRAPH) -> dict[str, Any]:
    """Progress of the human vetting pass: totals, counts by origin, and the worklist
    of slugs nobody has signed off on yet."""
    records = _read_jsonl(Path(graph_path))
    by_source: dict[str, int] = {s: 0 for s in SOURCES}
    pending: list[str] = []
    vetted: list[str] = []
    for rec in records:
        by_source[source_of(rec)] += 1
        (vetted if is_vetted(rec) else pending).append(str(rec.get("brand", "?")))
    return {
        "total": len(records),
        "vetted": len(vetted),
        "pending": len(pending),
        "unstamped": sum(1 for r in records if not block_of(r)),
        "by_source": by_source,
        "pending_brands": pending,
    }


# --- CLI ------------------------------------------------------------------------


def _arg(flag: str, argv: list[str]) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv and argv.index(flag) + 1 < len(argv) else None


def main() -> None:
    argv = sys.argv[1:]

    if "--backfill" in argv:
        res = backfill(dry_run="--dry-run" in argv)
        tag = "(dry-run) " if res["dry_run"] else ""
        print(f"{tag}backfill -- {res['stamped']}/{res['total']} rows stamped `{UNVETTED}`")
        return

    if "--vet" in argv:
        slug, by = _arg("--vet", argv), _arg("--by", argv)
        if not slug or not by:
            print("usage: --vet <slug> --by <human> [--source <source>]")
            sys.exit(2)
        res = mark_vetted(slug, by, source=_arg("--source", argv))
        print(json.dumps(res, ensure_ascii=False))
        sys.exit(0 if res.get("ok") else 1)

    rep = report()
    if "--list" in argv:
        for slug in rep["pending_brands"]:
            print(slug)
        return
    print(f"brand provenance -- {rep['vetted']}/{rep['total']} vetted | {rep['pending']} pending")
    if rep["unstamped"]:
        print(f"  {rep['unstamped']} rows carry NO provenance block (run --backfill)")
    for src, n in rep["by_source"].items():
        if n:
            print(f"  {src}: {n}")


if __name__ == "__main__":
    main()
