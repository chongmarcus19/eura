# Eura Profile Injection MCP

A local stdio MCP server that seeds synthetic `test_`-prefixed user profiles into
Eura's real database, drives them through the real `EuraController`, and returns
the coaching response plus diagnostics. Lets you test coaching across identity
(Axis 1) and chaos/resilience (Axis 2) — and their cross-product — from an MCP
client like Claude Desktop.

See `EURA_MCP_IMPLEMENTATION_PLAN.md` (repo root's parent) for the full design,
the verified destination mapping, and scope decisions (Axis 3 / lifecycle is
deferred — `set_profile` stores it as an inert placeholder).

> Package is named `eura_mcp`, **not** `mcp`, to avoid shadowing the installed
> `mcp` library since the backend runs with `backend/` on `sys.path`.

## Tools (V0)

| Tool | Purpose |
|------|---------|
| `set_profile(user_id, taste_identity?, known_facts?, sessions_summary?, lifecycle_state?)` | Seed a synthetic test user; returns the seeded state. `known_facts` is the nested spec shape `{identity, preferences, life_context, rejections}`. |
| `send_message(user_id, text, modality="voice")` | One turn through the real controller. Returns `response`, `latency_ms`, `intent`, `knowledge_count`, and a `state_diff` (FSM + known_facts). |
| `inspect_state(user_id)` | Tier-1 snapshot: taste_identity, known_facts, wardrobe_knowledge, recent_sessions, dislikes, live FSM state, inert lifecycle_state. |
| `reset(user_id)` | Wipe the test user to empty; invalidates cached controllers. |

All tools refuse any `user_id` that doesn't start with `test_`.

## Requirements

Runs inside the backend environment (it imports the real `controller`/`services`):

```bash
cd backend
pip install -r requirements.txt          # backend deps (psycopg2, openai, anthropic, …)
pip install -r requirements-mcp.txt       # the `mcp` library (dev-only)
```

Needs the backend's `.env` (DB connection; `send_message` also needs
`ANTHROPIC_API_KEY` + `OPENAI_API_KEY`). The DB must have migrations applied.

## Run

```bash
cd backend && python -m eura_mcp.server     # stdio MCP server
```

### Claude Desktop config

Add to `claude_desktop_config.json` (adjust the absolute path / Python):

```json
{
  "mcpServers": {
    "eura-profile-injection": {
      "command": "python",
      "args": ["-m", "eura_mcp.server"],
      "cwd": "<path-to-repo>/backend"
    }
  }
}
```

## Self-test (plan §7, Phase 3)

```bash
cd backend && python -m eura_mcp.selftest             # DB-only: reset/set_profile/inspect assertions
cd backend && python -m eura_mcp.selftest --coaching  # + Gap D behavioral gate (full stack)
```

The behavioral gate seeds a rejection ("won't wear streetwear") and sends a
streetwear-tempting message; confirm Eura redirects per the non-negotiable
avoids block. **`set_profile` is not considered done until this passes.**

## Known V0 limitations

- **Text path only.** Drives `process_user_request` directly — no Hume voice
  transport. TTS prosody / turn-taking are out of scope; "<30 words" is a
  word-count proxy.
- **`knowledge_fired`** surfaces a *count*, not the per-entry list.
- **Cross-session episodic recall** not exercised (seeded sessions have NULL
  embeddings).
- **Axis 3 / lifecycle_state** is an inert placeholder — not read by coaching
  until the `users.lifecycle_state` column + prompt wiring land.
