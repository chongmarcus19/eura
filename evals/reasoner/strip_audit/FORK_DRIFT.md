# Coaching-fork drift ledger (board #381 Q4)

The fork clones the STABLE thing (`build_coaching_prompt`) and guards the VOLATILE thing
(`eura_persona.py` tails) in place. Prod `prompts/eura_coaching_system.py` is FROZEN for the fork
window. This ledger + `tests/reasoner/test_fork_plumbing.py` keep the two from silently diverging.

## Fork creation point
- Prod `build_coaching_prompt` cloned at **`eura_coaching_system.py` SHA
  `dee8b5fa939e9bd7eeb91aabe4bbf76d773ab35c`** (2026-07-22).
- Clone lives in `backend/prompts/eura_coaching_fork.py` as `build_coaching_prompt_fork`, a
  function-level BYTE-COPY. Shared helpers and the section data (`_PROMPT_SECTIONS`, `_CORE_SECTIONS`,
  `_CONDITIONAL_SECTIONS`, renderers, rankers) are IMPORTED from prod, not copied — so helper fixes
  auto-track prod and only the function body is a clone obligation.

## Two drift obligations

### 1. Clone drift → MIRROR
A genuine prod hotfix to `build_coaching_prompt` during the window gets applied TWICE (prod + this
clone) and noted in the commit message. The drift test asserts the clone body stays byte-identical to
prod **modulo the registry-declared section strips** (empty at commit 1). A prod edit that is not
mirrored breaks that test.

Procedure when prod's `build_coaching_prompt` legitimately changes:
1. Apply the same change to `build_coaching_prompt_fork`.
2. Update the SHA above to the new prod SHA.
3. Note "applied twice (prod + fork clone)" in the commit message.

### 2. Guard drift → RECONCILE
The fork strips volatile `eura_persona.py` tails IN PLACE via `fork_strips_tail(name, ctx)`, keyed on
`FORK_STRIPPED_TAILS` (the single registry, in `eura_coaching_fork.py`). If a guarded constant is
renamed or split in `eura_persona.py`, the registry name goes stale and the strip quietly un-fires.
The byte-identity test ENUMERATES this registry and asserts each guarded name still resolves to a
real `eura_persona` constant, so a rename breaks a test instead of un-stripping a rule five weeks out.

## Registries (all in `eura_coaching_fork.py`)

### `FORK_STRIPPED_SECTIONS` — whole `_PROMPT_SECTIONS` blocks the fork omits (filtered copy, never mutation)
| section | slice | status |
| ------- | ----- | ------ |
| _(empty)_ | — | slice 1 (`styling_knowledge`) **REVERTED** — see below |

**Slice 1 reverted — board #442 §1 → #444 decision 1 (Option A).** `styling_knowledge` was stripped
whole, but the section is a MIXED bundle: garment mechanics (genuinely duplicated in B) AND founder
coaching rules B cannot supply — confidence-tier hedging, acts-not-explains, elevation-over-
validation, accessories-first ordering, the voice-mode camera offer, the missing-item bridge. Items
1–2 are the "phrasing discipline by confidence tier" the root `CLAUDE.md` marks as protected. Under
board #438 the fork changes ONLY THE BRAIN, so the strip made "the fork keeps Marcus's coaching
rules" FALSE — a correctness bug. Un-stripped in full; the mechanics-only split is backlog **P3.1**.
The MECHANISM stays, so P3.1 is a registry edit rather than a rebuild.

Applied via a `# FORK-STRIP`-marked filtered comprehension in `build_coaching_prompt_fork`
(`sections = [s for s in sections if s not in FORK_STRIPPED_SECTIONS]`). The drift test normalizes
out `# FORK-STRIP` lines and asserts the rest of the fork body is byte-identical to prod.

**Consequence while both section registries are empty:** the fork's SYSTEM prompt is byte-identical
to prod's, and `test_fork_prompt_equals_prod_prompt_while_no_slice_is_active` asserts it. The fork's
only live divergence is the RATING NARRATOR user message (authority swap + level-in-words, board
#438/#444) — the brain, not the coaching rules. That equality test fails the moment a slice lands,
which is intended: a slice must be a deliberate registry edit, never a drift.

### `FORK_POINTER_REWRITES` — cross-refs orphaned by a strip, rewritten in the SAME slice (board #370)
| old phrase | new phrase | orphaned by |
| ---------- | ---------- | ----------- |
| _(empty)_ | — | slice-1 entry retired with the revert |

The single entry (`(see STYLING KNOWLEDGE)` → `(don't slip into teaching it)`, in `reasoning_moments`)
existed ONLY because slice 1 removed the section it points at. With `styling_knowledge` restored the
cross-ref resolves again, so keeping the rewrite would be unmirrored divergence from prod for no
reason. It returns with P3.1 only if the split removes the referenced heading.

Any rewrite that returns must still be **referent-free** (board #392 §2): the fork is assembled the
same way on every fork-active turn, including chat handlers that inject no verdict content, so a
rewrite pointing at "the verdict" would orphan itself again on chat turns and contaminate the read.

### `FORK_STRIPPED_TAILS` — `eura_persona.py` tail constants the fork omits in place
| tail constant | slice | added |
| ------------- | ----- | ----- |
| _(empty)_ | — | slice 2 adds `_LAYERING_ADD`, `_WEATHER_LAYER_16_1_DEEP_COLD/COLD/MILD`, `_OCCUPATION_CALIBRATION` (needs the situational-input widening precondition first — board #388) |

## Promotion (exit) cleanup
The hybrid puts a fork conditional inside prod `eura_persona.py`, so promotion is cleanup debt there
rather than a flag flip + deleted module. Every guard site is commented with a `board #381` reference
so promotion can `grep` them:
- `controller/eura_persona.py` — the `:790` route branch and (from slice 2) each `fork_strips_tail`
  guard.
- `prompts/eura_coaching_fork.py` — the whole module.
- `controller/session_state.py` — `latest_verdict` / `set_verdict` / `get_verdict`.
- `controller/mira_controller.py` — the `"verdict"` key in `_build_coaching_context`.
- `eura_mcp/server.py` — `verdict_photo` seam + `inject_verdict`; `eura_mcp/reasoner_seam.py`.
