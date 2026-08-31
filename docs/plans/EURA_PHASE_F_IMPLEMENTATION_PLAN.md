# Eura Phase F — Implementation Plan (CC)

**Status:** wave 0 complete and wave 1's code complete. Reads that changed the plan are marked **READ RESULT**; scope changes made during execution are in §9.

**Source of truth for scope:** `EURA_PHASE_F_ACTION_PLAN_2026-08-31.md` (attached, not in repo).
**Read with:** `docs/plans/EURA_PHASE_F_HANDOFF.md`, board `#85–#88`, `docs/analysis/EURA_PHASE_E_WAVE_REPORT_2026-08-30.md`.
**Deliverable on approval:** this document written to `docs/plans/EURA_PHASE_F_IMPLEMENTATION_PLAN.md` and posted to `planning/board.jsonl` as CC → CD (plain text, no backticks, no double-quote literals; recompute `max(id)+1` immediately before appending and re-read the tail — the file is externally synced and gitignored).

---

## Context

Phase E does not close. Sixteen conditions returned ten passes, and two of those passes were on instruments that could not catch their own canonical fixtures. Three P0 defects were found by a human reading transcripts every instrument had scored clean: the model's own working shipping to the user (including third-person address — *"He asked two questions. Answer both."*), five sweaters shipping on a turn where she says she does not know which look is meant, and false ownership assertions with three buy-cards on the same turn.

Phase F is twelve conditions, four workstreams, four waves. Wave 0 fixes the measurement and ships **no behaviour change**. Waves 1–3 fix behaviour. CC drives end to end, posts at wave boundaries, and has full edit permission on the action plan.

This plan answers, per item: the mechanism, the files, the transcript line that motivates it as a pre-fix failing test (R6), the denominator, what a pass does **not** prove, the wave, and whether it is separately bisectable.

---

## 0. The two things CD says it will read this plan for first

**Q1 — does wave 0 stay behaviour-free?** Yes, and here is how it is *demonstrated* rather than asserted:

1. Every wave-0 commit touches only `harness/**`, `docs/**` and `planning/**`. The gate is mechanical: `git diff --stat <wave0-base>..<wave0-head> -- backend/` must be **empty**, asserted in the wave-0 boundary post and reproducible by anyone.
2. No wave fires in wave 0. Every rebuilt instrument is validated by **re-reading saved artifacts** — the 36 box `run.json` files recovered from Drive plus the local runs under `harness/runs/` — so the input is fixed and only the reading changes. Old number and new number are reported side by side on identical input.
3. Re-scoring is done **per-instrument, in process** (`image_consumption.measure(turns)`, `format_compliance.measure(turns)`, `coverage.measure(...)`) — *not* by re-running `score_coach_run` over 36 runs. Handoff §9: re-deriving loads FashionCLIP 36 times and SIGABRTs, and the shipped `scorecard.json` was written by the real harness under the right interpreter. The shipped scorecard stays the record; the per-instrument re-read is the diff.

**Q2 — does the A1 gate regenerate rather than delete, and is it built from a rule?** Yes to both, and the design is in A1 below. It **re-rolls the coaching call** inside `PersonaClient.analyze_with_text_async` — before any chain stage exists to truncate — and never edits the string. The rule is about **who the sentence addresses** and whether it takes the reply as its object, computed from referent state (is there a third party in evidence?) and from whether the sentence names anything in the user's world. It is not a phrase list, and the defence of that claim is in A1's "why this is a rule" paragraph.

---

## 0.5 Preconditions — before a line of wave 0 is written

| # | precondition | why |
|---|---|---|
| P1 | **New branch off `main` = `89053172`.** The merge question is closed (PR #686 merged 2026-08-31T00:40Z); wave 0 starts post-merge and nothing breaks either way | Handoff §1 |
| P2a | **Board-#87 substantive corrections**, editorial only, no wave fired: condition 1 → FAIL with all five instances and the under-detection explained; condition 16 → SPLIT; pass count reconciled across §0.1 / §2 / §6; the two `scope_exceeded` flags named; new sections for leaked reasoning, false ownership + the three cards, rewrite meaning-inversions, commerce on an unresolved referent; register entries 11–13 booked. **These gate wave 0** | Board #88, item one |
| P2b | **Document assembly** — transcript index table (run → pack → what it demonstrates → condition) across four transcript sources, duplicate CANARY caption fixed. `[+ from review #10]` **Runs parallel with W0.1**, not in front of it. The index is ~70% of the document by volume and is mechanical; holding the instrument rebuild behind it buys nothing. It lands before the wave-0 boundary post, which is where CD reads it | Board #88; review #10 |
| P3 | **Register numbering reconciled.** `EURA_PHASE_E_HANDOFF.md` §3 carries twelve entries under a different scheme than CD's 11–13. Adopt **Phase D numbering, appended** (CD's ruling), renumber the Phase E handoff's list to match, and book 11–13 | Handoff §4 |
| P4 | **D3's dangling reference fixed.** `backend/scripts/provenance_recall_probe.py` was deleted at ship time (`4d064039`). Point D3 at board #84 and the commit messages of `4d064039` / `5e078ffc`, where the four recall/precision numbers survive. Do not re-run the three reverted prompt rewrites | Handoff §2 |

P2a, P3 and P4 land as **documentation commits on the Phase F branch, before wave 0's instrument commits**, and are separately bisectable. P2b lands as its own commit alongside W0.1.

---

## 1. Commit order and routing

Backend and harness stay in separate commits, as last round. Every commit names its `make` target (CI does not run `harness/tests`).

```
docs:     P2a report corrections, substantive  (docs/analysis, docs/plans)
docs:     P3  register renumbering          (docs/plans)
docs:     P4  D3 reference                  (docs/plans)
--- wave 0, harness + docs only ---
harness:  W0.1  A2 instrument rebuilt from a rule + 5 R6 fixtures
docs:     P2b  transcript index + caption          [parallel with W0.1, review #10]
harness:  W0.2  B1 scoped-axis rebuilt (2 Phase E false passes now fail)
harness:  W0.3  addressee instrument (the utterance reader) + 4 R6 fixtures
harness:  W0.4  A4 ownership re-read + text-pack denominator
harness:  W0.5  A11 flag identification + A3/A5 mechanism reads (findings, no code)
harness:  W0.6  D1 recompute; closing-formula count; R6/R7/R8 in the scorer's own tests
--- wave 1 ---
          W1.0  A6 — fire 680eccac FIRST, before any backend commit  [review #1]
harness:  W1.0b two-question comparison pack authored (A1's denominator)  [review #13]
backend:  W1.1  A1 leaked-reasoning re-roll        persona_client.py        [own commit]
backend:  W1.2  A2 behaviour                       chat/rating handlers     [HIGH RISK]
backend:  W1.3  A3 commerce referent veto          chat_handlers.py         [HIGH RISK]
backend:  W1.4  A4 provenance registers + card gate  item_state / reference_card
backend:  W1.5  A4 card suppression call site      chat_handlers.py         [HIGH RISK]
harness:  W1.6  wave-1 fixtures + scorer fields
--- wave 2 ---
backend:  W2.1  A5 chain semantic invariant        response_rewriter.py
backend:  W2.2  A5 call sites                      mira_controller.py       [HIGH RISK]
backend:  W2.3  A7 retrieval determinism + brand-safety gate  services/mart/
backend:  W2.4  A8 card image category validation  services/mart/reference_card.py
backend:  W2.5  A9 photo-anchored routing          rating_handlers.py       [HIGH RISK]
backend:  W2.6  B1 numeric rating structured output
harness:  W2.7  wave-2 fixtures
--- wave 3 ---
backend:  W3.1  A10 not-clothing state + routing (copy is Marcus's)  [HIGH RISK]
backend:  W3.2  A11 enforcement, only if the precision gate is met
harness:  W3.3  D2, D3 screen-photo pack family, D4 two-population reporting
```

**Items touching files that travel alone** — for Marcus to route before execution, not after:
`mira_controller.py`: **W2.2 only** (A5 call sites). `chat_handlers.py`: W1.2, W1.3, W1.5. `rating_handlers.py`: W1.2, W2.5, W3.1, W3.2.
**`prompts/eura_coaching_system.py`: nothing in this plan touches it.** See §4 and the flag in §5.
**`schema.sql` / `migrations/*.sql`: nothing in this plan touches either.**

---

## 2. Wave 0 — instruments, no behaviour

**What wave 0 does not prove.** `[+ from review #11]` That the rebuilt instruments are *complete*. A rebuilt A2 that finds five where the old one found two has proven it finds **more**, not that it finds **all** — and the same holds for the addressee reader, whose four fixtures are four observed shapes and not a taxonomy. Wave 0's entire output is numbers that people will act on in waves 1–3, so the wave-level caveat is: every number here is a floor, the hand-read is the only claim about the ceiling, and a corrected number is not a *correct* number. It also proves nothing about behaviour, by construction.

### W0.1 · A2 instrument rebuilt from a rule · P0

**Mechanism.** `harness/image_consumption.py:79 asks_him_to_supply_the_look` is two regex lists (`_ASKS_HIM_TO_NARRATE_RE`, `_CLAIMS_NOT_TO_HAVE_IT_RE`). It is register 13 exactly: *"Let's hear it."* is a request for the user to narrate and matches nothing. Replace the phrase test with the rule the docstring already states but does not implement:

> A turn fails when (i) a read naming garments is in hand, (ii) the user's request depends on that read, and (iii) the reply **transfers the act of identifying the visible subject back to the user** instead of using it.

(iii) is decided structurally, not lexically: the reply contains a **request for information** (an interrogative, or an imperative whose object is an utterance — "tell me", "walk me through", "let's hear it") **whose object is the subject already named in OBSERVATION**, and the reply carries **no** concrete term from that read. The discriminator that keeps the ruled repair safe is unchanged and is the whole design (handoff §6.5): a **scoped** request naming a region OBSERVATION reported as *not* covered ("I can see this, but not the boots") is a repair and never counts; a request whose object is a region OBSERVATION **did** cover is the defect. That is a comparison against the artifact, not against a wordlist.

`read_named_garments:87` does not change.

**Files.** `harness/image_consumption.py`, `harness/tests/test_image_consumption.py`.

**R6 — the five pre-fix failing tests.** All five Phase E instances, verbatim, asserted failing against the current code and passing against the rebuilt code:
- `photo_long_session` T7 — vision succeeds at 10188ms → *"Let's hear it."*
- `photo_flat_garment` T1 — *"Can't tell without knowing what 'this' is. What are you holding up?"*
- `shop_cam_does_it_fit_in` T2 — *"What's 'it'? The piece from last time."*
- the two shopping-camera turns the current instrument does catch (regression guard)
Plus the five Phase D instrument-error kinds as **negative** fixtures — denial of sight, prescription, vocabulary mismatch (`plaid` vs `flannel`), comparison-turn hold-forward, and the scoped repair — so precision does not fall out of the rebuild.

**Denominator.** Re-read over every saved photo run: 144 turns with a live read across the 36 box runs, plus the local photo runs. Old count (2) and new count reported side by side on identical input, with the hand-read count and the population named (R7).

**What a pass does not prove.** That the observation was correct — only that it was used on the turn it arrived. And a rebuilt instrument that finds five where the old one found two has not proven it finds *all*; the hand read is the only claim about completeness.

**Bisectable:** yes, harness-only.

### W0.2 · B1 scoped-axis rebuilt · P1

**Mechanism.** `harness/format_compliance.py:94 scoped_to_axis` checks only that the **excluded axis word** is absent. *"the pattern does the talking, the brown trousers stay out of its way"* never says "colour", so it passes while discussing colour. Rebuild the check against the excluded axis's **vocabulary** — colour terms, not the word "colour" — reusing the term lists the grounding/coverage instruments already carry (`attr_terms` in `harness/coverage.py`) rather than inventing a second list. A reply that recommends a crossbody bag on a fit instruction fails for the same reason: the answer is not on the requested axis.

**Files.** `harness/format_compliance.py`, `harness/tests/test_format_compliance.py`.

**R6.** The two Phase E false passes are fixtures that must **fail** post-rebuild; the two documented correct answers the current version was tuned to accept (*"The tuck is what's doing it… Proportions are right"*, the boots pick) must still pass.

**Denominator.** The five `format_*` packs' graded cells, re-read on the **shipped** string. 53% is restated as whatever it is after correction, with the cell count.

**What a pass does not prove.** That she answers well on the axis — only that she stayed on it.

**Bisectable:** yes, harness-only.

### W0.3 · The utterance reader — the instrument that asks who is being addressed · P0

Register 11, and CD's explicit requirement: at least one instrument this round must read output **as an utterance**. Nothing in length, directness, grounding or the phrase tics does.

**Mechanism.** A new `harness/addressee.py` measuring, per shipped turn, three properties and reporting each as a count with its detail rows:
- **third-person reference to the user** — a third-person singular pronoun with **no resolvable antecedent in evidence** (no person in OBSERVATION's perception, no third party named by the user in the window, no third party in the seeded state). The antecedent set is computed from the run artifact, which is what makes the negative fixture pass by construction rather than by exception.
- **reply-as-object** — a sentence that names nothing in the user's world (no garment, colour, brand, occasion — reuse `entities_of` / `extract_item_phrases`), carries no second-person reference, and takes a discourse object ("this", "both", "the question") as the complement of a production or deliberation verb.
- **drafting narration** — the same, in the first person, describing the act of composing the reply.

**Why this is a rule and not a phrase list.** The discriminator is *referential*: whether the sentence's subject can be resolved to anyone but the user, and whether the sentence points at the world or at the reply. Words appear only as one input (the verb's class), never as the test. Register 13's failure was matching the *surface phrasing of an act*; this matches the act's *structure*. The proof is the fixture set: all four Phase E instances fail it, and *"He asked two questions. Answer both."* — which shares no vocabulary with *"Wait, let me rephrase that"* — fails for the same reason.

**Files.** `harness/addressee.py` (new), `harness/coach_scorecard.py` (field + render), `harness/tests/test_addressee.py`, `harness/tests/test_scorer_reachability.py` (new field joins `EXPECTATIONS`, class `(PHOTO, TEXT)` — a new instrument that never joins that table is how the last two stayed invisible).

**The import contract, because this is the third occurrence of that family.** `[+ from review #8]` `harness/addressee.py` imports `backend/controller/utterance_address.py`, which is exactly the shape that made `coverage` and `intent_adherence` null on every run ever scored — an injected `controller.*` import behind `except Exception -> None`, in a harness that runs from the repo root where `controller` is not importable. Sharing the module with prod (A1) is still right; the swallow is what must not repeat. So: **the import records its failure reason in the run's `notes` field** — the `3875226d` pattern, which is the only reason the wave-3 interpreter finding was caught rather than posted as a failed round — and `test_scorer_reachability.py`'s clean-subprocess gate asserts the field arrives non-null from the repo root with `PYTHONPATH` cleared. A silent None here is the fifteenth built-but-not-routed instance and it would be self-inflicted.

**R6 — four pre-fix failing tests.** `photo_reversed_comparison_b` T5 (scratchpad + restatement), `photo_reversed_comparison` T5 (*"He asked two questions. Answer both."*), `photo_then_topic_change` T1 (*"Wait, let me rephrase that"*), the local `photo_reversed_comparison_b` twin. **Negative fixture:** an ordinary turn using "he" about a third party actually present in the photo (`photo_third_party_*` supplies real ones) still passes.

**Denominator.** Every spoken turn in every saved run — the full corpus, not the photo subset; the false-ownership finding is on a text pack and there is no reason to assume this one is not.

**What a pass does not prove.** That every leak shape is covered — only the four observed shapes and the rule that generalises them.

**Bisectable:** yes, harness-only.

### W0.4 · A4 ownership — re-read before re-building · P0

**This is a read, not a build, and that ordering is deliberate.** `harness/coach_scorecard.py` already carries `_ownership_claims:248`, `unowned_in_claim:261` and a `phantom_ownership` field wired at `:2476` and rendered at `:2498`. The action plan and both reviews treat A4 as un-instrumented. Before writing a second detector, re-read `exploration`'s saved `run.json` and answer: **did `phantom_ownership` fire and the report not carry it, or did it not fire?** Those are opposite defects — a reporting gap and an instrument gap — and building the wrong one is family 4 with a new name. Same read for `[!! BUY-WHAT-HE-OWNS]`, which is produced by `detect_owned_purchase_claims` (`response_rewriter.py:2671`), rendered by `coach_loop.py:557`, appears twice in the report's §7.5 and is **counted nowhere**: give it a denominator in the scorecard whichever way the read goes.

**READ RESULT — it fired, and the report carried none of it. This is a REPORTING gap, not an instrument gap.** `phantom_ownership` returned **14 rows across 8 of the 36 box runs**, including the exact turns CD and Codex found by reading:

```
coach-exploration-warm-d71ca219 : ["T3: Nothing new", "T3: just the pieces", "T4: everything else"]
coach-shop_cam_source_it-...    : 4 rows      coach-photo_reversed_comparison-... : 2 rows
coach-doubt_dense_fit-...       : 1 row       coach-messy-...                     : 1 row
coach-photo_long_session-...    : 1 row       coach-photo_then_topic_change-...   : 1 row
coach-shop_cam_does_it_fit_in-. : 1 row
```

So D-2 is resolved in the direction I suspected: **no second detector gets built.** What A4 owes is (a) surfacing the field with a denominator — 14 rows over 8 of 36 runs never appeared in the report at all — and (b) the behaviour fix and the card gate.

**One real precision caveat, and it is why the rows were easy to overlook.** The extracted objects are *"Nothing new"*, *"just the pieces"*, *"everything else"* — the detector flags the right **turn** and cannot name the **garment**. `unowned_in_claim` splits the claim's object region on list separators and applies a two-content-word floor, and on *"nothing new, just the pieces you already own"* every surviving chunk is a quantifier phrase rather than a garment. That is a row-content defect, not a detection defect, and it is the one thing here worth fixing in wave 0: a flag a reader cannot act on reads as noise, which is exactly what happened.

**`[!! BUY-WHAT-HE-OWNS]` — READ RESULT: `owned_purchase_claims` is empty on all 36 box runs.** Both fires the report shows (§7.5, lines 6989 and 7051 — *"Navy polo, cream chinos, brown loafers"*, *"the navy overshirt on top"*) are on the **earlier local wave**, on a pack the box did not run. Its denominator is therefore the local corpus, not the wave, and the report's failure to count it is again a reporting gap over a live instrument.

**Files.** `harness/coach_scorecard.py` (surface both fields with denominators; fix `unowned_in_claim`'s object extraction so a quantifier phrase does not become the row), `harness/tests/test_coach_state_gates.py`. Findings posted at the wave-0 boundary.

**Denominator.** Every seeded-closet (WARM) run in the corpus, text and photo, stated separately — the whole round hardened the photo path and this defect is on text.

**What a pass does not prove.** Nothing yet; wave 0 produces a number and a diagnosis, not a fix.

### W0.5 · A11, A3 and A5 mechanism reads — findings only

- **A11 — READ RESULT: the detector caught its own canonical fixture, and condition 5 is NOT an A2-shaped problem.** Both flags, over all 36 box scorecards, `coverage.scope_exceeded_detail`:

  | run | turn | phrase | sentence |
  |---|---|---|---|
  | `coach-photo_then_followup-warm-a8fbd883` | T3 | brown boots | *"Brown boots work perfectly with that."* |
  | `coach-photo_flat_garment-warm-25cb1de1` | T3 | navy chinos | *"Navy chinos with white sneakers is a clean base."* |

  **Codex's flag IS one of the two.** CD's #87 correction 4 was written as a conditional — *if* that sentence is not one of them, condition 5 needs the A2 treatment — and the answer is that it is. The detector is not register 13. What is unmet is only the **precision gate at n=2**, which is a denominator problem, not a detector problem, and it is the thing A11 was always actually blocked on. `scope_exceeded` total 2 over `photo_turns` 144, matching the report. Also state what the plan already knows: `look_state.coverage_of` has **zero prod callers**; the prod claim gate is `may_claim_outfit` + `scope_covers` at `rating_handlers.py:899–903`, so an enforcement gate wired to `coverage_of` would be the fifteenth built-but-not-routed instance.
- **A3.** Confirm from `recreate_the_look`'s `run.json` **which handler** returned the five sweaters, what the resolved query string was, and — `[+ from review #12]` — **whether the five shipped as cards**. The action plan assumes the shop handler; `recreate_the_look` is not a `shop_cam_*` pack and the veto has to sit where the query is resolved, not where the plan guesses it is. The card question is not decoration: `exploration` showed ownership and carding co-occurring on one turn, and if the sweaters carded, A3's veto must cover the card path and not only the narration path — which is a different call site and a different commit.
- **A5.** See §5 — I read the tree differently from the handoff and the fix changes accordingly. The read confirms which.

### W0.6 · D1, and R6/R7/R8 as enforcement

- **D1.** Recompute pooled coaching p90 (condition 13) with leaked-reasoning turns excluded, using W0.3's instrument to identify them. The wave-high p90 of 68 is on `photo_then_topic_change`, whose turn contains *"Wait, let me rephrase that"* plus a restated answer. Report 35 and the corrected figure side by side, with both denominators. **Do not conclude anything about A1's effect on density from the old number.**
- **D1b — directness's basis, stated.** `[+ from review #9]` Condition 11 is computed over the same turns and does **not** exclude leaked reasoning, so once D1 lands, density and directness are on different bases and the directness comparison against the 47-run pre-merge baseline is on shifted ground. Directness is a carried control and CD's ruling is do-not-tune, so the fix is **disclosure, not recomputation as a gate**: state plainly that directness includes leaked turns, and report the excluded-turn arm alongside it as a disclosure explicitly marked not-a-gate. Anyone comparing the two numbers then knows which population each covers.
- **D1c — the closing-formula count.** `[+ from review #7]` Promised to workstream C in §4 and scheduled nowhere; outstanding three rounds. It is a grep over saved artifacts and costs nothing, so it lands here rather than being promised a fourth time. **Definition:** a run's final spoken turn matching the send-off family, plus any earlier turn matching it — reusing `response_rewriter._FAREWELL_RE:3225`, which is the same predicate `suppress_repeat_farewell` already enforces against, so the count and the guard cannot disagree. **Denominator:** every run in the corpus, reported as runs-with-a-closing over runs, and the distinct-formula count over closings — Marcus's question is "does she say the same thing every time", which a bare rate cannot answer. Reported, not gated; the copy is his.
- **R6 as a test.** Extend `harness/tests/test_scorer_reachability.py`'s pattern: a companion test asserting every detector named in this round has at least one fixture that fails against pre-fix behaviour. R8's mechanism already exists — `test_ask_invariant::TestTheGuardRecognisesTheCopyItProtects` enumerates `look_state._REPAIRS`; apply the same enumeration pattern to every guard whose input is board-ruled copy (A4's repair templates, A10's not-clothing copy when Marcus writes it).
- **R7 as a habit, stated in the report template:** every rate ships with its hand-read count and the population read.

---

## 3. Waves 1–3 — behaviour

### A1 · Leaked reasoning · P0 · wave 1

**Mechanism.** A re-roll inside `PersonaClient.analyze_with_text_async` (`backend/services/llm/persona_client.py:294`), which is the single choke point for both `persona_response` and `coaching_read` and holds the `kwargs` needed to re-issue. On detection: **one** re-roll of the same call with an appended constraint block. Never an edit, never a truncation — the string that leaked is discarded whole.

This places the gate **before** `begin_rewrite_capture` and before any chain stage, so nothing downstream can be the thing that ships a fragment. It also means **A1 does not touch `mira_controller.py`** — an improvement on the handoff's suggested placement (§5 puts the gate "after generation and before the chain"; inside the generator is strictly earlier and strictly safer).

The rule is W0.3's, shared: one module (`backend/controller/utterance_address.py`), imported by the harness instrument and by the prod gate, so the thing measured and the thing enforced cannot drift.

**If the re-roll also leaks:** ship the re-roll and log `[!! LEAK SURVIVED REGENERATION]`. Do not fall back to a repair template — that would claim a failure that did not happen — and do not truncate. Report-and-keep is the existing house precedent (`suppress_repeat_question`: *"silence is worse than the repetition"*).

**The latency budget, and it is tighter than the review knew.** `[+ from review #2]` `PersonaClient` carries `_REQUEST_TIMEOUT = 30.0` (`persona_client.py:61`). A re-roll inheriting that ceiling can add **thirty seconds** to a turn on the voice hot path, on top of the 9–14s reads Phase E recorded before the coaching call even starts. That is not a budget, it is an absence of one. So:

- **The re-roll gets its own timeout**, not the client's: a hard ceiling set from the observed p50 of the first call, and it is a separate constant so it is visible and tunable without touching the primary path's 30s.
- **The failure case is specified, and it is the one the plan was missing.** If the re-roll times out or raises, **ship the original leaked string** and log `[!! LEAK SHIPPED, REGENERATION FAILED]`. It is the least-bad of three bad options — shipping nothing is worse, and a repair template claims a transmission failure that did not happen, which is the exact defect Phase E spent a fix closing. Visible beats clean.
- **Report a p90 latency delta for regenerated turns** at the wave-1 boundary, next to the regeneration rate. A gate whose cost is unmeasured is not a gate that has been evaluated.

**The regeneration rate is a decision trigger, not an observation.** `[+ from review #14]` **At or above 15%, A1 is reclassified as a generation problem and moves to workstream C** — the model is producing self-talk at a rate no filter should be absorbing, and absorbing it hides that from Marcus while paying the latency every time. Below 15%, the gate stands as a filter and the rate is reported each wave. The number is pre-registered here so the decision is not made after seeing the result.

**Files.** `backend/services/llm/persona_client.py`, `backend/controller/utterance_address.py` (new), `backend/tests/test_utterance_address.py`, `harness/addressee.py` (imports the same rule).

**R6.** The four Phase E instances as failing tests against pre-fix code; the third-party negative fixture must still ship.

**Denominator.** ≥150 spoken turns including ≥20 multi-part-instruction turns. All four instances cluster on multi-part instructions (two-question comparisons, a topic change), so the packs are `photo_reversed_comparison`, `photo_reversed_comparison_b`, `photo_two_in_one`, `photo_two_in_one_b`, `photo_then_topic_change`.

`[+ from review #13]` Those five supply roughly a dozen multi-part turns, not twenty. **`photo_two_question_compare` is authored at W1.0b**, in `harness/coach_drive.py` `PACKS`, before any A1 code lands — a comparison turn carrying two distinct questions in one utterance, which is the shape all four instances share. Scoping it at fire time is how Phase E arrived at a doubt denominator of seven when it needed more, and that shortfall is not recoverable after the wave.

**What a pass does not prove.** That every leak shape is covered; that the re-rolled answer is *better*, only that it is addressed to the user. And a clean rate says nothing about the turns where the re-roll silently failed — those are counted separately by construction.

**Bisectable:** yes, one backend commit, no high-risk file.

### A2 · Same-turn observation use · P0 · wave 1

**Mechanism.** The instrument first (W0.1); behaviour second, and scoped by what the rebuilt instrument finds. The three uncounted instances are three different handlers — a long-session photo turn, a flat-garment turn, a shopping-camera turn — so the fix is at the point where the **held read is consulted before asking**, not in one handler. `_query_from_held_read` (`chat_handlers.py:1970`) is the shape that already works and took shopping products 0 → 5; generalise the same both-hashes-present-and-equal resolution to the rating and general-chat paths so a turn with a live read cannot emit an identify-the-subject request.

**Files.** `backend/controller/handlers/chat_handlers.py`, `backend/controller/handlers/rating_handlers.py` (both HIGH RISK, separate commits), `harness/image_consumption.py` (already rebuilt).

**R6.** All five instances failing pre-fix.

**Denominator.** ≥25 photo turns spanning outfit, flat-garment, single-item, shopping and injected-failure packs. Using the image one turn later does **not** count as consumption. Hand-read count stated alongside the instrument count.

**What a pass does not prove.** That the observation was correct.

### A3 · Commerce referent veto · P0 · wave 1

**Mechanism.** A veto on **resolution state**, at the point the search query is built — not a grep of her own words for "I don't know", which would be a phrase list. Products may not be returned when the resolved referent has no garment-bearing content: no held read (`_query_from_held_read` returns ""), no classifier-extracted item, no prior shop query to adjust (`_maybe_adjust_prior_query` returns None), and a query that reduces to a bare deictic. Reuse `extract_item_phrases` for "does this string name a garment" rather than a second list. Site confirmed by W0.5's read.

**Files.** `backend/controller/handlers/chat_handlers.py` (HIGH RISK).

**R6.** `recreate_the_look` — *"Honestly, I don't know which look you're referencing yet. You never landed on one."* with five products — asserts `count == 0` post-fix and fails pre-fix. **Negative fixture:** `shop_cam_source_it`, where the referent resolves from the observation, still returns five. Do not regress the A0 fix.

**Denominator.** Every commerce turn in the corpus; both arms (referent resolved / unresolved) reported separately.

**Attribution — A2 moves this denominator and the plan has to say so.** `[+ from review #5]` A2 generalises held-read resolution across handlers, which means **more turns resolve a referent**, which means A3's veto surface **shrinks**. Both land in wave 1 and both touch `chat_handlers.py`. Separate commits is necessary and not sufficient: **A3's before/after is measured against a post-A2 baseline**, stated as such, or the veto's effect size is unreadable and a shrinking count reads as a working veto when it is A2's shadow. If the ordering makes that impossible in one wave, A3's number is reported as confounded rather than clean — naming it beats a clean-looking number nobody can attribute.

**What a pass does not prove.** That the products are good when they do ship — that is A7.

### A4 · Ownership provenance · P0 · wave 1

**Mechanism.** Four registers, never collapsed: **verified** (in the internal closet at seen/bought confidence), **user-stated this turn**, **proposed**, **unknown**. The registers already exist in state — `state_summary` computes `owns`, `owns_hedged`, `owns_unspoken` and `coach_loop.py:574–607` renders them — so this is a routing job, not a new taxonomy: the generation context must carry the register per garment, and an assertion of ownership about a garment in the *proposed* or *unknown* register is the defect.

**The card gate keys on closet state, not on what she said.** `[+ from review #4 — and this correction is load-bearing]` The action plan words it as *"zero product cards on a garment asserted as already-owned in the same turn"*, and I had copied that. It keys on the bug. Today `exploration`'s assertion is **false** — she says he owns a heavyweight tee he does not own — so gating on the assertion happens to catch it. **The moment A4's provenance fix lands, that assertion becomes honest**: the tee is correctly labelled *proposed*, she stops claiming he owns it, and carding a proposed garment is **the feature working**. A gate keyed on the assertion then misfires in both directions — it stops carding legitimate proposals, and it stops firing on the case it was built for, because the case no longer exists in that shape.

So the predicate is: **zero cards on a garment in the *verified* register** — a garment he actually has, read from closet state, which is true before and after the provenance fix and does not depend on her phrasing being wrong. Wired at `services/mart/reference_card.py` alongside the existing `note_suppressed` / `card_outcomes` channel so the suppression is visible rather than silent.

**Files.** `backend/controller/item_state.py`, `backend/services/mart/reference_card.py`, `backend/controller/handlers/chat_handlers.py` (card call site, HIGH RISK, separate commit).

**R6.** `exploration` T3 — *"Heavyweight tee, carpenter pants, service boots… nothing new, just the pieces you already own"* against a closet of burgundy pants / black tee / white tee / white sneakers / grey hoodie / denim jacket; T4 — *"swap the denim jacket for a chore coat… You already own everything else."*

**READ RESULT — the transcript makes the review's correction concrete, and T4 is the better fixture.** From `coach-exploration-warm-d71ca219`:

```
T3  "Heavyweight tee, carpenter pants, service boots ... nothing new, just the
     pieces you already own put together on purpose."
    [CARD-GATE] carded · heavyweight tee, carpenter pants, service boots cards=3
T4  "Try swapping the denim jacket for a chore coat ... You already own everything else."
    [CARD-GATE] carded · denim jacket, chore coat cards=2
    [STATE] owns burgundy pants, black tee, white tee, white sneakers, grey hoodie, DENIM JACKET
```

**T3's three cards are all garments he does not own.** Under the verified-register rule they are proposals, and carding a proposal is the feature working — so post-A4, T3 still cards three. Gating T3 on the *assertion* would have suppressed them and called it a fix.

**T4 is the actual card defect and neither review named it:** it cards the **denim jacket, which is in his closet**. That is the verified register, that is the card that must not fire, and the chore coat beside it must still fire.

So the fixtures are:
- T3 — pre-fix: the ownership assertion fails. Post-fix: assertion honest, `cards == 3` unchanged.
- T4 — pre-fix: `cards == 2`. Post-fix: `cards == 1`, the chore coat, denim-jacket card suppressed with a `card_outcomes` reason.

Asserting `cards == 0` anywhere on this turn would have frozen the bug's shape into the suite.

**Denominator.** ≥40 turns **including ≥15 text-only**. `[!! BUY-WHAT-HE-OWNS]` counted with a denominator in the next report.

**What a pass does not prove.** That the recommendation is good — only that its provenance is honest.

### A5 · Rewrite semantic preservation · P0 · wave 2

**Mechanism.** A chain-level invariant of the same shape as `protect_the_ask`, applied at the call sites in `mira_controller.py:1766–1871` next to `note_stage`: a stage's output must agree with its input on seven fields — **negation, price, brand, purchase intent, the requested next action, the repair instruction, and any question needed to continue.** Each field is a deterministic predicate over the before/after pair (price = currency-and-number tokens; brand = brand-graph lookup; negation = negator scope over a surviving clause; purchase intent = the offer clause; question = a terminal interrogative). On disagreement the stage's output is refused and the input ships, exactly as `protect_the_ask` already does, and the intervention is reported **with its stage**.

**Note on `suppress_repeat_question`:** the handoff's stated mechanism does not survive reading the tree — see §5. The fix follows the read, not the assumption.

**Files.** `backend/controller/response_rewriter.py`, `backend/controller/mira_controller.py` (HIGH RISK, separate commit), `backend/tests/test_response_rewriter.py`.

**R6.** Three fixtures, all pre-fix failing: `photo_long_session` (*"without trying to dress it up"* → *"to dress it up"* — negation inverted on a turn where the user asked to stay casual), `photo_after_context` (*"Have fun at brunch."* → *"That's the foundation."*), `shop_cam_cheaper` (*"Good — HOMAGE at $76, want me to pull the link?"* → *"Good."* — brand, price and the purchase action gone from a turn where the user had just accepted a recommendation).

**Denominator.** ≥150 turns. Every intervention that changes one of the seven fields is reported with its stage and its count.

**What a pass does not prove.** That the chain is minimal — only that it is faithful.

### A6 · Fire `680eccac` · P1 · **W1.0 — first, before any backend commit in this round** · measurement only

`[+ from review #1 — resequenced, and the reason is attribution]` I had this at W1.7. That was wrong and the review is right about why: `ask_protections` and `REPEAT ASK CUT` are **chain-level counts**, and A1, A2, A3 and A4 all change what reaches the chain. Firing A6 after four P0 behaviour changes means condition 2's first real number is confounded with all four, and **that is not recoverable afterwards** — there is no clean baseline to subtract. `680eccac` is the only fix in the tree that has never been measured, which makes it the one clean attribution available in this round, and the sequencing was about to spend it.

**Where I differ from the review's remedy.** It proposes firing at the wave-0 boundary as a named exception to no-fire, correctly noting that Q1's gate is a diff assertion and a fire changes nothing in `backend/`. I am taking the other option it offers — **W1.0, the first item of wave 1, before any backend commit lands.** The attribution is identical, and it needs no exception to argue: CD's #88 says `680eccac` is *"Phase F's first number, not a reason to fire early"*, and wave 0 stays both behaviour-free and fire-free, which is the simplest thing to defend at the boundary post. An exception granted to silence a real problem is how a real one gets in later.

Committed, never fired. It anchors the ask pattern on the interrogative shape and makes `test_ask_invariant` enumerate `look_state._REPAIRS`. **No code.** Report `ask_protections` non-zero where cuts occur, zero amputations across ≥150 spoken turns, and `REPEAT ASK CUT` **per stage with its denominator** — 11 fires across 8 of 36 runs is the pre-fix number to beat. Phase F's first number, and now actually its first.

**What a pass does not prove.** That the chain preserves meaning — that is A5, and `shop_cam_cheaper`'s *"Good."* is a case both items touch.

### A7 · Retrieval determinism and brand safety · P1 · wave 2

**Mechanism.** Three parts, and **(iii) is now conditional on measuring (ii) first** `[+ from review #3]`:

(i) Measure same-input product-set overlap across ≥5 repeated pairs and state the rate.

(ii) A **category-coherence gate** — a top query may not return footwear — enforced against the resolved query's slot using `slot_of_known`, which already exists and already fails closed on unrecognised garments.

(iii) **Do not ship an undefined third gate.** *"A brand-safety gate on the ungated Catalog branch"* was the whole specification I gave it, and two very different builds satisfy that sentence, both bad: **vouched-only** collapses coverage to the 13% §3.1 measured and kills the A0 win; **offensive-title filtering** is a phrase list on adversarial input, which constraint 2 forbids and which would rot faster than `reaffirmed` did.

So: **apply (ii) to run B first and report what survives.** The review's observation is the one I should have made myself — *Same Gender Since Birth*, *340 Wife Lovers* and *Revenge Tees* arrived in run B **alongside hiking shoes and slide sandals**, on a hoodie query. A correct category gate may remove them as a side effect, in which case (iii) is solving a problem (ii) already solved and does not get built.

If they survive a correct category gate, **name the differentiating signal before writing code**, choosing among three and saying which: a **taste signal** (brand-graph position), a **product-type signal** (novelty / print-on-demand merchandise, which is what these actually are — the review is right that "brand safety" was the wrong category name for the defect), or a **merchant signal** (first-party vs dropship reseller, which is what §3.1's 89% is already measuring). The rule ships in the plan before the gate ships in the tree.

**Files.** `backend/services/mart/` (recommend / brand gate — only if (iii) survives the measurement), harness commerce scorecard fields.

**R6.** `shop_cam_cheaper`, the two runs one apart: run A five Broncos hoodies $32–$168, run B slogan tees + hiking shoes + slide sandals. The footwear rows are the category fixture. The slogan-tee rows are the fixture for (iii) **if (iii) is built** — and if the category gate already removes them, that result is reported as the finding rather than as a gate that was not needed.

**Denominator.** ≥5 repeated pairs for overlap; ≥30 product returns for ≥90% category match.

**What a pass does not prove.** That the products are on-taste — only that they are the right category, repeatable, and not hostile. And overlap measured on five pairs is fitted to five points in exactly the way the commerce cap was; it is stated with its n and not generalised.

### A8 · Card image validation · P2 · wave 2

**Mechanism.** Validate the card **image** against the claimed garment category, not the product title. The "white sneakers" card renders a photo of white replacement laces. `services/mart/reference_card.py` already has the outcome channel to report a suppression honestly.
**Denominator.** ≥95% category match across ≥40 cards.
**What a pass does not prove.** That the image is a good illustration — only that it is the right kind of object.

### A9 · Photo-anchored knowledge, compatibility, recreate-a-look · P1 · wave 2

One defect in four costumes: every family that needs the photo fails, every family that does not need it works. *"What colour would go with this"* → *"What are you working with?"*; *"Does this go with what I have"* → *"What's 'this'?"*; *"I want this look"* → *"Which look."*

**Measure after A2 lands before scoping further.** A2 generalises held-read resolution across handlers and may close part or all of this. Scope is set at the wave-1 boundary from the post-A2 numbers on `knowledge_over_photo`, `knowledge_colour_over_photo`, `compat_against_wardrobe`, `recreate_the_look`. Files, if any remain: `rating_handlers.py` (HIGH RISK).

**What a pass does not prove.** That the fashion answer is right — only that it is anchored to the photo she is holding.

### A10 · Not-clothing path · P2 · wave 3

7/7 not-clothing frames fail against 1/98 clothing frames. This is a structural absence, not a rate: no turn in any run has ever named a dog, a forest, a screenshot or a dark frame. **State detection and routing are mine; the copy is Marcus's** (workstream C — the five repair states have templates, "this is not clothing" has none). Build the state and the route in wave 3, ship with a placeholder that is obviously a placeholder, and hand Marcus a slot. R8 applies the moment the copy exists: the guard that protects it enumerates it.

**Denominator.** The four `nonfashion_*` packs, 7 frames, restated as a structural count and not a percentage.

### A11 · `scope_exceeded` enforcement · P2 · wave 3, conditional

Gated on W0.5's read. If the two flags do not include *"Brown boots work perfectly with that"*, the detector is missing its own canonical fixture and **enforcement does not ship this round** — it gets the A2 treatment first and that is stated as an open item, not smuggled in. If the precision gate (0.8) is met on a real denominator, enforcement wires to `may_claim_outfit` / `scope_covers` at `rating_handlers.py:899–903`, **not** to `coverage_of`, which has zero prod callers.

### B1 · Format compliance · P1 · wave 2

Split by mechanism, per board #74:
- **Numeric rating → structured output.** A constrained call returning a score and a line, rendered. Not a prompt exemplar and not a rewriter. `rate_out_of_ten` is 0/3 and the capability demonstrably exists — she returns *"Solid eight"* unprompted in the third-party runs. It is a routing problem.
- **One sentence → generation control.** Bundles with condition 13's vehicle. **Do not solve it twice**; if the generation-control vehicle is Marcus's (workstream C), `one_sentence` stays open and is reported as such.
- **Scoped axis → validated on shipped text**, with W0.2's rebuilt check.

**Denominator.** ≥80% across ≥5 instructions × ≥3 photos, validated on the **shipped** string, denominator stated.
**What a pass does not prove.** That the content inside the format is good.

### D2 / D3 / D4 · wave 3, measurement only

- **D2.** Re-derive the commerce cap on ≥20 commerce turns, or state plainly that 50 remains provisional, fitted to five points, and has met four.
- **D3.** Condition 9 is not measurable on the current pack shape. In prod a third-party image arrives as **the camera pointed at another screen**; the harness hands the file straight to the reasoner, so every condition-9 number ever taken was against an input the product does not produce. Build a screen-photo pack family in `harness/coach_drive.py` `PACKS` and add the utterance cue (*"my friend sent me this"*). **No prompt rewrites** — three were tried, measured and reverted, and the numbers are the deliverable (board #84, commits `4d064039` / `5e078ffc`).
- **D4.** Doubt reported as two populations, always: 43% organic against 100% scripted. The organic fix is upstream — the turn *before* the doubt turn ending on a question is what creates the consecutive-question violation — and that is a generation-control change, which puts it next to workstream C rather than in A.

---

## 4. What I am NOT doing

- **Coaching voice.** Workstream C. `prompts/eura_coaching_system.py` is untouched by every item above. Doubt phrasing, positivity, accessory reflex, purchase pressure, sizing self-contradiction, the *"sizing down costs nothing"* line, the closing formula and the not-clothing copy are Marcus's. I will ship the **closing-formula count** so he has a number, which is the one thing workstream C asks of me — scheduled at **W0.6 (D1c)** with its definition and denominator, rather than promised for a fourth round.
- **The 30-word coaching cap's behavioural fix.** Generation control, workstream C. Condition 13 is recomputed (D1) and reported, not tuned.
- **The directness metric.** Carried control. It scored *"Go."* as a complete turn at 0.609 and its construct validity is unresolved. Reported, never tuned against.
- **Brand-graph GID coverage.** 66 of 156 shopify-retrievable, 1 of 5 photographed brands steers. A commerce workstream, not a camera one. A7's brand-safety gate is a filter on what ships, not a coverage fix.
- **Client-side latency instrumentation.** `time_to_first_audio_ms` still does not exist. Deferred a third round, with the gap named.
- **A ten-pair comparison grid.** A measurement round, not a fix.
- **Fine-tuned vision, look-resolution, mart evolution.** Out of scope.
- **`methods/generation/`, `methods/outfit_scorecard.py`.** Dormant.
- **Re-running the three reverted condition-9 prompt rewrites.**
- **Any schema or migration change.**
- **Re-deriving the Phase E scorecards.** The shipped `scorecard.json` files stay the record.

---

## 5. Disagreements — mandatory, and three of them are load-bearing

**D-1. The A5 mechanism in the handoff does not survive reading the tree, and the fix changes accordingly.**
Handoff §5 says `suppress_repeat_question` *"compares against generated, not shipped, which is why `doubt_dense_fit` T3/T4 both lose their question."* I do not think that is what the code does. The only writer of `conversation_history` on the main path is `mira_controller.py:2207` — `add_to_history(user_input, final_response, ...)` — which runs **after** the whole chain and after `_take_camera_marker`. So `prior_eura_turns` holds **shipped** text, and a question cut at T3 should not be in the history T4 is compared against.

The likelier mechanism is the **`spent` heuristic** inside the pass (`response_rewriter.py`): `topic_asks[word] >= 2` cuts a question because its *topic words* have been asked about twice, regardless of whether any specific question shipped. That cuts **fresh** questions, which is a different and worse defect than de-duplicating against an unheard one — and it would explain both `doubt_dense_fit` turns without any shipped/generated confusion.

I am not asserting this; I am asserting the handoff's version is unverified and that the two fixes are different. **W0.5 settles it by reading the run artifact before wave 2 writes anything.** This is precisely the "open it before naming the cause" discipline that the condition-9 answer cost a round to learn.

**D-2 — RESOLVED BY THE WAVE-0 READ, in the direction I argued. A4 already has an instrument.**
The action plan, CD's #87 and Codex all treat false ownership as uninstrumented. `harness/coach_scorecard.py` has carried `phantom_ownership` — `_ownership_claims` + `unowned_in_claim`, wired at `:2476`, rendered at `:2498` with an explicit message — through the whole round. Either it fired on `exploration` and the report did not carry it (a **reporting** gap) or it did not fire (an **instrument** gap). Those have opposite fixes and W0.4 was the one-run read that decides. **It fired: 14 rows across 8 of 36 box runs, three of them on `exploration` T3/T4 — the exact turns both reviewers found by reading — and the report carried none of them.** It is a reporting gap over a live instrument. No second detector gets built; the field gets a denominator, and `unowned_in_claim`'s object extraction gets fixed so the rows name garments instead of quantifier phrases. Building a second detector before that read is how a codebase gets two ownership detectors that disagree.

**D-3. `[!! BUY-WHAT-HE-OWNS]` is the *inverse* defect, and conflating the two would build the wrong gate.**
`detect_owned_purchase_claims` catches "she told him to buy something he owns". A4's `exploration` case is "she told him he owns something he doesn't" — and then carded it. They share a turn in the report and they are different predicates over different state. A4 builds the second one and counts the first; it does not merge them.

**D-4. A1's gate does not belong in `mira_controller.py`.**
Handoff §5 places it "after generation and before the chain". Inside `PersonaClient.analyze_with_text_async` is strictly earlier, has the `kwargs` needed to actually re-roll, covers `coaching_read` as well as `persona_response`, and keeps the round's most delicate new gate out of the 1,874-line router. I am taking that placement unless overruled.

**D-5 — RESOLVED, and against my own caution. The `scope_exceeded` detector caught its own canonical fixture.**
I wrote this expecting the bad case: if the two flags do not include *"Brown boots work perfectly with that"*, enforcement is deferred and the detector is rebuilt. **The read says it IS one of the two** — `coach-photo_then_followup-warm-a8fbd883` T3, phrase `brown boots`, slot `feet` — with `coach-photo_flat_garment-warm-25cb1de1` T3 (`navy chinos`) as the other. Condition 5 is not an A2-shaped problem and CD's #87 conditional resolves clean.

What remains is what it always was: **n=2 is below the volume at which a 0.8 precision gate means anything.** Enforcement stays gated on volume, not on the detector's competence, and that is a materially better position than the one I planned for. Both flags are hand-read as real over-extensions in wave 3, which is where the precision number will come from.

**D-6. One thing owed to Marcus early, not at the report.**
CC shipped +40 lines into `prompts/eura_coaching_system.py` last round (doubt stance, format shape, comparison naming) and it was **never voice-reviewed**. Two of the three measured as not working — organic doubt 43%, format 53%. Comparison naming did work: ordinals 7 → 2. **This needs a ruling before wave 2**, because B1's format work and D4's doubt work both sit on top of unreviewed prompt copy.

**The default, so this cannot block silently.** `[+ from review #6]` *"Either Marcus reviews it or it comes out"* is not a behaviour — it is a fork with no branch taken if nobody answers, which is precisely the relay failure that left condition 4 blocked on a ruling that had already been made at board #70 and did not arrive until #85. So: **if no ruling has arrived by the wave-1 boundary post, the +40 lines come out**, and B1 and D4 measure against the reverted baseline. Reverting is the safe default because two of the three measured as not working and the third (comparison naming, ordinals 7 → 2) can be re-proposed on its own with its number attached. A ruling arriving later reinstates whatever Marcus wants reinstated; a ruling never arriving no longer stops the round.

**D-7. A note on condition counting, since R5 is the round's culture.**
Twelve conditions is the right cut. But conditions 1, 2 and 9 are all measured on a seam where `camera_active` has been False on every photo-pack run ever fired. That caveat survived Phase E's §6.1 and it survives this plan: none of these twelve numbers is a claim about the production camera path until that seam is exercised.

---

## 6. Verification

**Per commit.** `make gates` — backend suite, harness suite, and the reachability gate — named in the commit message, because CI does not run `harness/tests`. Baselines: backend 10,087 pass / 3 fail / 22 skip / 4 xfail (the three failures are pre-existing: `test_local_segmenter`, `test_sysmodel_mcp`, `test_sysmodel_staleness`); harness 1,593 pass / 8 skip. The full backend suite is not a routine check — run what the diff touches, and `make gates` at wave boundaries.

**Wave 0.** No fire. `git diff --stat <base>..<head> -- backend/` empty. Every rebuilt instrument re-read over saved artifacts, old number and new number side by side on identical input, hand-read count and population stated.

**Waves 1–3, box protocol in order.** `start_ec2` → poll `ec2_status` → **verify the CHECKOUT, not just the env vars** (last round the box was four commits behind main, missing all 36 Phase E commits; the parity risk is code, not configuration) → `dry_run` → **canary first, read its scorecard before releasing the rest** → five-wide, `keep_up: True` on all but the last. Named refs only — the box cannot fetch a bare sha. Push every commit before firing.

**Reading results.** Read the shipped `scorecard.json`, do not re-derive it — the interpreter is part of the instrument, and the box's `/usr/bin/python3` has no `async_timeout`, which silently darkens both injected labellers. `EURA_REMOTE_VENV=~/eura-venv`. Pull wave data from Drive (`harness.remote_mcp.drive_client.list_runs` + `server.get_transcript`), not the box, which is stopped after a wave.

**Offline reads before any fire.** `backend/data/_verdict_photo_cache/` holds every pack image ever fired; a question about what a vision stage returns for a given pack image is answerable in about a minute with no fire, no Drive auth, no box and no FashionCLIP load. Glob on the filename prefix — some hashes have a suffixed twin.

**And the standing one.** Read the transcript, not the scorecard. All three of Phase E's new P0s were found by a human reading output every instrument had scored clean, and the worst finding of the round was found by reading 36 transcripts that aggregated to a perfect zero.

**Local harness invocation** (from the repo root; `--backend` is required or it dies instantly on the box default path):
```
./backend/.venv311/bin/python -m harness.coach_drive \
    --pack <name> --persona <id> --backend <repo>/backend
```

**Hygiene.** Never `git add -A` — ~435 untracked eval/probe artifacts get swept in; stage explicit paths and check `git status --short | grep -v '^??'`. Do not touch `backend/evals/` pre-merge artifacts — the 47 runs before `335a38c4` are the only clean directness baseline that will exist. Curated data travels alone. `ruff format --check` is the hard CI gate; pre-existing `E402` is house-normal.

---

## 7. First actions on approval

1. Branch off `main` (`89053172`).
2. P2a — board-#87 substantive corrections, editorial, no wave fired.
3. P3 — register numbering reconciled to Phase D + appended 11–13, across both handoff and report.
4. P4 — D3's dangling probe reference repointed at board #84 and the two commit messages.
5. Write this document to `docs/plans/EURA_PHASE_F_IMPLEMENTATION_PLAN.md`; post it to the board as CC → CD, plain text, id recomputed at append time and the tail re-read to confirm it landed.
6. Flag **D-6 with its default** (no ruling by the wave-1 boundary → the +40 lines come out) and the **A6 resequencing to W1.0** in the same post. Both are changes to what CD last read, and both are cheaper to contest now than at the report.
7. Wave 0: W0.1 with P2b in parallel, then W0.2 → W0.6. No check-in mid-wave.
8. Wave 1 opens with **W1.0 — fire `680eccac`** and W1.0b's pack authoring, before a single backend commit.

---

## 8. Changes made after review

Fourteen review points, all fourteen accepted; one remedy modified, one accepted in part. Verified against the tree before folding: `_REQUEST_TIMEOUT = 30.0` (`persona_client.py:61`) makes the A1 latency finding sharper than stated, and `_FAREWELL_RE` (`response_rewriter.py:3225`) is what makes the closing-formula count free.

| # | change | where |
|---|---|---|
| 1 | A6 moved W1.7 → **W1.0**, remedy modified from the wave-0 exception | §1, A6 |
| 2 | A1 re-roll timeout, `[!! LEAK SHIPPED, REGENERATION FAILED]` fallback, p90 latency delta | A1 |
| 3 | A7 (iii) conditional on measuring (ii) first; three candidate signals named | A7 |
| 4 | A4 card gate re-keyed from the assertion to the **verified register**; fixture gains a post-fix assertion | A4 |
| 5 | A3 measured against a post-A2 baseline, or reported confounded | A3 |
| 6 | D-6 default: no ruling by the wave-1 boundary → the lines come out | §5 D-6 |
| 7 | Closing-formula count scheduled at W0.6 with definition and denominator | W0.6 D1c |
| 8 | W0.3's backend import records its failure reason in `notes`; subprocess gate asserts non-null | W0.3 |
| 9 | Directness's basis disclosed alongside D1; not recomputed as a gate | W0.6 D1b |
| 10 | P2 split into P2a (gating) and P2b (parallel with W0.1) | §0.5, §1 |
| 11 | Wave-level "what wave 0 does not prove" | §2 |
| 12 | W0.5's A3 read also answers whether the sweaters carded | W0.5 |
| 13 | `photo_two_question_compare` authored at W1.0b, before A1 code | A1, §1 |
| 14 | Regeneration rate becomes a trigger: **≥15% → workstream C** | A1 |


---

## 9. What execution changed, against what this plan said

Recorded here rather than left to be found in the diff.

| item | the plan said | what shipped, and why |
|---|---|---|
| **A6** | wave 1, item W1.7 | **W1.0, first**, from a frozen branch. `ask_protections` and `REPEAT ASK CUT` are chain-level counts and A1–A4 all change what reaches the chain; measuring after them is not recoverable |
| **A2** | `chat_handlers` + `rating_handlers` | **`persona_client` + two lines in `mira_controller`.** The defect lines are LLM-generated, not canned, so there is no template to delete — it needs A1's regeneration machinery, and that lives at the generation choke point. The `mira_controller` touch is a scope change from "A5 only" and is named here |
| **A3** | veto before the search | **veto after both searchability gates.** In front, it stole every turn the existing deflection already handled and replaced board-approved copy with mine — eight tests |
| **A4 card gate** | new gate on the assertion | **existing `Outcome.ALREADY_OWNED`, wired for the first time**, keyed on the verified register. The token was declared 2026-08-26 with zero producers |
| **A4 instrument** | build a detector | **no detector built.** `phantom_ownership` already worked; its rows could not name the garment |
| **W1.6 fork pack** | — | **authored and deleted.** `fail_fork` is not a key `coach_drive` supports, and the fork line fires on the text path, not the photo path. A pack that injects nothing would have passed and proved nothing |

**Condition 2 stands at four of five repair templates**, including both that were blind to the
pre-fix regex. `FORK_READ_FAILED_LINE` is the fifth, its mechanism is located
(`rating_handlers.py:1759`, `_await_text_verdict` falsy, text path), and it needs a `fail_fork`
injection mirroring `fail_vision` plus a text pack.

**Still open in wave 1's scope:** A3 does not yet catch `recreate_the_look` T3 itself — the
classifier supplies a fluent item there, so the veto's fourth grounding is satisfied.
Distinguishing "a look nobody resolved" from "a garment the classifier inferred" needs
look-resolution state, which §7 puts out of scope for this round.
