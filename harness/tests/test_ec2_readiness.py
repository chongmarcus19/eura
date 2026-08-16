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

import dataclasses
import os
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
        ssh_binary="",
    )


@pytest.fixture
def patched(monkeypatch):
    """Drive is_ready's three gates independently."""
    state = {
        "described": {"instance_id": "i-test", "state": "running", "public_ip": "1.2.3.4"},
        "checks": ("ok", "ok"),
        "ssh_auth": (True, None),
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
    patched["ssh_auth"] = (False, "ssh exited 255: Permission denied (publickey)")
    ok, detail = ec2_lifecycle.is_ready(_cfg())
    assert ok is False
    assert detail["ready_blocked_on"] == "ssh_auth"


def test_ssh_auth_failure_carries_the_error_and_diagnostics(patched):
    """The whole point: `ssh_auth` alone is not actionable.

    The first version returned a bare bool, so a persistent failure was
    indistinguishable from a transient one and cost a debugging round.
    """
    patched["ssh_auth"] = (False, "ssh exited 255: Permission denied (publickey)")
    _, detail = ec2_lifecycle.is_ready(_cfg())
    assert "Permission denied" in detail["ssh_error"]
    diag = detail["ssh_diagnostics"]
    for key in ("ssh_binary", "ssh_on_path", "key_path", "key_exists", "user", "cwd"):
        assert key in diag


def test_ssh_authenticates_returns_the_error_not_just_false(monkeypatch):
    """Unpatched: a raising run_ssh must surface its message, not be swallowed."""
    from harness.remote_mcp import ssh_runner as sr

    def _boom(cfg, host, cmd, timeout=20):
        raise sr.SSHError("ssh exited 255: Connection timed out")

    monkeypatch.setattr(sr, "run_ssh", _boom)
    ok, err = ec2_lifecycle.ssh_authenticates(_cfg(), "1.2.3.4")
    assert ok is False
    assert "Connection timed out" in err


def test_ssh_auth_is_not_consulted_before_status_checks(patched, monkeypatch):
    """Cost ordering: don't pay for an ssh round trip against an initializing box."""
    calls = []
    monkeypatch.setattr(
        ec2_lifecycle, "ssh_authenticates",
        lambda cfg, host, timeout=20: (calls.append(host), (True, None))[1],
    )
    patched["checks"] = ("initializing", "ok")
    ec2_lifecycle.is_ready(_cfg())
    assert calls == []


# --- ssh binary resolution -----------------------------------------------

def test_pinned_binary_wins_over_path(monkeypatch):
    """EURA_SSH_BINARY must beat whatever PATH happens to offer."""
    monkeypatch.setattr(ssh_runner.shutil, "which", lambda n: r"C:\Program Files\Git\usr\bin\ssh.exe")
    cfg = dataclasses.replace(_cfg(), ssh_binary=r"C:\WINDOWS\System32\OpenSSH\ssh.exe")
    assert ssh_runner.resolve_ssh_binary(cfg) == r"C:\WINDOWS\System32\OpenSSH\ssh.exe"


def test_unpinned_falls_back_to_path(monkeypatch):
    monkeypatch.setattr(ssh_runner.shutil, "which", lambda n: "/usr/bin/ssh")
    assert ssh_runner.resolve_ssh_binary(_cfg()) == "/usr/bin/ssh"


def test_unresolvable_ssh_degrades_to_bare_name(monkeypatch):
    monkeypatch.setattr(ssh_runner.shutil, "which", lambda n: None)
    assert ssh_runner.resolve_ssh_binary(_cfg()) == "ssh"


def test_argv_uses_the_resolved_binary(monkeypatch):
    """The regression that mattered: argv[0] must not be a bare 'ssh'."""
    cfg = dataclasses.replace(_cfg(), ssh_binary=r"C:\WINDOWS\System32\OpenSSH\ssh.exe")
    argv = ssh_runner._ssh_argv(cfg, "1.2.3.4", "true", timeout=20)
    assert argv[0] == r"C:\WINDOWS\System32\OpenSSH\ssh.exe"
    assert "BatchMode=yes" in argv
    assert argv[-2] == "ubuntu@1.2.3.4"


def test_missing_ssh_binary_says_so_instead_of_looking_like_a_network_error(monkeypatch):
    def _missing(*a, **k):
        raise FileNotFoundError(2, "The system cannot find the file specified")

    monkeypatch.setattr(ssh_runner.subprocess, "run", _missing)
    with pytest.raises(ssh_runner.SSHError, match="ssh binary not found"):
        ssh_runner.run_ssh(_cfg(), "1.2.3.4", "true")


def test_ssh_error_names_the_binary_it_used(monkeypatch):
    class _R:
        returncode = 255
        stderr = "Permission denied (publickey)."
        stdout = ""

    monkeypatch.setattr(ssh_runner.subprocess, "run", lambda *a, **k: _R())
    cfg = dataclasses.replace(_cfg(), ssh_binary=r"C:\WINDOWS\System32\OpenSSH\ssh.exe")
    with pytest.raises(ssh_runner.SSHError, match=r"OpenSSH..ssh\.exe"):
        ssh_runner.run_ssh(cfg, "1.2.3.4", "true")


def test_silent_255_explains_itself_instead_of_an_empty_message(monkeypatch):
    """Measured: ProgramData unset => Windows ssh exits 255 printing NOTHING.

    The old message rendered as "ssh exited 255: " with a blank tail, which is
    what made this cost a debugging round.
    """
    class _R:
        returncode = 255
        stderr = ""
        stdout = ""

    monkeypatch.setattr(ssh_runner.subprocess, "run", lambda *a, **k: _R())
    with pytest.raises(ssh_runner.SSHError, match="NO output at all"):
        ssh_runner.run_ssh(_cfg(), "1.2.3.4", "true")


def _get_ci(env: dict, key: str):
    """Windows env keys are case-insensitive; the dict copy is not."""
    for k, v in env.items():
        if k.upper() == key.upper():
            return v
    return None


@pytest.mark.skipif(os.name != "nt", reason="windows-only env backfill")
def test_ssh_env_backfills_programdata(monkeypatch):
    monkeypatch.delenv("ProgramData", raising=False)
    assert _get_ci(ssh_runner._ssh_env(), "ProgramData") == r"C:\ProgramData"


@pytest.mark.skipif(os.name != "nt", reason="windows-only env backfill")
def test_ssh_env_does_not_override_a_real_programdata(monkeypatch):
    """Regression: probing the case-sensitive copy always missed PROGRAMDATA
    and clobbered a real value with the fallback."""
    monkeypatch.setenv("ProgramData", r"D:\Custom")
    env = ssh_runner._ssh_env()
    assert _get_ci(env, "ProgramData") == r"D:\Custom"
    # And it must not smuggle in a second, differently-cased duplicate.
    assert len([k for k in env if k.upper() == "PROGRAMDATA"]) == 1


@pytest.mark.skipif(os.name != "nt", reason="windows-only env backfill")
def test_run_ssh_passes_the_backfilled_env(monkeypatch):
    seen = {}

    class _R:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def _capture(argv, **kw):
        seen.update(kw)
        return _R()

    monkeypatch.setattr(ssh_runner.subprocess, "run", _capture)
    monkeypatch.delenv("ProgramData", raising=False)
    ssh_runner.run_ssh(_cfg(), "1.2.3.4", "true")
    assert _get_ci(seen["env"], "ProgramData") == r"C:\ProgramData"


def test_diagnostics_flags_which_vars_had_to_be_backfilled(monkeypatch):
    monkeypatch.delenv("ProgramData", raising=False)
    d = ssh_runner.ssh_diagnostics(_cfg(), "1.2.3.4")
    assert "ProgramData" in d["env_backfilled"]
    assert d["env_inherited"]["ProgramData"] is None


def test_binary_exists_check_handles_forward_slashes(monkeypatch):
    """Regression: `os.path.sep in resolved` reported None for every
    forward-slash path — which is how EURA_SSH_BINARY is actually written — so
    the field meant to prove the pinned binary exists never checked it."""
    cfg = dataclasses.replace(_cfg(), ssh_binary="C:/WINDOWS/System32/OpenSSH/ssh.exe")
    monkeypatch.setattr(ssh_runner.os.path, "isfile", lambda p: True)
    assert ssh_runner.ssh_diagnostics(cfg)["ssh_binary_exists"] is True


def test_binary_exists_is_none_for_a_bare_name(monkeypatch):
    monkeypatch.setattr(ssh_runner.shutil, "which", lambda n: None)
    assert ssh_runner.ssh_diagnostics(_cfg())["ssh_binary_exists"] is None


# --- ssh_probe -----------------------------------------------------------

def test_probe_reports_tcp_blocked_separately_from_ssh(monkeypatch):
    """tcp_ok False means the process cannot reach the box at all."""
    import socket as _s

    def _refuse(*a, **k):
        raise OSError("WSAETIMEDOUT")

    monkeypatch.setattr(_s, "create_connection", _refuse)
    monkeypatch.setattr(ssh_runner.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(ssh_runner.subprocess.TimeoutExpired("ssh", 5)))
    out = ssh_runner.probe_ssh(_cfg(), "1.2.3.4", connect_timeout=1, timeout=1)
    assert out["tcp_ok"] is False
    assert out["verdict"] == "network_blocked"


def test_probe_says_hang_is_ssh_specific_when_tcp_succeeds(monkeypatch):
    import socket as _s

    class _Sock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(_s, "create_connection", lambda *a, **k: _Sock())
    monkeypatch.setattr(ssh_runner.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(ssh_runner.subprocess.TimeoutExpired("ssh", 5)))
    out = ssh_runner.probe_ssh(_cfg(), "1.2.3.4", connect_timeout=1, timeout=1)
    assert out["tcp_ok"] is True
    assert out["timed_out"] is True
    assert out["verdict"] == "ssh_hang_after_tcp"


def test_probe_captures_the_verbose_trace(monkeypatch):
    import socket as _s

    class _Sock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _R:
        returncode = 255
        stdout = ""
        stderr = "\n".join(f"debug1: line {i}" for i in range(60))

    monkeypatch.setattr(_s, "create_connection", lambda *a, **k: _Sock())
    monkeypatch.setattr(ssh_runner.subprocess, "run", lambda *a, **k: _R())
    out = ssh_runner.probe_ssh(_cfg(), "1.2.3.4")
    assert out["trace_lines"] == 60
    assert len(out["trace_head"]) == 12
    assert len(out["trace_tail"]) == 25
    assert "-vvv" in out["argv"]


def test_diagnostics_reports_both_ssh_binaries_when_present(monkeypatch):
    monkeypatch.setattr(ssh_runner.shutil, "which", lambda n: r"C:\Program Files\Git\usr\bin\ssh.exe")
    d = ssh_runner.ssh_diagnostics(_cfg(), "1.2.3.4")
    assert d["ssh_binary_pinned"] is False
    assert d["key_path"] == "/nope/key.pem"
    assert d["key_exists"] is False
    assert d["host"] == "1.2.3.4"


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
