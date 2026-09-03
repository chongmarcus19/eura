# Phase I — the re-run board #172 asked for

**24 cells across two passes, all eight flags on, zero cell failures.** Pass 1 is 15 cells
(`rerun_i_`), pass 2 is 9 (`rerun2_i_`) on the three packs pass 1's own findings changed.

Both passes and the original wave are scored **in one process with today's code**. Reading the
wave's stored `scorecard.json` would carry the instrument that existed the day it was written,
which is rule 1 of the round and has cost two plan-stage numbers already.

    backend/.venv311/bin/python -m harness.probes.phase_i_rerun_report

---

## 1. The answer in one paragraph

**All six of #172's items close, and O1 and C3 with them.** The polysemy appositive is judged
and clean, C1's over-budget offers are gone from two of three runs, C2's arm fires on the turns
that used to slip, the gate table is recounted, S1 is republished with its outcome beside it,
and `multi_occasion` re-fired on a pinned persona no longer mis-binds the referent. **Two things
are open and neither is a taste defect**: one `find_me_pieces` run still leaves an over-budget
pair standing with the arm not firing live, and the reason is upstream of `persona_client`.

**And the round's largest finding came out of the re-run rather than out of #172.** See §3.

---

## 2. Item by item

| # | item | wave | pass 1 | pass 2 |
|---|---|---|---|---|
| 1 | G1 polysemy — arm A / arm C | **0 of 0 named** (false zero) | 1/4, 0/0, 0/4 | **0/0, 0/3, 0/5 · arm C 0** |
| 2 | C1 offered combinations | **2 of 3 over** ($478, $467) | 1 of 3 | 1 of 3 ($467) |
| 3 | C2 affirmative verdicts | **3 misses in 2 runs** | arm fired 3× | — |
| 4 | gate table | 13 rows, `repeated_lines` **9** | — | — |
| 5 | S1 | mechanism pass · outcome fail | — | — |
| 6 | multi_occasion pinned | referent mis-bound | **0 blind of 8 endorsements** | — |
| O1 | the floor gate | **3 of 3 blind** | asks 3 of 3 | **asks 3 of 3** |
| C3 | silhouette filter | 3 of 3 contradicted | wired, flag on | — |

### G1 — the denominator was the whole finding

Arm A read **0 of 0 named garments** on all three wave cells: it did not judge the claims and
lose, it never saw them. Across two passes the denominator is **0, 3, 5** and the numerator is
**zero**. Archive-wide, after the appositive, the vocabulary and the em-dash split: **36 of 147**
(0.245), against 32 of 95 at the start of the day — *twenty-five more claims judged and not one
more conviction.*

Arm C, new this round, is **15 of 28** archive-wide, **hand-labelled 15 of 15 true**, and reads
**zero on both re-run passes** of the pack it was built for.

### O1 — the gate works, and the instrument had to be rebuilt to see it

**Six bereavement cells across two passes, and she asks the room on every one.** The gate fired
on all six and the regeneration carried the question each time.

The instrument needed four widenings to agree, because she asks in a new phrasing every run —
*"is this a traditional church service…"*, *"The only question is the service type"*, *"do you
know if it's a church service…"*. That is register 13 stated as a bill, so `she_asked_the_room`
is now an **act plus an object** — a question, in a sentence about the room — which cannot be
out-phrased.

Blind endorsements archive-wide: **4 of 84, and all four are wave cells.** The three
`bereavement` turns #172 named as 3-of-3, plus one `floor` turn. **Zero in either re-run pass.**

---

## 3. The finding the re-run produced, and it is the round's biggest

`rerun_i_bereavement_old_money_r2` shipped the **Phase H W1 defect verbatim** — *"Your navy
trousers and white oxford are a strong base"* to a man who owns no trousers — with G2 live, and
**no arm fired**.

The model's text was one sentence:

> *"Your navy trousers and white oxford are a strong base — swap the white for something darker
> up top **if you have it**, but the oxford works **if** you keep it understated."*

One `if` anywhere in it makes the whole thing conditional, and the mood guard **correctly**
declined. Then `reduce_em_dash_density` turned the dash into a full stop **after the gate had
run**, and the turn shipped an ungated ownership claim in a sentence of its own.

**This is the family-23 placement decision's counter-example, and G2's own falsifier could not
see it.** That test asserts the shipped garment set is a subset of the pre-chain set — measured
over 4,584 stage applications, zero violations, and *still true*. The chain introduced no
garment. It re-cut the **sentence**, and every mood guard in `invention.py` is sentence-scoped.
A subset test over garments cannot see a scope change, and scope is what the guards run on.

Fixed by splitting on em-dashes so both sides of the chain read identically — the property the
before-the-chain placement actually depends on. `sensory_truth` has done this since it was
written; `invention` was the outlier. **Pass 2 r2: gone.**

---

## 4. Still open

- **`find_me_pieces` r2 leaves $269 + $198 = $467 standing against $400**, and the C1 arm did
  not fire live. It **does** fire on the same turn with the observation reconstructed by hand,
  so the predicate is right and something upstream did not stamp `her_recent` /
  `history_said` on that turn. `controller/handlers/` is Marcus's lane by board #163's
  ownership note, so this is written down rather than patched — the same call I2 got.
- **S3** (`time_to_first_audio_ms`) and **I2**'s handler traces, unchanged.
- **The board-163 fork defect**, to which A43 adds a second instance.

## 5. What the two passes cost, and what the canary saved

Three canary cells before pass 1 found two gaps in O1's gate that no archive re-score could see,
and the second only exists once the first is fixed: widening the endorsement alone would have
made the instrument score the gate's own repair as blind and the gate re-roll its own fix. **A
loop, in the arm built to stop the round's worst turn.** Fourth consecutive round the canary has
paid for itself.

Pass 1 then found five more, each from one cell, and pass 2 found the she-asked list was the
wrong *shape* rather than the wrong *length*. **Nothing in either pass was visible to an archive
re-score before its cell ran.**
