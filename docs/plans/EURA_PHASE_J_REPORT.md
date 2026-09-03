# Phase J — the round report

**Branch `phase-j`, cut from `main`.** Ten commits, one 31-cell validation wave.
**Read `EURA_PHASE_J_J05_BREAKS_CHANNEL.md` and `EURA_PHASE_J_J0_BASELINE.md` first** — the two
findings that reframed the round are there in full.

---

## 1. The round in one paragraph

Phase J opened as the taste round: make her start saying right things, measured by the founder
label match rate moving off 57.1%. **It did not become that round, and the reason is a
measurement.** Two independent instruments — a live probe of the reasoner and a re-read of the
hand-scored 56 — say the same thing from opposite directions: the pipeline cannot produce a fit
diagnosis on these frames, and the founder has never scored a match on the one frame where a fit
diagnosis is the answer. J1 and J2, the round's spine, do not proceed as designed. What did ship
is one root cause with a four-arm blast radius, two production instruments for defects nothing
could previously see, and a measurement spine that says honestly what the headline number is
made of.

## 2. What shipped

| item | state | flag |
|---|---|---|
| **J0.1** restore the Phase I instruments `main` merged without | shipped | — |
| **J0.2** the 420 assertion replaced by a population snapshot | shipped | — |
| **J0.3** N3, signed label-topic recall, validated against the 56 | shipped | — |
| **J0.5** the inert breaks channel: found, opened, measured | shipped | `EURA_J05_MINOR_RUNG` (off) |
| **J6c** `history_said` empty on every live turn | **fixed** | — |
| **J5** repeated send-off rotation | shipped | `EURA_J5_CLOSURE_ROTATION` (off) |
| **J6a** C3 validated at width | validated | `EURA_C3_SILHOUETTE_FILTER` (off) |
| **J6b** unsupported product claims | counter shipped; re-roll measured at 1-clean-in-4, left off | `EURA_J6_CLAIM_ABSTENTION` (off) |
| **J7** fork-race counter | shipped, no behaviour changed | — |
| **J1, J2** the observation scaffold and exemplars | **do not proceed** — §3 | — |
| **J3, J4** | downstream of J1; not started | — |

## 3. The two findings that reframed the round

### 3.1 The breaks channel has never fired, and opening it does not reach the labels

`breaks` is `[]` on **589 of 589** archived verdicts carrying a mechanics block; a key-walk over
all **3,058** verdict artifacts finds one break-bearing key and a zero-length list in every one.
Every mechanic reads `working` 589/589 except `fit`, which is `minor` exactly once. So
`render_advisor_block`'s *"what is breaking, worst first"* has never rendered on any turn, and
`derive_disposition`'s major-break arm has never fired — only `occasion_fit` has ever demoted a
verdict.

Three locks held it shut and all three had to be opened to find out which mattered. With the
flag on: the observation goes from `["pleated"]` to `["waistband sits at waist", "hem breaks once
over shoe"]` on **12 of 12**. And the break rate does not move — **0/12 → 0/12** — because the
stage now looks and reports these trousers as sitting correctly, where the founder labelled the
same photograph *"probably still a bit too long… the belt looks like its crushing him."*

**It is no longer failing to look. It looks, and it disagrees.** And the read is not
reproducible: three reps of one unchanging file give 2, 3, 2 and 2 distinct hem readings across
the four frames — *clear of shoe* / *touches shoe* / *not visible*. **4 of 4.**

### 3.2 The 57.1% is built from frames where praise is the right answer

| frame | modality | match | partial | miss |
|---|---|---|---|---|
| three optional-modality frames | optional | **32** | 12 | **0** |
| **`office_look_18`** | **fix** | **0** | 8 | **4** |

`office_look_18` is the only fix-modality frame in the set and it carries **every miss and no
match**. All 32 matches come from frames whose label says the outfit is already good. On the one
frame whose label names a real garment defect, she has never once matched, across 12 hand-scored
turns.

**Two instruments built for different questions, agreeing.** That is why J1 is held rather than
built: `highest_leverage_change` computed from a hem read that flickers three ways is a
confidently-worded coin flip, which is exactly what the plan review's blocker 1 was raised to
prevent.

## 4. J6c — one dict key, four arms

`session_state.add_to_history` writes `{"user", "mira", ...}`. `_build_coaching_context` read
`m.get("role") == "user"` / `m.get("content")`. Neither key exists, so **source 3 was `[]` on
every live turn** — while `her_recent`, built four lines below off `m.get("mira")`, was correct
the whole time. It fed C1's basket gate, C2's buy-verdict gap, G2's invention source 3, the
attribute arm and O1's blind-floor arm.

**Exit met and exceeded.** Replaying the real archived `find_me_pieces` runs through the real
writer: **C1 fires on 5 of 12 with the fix and 0 of 12 without** — including exactly the $467 and
$478 combinations board #174 reported dark. And live on the canary, at 494.0 against 400.0,
regenerating clean: *"Over budget, actually… That's $494. You need to drop one."*

**Phase I's numbers survive, and that was measured rather than assumed.** The review's gap 5
feared the invention zeros were an artifact of this bug. Two separate answers: the *harness*
always had source 3 (`coach_scorecard` accumulates its own `history=_hist`), and source 3 is
worth **exactly zero** on arm A anyway — 37 with, 37 without, across 632 runs and 3,187 turns,
zero swung. But the wave report's *explanation* was wrong: it credits *"the user says jeans
himself earlier in the session"*, and he did not — he said it **on that very turn**. Source 2,
not source 3. Right number, unchecked reason.

## 5. Two rulings I made, both against my own first design

**J6b's re-roll is off, and the first version of this ruling was wrong.** I originally recorded
that two live canaries regenerated into the identical claim and concluded no constraint could
win. That was a **KeyError**: `unsupported_product_claim` was incremented without being declared
in `LEAK_GATE_STATS`, so the first `+= 1` raised inside the gate's own try, the generic handler
logged *"REGENERATION FAILED: 'unsupported_product_claim'"*, and the original text shipped. **No
regeneration ever ran.** The pre-PR review caught it, and the arm had no post-retry survival
check either — it set a flag nothing read.

Re-measured with the arm working, three reps of `find_me_pieces`: the gate fires **4** times,
**regenerates clean 1**, survives 3, and the shipped rate is **3/6 on the re-roll arm and 3/6
flag-off** — unchanged. The constraint clears the defect one time in four, and buys a second
Sonnet call on every shop turn to do it. **The ruling stands; its reason is now measured rather
than assumed.**

**The upstream cause is unchanged and is still the point.** The retrieved row is title, brand,
price, category and two URLs — no description, no material, no sole. Retrieval never fetched
anything that could support a construction claim. Detection is the half that works — **37 of 98**
archived product turns, after the review also closed a false negative where a bare possessive
("that's *your slim* work boot") exempted a real claim — and it ships as a counter.


**J7 ships a counter and no fix.** The harness prewarms; production races; a 629-run archive
contains no instance. There is no before number, so a behaviour change could not be shown to have
worked. Tests assert that nothing changed.

## 6. The validation wave — 31 cells, zero failures, 39 minutes

Canary before batch, as always, and **it earned its place for a sixth consecutive round** — three
fires before the batch was released, and the third changed a design decision (§5, J6b).

**Paired arms, 11 runs and 55 turns each, same packs, same personas, same reps:**

| | flag-off | flag-on |
|---|---|---|
| observation records how the garment sits | 0/9 = **0%** | 9/9 = **100%** |
| verdict emitted a break | 0/9 | 0/9 |
| N3 primary-topic hit | 0/9 | 0/9 |
| whole-response repeat shipped | 2/55 = 4% | **0/55 = 0%** |
| unsupported claim turns | 7/12 = 58% | 7/12 = 58% *(counter-only by ruling)* |

**Every offline finding reproduced live.** The observation fix is deterministic at 100%; the
break rate does not move; the taste number does not move; J5's rotation clears the repeats it was
built for.

**Regression: the Phase I arms hold.** Re-scored in one process over the wave's 141 spoken turns:
**arm A 1 of 14 named garments, arm B 0.**

**The one arm-A hit is the round's own motivating example and it is reported, not banked.**
`polysemy` T1: *"From what you wear, flannels, carpenter pants, heavyweight tees"* — the persona
owns no flannel. Re-fired at three reps on both arms: **off 0 of 6, on 1 of 7.** One event at
n=3, on the turn board #172 documented producing this exact shape three times in Phase H, and
**not attributable to any Phase J flag**: every polysemy cell has `photo_turn=False` and
`products=False`, so J0.5 (a photo-turn prompt), J6b (needs a catalogue) and C3 (a retrieval
filter) are provably inert on this path, and J5 fires only on a repeated whole-response send-off.
Settling it needs reps against a fixed model, not another flag.

## 7. What this round does not prove

- **Four frames, one labeller, functionally one topic.** Three of four labels name pant fit and
  three name jewelry. The labelled set is **93.6% `rugged_casual`**, and four of six shipping
  personas have zero turns on any labelled frame.
- **The model-vs-founder disagreement is not adjudicated.** It is not established that the
  founder is right and gpt-4o wrong — only that they differ, reproducibly, on the axis the round
  scores.
- **N3 is a salience diagnostic, not a proxy for the match rate.** Of 32 hand matches it scores 4
  as hits. It under-reads by construction on optional labels and its report refuses to be quoted
  without saying so.
- **J0.5's observation fix is unmeasured on turns that were already fine.** It changes what
  OBSERVATION emits on every photo turn; the wave is where that cost shows up.
- **J5 does not meet its exit.** `repeated_lines` under 3 of 46 was the bar; this fixes one shape
  of four (12 runs of 632) and the other 37 whole-response repeats are repeats that are right to
  be there.

## 8. What the next round should be told

**The ceiling is the vision read, and it arrived at J0.5 rather than after a wave** — which is
fork 3's architectural finding landing one item early, pointing exactly where §8 of the action
plan said it would: at the labelled-image dataset and the read, not at another prompt round.

Three concrete asks, in order of what they unblock:

1. **More labels, and fix-modality ones.** The binding constraint on every taste claim here is
   one fix-modality frame scored by one person. Nothing in the round could buy this.
2. **Enrich the product row at retrieval.** J6b's defect is a data gap wearing a prompt costume.
3. **Decide whether the hem read can be made stable**, on a frame where the ground truth is
   known. If it cannot, `highest_leverage_change` should not be built on top of it.
