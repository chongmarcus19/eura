"""Pipeline audit — SKILL.md Steps 0-5, ported to run on EC2.

    python -m harness.pipeline_audit.run --count 2
    python -m harness.pipeline_audit.run --verify        # preflight only, no MCP calls

Ordering follows SKILL.md exactly:
  0  load state from Drive (found:false is the first-run answer, not an error)
  1  select the batch with the verbatim selector script
  2  seed both personas, recording each resolved_uuid
  3  run the pipeline — shared stages once per photo x scenario, persona stages
     per persona, checkpointing after every photo
  4  build the report, upload it and the manifest
  5  return a summary for the caller to read back

Two structural facts this honours because getting them wrong silently corrupts
the data rather than failing:

  * Identical occasion/weather/said must go to every stage of a cell. The
    upstream run is shared and keyed on those arguments, so mismatched args pay
    for two runs and then compare two different runs.
  * OBSERVATION/READ/ROOM take no user_id and are shared across personas — run
    once per photo x scenario, not once per persona.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

from . import (
    drive_state,
    families as families_mod,
    personas as personas_mod,
    scenarios as scenarios_mod,
)
from .mcp_pipeline import BoardMCP, MCPToolError, ProfileMCP

HERE = Path(__file__).resolve().parent
# The selector and the report builder live in the shared skill, not here. There
# used to be a second copy under this directory; it drifted a whole enhancement
# round behind (three personas, no gender routing) and every EC2 batch since
# PR #571 ran the stale one. One source, both surfaces.
SHARED_SCRIPTS = personas_mod.SHARED_SKILL / "scripts"
#: The outfit arm's folder. Kept as a module constant because callers and tests name it,
#: but the registry is the source of truth now that six other folders are reachable.
PHOTO_FOLDER = families_mod.folder_of(families_mod.CONTROL)
AUDIT_FOLDER = drive_state.AUDIT_FOLDER


def _log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------
# Step 1 helpers
# --------------------------------------------------------------------------

def select_batch(photo_names: list[str], state: dict, count: int,
                 mix_rate: float, seed: str | None = None,
                 personas_override: str | None = None,
                 gender: str | None = None) -> dict:
    """Shell out to the verbatim selector rather than reimplementing it.

    The selection rule is what makes the manifest's coverage numbers mean
    anything; a second implementation would drift from the CD skill's and the
    two histories would stop being comparable.
    """
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "photos.json").write_text(json.dumps({"photos": photo_names}))
        (td / "state.json").write_text(json.dumps(state))
        out = td / "batch.json"
        cmd = [
            sys.executable, str(SHARED_SCRIPTS / "select_photos.py"),
            "--photos", str(td / "photos.json"),
            "--state", str(td / "state.json"),
            "--count", str(count),
            "--out", str(out),
            "--mix-rate", str(mix_rate),
        ]
        if seed:
            cmd += ["--seed", seed]
        if personas_override:
            cmd += ["--personas", personas_override]
        if gender:
            cmd += ["--gender", gender]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"select_photos.py failed ({r.returncode}): {r.stderr[:600]}")
        return json.loads(out.read_text(encoding="utf-8"))


def build_report(run_path: Path, state_path: Path | None, out_html: Path | None,
                 state_out: Path | None, checkpoint: bool = False) -> str:
    """Shell out to the verbatim report builder."""
    cmd = [sys.executable, str(SHARED_SCRIPTS / "build_report.py"), "--run", str(run_path)]
    if checkpoint:
        cmd.append("--checkpoint")
    else:
        if state_path:
            cmd += ["--state", str(state_path)]
        if out_html:
            cmd += ["--out", str(out_html)]
        if state_out:
            cmd += ["--state-out", str(state_out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"build_report.py failed ({r.returncode}): {r.stderr[:600]}")
    return r.stdout


# --------------------------------------------------------------------------
# Preflight
# --------------------------------------------------------------------------

def verify() -> dict:
    """Cheap preflight: bank integrity, persona pinning, script presence.

    Worth running before a 30-minute batch — a drifted scenario bank or a
    missing script should fail in two seconds, not after 180 MCP calls.
    """
    checks: dict = {}
    rt = scenarios_mod.tests_roundtrip()
    pr = personas_mod.tests_roundtrip()
    checks["scenario_bank"] = rt
    checks["personas"] = pr
    checks["persona_ids"] = sorted(personas_mod.PERSONAS)
    checks["rotations"] = personas_mod.ROTATIONS
    checks["scripts"] = {
        p.name: p.exists() for p in (SHARED_SCRIPTS / "select_photos.py", SHARED_SCRIPTS / "build_report.py")
    }
    # A family whose scenario set is missing or malformed is the same class of problem as a
    # drifted scenario bank, and it fails the same way: cells that look graded and are not.
    fam = families_mod.tests_roundtrip()
    checks["families"] = fam
    checks["ok"] = rt["ok"] and pr["ok"] and fam["ok"] and all(checks["scripts"].values())
    return checks


# --------------------------------------------------------------------------
# Steps 0-5
# --------------------------------------------------------------------------

async def run_audit(count: int = 10, mix_rate: float = 0.3, seed: str | None = None,
                    personas_override: str | None = None, operator: str = "unknown",
                    dry_run: bool = False, gender: str | None = None,
                    folders: str | list[str] | None = None) -> dict:
    t0 = time.monotonic()
    today = date.today().isoformat()
    workdir = HERE / "runs" / f"{today}_{int(time.time())}"
    workdir.mkdir(parents=True, exist_ok=True)

    pre = verify()
    if not pre["ok"]:
        raise RuntimeError(f"preflight failed: {json.dumps(pre, indent=2)}")
    _log(f"preflight ok — {pre['scenario_bank']['count']} scenarios "
         f"(1:1 with references), {pre['personas']['count']} personas (pinned)")

    board = BoardMCP()
    profile = ProfileMCP()
    errors: list[str] = []

    try:
        await board.spawn()
        _log(f"eura-board ready — {len(board.tool_names)} tools")

        # ---- Step 0: state ------------------------------------------------
        state, found = await drive_state.load_state(board)
        _log(f"state: {'loaded' if found else 'FIRST RUN (initialised)'} — "
             f"{json.dumps(drive_state.summarize(state))}")
        problems = drive_state.validate(state)
        if problems:
            _log(f"  ⚠ manifest problems: {problems[:3]}")

        # ---- Step 1: batch, ONE PER FAMILY ---------------------------------
        # A1/A4/A5. `folders` names the photo families this run covers; omitted, it is the
        # outfit control arm alone and every pre-existing caller runs exactly what it ran
        # before. ALL of them in ONE invocation is the requirement, not a convenience: the
        # box's idle watchdog would stop it between sequential waves, and `keep_up=false`
        # is how Wahab wants it shut down when the batch finishes.
        fam_ids = families_mod.resolve_all(folders)
        _log(f"families: {', '.join(fam_ids)}")

        plans: list[tuple[str, dict]] = []
        run_gender: str | None = None
        batch_personas: list[str] | None = None

        for fam in fam_ids:
            folder = families_mod.folder_of(fam)
            images = await board.list_drive_images(folder)
            names = [i["name"] if isinstance(i, dict) else str(i) for i in (images or [])]
            _log(f"photo pool [{fam}]: {len(names)} images in {folder!r}")
            if not names:
                raise RuntimeError(
                    f"no photos found in Drive folder {folder!r} (family {fam}). A folder that "
                    "lists empty writes a valid batch of zero and exits clean — stopping here "
                    "instead, because a run that measures nothing must not look like one that did."
                )
            if fam == families_mod.CONTROL:
                batch = select_batch(names, state, count, mix_rate, seed, personas_override, gender)
                # The selector owns gender resolution and rotation — it filters the pool,
                # picks the pair from that gender's table, and migrates the state index.
                # run.py reads its answer instead of recomputing one that could disagree.
                run_gender = batch.get("gender") or "male"
                batch_personas = batch.get("personas") or list(
                    personas_mod.pair_for_index(
                        state.get(f"{run_gender}_rotation_index", 0), run_gender))
            else:
                # GENDER FILTERING IS BYPASSED HERE, and that is the point of the branch.
                # These photos carry no gender — a garment on a floor has none, and the
                # filenames have no mens_/womens_ prefix — so the selector's filter would
                # class every one of them `ambiguous` and hand a female run an empty pool.
                batch = families_mod.batch_for(fam, names)
            plans.append((fam, batch))

        # A run with no control arm still needs a persona pair; it just has no photo pool
        # to resolve one from. Explicit rather than alternating, and logged, because
        # alternation is a property of the OUTFIT pool and there is none here.
        if batch_personas is None:
            run_gender = gender or "male"
            if personas_override:
                batch_personas = [p.strip() for p in personas_override.split(",") if p.strip()]
            else:
                batch_personas = list(personas_mod.pair_for_index(
                    state.get(f"{run_gender}_rotation_index", 0), run_gender))
            _log(f"no control arm in this run — personas fixed at {batch_personas} ({run_gender})")

        total_photos = sum(len(b.get("photos", [])) for _, b in plans)
        _log(f"batch: {total_photos} photos across {len(plans)} famil"
             f"{'y' if len(plans) == 1 else 'ies'}, gender={run_gender}, personas={batch_personas}")
        for fam, b in plans:
            for p in b.get("photos", []):
                sids = [s.get("id") for s in p.get("scenarios", [])]
                _log(f"    [{fam}] {p.get('filename')}  [{p.get('category')}]  {sids}")

        if dry_run:
            return {
                "dry_run": True,
                "families": fam_ids,
                "personas": batch_personas,
                "batches": {fam: b for fam, b in plans},
                "photos": total_photos,
                "state": drive_state.summarize(state),
            }

        # Drive link per family — the report turns filenames into links, and a photo from
        # the celebrity folder linked into the Visual QA folder is a link to the wrong file.
        drive_links: dict[str, str] = {}
        try:
            listing = await board.list_drive_folders()
            wanted = {families_mod.folder_of(f): f for f in fam_ids}
            if isinstance(listing, list):
                for f in listing:
                    if isinstance(f, dict) and f.get("name") in wanted and f.get("id"):
                        drive_links[wanted[f["name"]]] = (
                            f"https://drive.google.com/drive/folders/{f['id']}")
        except MCPToolError as e:
            errors.append(f"list_drive_folders: {e}")

        # ---- Step 2: seed personas ---------------------------------------
        await profile.spawn()
        uuids: dict[str, str] = {}
        for pid in batch_personas:
            await profile.reset(pid)
            seeded = await profile.set_profile(**personas_mod.seed_kwargs(pid))
            # inspect_taste/inspect_call query users by UUID and reject the slug
            # outright ("invalid input syntax for type uuid") — SKILL.md Step 2.
            resolved = seeded.get("resolved_uuid") or seeded.get("user_uuid")
            if not resolved:
                raise RuntimeError(
                    f"set_profile({pid}) returned no resolved_uuid; keys={sorted(seeded)}")
            uuids[pid] = resolved
            _log(f"  seeded {pid} -> {resolved}")
        state.setdefault("persona_uuids", {}).update(uuids)

        # ---- Step 3: run the pipeline ------------------------------------
        run_doc = {
            "date": today,
            "personas": batch_personas,
            "operator": operator,
            "families": fam_ids,
            "report_filename": f"audit_{today}.html",
            "photos": [],
        }
        run_path = workdir / "run.json"
        total_calls = 0

        # One flat list across families, so the checkpoint, the report and the manifest all
        # stay exactly as they were — a family is a property OF a photo here, not a second
        # loop the downstream artifacts would each need to learn about.
        batch_photos = [(fam, p) for fam, b in plans for p in b.get("photos", [])]

        for idx, (fam, photo) in enumerate(batch_photos, 1):
            fname = photo["filename"]
            entry = {
                "filename": fname,
                "category": photo.get("category"),
                "family": fam,
                "folder": families_mod.folder_of(fam),
                "scenarios": [],
            }
            if drive_links.get(fam):
                entry["drive_link"] = drive_links[fam]
            folder = families_mod.folder_of(fam)

            for sc in photo.get("scenarios", []):
                occ, wx, said = sc.get("occasion"), sc.get("weather"), sc.get("said")
                _log(f"  [{idx}/{len(batch_photos)}] [{fam}] {fname} :: {sc.get('id')}")

                async def stage(name, coro):
                    """Run one stage; on failure record it and keep going.

                    A single upstream stage error must not destroy the run. The
                    reasoner can return a transient non-JSON/empty response, and
                    the first version of this let that exception escape the photo
                    loop — losing the checkpoint, the report and the manifest
                    write for every photo already completed. SKILL.md checkpoints
                    for exactly this reason; degrading the cell is the behaviour
                    that makes checkpointing worth anything.
                    """
                    nonlocal total_calls
                    try:
                        r = await coro
                        total_calls += 1
                        return r
                    except MCPToolError as e:
                        total_calls += 1
                        msg = f"{fname}::{sc.get('id')}::{name}: {e}"
                        errors.append(msg)
                        _log(f"    ⚠ {name} failed: {str(e)[:160]}")
                        return {"error": str(e), "_stage_failed": True}

                # Shared stages — once per photo x scenario, identical args.
                obs = await stage("observation",
                                  board.inspect_observation(fname, occ, wx, said, folder))
                read = await stage("read",
                                   board.inspect_read(fname, occ, wx, said, folder))
                room = await stage("room",
                                   board.inspect_room(fname, occ, wx, said, folder))

                cell = {
                    "id": sc.get("id"), "occasion": occ, "weather": wx, "said": said,
                    "observation": obs, "read": read, "room": room,
                    "needs_clarification": bool(
                        (room or {}).get("needs_clarification")
                        if isinstance(room, dict) else False),
                    "personas": {},
                }

                for pid in batch_personas:
                    uid = uuids[pid]
                    cell["personas"][pid] = {
                        "taste": await stage(
                            f"taste[{pid}]",
                            board.inspect_taste(fname, uid, occ, wx, said, folder)),
                        "call": await stage(
                            f"call[{pid}]",
                            board.inspect_call(fname, uid, occ, wx, said, folder)),
                        "coaching": await stage(
                            f"coaching[{pid}]",
                            board.inspect_coaching(fname, uid, occ, wx, said,
                                                   folder=folder)),
                    }

                entry["scenarios"].append(cell)

            run_doc["photos"].append(entry)

            # Checkpoint after EVERY photo — SKILL.md: "this is not optional".
            run_path.write_text(json.dumps(run_doc, indent=2, default=str))
            try:
                build_report(run_path, None, None, None, checkpoint=True)
                await board.save_to_drive(
                    filename=f"audit_{today}_partial.json",
                    content=json.dumps(run_doc, default=str),
                    folder=AUDIT_FOLDER)
                _log(f"    checkpointed ({total_calls} calls so far)")
            except Exception as e:  # noqa: BLE001 — a checkpoint must never kill a run
                errors.append(f"checkpoint after {fname}: {type(e).__name__}: {e}")
                _log(f"    ⚠ checkpoint failed: {e}")

        # ---- Step 4: report + manifest ------------------------------------
        run_path.write_text(json.dumps(run_doc, indent=2, default=str))
        state_path = workdir / "state.json"
        state_path.write_text(json.dumps(state, indent=2))
        html_path = workdir / f"audit_{today}.html"
        state_out = workdir / "state_updated.json"

        build_report(run_path, state_path, html_path, state_out)
        html_size = html_path.stat().st_size if html_path.exists() else 0
        _log(f"report built: {html_path} ({html_size} bytes)")

        report_url = None
        try:
            # Straight from disk — no string round-trip through context.
            res = await board.save_local_file_to_drive(
                str(html_path), AUDIT_FOLDER, f"audit_{today}.html")
            report_url = res.get("url") or res.get("link") or res.get("webViewLink")
        except MCPToolError as e:
            errors.append(f"report upload: {e}")
            _log(f"  ⚠ report upload failed: {e} (HTML remains at {html_path})")

        # The run doc, not just the report. run.json holds every stage's output,
        # which makes it a REPLAY FIXTURE: build_report can be re-run against it
        # offline, so scoring and report work cost nothing instead of costing an
        # audit. Until now it stayed in the EC2 workdir, which meant yesterday's
        # run was unreachable from anywhere else and fixtures had to be
        # hand-written. Uploading it is what turns "we have fixtures" into "we
        # can use them". Failure is non-fatal: the report already landed.
        try:
            await board.save_local_file_to_drive(
                str(run_path), AUDIT_FOLDER, f"run_{today}.json")
            _log(f"run doc uploaded: run_{today}.json")
        except MCPToolError as e:
            errors.append(f"run doc upload: {e}")
            _log(f"  ⚠ run doc upload failed: {e} (run.json remains at {run_path})")

        updated = json.loads(state_out.read_text(encoding="utf-8")) if state_out.exists() else state
        # Advance only the index for the gender that actually ran. The old single
        # `persona_rotation_index` is migrated away by the shared selector.
        _rot_key = f"{run_gender}_rotation_index"
        updated[_rot_key] = (
            state.get(_rot_key, 0) + 1) % len(personas_mod.ROTATIONS[run_gender])
        updated.setdefault("persona_uuids", {}).update(uuids)
        try:
            await drive_state.save_state(board, updated)
            _log("manifest written to Drive")
        except MCPToolError as e:
            errors.append(f"manifest write: {e}")
            _log(f"  ⚠ MANIFEST WRITE FAILED: {e} — next run will re-select these photos")

        # ---- teardown ------------------------------------------------------
        for pid in batch_personas:
            try:
                await profile.end_session(pid)
            except MCPToolError as e:
                errors.append(f"end_session({pid}): {e}")

        return {
            "photos": len(batch_photos),
            "cells": sum(len(p["scenarios"]) for p in run_doc["photos"]),
            "pipeline_calls": total_calls,
            "personas": batch_personas,
            "families": fam_ids,
            "photos_by_family": {
                fam: len(b.get("photos", [])) for fam, b in plans
            },
            "report_path": str(html_path),
            "report_url": report_url,
            "report_bytes": html_size,
            "state_updated": True,
            "wall_seconds": round(time.monotonic() - t0, 1),
            "errors": errors,
            "workdir": str(workdir),
        }
    finally:
        for c in (profile, board):
            try:
                await c.close()
            except Exception:  # noqa: BLE001
                pass


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=10, help="photos to sample (default 10)")
    ap.add_argument("--mix-rate", type=float, default=0.3,
                    help="fraction of photos paired with a B-type prompt (default 0.3)")
    ap.add_argument("--seed", default=None, help="override the date seed for reproducibility")
    ap.add_argument("--personas", default=None, help="comma-separated override, e.g. jordan,cal")
    ap.add_argument("--gender", choices=("male", "female"), default=None,
                    help="which gender this run covers (default: alternate from the last run). "
                         "Applies to the outfit control arm only — the other families carry no "
                         "gender and are never filtered")
    ap.add_argument("--folders", default=None,
                    help="comma-separated photo families or Drive folder names, or 'all' for "
                         "every one in ONE batch (default: the outfit control arm alone). "
                         f"Known: {', '.join(families_mod.ALL)}")
    ap.add_argument("--operator", default="unknown")
    ap.add_argument("--dry-run", action="store_true",
                    help="select and print the batch, then stop before any pipeline call")
    ap.add_argument("--verify", action="store_true",
                    help="preflight only: bank round-trip, persona pinning, scripts")
    args = ap.parse_args()

    if args.verify:
        v = verify()
        print(json.dumps(v, indent=2))
        return 0 if v["ok"] else 1

    # An unknown folder is caught HERE, before the MCPs spawn and before anything is
    # seeded: `resolve_all` raises rather than defaulting, and a typo'd folder name that
    # boots two MCP servers first is a typo that costs a minute of model load.
    try:
        families_mod.resolve_all(args.folders)
    except families_mod.FamilyError as e:
        print(f"--folders: {e}", file=sys.stderr)
        return 2

    result = asyncio.run(run_audit(
        count=args.count, mix_rate=args.mix_rate, seed=args.seed,
        personas_override=args.personas, operator=args.operator, dry_run=args.dry_run,
        gender=args.gender, folders=args.folders))
    print(json.dumps(result, indent=2, default=str))
    return 0 if not result.get("errors") else 0


if __name__ == "__main__":
    sys.exit(main())
