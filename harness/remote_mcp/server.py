"""`eura-harness` — local stdio MCP for Claude Desktop.

Runs on a developer's machine, not on EC2. Drives the harness box remotely:
boto3 for lifecycle, SSH to trigger runs, Drive to read results back.

Every tool returns a dict and reports failure as {"error": ...} rather than
raising, so a transport hiccup surfaces as readable text in Claude Desktop
instead of a stack trace.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from . import drive_client, ec2_lifecycle, ssh_runner
from .config import Config, ConfigError

mcp = FastMCP("eura-harness")


def _cfg() -> Config:
    return Config.load()


def _err(e: Exception) -> dict[str, Any]:
    return {"error": f"{type(e).__name__}: {e}"}


@mcp.tool()
def ec2_status() -> dict:
    """EC2 state for the harness box: running/stopped, IP, uptime, vLLM health,
    and whether an orchestrator run is currently in flight."""
    try:
        cfg = _cfg()
        # Report the SAME readiness the run_* tools gate on, and say which gate is
        # holding. A box that is `running` with status checks still `initializing`
        # used to surface here as a bare ssh error with no hint why.
        ready, detail = ec2_lifecycle.is_ready(cfg)
        if not ready:
            blocked = detail.get("ready_blocked_on")
            notes = {
                "instance_state": "instance is not running — start_ec2() or run_scenario() will boot it",
                "status_checks": (
                    "running, but EC2 status checks have not cleared — the box drops ssh "
                    "in this window. start_ec2() waits it out."
                ),
                "ssh_auth": (
                    "status checks are ok but ssh did not succeed — see ssh_error and "
                    "ssh_diagnostics below, then call ssh_probe() for a -vvv trace that "
                    "says which layer is failing"
                ),
            }
            return {
                **detail,
                "orchestrator_running": False,
                "ready": False,
                "note": notes.get(blocked, f"not ready ({blocked})"),
            }
        host = detail["public_ip"]
        try:
            return {**detail, "ready": True, **ssh_runner.run_status(cfg, host)}
        except Exception as e:  # noqa: BLE001
            return {**detail, "ssh_error": str(e)}
    except (ConfigError, Exception) as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def start_ec2(wait: bool = True) -> dict:
    """Start the harness EC2 instance if stopped.

    With wait=True (default) this blocks until SSH actually accepts connections,
    not merely until EC2 reports 'running' — the two are ~60-90s apart and a
    premature success would make the next call fail."""
    try:
        return ec2_lifecycle.start(_cfg(), wait=wait)
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def stop_ec2(wait: bool = False) -> dict:
    """Stop the harness EC2 instance. Refuses if a run is in flight."""
    try:
        cfg = _cfg()
        info = ec2_lifecycle.describe(cfg)
        if info["state"] == "running":
            host = info.get("public_ip") or cfg.ssh_host
            if host and ec2_lifecycle.ssh_ready(host):
                try:
                    st = ssh_runner.run_status(cfg, host)
                    # `busy` covers scenario runs AND pipeline audits; checking
                    # only orchestrator_running would happily stop the box 40
                    # minutes into a 180-call audit.
                    if (
                        st.get("busy")
                        or st.get("orchestrator_running")
                        or st.get("audit_running")
                    ):
                        kind = next(
                            (
                                label
                                for flag, label in (
                                    ("audit_running", "pipeline audit"),
                                    ("coach_running", "coaching run"),
                                    ("mart_running", "mart run"),
                                    ("orchestrator_running", "orchestrator run"),
                                )
                                if st.get(flag)
                            ),
                            "harness run",
                        )
                        return {
                            "error": f"refusing to stop: a {kind} is in flight",
                            "status": st,
                            "hint": "wait for it to finish, or stop it on the box first",
                        }
                except Exception:  # noqa: BLE001 — status is advisory
                    pass
        return ec2_lifecycle.stop(cfg, wait=wait)
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def run_scenario(scenario_name: str, keep_up: bool = False) -> dict:
    """Trigger a harness scenario on EC2, auto-starting the box if stopped.

    scenario_name: bare id (e.g. 'smoke_first_date') or a repo-relative path.
    keep_up: leave the auto-shutdown watchdog disabled after this run — use for
             a batch, otherwise the box stops ~15 min after it goes idle.

    Returns immediately with a run handle; the run is detached and outlives the
    SSH session. Poll ec2_status() or list_runs()."""
    try:
        cfg = _cfg()
        # Always go through start(): `state == running` is NOT proof the box is
        # usable — a box someone started 30s ago is running, accepts TCP on 22,
        # and still drops ssh with "Connection timed out" until its status checks
        # clear. start() is a no-op wait when the box is genuinely ready.
        boot = ec2_lifecycle.start(cfg, wait=True)
        if not boot.get("ssh_ready"):
            return {"error": "EC2 did not become ready in time", "boot": boot}
        host = ec2_lifecycle.resolve_host(cfg)
        # A scenario's user is played by the local Qwen, so a run launched before
        # vLLM can serve is a detached run that fails and still writes a
        # transcript. This is the tool that genuinely depends on it.
        vllm = ssh_runner.await_vllm(cfg, host)
        if not vllm.get("vllm_serving"):
            return {
                "error": f"vLLM is not serving (http {vllm.get('vllm_http')}) — scenario not started",
                "status": vllm,
                "boot": boot,
            }
        result = ssh_runner.trigger_run(cfg, host, scenario_name, keep_up=keep_up)
        if boot.get("action") == "started":
            result["boot"] = boot
            result["note"] = (
                result.get("note", "")
                + " EC2 was started for this run; first turn also pays model warm-up."
            )
        return result
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def run_onboarding(
    persona: str = "smoke_jordan",
    runs: int = 1,
    keep_up: bool = False,
    ref: str = "main",
) -> dict:
    """Take a simulated user through Eura's voice onboarding on EC2.

    Qwen plays the person described by the persona file and answers her seven
    questions in their own words; the run goes through the real extractors and the
    real writers, then scores what Eura ended up holding against what the persona
    file said was true.

    persona: id under harness/personas (e.g. 'smoke_jordan').
    runs:    how many independent runs — each starts from a fresh blank user, so
             this measures variance rather than repeating one conversation.
    keep_up: leave the shutdown watchdog off for a batch.
    ref:     branch to run. Defaults to main; pass a feature branch to test
             onboarding changes before they merge, which is when it matters.

    Returns a run handle; read results with tail_run_log(log_path)."""
    try:
        cfg = _cfg()
        boot = ec2_lifecycle.start(cfg, wait=True)
        if not boot.get("ssh_ready"):
            return {"error": "EC2 did not become ready in time", "boot": boot}
        host = ec2_lifecycle.resolve_host(cfg)
        # Onboarding's user IS Qwen — seven calls per run — so this is a tool with a
        # genuine dependency, and a run launched before the model serves is a
        # detached failure that still writes a scorecard reading 0/13. Same reason
        # #582 moved the gate onto run_scenario, and the same shape of answer:
        # refuse to start rather than start and fail.
        vllm = ssh_runner.await_vllm(cfg, host)
        if not vllm.get("vllm_serving"):
            return {
                "error": f"vLLM is not serving (http {vllm.get('vllm_http')}) — onboarding not started",
                "status": vllm,
                "boot": boot,
            }
        # Bounded: `runs` is a number a human types, the box is billed by the hour,
        # and the loop is detached — a slipped zero would not be noticed until the
        # invoice. 25 is well past any batch worth reading by hand.
        runs = max(1, min(int(runs), 25))
        result = ssh_runner.trigger_onboarding(
            cfg, host, persona, runs=runs, keep_up=keep_up, ref=ref
        )
        result["vllm"] = vllm
        if boot.get("action") == "started":
            result["boot"] = boot
        return result
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def ssh_probe(connect_timeout: int = 5) -> dict:
    """Diagnose an ssh failure from inside the MCP's own process.

    Runs a raw TCP connect to port 22 and then `ssh -vvv`, and returns the full
    verbose trace plus timings. Use when ec2_status() reports
    `ready_blocked_on: ssh_auth`, or when ssh hangs rather than failing.

    This exists because a developer's shell and this process are not the same
    environment — different PATH, different inherited variables, different
    launcher — so a probe run from a terminal cannot answer why the MCP fails.
    Only a probe from HERE can.

    Reading it: `tcp_ok: false` means the network path is blocked for this
    process (firewall / AV / proxy / VPN) and ssh is a bystander. `tcp_ok: true`
    with the trace stopping at `kex_exchange_identification` points at something
    inspecting the connection; stopping at auth lines points at the key.
    """
    try:
        cfg = _cfg()
        info = ec2_lifecycle.describe(cfg)
        if info["state"] != "running":
            return {
                **info,
                "error": f"instance is {info['state']} — start it before probing",
            }
        host = info.get("public_ip") or cfg.ssh_host
        return ssh_runner.probe_ssh(cfg, host, connect_timeout=connect_timeout)
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def list_runs(limit: int = 20) -> dict:
    """List recent harness runs. Reads Drive first (works while EC2 is stopped);
    falls back to the on-box runs.jsonl if Drive is unavailable."""
    try:
        rows = drive_client.list_runs(limit=limit)
        return {"source": "drive", "count": len(rows), "runs": rows}
    except Exception as drive_exc:  # noqa: BLE001
        try:
            cfg = _cfg()
            info = ec2_lifecycle.describe(cfg)
            if info["state"] != "running":
                return {
                    "error": f"Drive unavailable ({drive_exc}) and EC2 is {info['state']}"
                }
            host = ec2_lifecycle.resolve_host(cfg)
            rows = ssh_runner.fetch_remote_index(cfg, host, limit=limit)
            return {
                "source": "ec2:runs.jsonl",
                "count": len(rows),
                "runs": rows,
                "drive_error": str(drive_exc),
            }
        except Exception as e:  # noqa: BLE001
            return {"error": f"drive: {drive_exc} | ec2: {e}"}


@mcp.tool()
def get_transcript(run_id: str, filename: str = "transcript.md") -> str:
    """Fetch a run's transcript.md (or raw_turns.json) from Drive by run_id."""
    try:
        return drive_client.get_file_text(run_id, filename=filename)
    except Exception as e:  # noqa: BLE001
        return f"ERROR: {type(e).__name__}: {e}"


@mcp.tool()
def run_pipeline_audit(
    count: int = 10,
    mix_rate: float = 0.3,
    keep_up: bool = False,
    gender: str | None = None,
) -> dict:
    """Trigger a pipeline audit on EC2 — a batched sweep of Eura's six-stage
    perception pipeline across sampled photos x contrasting scenarios x 2 personas.

    Args:
        count: photos to sample (default 10). Each photo costs ~18 pipeline calls.
        mix_rate: fraction of photos paired with a B-type prompt (default 0.3).
        keep_up: suppress the idle watchdog after this run (use for a long batch).
        gender: "male" | "female". One run is one gender — the pool is filtered to
            match the personas. Omit to alternate from the last run.

    Auto-starts EC2 if stopped. Returns immediately with a run handle — a
    10-photo audit is 180 calls and takes 30-50 minutes, far past any SSH
    timeout, so the run is detached. Poll ec2_status(), then get_audit_report().
    """
    try:
        cfg = _cfg()
        # See run_scenario: `state == running` is not readiness.
        boot = ec2_lifecycle.start(cfg, wait=True)
        if not boot.get("ssh_ready"):
            return {"error": "EC2 did not become ready in time", "boot": boot}
        host = ec2_lifecycle.resolve_host(cfg)

        # NO vLLM PRE-FLIGHT HERE. The audit drives the six inspect_* stages, which
        # call OpenAI and Anthropic — it never touches the local Qwen. An earlier
        # version gated here on the wrong assumption, which meant a slow-loading or
        # dead vLLM blocked audits that did not need it, after waiting 5 minutes to
        # find out. `grep -rn vllm harness/pipeline_audit/` is empty.

        result = ssh_runner.trigger_audit(
            cfg, host, count=count, mix_rate=mix_rate, keep_up=keep_up, gender=gender
        )
        if boot.get("action") == "started":
            result["boot"] = boot
        return result
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def get_audit_report(date: str | None = None, format: str = "html") -> str | dict:
    """Fetch a pipeline audit report from Drive.

    Args:
        date: YYYY-MM-DD. Omit for the most recent report.
        format:
            "html" (default) the document, falling back to the pointer over 30KB.
            "url" never downloads the body; returns {url, drive_file_id,
                filename, size_bytes}. Cheapest — use it to say WHICH report ran.
            "inline" the document always, whatever the size. Use this when you
                are going to RENDER the report as an artifact for someone to
                read, which is the only way to actually look at one.

    IMPORTANT — the Drive url is not viewable. Drive previews an .html file as
    SOURCE TEXT rather than as a page, so handing someone that link shows them
    markup. To put a report in front of a human: call format="inline", publish
    the HTML as an artifact, and give them the artifact link instead.

    Reports run 55-75KB, and routing that through a chat costs ~15-18K tokens,
    so "url" stays the default path for merely identifying a run.
    """
    try:
        name = f"audit_{date}.html" if date else None
        return drive_client.get_audit_report(name, fmt=format)
    except Exception as e:  # noqa: BLE001
        return f"ERROR: {type(e).__name__}: {e}"


@mcp.tool()
def run_coach(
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
    onboarding: bool = False,
) -> dict:
    """Run the BUILD LOOP on EC2 — Qwen plays the user, Eura coaches, auto-starting the box.

    Args:
        persona: persona id under harness/personas/ (default smoke_jordan).
        turns:   coaching turns. EVERY turn is a real controller call — this is the meter.
        onboarding: run REAL onboarding first and coach the SAME user, unreset and
                 unseeded — the cold-start chain. The path 100% of TestFlight users walk:
                 a blank account, onboarding, then a first coaching turn on whatever she
                 actually learned. Overrides `cold`, which describes a seed that does not
                 happen here. Costs ~7 extra Qwen turns (free, on the box's own GPU).
        cold:    True seeds NO wardrobe, so she has to ask what he owns before she can
                 substitute from it. That is the real product condition (there is no
                 closet upload) and the only setting under which "did she ask?" means
                 anything. False (WARM) seeds `owns` and is the easier, cheaper run.
        server:  "eura" (eura-profile-injection, prod-shaped) or "sandbox" (durable loop).
        pack:    a SCRIPTED pack from harness/coach_drive.PACKS. The user's turns are
                 fixed lines rather than Qwen, so the run is reproducible and every
                 turn is still a real metered controller call. A pack OWNS its
                 occasion and turn count, so `occasion`/`turns` are ignored with one.
                 Until this argument existed, every pack was laptop-only — the
                 scenario-coverage packs could not reach the batch they were built
                 for.
        messy:   brief Qwen to be terse, vague and self-contradictory. Ignored with a
                 pack, which carries its own words.
        occasion: overrides the seeded occasion.
        in_play:  overrides what the persona believes they are working on. Leave empty and
                  it is DERIVED from `occasion` — which is the fix for I4. These were two
                  independent defaults, and this trigger forwarded only `occasion`, so
                  every overridden run put a contradiction in the persona brief:
                  "getting ready for: a funeral service / working on: figuring out a
                  first date outfit". That is why all 14 runs in the 2026-08-20 batch
                  opened on a dual occasion.

    Returns immediately with a run handle; the run is detached and outlives the SSH
    session. Poll ec2_status(), then tail_run_log(log_path) for the scorecard —
    which counts the MCP's own per-turn build_loop grading (proposed / named a piece /
    asked the gap / capability leaks), not a second opinion of her prose.
    """
    try:
        # Checked BEFORE the box is started, because the run is detached: an argument
        # the driver rejects would otherwise boot an instance, report "started", and
        # die on the box seconds later with the caller none the wiser. Inside the
        # try so a non-numeric `turns` reports like every other failure here — this
        # module's rule is that a harness door reports, never raises into the client.
        if server not in ("eura", "sandbox"):
            return {"error": f"server must be 'eura' or 'sandbox', got {server!r}"}
        if int(turns) < 1 and not pack:
            return {"error": f"turns must be at least 1, got {turns}"}
        # Validated HERE, before the box boots, for the reason the comment above
        # gives: the run is detached, so a bad argument would otherwise start an
        # instance, report "started", and die on the box with the caller none the
        # wiser. A pack name is the easiest thing in this signature to typo.
        if pack:
            from harness.coach_drive import PACKS

            if pack not in PACKS:
                return {
                    "error": f"unknown pack {pack!r} — choose from {', '.join(sorted(PACKS))}"
                }
            required = (PACKS[pack].get("persona") or "").strip()
            if required and required != persona:
                return {
                    "error": (
                        f"pack {pack!r} requires --persona {required}; got {persona!r}. "
                        "A pack whose user turns name garments only one persona owns is "
                        "incoherent against any other, and measures nothing."
                    )
                }
        cfg = _cfg()
        # See run_scenario: `state == running` is NOT proof the box is usable.
        boot = ec2_lifecycle.start(cfg, wait=True)
        if not boot.get("ssh_ready"):
            return {"error": "EC2 did not become ready in time", "boot": boot}
        host = ec2_lifecycle.resolve_host(cfg)
        # Qwen writes every user turn here, so unlike the pipeline audit this run
        # genuinely depends on vLLM. Starting before it serves produces a detached
        # failure that still writes a log.
        vllm = ssh_runner.await_vllm(cfg, host)
        if not vllm.get("vllm_serving"):
            return {
                "error": f"vLLM is not serving (http {vllm.get('vllm_http')}) — coaching run not started",
                "status": vllm,
                "boot": boot,
            }
        result = ssh_runner.trigger_coach(
            cfg,
            host,
            persona=persona,
            turns=turns,
            cold=cold,
            server=server,
            keep_up=keep_up,
            ref=ref,
            occasion=occasion,
            in_play=in_play,
            pack=pack,
            messy=messy,
            onboarding=onboarding,
        )
        if boot.get("action") == "started":
            result["boot"] = boot
            result["note"] = (
                result.get("note", "")
                + " EC2 was started for this run; the first turn also pays model warm-up."
            )
        return result
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def run_mart(
    persona: str = "smoke_jordan",
    turns: int = 5,
    tier: str = "cold",
    keep_up: bool = False,
    ref: str = "main",
) -> dict:
    """Run the MART loop on EC2 — Qwen reacts to drop after drop, auto-starting the box.

    Args:
        persona: persona id under harness/personas/.
        turns:   mart drops. EVERY drop is a real product search — this is the meter.
        tier:    budget tier passed through to mart_surface.

    The mart's contract is that a soft signal REPEATED becomes a hard avoid, so a
    single drop cannot evaluate it; the scorecard reports whether a stated preference
    reached the NEXT drop, against churn as the control. Detached — poll ec2_status(),
    then tail_run_log(log_path).
    """
    try:
        if int(turns) < 1:
            return {"error": f"turns must be at least 1, got {turns}"}
        cfg = _cfg()
        boot = ec2_lifecycle.start(cfg, wait=True)
        if not boot.get("ssh_ready"):
            return {"error": "EC2 did not become ready in time", "boot": boot}
        host = ec2_lifecycle.resolve_host(cfg)
        vllm = ssh_runner.await_vllm(cfg, host)
        if not vllm.get("vllm_serving"):
            return {
                "error": f"vLLM is not serving (http {vllm.get('vllm_http')}) — mart run not started",
                "status": vllm,
                "boot": boot,
            }
        result = ssh_runner.trigger_mart(
            cfg, host, persona=persona, turns=turns, tier=tier, keep_up=keep_up, ref=ref
        )
        if boot.get("action") == "started":
            result["boot"] = boot
        return result
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def tail_run_log(log_path: str, lines: int = 40) -> str:
    """Tail a live run's log on EC2 — useful while a scenario is still going."""
    try:
        cfg = _cfg()
        host = ec2_lifecycle.resolve_host(cfg)
        return ssh_runner.tail_log(cfg, host, log_path, lines=lines)
    except Exception as e:  # noqa: BLE001
        return f"ERROR: {type(e).__name__}: {e}"


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
