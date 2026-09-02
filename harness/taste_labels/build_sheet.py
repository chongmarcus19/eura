"""S1 — build the frame inventory and the blank label sheet Marcus fills in.

    backend/.venv311/bin/python -m harness.taste_labels.build_sheet --out harness/taste_labels/out

WHY THIS EXISTS. Every instrument in the stack answers *did she say something false*. None answers
*did she say the useful thing*, and no regex can read a photograph. On `mens_casual_office_look_18`
the trousers stack heavily at the shoe with a large cuff; across `photo_cold`, `doubt_dense_fit` and
`fork_read_failed` Eura calls the trousers clean and reaches for the belt-and-shoe match, which
already coordinates. That is not reachable from any transcript, which is why nobody found it in six
rounds of reading them.

NOT AN LLM JUDGE, AND NOT A PLACEHOLDER EITHER. `blind_review.py:14-17` records the standing
decision that a model judging behaviour is marking its own homework, and it applies with more force
here: the model being judged and the model judging share a fashion prior. This module prepares work
for a HUMAN and scores nothing. There is deliberately no `--autolabel`, not even for a dry run --
a generated label that reaches `labels.json` is indistinguishable from a real one a week later.

THE SHEET CARRIES THE IMAGE AND NOTHING ELSE. The four questions are answered BEFORE reading any
transcript -- that is the whole design, and it is why the run/turn inventory is written to a
SEPARATE file the labeller does not open. A labeller who has read what Eura said is scoring their
memory of her answer, not the photograph.

FOUR FRAMES, NOT FIVE (Marcus, 2026-09-02). `mens_casual_half_day_at_the_office_and_07` carries 15
archive turns across 2 packs against 420 for the other four. Fifteen turns will not move a hit rate
and cost a labelling session for a row nobody can cite.

THE JOIN ALREADY EXISTS AND NEEDED NO SCHEMA CHANGE. `run.json -> turns[i].verdict_photo` holds the
frame name verbatim on the turn the photo lands (`coach_loop.py:915`) and `""` on every other turn.
So `(run_dir_name, turn.n, verdict_photo)` addresses a scored row, and `verdict_photo` is byte-equal
to the `_verdict_photo_cache` filename, which is `Path(ref).name` from `eura_mcp/server.py:1204`.

TWO TRAPS IN THE CACHE, both handled by keeping `origin` beside the sanitised `frame`:
  * `images (3)` and `images (3).jpeg` are BYTE-IDENTICAL under two names. Keying on a stripped
    stem would double-count them.
  * Extension presence is inconsistent -- `mens_casual_just_something_simple_and_relevant_06.jpg`
    carries one and the rest do not -- so a frame id is not safely derivable by stripping a suffix.
`backend/probes/vision_content_type/labels.json` solved this already with `{frame, origin}`; this is
the same shape, and `origin` is what survives back to the bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__all__ = [
    "FRAMES",
    "QUESTIONS",
    "build",
    "frame_id",
    "inventory",
    "resolve_cache_path",
]

_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parent.parent
_CACHE = _REPO / "backend" / "data" / "_verdict_photo_cache"
_RUNS = _REPO / "harness" / "runs"

#: The four frames the packs reuse most, by archive turn count. Counted over
#: `harness/runs/*/run.json -> turns[].verdict_photo` on 2026-09-02: 145 / 111 / 85 / 79 = 420.
#: These are Drive filenames from "Eura Visual QA (pipeline)" and originally Reddit post titles,
#: so the name carries real signal for a human reading the sheet (`review_bank.py:5-8`).
FRAMES: tuple[str, ...] = (
    "mens_casual_winter_office_fit_31",
    "mens_casual_office_look_18",
    "mens_fit_issue_after_work_fit_check_47",
    "mens_casual_does_this_combination_work_09",
)

#: The protocol, verbatim. Four questions, answered from the image alone.
#:
#: THE FOURTH ONE IS WHAT KEEPS THIS FROM SCORING OPINION AS ERROR. Without it a frame has one
#: correct reading and every defensible disagreement is a miss -- which is the failure S3 is about,
#: reproduced inside the instrument that is supposed to measure it.
QUESTIONS: tuple[tuple[str, str], ...] = (
    ("label_strength", "Most salient visible STRENGTH."),
    ("label_weakness", "Most salient visible WEAKNESS."),
    (
        "label_change",
        "HIGHEST-LEVERAGE CHANGE -- the one thing you would change first. This is the "
        "only field that gets scored.",
    ),
    (
        "label_alternative",
        "A plausible ALTERNATIVE aesthetic direction. Not a correction -- a different "
        "defensible read, so a disagreement does not score as an error.",
    ),
)

_SAFE = re.compile(r"[^A-Za-z0-9_.-]+")


def frame_id(origin: str) -> str:
    """A filesystem- and JSON-safe id for a raw cache filename. Never raises.

    Deliberately NOT reversible: `origin` is what joins back to the bytes and to
    `verdict_photo`. This is only for filenames and for reading a report.
    """
    try:
        stem = Path(str(origin or "")).name
        safe = _SAFE.sub("_", stem).strip("_")
        return safe or hashlib.sha256(str(origin).encode()).hexdigest()[:12]
    except Exception:  # noqa: BLE001 -- a sheet must never fail on a filename
        return hashlib.sha256(repr(origin).encode()).hexdigest()[:12]


def resolve_cache_path(origin: str, cache_dir: Path | None = None) -> Path | None:
    """The bytes for a frame, or None. Never raises.

    Exact filename first, because that is what `eura_mcp/server.py:1204` wrote. Only then the
    extension variants, and only as a fallback -- `images (3)` and `images (3).jpeg` are the same
    bytes, so an extension-first lookup would silently prefer whichever it tried first.
    """
    cache = Path(cache_dir) if cache_dir is not None else _CACHE
    try:
        name = Path(str(origin or "")).name
        if not name:
            return None
        exact = cache / name
        if exact.is_file():
            return exact
        for candidate in sorted(cache.glob(f"{name}.*")):
            if candidate.is_file():
                return candidate
        return None
    except Exception:  # noqa: BLE001
        return None


def inventory(runs_dir: Path | None = None, frames: tuple[str, ...] = FRAMES) -> dict[str, list[dict[str, Any]]]:
    """Every archive turn that showed one of `frames`, as `{frame: [{run, pack, turn}]}`.

    WRITTEN TO ITS OWN FILE AND NOT INTO THE SHEET. It names the packs, and a labeller who knows a
    frame belongs to `doubt_dense_fit` is primed for a fit problem before looking at the trousers.
    """
    runs = Path(runs_dir) if runs_dir is not None else _RUNS
    wanted = set(frames)
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for run_json in sorted(runs.glob("*/run.json")):
        try:
            doc = json.loads(run_json.read_text())
        except Exception:  # noqa: BLE001 -- a partial run must not cost the inventory
            continue
        pack = ((doc.get("scenario") or {}) if isinstance(doc.get("scenario"), dict) else {}).get("pack")
        for turn in doc.get("turns") or []:
            photo = (turn or {}).get("verdict_photo") or ""
            if photo in wanted:
                out[photo].append(
                    {
                        "run": run_json.parent.name,
                        "pack": pack,
                        "turn": (turn or {}).get("n"),
                    }
                )
    return {f: out.get(f, []) for f in frames}


def _sheet_markdown(origin: str, image_rel: str) -> str:
    lines = [
        f"# {frame_id(origin)}",
        "",
        f"![frame]({image_rel})",
        "",
        "Answer from the IMAGE. Do not open a transcript first.",
        "",
    ]
    for key, prompt in QUESTIONS:
        lines += [f"## {key}", "", prompt, "", "> ", ""]
    return "\n".join(lines)


def build(out_dir: Path, runs_dir: Path | None = None, cache_dir: Path | None = None,
          frames: tuple[str, ...] = FRAMES) -> dict[str, Any]:
    """Write `frames/`, `sheets/`, `labels.template.json` and `inventory.json`. Never overwrites
    an existing `labels.json` -- that file is Marcus's work and this script must be re-runnable."""
    out = Path(out_dir)
    (out / "frames").mkdir(parents=True, exist_ok=True)
    (out / "sheets").mkdir(parents=True, exist_ok=True)

    resolved: list[dict[str, Any]] = []
    missing: list[str] = []
    seen_digest: dict[str, str] = {}
    for origin in frames:
        src = resolve_cache_path(origin, cache_dir)
        if src is None:
            missing.append(origin)
            continue
        digest = hashlib.sha256(src.read_bytes()).hexdigest()
        # THE `images (3)` TRAP. Two names, one byte string; a duplicate is reported rather than
        # silently written twice, because a doubled frame doubles its weight in the hit rate.
        if digest in seen_digest:
            missing.append(f"{origin} (duplicate bytes of {seen_digest[digest]})")
            continue
        seen_digest[digest] = origin
        fid = frame_id(origin)
        dest = out / "frames" / f"{fid}{src.suffix or '.jpg'}"
        shutil.copyfile(src, dest)
        (out / "sheets" / f"{fid}.md").write_text(
            _sheet_markdown(origin, f"../frames/{dest.name}")
        )
        resolved.append({"frame": fid, "origin": origin, "bytes": src.stat().st_size, "sha256": digest})

    inv = inventory(runs_dir, frames)
    (out / "inventory.json").write_text(json.dumps(inv, indent=2, sort_keys=True))

    template = [
        {
            "frame": row["frame"],
            "origin": row["origin"],
            **{key: "" for key, _ in QUESTIONS},
            "labeller": "",
            "labelled_at": "",
            "why": "",
        }
        for row in resolved
    ]
    (out / "labels.template.json").write_text(json.dumps(template, indent=2))

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "frames": resolved,
        "missing": missing,
        "turns_by_frame": {f: len(rows) for f, rows in inv.items()},
        "denominator": sum(len(rows) for rows in inv.values()),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(_HERE / "out"))
    ap.add_argument("--runs", default=str(_RUNS))
    ap.add_argument("--cache", default=str(_CACHE))
    args = ap.parse_args(argv)
    report = build(Path(args.out), Path(args.runs), Path(args.cache))
    json.dump(report, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
