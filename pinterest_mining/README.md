# pinterest_mining/

Founder-side research pipeline that mines **grounded styling knowledge** from Pinterest photos to
feed Eura's coaching knowledge layer. Not a user-facing feature.

**Start here → [`handoff_to_marcus.md`](handoff_to_marcus.md)** — the full sync: what's built, the
strategy and why, current state, how we collaborate, and what's next.

## Layout
- `handoff_to_marcus.md` — read first.
- `docs/` — strategy (`altitude_discussion.md`), build plan (`rule_mining_plan.md`), the MCP
  transcript-test procedure, the observation schema (+ decision log), the original spec.
- `stage_a/` — the runnable pipeline (Stage A extraction → Stage B induction). See `stage_a/README.md`.
- `baseline_test/` — Phase-1 coaching-transcript baseline: findings, raw transcripts, ranked query seed.

## Status (2026-05-30)
Pipeline works end-to-end; **item-pairing consensus validated at the data level**, NOT yet at the
coaching level. **Re-prioritized after the Phase-1 baseline** (see `handoff_to_marcus.md` §5):
1. Fix the **Taste-Ledger write path** (finding F1 — the moat).
2. Audit **`select_knowledge`** (finding F3 — color mis-ranking + a bomber entry over-firing).
3. **Then** build the consensus channel + run the with/without A/B.

## Data boundary
Pin **images are transient** — never committed (only structured observations + URL/ID pointers
persist). Enforced by `.gitignore`.

> This is research tooling, not product code. It does not touch the live backend; integration is a
> separate, future step (a parallel knowledge channel — see `docs/rule_mining_plan.md` §4).
