"""Trigger harness runs on EC2 over SSH, and read back status."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import time
import uuid
from typing import Any

from .config import Config


class SSHError(RuntimeError):
    pass


def resolve_ssh_binary(cfg: Config) -> str:
    """Pin exactly which ssh we shell out to.

    Bare "ssh" resolves differently depending on who launched the process, and
    that difference is invisible until it bites: a Git Bash terminal puts MSYS
    ssh (C:\\Program Files\\Git\\usr\\bin\\ssh.exe) first, while the persisted
    Windows PATH that Claude Desktop inherits from Explorer has only
    C:\\WINDOWS\\System32\\OpenSSH. So a developer verifying a fix in a terminal
    and the MCP running under Claude Desktop can execute different binaries, and
    "I tested it manually and it works" proves nothing about the MCP.
    """
    if cfg.ssh_binary:
        return cfg.ssh_binary
    return shutil.which("ssh") or "ssh"


# Windows OpenSSH reads its system config from %ProgramData%\ssh. With
# ProgramData unset it exits 255 having printed NOTHING AT ALL — not even under
# -vvv — which is indistinguishable from a network failure. Measured directly:
# same argv, same key, same host, ProgramData absent => rc 255 + empty stderr;
# ProgramData present => rc 0. A GUI launcher is not obliged to pass it on, so
# rather than hope, guarantee the few vars ssh cannot start without.
_WINDOWS_SSH_ENV_FALLBACKS = {
    "ProgramData": r"C:\ProgramData",
    "ALLUSERSPROFILE": r"C:\ProgramData",
    "SystemRoot": r"C:\WINDOWS",
    "windir": r"C:\WINDOWS",
}


def _ssh_env() -> dict[str, str] | None:
    """Inherit the environment, but backfill what Windows ssh needs to start.

    Read every probe through `os.environ`, never through the copy: on Windows
    `os.environ` upper-cases keys and matches case-insensitively, while
    `dict(os.environ)` is an ordinary case-sensitive dict. Checking the copy for
    "ProgramData" therefore always missed the real "PROGRAMDATA" and overwrote a
    perfectly good value with the fallback.
    """
    if os.name != "nt":
        return None
    env = dict(os.environ)
    for key, fallback in _WINDOWS_SSH_ENV_FALLBACKS.items():
        if not os.environ.get(key):
            env[key.upper()] = fallback
    if not os.environ.get("USERPROFILE") and os.environ.get("HOME"):
        env["USERPROFILE"] = os.environ["HOME"]
    return env


def ssh_diagnostics(cfg: Config, host: str | None = None) -> dict[str, Any]:
    """Everything needed to explain an ssh failure, without a log file.

    Returned in-band by ec2_status() when readiness is blocked on ssh, because
    an MCP server's stderr is not somewhere a caller can conveniently read.
    """
    resolved = resolve_ssh_binary(cfg)
    which_all = []
    for name in ("ssh", "ssh.exe"):
        p = shutil.which(name)
        if p and p not in which_all:
            which_all.append(p)
    # Probe for BOTH separators. Testing `os.path.sep in resolved` alone reported
    # None for every forward-slash path — which is exactly how the pinned
    # EURA_SSH_BINARY is written — so the one field meant to prove the pinned
    # binary exists never actually checked it.
    looks_like_path = os.path.isabs(resolved) or "/" in resolved or "\\" in resolved
    return {
        "ssh_binary": resolved,
        "ssh_binary_exists": os.path.isfile(resolved) if looks_like_path else None,
        "ssh_binary_pinned": bool(cfg.ssh_binary),
        "ssh_on_path": which_all,
        "key_path": cfg.ssh_key,
        "key_exists": os.path.isfile(cfg.ssh_key),
        "key_readable": os.access(cfg.ssh_key, os.R_OK) if os.path.isfile(cfg.ssh_key) else False,
        "cwd": os.getcwd(),
        "user": os.environ.get("USERNAME") or os.environ.get("USER"),
        "home": os.environ.get("HOME"),
        "userprofile": os.environ.get("USERPROFILE"),
        "known_hosts": os.path.expanduser("~/.ssh/known_hosts"),
        "known_hosts_exists": os.path.isfile(os.path.expanduser("~/.ssh/known_hosts")),
        "host": host,
        # Absent ProgramData is a silent 255 on Windows — see _ssh_env. Report
        # both what we inherited and what we actually hand to the subprocess.
        "env_inherited": {k: os.environ.get(k) for k in _WINDOWS_SSH_ENV_FALLBACKS},
        "env_backfilled": sorted(k for k in _WINDOWS_SSH_ENV_FALLBACKS if not os.environ.get(k)),
    }


def probe_ssh(cfg: Config, host: str, connect_timeout: int = 5, timeout: int = 25) -> dict[str, Any]:
    """Localise an ssh failure to a layer, from inside the calling process.

    A hang and a refusal are different bugs, and neither is visible when the only
    signal is "ssh timed out". This runs two probes back to back in the SAME
    process the MCP uses, so the answer is about that process and not about
    whatever a developer's shell can do:

      * a raw TCP connect to port 22 (no ssh involved)
      * ssh -vvv with a short ConnectTimeout, full trace captured

    Reading the result:
      tcp_ok False                      -> the network path is blocked for THIS
                                           process (firewall/AV/proxy/VPN), not
                                           an ssh problem at all
      tcp_ok True, trace stops at
        "Connecting to"                 -> TCP-level block specific to ssh
        "kex_exchange_identification"   -> banner/MITM-inspection layer
        auth lines                      -> key/agent problem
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

    argv = [
        resolve_ssh_binary(cfg), "-vvv",
        "-i", cfg.ssh_key,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", f"ConnectTimeout={connect_timeout}",
        f"{cfg.ssh_user}@{host}", "echo PROBE_OK",
    ]
    result["argv"] = argv
    t1 = time.time()
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=_ssh_env())
        result["returncode"] = r.returncode
        result["stdout"] = (r.stdout or "").strip()[:400]
        trace = (r.stderr or "").strip().splitlines()
        result["trace_lines"] = len(trace)
        # The tail is where it died; the head proves how far it got.
        result["trace_head"] = trace[:12]
        result["trace_tail"] = trace[-25:]
    except subprocess.TimeoutExpired:
        result["returncode"] = None
        result["timed_out"] = True
    except FileNotFoundError as e:
        result["returncode"] = None
        result["error"] = f"ssh binary not found: {argv[0]!r} ({e})"
    result["ssh_seconds"] = round(time.time() - t1, 2)

    # Always land on a verdict. An operator reading this should not have to
    # cross-reference tcp_ok against returncode to learn which layer broke.
    if result.get("error"):
        result["verdict"] = "ssh_binary_missing"
        result["note"] = result["error"]
    elif not result.get("tcp_ok"):
        result["verdict"] = "network_blocked"
        result["note"] = (
            f"this process could not open a raw TCP socket to {host}:22 "
            f"({result.get('tcp_error')}). ssh is a bystander — look at firewall, AV, "
            "proxy or VPN rules for the process that launched this, and confirm the "
            "instance is actually running."
        )
    elif result.get("timed_out"):
        result["verdict"] = "ssh_hang_after_tcp"
        result["note"] = (
            f"raw TCP to {host}:22 succeeded in {result['tcp_seconds']}s but ssh never "
            f"exited within {timeout}s. The hang is AFTER the connect — read trace_tail "
            "for the last phase reached."
        )
    elif result.get("returncode") == 0:
        result["verdict"] = "ok"
        result["note"] = f"ssh works from this process ({result['ssh_seconds']}s)."
    else:
        result["verdict"] = "ssh_failed"
        result["note"] = (
            f"TCP was fine but ssh exited {result.get('returncode')} — this is ssh's own "
            "refusal, not a network block. trace_tail has the reason."
        )
    return result


def _ssh_argv(cfg: Config, host: str, remote_cmd: str, timeout: int = 60) -> list[str]:
    return [
        resolve_ssh_binary(cfg),
        "-i", cfg.ssh_key,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", f"ConnectTimeout={min(timeout, 30)}",
        f"{cfg.ssh_user}@{host}",
        remote_cmd,
    ]


def run_ssh(cfg: Config, host: str, remote_cmd: str, timeout: int = 60) -> str:
    argv = _ssh_argv(cfg, host, remote_cmd, timeout)
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=_ssh_env())
    except FileNotFoundError as e:
        # Bare "ssh" not on this process's PATH at all — the failure mode that
        # looks like a network problem but is a launcher-environment problem.
        raise SSHError(
            f"ssh binary not found: {argv[0]!r}. "
            f"Set EURA_SSH_BINARY to an absolute path. {ssh_diagnostics(cfg, host)}"
        ) from e
    except subprocess.TimeoutExpired as e:
        raise SSHError(f"ssh timed out after {timeout}s (binary {argv[0]!r})") from e
    if r.returncode != 0:
        detail = (r.stderr or r.stdout).strip()[:500]
        if not detail:
            # ssh printing nothing at all is itself the clue — a reachable box
            # that refuses always says why. See _ssh_env.
            detail = (
                "ssh produced NO output at all, which usually means it could not start rather "
                f"than could not connect. Check ssh_diagnostics.env_inherited (ProgramData unset "
                f"causes exactly this) and that {argv[0]!r} is a working ssh."
            )
        raise SSHError(f"ssh exited {r.returncode} using {argv[0]!r}: {detail}")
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
