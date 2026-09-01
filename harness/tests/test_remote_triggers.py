"""What the box is actually told to run, and what counts as busy.

Two failure modes are covered here, both of which are invisible until something
expensive breaks:

  * A trigger that builds the wrong remote command starts a detached process that
    fails on the box and still writes a log, so the caller sees "started" and
    finds out forty minutes later.
  * A run kind that `run_status` does not know about reads as IDLE, and
    `stop_ec2` will then happily power the box off mid-run. That has already
    happened once — the audit was missing from the pgrep list for a whole release.

Not run by CI — CI's pytest job is `working-directory: backend`. From the repo
root:  python -m pytest harness/tests/ -v
"""

from __future__ import annotations

import asyncio
import shlex
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from harness.remote_mcp import ssh_runner  # noqa: E402
from harness.remote_mcp.config import Config  # noqa: E402


@pytest.fixture
def cfg() -> Config:
    # Every field, from the real frozen dataclass — a fixture that guesses the
    # shape is the bug this whole file is here to stop.
    return Config(
        instance_id="i-test",
        region="us-east-1",
        ssh_key="/nowhere/key.cer",
        ssh_user="ubuntu",
        ssh_host="",
        drive_folder_id=None,
        remote_repo="/home/ubuntu/eura-repo",
        remote_venv="/home/ubuntu/eura-venv",
    )


@pytest.fixture
def captured(monkeypatch) -> list[str]:
    """Record the remote command instead of running it."""
    sent: list[str] = []

    def _fake(cfg, host, remote_cmd, timeout=60):
        sent.append(remote_cmd)
        return "STARTED\n"

    monkeypatch.setattr(ssh_runner, "run_ssh", _fake)
    return sent


def _payload(remote_cmd: str) -> str:
    """The script handed to `bash -lc` — for commands that are more than one call."""
    tokens = shlex.split(remote_cmd)
    return tokens[tokens.index("-lc") + 1]


def _argv(remote_cmd: str) -> list[str]:
    """The argv the box will actually receive.

    The driver call is `shlex.quote`d into a `bash -lc '<payload>'`, so asserting
    on the raw remote string tests the quoting of the quoting. Unwrapping to argv
    tests the thing that matters: what the program is invoked with.
    """
    tokens = shlex.split(remote_cmd)
    return shlex.split(tokens[tokens.index("-lc") + 1])


# --- what the box is told to run ------------------------------------------


def test_a_coaching_run_is_detached_so_it_outlives_the_ssh_session(cfg, captured):
    ssh_runner.trigger_coach(cfg, "1.2.3.4", persona="smoke_jordan", turns=4)
    cmd = captured[0]
    assert "setsid nohup" in cmd, "a run that dies with the SSH session is not a run"
    assert cmd.endswith("echo STARTED")
    argv = _argv(cmd)
    assert argv[1:3] == ["-m", "harness.coach_drive"]
    assert argv[argv.index("--persona") + 1] == "smoke_jordan"
    assert argv[argv.index("--turns") + 1] == "4"


def test_cold_reaches_the_command_line_and_the_run_id(cfg, captured):
    """`--cold` is the difference between the real product test and the easy one;
    a handle that does not say which ran makes two logs indistinguishable."""
    warm = ssh_runner.trigger_coach(cfg, "1.2.3.4", cold=False)
    cold = ssh_runner.trigger_coach(cfg, "1.2.3.4", cold=True)

    assert "--cold" not in _argv(captured[0])
    assert "--cold" in _argv(captured[1])
    assert warm["closet"] == "warm" and cold["closet"] == "cold"
    assert "warm" in warm["run_id"] and "cold" in cold["run_id"]


def test_the_run_marks_the_box_active_so_the_watchdog_does_not_kill_it(cfg, captured):
    """`auto_shutdown` powers the box off 15 minutes after the marker goes stale,
    and only the triggers touch it — polling status does not."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4")
    assert "touch /tmp/.harness_last_activity" in captured[0]


def test_keep_up_is_cleared_unless_asked_for(cfg, captured):
    """Leaving keep_up set means the box never self-stops and bills all night."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", keep_up=False)
    ssh_runner.trigger_coach(cfg, "1.2.3.4", keep_up=True)
    assert "rm -f /tmp/.harness_keep_up" in captured[0]
    assert "touch /tmp/.harness_keep_up" in captured[1]


def test_a_branch_is_checked_out_rather_than_merged(cfg, captured):
    """A harness that can only run `main` cannot test anything before it merges."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", ref="feat/coach-loop-live")
    cmd = captured[0]
    ref = shlex.quote("feat/coach-loop-live")
    assert f"git fetch origin {ref}" in cmd
    assert f"git checkout -B {ref} origin/{ref}" in cmd
    assert "git pull" not in cmd, "pull leaves the box on a merge of two refs"


def test_an_occasion_with_a_space_survives_the_nested_quoting(cfg, captured):
    """It is quoted twice — once into `bash -lc`, once by the shell reading that —
    so a naive f-string here would split the occasion into three arguments."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", occasion="first date, wine bar")
    argv = _argv(captured[0])
    assert argv[argv.index("--occasion") + 1] == "first date, wine bar"


def test_a_mart_run_drives_the_mart_and_carries_its_tier(cfg, captured):
    handle = ssh_runner.trigger_mart(
        cfg, "1.2.3.4", persona="smoke_jordan", turns=3, tier="warm"
    )
    argv = _argv(captured[0])
    assert argv[1:3] == ["-m", "harness.mart_drive"]
    assert argv[argv.index("--turns") + 1] == "3"
    assert argv[argv.index("--tier") + 1] == "warm"
    assert handle["kind"] == "mart"


def test_an_onboarding_batch_uploads_its_log_before_the_box_can_idle_out(cfg, captured):
    """Onboarding is the one runner that writes no run dir — what it prints IS the
    result, and that lives in /tmp on a box whose own shutdown clears /tmp. So the
    batch ends by publishing its log, and `;` rather than `&&` chains it: a run
    that FAILED is the log you most want to read.
    """
    handle = ssh_runner.trigger_onboarding(
        cfg, "1.2.3.4", persona="smoke_jordan", runs=2
    )
    payload = _payload(captured[0])

    assert "done; " in payload, "an && chain would drop the log of a failed batch"
    assert "-m harness.publish" in payload
    assert f"--run-id {handle['run_id']}" in payload, (
        "the Drive folder is named for the handle, or get_transcript(run_id) cannot find it"
    )
    assert "--kind onboarding" in payload
    assert payload.index("scripts.onboarding_drive") < payload.index("harness.publish")


@pytest.mark.parametrize(
    "trigger,kind", [("trigger_coach", "coach"), ("trigger_mart", "mart")]
)
def test_a_run_and_its_log_land_in_one_drive_folder(cfg, captured, trigger, kind):
    """The driver publishes its artifacts and the chained step publishes the log.
    Both are told the SAME run id, so one run is one folder — and that folder is
    named for the handle the caller is holding, so get_transcript(run_id) finds it.
    """
    handle = getattr(ssh_runner, trigger)(cfg, "1.2.3.4")
    payload = _payload(captured[0])
    argv = _argv(captured[0])

    assert argv[argv.index("--run-id") + 1] == handle["run_id"]
    assert f"--run-id {handle['run_id']} --kind {kind}" in payload
    assert " ; " in payload, "an && chain would drop the log of a run that failed"
    assert payload.index(f"harness.{kind}_drive") < payload.index("harness.publish")


def test_a_trigger_that_does_not_confirm_raises(cfg, monkeypatch):
    """No STARTED means nothing is running — returning a handle would be a lie."""
    monkeypatch.setattr(ssh_runner, "run_ssh", lambda *a, **k: "bash: git: not found")
    with pytest.raises(ssh_runner.SSHError):
        ssh_runner.trigger_coach(cfg, "1.2.3.4")


# --- what counts as busy ---------------------------------------------------


def _status(
    monkeypatch, coach: int = 0, mart: int = 0, scenario: int = 0, audit: int = 0
):
    """Assemble a run_status probe output with the counts under test.

    Built by joining the SAME separator the real probe uses, in the real order,
    so a probe added in the middle rather than appended breaks this test — which
    is exactly what re-points `uptime` at a process count.
    """
    parts = [
        str(scenario),
        str(audit),
        "up 3 minutes",
        "active",
        "/tmp/run_x.log",
        "no_keep_up",
        "200",
        str(coach),
        str(mart),
    ]
    monkeypatch.setattr(ssh_runner, "run_ssh", lambda *a, **k: "\n---\n".join(parts))
    return ssh_runner.run_status(None, "1.2.3.4")


def test_a_coaching_run_makes_the_box_busy(monkeypatch):
    st = _status(monkeypatch, coach=1)
    assert st["coach_running"] is True
    assert st["busy"] is True, "stop_ec2 would otherwise power off mid-run"


def test_a_mart_run_makes_the_box_busy(monkeypatch):
    st = _status(monkeypatch, mart=1)
    assert st["mart_running"] is True and st["busy"] is True


def test_an_idle_box_is_still_idle(monkeypatch):
    st = _status(monkeypatch)
    assert st["busy"] is False
    assert st["coach_running"] is False and st["mart_running"] is False


def test_the_appended_probes_did_not_shift_the_existing_fields(monkeypatch):
    """The regression this guards: inserting a probe mid-list silently re-points
    every field after it, so `uptime` becomes a pgrep count and vllm reads wrong."""
    st = _status(monkeypatch, scenario=2, audit=1, coach=1, mart=1)
    assert st["uptime"] == "up 3 minutes"
    assert st["vllm"] == "active"
    assert st["vllm_serving"] is True
    assert st["latest_log"] == "/tmp/run_x.log"
    assert st["keep_up"] is False
    assert (st["orchestrator_procs"], st["audit_procs"]) == (2, 1)


# --- the tools reject bad arguments before booting anything ----------------


def test_a_bad_server_is_rejected_before_the_box_is_started():
    """The run is detached, so an argument the driver rejects would otherwise
    boot an instance, report "started", and die on the box seconds later."""
    from harness.remote_mcp import server as srv

    out = srv.run_coach(server="nope")
    assert "error" in out and "eura" in out["error"]
    assert "run_id" not in out


@pytest.mark.parametrize("tool", ["run_coach", "run_mart"])
def test_zero_turns_is_rejected_rather_than_starting_an_empty_run(tool):
    from harness.remote_mcp import server as srv

    out = getattr(srv, tool)(turns=0)
    assert "error" in out and "at least 1" in out["error"]


def test_a_box_running_older_code_does_not_crash_the_status_read(monkeypatch):
    """The Windows MCP updates the moment Claude Desktop restarts; the box only
    updates when a run git-pulls. So a status read against a box that predates
    the coach/mart probes is a REAL state, not a hypothetical — and it must
    degrade to "not running" rather than raising IndexError."""
    old_probe = [
        "0",
        "1",
        "up 3 minutes",
        "active",
        "/tmp/audit-x.log",
        "no_keep_up",
        "200",
    ]
    monkeypatch.setattr(
        ssh_runner, "run_ssh", lambda *a, **k: "\n---\n".join(old_probe)
    )
    st = ssh_runner.run_status(None, "1.2.3.4")

    assert st["coach_running"] is False and st["mart_running"] is False
    assert st["audit_running"] is True
    assert st["busy"] is True, "the audit it DOES know about must still protect the box"


def test_a_non_numeric_turns_reports_rather_than_raising_into_the_client():
    """`a harness door must report its failure, never raise into the client` —
    the rule the whole MCP layer is built on, and easy to break with a bare
    int() in front of the try."""
    from harness.remote_mcp import server as srv

    out = srv.run_coach(turns="six")
    assert isinstance(out, dict) and "error" in out


# --- the box's own watchdog ------------------------------------------------


def test_every_program_a_trigger_launches_is_one_the_watchdog_calls_busy():
    """`auto_shutdown` powers the box off after 15 idle minutes, and it decides
    "idle" by pgrep. A driver that is launched but not listed is a run the box
    kills halfway through — the symptom being "SSH suddenly broke, but the
    instance says running".

    Derived from ssh_runner rather than hardcoded, so a NEW trigger added without
    a matching pattern fails here instead of in the middle of a 40-minute run.
    Both coach and mart survived only by accident before this: they hold an
    `eura_mcp.server` child that happened to match, except the mart holds
    `mart_mcp.server` and matched nothing at all.
    """
    import re

    from harness import auto_shutdown

    launched = set(
        re.findall(
            r"-m (?:harness|scripts)\.[a-z_.]+",
            Path(ssh_runner.__file__).read_text(encoding="utf-8"),
        )
    )
    guarded = {p.replace("\\", "") for p in auto_shutdown.BUSY_PATTERNS}

    assert launched, "no driver invocations found — the regex or ssh_runner moved"
    assert launched <= guarded, (
        f"launched but not watched: {sorted(launched - guarded)}"
    )


def test_the_watchdog_patterns_keep_their_escaped_dots():
    """`pgrep -f` takes an ERE, so an unescaped dot matches `harness/coach_drive.py`
    in any command line — a stray grep or an editor would read as busy and the box
    would never shut down at all."""
    from harness import auto_shutdown

    for pattern in auto_shutdown.BUSY_PATTERNS:
        assert "\." in pattern, f"unescaped dot in {pattern!r}"


# ---------------------------------------------------------------------------
# I4 (2026-08-21) — the occasion override that never overrode.
#
# This trigger forwarded --occasion and NOT --in-play, and coach_drive carried a
# separate hardcoded in_play default ("figuring out a first date outfit"). So an
# override reached the box alone and the persona brief rendered both, verbatim:
#
#     You're getting ready for: a funeral service.
#     What you're working on: figuring out a first date outfit.
#
# Every run in the 2026-08-20 batch opened on a dual occasion because of this, and
# that artifact was then read as evidence for A7 multi-occasion behaviour.
# ---------------------------------------------------------------------------


def test_in_play_is_forwarded_alongside_occasion(cfg, captured):
    ssh_runner.trigger_coach(
        cfg,
        "1.2.3.4",
        occasion="a funeral service",
        in_play="figuring out what to wear for a funeral service",
    )
    argv = _argv(captured[0])
    assert argv[argv.index("--occasion") + 1] == "a funeral service"
    assert (
        argv[argv.index("--in-play") + 1]
        == "figuring out what to wear for a funeral service"
    )


def test_occasion_without_in_play_sends_no_stale_default(cfg, captured):
    """The override arrives alone and coach_drive derives the rest. What must NOT
    happen is a first-date in_play riding along behind a funeral occasion."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", occasion="a funeral service")
    argv = _argv(captured[0])
    assert "--in-play" not in argv
    assert "first date" not in " ".join(argv)


def test_coach_drive_derives_in_play_from_occasion():
    """The real guard: with in_play unset, it must follow the occasion rather than
    fall back to a first-date constant."""
    from harness.coach_drive import _derive_in_play

    derived = _derive_in_play("a funeral service")
    assert "funeral" in derived
    assert "first date" not in derived


def test_scripted_persona_follows_the_occasion():
    """--dry-run/--scripted-persona used to open with a hardcoded "first date at a wine
    bar" line, contradicting any --occasion on turn 1 of every scripted run."""
    from harness.coach_drive import _ScriptedVLLM

    client = _ScriptedVLLM(occasion="a funeral service")
    first = asyncio.run(client.generate([]))
    assert "funeral" in first
    assert "first date" not in first


def test_scripted_persona_default_is_unchanged():
    from harness.coach_drive import _ScriptedVLLM

    first = asyncio.run(_ScriptedVLLM().generate([]))
    assert "first date, wine bar" in first


class TestTheManifestSentinel:
    """F5 (Phase G, W0.6) — the box did not stop itself, and the reason is not the watchdog.

    `keep_up=False` clears `/tmp/.harness_keep_up` as the first thing that run does ON THE BOX. It
    rides on the last run of a manifest. In the Phase F wave that run was `nonfashion_black_frame`,
    which `run_coach` refused in its own pre-flight before any ssh — so the clear never ran, the
    marker from the previous `keep_up=True` run survived, and the box idled until it was stopped by
    hand. The shutdown was hung on a run that could fail, in the one place that skips the clear.

    `release_box` takes no arguments, so there is nothing about it to refuse.
    """

    def test_release_box_is_exposed_as_a_tool(self):
        from harness.remote_mcp import server as srv

        assert hasattr(srv, "release_box"), "the manifest sentinel is not exposed"

    def test_it_takes_no_arguments_which_is_the_whole_point(self):
        import inspect

        from harness.remote_mcp import server as srv

        fn = getattr(srv.release_box, "fn", srv.release_box)
        params = [p for p in inspect.signature(fn).parameters]
        assert params == [], (
            f"release_box takes {params} — every argument is a way for the last run of a wave to "
            "be refused before it reaches the box, which is the defect it exists to remove"
        )

    def test_it_clears_the_marker_the_watchdog_reads(self):
        import inspect

        from harness.auto_shutdown import KEEP_UP_MARKER
        from harness.remote_mcp import ssh_runner

        src = inspect.getsource(ssh_runner.release_box)
        assert str(KEEP_UP_MARKER) in src, (
            "release_box does not clear the path auto_shutdown actually reads — two names for one "
            "marker is how this silently stops working"
        )

    def test_it_reads_the_shape_run_ssh_actually_returns(self):
        """IT SHIPPED BROKEN AND THE SUITE WAS GREEN. `run_ssh` returns a STRING; `release_box`
        called `.get()` on it. Every test above asserts the tool's SHAPE — no arguments, right
        path, missing host handled — and none of them execute the ssh branch, so the bug survived
        to its FIRST REAL FIRING: the sentinel at the end of a 56-run wave raised
        AttributeError and left the box holding its keep-up marker. F5 reproduced the failure
        F5 exists to prevent.

        This drives the real code path with both return shapes, so neither can break it again.
        """
        from unittest import mock

        from harness.remote_mcp import ssh_runner

        for shape in ("released\n", {"rc": 0, "stdout": "released\n"}):
            with mock.patch.object(ssh_runner, "run_ssh", return_value=shape):
                out = ssh_runner.release_box(object(), "host")
            assert out["released"] is True, (
                f"the sentinel cannot read {type(shape).__name__}"
            )

        with mock.patch.object(ssh_runner, "run_ssh", return_value="permission denied"):
            assert ssh_runner.release_box(object(), "host")["released"] is False

    def test_no_running_instance_is_released_not_failed(self):
        """No box means no bill, which is the state this reaches. Reporting it as an error would
        have a caller retry a manifest tail that is already done."""
        from unittest import mock

        from harness.remote_mcp import server as srv

        fn = getattr(srv.release_box, "fn", srv.release_box)
        with mock.patch.object(srv.ec2_lifecycle, "resolve_host", return_value=None):
            out = fn()
        assert out.get("released") is True
        assert not out.get("error")
