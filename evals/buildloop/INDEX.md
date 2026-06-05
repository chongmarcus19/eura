# Eura Build-Loop Evals

Graded runs of Eura's stylist **build-loop**, via the `eura-buildloop` skill — seed a COLD/WARM
test persona through the `eura-profile-injection` MCP, role-play a graded conversation, and judge
whether Eura *coaches* (propose → gap → substitute → commit) versus stalls/lists/goes generic.

- **Skill:** `backend/eura_mcp/skill/SKILL.md` (+ `references/personas.md` — the persona library)
- **Harness code:** `backend/eura_mcp/`  ·  **Coaching model:** Claude Haiku 4.5
- **Personas:** seed from the skill's `references/personas.md`; project-local / experimental ones go in [`personas.md`](personas.md).
- **Each round:** a dated readout (`Round-<NN>_<YYYY-MM-DD>.md`) following the skill's report template — diagnostics verbatim, the stylist-quality verdict human. **Git is the log**; diff two rounds to see which criteria moved.

> Current Eura has **no build-loop prompt mechanic yet** (Workstream B / Marcus). Early rounds are
> the **baseline** to measure his changes against. Grade the **range** of personas, not one user.

## Rounds
| Round | Date | Personas | pass·partial·gap | Headline | File |
|---|---|---|---|---|---|
| 00 | 2026-06-05 | rugged-casual (Marcus) | — _(baseline / harness validation)_ | core propose→gap→substitute→verdict works; `camera_invite` gap; selector noise; taste-ledger inconclusive | [Round-00](Round-00_2026-06-05.md) |
