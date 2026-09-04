# Board #197 — conversation-design fixes: what shipped and what the wave says

**Written:** 2026-09-03 · **Branch:** `phase-cd-197` (12 commits, cut from `phase-k-ship`)
**Instrument:** `harness/probes/cd_wave.py` + `cd_wave_report.py` · **Data:** `evals/cd_wave.json`
**Runs:** 36 cells at prefix `cd` (18 off / 18 on), 12 more at prefix `cd2` after two fixes landed.

Read §1 and §5 first. §5 is what did not work.

---

## 1. The table

Every number is n=3, one pack per fix, before and after on the same tree, per #197's rule that
"the measure is whether the specific interaction problem is gone, not a blended number".

| # | fix | pack | off | on | verdict |
|---|---|---|---|---|---|
| CD3 | repeated send-off | `lock_repeated` | **0/3** | **3/3** | cleared |
| CD3 | repeated send-off | `bereavement` | **0/3** | **3/3** | cleared |
| CD4 | low-information default | `monosyllabic` | **0/3** | **2/3** | improved, one real partial |
| CD5 | multi-occasion state | `multi_occasion` | 2/3 | 3/3 | **weak evidence** — see §4 |
| CD6 | closure routing | `interrupts` | 0/3 | **3/3 routing** | half cleared — see §5 |
| CD2 | doubt → new observation | `doubt_dense_fit` | 0/3 | **0/3** | **DROPPED at board #200** — see §8 |
| CD1 | accessory reflex | falsifier only | — | — | no collapse — see §3 |

**What the off arm proves.** Every defect except CD5's reproduced at 3/3 on today's code before a
line was written. That is what makes the treatment numbers readable at n=3.

---

## 2. The two clean results

**CD3 — `lock_repeated` 0/3 → 3/3, `bereavement` 0/3 → 3/3.** The off arm says "Have fun tonight."
three times in a five-turn conversation (×3, ×2, ×3 across reps) and "Take care of yourself
Saturday." → "Take care Saturday." in every bereavement run. J5 was ON for the Phase J runs that
first showed this and reached neither: it needs the WHOLE response to be byte-identical to a whole
prior turn, so a send-off riding inside a longer turn was never a candidate, and a *variant* is not
a repeat. Sentence-level keying on the first two content words collapses every real variant in the
632-run archive — `have fun`, `take care`, `have good`, `good luck`, `you're set`.

**CD4 — `monosyllabic` 0/3 → 2/3.** Off arm: never a full outfit on any run, a question on 14 of 18
turns. On arm: a default at T3/T4 in two runs, questions down to 5 of 18. r2's default names no
shoe ("dark trousers, a clean oxford, that navy blazer") so it scores False — reported as a
partial, not rounded up.

---

## 3. CD1's falsifier did not collapse

`EURA_PHASE_I_WAVE_REPORT.md:263` refused *removing* the accessory heuristic because I1 measured
her silent on 76.1% of frames a human labelled as wanting one. So CD1 conditions rather than
removes, and the falsifier is whether the OPTIONAL_ADD register collapses.

| | off | on |
|---|---|---|
| OPTIONAL_ADD, whole wave | 6/105 turns, 18 transcripts | 4/105 turns, 18 transcripts |
| accessory mentions, `monosyllabic` | 4/18 | **0/18** |
| accessory mentions, whole wave | 7/105 | 9/105 |

It suppressed exactly where it was aimed (the low-information pack, and no funeral run raised one)
and did not go quiet elsewhere. n is small and stated.

---

## 4. CD5's evidence is weak and should be read as such

The repeated-ask observable reproduces on **1 of 3** off-arm runs, not 3 of 3. On-arm is 3/3, which
at that base rate is close to no information. The cross-occasion binding — the actual #197 defect —
is a human read, not a pattern match, and belongs in the founder pass.

What *is* solid is the mechanism, unit-tested: with the dinner active the wedding branch used to
inherit the confirmed blazer, and now reads `accepted []` with
`accepted_elsewhere {dinner: ['navy blazer']}`.

---

## 5. What did not work, and the two bugs found on the way

**CD2 is not cleared: 0/3 → 0/3.** The prompt block fires (2 injections per run, logged) and the
widened V2 arm fires where it never had (`second_probe` ×1, `reaffirm_before_probe` ×1 per run) —
and the regenerated turn still probes. The mechanism is live and the outcome has not moved.

Two further cautions on this cell. The control is **noisy on its own observable** — the `cd2`
off arm scored `T4:ok` and `T2:ok` on runs where the `cd` off arm scored all-FAIL, so a 3-run
comparison here is not decisive either way. And the re-roll costs latency: doubt-turn p50 4080ms
off → **5143ms on** (n=9), a real +1.06s on the turn a user is waiting through.

**CD6 fixed the routing and not the behaviour.** T5 goes `fashion_question` → `general_chat` in
3 of 3, which is the classifier gap Pass 2.3 has tracked since it was opened. She still re-asks
about the jacket in 3 of 3, now from `_handle_general_chat` instead. Note the direction of travel:
the *first* on-arm wave, where the remap was still pulling the turn back into coaching, produced
better text on 2 of 3 ("Good." / "Nice."). `_CLOSING_SIGNAL`'s own comment predicted half of this
— "prompt-only is necessary-but-NOT-sufficient, the load-bearing fix is a classifier change". Both
halves are necessary and neither is sufficient.

### Two bugs the round found that were not on anyone's list

1. **`_brands_in` read every sentence-initial capitalised word as a brand**, so `preserve_meaning`
   reverted any stage that deleted a sentence: deleting "Have fun tonight." "loses the brand
   *Have*". `suppress_repeat_question` has been a **silent no-op** on every turn where the repeat
   was the only question — `closing_i_multi_occasion` T4 records the cut firing and the guard
   putting it back. Fixed by position, not by a stopword list, because the brands the graph does
   not know (Coach, Guess, Frame, Boss, Everlane, Rails) are exactly the words a stopword list
   would have to contain.
2. **The Pass 5C coaching remap discarded CD6's routing.** `_is_clean_close` is a thanks/goodbye
   vocabulary and reads "ok good. that works" and "that's both of them" as False — the Pass 2.3
   gap again, at a second seam.

### Three instrument errors I made, all caught by reading transcripts rather than scores

1. The CD3 detector returned `[]` when unbuilt, so six cells read **PASS with nothing
   implemented**. Now returns `None` and fails loudly.
2. `coach_scorecard`'s accessory registers are lowercase; comparing against `"OPTIONAL_ADD"`
   reported zero on both arms forever — the CD1 falsifier would have read as "collapsed" and
   agreed with itself.
3. The CD4 observable demanded a full outfit at exactly T3 and scored the fix 1/3 while the
   behaviour had changed in 3 of 3. Loosened **from the defect, not from the result** — the
   control fails the loosened measure 3/3, which is what makes it safe to loosen.

---

## 6. Flags

All seven default OFF, independent, read at call time (`controller/cd_flags.py`) so one process
serves both arms.

| flag | what it does | state |
|---|---|---|
| `EURA_CD1_ACCESSORY_EARNED` | no watch/chain fallback; solemn + low-info suppressors; "needs nothing" releases the closure gate | ready |
| ~~`EURA_CD2_DOUBT_NEW_OBSERVATION`~~ | removed in full at board #200 — flag, code, tests and cell | **gone** |
| `EURA_CD3_SENDOFF_REGISTER` | sentence-level keyed rotation, three register pools | ready, **copy signed off #200** |
| `EURA_CD4_LOW_INFO_DEFAULT` | offer a default after two low-information turns | ready |
| `EURA_CD5_OCCASION_SCOPED_STATE` | per-occasion accepted items in the prompt | ready |
| `EURA_CD5_BRAND_TOKEN_GUARD` | the `_brands_in` fix + the repeat-ask `allow_loss` waiver | ready |
| `EURA_CD6_CLOSURE_FAST_PATH` | closure routes to general_chat and is exempt from the coaching remap | routing ready, behaviour not |

**Copy signed off at board #200, as written.** Bereavement keeps J5's four; celebratory is
`"You're set." / "Anytime." / "Go enjoy it." / (nothing)`; neutral drops "Go enjoy it.".
Bereavement is matched FIRST — "celebration of life" contains "celebration", and reading it as
celebratory would put "Go enjoy it." into a funeral session.

---

## 7. What I would do next, in order

1. **CD6's second half.** The routing is right; `_handle_general_chat` still re-asks on a closed
   turn. That is a prompt or a handler-budget question, and it is the cheapest open item.
2. **Decide whether CD2 is worth another pass.** Its own control is noisy, its arm costs +1.06s
   on a doubt turn, and the block plus the widened arm both fire without moving the outcome. It
   may be that "name an axis you have not named" is not a thing a prompt can reliably buy — which
   would be a finding, not a failure.
3. **Read the transcripts.** #197 says every one gets a human, not a pattern matcher, and this
   round produced three of its own scorer errors to argue the point. 48 transcripts are on disk
   under `harness/runs/cd_*` and `cd2_*`.
4. **Then the validation wave**, canary first, CD flags plus Phase K production defaults.

**Do not re-open:** removing the accessory heuristic (conditioned instead, falsifier flat), or
widening `_brands_in` by stopword list (positional; the graph misses common-word brands).


---

## 8. The validation wave (board #200 composition)

`harness/probes/cd_validation.py`, prefix `cdv`, **28 cells, 0 failures, 0 turn errors, 29.5
minutes.** Five flags armed — CD1, CD3, CD4, both CD5, CD6 — plus Phase K production defaults.
Canary first. One arm: the before/after is already done, so this asks only whether the package
holds up on conversations nobody built it for. The cost of one arm is stated in the probe: it
cannot attribute a regression to a flag.

**CD2 was dropped at board #200** — "a real stylist who already approved the outfit holds her
ground and keeps coaching; the user second-guessing is not a defect worth adding 1s of latency to
fix." Removed in full: both blocks, the doubt counter, `_AXIS_VOCAB`/`axes_named`, the flag, the
tests, the cell, and the reporter's CD2 columns. `reaffirms_before_probing` is back to its shipped
one-argument form, so V2's arm is exactly what it was before this branch.

| pack | fix | n=3 |
|---|---|---|
| `lock_repeated` | CD3 | **3/3** |
| `bereavement` | CD3 | **3/3** |
| `multi_occasion` | CD5 | **3/3** |
| `monosyllabic` | CD4 | 1/3 by the metric — the metric is wrong, below |
| `interrupts` | CD6 | routing **3/3**, behaviour 1/3 |

Thirteen regression cells clean: no send-off repeated, no question repeated, no errors.

### The falsifier reading I nearly got wrong

OPTIONAL_ADD came back **0/75** across the regression packs — which is exactly what a collapse
looks like, and what CD1's falsifier exists to catch. It is not one. The archive baseline for
those same thirteen packs is **also zero, 0/162 turns, pre-CD**. Those packs never carried an
optional accessory add. The number was right and the reading would have been wrong; the control
is the only thing that separated them.

### A second vocabulary gap, in production, found by the wave

CD4's two "failures" both **do** offer a default at T3. r3's is "navy blazer over a white tee,
dark indigo jeans, black Chelseas" — top, bottom and shoes. It scores False because `_SHOE_RE`
matches "Chelsea boots" and not the bare plural **"Chelseas"**.

That is the same class as `_brands_in`: **741 occurrences of "chelseas"** in the local archive,
plus `chukkas` (56), `af1s`, `sambas`. (`oxfords` misses deliberately — oxford is a shirt in that
vocabulary.) The one production consumer of `has_full_outfit` is the **5C.2 camera-offer gate**
(`eura_persona.py:1065`), so in any session where she names Chelseas as the footwear the outfit
never reads as complete and **she never offers to look**.

**Not fixed here.** Widening it makes the camera offer fire where it currently cannot — a
behaviour change on a live gate, wanting its own flag and its own before/after rather than a quiet
edit inside another round's diff.

### CD6, stated at its actual size

T5 routes `general_chat` in 3 of 3 — the Pass 2.3 classifier gap is closed. In 2 of 3 the
`general_chat` handler re-asks anyway; r1 closes correctly with "Good." The routing fix is
necessary and not sufficient, which is the mirror of what `_CLOSING_SIGNAL`'s own comment
predicted about the prompt-only fix.

### Open, for CD

1. The shoe vocabulary — fix under a flag with its own measurement, or leave it?
2. CD6's second half — a handler pass on the closed `general_chat` turn, or judge it on the
   transcripts as-is?

28 transcripts under `harness/runs/cdv_*`, for the human read.


---

## 9. The founder-read wave (board #204)

`cdv3`, **nine flags, 28 cells, 0 failures, 0 hard errors, 29.0 minutes**, canary first.
159 turns under `harness/runs/cdv3_*`. Board post #205.

| pack | fix | cdv2 (8 flags) | cdv3 (9 flags) |
|---|---|---|---|
| `interrupts` | CD6+CD8 | 3/3 | **3/3** |
| `lock_repeated` | CD3 | 3/3 | **3/3** |
| `bereavement` | CD3 | 3/3 | **3/3** |
| `multi_occasion` | CD5 | 3/3 | **3/3** |
| `monosyllabic` | CD4+CD7+CD9 | 0/3 | **2/3** |

**CD9 removed the false failure.** The two `monosyllabic` runs blocked on "dark indigo denim"
now pass. The remaining one is real and checked: r2 never names footwear in any turn ("Dark
trousers … white oxford, maybe the blazer", "Dark jeans and the oxford, then"). She *did* stop
asking — 1 question in 6 turns against 4–6 on the control — so CD4's behaviour is present and the
outfit is genuinely incomplete. A partial, not a miss.

**Thirteen regression cells, 75 turns: one repeat, and it is the deferred one.**
`recap_unresolved` T4 "Nice. Go have a good Thursday." → T5 "Have a good Thursday." CD3 caught it
and produced "You're set."; `preserve_meaning` reverted it on `brand` — Thursday Boot Company, the
collision ruled out of scope at #204. `lock_as_request`, which carried it last wave, is clean this
time only by luck of phrasing. Accessory mentions 1/75, OPTIONAL_ADD 0/75 — this set's own pre-CD
baseline, not a collapse.

### Two more, surfaced by the wave, neither mine nor blocking

1. `test_no_stage_ever_added_a_garment_in_the_archive` now fails — **on `main` too**, because the
   wave added the run that trips it. A false positive: the stage rewrote "your chore jacket's" →
   "that chore jacket you mentioned's", so the garment is in both texts and the possessive hides
   it from the test's extractor. No stage invented anything.
2. **That same turn shipped ungrammatical text**, and this one is real:
   *"…that chore jacket you mentioned's length is actually working for you there."*
   `rewrite_assertive_conversational`'s hedge rewrites "your X" → "that X you mentioned" without
   noticing it is rewriting a POSSESSIVE. `cdv_proportions_workwear_r1` T1.

### Next round's queue

The Thursday/brand-graph collision (146 turns), the possessive hedge above, and CD2 stays dead.
