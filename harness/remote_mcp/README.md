# `eura-harness` MCP (Claude Desktop)

Runs on **your machine**, not on EC2. Starts/stops the harness box, triggers
scenario runs over SSH, and reads transcripts back from Drive.

## Install

```bash
cd /path/to/eura-repo
pip install -r harness/remote_mcp/requirements.txt
```

## Configure

Create `eura-repo/.env.harness` (gitignored — never commit):

```bash
# --- EC2 ---
EURA_EC2_INSTANCE_ID=i-0123456789abcdef0
EURA_EC2_REGION=us-east-1
EURA_EC2_SSH_KEY=~/.ssh/your-ec2-key.pem
EURA_EC2_USER=ubuntu
# Optional. Only pin this if the address is an ELASTIC IP — an ordinary public
# IP is reassigned on every stop/start, and a stale pin sends SSH to a stranger's
# box. Leave unset to resolve the current IP from EC2 on each call.
# EURA_EC2_HOST=203.0.113.10

# --- Drive (read side, for list_runs / get_transcript) ---
# Credentials come from backend/.env (GOOGLE_OAUTH_CLIENT_ID / _SECRET /
# _REFRESH_TOKEN) - Eura's EXISTING production Drive token, shared with the
# Visual-QA pipeline. There is no local token file and no OAuth flow to run;
# never mint a new one, it would revoke the live prod credential.
# Optional: the eura-harness folder is created through the Drive API on first
# upload and its id cached at ~/.eura-harness-folder-id. Pin one only if needed.
# EURA_HARNESS_DRIVE_FOLDER_ID=<id printed by the first run>

# --- AWS (boto3) ---
# Either put keys here or use a named profile via ~/.aws/credentials.
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
AWS_DEFAULT_REGION=us-east-1

# --- ssh binary (Windows: pin this) ---
# Which ssh the harness shells out to. Unset = whatever PATH resolves, and that
# is NOT the same program in every context on Windows:
#   * a Git Bash terminal puts MSYS ssh (C:\Program Files\Git\usr\bin) first
#   * the persisted PATH that Claude Desktop inherits from Explorer has only
#     C:\WINDOWS\System32\OpenSSH  (Git only puts its `cmd` dir there, no ssh)
# So a fix verified in a terminal can still fail under Claude Desktop, and
# "I tested ssh manually and it works" proves nothing about the MCP. Pin it so
# both run the same binary.
EURA_SSH_BINARY=C:/WINDOWS/System32/OpenSSH/ssh.exe
```

## Debugging an ssh failure

`ec2_status()` reports which readiness gate is holding via `ready_blocked_on`
(`instance_state` | `status_checks` | `ssh_auth`). When it is `ssh_auth` the
response also carries `ssh_error` (the literal ssh stderr) and
`ssh_diagnostics` — resolved binary, every ssh on PATH, key path/exists/readable,
cwd, user, HOME/USERPROFILE. That is deliberately returned in-band: an MCP
server's stderr is not somewhere the caller can read, and without it a stuck
`ssh_auth` is indistinguishable from a box that is merely still booting.

Then call **`ssh_probe()`**. It runs a raw TCP connect to port 22 followed by
`ssh -vvv`, *from inside the MCP's own process*, and returns a `verdict`:

| verdict | meaning |
|---|---|
| `ok` | ssh works from this process |
| `network_blocked` | a plain TCP socket to `:22` failed — firewall / AV / proxy / VPN against the launching process. ssh is a bystander |
| `ssh_hang_after_tcp` | TCP connected but ssh never exited — read `trace_tail` for the last phase reached |
| `ssh_failed` | ssh exited non-zero of its own accord — its reason is in `trace_tail` |
| `ssh_binary_missing` | `ssh_binary` does not exist |

This exists because a developer's shell and this process are **not** the same
environment — different PATH, different inherited variables, different launcher.
A probe run from a terminal cannot explain why the MCP fails; only a probe from
inside the MCP can. Four debugging rounds were lost to that distinction.

`exit 255: Connection timed out` shortly after a start is the EC2 status-check
window, not a broken key — see `is_ready()`. `start_ec2()` already waits it out.

Required IAM permissions on that instance: `ec2:DescribeInstances`,
`ec2:StartInstances`, `ec2:StopInstances`.

## Claude Desktop

`~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) or
`%APPDATA%\Claude\claude_desktop_config.json` (Windows):

```json
{
  "mcpServers": {
    "eura-harness": {
      "command": "python",
      "args": ["-m", "harness.remote_mcp.server"],
      "cwd": "/absolute/path/to/eura-repo"
    }
  }
}
```

Use the absolute path to the Python that has the requirements installed if it
isn't your default `python`. Restart Claude Desktop; the tools appear.

## Tools

| Tool | Does |
|---|---|
| `ec2_status()` | state, IP, uptime, vLLM health, whether a run is in flight |
| `start_ec2(wait=True)` | start the box; waits for **SSH** to accept, not just for EC2 to say "running" |
| `stop_ec2(wait=False)` | stop the box; **refuses** while an orchestrator run is in flight |
| `run_scenario(name, keep_up=False)` | auto-start if stopped, `git pull`, launch detached, return a run handle |
| `list_runs(limit=20)` | recent runs from Drive; falls back to the on-box `runs.jsonl` |
| `get_transcript(run_id, filename)` | fetch `transcript.md` (or `raw_turns.json`) from Drive |
| `tail_run_log(log_path, lines)` | tail a live run’s log while it’s still going |
| `ssh_probe(connect_timeout=5)` | TCP + `ssh -vvv` from inside the MCP process; returns a `verdict` naming the failing layer |

`run_scenario` returns immediately — the run is detached with `setsid nohup` and
outlives the SSH session. Poll `ec2_status()`, then `list_runs()` once it lands.

`keep_up=True` touches `/tmp/.harness_keep_up`, which suppresses the idle
watchdog until the next run clears it. Use it for a batch; otherwise the box
stops ~15 minutes after going idle.

## Notes

**`list_runs` and `get_transcript` work while the box is stopped.** That is the
main reason transcripts go to Drive at all — you can read yesterday's run
without paying to boot a GPU instance.

**Ordinary public IPs move.** If `EURA_EC2_HOST` is unset, the host is resolved
from EC2 per call, which is correct across stop/start cycles.
