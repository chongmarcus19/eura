"""Readiness-gate tests for the eura-harness MCP.

These pin the bug that cost a debugging session on 2026-08-16: EC2 reports
`running` and accepts TCP on port 22 ~20s into a cold boot, then stops answering
at the network layer until its status checks clear ~2min in. Anything that shells
out to ssh in that window dies with `exit 255: Connection timed out`.

Not run by CI — CI's pytest job is `working-directory: backend`, and harness/ is
outside it. Run explicitly from the repo root:

    python -m pytest harness/tests/ -v
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.remote_mcp import ec2_lifecycle, ssh_runner
from harness.remote_mcp.config import Config


def _cfg() -> Config:
    return Config(
        instance_id="i-test",
        region="us-east-1",
        ssh_key="/nope/key.pem",
        ssh_user="ubuntu",
        ssh_host="",
        drive_folder_id="",
        remote_repo="~/eura-repo",
        remote_venv="~/eura-venv",
    )


@pytest.fixture
def patched(monkeypatch):
    """Drive is_ready's three gates independently."""
    state = {
        "described": {"instance_id": "i-test", "state": "running", "public_ip": "1.2.3.4"},
        "checks": ("ok", "ok"),
        "ssh_auth": True,
    }
    monkeypatch.setattr(ec2_lifecycle, "describe", lambda cfg: dict(state["described"]))
    monkeypatch.setattr(ec2_lifecycle, "status_checks", lambda cfg: state["checks"])
    monkeypatch.setattr(ec2_lifecycle, "ssh_authenticates", lambda cfg, host, timeout=20: state["ssh_auth"])
    return state


# --- is_ready ------------------------------------------------------------

def test_ready_when_all_three_gates_pass(patched):
    ok, detail = ec2_lifecycle.is_ready(_cfg())
    assert ok is True
    assert detail["ssh_ready"] is True
    assert "ready_blocked_on" not in detail


def test_initializing_status_checks_are_not_ready(patched):
    """THE regression. Running + TCP-open + status checks initializing = NOT ready."""
    patched["checks"] = ("initializing", "initializing")
    ok, detail = ec2_lifecycle.is_ready(_cfg())
    assert ok is False
    assert detail["ready_blocked_on"] == "status_checks"
    assert detail["instance_status"] == "initializing"


def test_one_failing_status_check_is_enough_to_block(patched):
    patched["checks"] = ("ok", "initializing")
    ok, detail = ec2_lifecycle.is_ready(_cfg())
    assert ok is False
    assert detail["ready_blocked_on"] == "status_checks"


def test_stopped_instance_blocks_on_state(patched):
    patched["described"] = {"instance_id": "i-test", "state": "stopped", "public_ip": None}
    ok, detail = ec2_lifecycle.is_ready(_cfg())
    assert ok is False
    assert detail["ready_blocked_on"] == "instance_state"


def test_status_checks_ok_but_ssh_auth_fails_is_not_ready(patched):
    """Status checks pass but sshd rejects — still not ready."""
    patched["ssh_auth"] = False
    ok, detail = ec2_lifecycle.is_ready(_cfg())
    assert ok is False
    assert detail["ready_blocked_on"] == "ssh_auth"


def test_ssh_auth_is_not_consulted_before_status_checks(patched, monkeypatch):
    """Cost ordering: don't pay for an ssh round trip against an initializing box."""
    calls = []
    monkeypatch.setattr(
        ec2_lifecycle, "ssh_authenticates",
        lambda cfg, host, timeout=20: calls.append(host) or True,
    )
    patched["checks"] = ("initializing", "ok")
    ec2_lifecycle.is_ready(_cfg())
    assert calls == []


# --- await_ready ---------------------------------------------------------

def test_await_ready_returns_once_checks_clear(patched, monkeypatch):
    monkeypatch.setattr(ec2_lifecycle.time, "sleep", lambda s: None)
    seq = [("initializing", "initializing"), ("initializing", "ok"), ("ok", "ok")]
    patched["checks"] = seq[0]

    def _checks(cfg):
        return seq.pop(0) if seq else ("ok", "ok")

    monkeypatch.setattr(ec2_lifecycle, "status_checks", _checks)
    detail = ec2_lifecycle.await_ready(_cfg(), timeout_s=60, poll_s=0)
    assert detail["ssh_ready"] is True


def test_await_ready_times_out_and_reports_the_blocker(patched, monkeypatch):
    monkeypatch.setattr(ec2_lifecycle.time, "sleep", lambda s: None)
    patched["checks"] = ("initializing", "initializing")
    detail = ec2_lifecycle.await_ready(_cfg(), timeout_s=0, poll_s=0)
    assert detail["ssh_ready"] is False
    assert detail["ready_blocked_on"] == "status_checks"
    assert "did not become ready" in detail["note"]


# --- start ---------------------------------------------------------------

def test_start_on_already_running_box_still_waits_for_readiness(patched, monkeypatch):
    """The hole CD fell through: `already_running` used to short-circuit."""
    monkeypatch.setattr(ec2_lifecycle.time, "sleep", lambda s: None)
    monkeypatch.setattr(ec2_lifecycle, "_client", lambda cfg: object())
    patched["checks"] = ("initializing", "initializing")
    res = ec2_lifecycle.start(_cfg(), wait=True, timeout_s=0)
    assert res["action"] == "start_timeout"
    assert res["ssh_ready"] is False


def test_start_refuses_while_stopping(patched):
    patched["described"] = {"instance_id": "i-test", "state": "stopping", "public_ip": None}
    with pytest.raises(ec2_lifecycle.EC2Error, match="stopping"):
        ec2_lifecycle.start(_cfg(), wait=True)


def test_start_reports_already_running_when_genuinely_ready(patched, monkeypatch):
    monkeypatch.setattr(ec2_lifecycle, "_client", lambda cfg: object())
    res = ec2_lifecycle.start(_cfg(), wait=True)
    assert res["action"] == "already_running"
    assert res["ssh_ready"] is True


# --- vLLM readiness ------------------------------------------------------

def _status_payload(http_code: str) -> str:
    return (
        "0\n---\n0\n---\nup 2 minutes\n---\nactive\n---\n\n---\nno_keep_up\n---\n" + http_code
    )


def test_systemd_active_with_dead_endpoint_is_not_serving(monkeypatch):
    """`systemctl is-active` says active while the model is still loading."""
    monkeypatch.setattr(ssh_runner, "run_ssh", lambda cfg, host, cmd, timeout=45: _status_payload("000"))
    st = ssh_runner.run_status(_cfg(), "1.2.3.4")
    assert st["vllm"] == "active"
    assert st["vllm_http"] == "000"
    assert st["vllm_serving"] is False


def test_health_200_means_serving(monkeypatch):
    monkeypatch.setattr(ssh_runner, "run_ssh", lambda cfg, host, cmd, timeout=45: _status_payload("200"))
    st = ssh_runner.run_status(_cfg(), "1.2.3.4")
    assert st["vllm_serving"] is True


def test_existing_status_fields_survive_the_new_column(monkeypatch):
    """Adding a 7th field must not shift uptime/keep_up parsing."""
    monkeypatch.setattr(ssh_runner, "run_ssh", lambda cfg, host, cmd, timeout=45: _status_payload("200"))
    st = ssh_runner.run_status(_cfg(), "1.2.3.4")
    assert st["uptime"] == "up 2 minutes"
    assert st["keep_up"] is False
    assert st["busy"] is False


def test_doubled_curl_output_is_parsed_to_a_single_code(monkeypatch):
    """Regression: `curl ... || echo 000` emitted "000000" on a live box.

    curl already prints 000 on a failed connection, so the `||` branch appended a
    second one. The command now uses `|| true`, but the parse is defensive too —
    a probe that ever emits more than one line must not corrupt the field.
    """
    monkeypatch.setattr(ssh_runner, "run_ssh", lambda cfg, host, cmd, timeout=45: _status_payload("000\n000"))
    st = ssh_runner.run_status(_cfg(), "1.2.3.4")
    assert st["vllm_http"] == "000"
    assert st["vllm_serving"] is False


def test_health_probe_no_longer_double_echoes():
    """The remote command must not re-echo a code curl already prints."""
    src = ssh_runner.run_status.__code__.co_consts
    remote = " ".join(c for c in src if isinstance(c, str))
    assert "|| echo 000" not in remote


def test_missing_health_column_degrades_cleanly(monkeypatch):
    """An older box whose probe returns fewer fields must not raise."""
    monkeypatch.setattr(
        ssh_runner, "run_ssh",
        lambda cfg, host, cmd, timeout=45: "0\n---\n0\n---\nup 5 minutes\n---\nactive\n---\n\n---\nno_keep_up",
    )
    st = ssh_runner.run_status(_cfg(), "1.2.3.4")
    assert st["vllm_http"] is None
    assert st["vllm_serving"] is False
    assert st["uptime"] == "up 5 minutes"


def test_await_vllm_gives_up_and_returns_last_status(monkeypatch):
    monkeypatch.setattr(ssh_runner.time, "sleep", lambda s: None)
    monkeypatch.setattr(ssh_runner, "run_ssh", lambda cfg, host, cmd, timeout=45: _status_payload("000"))
    st = ssh_runner.await_vllm(_cfg(), "1.2.3.4", timeout_s=0, poll_s=0)
    assert st["vllm_serving"] is False
