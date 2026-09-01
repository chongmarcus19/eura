"""`eura-harness` — local stdio MCP for Claude Desktop.

Runs on a developer's machine, not on EC2. Drives the harness box remotely:
boto3 for lifecycle, SSH to trigger runs, Drive to read results back.

Every tool returns a dict and reports failure as {"error": ...} rather than
raising, so a transport hiccup surfaces as readable text in Claude Desktop
instead of a stack trace.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from . import drive_client, ec2_lifecycle, ssh_runner
from .config import Config, ConfigError

mcp = FastMCP("eura-harness")


def _cfg() -> Config:
    return Config.load()


def _err(e: Exception) -> dict[str, Any]:
    return {"error": f"{type(e).__name__}: {e}"}


@mcp.tool()
def ec2_status() -> dict:
    """EC2 state for the harness box: running/stopped, IP, uptime, vLLM health,
    and whether an orchestrator run is currently in flight."""
    try:
        cfg = _cfg()
        # Report the SAME readiness the run_* tools gate on, and say which gate is
        # holding. A box that is `running` with status checks still `initializing`
        # used to surface here as a bare ssh error with no hint why.
        ready, detail = ec2_lifecycle.is_ready(cfg)
        if not ready:
            blocked = detail.get("ready_blocked_on")
            notes = {
                "instance_state": "instance is not running — start_ec2() or run_scenario() will boot it",
                "status_checks": (
                    "running, but EC2 status checks have not cleared — the box drops ssh "
                    "in this window. start_ec2() waits it out."
                ),
                "ssh_auth": (
                    "status checks are ok but ssh did not succeed — see ssh_error and "
                    "ssh_diagnostics below, then call ssh_probe() for a -vvv trace that "
                    "says which layer is failing"
                ),
            }
            return {
                **detail,
                "orchestrator_running": False,
                "ready": False,
                "note": notes.get(blocked, f"not ready ({blocked})"),
            }
        host = detail["public_ip"]
        try:
            return {**detail, "ready": True, **ssh_runner.run_status(cfg, host)}
        except Exception as e:  # noqa: BLE001
            return {**detail, "ssh_error": str(e)}
    except (ConfigError, Exception) as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def start_ec2(wait: bool = True) -> dict:
    """Start the harness EC2 instance if stopped.

    With wait=True (default) this blocks until SSH actually accepts connections,
    not merely until EC2 reports 'running' — the two are ~60-90s apart and a
    premature success would make the next call fail."""
    try:
        return ec2_lifecycle.start(_cfg(), wait=wait)
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def stop_ec2(wait: bool = False) -> dict:
    """Stop the harness EC2 instance. Refuses if a run is in flight."""
    try:
        cfg = _cfg()
        info = ec2_lifecycle.describe(cfg)
        if info["state"] == "running":
            host = info.get("public_ip") or cfg.ssh_host
            if host and ec2_lifecycle.ssh_ready(host):
                try:
                    st = ssh_runner.run_status(cfg, host)
                    # `busy` covers scenario runs AND pipeline audits; checking
                    # only orchestrator_running would happily stop the box 40
                    # minutes into a 180-call audit.
                    if (
                        st.get("busy")
                        or st.get("orchestrator_running")
                        or st.get("audit_running")
                    ):
                        kind = next(
                            (
                                label
                                for flag, label in (
                                    ("audit_running", "pipeline audit"),
                                    ("coach_running", "coaching run"),
                                    ("mart_running", "mart run"),
                                    ("orchestrator_running", "orchestrator run"),
                                )
                                if st.get(flag)
                            ),
                            "harness run",
                        )
                        return {
                            "error": f"refusing to stop: a {kind} is in flight",
                            "status": st,
                            "hint": "wait for it to finish, or stop it on the box first",
                        }
                except Exception:  # noqa: BLE001 — status is advisory
                    pass
        return ec2_lifecycle.stop(cfg, wait=wait)
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def run_scenario(scenario_name: str, keep_up: bool = False) -> dict:
    """Trigger a harness scenario on EC2, auto-starting the box if stopped.

    scenario_name: bare id (e.g. 'smoke_first_date') or a repo-relative path.
    keep_up: leave the auto-shutdown watchdog disabled after this run — use for
             a batch, otherwise the box stops ~15 min after it goes idle.

    Returns immediately with a run handle; the run is detached and outlives the
    SSH session. Poll ec2_status() or list_runs()."""
    try:
        cfg = _cfg()
        # Always go through start(): `state == running` is NOT proof the box is
        # usable — a box someone started 30s ago is running, accepts TCP on 22,
        # and still drops ssh with "Connection timed out" until its status checks
        # clear. start() is a no-op wait when the box is genuinely ready.
        boot = ec2_lifecycle.start(cfg, wait=True)
        if not boot.get("ssh_ready"):
            return {"error": "EC2 did not become ready in time", "boot": boot}
        host = ec2_lifecycle.resolve_host(cfg)
        # A scenario's user is played by the local Qwen, so a run launched before
        # vLLM can serve is a detached run that fails and still writes a
        # transcript. This is the tool that genuinely depends on it.
        vllm = ssh_runner.await_vllm(cfg, host)
        if not vllm.get("vllm_serving"):
            return {
                "error": f"vLLM is not serving (http {vllm.get('vllm_http')}) — scenario not started",
                "status": vllm,
                "boot": boot,
            }
        result = ssh_runner.trigger_run(cfg, host, scenario_name, keep_up=keep_up)
        if boot.get("action") == "started":
            result["boot"] = boot
            result["note"] = (
                result.get("note", "")
                + " EC2 was started for this run; first turn also pays model warm-up."
            )
        return result
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def run_onboarding(
    persona: str = "smoke_jordan",
    runs: int = 1,
    keep_up: bool = False,
    ref: str = "main",
) -> dict:
    """Take a simulated user through Eura's voice onboarding on EC2.

    Qwen plays the person described by the persona file and answers her seven
    questions in their own words; the run goes through the real extractors and the
    real writers, then scores what Eura ended up holding against what the persona
    file said was true.

    persona: id under harness/personas (e.g. 'smoke_jordan').
    runs:    how many independent runs — each starts from a fresh blank user, so
             this measures variance rather than repeating one conversation.
    keep_up: leave the shutdown watchdog off for a batch.
    ref:     branch to run. Defaults to main; pass a feature branch to test
             onboarding changes before they merge, which is when it matters.

    Returns a run handle; read results with tail_run_log(log_path)."""
    try:
        cfg = _cfg()
        boot = ec2_lifecycle.start(cfg, wait=True)
        if not boot.get("ssh_ready"):
            return {"error": "EC2 did not become ready in time", "boot": boot}
        host = ec2_lifecycle.resolve_host(cfg)
        # Onboarding's user IS Qwen — seven calls per run — so this is a tool with a
        # genuine dependency, and a run launched before the model serves is a
        # detached failure that still writes a scorecard reading 0/13. Same reason
        # #582 moved the gate onto run_scenario, and the same shape of answer:
        # refuse to start rather than start and fail.
        vllm = ssh_runner.await_vllm(cfg, host)
        if not vllm.get("vllm_serving"):
            return {
                "error": f"vLLM is not serving (http {vllm.get('vllm_http')}) — onboarding not started",
                "status": vllm,
                "boot": boot,
            }
        # Bounded: `runs` is a number a human types, the box is billed by the hour,
        # and the loop is detached — a slipped zero would not be noticed until the
        # invoice. 25 is well past any batch worth reading by hand.
        runs = max(1, min(int(runs), 25))
        result = ssh_runner.trigger_onboarding(
            cfg, host, persona, runs=runs, keep_up=keep_up, ref=ref
        )
        result["vllm"] = vllm
        if boot.get("action") == "started":
            result["boot"] = boot
        return result
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def ssh_probe(connect_timeout: int = 5) -> dict:
    """Diagnose an ssh failure from inside the MCP's own process.

    Runs a raw TCP connect to port 22 and then `ssh -vvv`, and returns the full
    verbose trace plus timings. Use when ec2_status() reports
    `ready_blocked_on: ssh_auth`, or when ssh hangs rather than failing.

    This exists because a developer's shell and this process are not the same
    environment — different PATH, different inherited variables, different
    launcher — so a probe run from a terminal cannot answer why the MCP fails.
    Only a probe from HERE can.

    Reading it: `tcp_ok: false` means the network path is blocked for this
    process (firewall / AV / proxy / VPN) and ssh is a bystander. `tcp_ok: true`
    with the trace stopping at `kex_exchange_identification` points at something
    inspecting the connection; stopping at auth lines points at the key.
    """
    try:
        cfg = _cfg()
        info = ec2_lifecycle.describe(cfg)
        if info["state"] != "running":
            return {
                **info,
                "error": f"instance is {info['state']} — start it before probing",
            }
        host = info.get("public_ip") or cfg.ssh_host
        return ssh_runner.probe_ssh(cfg, host, connect_timeout=connect_timeout)
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def list_runs(limit: int = 20) -> dict:
    """List recent harness runs. Reads Drive first (works while EC2 is stopped);
    falls back to the on-box runs.jsonl if Drive is unavailable."""
    try:
        rows = drive_client.list_runs(limit=limit)
        return {"source": "drive", "count": len(rows), "runs": rows}
    except Exception as drive_exc:  # noqa: BLE001
        try:
            cfg = _cfg()
            info = ec2_lifecycle.describe(cfg)
            if info["state"] != "running":
                return {
                    "error": f"Drive unavailable ({drive_exc}) and EC2 is {info['state']}"
                }
            host = ec2_lifecycle.resolve_host(cfg)
            rows = ssh_runner.fetch_remote_index(cfg, host, limit=limit)
            return {
                "source": "ec2:runs.jsonl",
                "count": len(rows),
                "runs": rows,
                "drive_error": str(drive_exc),
            }
        except Exception as e:  # noqa: BLE001
            return {"error": f"drive: {drive_exc} | ec2: {e}"}


@mcp.tool()
def get_transcript(run_id: str, filename: str = "transcript.md") -> str:
    """Fetch a run's transcript.md (or raw_turns.json) from Drive by run_id."""
    try:
        return drive_client.get_file_text(run_id, filename=filename)
    except Exception as e:  # noqa: BLE001
        return f"ERROR: {type(e).__name__}: {e}"


@mcp.tool()
def get_shop_report(run_id: str, format: str = "summary") -> dict:
    """Fetch a coaching run's COMMERCE report — the product cards, retailer links and images
    that shipped alongside what she said, as one self-contained HTML page.

    THE ARTIFACT THAT DID NOT EXIST. Every review packet the harness produced was transcript
    prose, so a commerce run graded the sentence and was blind to the list: "she named three
    jackets" and "she named three jackets and two links were dead" were the same document.
    `run.json` now carries the products per turn and this is the half a human can look at.

    format:
        "summary" (default) — counts and size, NO document. Cheapest; use it to find out
            whether a run surfaced anything at all before paying to read it. A report with
            zero products is a REAL RESULT (the gate was off, or the searches came back
            empty) and the summary is where you see that for free.
        "inline"  — the whole page. Baked images make these large (hundreds of KB), and the
            only sane thing to do with it is publish it as an artifact.
        "file"    — save it next to the other run artifacts locally and return the path.
            Zero token cost, full fidelity; open it in a browser.

    Reports live in the run's Drive folder as `shop_report.html`. A run that predates this
    artifact, or one that never reached the publish step, has none — that is reported as a
    miss rather than an error.
    """
    if format not in ("summary", "inline", "file"):
        return {"error": f"format must be 'summary', 'inline' or 'file', got {format!r}"}
    try:
        html = drive_client.get_file_text(run_id, filename="shop_report.html")
    except Exception as e:  # noqa: BLE001 — a harness door reports, never raises
        return {
            "error": f"{type(e).__name__}: {e}",
            "hint": (
                "no shop_report.html in that run folder. Runs before 2026-08-26 have none; "
                "so does a run that died before publishing. list_runs() shows what is there."
            ),
        }
    # Counted off the rendered page rather than tracked separately, so the number cannot
    # disagree with the document it describes.
    info = {
        "run_id": run_id,
        "kb": len(html.encode("utf-8")) // 1024,
        "turns": html.count('<div class="turn">'),
        "cards": html.count('<div class="card">'),
        "empty_turns": html.count("no cards or products on this turn"),
        "unresolved_links": html.count("google (unresolved)"),
    }
    if format == "summary":
        info["hint"] = "format='file' to save it locally and open it; format='inline' to publish it as an artifact."
        return info
    if format == "inline":
        return {**info, "html": html}
    out = Path(__file__).resolve().parents[1] / "runs" / run_id / "shop_report.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return {**info, "path": str(out), "hint": "open this in a browser — full-size cards, zero token cost."}


@mcp.tool()
def run_pipeline_audit(
    count: int = 10,
    mix_rate: float = 0.3,
    keep_up: bool = False,
    gender: str | None = None,
    folders: str | None = None,
    dry_run: bool = False,
) -> dict:
    """Trigger a pipeline audit on EC2 — a batched sweep of Eura's six-stage
    perception pipeline across sampled photos x contrasting scenarios x 2 personas.

    Args:
        count: photos to sample (default 10). Each photo costs ~18 pipeline calls.
            Applies to the OUTFIT CONTROL ARM only — the other families hold two to four
            photos each and every one of them runs.
        mix_rate: fraction of photos paired with a B-type prompt (default 0.3). Control
            arm only, for the same reason: the other families carry a fixed pair.
        keep_up: suppress the idle watchdog after this run (use for a long batch).
        gender: "male" | "female". One run is one gender — the OUTFIT pool is filtered to
            match the personas. Omit to alternate from the last run. The non-outfit
            families are NEVER gender-filtered: a shirt on the floor has no gender and its
            filename has no mens_/womens_ prefix, so filtering would silently empty the
            pool and the run would exit clean having measured nothing.

        folders: WHICH PHOTO FAMILIES THIS RUN COVERS. Comma-separated family ids or Drive
            folder NAMES, or "all" for every one of them in a SINGLE batch. Omit for the
            outfit control arm alone, which is exactly what this tool did before the
            argument existed. Known families:

              outfit_control      "Eura Visual QA (pipeline)"   ~85 photos, a person wearing an outfit
              flat_garment        "Eura flat garments"          one garment laid flat
              single_item         "Eura Single Item Hold Up"    one item held up to the camera
              product_screenshot  "Eura Product page/ Screenshot"  a retailer's product page
              celebrity           "Eura celebrity"              someone else's outfit
              junk                "Eura Junk/Non-clothing"      no clothing in frame at all
              degraded            "Eura Degraded Quality"       too dark / blurred / cropped to read

            EACH FAMILY CARRIES ITS OWN SCENARIO PAIR (harness/pipeline_audit/families.py).
            The outfit bank's questions are outfit-shaped, and "is this too casual for
            dinner?" asked of a jacket on a bed is not a hard case, it is a nonsense one.
            A folder with no registered scenario set is REFUSED rather than defaulted.

            ALL SEVEN IN ONE INVOCATION is the intended use with keep_up=False: the box's
            idle watchdog would stop it between sequential waves, so one batch is what lets
            it shut itself down when the tests finish.

        dry_run: VALIDATE AND STOP. Resolves the folders, confirms each one exists in Drive
            and is non-empty, and reports the photo count and scenario ids per family —
            without starting the instance and without a single pipeline call. Same boundary
            as run_coach's: everything above it is free, everything below it costs money.

    Auto-starts EC2 if stopped. Returns immediately with a run handle — a
    10-photo audit is 180 calls and takes 30-50 minutes, far past any SSH
    timeout, so the run is detached. Poll ec2_status(), then get_audit_report().
    """
    try:
        from harness.pipeline_audit import families as fam_mod

        # Resolved BEFORE the box boots. The run is detached, so an unknown folder name
        # would otherwise start an instance, report "started", and die on the box.
        try:
            fam_ids = fam_mod.resolve_all(folders)
        except fam_mod.FamilyError as e:
            return {"error": str(e)}

        if dry_run:
            return _audit_dry_run(fam_ids, count, mix_rate, gender, keep_up)

        # EVERY CHECK ABOVE THIS LINE IS FREE; EVERYTHING BELOW IT COSTS MONEY.
        cfg = _cfg()
        # See run_scenario: `state == running` is not readiness.
        boot = ec2_lifecycle.start(cfg, wait=True)
        if not boot.get("ssh_ready"):
            return {"error": "EC2 did not become ready in time", "boot": boot}
        host = ec2_lifecycle.resolve_host(cfg)

        # NO vLLM PRE-FLIGHT HERE. The audit drives the six inspect_* stages, which
        # call OpenAI and Anthropic — it never touches the local Qwen. An earlier
        # version gated here on the wrong assumption, which meant a slow-loading or
        # dead vLLM blocked audits that did not need it, after waiting 5 minutes to
        # find out. `grep -rn vllm harness/pipeline_audit/` is empty.

        # The photo TOTAL, so the returned ETA describes the batch rather than the outfit arm.
        # Best-effort and never fatal: a laptop with no Drive credentials still fires the run,
        # it just gets the old count-based estimate. The box does its own listing regardless.
        _photos = None
        try:
            _photos = sum(
                min(count, len(drive_client.list_folder_images(fam_mod.folder_of(f))))
                if f == fam_mod.CONTROL
                else len(drive_client.list_folder_images(fam_mod.folder_of(f)))
                for f in fam_ids
            )
        except Exception:  # noqa: BLE001 — an ETA is not worth failing a launch over
            pass

        result = ssh_runner.trigger_audit(
            cfg, host, count=count, mix_rate=mix_rate, keep_up=keep_up, gender=gender,
            folders=",".join(fam_ids) if folders else None, photos=_photos,
        )
        result["families"] = fam_ids
        if boot.get("action") == "started":
            result["boot"] = boot
        return result
    except Exception as e:  # noqa: BLE001
        return _err(e)


def _audit_dry_run(fam_ids: list[str], count: int, mix_rate: float,
                   gender: str | None, keep_up: bool) -> dict:
    """A7 for the audit: folder exists, folder non-empty, scenario set present — all of it
    answerable from Drive alone, which is the point. A folder that lists empty writes a
    perfectly valid batch of zero photos and exits clean, so "the pool is there" is the
    single check most worth paying nothing for.

    Drive being unreachable is REPORTED, not swallowed and not fatal: a laptop with no
    credentials can still validate the family names and the scenario sets, and saying
    "unchecked" is honest where saying "ok" would not be.
    """
    from harness.pipeline_audit import families as fam_mod

    out: dict[str, Any] = {"dry_run": True, "families": {}}
    # PER FOLDER, NOT ONCE FOR THE RUN. A first version latched a single `drive_error` and
    # marked every later family "unchecked", so one mistyped folder name hid the state of
    # the five behind it — and a run of seven folders reported two of them as unknown when
    # the only actual fault was in the first.
    credentials_error: str | None = None
    for fid in fam_ids:
        folder = fam_mod.folder_of(fid)
        entry: dict[str, Any] = {
            "folder": folder,
            "gender_filtered": fam_mod.FAMILIES[fid]["gender_filtered"],
            "scenarios": (
                "chosen per photo by the shared selector" if fid == fam_mod.CONTROL
                else [s["id"] for s in fam_mod.scenarios_for(fid)]
            ),
        }
        try:
            images = [] if credentials_error else drive_client.list_folder_images(folder)
            if credentials_error:
                entry["photos_in_folder"] = "unchecked"
            else:
                entry["photos_in_folder"] = len(images)
                if not images:
                    entry["problem"] = "FOLDER IS EMPTY — this family would measure nothing"
                dupes = _duplicate_stems(images)
                if dupes:
                    # A6. Reported here as well as raised on the box, because "two files
                    # share a name" is a thing to fix before a 40-minute batch, not a
                    # stack trace 20 minutes into one.
                    entry["problem"] = (
                        f"ambiguous filenames: {', '.join(sorted(dupes))} — resolution is by "
                        "name, so any cell citing one would be unattributable"
                    )
        except drive_client.DriveError as e:
            # A MISSING FOLDER IS A PROBLEM; MISSING CREDENTIALS ARE NOT. The first is the
            # caller's typo or a folder nobody created, and it fails the validation. The
            # second says only that THIS laptop cannot look — the box has the same token
            # and can still run it — so it is reported as unchecked and stops further
            # lookups rather than being repeated seven times.
            if "no Drive folder named" in str(e):
                entry["photos_in_folder"] = 0
                entry["problem"] = str(e)
            else:
                credentials_error = f"{type(e).__name__}: {e}"
                entry["photos_in_folder"] = "unchecked"
        except Exception as e:  # noqa: BLE001 — a dead token must not read as a bad folder
            credentials_error = f"{type(e).__name__}: {e}"
            entry["photos_in_folder"] = "unchecked"
        out["families"][fid] = entry

    problems = [f"{fid}: {e['problem']}" for fid, e in out["families"].items() if e.get("problem")]
    out["would_run"] = {
        "families": fam_ids,
        "count": count,
        "mix_rate": mix_rate,
        "gender": gender or "alternating",
        "keep_up": keep_up,
    }
    if credentials_error:
        out["drive_unchecked"] = credentials_error
    if problems:
        out["problems"] = problems
    out["note"] = (
        "validated only — no instance started, no pipeline call, nothing spent."
        + (f" {len(problems)} problem(s) found." if problems else "")
    )
    return out


def _duplicate_stems(images: list[dict]) -> set[str]:
    """Names that more than one file in the folder resolves from. Matching rule mirrors
    `board_mcp.pipeline_inspect.load_image` — stem, case-folded — so this cannot disagree
    with what the box will do with the same folder."""
    seen: dict[str, int] = {}
    for f in images:
        stem = str(f.get("name", "")).lower().rsplit(".", 1)[0]
        seen[stem] = seen.get(stem, 0) + 1
    return {s for s, n in seen.items() if n > 1}


@mcp.tool()
def get_phase_c_data(run_ids: str) -> dict:
    """The DATA half of the Phase C report: per run, per turn, raw and unsummarised.

    Args:
        run_ids: comma-separated coach run ids, e.g. the five non-outfit runs plus the six
            outfit runs. Order is preserved.

    Emits exactly what board #28 asked for: per-run scorecards, the three negative controls
    RUN AS CONTROLS rather than as summary statistics, per-turn latency as recorded
    (including the reasoner phase split and the coaching call, unaggregated), intent_addressed
    per turn and per act, A1 grounding provenance per turn, and every turn-level error
    VERBATIM with its full signature.

    NOTHING IS ROLLED INTO A RATE except where a control's threshold is a rate. The standing
    rule is read transcripts, not scorecards — this exists to be checked against the
    transcripts rather than to replace them, and a summarised error loses the signature that
    made the audit and the crossed replay turn out to share a failure.
    """
    try:
        from harness import phase_c_data

        ids = [r.strip() for r in (run_ids or "").split(",") if r.strip()]
        if not ids:
            return {"error": "run_ids is empty — pass a comma-separated list of coach run ids"}
        return phase_c_data.load_and_build(
            ids, drive_client.get_file_text, drive_client.list_runs
        )
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def get_trial_report(run_id: str | None = None, trial: str | None = None) -> dict:
    """Read an A3 or A4 result by the run_id `run_latency_trial` / `run_crossed_replay` returned.

    Args:
        run_id: e.g. "trial-latency-558519ba". Omit to take the newest of `trial`.
        trial: "latency" | "crossed" — which kind, when the id has been lost.

    Returns the summary, cell count, and whether the run aborted (with the reason). The full
    per-cell record stays in the file; this is what you read to decide whether to open it.

    WHY THIS EXISTS. A3 uploaded successfully and was unretrievable by every discovery path
    there was — `get_audit_report` matches `audit_*.html` and `run_*.json`, and the trials
    wrote `latency_trial_<epoch>.json`. Uploading and being findable are different properties
    and only one of them was tested.
    """
    try:
        return drive_client.get_trial_report(run_id=run_id, trial=trial)
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def run_latency_trial(reps: int = 20, keep_up: bool = True, persona: str = "test_audit_jordan",
                      dry_run: bool = False) -> dict:
    """A3 — where the ~10.5s actually goes. Fire this BEFORE run_crossed_replay.

    Identical image, identical prompt, identical occasion, 2x2 cells (cold x warm, short x
    long context), `reps` per cell. Reports median / p90 / p95 per phase — never a mean,
    because the mean of a tailed distribution describes a run nobody had.

    Args:
        reps: repetitions per cell (default 20, the plan's floor). 4 cells, so 20 reps is
            80 measured turns and 240 total once the long-context filler is counted.
        keep_up: suppress the box's idle watchdog. TRUE by default here — A3 is the first
            of two runs and the box must survive to take A4.
        persona: held constant; taste identity is injected into the coaching prompt, so a
            different persona is a different token count on the long pole.
        dry_run: print the grid and stop, without starting the instance.

    WHAT IT CANNOT REPORT, said here rather than discovered in the output:
    `time_to_first_audio_ms`. The harness has no TTS and no transport, so the user-perceived
    wait is not measurable from it — A2's live instrumentation is what closes that gap. Every
    number this returns is server-side.

    Auto-starts EC2. Detached: 240 turns is far past any SSH timeout. Poll ec2_status(),
    then read the JSON from the 'Eura Coaching Audit' Drive folder.
    """
    return _fire_trial("latency", reps=reps, keep_up=keep_up, persona=persona, dry_run=dry_run)


@mcp.tool()
def run_crossed_replay(reps: int = 3, keep_up: bool = False, persona: str = "test_audit_jordan",
                       images: int = 5, dry_run: bool = False) -> dict:
    """A4 — separates image determinism, prompt templating, intent loss and rewriter collapse.

    5 images x 5 intents (overall / change / focal / doubt / reject) x `reps`. Captures
    OBSERVATION, the verdict artifact, the RAW pre-rewriter line and the shipped line
    separately per cell.

    THE RAW CAPTURE IS THE POINT. Phase 0 established `scrub_phrase_tics` collapsing two
    differently-worded generations into one identical string, so without the pre-rewriter
    line a prompt fix can be applied to a rewriter defect. Using a different photo per cell
    does NOT identify the responsible layer; this does.

    Args:
        reps: repetitions per cell (default 3, the plan's floor) — 75 cells, 120 turns.
        keep_up: FALSE by default. A4 runs second, so the last run lets the box shut itself
            down, which is how board #11 asked for it.
        persona: held constant across the grid.
        images: how many of the five pinned images to cross (default all 5). The original
            batch used three distinct images with one in four of five packs, which confounded
            every cross-image finding — five is the correction, not a preference.
        dry_run: print the grid and stop, without starting the instance.

    This sets W2's per-act baseline. If it says 75%, W2 shrinks to focal_query and doubt.
    It also answers whether the closing tail is model, exemplar or rewriter, which unblocks W3.

    Auto-starts EC2. Detached. Poll ec2_status(), then read the JSON from Drive.
    """
    return _fire_trial("crossed", reps=reps, keep_up=keep_up, persona=persona,
                       images=images, dry_run=dry_run)


def _fire_trial(trial: str, *, reps: int, keep_up: bool, persona: str,
                images: int = 5, dry_run: bool = False) -> dict:
    """Shared launch path. EVERY CHECK ABOVE THE BOOT IS FREE; EVERYTHING BELOW COSTS MONEY —
    the same boundary run_pipeline_audit and run_coach draw."""
    try:
        if reps < 1:
            return {"error": f"reps must be >= 1, got {reps}"}
        if dry_run:
            # SYNCHRONOUS. The first version called `asyncio.run()` here, and every MCP tool
            # body already runs INSIDE the server's event loop — so dry_run raised "cannot be
            # called from a running event loop" and was the one call that could not be made.
            # The grid is arithmetic over module constants; it never needed a loop, and
            # detecting the running loop to reuse it would have kept the mistake.
            from harness.trials import crossed as _crossed
            from harness.trials import latency as _latency

            if trial == "latency":
                return {**_latency.plan(reps=reps, persona=persona), "dry_run": True}
            return {**_crossed.plan(reps=reps, persona=persona, images=images), "dry_run": True}

        cfg = _cfg()
        # See run_scenario: `state == running` is not readiness.
        boot = ec2_lifecycle.start(cfg, wait=True)
        if not boot.get("ssh_ready"):
            return {"error": "EC2 did not become ready in time", "boot": boot}
        host = ec2_lifecycle.resolve_host(cfg)

        result = ssh_runner.trigger_trial(
            cfg, host, trial=trial, reps=reps, keep_up=keep_up, persona=persona, images=images
        )
        if boot.get("action") == "started":
            result["boot"] = boot
        return result
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def get_audit_report(date: str | None = None, format: str = "html",
                     family: str | None = None) -> str | dict:
    """Fetch a pipeline audit report from Drive.

    Args:
        date: YYYY-MM-DD. Omit for the most recent report.
        format:
            "html" (default) the document, falling back to the pointer over 30KB.
            "url" never downloads the body; returns {url, drive_file_id,
                filename, size_bytes}. Cheapest — use it to say WHICH report ran.
            "inline" the document always, whatever the size. Use this when you
                are going to RENDER the report as an artifact for someone to
                read, which is the only way to actually look at one.
            "family" ONE photo family's cells, rebuilt from the run doc.
                Needs `family`. This is how a multi-family audit is read at all.
        family: which photo family — outfit_control, flat_garment, held_garment,
            product_screenshot, third_party, junk, degraded. A family id, a Drive
            folder name, or a folder id. An unknown one is an ERROR, never the
            control arm: silently returning the outfit photos would look plausible
            and say nothing new, because that is the family already read.

    IMPORTANT — the Drive url is not viewable. Drive previews an .html file as
    SOURCE TEXT rather than as a page, so handing someone that link shows them
    markup. To put a report in front of a human: call format="inline", publish
    the HTML as an artifact, and give them the artifact link instead.

    Reports run 55-75KB, and routing that through a chat costs ~15-18K tokens,
    so "url" stays the default path for merely identifying a run. The 2026-08-27
    multi-family audit is 655KB — unreadable whole through any chat interface,
    which is why format="family" exists.
    """
    try:
        if format == "family":
            # `date` names the RUN DOC on this path, not the HTML — the family slice
            # rebuilds from run_<date>.json and never reads the report.
            return drive_client.get_audit_report(
                f"run_{date}.json" if date else None, fmt="family", family=family
            )
        name = f"audit_{date}.html" if date else None
        return drive_client.get_audit_report(name, fmt=format, family=family)
    except Exception as e:  # noqa: BLE001
        return f"ERROR: {type(e).__name__}: {e}"


@mcp.tool()
def release_box() -> dict:
    """END A MANIFEST HERE. Clears the keep-up marker so the box stops itself, and runs nothing.

    `keep_up=False` rides on the last run of a wave and clears the marker as the FIRST thing that
    run does on the box. In the Phase F wave the last run was refused by run_coach's own pre-flight
    before any ssh happened, so the marker was never cleared and the box idled until it was stopped
    by hand. Every argument run_coach validates is another way for the last run to leave the box up.

    This takes no arguments, so there is nothing about it to refuse. Fire it after the final
    `keep_up=True` run instead of setting `keep_up=False` on a run that can fail.
    """
    try:
        cfg = _cfg()
        host = ec2_lifecycle.resolve_host(cfg)
        if not host:
            # NOT AN ERROR. No host means no box, which means nothing is running up a bill —
            # the state this tool exists to reach. Reporting it as a failure would have a
            # caller retry a manifest tail that is already done.
            return {"released": True, "note": "no running instance — nothing to release"}
        return ssh_runner.release_box(cfg, host)
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}


@mcp.tool()
def run_coach(
    persona: str = "smoke_jordan",
    turns: int = 6,
    cold: bool = False,
    server: str = "eura",
    keep_up: bool = False,
    ref: str = "main",
    occasion: str = "",
    in_play: str = "",
    pack: str = "",
    messy: bool = False,
    onboarding: bool = False,
    shop: str = "default",
    shop_async: str = "immediate",
    verdict_photo: str = "",
    photo_folder: str = "",
    photo_turn: int = 1,
    dry_run: bool = False,
) -> dict:
    """Run the BUILD LOOP on EC2 — Qwen plays the user, Eura coaches, auto-starting the box.

    Args:
        persona: persona id under harness/personas/ (default smoke_jordan).
        turns:   coaching turns. EVERY turn is a real controller call — this is the meter.
        onboarding: run REAL onboarding first and coach the SAME user, unreset and
                 unseeded — the cold-start chain. The path 100% of TestFlight users walk:
                 a blank account, onboarding, then a first coaching turn on whatever she
                 actually learned. Overrides `cold`, which describes a seed that does not
                 happen here. Costs ~7 extra Qwen turns (free, on the box's own GPU).
        cold:    True seeds NO wardrobe, so she has to ask what he owns before she can
                 substitute from it. That is the real product condition (there is no
                 closet upload) and the only setting under which "did she ask?" means
                 anything. False (WARM) seeds `owns` and is the easier, cheaper run.
        server:  "eura" (eura-profile-injection, prod-shaped) or "sandbox" (durable loop).
        pack:    a SCRIPTED pack from harness/coach_drive.PACKS. The user's turns are
                 fixed lines rather than Qwen, so the run is reproducible and every
                 turn is still a real metered controller call. A pack OWNS its
                 occasion and turn count, so `occasion`/`turns` are ignored with one.
                 Until this argument existed, every pack was laptop-only — the
                 scenario-coverage packs could not reach the batch they were built
                 for.
        shop:    the COMMERCE GATE for the run — "default" | "on" | "off". "default"
                 inherits EURA_SHOP_ENABLED, which is OFF both in main and on the box, so
                 every run before this argument existed measured the deflection arm and
                 nothing else. "on" runs the real product search: REAL SerpAPI CALLS, one
                 per shop turn, and the products land in run.json and shop_report.html.
        shop_async: "immediate" (default) awaits the background search and narrates the
                 products INSIDE the turn, so a five-turn pack actually observes them.
                 "deferred" is the prod-shaped later-turn narration and normally ends the
                 run before anything is returned — correct for testing the bridge, useless
                 for grading products.
        verdict_photo: SHOW HER A PHOTO ON A TURN. A Drive FILENAME (resolved in
                 `photo_folder`) or a local path. This runs the REAL reasoner —
                 OBSERVATION -> READ -> ROOM -> TASTE -> CALL — on actual pixels and hands
                 the verdict to coaching, unlike the scripted `camera_result` path, which
                 is text over a stub frame and tests no vision at all.

                 WHY IT MATTERS THAT THIS IS PASSTHROUGH AND NOT NEW CAPABILITY: the
                 profile-injection server's `send_message` has taken `verdict_photo` since
                 the coaching-fork seam landed. There was simply no path to it from a run
                 trigger, so every scenario ever fed to her through this door was TEXT —
                 six coaching rounds, four reviews and three validation waves without one
                 test of the interaction the product is built around.

        photo_folder: the Drive folder the filename lives in, e.g. "Eura flat garments".
                 A Drive NAME rather than a path is what makes a run reproducible on
                 another machine; resolution is local-first, so a real path still works.

        photo_turn: WHICH turn carries the photo (default 1). Position is the variable this
                 exists for: turn 1 is a photo with no context, a later turn is a photo
                 after the occasion is established. A pack that PINS ITS OWN images owns
                 them the way it owns its occasion — passing `verdict_photo` alongside one
                 is refused rather than merged, because the two describe different tests.

        messy:   brief Qwen to be terse, vague and self-contradictory. Ignored with a
                 pack, which carries its own words.
        occasion: overrides the seeded occasion.
        in_play:  overrides what the persona believes they are working on. Leave empty and
                  it is DERIVED from `occasion` — which is the fix for I4. These were two
                  independent defaults, and this trigger forwarded only `occasion`, so
                  every overridden run put a contradiction in the persona brief:
                  "getting ready for: a funeral service / working on: figuring out a
                  first date outfit". That is why all 14 runs in the 2026-08-20 batch
                  opened on a dual occasion.

        dry_run: VALIDATE AND STOP. Runs every argument check and returns what WOULD be
                 fired — persona, pack, closet, gate, ref — without starting the instance,
                 without vLLM, and without a coaching call. `{"dry_run": true}` in the
                 return is the marker that nothing ran.

                 WHY IT EXISTS (board NON-OUTFIT-SCENARIOS-2026-08-26, posts 7 and 8). This
                 door validates its arguments and THEN boots a machine, with no way to reach
                 the first half without paying for the second. A unit test written to check
                 that nine new packs were reachable called it expecting a validation error,
                 did not get one — a registered pack passes, and none of those packs bound a
                 persona — and fired NINE detached runs at the box. They died in argparse on
                 `main`, which did not have the packs, so nothing was spent; against a branch
                 that HAD them it would have been nine full runs, one with commerce on. The
                 saving grace was luck.

                 So: anything that wants to know whether a call is well-formed asks with
                 dry_run=True. Nothing else in the harness should have to guess.

    Returns immediately with a run handle; the run is detached and outlives the SSH
    session. Poll ec2_status(), then tail_run_log(log_path) for the scorecard —
    which counts the MCP's own per-turn build_loop grading (proposed / named a piece /
    asked the gap / capability leaks), not a second opinion of her prose.
    """
    try:
        # Checked BEFORE the box is started, because the run is detached: an argument
        # the driver rejects would otherwise boot an instance, report "started", and
        # die on the box seconds later with the caller none the wiser. Inside the
        # try so a non-numeric `turns` reports like every other failure here — this
        # module's rule is that a harness door reports, never raises into the client.
        if server not in ("eura", "sandbox"):
            return {"error": f"server must be 'eura' or 'sandbox', got {server!r}"}
        # Validated here with the rest, and for the same reason: the run is DETACHED, so a
        # bad value would boot an instance, report "started", and die on the box.
        if shop not in ("default", "on", "off"):
            return {"error": f"shop must be 'default', 'on' or 'off', got {shop!r}"}
        if shop_async not in ("immediate", "deferred"):
            return {"error": f"shop_async must be 'immediate' or 'deferred', got {shop_async!r}"}
        # `sandbox_coach` has no shop_async argument — it owns its own job lifecycle. Saying
        # so here beats a run whose products silently never arrive.
        if server == "sandbox" and shop_async != "immediate":
            return {"error": "shop_async applies to server='eura' only; sandbox_coach has no such argument"}
        if int(turns) < 1 and not pack:
            return {"error": f"turns must be at least 1, got {turns}"}
        # Validated HERE, before the box boots, for the reason the comment above
        # gives: the run is detached, so a bad argument would otherwise start an
        # instance, report "started", and die on the box with the caller none the
        # wiser. A pack name is the easiest thing in this signature to typo.
        from harness.coach_drive import PACKS

        # SHARED WITH `eura_mcp._resolve_photo` (Phase G, W0.5). Imported here rather than at
        # module scope because `backend/` is not on the path from the repo root, and reported
        # rather than swallowed: a pre-flight that silently loses half its resolver is the defect
        # this fixes.
        try:
            import sys as _sys
            from pathlib import Path as _P

            _backend = str(_P(__file__).resolve().parents[2] / "backend")
            if _backend not in _sys.path:
                _sys.path.insert(0, _backend)
            from eura_mcp.photo_paths import resolve_local as _resolve_local
        except Exception as _e:  # noqa: BLE001
            return {
                "error": (
                    f"pre-flight cannot import the photo resolver it must agree with "
                    f"({type(_e).__name__}: {_e}). Refusing to fire rather than guess at paths."
                )
            }

        if pack:
            if pack not in PACKS:
                return {
                    "error": f"unknown pack {pack!r} — choose from {', '.join(sorted(PACKS))}"
                }
            required = (PACKS[pack].get("persona") or "").strip()
            if required and required != persona:
                return {
                    "error": (
                        f"pack {pack!r} requires --persona {required}; got {persona!r}. "
                        "A pack whose user turns name garments only one persona owns is "
                        "incoherent against any other, and measures nothing."
                    )
                }
        # A7 — THE PHOTO ARGUMENTS, VALIDATED ON THE FREE SIDE OF THE LINE. Folder exists,
        # folder non-empty, image resolvable, no ambiguous name: every one of those is
        # answerable from Drive without starting an instance, and each is a way for a photo
        # run to come back looking like a finding about Eura when it is a finding about the
        # arguments. A pack's pinned images are checked the same way — the pack is the
        # likelier source of a stale filename, because it was written once and read later.
        pack_images = dict((PACKS[pack].get("images") or {})) if pack else {}
        run_turns = len(PACKS[pack]["replies"]) if pack else int(turns)

        if verdict_photo and pack_images:
            pinned = ", ".join(f"turn {k}: {v}" for k, v in sorted(pack_images.items()))
            return {
                "error": (
                    f"pack {pack!r} pins its own images ({pinned}); verdict_photo would "
                    "describe a different test. Drop one."
                )
            }
        if verdict_photo and server != "eura":
            return {
                "error": (
                    f"verdict_photo needs server='eura'; sandbox_coach has no such argument "
                    f"(got {server!r})"
                )
            }
        if verdict_photo and not (1 <= int(photo_turn) <= run_turns):
            return {
                "error": (
                    f"photo_turn={photo_turn} is outside this run's {run_turns} turns — the "
                    "photo would never be sent, and the run would score clean having shown "
                    "her nothing."
                )
            }

        # {turn: (filename, folder)} for everything this run would show her.
        planned_photos: dict[int, tuple[str, str]] = {}
        if verdict_photo:
            planned_photos[int(photo_turn)] = (verdict_photo, photo_folder)
        elif pack_images:
            pack_folder = PACKS[pack].get("photo_folder") or photo_folder
            planned_photos = {int(k): (str(v), pack_folder) for k, v in pack_images.items()}

        photo_checks: dict[str, Any] = {}
        for n, (fname, folder) in sorted(planned_photos.items()):
            if not folder:
                # A local path is legitimate; a bare filename with nowhere to look is not.
                #
                # W0.5 (Phase G) — THIS ASKS THE RESOLVER THAT WILL RUN, rather than
                # reimplementing its first branch. It used to be `Path(fname).is_file()`, which is
                # one of the TWO candidates `eura_mcp._resolve_photo` tries, and the missing one is
                # the backend-relative branch. `nonfashion_black_frame` and
                # `nonfashion_text_screenshot` pin `data/diagnostic_nonfashion/...`; both files
                # were tracked and on the branch; both runs were rejected HERE, by the guard that
                # exists to protect them, and the round report booked it as a behaviour finding
                # about A10. Register entry 19.
                _local = _resolve_local(fname)
                if _local:
                    photo_checks[f"turn {n}"] = {
                        "photo": fname,
                        "source": "local path",
                        "path": _local,
                    }
                    continue
                return {
                    "error": (
                        f"turn {n} names {fname!r} with no photo_folder, and it is not a file "
                        "on this machine — a Drive filename needs the folder it lives in."
                    )
                }
            try:
                hit = drive_client.resolve_photo(fname, folder)
                photo_checks[f"turn {n}"] = {
                    "photo": hit["name"], "folder": folder, "drive_id": hit["id"]
                }
            except drive_client.AmbiguousImageName as e:
                return {"error": str(e)}
            except drive_client.DriveError as e:
                # Distinguishable on purpose: "not in the folder" is a caller error and
                # "no credentials on this laptop" is not. Reported either way, fatal only
                # for the first, because a box with credentials can still run it.
                if "no image named" in str(e) or "no Drive folder named" in str(e):
                    return {"error": str(e)}
                photo_checks[f"turn {n}"] = {
                    "photo": fname, "folder": folder, "drive_unchecked": str(e)
                }

        # BOARD #30 — THE PERSONA HAS TO EXIST. This door accepted any string: a dry run with
        # a name that is not in the roster validated clean, and a real run would have fired
        # and produced something indistinguishable from the other six in a wave. Refused with
        # the roster in the message, the way the trials refuse, and checked HERE so it costs
        # nothing to find out.
        try:
            from harness.scenario import ScenarioError, available_personas, resolve_persona

            persona = resolve_persona(persona)
        except ScenarioError as e:
            return {"error": str(e), "roster": available_personas()}

        # EVERY CHECK ABOVE THIS LINE IS FREE; EVERYTHING BELOW IT COSTS MONEY. The boundary is
        # deliberate and is the whole point of the flag — see the docstring.
        if dry_run:
            return {
                "dry_run": True,
                "would_run": {
                    "persona": persona,
                    # Named in the dry run for the same reason the trials name resolved_user_id:
                    # a validated persona and an unvalidated one must not read the same.
                    "persona_in_roster": True,
                    "pack": pack or None,
                    "turns": run_turns,
                    "closet": "onboarded" if onboarding else ("cold" if cold else "warm"),
                    "server": server,
                    "shop": shop,
                    "shop_async": shop_async,
                    "ref": ref,
                    "occasion": (PACKS[pack]["occasion"] if pack else occasion) or None,
                    "photos": {str(n): p for n, p in
                               ((n, v[0]) for n, v in sorted(planned_photos.items()))} or None,
                },
                "photo_checks": photo_checks or None,
                "note": "validated only — no instance started, no vLLM, no coaching call, nothing spent.",
            }

        cfg = _cfg()
        # See run_scenario: `state == running` is NOT proof the box is usable.
        boot = ec2_lifecycle.start(cfg, wait=True)
        if not boot.get("ssh_ready"):
            return {"error": "EC2 did not become ready in time", "boot": boot}
        host = ec2_lifecycle.resolve_host(cfg)
        # Qwen writes every user turn here, so unlike the pipeline audit this run
        # genuinely depends on vLLM. Starting before it serves produces a detached
        # failure that still writes a log.
        vllm = ssh_runner.await_vllm(cfg, host)
        if not vllm.get("vllm_serving"):
            return {
                "error": f"vLLM is not serving (http {vllm.get('vllm_http')}) — coaching run not started",
                "status": vllm,
                "boot": boot,
            }
        result = ssh_runner.trigger_coach(
            cfg,
            host,
            persona=persona,
            turns=turns,
            cold=cold,
            server=server,
            keep_up=keep_up,
            ref=ref,
            occasion=occasion,
            in_play=in_play,
            pack=pack,
            messy=messy,
            onboarding=onboarding,
            shop=shop,
            shop_async=shop_async,
            verdict_photo=verdict_photo,
            photo_folder=photo_folder,
            photo_turn=photo_turn,
        )
        if photo_checks:
            result["photo_checks"] = photo_checks
        if boot.get("action") == "started":
            result["boot"] = boot
            result["note"] = (
                result.get("note", "")
                + " EC2 was started for this run; the first turn also pays model warm-up."
            )
        return result
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def run_mart(
    persona: str = "smoke_jordan",
    turns: int = 5,
    tier: str = "cold",
    keep_up: bool = False,
    ref: str = "main",
) -> dict:
    """Run the MART loop on EC2 — Qwen reacts to drop after drop, auto-starting the box.

    Args:
        persona: persona id under harness/personas/.
        turns:   mart drops. EVERY drop is a real product search — this is the meter.
        tier:    budget tier passed through to mart_surface.

    The mart's contract is that a soft signal REPEATED becomes a hard avoid, so a
    single drop cannot evaluate it; the scorecard reports whether a stated preference
    reached the NEXT drop, against churn as the control. Detached — poll ec2_status(),
    then tail_run_log(log_path).
    """
    try:
        if int(turns) < 1:
            return {"error": f"turns must be at least 1, got {turns}"}
        cfg = _cfg()
        boot = ec2_lifecycle.start(cfg, wait=True)
        if not boot.get("ssh_ready"):
            return {"error": "EC2 did not become ready in time", "boot": boot}
        host = ec2_lifecycle.resolve_host(cfg)
        vllm = ssh_runner.await_vllm(cfg, host)
        if not vllm.get("vllm_serving"):
            return {
                "error": f"vLLM is not serving (http {vllm.get('vllm_http')}) — mart run not started",
                "status": vllm,
                "boot": boot,
            }
        result = ssh_runner.trigger_mart(
            cfg, host, persona=persona, turns=turns, tier=tier, keep_up=keep_up, ref=ref
        )
        if boot.get("action") == "started":
            result["boot"] = boot
        return result
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def tail_run_log(log_path: str, lines: int = 40) -> str:
    """Tail a live run's log on EC2 — useful while a scenario is still going."""
    try:
        cfg = _cfg()
        host = ec2_lifecycle.resolve_host(cfg)
        return ssh_runner.tail_log(cfg, host, log_path, lines=lines)
    except Exception as e:  # noqa: BLE001
        return f"ERROR: {type(e).__name__}: {e}"


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
