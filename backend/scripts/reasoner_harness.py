#!/usr/bin/env python3
"""Read persisted VerdictArtifacts — build order Step 3. NEVER parses prose.

Two views, both read the JSONB artifact straight out of the table:
  --view labels : the §7 label-schema mapping — every artifact rendered as the 10 founder-label
                  columns, so each labeled photo is a scored pair on day one. This is the primary
                  v1 deliverable; Step 4 joins the founder labels and scores.
  --view narration : A3/059 — of the reads a turn TRIED to voice, how many landed. The column has
                  had a wirer and an index since #616/#618 and no reader until now.
  --view ab     : the multi-profile A/B slice — one outfit (session_id, turn_index) across its N
                  runs/profiles, with disposition + top fix as SEPARATE columns. Falls out of
                  reading the artifact for free (build the harness first and you build a prose
                  parser you then throw away).

Usage (from backend/):
  python -m scripts.reasoner_harness --view labels --format csv
  python -m scripts.reasoner_harness --view labels --endpoint outfit_photo --out ../evals/reasoner/labels.jsonl
  python -m scripts.reasoner_harness --view ab
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.reasoner import read_artifacts

# §7 LABEL-SCHEMA MAPPING — founder label column <- artifact field.
_LABEL_COLUMNS = [
    "verdict",
    "what_breaks",
    "whats_carrying_it",
    "direction_read",
    "read_confidence",
    "occasion_read",
    "proportion_note",
    "taste_directions",
    "fix",
]


def _get(d: Any, *path: str, default: Any = None) -> Any:
    cur = d
    for key in path:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(key)
    return cur if cur is not None else default


def label_view(artifact: dict[str, Any]) -> dict[str, Any]:
    """Map one artifact onto the founder label columns (§7). Pure dict reads, no prose parsing."""
    breaks = _get(artifact, "verdict_block", "breaks", default=[]) or []
    what_breaks = (
        "; ".join(f"[{b.get('severity')}] {b.get('mechanic')}: {b.get('what')}" for b in breaks)
        if breaks
        else "nothing significant"
    )
    fixes = _get(artifact, "fit_block", "fixes", default=[]) or []
    fix = " | ".join(f"{f.get('rank')}. {f.get('fix')}" for f in fixes) if fixes else ""
    aesthetic = _get(artifact, "verdict_block", "aesthetic", default=[]) or []
    return {
        "session_id": artifact.get("session_id"),
        "turn_index": artifact.get("turn_index"),
        "artifact_id": artifact.get("artifact_id"),
        "endpoint": artifact.get("endpoint"),
        "prompt_version": None,  # filled from the row below if present
        # §7 mapping:
        "verdict": _get(artifact, "derived", "disposition"),
        "what_breaks": what_breaks,
        "whats_carrying_it": _get(artifact, "verdict_block", "whats_carrying_it"),
        "direction_read": _get(artifact, "verdict_block", "direction_read"),
        "read_confidence": _get(artifact, "perception", "framing", "read_confidence"),
        "occasion_read": _get(artifact, "verdict_block", "occasion_read"),
        "proportion_note": _get(artifact, "verdict_block", "mechanics", "proportion", "assessment"),
        "taste_directions": ", ".join(aesthetic),
        "fix": fix,
        # diagnostics that make the instrument self-explaining:
        "aesthetic_note": _get(artifact, "verdict_block", "aesthetic_note"),
        "diet_clean": not _get(artifact, "diet_audit", "taste_in_verdict_room", default=False),
        "b_knowledge_fired": len(_get(artifact, "verdict_block", "knowledge_fired", default=[]) or []),
        "b_knowledge_considered": _get(artifact, "verdict_block", "knowledge_considered"),
        "b_min_score": _get(artifact, "verdict_block", "min_score_applied"),
        "c_knowledge_fired": len(_get(artifact, "fit_block", "knowledge_fired", default=[]) or []),
    }


def _top_fix(artifact: dict[str, Any]) -> str:
    fixes = _get(artifact, "fit_block", "fixes", default=[]) or []
    if fixes:
        return str(fixes[0].get("fix", ""))
    return _get(artifact, "fit_block", "enhancement", default="") or ""


def ab_slice(artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group by (session_id, turn_index); verdict + top fix as separate columns per run/profile."""
    groups: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
    for a in artifacts:
        groups.setdefault((a.get("session_id"), a.get("turn_index")), []).append(a)
    out: list[dict[str, Any]] = []
    for (session_id, turn_index), items in sorted(groups.items(), key=lambda kv: str(kv[0])):
        row: dict[str, Any] = {"session_id": session_id, "turn_index": turn_index, "runs": len(items)}
        for i, a in enumerate(items, start=1):
            row[f"disposition_{i}"] = _get(a, "derived", "disposition")
            row[f"top_fix_{i}"] = _top_fix(a)
        out.append(row)
    return out


def _emit(rows: list[dict[str, Any]], fmt: str, out: str | None) -> None:
    if fmt == "json":
        text = json.dumps(rows, indent=2, ensure_ascii=False)
    elif fmt == "jsonl":
        text = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    else:  # csv
        if not rows:
            text = ""
        else:
            cols = list({k for r in rows for k in r})
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=cols)
            writer.writeheader()
            writer.writerows(rows)
            text = buf.getvalue()
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(text, encoding="utf-8")
        print(f"wrote {len(rows)} rows -> {out}")
    else:
        print(text)


def narration_view(artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """WAS THE READ EVER SPOKEN? — migration 059's own stated query, finally implemented.

    059 added read_narrated, persistence.mark_read_narrated wires it from five call sites, and a
    partial index exists for exactly this question: "of the reads we computed, how many were ever
    spoken?" Nothing read it. A column with a wirer, an index and no reader is a measurement nobody
    is taking — and it is the number that says whether the reasoner reaches users at all. A pipeline
    that computes a considered read and never voices it looks identical, in every other metric, to
    one that works.

    THE THREE STATES ARE REPORTED SEPARATELY, because #618 ruled they must not be collapsed:
      True  — voiced to the user as the rating.
      False — a turn TRIED and it did not land (narration failed, photo superseded, fork declined).
      None  — nobody ever asked; no compatible turn came. This is the common case, and folding it
              into False would make the True/False ratio a statement about a biased subset.

    So the rate is True / (True + False): of the turns that tried, how many landed. The None count
    is reported beside it as context, never inside it.
    """
    rows = [
        {
            "artifact_id": a.get("artifact_id"),
            "created_ts": a.get("created_ts"),
            "user_id": a.get("user_id"),
            "endpoint": a.get("endpoint"),
            "disposition": (a.get("derived") or {}).get("disposition"),
            "read_narrated": a.get("read_narrated"),
            "schema_version": a.get("schema_version"),
        }
        for a in artifacts
    ]
    tried = [r for r in rows if r["read_narrated"] is not None]
    landed = [r for r in tried if r["read_narrated"] is True]
    rate = f"{len(landed)}/{len(tried)}" if tried else "0/0"
    print(
        f"# read_narrated: {rate} of the reads a turn TRIED to voice actually landed "
        f"({len(rows) - len(tried)} more were never asked for)"
    )
    return rows


def main() -> int:
    p = argparse.ArgumentParser(description="Read persisted VerdictArtifacts (never parses prose).")
    p.add_argument("--view", choices=["labels", "ab", "narration"], default="labels")
    p.add_argument("--endpoint", default=None, help="filter: outfit_photo | taste_fit")
    p.add_argument("--session-id", default=None)
    p.add_argument("--prompt-version", default=None)
    p.add_argument("--format", choices=["csv", "json", "jsonl"], default="csv")
    p.add_argument("--out", default=None, help="write to this path instead of stdout")
    p.add_argument("--all-runs", action="store_true", help="include every run (default: latest per turn)")
    p.add_argument("--env", default=None, help="path to a .env with DB creds (if not already in the environment)")
    args = p.parse_args()

    if args.env:
        import os

        for line in Path(args.env).read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k, v.strip().strip('"').strip("'"))

    artifacts = read_artifacts(
        endpoint=args.endpoint,
        session_id=args.session_id,
        prompt_version=args.prompt_version,
        latest_per_turn=not args.all_runs and args.view == "labels",
    )
    if args.view == "labels":
        rows = [label_view(a) for a in artifacts]
    elif args.view == "narration":
        rows = narration_view(artifacts)
    else:
        rows = ab_slice(artifacts)
    _emit(rows, args.format, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
