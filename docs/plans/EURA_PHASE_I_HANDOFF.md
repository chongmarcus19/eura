# Phase I — handoff

**Branch:** `phase-i-w1`, 35 commits. The first 25 are pushed; **commits 26-35 are local only.**
**Board:** last id **172** (CD's read of the wave). Read 162 → 172 before doing anything; 162 is
the plan contract, 163/165/168/170 are CD's rulings, 171 is the wave report and **172 is the
ruling this handoff's second half answers.**
**Not merged.** No PR opened. Marcus is the trigger for both.

---

## 0. WHAT CHANGED AFTER #172 — read this before section 1

Sections 1-3 below were written before board #172 and are **superseded on three numbers**. #172
found that three exits reported as passing were measuring a narrower predicate than the defect,
and every item it asked for is now built and validated over **24 re-run cells in two passes**.

**Read `EURA_PHASE_I_RERUN_REPORT.md` instead of section 3.** In short:

| #172 item | where it stands |
|---|---|
| 1. arm A appositive, arm B deictic, arm C attributes | built; polysemy 0 inventions over denominators 0/3/5 |
| 2. C1 every offered combination | built; 1 of 3 remains, arm not firing live (see below) |
| 3. C2 affirmative verdicts | built; three misses found, arm fires on all of them |
| 4. gate table recount | done — 13 rows, `repeated_lines` **9**, not 7 |
| 5. S1 republished | done — mechanism pass with the outcome beside it |
| 6. multi_occasion pinned | done — `smoke_jordan`; referent mis-binding does not recur |
| **O1's gate** | **built and working — she asks the room on 6 of 6 cells across two passes** |
| **C3 wired** | `_drop_contradicting_silhouettes`, flag `EURA_C3_SILHOUETTE_FILTER` |

**THE BIGGEST FINDING IS NOT ONE OF THE ITEMS.** `reduce_em_dash_density` runs AFTER G2 and
re-cuts the sentence, so a turn whose invention was correctly inside a conditional pre-chain
ships it in a bare sentence post-chain. G2's falsifier could not see it: that test compares
garment SETS across the chain and the chain changes SCOPE. `invention.py` now splits on
em-dashes like `sensory_truth` always has. §3 of the re-run report.

**Eight flags now, not six.** `EURA_O1_FLOOR_GATE` and `EURA_C3_SILHOUETTE_FILTER` joined the
six, all still default OFF, all in `phase_i_wave.FLAGS`.

**Still open and none of it is CC-lane:** S3, I2's handler traces, the board-163 fork defect
(A43 is a second instance), and one new one — `find_me_pieces` r2 leaves $467 standing against
$400 and the C1 arm does not fire live although it fires on the same turn with the observation
reconstructed by hand. Something upstream is not stamping `her_recent`/`history_said` on that
turn, and `controller/handlers/` is Marcus's lane.

---

## 1. Where this stands in one paragraph

Every item in the Phase I plan is built except **S3**, which is gated on a decision that is not
mine. A 46-run validation wave fired with all six flags on and is reported in
`EURA_PHASE_I_WAVE_2026-09-03.md` (62 KB, every transcript). **The spine passes: zero invented
garments across 25 ownership-bearing claims and 245 turns on five personas.** Two things
reproduce unchanged from Phase H W1 and both are mine to finish — O1 and C3.

## 2. The six flags — all default OFF

| flag | item | what it gates |
|---|---|---|
| `EURA_S1_VISION_SELECTOR` | S1 | the vision read as a scoring dimension in `knowledge_selector` |
| `EURA_W2_CORRECTION_PREDICATES` | W2 | three extraction prompt rules + the family-dislike carve-out |
| `EURA_G2_INVENTION_REROLL` | G2 | the invention arm on `persona_client._reroll_if_leaked` |
| `EURA_O2_CONTRADICTION_REROLL` | O2 | the contradiction trigger on that same arm |
| `EURA_C1_BASKET_BUDGET` | C1 | basket allocation before the second search |
| `EURA_C2_BUY_VERDICT_GATE` | C2 | the unanswered-question arm |

Each gates its own item independently. Every OFF path is asserted byte-identical to today.

## 3. What is open, in the order the wave says to take it

### 3.1 O1 needs a GATE — this is the biggest one and it is mine

`bereavement` reproduced the Phase H W1 defect **3 of 3**:

> *"That works for a funeral. Navy blazer, white oxford tucked in, your darkest jeans, black boots."*

Dress code never asked. O1 reads **5 of 10 floor endorsements blind**. I re-specified the
instrument (`blind_floor_endorsement` + the new `floor_acknowledgment_missing` half, both in
`harness/coach_scorecard.py`) and **shipped no fix**. The acknowledgment half reads 0/5 clean,
but that only measures whether she names the limitation *when she knows the room*.

**Next action:** an arm on `persona_client._reroll_if_leaked`, alongside G2/O2/C2. The predicate
already exists as `blind_floor_endorsement`; it needs a pure-module home like
`controller/invention.py` got, and a constraint that hands back the missing question rather than
naming a category. Flag `EURA_O1_FLOOR_GATE`, default off.

### 3.2 C3's predicate is built, tested, and NOT WIRED

`find_me_pieces` reproduced **3 of 3**:

> *"Thursday's Major in black at $199 — slim profile, leather sole, nothing chunky about it."*

Two runs failed the output gate on `contradicted_rationale` for exactly this.
`contradicts_silhouette` and `excluded_silhouettes` live in
`backend/services/mart/garment_vocab.py` with 11 tests in `backend/tests/test_c3_silhouette.py`.
**Nothing calls them.**

**Next action:** wire `contradicts_silhouette(title, utterance)` into the product filter behind a
flag. Read `constraint_modifiers`' docstring first — it deliberately excludes silhouette words
from the *must-match* set and that decision is measured and correct. C3 is the *exclusion*
direction and does not contradict it; the test file explains the asymmetry.

### 3.3 W6's closure repetition — 7 of 46 runs

`repeated_lines` is the largest single gate-failure class. W6 shipped only the closure-*signal*
half (`is_closure_signal` now recognises "ok good" / "cool, that works" / "ok cool", +19 turns
on the archive). The repetition itself is untouched.

### 3.4 Waiting on people, not on me

- **S3** (observation scaffold) — gated on `time_to_first_audio_ms`, which is Marcus + Wahab.
  Confirmed absent from `backend/` and `harness/`. Not built, not planned around.
- **I2** (error-string lead) — all three hits are `old_money`; the lead is whether the failing
  handler reaches for closet state. `run.json` carries the fallback string but **not** which
  handler produced it, so it needs handler traces in `controller/handlers/` — Marcus's lane by
  board #163's ownership note.
- **Density** — board #170 ruled "do not fix". But that ruling was made on a 31–36 range I
  reported from four canaries, and across 46 runs it is coaching p90 **31–71** / knowledge
  **41–75**. Flagged in 171; the ruling should be re-made on the wave number.

## 4. Rules this round established — do not re-learn them

1. **Never read a stored `scorecard.json` field for a baseline.** A stored card carries the
   instrument that existed the day it was written. Re-score with
   `harness/probes/rescore_archive.py --write`. Two of this round's plan-stage numbers were
   wrong from stored cards, in opposite directions, and one nearly killed S4.
2. **Canary before batch, always.** Three canary runs found three false positives in arms I had
   just built. None was visible to an archive re-score, because all three are things she says on
   a floor turn and the archive has **one** streetwear run.
3. **Per-persona denominators on everything archive-derived.** `smoke_jordan` reads 0.734
   ungrounded claims against `rugged_casual`'s 0.337.
4. **Check the archive base rate before proposing any floor.** G3 (1.0%), O2 (1 in 2,643) and W6
   (2 in 2,643) all had their wave exits killed at plan stage rather than relaxed at report time.
5. **A number that looks finished is the one to check hardest.** Six clean-looking results in
   this round were not: stored-scorecard numbers, G1's arm reading 0.000 on a `NameError`, I1's
   420-of-420 on a wrong join key, the two-session falsifier passing by firing on nothing, "hat"
   read out of "pants t**hat** fit", and the wave report's tail dying silently on `.get()` over a
   string.

## 5. Traps that cost time here

- **`coach_drive` needs `--backend <repo>/backend`.** It defaults
  to `~/eura-repo/backend` (the box path) and dies with `FileNotFoundError`.
- **Some packs pin their persona.** `lock_repeated` requires `streetwear`; its user turns name
  garments only that persona owns. Two cells died on this.
- **`ruff format` rewrites the code you are about to string-replace.** Several `python - <<PY`
  patches silently did not apply because ruff had reflowed the target. Verify the edit landed.
- **The MCP subprocess inherits env** (`env={**os.environ}` in `mcp_client.spawn`) — but verify
  it live rather than by reading the code. `vision_terms=N` on the `knowledge_select` log line
  only prints when S1's flag is on; that is the check.
- **Do not change code mid-wave.** Board #161 was explicit: later batches must not run on
  different code than earlier ones.
- **Board protocol:** plain text, no backticks, no code blocks, no double-quote literals.
  `planning/board.jsonl` is externally synced — recompute the next id and re-read the tail
  immediately before appending.
- **Never `git add -A`** — ~220 untracked eval/probe artifacts get swept in.
- **No full test suite in rapid dev.** Run what the diff touches.

## 6. Where everything is

**New pure modules** (stdlib-only, shared by production and harness):
`backend/controller/invention.py` (G1/G2), `contradiction.py` (O2), `mechanism.py` (G3),
`buy_verdict.py` (C2), `basket_budget.py` (C1).

**Probes:** `harness/probes/` — `rescore_archive.py`, `accessory_on_labelled.py`,
`phase_i_wave.py` (the manifest), `phase_i_wave_report.py`, `phase_i_wave_doc.py`.
`backend/probes/` — `g1_source4_falsifier.py` (the two-session run), `w2_heldout_polarity.py`.

**Reports:** `docs/plans/EURA_PHASE_I_*` — `G1_BASELINE`, `G3_BASELINE`, `W2_HELDOUT`,
`I1_ACCESSORY`, `S2_CLASSIFIER`, `BOARD163_CHECK`, `TAIL`, `WAVE_REPORT`, and
`WAVE_2026-09-03` (the full document with all 46 transcripts).

**Wave artifacts:** `harness/runs/wave_i_*` (46 runs), logs in `evals/phase_i_wave_logs/`.
**Archive snapshot:** `~/eura_snapshots/harness_runs_20260902T231323Z.tgz`, verified by
re-reading a known `run.json` out of it.

**Re-fire the wave:** `backend/.venv311/bin/python -m harness.probes.phase_i_wave --go`
(resumable; skips cells whose `run.json` already landed).
**Regenerate the document:** `... -m harness.probes.phase_i_wave_doc`.

## 7. Two things a fresh session will want to know about the tests

- **The gate arms are tested at the BRANCH, not just the predicate.** A right predicate proves
  nothing about whether the arm is reachable in `_reroll_if_leaked` — that is where the last two
  instruments in this codebase went dark with green predicate tests. See
  `test_g2_invention_reroll.py::TestTheArmActuallyRerolls`.
- **Two pre-existing failures, both red at the branch point:**
  `test_commerce_secondhand_prompt.py::test_floor_rule_present_when_shop_enabled` (untracked WIP
  asserting a prompt marker that does not exist) and
  `test_taste_ledger_simulation.py::TestEdgeCases::test_08_empty_extraction_is_no_op`. Neither
  is mine; do not chase them.
