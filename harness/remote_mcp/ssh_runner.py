"""Trigger harness runs on EC2 over SSH, and read back status."""
from __future__ import annotations

import shlex
import subprocess
import time
import uuid
from typing import Any

from .config import Config


class SSHError(RuntimeError):
    pass


def _ssh_argv(cfg: Config, host: str, remote_cmd: str, timeout: int = 60) -> list[str]:
    return [
        "ssh",
        "-i", cfg.ssh_key,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", f"ConnectTimeout={min(timeout, 30)}",
        f"{cfg.ssh_user}@{host}",
        remote_cmd,
    ]


def run_ssh(cfg: Config, host: str, remote_cmd: str, timeout: int = 60) -> str:
    try:
        r = subprocess.run(
            _ssh_argv(cfg, host, remote_cmd, timeout),
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        raise SSHError(f"ssh timed out after {timeout}s") from e
    if r.returncode != 0:
        raise SSHError(f"ssh exited {r.returncode}: {(r.stderr or r.stdout).strip()[:500]}")
    return r.stdout


def trigger_run(cfg: Config, host: str, scenario_name: str, keep_up: bool = False) -> dict[str, Any]:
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

    keep_up_cmd = "touch /tmp/.harness_keep_up && " if keep_up else "rm -f /tmp/.harness_keep_up && "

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


def await_vllm(cfg: Config, host: str, timeout_s: int = 300, poll_s: int = 15) -> dict[str, Any]:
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
        "curl -s -m 8 -o /dev/null -w '%{http_code}' http://127.0.0.1:8001/health || true"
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
    vllm_http = _first_line(6)
    return {
        "orchestrator_running": scenario_procs > 0,
        "orchestrator_procs": scenario_procs,
        "audit_running": audit_procs > 0,
        "audit_procs": audit_procs,
        # What stop_ec2() checks — must cover every kind of run.
        "busy": (scenario_procs + audit_procs) > 0,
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
    return run_ssh(cfg, host, f"tail -n {int(lines)} {shlex.quote(log_path)} 2>/dev/null || echo '(no log yet)'", timeout=45)


def fetch_remote_index(cfg: Config, host: str, limit: int = 20) -> list[dict]:
    """Read the tail of the on-box runs.jsonl — works even if Drive is down."""
    import json

    path = f"{cfg.remote_repo}/harness/runs/runs.jsonl"
    out = run_ssh(cfg, host, f"tail -n {int(limit)} {shlex.quote(path)} 2>/dev/null || true", timeout=45)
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


def trigger_audit(cfg: Config, host: str, count: int = 10, mix_rate: float = 0.3,
                  keep_up: bool = False) -> dict[str, Any]:
    """Kick off a pipeline audit and return immediately.

    A 10-photo audit is ~180 pipeline calls / 30-50 minutes, so it is detached
    with setsid+nohup exactly like a scenario run — an SSH timeout must not kill
    an audit that is 40 minutes in.
    """
    run_id = f"audit-{uuid.uuid4().hex[:8]}"
    log_path = f"/tmp/{run_id}.log"
    keep_up_cmd = "touch /tmp/.harness_keep_up && " if keep_up else "rm -f /tmp/.harness_keep_up && "

    remote = (
        f"{keep_up_cmd}"
        f"cd {cfg.remote_repo} && "
        f"git pull --ff-only origin main >> {shlex.quote(log_path)} 2>&1 && "
        f"touch /tmp/.harness_last_activity && "
        f"(setsid nohup {cfg.remote_venv}/bin/python -m harness.pipeline_audit.run "
        f"--count {int(count)} --mix-rate {float(mix_rate)} "
        f">> {shlex.quote(log_path)} 2>&1 &) && "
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
        "log_path": log_path,
        "keep_up": keep_up,
        "status": "started",
        "eta_minutes": max(3, int(count * 3.5)),
        "note": ("Detached run. Poll ec2_status() or tail_run_log(log_path); "
                 "the report lands in Drive folder 'Eura Coaching Audit'."),
    }
