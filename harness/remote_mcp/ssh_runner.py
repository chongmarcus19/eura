"""Trigger harness runs on EC2 over SSH, and read back status."""
from __future__ import annotations

import shlex
import subprocess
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


def run_status(cfg: Config, host: str) -> dict[str, Any]:
    """Is an orchestrator in flight, and what has it logged recently?"""
    remote = (
        "pgrep -fc 'harness.orchestrator' || true; echo '---'; "
        "uptime -p; echo '---'; "
        "systemctl is-active vllm-qwen3.service || true; echo '---'; "
        "ls -t /tmp/run_*.log 2>/dev/null | head -1; echo '---'; "
        "test -f /tmp/.harness_keep_up && echo keep_up || echo no_keep_up"
    )
    out = run_ssh(cfg, host, remote, timeout=45)
    parts = [p.strip() for p in out.split("---")]
    running = 0
    try:
        running = int(parts[0].splitlines()[0]) if parts and parts[0] else 0
    except (ValueError, IndexError):
        running = 0
    return {
        "orchestrator_running": running > 0,
        "orchestrator_procs": running,
        "uptime": parts[1] if len(parts) > 1 else None,
        "vllm": parts[2] if len(parts) > 2 else None,
        "latest_log": parts[3] if len(parts) > 3 else None,
        "keep_up": (parts[4] == "keep_up") if len(parts) > 4 else False,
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
