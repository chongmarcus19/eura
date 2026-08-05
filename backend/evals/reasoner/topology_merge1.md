# Merge 1 — OBSERVATION + THE ROOM as one call (board #568, ruled #571)

Raw rows: `topology_baseline.json` (whole pipeline), `thread_b_bakeoff.json` (Thread B, three arms).
Scripts: `scripts/topology_baseline.py`, `scripts/thread_b_bakeoff.py`.

## Step 0 — the pre-merge baseline (n=9, 3 photos x 3 cold runs)

| stage | median | min | max |
|---|---|---|---|
| PREWARM WALL | 12.3s | 8.7s | 21.5s |
| THE READ (the pole) | 8.4s | 5.5s | 14.1s |
| THREAD B (OBSERVATION+ROOM) | 5.7s | 3.9s | 11.7s |
| — OBSERVATION (gpt-4o) | 3.9s | 2.3s | 9.2s |
| — THE ROOM (Sonnet) | 1.8s | 1.7s | 2.9s |
| THE TASTE | 3.2s | 2.2s | 6.7s |

The number worth noticing before anything was built: **the prewarm median was already under the
16s target #568 set.** The p95 (21.5s) is the real problem, and it is THE READ's tail, not a
round-trip count. Merge 1 was never going to move the median much — Thread B hides inside THE
READ's shadow — and it did not. What it moves is Thread B's TAIL, which is what makes it stop
becoming the pole.

## The three-arm bake-off (n=9 per arm, interleaved in one sitting)

The first live merged run came back at 11.9s against a 5.7s baseline taken twenty minutes earlier —
but THE READ, which merge 1 does not touch, had drifted 8.4s → 12.1s over the same gap. A
before/after taken at different times could not tell a regression from a slow API, so all three
arms were run interleaved on the same photos.

| arm | median | min | max | occasion_fit | context_used non-empty |
|---|---|---|---|---|---|
| serial_pre (gpt-4o → Sonnet) | 8.0s | 5.1s | 12.0s | on 9/9 | 6/9 |
| merged on Sonnet (as ruled at #571) | 11.9s | 7.6s | **23.3s** | on 9/9 | 7/9 |
| **merged on gpt-4o (shipped)** | **4.1s** | 2.5s | 5.4s | on 9/9 | 4/9 |

**Merged-on-Sonnet is slower than not merging at all.** On kango_fit it ran 22–23s against THE
READ's 14s, i.e. it made Thread B the pole — a pipeline regression wearing the clothes of a
consolidation. Sonnet is simply slow at the vision half; the round trip merge 1 saves (~1.8s of
THE ROOM) is nowhere near the cost of moving the observation job onto it.

On gpt-4o the OBSERVATION half stays on exactly the model it already ran on, and only THE ROOM's
judgement moves. #548 kept THE ROOM on Sonnet because swapping it saved zero wall clock — a reason
not to look, not a finding about quality — so there was no quality result to overturn.

`occasion_fit` was identical across all three arms on all nine runs. This is a latency finding, not
a judgement one.

## The known cost, not papered over

gpt-4o fills `context_used` on 4/9 runs against Sonnet's 7/9, and where Sonnet summarises the
setting ("Gallery opening at 7pm with friends — an evening cultural event") gpt-4o tends to quote
his line back verbatim ("meeting a couple of friends there around 7").

That matters more than it looks: #566 established that `said` REINFORCES THE ROOM's read rather
than flipping `occasion_fit`, so **`context_used` is the field the ROOM matrix grades the `said`
tests on**. A weaker `context_used` is a weaker instrument on exactly the axis being calibrated
next. It is the one thing to watch in the gate, and `OBSERVATION_ROOM_MODEL` is a one-line flip
back to Sonnet if CD wants the richer field at 3x the latency.

## After the merge (n=6, shipped configuration)

| stage | median | min | max |
|---|---|---|---|
| PREWARM WALL | 13.8s | 9.2s | 22.7s |
| THE READ (the pole) | 8.7s | 5.9s | 16.5s |
| THREAD B (merged) | **4.1s** | 2.6s | **4.8s** |
| THE TASTE | 3.8s | 2.5s | 5.5s |

Thread B's max fell from 11.7s to 4.8s. THE READ was the pole in every one of the six runs, which
is the property that makes the next latency move (THE READ's tail) the only one that matters.
