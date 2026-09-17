# Prompt tail stabilisation — the measurement kit

Everything that produced `docs/plans/EURA_PROMPT_TAIL_STABILISATION_PLAN.md` §7. Kept because
the expensive part of that round was not the code, it was learning what these instruments do
when nothing has changed.

**Read the plan's §7.6 first.** HEAD run against HEAD moves 8 of 28 pack gate verdicts, ±14
ungrounded phrases and ±15 garments named. Any before/after read at n=1 will manufacture
findings; this round produced three and replication retired all of them.

| script | what it answers |
|---|---|
| `gate_6_1_and_6_4b.py` | Register §6.1 + §6.4(b). Free, no API, no DB. Run this first — if the render test fails you have found the problem before spending anything. |
| `order_diff.py` | Which sections moved and by how much, offline. Catches "a rule stopped firing" outright. |
| `sweep.py` | Runs the 31 scripted packs for one arm. `--arm reorder*` sets `EURA_TAIL_IN_SYSTEM=1`; `--arm terra*` routes persona_response to terra via `shim/`. |
| `register_62.py` | Register §6.2 — per-rule binary mapped to a register ID. The reason a failure names a commit instead of a vibe. |
| `cell_verdict.py` | Pools 2 replicates a side and reads every delta against that checkpoint's own rerun noise. |
| `tokens.py` | Real $/turn from the sweeps' own `usage` records. No new run needed. |
| `terra_cache.py` | The decisive cache probe on the live model: old shape vs new shape, cached share on turns 2+. |

## Traps this kit exists because of

- **The shim fails silently.** `sitecustomize` runs before `services.llm` is importable, so an
  eager import raises and an `except` swallows it — producing a full terra arm that actually
  ran on Sonnet, with `rc=0` on all 31 packs and normal-looking scorecards. It now adds its own
  path and re-raises. **Always check `usage.provider` on the first completed run.**
- **stdout is the MCP JSONRPC channel.** Anything the shim prints there is parsed as a protocol
  frame. Write to stderr.
- **Concurrency causes timeouts that look like model defects.** `jobs=3` plus a provider
  rate-limit window contaminated 9 packs with `"that's taking longer than expected"`. Every
  aggregator here drops a pack with any `infra_fallback_rate.turns`; do not remove that.
- **Drive upload is on by default.** The sweeps set bogus `GOOGLE_OAUTH_*` so `publish.py` skips
  cleanly rather than filling the shared Drive with local regression runs.

## Environment
Local Postgres `eura_test`, migrations applied through 075. `DATABASE_URL` must be set
explicitly — `backend/.env` points at PROD.
