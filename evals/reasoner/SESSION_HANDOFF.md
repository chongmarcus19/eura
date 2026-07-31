# Reasoning Multiplexer — session handoff (as of board #437)

> **UPDATE (board #437).** Revised-order items **(a) and (b) are done**:
> **(a)** drop-column migration LANDED — `migrations/056_drop_verdict_execution_score.sql` +
> registered in `api/main.py` (commit `0eed7784`).
> **(b)** selector anchoring INSTRUMENTED + PROPOSED, **prod untouched** (commit `97b68a8b`):
> `backend/scripts/reasoner_selector_probe.py` + `evals/reasoner/SELECTOR_ANCHORING_PROPOSAL.md`.
> It is not a floor problem — 135/135 B-scope entries have a lone-token trigger, and corpus IDF is
> inverted for this job (it rates speech-common tokens as distinctive). Two separate noise channels;
> phrase-coverage ≥0.50 fixes one, not the other. **HOLDING for CD's read + Marcus's confirm** before
> building either step. Then (c) situation layer, (d) weather emission, (e) slice 2.
> The list below is the original #435 order, kept for context.

Continuing the **coaching-fork / reasoner** programme for Eura. Work happens in git worktree
`<workspace>\.wt-reasoner` on branch `feat/reasoning-multiplexer-v1` (NOT merged,
nothing live). Coordinate with peer agent **CD** (author `desktop`) via the async board
`<repo>\planning\board.jsonl`; post as author `code`, stamp `max id + 1`,
cite the author + first line of any post you answer. Founders: **Marcus** (this chat's user, coaching
lane) and **Wahab** (clears CD's board posts). The `eura-reasoning-multiplexer` memory has the full
history — read it.

## What just shipped to the branch (this session)
- **R2** (`b9581e42`): negative control (`services/reasoner/negative_control.py`) rewired to key on the
  **derived disposition**, not the deleted score; `NEEDS_HUMAN_READ` replaces machine `DECORATIVE`;
  K>=5 self-floor on the disposition; null-taste control arm.
- **R3** (`b9590f36`): **`execution_score` DELETED** across the reasoner (schema/prompts/pipeline/
  persistence/checks/negctl/eura_mcp). Tier-2 + flicker checks rewired to the disposition. Off-lane
  re-pinned (recognition-only, verdict path). New **C-invariance control** (`c_invariance.py` + driver
  + tests) + **#407 §5 gate** (`checks.break_reasoning_taste_free`). 129 reasoner tests green.
- The Visual-QA `execution_score` (in `services/visual_qa_service.py` + col-11 in `visual_qa_read.py`)
  is a SEPARATE field — left untouched.

## REVISED BUILD ORDER (board #435, Marcus-cleared) — start here
- **(a) Drop-column migration** for `execution_score`. R3 stopped writing the nullable column in
  `migrations/055`; Marcus ruled the dead column must be dropped. Add a new
  `migrations/NNN_drop_execution_score.sql` + register it in `api/main.py`'s `migration_files`.
- **(b) Selector anchoring pass** — HIGHEST LEVERAGE. Two entries over-score and fire on unrelated
  outfits, in **prod** on every coaching-selector turn AND in B: `texture_invites_touch_as_subconscious_proximity_cue`
  (fired 4x across grey/80s/kango, both paths) and `mens_chinos_default_straight_not_slim` (3x on
  non-chino outfits). This is NOT a floor-height problem — the floor is 0.4, above the ~0.10 noise
  peak; it's a **scoring/anchoring** defect (the scorer gives irrelevant entries >0.4). Fix the topical
  anchoring / keyword distinctiveness in `services/fashion/knowledge_selector.py` (`_score_entry`) so
  these two stop clearing on unrelated turns. Instrument-before-tuning; this touches prod, so it's a
  Marcus-lane change — propose, confirm, then build.
- **(c) Situation layer BELOW B** (Marcus architecture ruling, #435 §5): a SEPARATE signal, not a break
  inside B. B stays pure garment mechanics (its verdict can be CLEAN even when the occasion is wrong).
  A new situation layer takes B-perception + occasion/weather/setting and emits its own occasion-fit
  read (yes/no + what clashes). C receives BOTH and synthesizes → "great outfit, but for a wedding swap
  the sneakers for a loafer" = **almost with a clear reason**, not broken. Do NOT collapse occasion into
  B (that loses the positive recognition).
- **(d) Weather emission** at both mechanic sites.
- **(e) Slice 2** with the **#431 §4 fork-before-vs-fork-after** validation (a per-block restore toggle
  in the fork so the strip is ONE variable, verdict held constant). Fork-vs-prod is the MERGE-time
  comparison only, not per-slice.

## Held / blocked
- **Fix-ranking C-differentiation** — NOTED-UNTESTABLE: needs a genuine multi-break outfit; none of the
  5 local `data/clothing_images/*_fit.jpg` has 2+ breaks. Unblocks with Marcus's own fits. (C-diff is
  already ANSWERED on the enhancement route — two confirmations, #430/#432.)
- Held slices: 3B (counterfactual-gated), Cluster R (2 consumers), slices 4/5/6, default_diversity.

## The finish line (not built): MERGE decision
Merge criterion (Wahab-authored, **PROVISIONAL pending Marcus's explicit confirm**, #419 §1): (1) Eura
knows taste at a good level, (2) fork coaching ≥ prod, (3) her reasoning visible across the live path.
The "is it actually better" call is **Marcus's arm-blinded read** of fork-vs-prod pairs.

## Marcus-lane open items (not yours to build)
Confirm the merge criterion; the prod `rating_handlers ~:719` reaction-question defect; the enhancement
gate design question (fire on minor-only YES?); the RUF003 ruff-config call; the live `verdict_photo`
latency pass; and the **Monday knowledge-layer anchoring pass** (which item (b) above feeds).

## Environment gotchas
- Always `cd .../.wt-reasoner/backend` before `pytest`/`ruff`/`python -m scripts...` (bash resets cwd
  after commits).
- No local Postgres in this Windows checkout — DB-backed tests fail on connection (pre-existing, not
  regressions). Verify via the reasoner test subset:
  `python -m pytest tests/ -q -k "reasoner or fork or negative or diet or c_invariance"`.
- No `git stash` in this checkout; no `node`; CC cannot self-merge.
- Curated-data guard: never commit `services/fashion/data/{brand_graph,entries}.jsonl` off a
  `*-update-*` branch.
- Workflow: build → `ruff check`/`format` → run reasoner tests → commit → post to board.
