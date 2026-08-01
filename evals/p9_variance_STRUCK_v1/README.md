# STRUCK — do not cite these numbers

The first P9 comparator run (2026-07-31) measured the wrong experiment. Kept as the record of
what was run, quarantined out of `evals/p9_variance/` so `mart_variance_probe report` cannot
glob them back into a live reading.

Three faults (board #9, confirmed against CD's catch at board #8):

1. The arm applied `"less streetwear, more old-money"` — `DEFAULT_SCRIPT[0]`, the generic pivot
   script's *week-1* string — and called it Dev's wk4 typed feedback. Dev wk4 was
   `"more Japanese streetwear influence, less athletic brands"`.
2. That string on a streetwear persona is a *contradicting* pivot (the Marcus pattern, which
   failed), not the *reinforcing* signal that made Dev wk4 the known-good comparator.
3. The wk3 seed was also built with `DEFAULT_SCRIPT`, so it already carried that pivot. The `hi`
   arm re-applied the same string. The contrast measured "pivot weight 1 → 2", not signal vs no
   signal — which alone explains `graph_brand_share delta = +0.0000`.

Only the two comparator arms are here. **The variance arm is NOT struck and stays in
`evals/p9_variance/`** — it never depended on the comparator: Richard, byte-identical state, 5
pure drops, `graph_brand_share` SD 0.161 vs `feed_coherence` SD 0.021. The corrected run reuses
those 5 reps rather than re-buying them, which is why A2.7 is 10 live runs and not 15.

The dirty comparator SEEDS were deleted rather than kept: `run_reps` now refuses them outright,
so they are unusable, and keeping a seed that cannot be run is just a trap.

Corrected run: `evals/p9_variance/`. See `docs/plans/EURA_MART_R3_VALIDATION_PROTOCOL.md`.
