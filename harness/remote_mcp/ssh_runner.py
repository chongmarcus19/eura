"""Trigger harness runs on EC2 over SSH, and read back status.

SSH runs IN-PROCESS via paramiko. It used to shell out to an `ssh` binary, which
made every call depend on the machine and the launcher — see `_connect`.
"""

from __future__ import annotations

import os
import shlex
import time
import uuid
from typing import Any

from .config import Config


class SSHError(RuntimeError):
    pass


def _load_key(cfg: Config):
    """Load the private key, trying each type rather than guessing from the name.

    The file is a PEM RSA key despite its `.cer` extension, so extension-based
    detection is useless here.
    """
    import paramiko

    last: Exception | None = None
    for cls in (paramiko.RSAKey, paramiko.Ed25519Key, paramiko.ECDSAKey):
        try:
            return cls.from_private_key_file(cfg.ssh_key)
        except Exception as e:  # noqa: BLE001
            last = e
    raise SSHError(
        f"could not load private key {cfg.ssh_key!r} as RSA/Ed25519/ECDSA: {last}"
    )


def _connect(cfg: Config, host: str, timeout: int):
    """Open a paramiko client.

    Deliberately NOT a subprocess. Shelling out to an `ssh` binary made the
    harness depend on things that differ per machine and per launcher — which
    `ssh` is first on PATH, whether the GUI process passed ProgramData through,
    whether the child inherited a stdin pipe it then hung on at teardown, and
    whether killed clients orphaned and ate sshd's MaxStartups slots. Every one
    of those was a real failure, and none of them is reachable from here.
    """
    try:
        import paramiko
    except ImportError as e:
        raise SSHError(
            "paramiko not installed — pip install -r harness/remote_mcp/requirements.txt"
        ) from e

    client = paramiko.SSHClient()
    # Mirror StrictHostKeyChecking=accept-new: trust a first sighting, but a key
    # that CHANGED raises BadHostKeyException rather than being accepted.
    known = os.path.expanduser("~/.ssh/known_hosts")
    if os.path.isfile(known):
        try:
            client.load_host_keys(known)
        except Exception:  # noqa: BLE001
            client.load_system_host_keys()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            hostname=host,
            username=cfg.ssh_user,
            pkey=_load_key(cfg),
            timeout=min(timeout, 30),
            banner_timeout=min(timeout, 30),
            auth_timeout=min(timeout, 30),
            allow_agent=False,  # never consult an agent; the key is explicit
            look_for_keys=False,  # and never wander through ~/.ssh
        )
    except Exception as e:  # noqa: BLE001
        client.close()
        raise SSHError(f"{type(e).__name__}: {e}") from e
    return client


def run_ssh(cfg: Config, host: str, remote_cmd: str, timeout: int = 60) -> str:
    client = _connect(cfg, host, timeout)
    try:
        _, stdout, stderr = client.exec_command(remote_cmd, timeout=timeout)
        # Close the write side immediately. This is the in-process equivalent of
        # ssh -n, and the reason the old subprocess path could hang forever after
        # the remote command had already finished.
        stdout.channel.shutdown_write()
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        rc = stdout.channel.recv_exit_status()
    except SSHError:
        raise
    except Exception as e:  # noqa: BLE001
        raise SSHError(f"ssh command failed: {type(e).__name__}: {e}") from e
    finally:
        client.close()
    if rc != 0:
        raise SSHError(f"ssh exited {rc}: {(err or out).strip()[:500]}")
    return out


def ssh_diagnostics(cfg: Config, host: str | None = None) -> dict[str, Any]:
    """Facts about how this process would connect. Returned in-band, because an
    MCP server's stderr is not somewhere the caller can read."""
    try:
        import paramiko

        paramiko_version = paramiko.__version__
    except ImportError:
        paramiko_version = None
    return {
        "transport": "paramiko (in-process)",
        "paramiko_version": paramiko_version,
        "key_path": cfg.ssh_key,
        "key_exists": os.path.isfile(cfg.ssh_key),
        "key_readable": os.access(cfg.ssh_key, os.R_OK)
        if os.path.isfile(cfg.ssh_key)
        else False,
        "ssh_user": cfg.ssh_user,
        "cwd": os.getcwd(),
        "user": os.environ.get("USERNAME") or os.environ.get("USER"),
        "known_hosts": os.path.expanduser("~/.ssh/known_hosts"),
        "known_hosts_exists": os.path.isfile(os.path.expanduser("~/.ssh/known_hosts")),
        "host": host,
    }


def probe_ssh(
    cfg: Config, host: str, connect_timeout: int = 5, timeout: int = 25
) -> dict[str, Any]:
    """Localise an ssh failure to a layer, from inside the calling process.

    Phases are reported individually so a failure names itself instead of
    arriving as one opaque timeout:

      tcp        raw socket to :22 — fails => the network path is blocked for
                 THIS process (firewall/AV/proxy/VPN), ssh is a bystander
      key        the private key could not be parsed
      connect    banner/kex/auth — paramiko says which
      exec       the session opened but the command did not run
    """
    import socket

    result: dict[str, Any] = {"host": host, "diagnostics": ssh_diagnostics(cfg, host)}

    t0 = time.time()
    try:
        with socket.create_connection((host, 22), timeout=connect_timeout):
            result["tcp_ok"] = True
    except OSError as e:
        result["tcp_ok"] = False
        result["tcp_error"] = f"{type(e).__name__}: {e}"
    result["tcp_seconds"] = round(time.time() - t0, 2)

    if not result["tcp_ok"]:
        result["verdict"] = "network_blocked"
        result["note"] = (
            f"this process could not open a raw TCP socket to {host}:22 "
            f"({result.get('tcp_error')}). Check the instance is running, and firewall / AV / "
            "proxy / VPN rules for the process that launched this."
        )
        return result

    t1 = time.time()
    try:
        _load_key(cfg)
        result["key_ok"] = True
    except SSHError as e:
        result["key_ok"] = False
        result["verdict"] = "key_unreadable"
        result["note"] = str(e)
        return result

    try:
        out = run_ssh(cfg, host, "echo PROBE_OK", timeout=timeout)
        result["stdout"] = out.strip()[:200]
        result["verdict"] = "ok" if "PROBE_OK" in out else "exec_unexpected_output"
        result["note"] = (
            f"ssh works from this process ({round(time.time() - t1, 2)}s)."
            if "PROBE_OK" in out
            else f"connected but got unexpected output: {out!r}"
        )
    except SSHError as e:
        msg = str(e)
        result["ssh_error"] = msg[:500]
        low = msg.lower()
        if "authentication" in low or "publickey" in low:
            result["verdict"] = "auth_failed"
        elif "badhostkey" in low or "host key" in low:
            result["verdict"] = "host_key_changed"
        elif "timeout" in low or "timed out" in low:
            result["verdict"] = "ssh_timeout"
        else:
            result["verdict"] = "ssh_failed"
        result["note"] = (
            f"TCP reached {host}:22 but the ssh session failed: {msg[:200]}"
        )
    result["ssh_seconds"] = round(time.time() - t1, 2)
    return result


def trigger_run(
    cfg: Config, host: str, scenario_name: str, keep_up: bool = False
) -> dict[str, Any]:
    """Kick off a scenario and return immediately with a run handle.

    The remote command is detached with nohup + & so the SSH session can close
    without killing the run — a scenario outlives the trigger.
    """
    if "/" in scenario_name or scenario_name.endswith(".yaml"):
        scenario_path = scenario_name
    else:
        scenario_path = f"harness/scenarios/{scenario_name}.yaml"

    run_id = f"{scenario_name}-{uuid.uuid4().hex[:8]}"
    log_path = f"/tmp/run_{run_id}.log"

    keep_up_cmd = (
        "touch /tmp/.harness_keep_up && "
        if keep_up
        else "rm -f /tmp/.harness_keep_up && "
    )

    remote = (
        f"{keep_up_cmd}"
        f"cd {cfg.remote_repo} && "
        f"git pull --ff-only origin main >> {shlex.quote(log_path)} 2>&1 && "
        f"touch /tmp/.harness_last_activity && "
        f"(setsid nohup {cfg.remote_venv}/bin/python -m harness.orchestrator "
        f"{shlex.quote(scenario_path)} >> {shlex.quote(log_path)} 2>&1 &) && "
        f"echo STARTED"
    )

    out = run_ssh(cfg, host, remote, timeout=120)
    if "STARTED" not in out:
        raise SSHError(f"unexpected trigger output: {out[:300]}")

    return {
        "run_id": run_id,
        "scenario": scenario_path,
        "log_path": log_path,
        "keep_up": keep_up,
        "status": "started",
        "note": "Run is detached. Poll ec2_status() or list_runs(); artifacts appear in Drive at the end.",
    }


def trigger_onboarding(
    cfg: Config,
    host: str,
    persona: str,
    runs: int = 1,
    keep_up: bool = False,
    ref: str = "main",
) -> dict[str, Any]:
    """Kick off simulated ONBOARDING runs and return immediately with a handle.

    Mirrors `trigger_run` deliberately — same detach, same log convention, same
    git pull — because the difference between the two is which program the box
    runs, not how it is driven.

    The difference that matters is upstream of here: an onboarding run must start
    from a BLANK user. The driver creates one itself (`--user-id` omitted) rather
    than going through `set_profile`, which would seed a taste identity and a
    background distilled row and leave onboarding with nothing to prove.
    """
    run_id = f"onboarding-{persona}-{uuid.uuid4().hex[:8]}"
    log_path = f"/tmp/run_{run_id}.log"

    # `ref` exists because a harness that can only run `main` cannot test anything
    # before it merges — which is every change worth testing. Fetch-and-checkout
    # rather than pull, so a branch works the same as main and the box is left on a
    # known ref rather than a merge of two.

    keep_up_cmd = (
        "touch /tmp/.harness_keep_up && "
        if keep_up
        else "rm -f /tmp/.harness_keep_up && "
    )

    # One process per run, sequential: they share the vLLM server and a single
    # 8B model on one box does not get faster by being asked twice at once.
    # The publish step is chained with `;`, NOT `&&`: a run that failed is the one
    # whose log you most want to read, and it is the only artifact onboarding
    # produces — the driver writes no run dir, it prints. Without this the whole
    # result lives in /tmp on a box that wipes /tmp when it powers itself off 15
    # minutes later. `cd` back to the repo root because the driver runs from
    # backend/, where the harness package is not importable.
    drive = (
        f"for i in $(seq 1 {int(runs)}); do "
        f"{cfg.remote_venv}/bin/python -m scripts.onboarding_drive --offline "
        f"--answers qwen --persona {shlex.quote(persona)} >> {shlex.quote(log_path)} 2>&1; "
        f"done; "
        f"cd {cfg.remote_repo} && {cfg.remote_venv}/bin/python -m harness.publish "
        f"--log {shlex.quote(log_path)} --run-id {shlex.quote(run_id)} --kind onboarding "
        f">> {shlex.quote(log_path)} 2>&1"
    )
    remote = (
        f"{keep_up_cmd}"
        f"cd {cfg.remote_repo} && "
        f"git fetch origin {shlex.quote(ref)} >> {shlex.quote(log_path)} 2>&1 && "
        f"git checkout -B {shlex.quote(ref)} origin/{shlex.quote(ref)} >> {shlex.quote(log_path)} 2>&1 && "
        f"touch /tmp/.harness_last_activity && "
        f"cd {cfg.remote_repo}/backend && "
        f"(setsid nohup bash -lc {shlex.quote(drive)} >> {shlex.quote(log_path)} 2>&1 &) && "
        f"echo STARTED"
    )

    out = run_ssh(cfg, host, remote, timeout=120)
    if "STARTED" not in out:
        raise SSHError(f"unexpected trigger output: {out[:300]}")

    return {
        "run_id": run_id,
        "persona": persona,
        "ref": ref,
        "runs": int(runs),
        "log_path": log_path,
        "keep_up": keep_up,
        "status": "started",
        "note": (
            "Detached. Each run prints what Eura learned and a scorecard against the "
            f"persona file; tail_run_log('{log_path}') to read them while the box is up. "
            f"The log is uploaded to Drive when the batch ends — after that, "
            f"get_transcript('{run_id}', 'run.log') reads it with the box stopped."
        ),
    }


def await_vllm(
    cfg: Config, host: str, timeout_s: int = 300, poll_s: int = 15
) -> dict[str, Any]:
    """Wait for vLLM to actually answer /health, not merely be `active` in systemd.

    On a cold boot the unit reports `active` while the model is still loading;
    measured ~2min from boot to a 200. Returns the last run_status seen.
    """
    deadline = time.time() + timeout_s
    st: dict[str, Any] = {}
    while True:
        st = run_status(cfg, host)
        if st.get("vllm_serving"):
            return st
        if time.time() >= deadline:
            return st
        time.sleep(poll_s)


def run_status(cfg: Config, host: str) -> dict[str, Any]:
    """Is any harness work in flight, and what has it logged recently?

    Two things the first version got wrong, both of which made a busy box look
    idle — and `stop_ec2()` refuses to stop only when this reports busy, so a
    false "idle" means stopping the box mid-run:

      * `pgrep -f 'harness.orchestrator'` treats `.` as an ERE wildcard, so it
        also matched `harness/orchestrator.py` in unrelated command lines.
      * It did not know about `harness.pipeline_audit.run` at all, so a
        40-minute audit registered as nothing running.

    Patterns are anchored on the real `-m <module>` invocation, dots escaped,
    and `--` guards the leading dash from being parsed as a pgrep option.
    """
    remote = (
        r"pgrep -fc -- '-m harness\.orchestrator' || true; echo '---'; "
        r"pgrep -fc -- '-m harness\.pipeline_audit\.run' || true; echo '---'; "
        "uptime -p; echo '---'; "
        "systemctl is-active vllm-qwen3.service || true; echo '---'; "
        "ls -t /tmp/run_*.log /tmp/audit-*.log 2>/dev/null | head -1; echo '---'; "
        "test -f /tmp/.harness_keep_up && echo keep_up || echo no_keep_up; echo '---'; "
        # `systemctl is-active` flips to "active" the moment the unit starts, while
        # the model is still loading — measured "active" against an unreachable
        # endpoint for ~2min after boot. Only /health answering proves it can serve.
        # `|| true`, NOT `|| echo 000`: curl already prints 000 on a failed
        # connection, so the echo appended a second one and yielded "000000".
        "curl -s -m 8 -o /dev/null -w '%{http_code}' http://127.0.0.1:8001/health || true; echo '---'; "
        # Appended, never inserted: every reader below indexes parts[] positionally,
        # so a new probe in the middle silently re-points uptime at a pgrep count.
        r"pgrep -fc -- '-m harness\.coach_drive' || true; echo '---'; "
        r"pgrep -fc -- '-m harness\.mart_drive' || true; echo '---'; "
        # A3/A4. The comment on `busy` below said adding a driver without adding it here
        # reproduces the audit incident exactly, and adding `harness.trials.run` to
        # `auto_shutdown.BUSY_PATTERNS` and stopping there did precisely that: during
        # trial-latency-21b7b545 this probe reported busy=false and orchestrator_procs=0 for
        # the entire 25 minutes the run was alive and writing. A3 survived only because
        # keep_up=True suppressed the watchdog; A4 is specified keep_up=False and would have
        # been stopped mid-run. TWO busy implementations, and registering with one of them is
        # not registering.
        r"pgrep -fc -- '-m harness\.trials\.run' || true"
    )
    out = run_ssh(cfg, host, remote, timeout=45)
    parts = [p.strip() for p in out.split("---")]

    def _count(i: int) -> int:
        try:
            return int(parts[i].splitlines()[0]) if len(parts) > i and parts[i] else 0
        except (ValueError, IndexError):
            return 0

    def _first_line(i: int) -> str | None:
        """Defensive: only ever trust the first line of a probe's output."""
        if len(parts) <= i or not parts[i]:
            return None
        return parts[i].splitlines()[0].strip()

    scenario_procs, audit_procs = _count(0), _count(1)
    coach_procs, mart_procs = _count(7), _count(8)
    trial_procs = _count(9)
    vllm_http = _first_line(6)
    return {
        "orchestrator_running": scenario_procs > 0,
        "orchestrator_procs": scenario_procs,
        "audit_running": audit_procs > 0,
        "audit_procs": audit_procs,
        "coach_running": coach_procs > 0,
        "mart_running": mart_procs > 0,
        # What stop_ec2() checks — must cover EVERY kind of run. It did not know
        # about the audit once, and a 40-minute run was stoppable as "idle";
        # adding a driver without adding it here reproduces exactly that.
        "trial_running": trial_procs > 0,
        "trial_procs": trial_procs,
        "busy": (scenario_procs + audit_procs + coach_procs + mart_procs + trial_procs) > 0,
        "uptime": parts[2] if len(parts) > 2 else None,
        # `vllm` is the systemd unit state; `vllm_serving` is the only one that
        # means a run will get tokens back. Gate audits on vllm_serving.
        "vllm": parts[3] if len(parts) > 3 else None,
        "vllm_http": vllm_http,
        "vllm_serving": vllm_http == "200",
        "latest_log": parts[4] if len(parts) > 4 else None,
        "keep_up": (parts[5] == "keep_up") if len(parts) > 5 else False,
    }


def tail_log(cfg: Config, host: str, log_path: str, lines: int = 40) -> str:
    return run_ssh(
        cfg,
        host,
        f"tail -n {int(lines)} {shlex.quote(log_path)} 2>/dev/null || echo '(no log yet)'",
        timeout=45,
    )


def fetch_remote_index(cfg: Config, host: str, limit: int = 20) -> list[dict]:
    """Read the tail of the on-box runs.jsonl — works even if Drive is down."""
    import json

    path = f"{cfg.remote_repo}/harness/runs/runs.jsonl"
    out = run_ssh(
        cfg,
        host,
        f"tail -n {int(limit)} {shlex.quote(path)} 2>/dev/null || true",
        timeout=45,
    )
    rows = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(rows))


def trigger_trial(
    cfg: Config,
    host: str,
    trial: str,
    reps: int,
    keep_up: bool = False,
    persona: str = "test_audit_jordan",
    images: int = 5,
) -> dict[str, Any]:
    """Kick off an A3 or A4 trial and return immediately.

    SAME SHAPE AS `trigger_audit`, and deliberately so — A3 is 240 turns and A4 is 120, both
    far past any SSH timeout, so both are detached with setsid+nohup. An SSH drop must not
    kill a trial that is forty minutes in.

    `git pull --ff-only origin main` first, for the reason board #10 gives: the box pulls
    from main, so main is the gate. A trial run against a stale checkout measures the code
    that was there last week.
    """
    if trial not in ("latency", "crossed"):
        raise SSHError(f"trial must be 'latency' or 'crossed', got {trial!r}")
    run_id = f"trial-{trial}-{uuid.uuid4().hex[:8]}"
    log_path = f"/tmp/{run_id}.log"
    keep_up_cmd = (
        "touch /tmp/.harness_keep_up && " if keep_up else "rm -f /tmp/.harness_keep_up && "
    )

    remote = (
        f"{keep_up_cmd}"
        f"cd {cfg.remote_repo} && "
        f"git pull --ff-only origin main >> {shlex.quote(log_path)} 2>&1 && "
        f"touch /tmp/.harness_last_activity && "
        f"(setsid nohup {cfg.remote_venv}/bin/python -m harness.trials.run "
        f"--trial {shlex.quote(trial)} --reps {int(reps)} --persona {shlex.quote(persona)} "
        f"--run-id {shlex.quote(run_id)} "
        + (f"--images {int(images)} " if trial == "crossed" else "")
        + f">> {shlex.quote(log_path)} 2>&1 &) && "
        f"echo STARTED"
    )
    out = run_ssh(cfg, host, remote, timeout=120)
    if "STARTED" not in out:
        raise SSHError(f"unexpected trial trigger output: {out[:300]}")
    # TURNS, NOT CELLS, because the ETA is what someone reads to decide whether a box has
    # hung — and A4's follow-up intents send two turns per cell, so a cell count would
    # under-state it by two thirds on three of the five.
    # LATENCY: 4 cells at `reps` measured turns, plus 4 filler turns on each rep of the TWO
    # long-context cells, plus one prime per warm cell. The first version read `reps * 4 * 5`,
    # which charged filler to all four cells and told the caller 80 minutes for a 48-minute
    # run — and the ETA is what someone reads to decide whether a box has hung.
    # CROSSED: 8 turns per image per rep (two one-turn intents, three two-turn follow-ups).
    turns = (reps * 4 + reps * 4 * 2 + 2) if trial == "latency" else reps * images * 8
    return {
        "run_id": run_id,
        "kind": f"trial_{trial}",
        "trial": trial,
        "reps_per_cell": reps,
        "cells": reps * 4 if trial == "latency" else reps * images * 5,
        "log_path": log_path,
        "keep_up": keep_up,
        "status": "started",
        "eta_minutes": max(10, round(turns * 12 / 60)),
        # THE READ PATH, named in the payload that starts the run. Board #20's acceptance
        # test is that the run_id here can be handed to a read tool and comes back with
        # content — A3 uploaded fine and was unretrievable by every discovery path there was.
        "report_filename": f"{run_id}.json",
        "poll": f"ec2_status() until idle, then get_trial_report('{run_id}')",
    }


def trigger_audit(
    cfg: Config,
    host: str,
    count: int = 10,
    mix_rate: float = 0.3,
    keep_up: bool = False,
    gender: str | None = None,
    folders: str | None = None,
    photos: int | None = None,
) -> dict[str, Any]:
    """Kick off a pipeline audit and return immediately.

    A 10-photo audit is ~180 pipeline calls / 30-50 minutes, so it is detached
    with setsid+nohup exactly like a scenario run — an SSH timeout must not kill
    an audit that is 40 minutes in.
    """
    run_id = f"audit-{uuid.uuid4().hex[:8]}"
    log_path = f"/tmp/{run_id}.log"
    keep_up_cmd = (
        "touch /tmp/.harness_keep_up && "
        if keep_up
        else "rm -f /tmp/.harness_keep_up && "
    )

    remote = (
        f"{keep_up_cmd}"
        f"cd {cfg.remote_repo} && "
        f"git pull --ff-only origin main >> {shlex.quote(log_path)} 2>&1 && "
        f"touch /tmp/.harness_last_activity && "
        f"(setsid nohup {cfg.remote_venv}/bin/python -m harness.pipeline_audit.run "
        f"--count {int(count)} --mix-rate {float(mix_rate)} "
        + (f"--gender {shlex.quote(gender)} " if gender else "")
        # A1/A4 — the seven non-outfit folders were unreachable because this string had no
        # way to name one. Omitted, the box runs the outfit control arm exactly as before.
        + (f"--folders {shlex.quote(folders)} " if folders else "")
        + f">> {shlex.quote(log_path)} 2>&1 &) && "
        f"echo STARTED"
    )
    out = run_ssh(cfg, host, remote, timeout=120)
    if "STARTED" not in out:
        raise SSHError(f"unexpected audit trigger output: {out[:300]}")
    return {
        "run_id": run_id,
        "kind": "pipeline_audit",
        "count": count,
        "mix_rate": mix_rate,
        "gender": gender or "alternating",
        "folders": folders or "outfit_control",
        "log_path": log_path,
        "keep_up": keep_up,
        "status": "started",
        # `count` CAPS THE OUTFIT ARM ONLY. With six other families in the batch, every one
        # of which runs its whole folder, an ETA off `count` alone told the caller 35 minutes
        # for a ~95-minute run — and the ETA is what someone reads to decide whether a box has
        # hung. `photos` is the real total when the caller could resolve it.
        "photos": photos or count,
        "eta_minutes": max(3, int((photos or count) * 3.5)),
        "note": (
            "Detached run. Poll ec2_status() or tail_run_log(log_path); "
            "the report lands in Drive folder 'Eura Coaching Audit'."
        ),
    }


def release_box(cfg: Config, host: str) -> dict[str, Any]:
    """F5 (Phase G, W0.6) — THE SENTINEL. Clear the keep-up marker, run nothing else.

    WHY A MANIFEST NEEDS THIS. `keep_up=False` clears `/tmp/.harness_keep_up`, and it rides on the
    LAST run of a manifest. In the Phase F wave the last run was one of the two `nonfashion` packs,
    and those two were rejected by `run_coach`'s own pre-flight BEFORE ANY SSH HAPPENED (see
    `eura_mcp.photo_paths` for why). So the marker set by the previous `keep_up=True` run was never
    cleared, `auto_shutdown` kept honouring it, and the box idled until it was stopped by hand.

    THE SHUTDOWN WAS HUNG ON A RUN THAT COULD FAIL, AND IT FAILED IN THE ONE PLACE THAT SKIPS THE
    CLEAR ENTIRELY. Every argument `run_coach` validates — pack name, persona binding, photo
    resolution, turn range — is another way for the last run of a wave to leave the box up.

    This has no pack, no persona, no photo and no model. There is nothing about it to validate, so
    it cannot be refused, which is the entire point: a manifest ends here rather than hanging its
    shutdown on a run with arguments.
    """
    # `run_ssh` RETURNS A STRING, NOT A DICT, and this function assumed a dict. It shipped, the
    # suite was green, and it failed on its FIRST REAL FIRING at the end of a 56-run wave:
    # AttributeError: 'str' object has no attribute 'get'. The wave completed and the box was left
    # holding its keep-up marker — THE EXACT FAILURE F5 EXISTS TO PREVENT, REPRODUCED BY F5.
    #
    # The tests could not catch it because they assert the tool's SHAPE — no arguments, clears the
    # right path, reports a missing host as released — and none of them execute this branch. A fix
    # verified only by its own tests is verified by the person who misunderstood the interface.
    #
    # Tolerant of BOTH shapes rather than pinned to the one I just learned: someone changing
    # `run_ssh` back to a dict must not silently re-break the sentinel.
    out = run_ssh(cfg, host, "rm -f /tmp/.harness_keep_up && echo released")
    text = out if isinstance(out, str) else str((out or {}).get("stdout") or "")
    ok = "released" in text
    return {
        "released": ok,
        "marker": "/tmp/.harness_keep_up",
        "detail": out,
        "note": (
            "keep-up marker cleared; auto_shutdown will stop the box on its next idle sweep. "
            "This is the run a manifest should END on — it takes no arguments, so unlike a "
            "coach run it cannot be refused before it reaches the box."
        ),
    }


def trigger_coach(
    cfg: Config,
    host: str,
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
    scripted_persona: bool = False,
    onboarding: bool = False,
    shop: str = "default",
    shop_async: str = "immediate",
    verdict_photo: str = "",
    photo_folder: str = "",
    photo_turn: int = 1,
) -> dict[str, Any]:
    """Kick off a COACHING run (the build loop) and return immediately.

    Mirrors `trigger_onboarding` deliberately — same detach, same log convention,
    same fetch-and-checkout — because what differs between the harness runners is
    which program the box executes, not how it is driven.

    Unlike the pipeline audit this DOES need vLLM: Qwen plays the user on every
    turn. The caller gates on `await_vllm`, and a run started before the model can
    serve is a detached failure that still writes a log nobody asked for.
    """
    closet = "onboarded" if onboarding else ("cold" if cold else "warm")
    # `pack or persona`: a batch of packs is only legible in Drive if the folder says
    # which scenario ran. Persona is the fallback for an unscripted Qwen run.
    run_id = f"coach-{pack or persona}-{closet}-{uuid.uuid4().hex[:8]}"
    log_path = f"/tmp/run_{run_id}.log"
    keep_up_cmd = (
        "touch /tmp/.harness_keep_up && "
        if keep_up
        else "rm -f /tmp/.harness_keep_up && "
    )

    # --run-id makes the run dir, the Drive folder and this handle one name, so the
    # log published below lands in the SAME folder as the transcript and scorecard
    # rather than a second one. The publish is chained with `;` so a run that died
    # — the one whose log you actually want — still uploads it; the driver's own
    # publish only covers the artifacts it managed to write.
    # THE COLD-START CHAIN (board #778 ruling 2). `onboarding=True` runs REAL onboarding
    # first and hands the coaching loop the SAME user, unreset and unseeded — the path
    # 100% of TestFlight users walk, and the one seam neither harness has ever crossed.
    #
    # Two processes, two working directories: onboarding_drive imports backend modules
    # directly and runs from backend/, the coach driver speaks to the MCP from the repo
    # root. The SLUG is what survives between them — a test_* identity both guards accept
    # (the MCP refuses a non-test_ slug to protect real users, and so does coach_loop),
    # resolving to one uuid5 row via eura_mcp.profiles.slug_to_uuid.
    #
    # Chained with && unlike the publish below: coaching a user onboarding failed to fill
    # produces a scorecard about nothing, and reading it is worse than having none.
    onboarding_prefix = ""
    coach_user = ""
    if onboarding:
        coach_user = f"test_coldstart_{persona}_{uuid.uuid4().hex[:6]}"
        onboarding_prefix = (
            f"cd {cfg.remote_repo}/backend && {cfg.remote_venv}/bin/python -m scripts.onboarding_drive "
            f"--offline --answers qwen --persona {shlex.quote(persona)} "
            f"--user-slug {shlex.quote(coach_user)} && cd {cfg.remote_repo} && "
        )

    drive = (
        onboarding_prefix + f"{cfg.remote_venv}/bin/python -m harness.coach_drive "
        f"--persona {shlex.quote(persona)} "
        # A PACK OWNS ITS TURN COUNT. `_ScriptedVLLM` cycles its replies, so a wrong
        # --turns silently re-asks turn 1 and the repetition gates then fail her for
        # a harness artifact.
        + ("" if pack else f"--turns {int(turns)} ")
        + f"--server {shlex.quote(server)} --run-id {shlex.quote(run_id)}"
        + (f" --user-id {shlex.quote(coach_user)} --onboarded" if onboarding else "")
        + (" --cold" if cold and not onboarding else "")
        + (f" --occasion {shlex.quote(occasion)}" if occasion and not pack else "")
        # I4 — in_play rides with occasion. The remote trigger used to forward only
        # `occasion`, so an override reached the box alone and coach_drive's separate
        # in_play default (then a hardcoded "figuring out a first date outfit") stayed
        # put. The two disagreed in the persona brief on every overridden run.
        + (f" --in-play {shlex.quote(in_play)}" if in_play else "")
        # X1 — PACKS WERE LAPTOP-ONLY. This trigger forwarded persona/turns/cold/
        # server/keep_up/ref/occasion/in_play and nothing else, so every scripted
        # pack — all 23 of them, including every scenario-coverage pack this round
        # adds — was unreachable from EC2. The scenario packs exist to be run in the
        # batch that produces the before/after comparison, and without this they
        # could only ever run on one laptop.
        #
        # A pack OWNS its occasion and its turn count, so those flags are dropped
        # when one is named rather than fighting it on the box.
        + (f" --pack {shlex.quote(pack)}" if pack else "")
        + (" --messy" if messy and not pack else "")
        + (" --scripted-persona" if scripted_persona and not pack else "")
        # X3 — THE COMMERCE GATE. Forwarded for the same reason `--pack` had to be (X1
        # above): the flag exists on the driver and there was no path to it from a
        # trigger, so every EC2 run inherited EURA_SHOP_ENABLED (off on the box) and a
        # commerce pack could only ever measure the deflection arm.
        + (f" --shop {shlex.quote(shop)}" if shop and shop != "default" else "")
        + (f" --shop-async {shlex.quote(shop_async)}" if shop_async != "immediate" else "")
        # A2 — THE PHOTO. Same class as --pack (X1) and --shop (X3) before it: the flag
        # exists on the driver and there was no path to it from a trigger, so Eura's core
        # interaction — the user pointing a camera at himself — was unreachable from EC2 and
        # every scenario ever batched at her was text.
        #
        # Forwarded even alongside a --pack, UNLIKE --occasion and --turns. Those two are
        # things a pack OWNS and would silently fight; a photo is only a conflict when the
        # pack pins its own, and that case is refused in run_coach BEFORE the box boots
        # rather than being quietly dropped here — a dropped photo is a photo run that
        # comes back text-only with a clean scorecard.
        + (f" --verdict-photo {shlex.quote(verdict_photo)}" if verdict_photo else "")
        + (f" --photo-folder {shlex.quote(photo_folder)}" if photo_folder and verdict_photo else "")
        + (f" --photo-turn {int(photo_turn)}" if verdict_photo and int(photo_turn) != 1 else "")
        + f" ; {cfg.remote_venv}/bin/python -m harness.publish "
        f"--log {shlex.quote(log_path)} --run-id {shlex.quote(run_id)} --kind coach"
    )
    remote = (
        f"{keep_up_cmd}"
        f"cd {cfg.remote_repo} && "
        f"git fetch origin {shlex.quote(ref)} >> {shlex.quote(log_path)} 2>&1 && "
        f"git checkout -B {shlex.quote(ref)} origin/{shlex.quote(ref)} >> {shlex.quote(log_path)} 2>&1 && "
        f"touch /tmp/.harness_last_activity && "
        f"(setsid nohup bash -lc {shlex.quote(drive)} >> {shlex.quote(log_path)} 2>&1 &) && "
        f"echo STARTED"
    )
    out = run_ssh(cfg, host, remote, timeout=120)
    if "STARTED" not in out:
        raise SSHError(f"unexpected coach trigger output: {out[:300]}")
    return {
        "run_id": run_id,
        "kind": "coach",
        "persona": persona,
        "closet": closet,
        "server": server,
        "turns": int(turns),
        "ref": ref,
        "shop": shop,
        "shop_async": shop_async,
        "verdict_photo": verdict_photo or None,
        "photo_folder": photo_folder or None,
        "photo_turn": int(photo_turn) if verdict_photo else None,
        "log_path": log_path,
        "keep_up": keep_up,
        "status": "started",
        "note": (
            "Detached. Every turn is a real coaching call — that is the meter. "
            f"tail_run_log('{log_path}') for the scorecard and the transcript while the box is up; "
            "the transcript, scorecard and run.json are uploaded to Drive at the end, so list_runs() "
            "and get_transcript() reach them once it stops."
        ),
    }


def trigger_mart(
    cfg: Config,
    host: str,
    persona: str = "smoke_jordan",
    turns: int = 5,
    tier: str = "cold",
    keep_up: bool = False,
    ref: str = "main",
) -> dict[str, Any]:
    """Kick off a MART run (drop, react, drop again) and return immediately.

    Same shape as `trigger_coach`. The meter here is the mart itself: every turn
    is a real drop with a product search behind it, so `turns` is the dial that
    costs money, not the persona.
    """
    run_id = f"mart-{persona}-{uuid.uuid4().hex[:8]}"
    log_path = f"/tmp/run_{run_id}.log"
    keep_up_cmd = (
        "touch /tmp/.harness_keep_up && "
        if keep_up
        else "rm -f /tmp/.harness_keep_up && "
    )

    # Same shape as trigger_coach: one folder per run, and the log goes up even if
    # the driver died before it could publish anything.
    drive = (
        f"{cfg.remote_venv}/bin/python -m harness.mart_drive "
        f"--persona {shlex.quote(persona)} --turns {int(turns)} --tier {shlex.quote(tier)} "
        f"--run-id {shlex.quote(run_id)}"
        + f" ; {cfg.remote_venv}/bin/python -m harness.publish "
        f"--log {shlex.quote(log_path)} --run-id {shlex.quote(run_id)} --kind mart"
    )
    remote = (
        f"{keep_up_cmd}"
        f"cd {cfg.remote_repo} && "
        f"git fetch origin {shlex.quote(ref)} >> {shlex.quote(log_path)} 2>&1 && "
        f"git checkout -B {shlex.quote(ref)} origin/{shlex.quote(ref)} >> {shlex.quote(log_path)} 2>&1 && "
        f"touch /tmp/.harness_last_activity && "
        f"(setsid nohup bash -lc {shlex.quote(drive)} >> {shlex.quote(log_path)} 2>&1 &) && "
        f"echo STARTED"
    )
    out = run_ssh(cfg, host, remote, timeout=120)
    if "STARTED" not in out:
        raise SSHError(f"unexpected mart trigger output: {out[:300]}")
    return {
        "run_id": run_id,
        "kind": "mart",
        "persona": persona,
        "tier": tier,
        "turns": int(turns),
        "ref": ref,
        "log_path": log_path,
        "keep_up": keep_up,
        "status": "started",
        "note": (
            "Detached. Every turn is a real drop (product search, and the taste judge "
            f"when it runs). tail_run_log('{log_path}') for the scorecard while the box is up; "
            "the scorecard and run.json are uploaded to Drive at the end, so list_runs() and "
            "get_transcript() reach them once it stops."
        ),
    }
