"""Get a finished run OFF the box — the last step every driver owes.

WHY THIS EXISTS. The EC2 box powers itself off 15 minutes after the last run
(`auto_shutdown`), and `/tmp` does not survive that. A run whose artifacts were
never uploaded is therefore unreadable until someone pays to boot the box again,
and `list_runs` — which reads Drive — shows nothing at all. The orchestrator has
published since day one; coach, mart, review and onboarding did not, which is
exactly why the only runs ever visible in Drive were scenarios.

WHY AT THE END OF THE RUN AND NOT IN THE WATCHDOG. The watchdog only fires when
NOTHING is running, so by the time it would upload, the run is over and the
process that knew where its artifacts were is gone. The end of the run is the
only place still holding the run.

WHY FAILURES ARE SWALLOWED. The artifacts are already on disk by the time this
is called. Losing a completed run to a Drive outage would be the worse failure,
so every path here reports and returns; nothing raises into a run that finished.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

HARNESS_DIR = Path(__file__).resolve().parent
RUNS_DIR = HARNESS_DIR / "runs"

# What is worth reading later, per run kind. Files that do not exist are skipped,
# so listing an artifact a driver only sometimes writes is safe.
#
# run.json is in every set on purpose: it is the REPLAY FIXTURE. Scorecards and
# reports can be rebuilt from it offline for free, whereas re-running the loop
# costs another metered pass over the real MCP.
RUN_FILES: dict[str, tuple[str, ...]] = {
    # X1 (2026-08-25) — `reader.md` is the USER-READ pass: spoken turns only, no state.
    # Two artifacts on purpose. Codex read fifteen conversations without state and
    # correctly reported closet reliability as unverifiable; the fix is not to hand the
    # reviewer everything, because the whole value of a user-read is that it is NOT a
    # state audit. `transcript.md` stays the truth layer.
    "scenario": (
        "transcript.md",
        "reader.md",
        "raw_turns.json",
        "persona_system_prompt.txt",
    ),
    # `shop_report.html` is the COMMERCE artifact (2026-08-26): the run's product cards and
    # reference cards with the images baked in. It has to travel to Drive because the images
    # are baked on the EC2 box and the box powers itself off 15 minutes later — before this,
    # the only renderer for them read a local `evals/shop/` directory the box never wrote to,
    # so a commerce run's pictures were unreachable by construction. Missing files are
    # skipped by `upload_run`, so a run that surfaced nothing costs nothing here.
    "coach": ("transcript.md", "reader.md", "scorecard.json", "run.json", "shop_report.html"),
    "mart": ("scorecard.json", "run.json"),
    "review": ("transcript.md", "tokens.json", "run.json"),
    # Onboarding writes no artifact dir — its whole result is what it prints, so
    # the log IS the artifact. See `_publish_log`.
    "onboarding": ("run.log",),
}


def run_dir_name(run_id: str, fallback: str) -> str:
    """The run dir's name, which becomes the DRIVE FOLDER name.

    So it has to be a single path segment: a run id carrying a separator would
    nest the artifacts a level down, and the log publish — which resolves
    `RUNS_DIR / run_id` independently — would then write a second directory
    beside them and upload the log to a folder of its own. Loud, because a caller
    passing one is confused about what this argument is.
    """
    run_id = (run_id or "").strip()
    if not run_id:
        return fallback
    if "/" in run_id or "\\" in run_id or run_id in (".", ".."):
        raise ValueError(f"run_id must be a single path segment, got {run_id!r}")
    return run_id


def _mark_active() -> None:
    """Reset the idle countdown. Never fatal — a watchdog touch is not the run."""
    try:
        from .auto_shutdown import mark_active

        mark_active()
    except Exception:  # noqa: BLE001
        pass


def publish_run(
    run_dir: Path,
    run_label: str,
    kind: str = "scenario",
    extra: dict | None = None,
    files: tuple[str, ...] | None = None,
    log=print,
) -> tuple[str | None, str | None]:
    """Upload a run dir's artifacts and append the local run index.

    `run_label` is what the index records as the scenario id — the persona/mode
    string for the loop drivers, the scenario id for a scenario run. `files`
    overrides the kind's set, which is how a second pass can add one late file
    (the log) to a folder without re-uploading — and duplicating — everything
    already in it. Drive allows two files with the same name in one folder, so a
    blind re-publish would leave two of each.

    Returns (drive_url, note). Never raises.
    """
    from .drive_uploader import (
        DriveNotConfigured,
        DriveUploadError,
        append_run_index,
        upload_run,
    )

    run_dir = Path(run_dir)
    if files is None:
        files = RUN_FILES.get(kind)
        if files is None:
            raise KeyError(f"unknown run kind {kind!r} — add it to publish.RUN_FILES")

    drive_url: str | None = None
    note: str | None = None

    # Publishing is called from a `finally`, so a run that died before writing
    # anything reaches here too. Creating the folder anyway would litter Drive
    # with empty runs that read as "this produced nothing" — record it in the
    # index instead, and let the log publish be what lands for a dead run.
    present = [f for f in files if (run_dir / f).exists()]
    if not present:
        note = f"drive skipped: none of {files} were written to {run_dir}"
        log(f"drive upload      : SKIPPED — the run wrote none of {files}")
        try:
            idx = append_run_index(
                run_dir,
                run_label,
                None,
                extra={"kind": kind, "note": note, **(extra or {})},
            )
            log(f"run index         : {idx}")
        except Exception as e:  # noqa: BLE001
            log(f"run index         : FAILED — {e}")
        _mark_active()
        return None, note

    try:
        result = upload_run(run_dir=run_dir, scenario_id=run_label, filenames=files)
        drive_url = result.folder_url
        log(f"uploaded to Drive : {drive_url} ({', '.join(result.uploaded)})")
    except DriveNotConfigured as e:
        note = f"drive skipped: {e}"
        log(f"drive upload      : SKIPPED — {e}")
    except DriveUploadError as e:
        note = f"drive failed: {e}"
        log(f"drive upload      : FAILED — {e}")
        log(f"                    artifacts remain on disk at {run_dir}")
    except Exception as e:  # noqa: BLE001
        note = f"drive error: {type(e).__name__}: {e}"
        log(f"drive upload      : ERROR — {note}")

    row_extra = {"kind": kind, **(extra or {})}
    if note:
        row_extra["note"] = note
    try:
        idx = append_run_index(run_dir, run_label, drive_url, extra=row_extra)
        log(f"run index         : {idx}")
    except Exception as e:  # noqa: BLE001
        log(f"run index         : FAILED — {e}")

    _mark_active()
    return drive_url, note


def _publish_log(log_path: Path, run_id: str, kind: str, log=print) -> int:
    """Copy a detached run's log into a run dir named for its handle, then publish.

    Two things make this worth doing rather than relying on `tail_run_log`: the
    logs live in `/tmp`, which the box's own shutdown clears, and `tail_run_log`
    needs the box RUNNING — the state this whole file exists to stop being a
    precondition for reading results.

    The folder is named with the run_id the trigger already returned, so
    `get_transcript(run_id, 'run.log')` finds it without a second lookup.
    """
    log_path = Path(log_path)
    if not log_path.exists():
        log(f"publish: no log at {log_path} — nothing to upload")
        return 1

    run_dir = RUNS_DIR / run_dir_name(run_id, run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(log_path, run_dir / "run.log")

    # Only the log, never the kind's whole set: for coach and mart this folder
    # already holds the artifacts the driver published, and uploading them a
    # second time would duplicate every file rather than replace it.
    # `artifact` marks this row as the log pass, not a second run: for coach and
    # mart the driver already wrote one index row for this same run_id, and two
    # indistinguishable rows read as two runs in `fetch_remote_index`.
    publish_run(
        run_dir,
        run_id,
        kind=kind,
        files=("run.log",),
        extra={"artifact": "run.log", "log_path": str(log_path)},
        log=log,
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Publish a finished run's artifacts (or its log) to Drive."
    )
    ap.add_argument(
        "--run-dir", type=Path, default=None, help="a run directory to upload"
    )
    ap.add_argument(
        "--log",
        type=Path,
        default=None,
        help="a detached run's log file; copied into runs/<run-id>/run.log first",
    )
    ap.add_argument(
        "--run-id",
        default="",
        help="run id from the trigger handle (required with --log)",
    )
    ap.add_argument(
        "--kind",
        default="scenario",
        choices=sorted(RUN_FILES),
        help="which artifact set to upload",
    )
    args = ap.parse_args()

    if args.log:
        if not args.run_id:
            print("--run-id is required with --log", file=sys.stderr)
            return 2
        return _publish_log(args.log, args.run_id, args.kind)
    if args.run_dir:
        publish_run(args.run_dir, args.run_dir.name, kind=args.kind)
        return 0
    print("nothing to do: pass --run-dir or --log", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
