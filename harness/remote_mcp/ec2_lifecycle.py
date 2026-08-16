"""EC2 start/stop/status via boto3. Runs on the developer's machine."""
from __future__ import annotations

import socket
import time
from typing import Any

from .config import Config


class EC2Error(RuntimeError):
    pass


def _client(cfg: Config):
    try:
        import boto3
    except ImportError as e:
        raise EC2Error("boto3 not installed — pip install boto3") from e
    return boto3.client("ec2", region_name=cfg.region)


def describe(cfg: Config) -> dict[str, Any]:
    ec2 = _client(cfg)
    try:
        r = ec2.describe_instances(InstanceIds=[cfg.instance_id])
    except Exception as e:  # noqa: BLE001
        raise EC2Error(
            f"describe_instances failed for {cfg.instance_id}: {e}. "
            "Credentials need ec2:DescribeInstances on this instance."
        ) from e
    inst = r["Reservations"][0]["Instances"][0]
    return {
        "instance_id": cfg.instance_id,
        "state": inst["State"]["Name"],
        "public_ip": inst.get("PublicIpAddress"),
        "private_ip": inst.get("PrivateIpAddress"),
        "instance_type": inst.get("InstanceType"),
        "launch_time": str(inst.get("LaunchTime")),
    }


def resolve_host(cfg: Config) -> str:
    """Prefer a pinned host; otherwise ask EC2 for the current public IP.

    Worth pinning EURA_EC2_HOST only if the address is an Elastic IP — an
    ordinary public IP is reassigned on every stop/start, so a stale pin sends
    SSH to someone else's box.
    """
    if cfg.ssh_host:
        return cfg.ssh_host
    info = describe(cfg)
    ip = info.get("public_ip")
    if not ip:
        raise EC2Error(f"instance is {info['state']} and has no public IP yet")
    return ip


def ssh_ready(host: str, port: int = 22, timeout: float = 3.0) -> bool:
    """TCP-level probe only. NOT a readiness gate — see `is_ready`.

    A cold-booting instance accepts TCP on 22 while its EC2 status checks are
    still `initializing`, and it goes fully unreachable again moments later. This
    returning True proves nothing on its own.
    """
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def status_checks(cfg: Config) -> tuple[str, str]:
    """(InstanceStatus, SystemStatus) — 'ok' | 'initializing' | 'impaired' | ..."""
    ec2 = _client(cfg)
    try:
        r = ec2.describe_instance_status(InstanceIds=[cfg.instance_id], IncludeAllInstances=True)
    except Exception as e:  # noqa: BLE001
        raise EC2Error(
            f"describe_instance_status failed for {cfg.instance_id}: {e}. "
            "Credentials need ec2:DescribeInstanceStatus on this instance."
        ) from e
    rows = r.get("InstanceStatuses") or []
    if not rows:
        return ("unknown", "unknown")
    row = rows[0]
    return (
        row.get("InstanceStatus", {}).get("Status", "unknown"),
        row.get("SystemStatus", {}).get("Status", "unknown"),
    )


def ssh_authenticates(cfg: Config, host: str, timeout: int = 20) -> tuple[bool, str | None]:
    """Can OpenSSH actually connect AND authenticate? The real readiness signal.

    Returns (ok, error). The error is NOT discarded: the first version returned a
    bare bool, so a persistent failure surfaced as `ready_blocked_on: ssh_auth`
    with no way to tell "still booting" from "wrong key" from "wrong binary" —
    and `run_ssh` had already built the exact message that answers it.

    Imported lazily so a plain `describe`/`stop` never pays for the ssh layer.
    """
    from . import ssh_runner

    try:
        ssh_runner.run_ssh(cfg, host, "true", timeout=timeout)
        return True, None
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:500]


def is_ready(cfg: Config) -> tuple[bool, dict[str, Any]]:
    """Is the box actually usable right now? Three gates, in cost order.

    EC2 reporting `running` is the weakest possible signal: on a cold boot the
    instance reaches `running` and accepts TCP on port 22 roughly 20s in, then
    STOPS ANSWERING at the network layer while its status checks are still
    `initializing`, and only settles ~2min in. Anything that shells out to ssh in
    that window dies with `exit 255: Connection timed out` — a failure that reads
    like a broken key or a broken client and is neither.

    So `running` is necessary, status checks are the gate that actually matters,
    and an authenticated ssh is the proof.
    """
    info = describe(cfg)
    detail: dict[str, Any] = {**info}
    if info["state"] != "running" or not info.get("public_ip"):
        detail["ready_blocked_on"] = "instance_state"
        return False, detail

    inst_st, sys_st = status_checks(cfg)
    detail["instance_status"] = inst_st
    detail["system_status"] = sys_st
    if inst_st != "ok" or sys_st != "ok":
        detail["ready_blocked_on"] = "status_checks"
        return False, detail

    ok, err = ssh_authenticates(cfg, info["public_ip"])
    if not ok:
        from . import ssh_runner

        detail["ready_blocked_on"] = "ssh_auth"
        detail["ssh_error"] = err
        # An MCP server's stderr is not somewhere the caller can read, so the
        # evidence has to ride back in the response.
        detail["ssh_diagnostics"] = ssh_runner.ssh_diagnostics(cfg, info["public_ip"])
        return False, detail

    detail["ssh_ready"] = True
    return True, detail


def await_ready(cfg: Config, timeout_s: int = 300, poll_s: int = 10) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    detail: dict[str, Any] = {}
    while True:
        ok, detail = is_ready(cfg)
        if ok:
            return detail
        if time.time() >= deadline:
            break
        time.sleep(poll_s)
    return {
        **detail,
        "ssh_ready": False,
        "note": (
            f"instance did not become ready within {timeout_s}s "
            f"(blocked on {detail.get('ready_blocked_on', 'unknown')})"
        ),
    }


def start(cfg: Config, wait: bool = True, timeout_s: int = 300) -> dict[str, Any]:
    ec2 = _client(cfg)
    info = describe(cfg)
    if info["state"] in ("stopping", "shutting-down"):
        raise EC2Error(f"instance is {info['state']} — wait for it to settle before starting")

    already_running = info["state"] == "running"
    if not already_running:
        ec2.start_instances(InstanceIds=[cfg.instance_id])
        if not wait:
            return {**describe(cfg), "action": "starting", "eta_seconds": 150}

    action = "already_running" if already_running else "started"
    if not wait:
        return {**describe(cfg), "action": action}

    # `already_running` is NOT a shortcut past this. Someone else may have started
    # the box seconds ago, which puts it in exactly the initializing window above.
    detail = await_ready(cfg, timeout_s=timeout_s)
    if not detail.get("ssh_ready"):
        return {**detail, "action": "start_timeout"}
    return {**detail, "action": action}


def stop(cfg: Config, wait: bool = False, timeout_s: int = 180) -> dict[str, Any]:
    ec2 = _client(cfg)
    info = describe(cfg)
    if info["state"] in ("stopped", "stopping"):
        return {**info, "action": f"already_{info['state']}"}

    ec2.stop_instances(InstanceIds=[cfg.instance_id])
    if not wait:
        return {**describe(cfg), "action": "stopping"}

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        info = describe(cfg)
        if info["state"] == "stopped":
            return {**info, "action": "stopped"}
        time.sleep(5)
    return {**describe(cfg), "action": "stop_timeout"}
