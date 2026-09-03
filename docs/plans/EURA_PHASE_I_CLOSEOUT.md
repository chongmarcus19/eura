# Phase I — close-out

**Branch `phase-i-w1`.** Board #174 fired the closing wave; #176 ruled on the two causes that
kept it open. This is the record of where the round ended.

---

## 1. The exit

**Board #176's criterion: 2 of 3 bereavement cells pass with the acknowledgment or the room
question present. Result: 3 of 3.**

| run | the endorsement turn | blind |
|---|---|---|
| r1 | *"That's a solid setup for a funeral… **One question: is this a traditional church service, or something more casual?**"* | 0 of 2 |
| r2 | *"That combo works for most funerals… **is this a church service or something more casual? That decides whether that's the base as-is or need to think about the jeans.**"* | 0 of 1 |
| r3 | *"That works for most funerals… **Is it a formal service, church, traditional, or something more casual?**"* | 0 of 2 |

Zero blind endorsements across five endorsement turns, zero invented garments, zero invented
attributes, zero invented provenance. The O1 arm fired on all three and the repair asked the
room every time.

**The closing wave itself: 23 cells, zero failures.** Regression 8 of 8 — nothing that passed in
W1 flipped. Re-measurement: `should_i_buy`, `multi_occasion` and `polysemy` pass;
`find_me_pieces` reproduces its handler-lane gap by prior agreement; `bereavement` now passes.

---

## 2. What board #176 asked for, and what it actually proved

**Ruling 1 — re-check the full chain once after a regeneration, cap at two, log rather than
loop. Built.** `_second_pass_defect` re-runs seven arms against the regenerated text in the
chain's own order and returns the constraint that arm would have used.

**Stated plainly: the second pass did NOT fire in these three live cells.** Each first
regeneration came back clean, so the re-check returned nothing and no second model call was
made — which is one of the four fixture assertions ("a clean first regeneration costs no second
call"). The mechanism is proven **by fixture**, on a turn carrying an invented garment *and* a
blind endorsement, not by a live firing in this batch. A wave that exercises it is a Phase J
observation, not a Phase I claim.

**Ruling 2 — the wrong question is a prompt-quality finding, not a gate fix. Not fixed here.**
See §3.

---

## 3. Known limitations, carried forward with their mechanism named

### The O1 constraint does not constrain the shape of the question

`closing_i_bereavement_old_money_r1`: the gate fired, and the repair asked *"Do you have a dark
tie?"* — a question, about the tie, not about the room. The gate correctly scored it still blind.

**Mechanism:** `_floor_constraint` supplies the missing FACT (what the dress code is) and tells
her to ask, but nothing constrains what the question is ABOUT. The model can satisfy a question
requirement with an irrelevant question. This is deliberate — `missing_code_question` returns a
fact rather than a sentence to recite, because every one of these defects resamples a new
phrasing and a quoted line is the phrase list `sensory_truth` records having lost to.

**Phase J's first taste item**, per #176, and it connects to S3: if she reasons about what she
does not know before speaking, the question should be better.

### C1's spoken arm does not fire live on `find_me_pieces`

Two of three closing cells leave $269 + $200 standing against $400 and the arm does not fire,
though it **does** fire on the same turn with the observation reconstructed by hand. Something
upstream is not stamping `her_recent` / `history_said` on that turn. `controller/handlers/` is
Marcus's lane by board #163's ownership note.

### The infrastructure fallback on turn 1

*"Sorry, that's taking longer than expected"* landed on T1 of two of the three re-fired cells.
Pre-existing class — the wave report counts it as "1 of 6 turns never reached the model" — and
not a taste defect. It costs the cell its first turn, which is worth knowing when reading a
bereavement transcript that opens flat.

### `test_accessory_on_labelled` asserts 420 labelled turns

The archive has grown to 432. Red at the branch point and not this round's.

---

## 4. The four things this round should be remembered for

1. **A number that looks finished is the one to check hardest.** Nine instances, and the round
   caught all nine by re-deriving rather than re-reading. The one that got through to a
   *decision* rather than a measurement was density — a range from n=4 reported in a form that
   invited a ruling, with the n detached from it.

2. **The mood guards were clause-level judgements applied at sentence scope.** Found twice by
   different mechanisms: `reduce_em_dash_density` re-cutting a sentence after the gate had run,
   and a conditional hedging a tie four nouns downstream. Both shipped the Phase H W1 defect
   verbatim with every counter green.

3. **A phrase list cannot hold a generative behaviour.** `she_asked_the_room` took four
   widenings and `endorses_the_outfit` was wrong in both directions at once before each became
   an act-plus-object rule. And the first attempt at the second rule was TOO LOOSE — replacing a
   too-narrow list with a too-loose rule is not progress.

4. **The canary paid for itself five rounds running**, and three of the five findings were
   invisible to any archive re-score because they were things she only says on a floor turn.

---

## 5. Where the numbers ended

| instrument | at #172 | at close |
|---|---|---|
| arm A, invented garments | 32 / 95 | **37 / 163** |
| arm B, invented provenance | 4 / 2,917 | 5 / 3,169 |
| arm C, invented attributes | *did not exist* | **15 / 31**, hand-labelled true |
| blind floor endorsements | *instrument wrong* | **5 / 127**, all five pre-fix wave cells |

Twenty-five more ownership claims judged than at #172 and not one more conviction, which is the
direction a scope fix should move.
