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
    for key in ("transport", "paramiko_version", "key_path", "key_exists", "user", "cwd"):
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


# --- ssh transport (paramiko, in-process) --------------------------------
#
# SSH used to shell out to an `ssh` binary. That made every call depend on which
# ssh was first on PATH, on whether the launching GUI process passed ProgramData
# down, on whether the child inherited a stdin pipe it hung on at teardown, and
# on whether killed clients orphaned and consumed sshd's MaxStartups slots. All
# four were real failures; none is reachable in-process. These tests pin the
# behaviour that replaced them.


class _Chan:
    def __init__(self, rc=0):
        self.rc = rc
        self.shutdown_write_called = False

    def shutdown_write(self):
        self.shutdown_write_called = True

    def recv_exit_status(self):
        return self.rc


class _Stream:
    def __init__(self, data, channel=None):
        self._data = data
        self.channel = channel

    def read(self):
        return self._data


class _FakeClient:
    def __init__(self, out=b"", err=b"", rc=0):
        self.chan = _Chan(rc)
        self._out, self._err = out, err
        self.closed = False
        self.last_cmd = None
        self.last_timeout = None

    def exec_command(self, cmd, timeout=None):
        self.last_cmd, self.last_timeout = cmd, timeout
        return None, _Stream(self._out, self.chan), _Stream(self._err)

    def close(self):
        self.closed = True


def _patch_client(monkeypatch, client):
    monkeypatch.setattr(ssh_runner, "_connect", lambda cfg, host, timeout: client)
    return client


def test_run_ssh_returns_stdout(monkeypatch):
    c = _patch_client(monkeypatch, _FakeClient(out=b"hello\n"))
    assert ssh_runner.run_ssh(_cfg(), "1.2.3.4", "echo hello") == "hello\n"
    assert c.last_cmd == "echo hello"


def test_run_ssh_raises_with_stderr_on_nonzero(monkeypatch):
    _patch_client(monkeypatch, _FakeClient(err=b"boom", rc=7))
    with pytest.raises(ssh_runner.SSHError, match="ssh exited 7: boom"):
        ssh_runner.run_ssh(_cfg(), "1.2.3.4", "false")


def test_run_ssh_shuts_down_write_side(monkeypatch):
    """The in-process equivalent of `ssh -n`.

    Leaving the write side open is what let the old subprocess path hang
    indefinitely AFTER the remote command had already completed.
    """
    c = _patch_client(monkeypatch, _FakeClient(out=b"ok"))
    ssh_runner.run_ssh(_cfg(), "1.2.3.4", "true")
    assert c.chan.shutdown_write_called is True


def test_run_ssh_always_closes_the_client(monkeypatch):
    """Leaked connections are not cosmetic: each one holds an unauthenticated
    slot against sshd's MaxStartups (10:30:100), and past ten sshd starts
    randomly dropping new connections."""
    c = _patch_client(monkeypatch, _FakeClient(err=b"nope", rc=1))
    with pytest.raises(ssh_runner.SSHError):
        ssh_runner.run_ssh(_cfg(), "1.2.3.4", "false")
    assert c.closed is True


def test_run_ssh_closes_the_client_on_success_too(monkeypatch):
    c = _patch_client(monkeypatch, _FakeClient(out=b"ok"))
    ssh_runner.run_ssh(_cfg(), "1.2.3.4", "true")
    assert c.closed is True


def test_unloadable_key_names_the_file_and_types_tried():
    with pytest.raises(ssh_runner.SSHError, match=r"RSA/Ed25519/ECDSA"):
        ssh_runner._load_key(_cfg())  # /nope/key.pem does not exist


def test_diagnostics_report_the_in_process_transport():
    d = ssh_runner.ssh_diagnostics(_cfg(), "1.2.3.4")
    assert d["transport"] == "paramiko (in-process)"
    assert d["key_path"] == "/nope/key.pem"
    assert d["key_exists"] is False
    assert d["host"] == "1.2.3.4"
    # Nothing about PATH, binaries or inherited env can matter any more.
    assert "ssh_binary" not in d
    assert "env_backfilled" not in d


# --- ssh_probe -----------------------------------------------------------

class _Sock:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _tcp(monkeypatch, ok=True):
    import socket as _s

    if ok:
        monkeypatch.setattr(_s, "create_connection", lambda *a, **k: _Sock())
    else:
        def _boom(*a, **k):
            raise OSError("WSAETIMEDOUT")

        monkeypatch.setattr(_s, "create_connection", _boom)


def test_probe_network_blocked_short_circuits_before_ssh(monkeypatch):
    """tcp_ok False means the process cannot reach the box; don't then blame ssh."""
    _tcp(monkeypatch, ok=False)
    called = []
    monkeypatch.setattr(ssh_runner, "run_ssh", lambda *a, **k: called.append(1))
    out = ssh_runner.probe_ssh(_cfg(), "1.2.3.4", connect_timeout=1)
    assert out["verdict"] == "network_blocked"
    assert called == []


def test_probe_reports_unreadable_key_before_connecting(monkeypatch):
    _tcp(monkeypatch, ok=True)
    out = ssh_runner.probe_ssh(_cfg(), "1.2.3.4", connect_timeout=1)
    assert out["verdict"] == "key_unreadable"


def test_probe_ok(monkeypatch):
    _tcp(monkeypatch, ok=True)
    monkeypatch.setattr(ssh_runner, "_load_key", lambda cfg: object())
    monkeypatch.setattr(ssh_runner, "run_ssh", lambda *a, **k: "PROBE_OK\n")
    out = ssh_runner.probe_ssh(_cfg(), "1.2.3.4")
    assert out["verdict"] == "ok"
    assert out["tcp_ok"] is True


@pytest.mark.parametrize(
    "message,expected",
    [
        ("AuthenticationException: Authentication failed.", "auth_failed"),
        ("BadHostKeyException: host key mismatch", "host_key_changed"),
        ("SSHException: Timeout opening channel", "ssh_timeout"),
        ("SSHException: Error reading SSH protocol banner", "ssh_failed"),
    ],
)
def test_probe_classifies_the_failure(monkeypatch, message, expected):
    """Each layer names itself. The old path returned one opaque timeout for all
    of these, which is what made a hang read as an auth failure."""
    _tcp(monkeypatch, ok=True)
    monkeypatch.setattr(ssh_runner, "_load_key", lambda cfg: object())

    def _boom(*a, **k):
        raise ssh_runner.SSHError(message)

    monkeypatch.setattr(ssh_runner, "run_ssh", _boom)
    out = ssh_runner.probe_ssh(_cfg(), "1.2.3.4")
    assert out["verdict"] == expected
    assert message[:20] in out["ssh_error"]


def test_probe_flags_unexpected_output(monkeypatch):
    _tcp(monkeypatch, ok=True)
    monkeypatch.setattr(ssh_runner, "_load_key", lambda cfg: object())
    monkeypatch.setattr(ssh_runner, "run_ssh", lambda *a, **k: "something else")
    assert ssh_runner.probe_ssh(_cfg(), "1.2.3.4")["verdict"] == "exec_unexpected_output"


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


class TestThePreFlightAgreesWithTheResolverThatRuns:
    """W0.5 (Phase G) — REGISTER ENTRY 19.

    `nonfashion_black_frame` and `nonfashion_text_screenshot` were reported in the Phase F round as
    having died on turn 1 naming a missing image, and the finding was booked against A10: two of
    four not-clothing frames never fired. Neither file was missing. Both were tracked, both were on
    the wave branch, and `eura_mcp._resolve_photo` resolves both -- it tries the bare ref and then
    the ref relative to `backend/`.

    `run_coach`'s pre-flight checked only the FIRST of those two candidates. So a guard whose entire
    purpose is to stop a run firing with an unresolvable image REJECTED TWO RUNS WHOSE IMAGES WERE
    RESOLVABLE, and the rejection was read as a behaviour finding about the product.

    A guard that predicts what another function will do has to ask that function. This asserts that
    it does, for every image every pack pins -- so the next locally-pinned pack cannot be rejected
    by a resolver that has drifted from the one that runs.
    """

    def _packs_with_local_pins(self):
        from harness.coach_drive import PACKS

        out = []
        for name, spec in PACKS.items():
            if spec.get("photo_folder"):
                continue  # a Drive name, resolved against Drive, not against disk
            for turn, fname in (spec.get("images") or {}).items():
                out.append((name, turn, str(fname)))
        return out

    def test_there_is_at_least_one_locally_pinned_pack(self):
        """If this goes to zero the test below is vacuously green, which is how a guard stops
        guarding without anyone noticing."""
        assert self._packs_with_local_pins(), (
            "no pack pins a local path — this guard is now dark"
        )

    def test_every_locally_pinned_image_resolves(self):
        import sys
        from pathlib import Path

        backend = str(Path(__file__).resolve().parents[2] / "backend")
        if backend not in sys.path:
            sys.path.insert(0, backend)
        from eura_mcp.photo_paths import resolve_local

        unresolved = [
            (pack, turn, fname)
            for pack, turn, fname in self._packs_with_local_pins()
            if not resolve_local(fname)
        ]
        assert not unresolved, (
            "these packs pin a local image the resolver cannot find, so run_coach will refuse "
            f"them before they fire: {unresolved}"
        )

    def test_the_pre_flight_uses_the_shared_resolver_and_not_its_own_check(self):
        """R4. The bug was one `Path(fname).is_file()` where two candidates were needed, and it
        would come back the moment someone simplified this line."""
        import inspect

        from harness.remote_mcp import server as _srv

        src = inspect.getsource(_srv)
        assert "eura_mcp.photo_paths" in src, (
            "the pre-flight no longer imports the shared resolver — it is predicting what "
            "_resolve_photo does instead of asking it, which is exactly register entry 19"
        )

    def test_the_two_runs_that_never_fired_now_pass_dry_run(self):
        """The motivating instances, by name (R6)."""
        from harness.remote_mcp.server import run_coach

        fn = getattr(run_coach, "fn", run_coach)
        for pack in ("nonfashion_black_frame", "nonfashion_text_screenshot"):
            result = fn(pack=pack, persona="rugged_casual", dry_run=True)
            assert not result.get("error"), (
                f"{pack} still refused: {result.get('error')}"
            )
