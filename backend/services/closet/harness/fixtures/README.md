# Closet harness fixtures

Recorded, real segment+embed output for the closet photo-sim (D6), captured ONCE through the
live `GPT-4V → segmentor` router (worn→FASHN, handheld/laid_flat→FASHN/rembg, jewelry→CLIPSeg)
and replayed offline. Produced by `frozen.record_fixtures(...)` + `save_fixture(...)`; loaded
by `frozen.load_fixture(...)` + `FrozenSegmenter`.

**Empty until the Modal one-frame spike lands** (Marcus/founder-lane). The synthetic scenarios
in `specs.py` cover band mechanics / mapping / confidence / failure-counting offline now; real
fixtures are what make the dedup band VALUES (0.94 / 0.85) and the colorway over-merge axis
honest — until then those axes are marked `provisional`. Fixtures are extract-output
granularity (per-photo `{category, embedding, semantics, is_jewelry, bbox}`) — **no raw numpy
masks/cutouts** — so the cutout/whiten step is covered by unit tests, not by replay.

To grade dedup on a real fixture, hand-annotate each item's `semantics.item_key` (identity)
so `dedup_true_dups` / `colorway_over_merge` have ground truth; unlabeled items are skipped by
those axes.
