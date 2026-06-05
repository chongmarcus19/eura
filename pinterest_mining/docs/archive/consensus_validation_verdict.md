# Consensus layer — validation verdict (the whole arc, and the build that survives)

**Question:** does feeding Eura mined consensus palettes make coaching better — enough to justify the work?
**Answer (quantified):** **yes, but only on a small set of cells — so build a targeted, gated layer, not
the full v2.2 mine-everything pipeline.**

## The evidence arc
1. **Isolated probe** (`_premise_probe`): Haiku knows most conventions cold → looked redundant.
2. **Knowing ≠ applying** (founder pushback) → load test (`_consensus_premise_ab`): grounding lifted
   coaching 89% (stub palettes) — but stub = oracle.
3. **vs current Eura** (`_consensus_vs_eura_ab`): +consensus beat current Eura 78%, mostly by converting
   *deflection* → *propose-and-invite*. (Caveat: stub palettes; single-turn over-credits the opening.)
4. **Multi-turn dialogue** (`_consensus_dialogue`, `_consensus_mined_dialogue`): with REAL (thin) mined
   palettes, the edge **shrank to noisy/modest** — current Eura coaches common scopes fine in multi-turn,
   and the user often surfaces the detail, prompting Haiku to apply what it knows.
5. **Divergence map** (`divergence_map_001`): Haiku AND GPT-4o already know ~83–97% of conventions cold →
   the mine adds little **content** for common cells.
6. **Quantified blind A/B** (`_consensus_quant_ab`, the decider): fixed user script (doesn't surface the
   detail), user owns BOTH sock types (forced scope-correct CHOICE, opposite per scope), blind Sonnet
   judge vs EXTERNAL conventions, 6 runs/cell.

## The decider result (blind, 6 runs/cell)
| scope type | convention-correct A → B | overall better |
|---|---|---|
| **non-obvious** (streetwear visible sock; old-money sockless) | **0% → 67%** (A missed 12/12) | B 67%, A 17% |
| **moderate** (leather dark base; workwear boot break) | 67% → 58% (B slightly **worse**) | A 58%, B 42% |
| **common** (smart-casual date) | 100% → 100% | A 50%, B 17% |

## What it means
- **Big, robust win on non-obvious, scope-conditional details the user doesn't raise.** Current Eura is
  *reliably wrong* there (0/12); the mined palette fixes it (67%). Real data corrects a real model failure.
- **Neutral on common cells** (models already know them).
- **Can HURT on moderate cells** — a thin/imperfect palette (S4 workwear) pushed B to *no-show socks*, a
  miss, where Eura already knew crew socks. **Injecting an imperfect palette where it isn't needed degrades
  coaching.**

## The build that survives (≈10% of v2.2's scope)
**A small, high-precision, GATED correction layer — not mine-everything/inject-everywhere:**
1. **Find the cells where models are reliably wrong** (divergence-map method: Haiku vs strong-model vs
   convention). There are *few* — that's the point.
2. **Mine/author *good* palettes for just those cells** (founder's multi-source/extendable Kimi mining is
   the right tool *here*, where data beats model opinion).
3. **Inject ONLY on those cells** (gate on scope-match + palette confidence). Never inject on common cells
   (neutral) or with a thin palette (harmful).
4. Reuse the proven serve-side design from v2.2 (scope key, internal-palette-never-recited §9,
   taste-outranks-consensus §9.1) — but **shelve the whole `mine/` everything pipeline** (broad-pool,
   dedup, Wilson, observable_slots, the 4-axis cell explosion). Overkill for a few targeted cells.

## Vindication (both sides were partly right)
- **Mining adds genuine, measurable value** (0→67% on the cells that matter) — the founder's bet holds
  *where data beats model opinion*.
- **Mining everything isn't worth it** (neutral-to-harmful on the bulk; conventions already in models) —
  the skeptical read holds *for the common case*.
The product is the intersection: **a targeted correction layer for the few cells models reliably miss.**

Harnesses (throwaway): `backend/tests/_consensus_*.py`, `_divergence_map.py`. Mined palettes:
`pinterest_mining/stage_a/runs/validation/palettes.json`. MCP A/B rig: `eura_mcp/consensus_injection.py`
+ `set_consensus` tool + `CONSENSUS_AB_HOWTO.md`.

## Two more learnings (2026-06-04) — before a clean restart
1. **Stage A's gate leaks non-outfits → the mined data is polluted.** Old-money run images included a
   pure **"Old Money color-combinations" graphic** (color swatches, no outfit) and a **20-tile flatlay
   collage** of "men's summer outfits" — both got admitted and **parsed as a single on-body outfit**,
   mashing many looks (or a color chart) into one garment list. Any "consensus" built on that is corrupt.
   **Before re-mining: the gate must reliably drop graphics / infographics / flatlay grids / collages.**
2. **We mined the wrong REPRESENTATION.** Per-slot marginal palettes ("footwear: loafers usually") are a
   flat list — exactly what a strong model already knows, so they add little. The valuable thing is
   **compositional "what works"**: styling MOVES (knit draped over shoulders; big belt as the standout
   with a leather jacket; suede-not-leather loafer worn sockless + coordinated belt), hero pieces, and
   item combinations. That signal **is present in the data** (Stage A's `layering`/`proportion` fields,
   and especially those flatlay grids — which are literally curated "what works" guides) — our per-slot
   compile **discarded it**, and our single-outfit parser **mishandles the grids that contain it most.**
   This is the original v0 "driver/conjunction" idea, cut as intractable — and it remains **untested.**
   A clean restart would target moves/combinations, not slot frequencies, and treat curated grids as a
   first-class source rather than something to drop.
