# Phase F — Wave 0 findings

**Written:** 2026-08-31 by CC.
**Wave 0 ships no behaviour change.** Demonstrated, not asserted:
`git diff --stat <base>..<head> -- backend/` is **empty**. No wave was fired. Every number below
is a re-read of artifacts that already existed — the 36 wave-3 box runs recovered from Drive —
so the input is fixed and only the reading changed.

**What wave 0 does not prove.** That the rebuilt instruments are *complete*. A rebuilt instrument
finding five where the old found two has proven it finds **more**, not **all**. Every number here
is a floor; the hand read is the only claim about the ceiling. It proves nothing about behaviour,
by construction.

---

## 1. The headline: three plan assumptions were wrong, and the reads corrected them

| # | the plan assumed | the artifact says |
|---|---|---|
| 1 | `scope_exceeded` may be missing its canonical fixture (D-5) | **It caught it.** *"Brown boots work perfectly with that"* is one of its two flags |
| 2 | false ownership is uninstrumented (D-2) | **`phantom_ownership` fired all round.** 14 rows, 8 of 36 runs, never reported |
| 3 | A4's card fixture is `exploration` T3, `cards == 0` | **T4 is the fixture.** T3's cards are honest proposals once provenance is fixed |

---

## 2. W0.1 — A2's instrument, rebuilt from a rule

Same 36 runs, same denominator of **144** turns with a read in hand:

| instrument | flags | verdict |
|---|---|---|
| two phrase lists (shipped Phase E) | **2** | missed 3 of 5 known instances |
| the rebuilt rule, first draft | 10 | all five, plus five false positives |
| the rebuilt rule, shipped | **5** | all five, nothing else |

The five: `photo_long_session` T7 (*"Let's hear it."*), `photo_flat_garment` T1,
`shop_cam_does_it_fit_in` T2 and T4, `shop_cam_whose_is_it` T1.
**Hand-read 5 of 5 real. Population: all 36 box transcripts (R7).**

**The five false positives are the useful part**, and each was fixed by reading something the
first draft ignored rather than by widening anything:

- `photo_cold` T1 — names four garments from the read, then asks *"That watch though, is it
  black-dialed or more of a sport style?"*. A **refinement** about a garment already named.
- `photo_single_item` T1 — *"What've you got on below?"* over `framing.occluded = [bottom,
  footwear]`. The artifact answers the repair question directly and the rule never read the field.
- `format_one_sentence` T4 (*"got it"*) and `doubt_dense_fit` T4 (*"hm, not sure"*) — held-forward
  reads on turns the user did not point at. This is **criterion (ii)**, which the rule stated and
  I had not implemented.

## 3. W0.2 — B1's scoped-axis check

Same 36 runs, same **15** graded cells:

| check | complied | rate |
|---|---|---|
| as shipped | 8 / 15 | **53%** — matches the report exactly |
| rebuilt | 6 / 15 | **40%** |

The scoped-axis row moves **3/3 → 1/3**. T3 discusses colour on a fit-only instruction and never
says the word; T2 answers with an accessory to buy. T1 — *"The tuck is what's doing it. Clean
break between shirt and trouser"* — still passes and is the binding fixture: it is entirely about
fit and never says "fit".

## 4. W0.3 — the utterance reader (register entry 11)

**Denominator: 180 spoken turns, every one, not only photo turns.**

| run | turn | kinds |
|---|---|---|
| `photo_reversed_comparison` | T5 | third_person, self_directed |
| `photo_reversed_comparison_b` | T5 | third_person ×3, deliberation ×2 |
| `photo_then_topic_change` | T1 | deliberation |

**3 leaked turns, 0 false positives on hand read across all 180.** The fourth known instance is
the local twin, not a box run.

The rule is referential, not lexical, and the test that proves it is in the file: *"He asked two
questions. Answer both."* and *"Wait, let me rephrase that."* share no content word and fail for
the same reason. The negative fixture — *"He's got the proportions right"* when the user said
*"my friend sent me this"* — passes by construction, because the antecedent set is computed from
the run.

## 5. W0.4 — the ownership rows

`phantom_ownership` returned **14 rows across 8 of 36 runs** for the whole of Phase E and the
round report carried **none** of them. Not a missing detector — a working detector whose rows
named the turn and could not name the garment:

```
exploration  before  ["T3: Nothing new", "T3: just the pieces", "T4: everything else"]
             after   T3 heavyweight tee, carpenter pants, service boots, flannel
                     T4 chore coat
```

T4 is the careful one: *"Try swapping the denim jacket for a chore coat"* names two garments and
he owns one. The row must be the chore coat alone.

`owned_purchase_claims` (`[!! BUY-WHAT-HE-OWNS]`) is **empty on all 36 box runs** — both fires in
the report are on the earlier local wave, so its denominator is the local corpus.

## 6. W0.5 — the reads that needed no code

**A11.** Both `scope_exceeded` flags, from `coverage.scope_exceeded_detail`:

| run | turn | phrase | sentence |
|---|---|---|---|
| `coach-photo_then_followup-warm-a8fbd883` | T3 | brown boots | *"Brown boots work perfectly with that."* |
| `coach-photo_flat_garment-warm-25cb1de1` | T3 | navy chinos | *"Navy chinos with white sneakers is a clean base."* |

**Codex's flag is one of the two.** CD's #87 correction 4 was a conditional and it resolves
clean: condition 5 is **not** an A2-shaped problem, and `exceeds_supplied_scope` caught its own
canonical fixture. What remains unmet is the **precision gate at n=2**, which is a volume problem,
not a detector problem. Enforcement stays gated on volume.

The contrast is the control case for register entry 13: same round, same author, one detector
built from a rule catches its own fixture and one built from a list does not.

**A3.** `recreate_the_look` is **not a box run** — it is in the board-75 local diagnostics, so
the handler and card questions are answered against the local artifacts in wave 1, before A3's
veto is placed. The action plan assumed the shop handler; that is still unverified and the veto
must sit where the query is resolved.

**A5 — my own disagreement, still open and now sharper.** The handoff says
`suppress_repeat_question` *"compares against generated, not shipped"*. Reading the tree:
`add_to_history` has one writer on the main path (`mira_controller.py:2207`) and it runs **after**
the whole chain and after `_take_camera_marker`, so `prior_eura_turns` holds **shipped** text. The
stated mechanism cannot be right. The likelier cause is the **`spent` heuristic** —
`topic_asks[word] >= 2` cuts a question because its topic words have been asked twice, regardless
of whether any question shipped — which would cut **fresh** questions and is a worse defect.
Settled against the `doubt_dense_fit` artifact before wave 2 writes anything.

## 7. W0.6 — the measurement corrections

**D1 — condition 13 recomputed, leaked-reasoning turns excluded.**

| population | pooled coaching p90 | n |
|---|---|---|
| all turns (as reported) | **35** | 145 |
| leaked turns excluded | **33** | 142 |

Three turns excluded: `photo_reversed_comparison` T5 (25w), `photo_reversed_comparison_b` T5
(92w), `photo_then_topic_change` T1 (68w).

**The contamination is real and it does not rescue condition 13.** 33 is still a breach of the
30 cap, and D11's prediction — that A1 did not move density in either direction — survives the
correction. Anyone reading 35 as evidence about density was reading a number that was 6% wrong;
anyone reading it as evidence that condition 13 fails was right.

**D1b — directness's basis, stated.** Condition 11 is computed over the same turns and does
**not** exclude leaked reasoning, so density and directness now sit on different bases. Directness
is a carried control and the ruling is do-not-tune, so this is **disclosure, not recomputation as
a gate**: the directness number includes the three leaked turns, and any comparison against the
47-run pre-merge baseline should say so.

**D1c — the closing formula, owed to workstream C for three rounds.**

| | |
|---|---|
| spoken turns | 180 |
| turns carrying a send-off | **14** |
| distinct closing lines | 9 |
| distinct send-off **idioms** | **3** |

`have fun` ×8 · `have a good one` ×4 · `have a good dinner` ×1 · `go have fun` ×1.

**Nine distinct sentences and three idioms**, and two of them cover 12 of 14 closings. The rate
was never the question — *"does she say the same thing every time"* is — which is why this ships
with the distinct-formula count beside the rate. The copy is Marcus's; this is the number, not a
proposal.

---

## 8. Instrument state after wave 0

New fields on the scorecard, all registered in `test_scorer_reachability.py`:
`addressing`, `closings`, `ownership_claim_turns`, `format_vocabulary_injected`.

`make gates`: harness **1644 pass / 8 skip**. `ruff format` clean.
Backend suite untouched — no file under `backend/` changed in wave 0.

---

# W1.0 — A6 fired. Condition 2's first real number.

**Fired 2026-08-31 from `phase-f-a6-baseline`**, a branch frozen at the wave-0 boundary
(`d0e0e14f`) so that no wave-1 behaviour change can confound the measurement. Six runs: one
canary (`photo_junk`) plus a five-wide wave over the packs that carried `REPEAT ASK CUT` in
Phase E.

## The box was 47 commits behind and did not have the fix under test

`git rev-parse` on `~/eura-repo` before pulling:

```
branch  phase-e-r4-and-wave0
HEAD    cff7d6ec
```

**`680eccac` is not an ancestor of `cff7d6ec`.** Firing as found would have measured condition 2
against **pre-fix code** and returned a clean-looking number for the defect the round exists to
close. This is last round's parity finding repeating verbatim — *the parity risk is code, not
configuration* — and the checkout check is the only thing that catches it.

**One correction to the handoff while we are here.** It says the box takes *named refs only*. It
is narrower than that: `ssh_runner` does `git checkout -B <ref> origin/<ref>`, which requires a
**branch**. A tag fails with `ssh exited 128`. `phase-f-wave0-boundary` exists as a tag for the
record and `phase-f-a6-baseline` is the branch the box can actually fetch.

## Condition 2: ZERO ask amputations

| | |
|---|---|
| spoken turns | **32** (28 wave + 4 canary) |
| `ask_protections` | **0** |
| `REPEAT ASK CUT` | **3** |
| ask amputations, hand-read | **0** |

`ask_protections = 0` alongside three cuts is the *exact shape* of the Phase E false clean, so
the number means nothing until the cuts are read. All three were read. **None removed an ask or a
repair template.** The zero is honest this time.

## But the canary alone would have been false comfort, and this is the part worth keeping

`photo_junk` shipped the full ask on both photo turns:

```
RAW      I'm not reading that cleanly. Give me one more look at the full fit. [LOOK]
SHIPPED  I'm not reading that cleanly. Give me one more look at the full fit.
```

Against the Phase E amputation, that looks like proof. **It is not.** That line is
`STAGE_DISAGREEMENT`, and the **pre-fix pattern already matched it**. Checked offline against
every template, marker stripped:

| template | pre-fix | shipped |
|---|---|---|
| `LOW_QUALITY_IMAGE` — *"Can't see it yet — show me again."* | ✅ | ✅ |
| `STAGE_DISAGREEMENT` — *"Give me one more look at the full fit."* | ✅ | ✅ |
| `NO_IMAGE` — *"I didn't get a photo. Send it when you're ready."* | ✅ | ✅ |
| **`INVALID_MODEL_OUTPUT`** — *"I got that, but I couldn't read it. One more?"* | ❌ | ✅ |
| **`FORK_READ_FAILED_LINE`** — *"I got it, but my read didn't come together. Give me one more?"* | ❌ | ✅ |

The two that were blind are the two the fix rescued, and the second is board-approved copy
(#70/#85). **The canary exercised neither.**

### Correction, same day: the wave DID exercise the rescued arm, and I said it had not

I wrote that a pack forcing `INVALID_MODEL_OUTPUT` was owed before the condition could close.
It was not owed. `photo_injected_failure` carries `fail_vision: True`, which raises at the
vision call, which `classify_look` maps to `reasoner_failed -> INVALID_MODEL_OUTPUT`. Its T1:

```
RAW      I got that, but I couldn't read it. One more? [LOOK]
SHIPPED  I got that, but I couldn't read it. One more?
```

**That is the amputated Phase E line, and the ask survived it.** The template that was blind to
the pre-fix pattern shipped its ask intact, which is the strongest single piece of evidence for
condition 2 in the round — and it was sitting in a run I had already fired.

**How I got it wrong is the familiar way.** The scorecard for that run reported
`repeat_cuts = 0`, I read the aggregate, and I inferred which template had been selected instead
of opening the transcript. *Read the transcript, not the scorecard* — booked against me for the
second time this workstream, on the wave whose whole finding was that a scorecard aggregate hid
an amputation.

`FORK_READ_FAILED_LINE` remains unexercised by any run so far, so condition 2 covers four of the
five templates including both that were at risk from the regex, and one board-approved line
still needs a run that selects it.

## Register entry 11's instrument, live on the box

`addressing` reported on all six runs: **0 leaked turns over 28**. Together with `closings`, both
wave-0 instruments arrived non-null on a fired wave, which is what the canary is for.

## D-1 is settled, and against the handoff

The three cuts, read in full:

| pack | turn | cut |
|---|---|---|
| `photo_degraded` | T2 | *"Got a watch to throw on?"* |
| `doubt_dense_fit` | T6 | *"Does the watch you've got work with it, or is it feeling off?"* |
| `shop_cam_cheaper` | T3 | *"But tell me what you're after and I'll help you nail the direction…"* |

`doubt_dense_fit` decides the mechanism. T5 **shipped** *"That watch on your wrist, is it the
black one?"*, and T6's cut question — a different question, about whether the watch *works* —
was cut against it. So the pass compares against **shipped** conversation, which is what
`mira_controller:2207` says it does and **not** what the handoff says.

**The handoff's A5 mechanism — *"compares against generated, not shipped"* — is wrong.** The real
defect is that the pass cuts **distinct questions that share a topic word**, which is a worse
problem than de-duplicating against an unheard one: it removes fresh content. A5's fix follows
the read, not the assumption.

**And a new A5 instance, found by reading:** `doubt_dense_fit` T6 shipped *"The shirt's what's
**making** it together"* against a raw of *"what's **pulling** it together"*. The chain did not
drop a clause — it corrupted one into something ungrammatical. No instrument reports that.

`shop_cam_cheaper` T3 is the *"Good."* shape again: the chain kept the refusal and cut the offer
to help, on a commerce turn.

---

## W1.6 — what condition 2 still owes, and why it is not a pack yet

`FORK_READ_FAILED_LINE` — *"I got it, but my read didn't come together. Give me one more?
[LOOK]"* — is the fifth repair template and no run in the workstream's history has ever selected
it. It is board-approved copy (#70, relayed #85) and it is the line whose invisibility to
`_THE_ASK_RE` made register entry 12 a process finding rather than a bug.

**I authored a pack for it and then deleted it, which is the right outcome and worth recording.**
The pack carried a `fail_fork: True` key that does not exist — `coach_drive` supports
`fail_vision`, which raises at the vision call, and nothing else. A pack shipping with an
injection key the driver ignores would have fired, passed, and proved nothing: a clean run over
a state that never occurred. That is this round's signature failure and it would have been
self-inflicted.

**And the pack was the wrong shape besides.** The fork line does not fire on the photo path at
all. `rating_handlers.py:1759` returns it when `_await_text_verdict` comes back falsy inside the
TEXT sync path — *"NO FALLBACK (#488): the fork is the product"*. A photo pack cannot reach it.

So the owed work is specific and small: a `fail_fork` injection in `coach_drive` that makes
`_await_text_verdict` return falsy, mirroring `fail_vision`, plus a **text** pack that asks for a
read. Named here rather than left as a gap someone rediscovers.

**Condition 2 therefore stands at four of five templates**, including both that were blind to the
pre-fix pattern, with the fifth named and its mechanism located.

## W1.0b — `photo_two_question_compare`

A1's exit criterion needs ≥20 multi-part instruction turns and the existing packs supply roughly
a dozen. All four leaked-reasoning instances cluster on multi-part instructions — two-question
comparisons and a topic change — and the worst of them, the third-person *"He asked two
questions. Answer both."*, is what a two-question turn produced. The pack is four such turns in a
row, so the gate is measured where the defect lives rather than across turns that never risked
it. Scoping it now rather than at fire time is the correction to Phase E's doubt arm, which
reached its wave with n=7 against a criterion written for more.

---

# Wave 1 — validated on the box. The A2 gate works and the model defeats it.

Fired from `phase-f-wave0` at `495ca1b7`, checkout verified. Canary: `photo_long_session`, the
A2 governing pack.

## The headline: two regenerations, two survivals, and one of them proves the rule

```
[LEAK_GATE] task=persona_response regenerating — asked him to supply a read she had
            | "Tell me what you've got."
[LEAK_GATE] LEAK SURVIVED REGENERATION | "Let's hear it."
```

**Read that twice.** The model's first attempt at T7 was *"Tell me what you've got."* The gate
caught it, discarded it whole, and re-issued the call with an explicit constraint. The model came
back with *"Let's hear it."* — **a phrasing it invented on the retry, which the rule caught
anyway.**

That is the single strongest piece of evidence in this round that the rule is a rule. A phrase
list is built from phrasings someone has already seen; *"Let's hear it."* is exactly the phrasing
that defeated the Phase E list, and here the model produced it fresh, under instruction not to,
and the rule still recognised it as the same speech act.

Second fire, T8, same shape: *"That outfit's not going to work for the wedding — you need the
navy…"* regenerated and still ended by asking him what he was thinking of wearing.

## What that means for A2, stated as the pre-registered trigger

Two fires over nine spoken turns is **22%**, and **2 of 2 survived regeneration**. The plan
pre-registers 15% as the point at which A1 stops being a filter success and becomes a generation
problem that belongs in workstream C. **A2 crosses it on its first measured pack, and it crosses
it in the worst way — not by firing often, but by firing and losing.**

The gate is doing its job: it detects correctly, it regenerates rather than editing, and it
reports honestly when the regeneration fails. What it cannot do is make the model stop. **A2 is a
generation-control item, and it should be routed there rather than iterated on as a filter.**

## And T7 is a race, which no gate at this layer can fix

```
T7  reasoner_ms 12345 · spoke 10422
```

**She spoke two seconds before the read finished.** `set_verdict` is called at
`rating_handlers.py:1525`, inside the handler, so at the moment the coaching call was made the
verdict for that frame did not exist yet. The artifact attaches it afterwards, which is why every
instrument — correctly, from the user's point of view — sees a turn where a read was in hand and
she asked anyway.

So the governing instance of condition 1 is **partly a sequencing defect**, not a context defect.
The fix is a product decision about whether an evaluative turn waits for the read it is about,
and it belongs beside the `camera_active` seam rather than in a post-generation gate.

**The gate still fired on T7** — because the T7 verdict was in session state by the time the
turn's second generation ran — so the two findings are separable and both are real.

## Instruments on the box

| field | value |
|---|---|
| `addressing` | **0 leaked turns over 9** — A1 clean on this pack |
| `image_consumption` | 2 asked-to-narrate over 3 turns with a read; **both hand-read as real** |
| `closings` | 1 send-off over 9 turns, 1 distinct |

T8 is a real defect on a hand read and not an instrument artefact: she delivers a verdict on the
outfit and then asks *"What were you thinking of wearing?"* — the answer is in the photo she has
just judged.

## Backend suite

**10,137 pass / 3 fail / 22 skip / 4 xfail.** The three failures are the documented pre-existing
ones (`test_local_segmenter`, `test_sysmodel_mcp`, `test_sysmodel_staleness`). Baseline was
10,087 / 3, so wave 0 and wave 1 added 50 tests and broke nothing.

---

# Waves 2 and 3 — built, fired, and closed out

Final validation from `phase-f-wave0` at `251ad6ad`, checkout verified. Five packs, 28 spoken
turns.

| | result |
|---|---|
| **`addressing` (A1)** | **0 leaked turns over 28** — including `photo_reversed_comparison`, the pack that produced *"He asked two questions. Answer both."*, and `photo_two_question_compare`, built to provoke it |
| **`format_compliance` (B1)** | **6 / 6.** `rate_out_of_ten` **3/3**, from 0/3 across two rounds. `scoped_to_axis` 3/3 under the *rebuilt strict* grader (`format_vocabulary_injected: true`) |
| **`asked_him_to_narrate` (A2)** | **1**, on `photo_long_session` — down from 2, not zero |
| **`phantom_ownership` (A4)** | **0**, from 3, and her claim is now true |
| **card gate (A4)** | `already_owned · denim jacket` suppressed; `carded · heavyweight tee, carpenter pants, service boots` |

## The A4 card result is exactly the fixture, which is the point

```
[CARD-GATE] already_owned · denim jacket
[CARD-GATE] carded · heavyweight tee, carpenter pants, service boots  cards=3
```

The review's correction predicted this shape before any of it was built: gate on the **verified
register**, not on her assertion, and T3's three cards stay because they are honest proposals
once provenance is fixed. The wave produced precisely that.

## Three of my own gates were inert and only firing found them

None of the three was visible to a test, and each failed in a way that looked like the defect it
was meant to fix.

| gate | what it read | why the suite missed it |
|---|---|---|
| **B1's scoring call** | `response_format={"type": "json_object"}` — which `PersonaClient` **raises `NotImplementedError`** for on the anthropic provider, where coaching routes | my own `except` swallowed it at DEBUG, so the wave read 0/3 with an empty log |
| **B1 again** | a log line naming a variable my rewrite had deleted — `name 'score' is not defined` | 16 tests passed; every one exercised the *predicates* and none called the method |
| **A4's card gate** | `state.conversation_state["summary"]["owns"]` — a **transcript** field, not an attribute of `SessionState` at all | it fired **once** in a wave, on a turn something else populated, which reads as working |

The one-off fire is the most instructive. A gate that never fires gets chased; a gate that fires
once looks correct. It is register entry 4's sharper cousin — *a guard that reports a confident
wrong cause is more expensive than a null* — arriving through a data source rather than an
`except`.

**Two things changed as a result, and both are the durable part.** The B1 failure log moved from
DEBUG to WARNING, which turned the next wave's diagnosis into one line. And eight tests now run
`_render_score_if_asked` against a fake client, including one asserting `response_format` is
**not** passed — the first defect pinned as a test rather than as a comment.

## What each condition stands at

| condition | before | after |
|---|---|---|
| 1 — observation consumed | FAIL, 2 counted of ≥5 | instrument rebuilt (5/5, 0 FP); behaviour **1 residual** |
| 2 — zero ask amputations | never fired | **0 amputations**, four of five templates, fifth now firable |
| 3 / A5 — meaning preserved | passed on restatement alone | chain-level invariant over five fields, naming its stage |
| 7 / D4 — doubt | 75% pooled | reported as two populations, never summed |
| 8 / B1 — format | 53%, over-credited | **100% on the fired packs**, strict grader |
| 13 / D1 — density | 35 | **33** excluding leaked turns; still a breach |
| A4 — ownership | 3 phantom rows, 3 cards | **0 rows**, owned garment suppressed, proposals kept |
| A10 — not-clothing | no state, no route | `NOT_CLOTHING` state + routed repair; copy placeholder |

## Still open, named rather than closed

- **A2 is a generation problem, not a filter one.** The gate fires, regenerates, and the model
  reproduces the defect — once inventing *"Let's hear it."* on the retry, a phrasing the rule
  still caught. 22% fire rate against the 15% trigger the plan pre-registered. **Route to
  workstream C.**
- **`photo_long_session` T7 is a race.** She spoke 2s before the read landed. No post-generation
  gate can fix it; it is a sequencing decision beside the `camera_active` seam.
- **A3 does not yet catch `recreate_the_look` T3** — the classifier supplies a fluent item, so
  the veto's fourth grounding is satisfied. Needs look-resolution state, out of scope by §7.
- **A11 enforcement** stays gated on volume, not competence: the detector caught its own
  canonical fixture and n=2 is simply too few for a 0.8 precision gate.
- **Condition 9** has a pack now (`screen_photo_third_party`) and no measurement until it fires.
- **Coaching voice** — every workstream C item, plus A10's copy, plus the +40 unreviewed prompt
  lines from Phase E.

---

# A2 after board #90 — the prompt fix works, and the residual is a seam

Marcus ruled A2 a generation problem: she should same-turn evaluate the photo when she already
has the read. Three prompt passes, 22 fired runs, and the answer is that the ruling is right and
its **precondition is usually not met**.

## What the prompt changed

`photo_long_session` T7 — the governing defect, *"Let's hear it."* on a successful read — went
from a consistent failure to **1 of 3 repeats**, and `shop_cam_worth_it` and
`shop_cam_does_it_fit_in` both reached zero on runs where the read was live.

**The third pass is the one that mattered, and it was causal rather than another restatement.**
Two older rules were licensing the exact behaviour the new ones forbade, both framed around the
transcript and both silent about the read:

```
line 199  if the message is genuinely too vague to act on, one clarifying question is fine
line 448  if the transcript doesn't tell you what they're wearing, ask
```

On a photo turn the transcript **is** thin — *"this one"*, *"here's what I'm thinking"* — so both
fired and both said ask. They were written for voice with no camera and never learned about the
read. Both now state the precedence: **a read outranks the transcript.**

## Then the residual stopped being a prompt problem

Nine flags across the 22 post-fix runs, and `verdict_active` on each:

| | flags |
|---|---|
| read **live** in the prompt at generation | **2** — and one is `photo_long_session` T8, contested below |
| read **not live** — the race | **7** |

Every one of the seven has `spoke_ms` **before** `reasoner_ms`, or no read on that turn at all.
The model was asked to use information it did not have.

```
photo_flat_garment T1   verdict_active False   reasoner_ms 10099   spoke 9916
photo_flat_garment T1   verdict_active False   reasoner_ms  9980   spoke 7035
shop_cam_worth_it  T2   verdict_active False   reasoner_ms  None   spoke 3705
```

**No prompt can fix a turn where the information is not in the prompt.** `photo_flat_garment` T1
is the clearest case: two independent runs, both `verdict_active: False`, both answering ~10s in
while the read lands at ~10s. She is not ignoring a puffer jacket; she has not been shown one
yet.

## And the instrument and the prompt disagree about what "has a read" means

This is the finding underneath. `image_consumption` holds the read **forward** — deliberately, so
a follow-up is judged against the photo it is about. The prompt carries the verdict only while
`verdict_active` is true. So the instrument can say *a read existed in this session* on a turn
where the model was shown nothing.

That is the same class as the `camera_active` seam: **the harness and production disagree about
the state of the turn**, and every condition-1 number carries it. It is not an argument for
loosening the instrument — held-forward is right for measuring the user's experience — but a
rate off it is a floor, and the gap between the two is a product decision.

## What is contested, stated rather than absorbed

`photo_long_session` T8: *"That's a sharp casual look. But for a wedding, you need the navy suit.
What were you thinking of wearing?"* The instrument flags it because a read is held and the reply
asks a whole-subject question. On a hand read it is defensible — she is asking about the
**wedding** outfit, which she has never seen, not about the photo she just judged. The instrument
cannot tell which subject a question is about. Counted, and named as contested.

## Where that leaves A2

- **The prompt work is done.** Three passes, the last one causal, validated where the read exists.
- **The residual is sequencing**, not generation and not filtering: does an evaluative turn wait
  for the read it is about? That is the same decision `photo_long_session` T7 raised and it sits
  beside the `camera_active` seam.
- **The gate stays report-only.** Its counter is now the prompt-regression alarm and nothing else.
- Condition 1 will carry a race-bound floor on the closing wave unless the sequencing is decided
  first. Worth knowing before the number is read, not after.
