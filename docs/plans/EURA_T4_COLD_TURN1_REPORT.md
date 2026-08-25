# T4 — Cold Turn 1: measurement and options

**Item:** T4, 2026-08-24 Truth & Judgment round. **Report-only** — the board asked for
options with estimated savings *before* any implementation, and nothing here is
implemented.

**Measured:** 2026-08-24, live local run, real MCP subprocess, real Anthropic + OpenAI
calls, `smoke_jordan × knowledge × --cold`, artifacts at
`/tmp/t4live/20260824T205708Z_coach_smoke_jordan_cold`.

---

## 1. Why this measurement is shaped the way it is

The previous attempt at this number was **retracted**. The claim was that
parallelising memory load with intent classification would save 765ms; it did not,
because `init_fsm` already fires `_ensure_tier1_loaded()` as a background task and
awaits it later. The 765ms existed only inside a **probe that called the two serially
by hand** — an artifact the probe itself created.

The board's instruction was explicit: do not repeat that shape of measurement. So the
timers were added to `_build_coaching_context` **on the real path**
(`LAST_CONTEXT_TIMINGS`, surfaced through `diagnostics.context_timings()` and
`send_message`), and the numbers below come from a live turn rather than a
reconstruction.

---

## 2. What a cold run actually costs

Per-turn wall clock, same session, same persona, cold:

| turn | latency | intent |
|---|---|---|
| **T1** | **9,002 ms** | find_complementary |
| T2 | 7,311 ms | fashion_question |
| T3 | 4,759 ms | fashion_question |
| T4 | 6,004 ms | check_compatibility |
| T5 | 3,981 ms | fashion_question |

**Turn 1 costs ~5.0s more than steady state** (9,002 vs 3,981). Turn 2 is still
elevated (~3.3s over T5), so the cold cost is not fully paid off on the first turn.

Against the **15s per-intent handler timeout**, 9.0s leaves 6.0s of headroom. The
2026-08-24 batch measured ~11s and lost turn 1 in roughly **1 in 4** cold runs. Both
are consistent: the cold turn sits close enough to its own timeout that ordinary
variance — a slow model draw, a cold DB connection — fails it outright.

**That is the actual severity, and it is worse than "slow".** A slow first turn is a
bad experience. A *failed* first turn ships a canned handler string, and for a
voice-first product that is the opening line. It also corrupts everything downstream:
run `b8609282`'s 50% direct-answer rate and 0/7 `asked_gap` are artifacts of the lost
turn, not behaviour.

---

## 3. Options, with what is and is not known

Ordered by expected value. **The spec's ordering is inverted from this** — it put
pre-warming first, and the I6 finding that the prompt cache write is only ~350ms
(2,416ms cold vs 2,062ms warm coaching call) makes pre-warming the *lowest*-value
option, not the highest.

### Option A — Raise the timeout for the cold opening turn only
**Est. saving: none. Est. failure reduction: most of the ~25%.**
The turn is not too slow to be useful at 9–11s; it is too slow for a limit set for a
different case. A first-turn-only allowance (say 25s) converts a hard failure into a
slow success. Cheapest change available and does not touch the latency itself.
*Risk:* a genuinely hung turn now hangs longer. Mitigated by it applying to turn 1
only.

### Option B — Skip the model call entirely on closures
**Est. saving: one full coaching call (~2–4s) on the turns it applies to.**
`closed_at_turn` already exists. A closing turn does not need a generated response.
Does not help turn 1 — listed because it is nearly free and the spec raised it.

### Option C — Attribute and attack the ~2,700ms inside `_build_coaching_context`
**Est. saving: unknown, and that is the honest answer.**
I6 localised roughly 2,700ms that nothing timed. The instrumentation to attribute it
is now on the real path but **has not yet been read on a cold turn** — the live run
above captured turn-level latency, not the stage breakdown, because the timing
passthrough landed after it. One more cold run produces the split.

**Do not commit to a fix here before that run.** This is precisely where the 765ms
claim went wrong: a plausible mechanism, asserted before the real path was measured.

### Option D — Pre-warm the prompt cache
**Est. saving: ~350ms. Lowest value.**
The cache write is 2,416ms cold vs 2,062ms warm. The spec ranked this first; the
measurement does not support that.

---

## 4. Recommendation

**A now, C next, B whenever, D not at all.**

Option A converts the failure mode that actually damages runs, costs almost nothing,
and is independent of the latency work. Option C is where the remaining time is, but
it needs one more cold run before anyone commits to a mechanism.

---

## 5. Shipped independently of any fix

A run with an infra fallback is now **UNVERIFIED**, never PASS, and is excluded from
behavioural aggregates (X4). Before this, a run where *every* turn was a canned
fallback rendered **PASS** — ten empty gate lists are indistinguishable from ten clean
turns. That is what let `b8609282` be reported PASS while containing three
camera-invite breaches.

The measurement problem is closed even though the latency problem is not.

---

## 6. Limits of this report

- **One run, one persona, one pack.** Latency is variable; these are indicative, not a
  distribution. The ~25% failure rate comes from the 22-run batch, not from here.
- **The stage split inside `_build_coaching_context` is not yet measured.** Option C's
  saving is genuinely unknown and is labelled that way rather than estimated.
- **Local, not EC2.** EC2 runs on different hardware against the same remote DB; the
  dev DB alone is ~325ms RTT and the pool serialises.
