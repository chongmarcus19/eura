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
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def start(cfg: Config, wait: bool = True, timeout_s: int = 300) -> dict[str, Any]:
    ec2 = _client(cfg)
    info = describe(cfg)
    if info["state"] == "running":
        return {**info, "action": "already_running"}
    if info["state"] in ("stopping", "shutting-down"):
        raise EC2Error(f"instance is {info['state']} — wait for it to settle before starting")

    ec2.start_instances(InstanceIds=[cfg.instance_id])
    if not wait:
        return {**describe(cfg), "action": "starting", "eta_seconds": 150}

    deadline = time.time() + timeout_s
    host = None
    while time.time() < deadline:
        info = describe(cfg)
        if info["state"] == "running" and info.get("public_ip"):
            host = info["public_ip"]
            # Running != reachable. Poll SSH so callers don't get a success that
            # immediately fails on connect.
            if ssh_ready(host):
                return {**info, "action": "started", "ssh_ready": True}
        time.sleep(5)

    return {**describe(cfg), "action": "start_timeout", "ssh_ready": False,
            "note": f"instance did not become SSH-reachable within {timeout_s}s"}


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
