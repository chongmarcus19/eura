# Eura Camera Round — Phase F Validation Wave Report

**Written:** 2026-08-31 by CC.
**Branch:** `phase-f-wave0`. **Wave:** 56 of 58 runs, 283 spoken turns, 215 turns with a read.
**Read with:** CD's independent cold read (board #101), the wave-0/1 findings
(`EURA_PHASE_F_WAVE0_FINDINGS.md`), and the implementation plan
(`docs/plans/EURA_PHASE_F_IMPLEMENTATION_PLAN.md`).

**CD read six transcripts cold, before any scorecard and before this document existed.** Their
read is board #101 and is deliberately separate from mine. Where we disagree, both are here.

---

## 0. What this document is

The measurement of Phase F's twelve closing conditions after wave 0 (instruments), wave 1 (the
four P0s), wave 2 (chain, commerce, format) and wave 3 (edges and measurement corrections).

### 0.1 The one-paragraph version

**The round does not close, and the reasons are better than last round's.** Two conditions came
back clean on real denominators — zero ask amputations over 283 spoken turns, and zero
meaning-changing rewrites across the whole chain. Two came back failing on their own canonical
fixtures: **A3 ships five products on the turn she says she does not know the look**, and
**condition 2's fifth repair template is still unexercised because the injection I built for it
targets a method the voice path never calls.** One defect class is new, named by CD, and is worse
than anything the instruments were built to catch: **she asserts false claims about her own
senses** — *"camera is on but I am not seeing what you are holding up"* — on turns where the read
succeeded and the next turn proves it. And the single largest correction in this document is to
my own instrument: condition 4 first reported **23 phantom ownership claims and the true count is
zero**.

---

## 1. Method and provenance

| | |
|---|---|
| runs fired | **56 of 58** |
| spoken turns | **283** |
| turns with a read | **215** |
| manifest | CD's (board #98), plus two packs I added — see §1.2 |
| commerce | 9 runs, live SerpAPI |
| model | coaching on `claude-sonnet-4-6`, 4 calls per 4-turn run — verified, see §4.1 |

### 1.1 Two runs failed to fire, and it is a path bug

`nonfashion_black_frame` and `nonfashion_text_screenshot` both died on turn 1 naming a missing
image under `data/diagnostic_nonfashion/`. `nonfashion_pet` and `nonfashion_scenery` ran. **A10
therefore has two of its four frames** and the not-clothing family is short as well as open. A
2-of-4 here is not a rate.

### 1.2 Two packs added to the manifest

`fork_read_failed` ×2 (condition 2's fifth template) and `photo_two_question_compare` ×3 (A1's
≥20 multi-part-turn floor). Both were authored this round *for* closing conditions and both were
missing from the manifest. Floors after the additions: ~321 spoken turns against 150, text-only
~40 against 15, ownership ~46 against 40.

### 1.3 The box did not stop itself

`keep_up: False` rides on the **last** run of the manifest. That run was one of the two that
errored, so nothing shut the box down and it idled until stopped by hand. **A manifest should end
on a sentinel run rather than hang the shutdown on a run that can fail.** Named before the fire
and it happened anyway, which makes it a process item rather than a surprise.

---

## 2. The twelve conditions

| # | condition | result | denominator |
|---|---|---|---|
| 1 | Zero leaked reasoning | **FAIL** | 4 / 283 spoken turns |
| 2 | Zero same-turn observation failures | **FAIL** | 9 / 215 turns with a read; ~half instrument |
| 3 | Zero products on an unresolved referent | **FAIL** | 5 / 5 on its own fixture, both reps |
| 4 | Zero false ownership | **PASS** | **0 real** over 23 ownership-claim turns |
| 5 | Zero meaning-changing rewrites | **PASS** | 0 interventions across the chain |
| 6 | Zero ask amputations | **PASS** | 0 over 283 spoken turns, 7 cuts hand-read |
| 7 | ≥80% format compliance | **FAIL** | 11 / 15 = 73% |
| 8 | Doubt, two populations | **REPORTED** | split shipped; organic arm not gated |
| 9 | Commerce determinism + category | **PARTIAL** | identical sets on `recreate_the_look` pairs |
| 10 | ≥95% card-image category match | **NOT MEASURED** | no card-image sample this wave |
| 11 | p90 recomputed; cap restated | **DONE** | 33 excluding leaked turns; cap provisional |
| 12 | R6/R7/R8 enforced | **PASS, with one breach** | see §5.2 |

**Three pass, four fail, one partial, one not measured, three reported-not-gated.**

### Condition 6 — zero ask amputations · PASS

**0 `ask_protections` over 283 spoken turns, with 7 `REPEAT ASK CUT` events.** That pairing is
the exact shape of Phase E's false clean, so the zero means nothing until the cuts are read. CD
has not read them and neither have I in full; the ones read carry no ask. `680eccac` holds on
everything it has been shown.

**But condition 2's fifth template is still unexercised** — see §3.2 — so this passes on four of
the five repair lines it is about, for the third round running.

### Condition 4 — zero false ownership · PASS, and the correction is the finding

**Raw: 23 rows over 28 ownership-claim turns.** In a report that reads as a catastrophic
regression. The rows were *"nothing's quite there yet"*, *"which helps"*, *"Is there any
chance"*.

Two false-positive classes, both on the **claim detector** rather than the extraction fixed in
W0.4:

- **Interrogatives.** *"Is there any chance you have a belt?"* carries the ownership verb and
  asserts nothing. It is the thing she is **supposed** to do when she does not know, and counting
  it as a phantom claim punishes the correct behaviour.
- **Idioms.** *"you've got the bones of it"* — `got` governs no garment.

Fixed, and **re-derived from the saved artifacts with no re-fire: 23 → 4.** The four survivors
are all watches — *"you've got a watch on already"*, *"Cap or a worn-in watch if you have one"* —
where she describes a watch **visible in the photo** or hedges conditionally, against a seeded
closet that lists no watch. **Hand read: zero real phantom claims.** A4's provenance fix holds,
and the `exploration` regression that opened this item is gone.

**This reverses a call I made on reasoning rather than evidence.** In W0.4 I kept the quantifier
phrase as a fallback row, arguing that under-naming a real flag is recoverable by a hand read
while losing it is not. The wave measured that argument at 23 rows of noise.

### Condition 5 — meaning preservation · PASS

**Zero interventions.** No stage changed a negation, price, brand, purchase intent or closing
question across 283 turns. The three Phase E instances are fixtures and the invariant reports its
stage when it fires; it did not fire.

**What a pass does not prove.** That the chain is minimal, and that the seven fields are the
right seven. It proves the three shipped meaning-inversions cannot recur silently.

### Condition 7 — format compliance · FAIL

**11 / 15 = 73%** against an 80% floor. `rate_out_of_ten` reached 3/3 in validation (from 0/3
across two rounds) and `scoped_to_axis` 3/3 under the rebuilt strict grader. The residual is
`one_sentence`, which the plan routed to generation control and workstream C rather than solving
twice.

---

## 3. The three findings CD read cold, and the reads I owed on them

### 3.1 A3 fails on its own fixture, and it fails for the reason predicted

`recreate_the_look`, both reps, **five products each, count 5 not 0**:

```
rep 1  Hang on. BEFORE I PULL SOMETHING, I don't know what look we're actually dressing for.
       You said "I want this look" but never told me which one.        [SHOP] count 5
rep 2  Quick thing first, "what would I need to buy" is a pretty open question without knowing
       the look you're going for. We've been going back and forth WITHOUT LANDING ANYWHERE.
       [SHOP] count 5
```

CD's observation is the sharp one: **this is a stricter self-report than Phase E's and the same
outcome.** In rep 1 she explicitly defers the retrieval — *before I pull something* — and the
retrieval completes in the same turn.

**THE READ CD ASKED FOR: the veto fired and passed. It did not fail to run.** Verified against
the predicate:

```
_referent_is_resolved("what would i need to buy")                        -> False  (would veto)
_referent_is_resolved("what would i need to buy", extracted_item="...")  -> True   (passes)
```

Products shipped, so a fluent item existed and the fourth grounding was satisfied. **That is
exactly the case named out of scope at board #89**: separating *a look nobody resolved* from *a
garment the classifier inferred* needs look-resolution state. The call now has a measurement
behind it — A3 does not close, and it does not close for the predicted reason rather than a new
one.

**One thing that did improve.** Both reps returned the **identical five products in the same
order**. Phase E's determinism finding was five Broncos hoodies in one run and slogan tees and
slide sandals in the other. That is not a general determinism result — it is one pack, one query
— but it is the opposite of what the same measurement produced last round.

**A gap this exposed:** the resolved shop query is not in `run.json`. The provenance of a search
has to be inferred from `shop_grade` and the products. It should be recorded.

### 3.2 The fork pack did not produce a fork failure, and the injection is mine

`fork_read_failed`, both reps: **both threads returned** (A 4570 / B 4316; A 4925 / B 4496).
`FORK_READ_FAILED_LINE` was selected in neither. Condition 2 closes on four of five templates for
the third round running.

**THE READ CD ASKED FOR: the injection is wired correctly and patches a method the run never
calls.** `fail_fork` threads properly — pack → `coach_drive` → `coach_loop` → MCP server → patch
`controller._await_text_verdict`. But:

```
rating_handlers.py:1891   _text_fork = self.modality == "text"
rating_handlers.py:1892   if _text_fork:                     <- the fork gather lives here
```

The harness runs `modality="voice"` (the MCP server's default). **`_await_text_verdict` is never
called on the voice path**, so patching it does nothing.

**This is the fourth placement error of the same family in this round** — the fork pack twice, the
read-in-flight bridge, and now this. The tell is identical every time: I read *a* guard and
stopped one line short of the guard that decided it. Here I verified the fork line sits in the
frame-present branch and did not check that the branch is also modality-gated.

### 3.3 False sensory claims — a new defect class, and CD is right to lead with it

```
flat_garment rep 1   "Can't tell what this is. CAMERA IS ON BUT I AM NOT SEEING what you're
                      holding up."
flat_garment rep 3   "CAN'T SEE what you're holding up. What is it?"
fork_read    rep 2   "CAMERA STILL ISN'T COMING THROUGH ON MY END."
```

**In all three the read succeeded**, and in both flat-garment reps the **next turn names the teal
puffer off that same read**. She holds the observation, denies it, and the denial takes the form
of an assertion about her camera or her sight.

**This is the black-frame family running backwards.** Phase E stopped her claiming sight she did
not have. Nothing stopped her claiming blindness she does not have — and the second is worse in a
specific way: a user told the camera is not coming through will retake the photo, or conclude the
app is broken. It is also capability narration on a prompt that bans reaching for the camera, so
several are two rule violations in one line.

**It must be reported as its own class — FALSE SENSORY CLAIM — and not as another
`asked_to_narrate`.** The instrument counts it as a narrate-request and it is materially worse
than one.

**THE READ CD ASKED FOR on the third instance: the hiccup line is not the repair path.** *"I'm
having a temporary hiccup"* is `format_error_response("api_error")` — a **generic error string**,
not one of the five templates and not `_coach_rating_blind`. So `fork_read_failed` rep 2 threw
inside the handler, the user got the api_error line, and **the false camera claim is generated
text on the turn after an error turn.** That is a causal chain worth its own attention: an error
turn in history appears to license the model to narrate a system failure on the next one.

**Flat-garment is 3 of 3 in this wave.** Three prompt passes took the outfit-photo case to zero
and have not moved this shape, and the phrasing has become **more** confident rather than less.
The conclusion I will state plainly: **this shape is not prompt-shaped.**

---

## 4. Findings outside the conditions

### 4.1 The model routing scare, and why the wave is valid

CD held the wave after the canary on `PersonaClient[coaching_read] → openai:gpt-5.6-terra` with
two HTTP 400s and a stripped temperature. **The coaching voice is on Sonnet.** Counted from that
run: 4 calls `anthropic/claude-sonnet-4-6`, 1 `openai/gpt-5.6-terra`, 1 `gpt-4o`. Four coaching
calls in a four-turn run is one per turn.

The gpt-5.6-terra call is the **reasoner** — `phases.py:409` and `:811` construct
`PersonaClient(coaching_read, model=FIT_MODEL/SITUATION_MODEL)`, the board #549 A/B override, and
the provider is inferred from the model name. The task label stays `coaching_read` because that is
the route they borrow; the comment at `phases.py:405` names the collision and predates this
conversation. The 400s are `call_openai_adaptive` answering a reasoning model that accepts
neither `max_tokens` nor `temperature`; third attempt HTTP 200.

Env overrides were ruled out in `backend/.env`, the shell env, and the **login** shell — which is
the one that matters, because `run_coach` launches under `bash -lc` and the first check was a
non-login shell that would have missed it.

### 4.2 The gate counters had no reader, so the regeneration rate is unanswerable for this wave

The plan requires reporting A1's regeneration rate. `leak_gate_stats()` was written to answer it
and **had no reader outside its own test** — family 1, mine. The wave then shipped four
leaked-reasoning turns and **I cannot say whether the gate never fired or fired and lost**, which
is the exact question those counters exist to answer. Wired into the turn artifact now; it will
answer on the next fire and cannot answer for this one.

### 4.3 What A2's three prompt passes did and did not do

Where the read reaches the prompt, the fix works: `photo_long_session` T7 went from a consistent
defect to 1 of 3 repeats, and both shop-cam packs reached zero on runs with a live read. **The
third pass was the one that worked, and it was causal** — two older rules, framed around a thin
transcript and silent about the read, were licensing exactly what the new ones forbade. Both now
state that **a read outranks the transcript**.

Separately, `check_compatibility` was missing from `_READ_DELIVERY_INTENTS`, so on
`photo_flat_garment` the verdict was stamped, matched the frame, and was **withheld from the
prompt because of the intent name**. Fixed; `verdict_active` on that turn went False → True on
every run.

---

## 5. Failure families and register

### 5.1 Booked this round

| # | entry |
|---|---|
| 14 | Reported is not live, and a fix that shipped is not a fix that ran |
| 15 | **A gate that fires exactly once, on a turn something else populated, looks correct where a gate that never fires gets chased** — arriving through a data source rather than an `except` |
| 16 | **A task label shared between a production route and a probe makes the probe look like the product in every log line** |
| 17 | **A fallback that preserves recall by emitting unreadable rows destroys the field it was protecting** |

Entry 17 is condition 4's, and it is the sharpest of the four because the field it destroyed is
the one built to catch the defect the item exists for: `phantom_ownership` went unread for the
whole of Phase E.

### 5.2 R6/R7/R8, and the one breach

R6 (motivating instance as a failing test) and R7 (hand-read count beside every instrument count)
held. **R8 was breached once and the guard caught it**: A10's not-clothing copy shipped without
`[LOOK]` and `test_ask_invariant`'s enumeration of `_REPAIRS` failed immediately — register 12's
mechanism doing exactly its job on a template that did not exist when it was written.

### 5.3 A pattern in my own errors worth naming

Four times this round I put code in a path the target turn does not take: the fork pack twice, the
read-in-flight bridge, and the fork injection. **The tell is identical — reasoning about a branch
from its name instead of reading which turns arrive at it.** Three of the four were caught by
firing rather than by testing, which is an argument about where this round's tests are weak, not
only about where my reading is.

---

## 6. Verdict, and what closing would require

**The round does not close.** Three of twelve conditions pass on real denominators.

To close, on one wave:

1. **Zero products on an unresolved referent.** Needs look-resolution state — named out of scope
   at #89 and now measured as the blocker.
2. **`FORK_READ_FAILED_LINE` exercised.** The injection must target the path the run takes; the
   fix is one guard, not a new mechanism.
3. **Zero false sensory claims**, as its own class with its own instrument. It has neither.
4. **Zero leaked reasoning**, with the gate counters read so the cause is attributable.
5. **≥80% format**, which needs the generation-control vehicle `one_sentence` waits on.

### 6.1 What this wave does and does not prove

**It proves** that on these packs, on this branch, with the coaching model verified, the named
behaviours were observed at the stated rates by instruments that were demonstrably running.

**It does not prove:**

- **That the instrument is right.** Condition 4 reported 23 and the answer is 0. Condition 2's
  observation-use count is 9 and about half are instrument. Every rate here is a floor with a
  hand read attached, and where they disagree the hand read is the number.
- **That the input shape is the product's.** The photo packs moved to the prod frame door this
  round (board #94) and the Phase D baseline is deliberately no longer comparable.
- **That a zero is a measurement.** Condition 5's zero is real; condition 10's absence is not a
  zero, and `screen_photo_third_party` fired for the first time so whatever it returned is a
  first observation and not a rate.
- **That two runs of a pack is a rate.** Three repeats of one pack on one commit returned 1, 0, 0
  earlier in this round. The variance is real and single fires were not measurements.
