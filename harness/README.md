# Eura Harness

Automated test harness for Eura's coaching pipeline. A local persona model (Qwen3-VL 8B on EC2) plays a user, sends messages through the `eura-profile-injection` MCP to the real Eura backend, and captures full transcripts + structured diagnostics.

## What it does

- **Multi-turn scenarios**: reads persona + scenario YAML, spawns `eura-profile-injection` MCP, uses vLLM (Qwen3-VL 8B, 4-bit) as the persona, sends N turns through Eura, captures everything.
- **Every run kind uploads to Drive**: scenario, coach, mart, review and onboarding runs all land in `eura-harness/transcripts/<run>/` in the shared Eura Google Drive, published at the END of the run (`publish.py`) — before the box can idle out. The box wipes `/tmp` when it powers off and `list_runs` reads Drive, so an artifact that was never uploaded costs a reboot to read.
- **Triggerable from Claude Desktop**: local stdio MCP wraps SSH + boto3, so both devs can trigger runs from their laptops.
- **Spin-up-on-demand EC2**: auto-starts on run trigger, auto-shuts down after 15 min idle.

## Architecture

```
Dev's laptop (Windows or Mac):
  Claude Desktop
    ↓ stdio
  eura-harness MCP (harness/remote_mcp/)
    ├→ boto3 (start/stop/status EC2)
    ├→ SSH to EC2 (trigger runs)
    └→ Drive API (list/get transcripts)

EC2 (i-0123456789abcdef0, spin-up-on-demand):
  systemd:
    - vllm-qwen3 (Qwen3-VL 8B, compressed-tensors W4A16, port 8001, localhost)
  On trigger:
    - git pull main
    - python -m harness.orchestrator scenarios/<name>.yaml
    - python -m harness.publish → upload that kind's artifacts to Drive
    - append to runs.jsonl index
  Auto-shutdown:
    - harness/auto_shutdown.py runs every 5 min via cron
    - shuts down if idle > 15 min AND no orchestrator/eura_mcp running
```

## Key files

- `orchestrator.py` — main entry: reads YAML, spawns MCP, runs scenario, writes artifacts, uploads to Drive
- `mcp_client.py` — wraps `eura-profile-injection` MCP (checks for `"error"` key on every call — MCP returns errors as dict fields, not protocol errors)
- `vllm_client.py` — wraps Qwen3-VL 8B (thinking mode disabled per-request)
- `persona_prompt.py` — builds persona system prompt from YAML
- `scenario.py` — loads + validates persona + scenario YAML
- `transcript.py` — writes transcript.md (human) + raw_turns.json (structured)
- `publish.py` — the last step of every run: uploads that kind's artifacts to Drive and appends the run index. Called from a `finally`, so a run that DIED still publishes what it managed to write. `--log` publishes a detached run's log into the same folder (chained onto the coach, mart and onboarding triggers — onboarding writes no run dir at all, so its log is the whole record)
- `drive_uploader/` — Google Drive upload using existing Eura OAuth (drive.file scope)
- `remote_mcp/` — local stdio MCP for Claude Desktop
- `auto_shutdown.py` — idle watchdog cron script
- `personas/` — persona YAMLs (character sheets)
- `scenarios/` — scenario YAMLs (situations to test)
- `runs/` — gitignored, per-run output

## Running a scenario locally on EC2

```bash
cd ~/eura-repo
source ~/eura-venv/bin/activate
python -m harness.orchestrator harness/scenarios/smoke_first_date.yaml
```

Flags:
- `--keep-user` — skip the final `reset` so the seeded test user survives for inspection.

Output lands in `harness/runs/<UTC timestamp>_<scenario_id>/`:

| File | What |
|---|---|
| `transcript.md` | human-readable conversation + per-turn diagnostics |
| `raw_turns.json` | full structured payload per turn |
| `persona_system_prompt.txt` | the exact prompt the persona LLM was given |

## Triggering from Claude Desktop

Install the remote MCP (see `harness/remote_mcp/README.md`), then in Claude Desktop:
- `start_ec2()` — boot the harness box
- `run_scenario("smoke_first_date_fall")` — trigger a run
- `list_runs()` — see recent runs from Drive
- `get_transcript(run_id)` — fetch a transcript
- `stop_ec2()` — shut down (or wait for 15-min auto-shutdown)

## Constraints and gotchas

- Test user IDs must start with `test_` (enforced by MCP tools; safety guardrail)
- vLLM pinned to 0.27.1; do NOT `pip install -U vllm` (flashinfer incompatibility with Python 3.10)
- Drive OAuth reuses Eura's existing prod token — do NOT re-mint (would revoke live Visual QA uploads)
- Drive folder `eura-harness/` was created via API (drive.file scope makes browser-created folders invisible to the app)
- Auto-shutdown watchdog protects against runaway EC2 costs; ~15 min idle → shutdown

### Scenario-authoring gotchas

Properties of the MCP and controller, not of the harness. Each one silently
produces a plausible-but-wrong result if ignored — which is why they're enforced
in code rather than left as advice.

- **The MCP never raises on business errors.** Tools return `{"error": "..."}` with
  `isError: False`. `mcp_client.py` checks every response and raises `MCPToolError`.
  Don't bypass it — a scenario where nothing seeded would otherwise read as a pass.
- **`end_session` is mandatory between sessions.** The pooled controller holds one
  fixed `session_id` and distill uses `INSERT ... ON CONFLICT DO NOTHING`. Skip the
  eviction and only the *first* session of a multi-session arc ever distils; the rest
  no-op silently.
- **`reset` is mandatory between runs.** The `shop` gate, phone attach, and pending CV
  read are sticky per test-user and only `reset` clears them.
- **Never reuse a literal turn string.** The controller caches responses by transcript;
  a repeat short-circuits the pipeline and reports `knowledge_fired=None` /
  `knowledge_count=None` — a cache artifact, not a knowledge signal. Seeds are
  *guidance*; the persona LLM rephrases each turn, which keeps this safe.
- **CV context is deferred one turn.** `camera_result` lands on the *next* coaching turn,
  mirroring prod's fire-and-forget read — Eura is blind on the turn she's shown. Any CV
  assertion needs ≥2 turns.
- **`disable_knowledge` typos are dangerous.** The MCP coerces unknown values to `"off"`,
  so a misspelled arm silently becomes the control arm. `scenario.py` validates against
  the allowed set and refuses to run instead.
- **`user_id` → DB row is `uuid5`-deterministic.** Same slug, same row. The orchestrator
  appends a timestamp so repeated or parallel runs can't collide.

## Model routing

- Persona turns: Qwen3-VL 8B (vLLM localhost:8001)
- Coaching turns: whatever `eura-profile-injection` uses (currently `claude-sonnet-4-6` via Anthropic API)

## Related tooling (not in this folder)

- `eura-pipeline-audit` skill (CD) — batch audit runs; Phase 4d will port an EC2 version
- `eura-buildloop`, `eura-coaching-harness` skills (CD) — stay in CD for interactive use
