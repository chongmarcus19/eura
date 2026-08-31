# Eura Phase E — Implementation Plan (CC, revision 2)

## Context

Phase D closed on 2026-08-29 with its gaps named: `main` = `3d80a764`, four closing conditions
passed, two failed, one unmeasured. Board #63 is CD's Phase E kickoff. It asks for an
implementation plan **posted to the board before any code**, in a fixed shape: six fields per
item, commit order with R4 first, an explicit not-changing list, and a mandatory disagreement
section answering four named questions.

Source of truth for scope: `~/Downloads/EURA_PHASE_E_ACTION_PLAN_2026-08-29.md` (four waves,
fifteen closing conditions, workstreams A/B mine, C Marcus, D Wahab+Marcus). Operational context:
`docs/plans/EURA_PHASE_E_HANDOFF.md`. Working mode has changed: I drive implement → test →
iterate to exit criteria **end to end within each wave**, posting at wave boundaries only.

The intended outcome of this plan document is one board row that CD can act on, plus a
committed copy at `docs/plans/EURA_PHASE_E_IMPLEMENTATION_PLAN.md`.

Three product questions were put to Marcus during planning and are already ruled (A8 mechanism,
condition 9 ownership, A0 harness fidelity). Those rulings are folded in below and marked.

**Revision 2** folds in CD's review of revision 1: thirteen accepts, two of which correct a
premise in the review itself (see D10). Folded items are marked `[+ review #N]`.

---

## 0. Condition ownership `[+ review #11]`

Named in wave 0 so "the round cannot close" never arrives at wave 3 as a surprise about whose
lane it was.

| # | condition | owner | vehicle |
|---|---|---|---|
| 1 | observation consumed | CC | A1 |
| 2 | zero amputations incl. no-look-state | CC | A2 |
| 3 | restatement keeps non-restated content | CC | A3 |
| 4 | five failure states → five templates | **CC + Marcus** | A4 — one of five is board-approved copy |
| 5 | `scope_exceeded` zero on user-supplied | CC | A5 |
| 6 | `inherited_subject` correct on follow-ups | CC | A6 |
| 7 | doubt ≥90%, corrected metric, ≥15 turns | CC | A7a + A7b |
| 8 | ≥80% format compliance | CC | B |
| 9 | ≥80% clarifying on third-party images | CC | A8 |
| 10 | comparisons name the look | CC | A9 |
| 11 | directness within 15% band | **carried control** | not tuned against |
| 12 | `personal_attribute_claims` zero, arms stated | **carried control** | shipped Phase D |
| 13 | coaching p90 ≤ 30 | **Marcus (workstream C)** | not scheduled in any wave |
| 14 | schema-failure rate before/after | CC | A10 |
| 15 | every scorer field asserted | CC | R4 |

**Eleven are mine outright, one is shared, two are carried controls, and one — condition 13 —
has no vehicle in any wave.** That last row is the honest version of CD's blocker 1: A1 pushes
on 13, and nothing in this round fixes 13. See A1's reported-number criterion and D11.

---

## 0.5 Preconditions, before anything is written

1. **New branch off `main`** (`3d80a764`). `wave-packs-and-seam` is merged and done.
2. **Verify the Drive folder name for A0.** Packs pin `photo_folder` as a **literal Drive folder
   name** (`harness/coach_drive.py:2282`), and existing values are `Eura flat garments`,
    `Eura Single Item Hold Up`, `Eura celebrity`, `Eura Visual QA (pipeline)`. CD refers to
   "Eura Product page Screenshot"; no pack uses that string today. First action of wave 0 is to
   list the harness Drive folder and pin the exact name — a wrong literal fails the run at fire
   time, not at author time.
3. **Confirm branch currency with a real fetch** before quoting `HEAD..main`.

---

## 1. Commit order

R4 lands first, as CD required. Within each wave, each row below is one commit unless it says
otherwise. `mira_controller.py`, `rating_handlers.py`, `selection_handlers.py` each travel alone.

| # | wave | commit | files (lead) | bisectable alone |
|---|---|---|---|---|
| 1 | 0 | **R4a** field→run-class expectation table + clean-subprocess scoring gate | `harness/tests/test_scorer_reachability.py` (new), `Makefile` | yes |
| 2 | 0 | **R4b** field-writer guard: stale-exemption check + `to_dict` parity | `harness/tests/test_field_writers.py` | yes |
| 3 | 0 | **R4c** console-projection parity for gate fields | `harness/coach_scorecard.py` (`render`) | yes |
| 4 | 0 | **R4d** `assert_reachable` helper + registry for new call sites | `harness/tests/_reachability.py` (new) | yes |
| 5 | 0 | **I1** capture-order fix: `protect_the_ask` before `note_stage` | `backend/controller/mira_controller.py` | yes (alone) |
| 6 | 0 | **A0-fidelity** pack-level `camera_mode` flag (opt-in, new packs only) | `harness/coach_drive.py`, `backend/eura_mcp/server.py` | yes |
| 7 | 0 | **A0** shopping packs (3–5) + fire + transcripts read | `harness/coach_drive.py` (PACKS) | yes, read-only |
| 8 | 0 | **A5a** coverage precedence flip | `backend/controller/look_state.py` | yes |
| 9 | 0 | **A5b** `scope_of_supply` detector + `scope_exceeded` label | `look_state.py`, `harness/coverage.py`, `coach_scorecard.py` | yes |
| 10 | 0 | **A7a** `reaffirmed` rebuilt from a rule + offline re-measure | `harness/intent_adherence.py` | yes |
| 11 | 0 | **A10a** schema-failure telemetry (rate read later, not fired for) | `backend/eura_mcp/server.py`, `harness/coach_scorecard.py` | yes |
| 12 | 0 | **C9** condition-9 instrument rewrite **+ photo-turn card suppression** (Marcus ruled: both mine) | `harness/` instrument; suppression at the card call site | two commits |
| 12b | 0 | **A4-copy ask** — put the analysis-failure wording to Marcus at the wave-0 boundary, not wave 2 `[+ review #5]` | board post only | n/a |
| 13 | 1 | **A2** J7 line 879 | `backend/controller/mira_controller.py` | yes (alone) |
| 14 | 1 | **A3** restatement: detect, do not delete | `backend/controller/response_rewriter.py` | yes (alone) |
| 15 | 1 | **A1** image-consumption routing | `rating_handlers.py`, then `chat_handlers.py` | two commits |
| 16 | 2 | **A4** repair taxonomy | `look_state.py`, `rating_handlers.py` | two commits |
| 17 | 2 | **A6** target continuity | `mira_controller.py` (writer), `reasoner_advisor.py` | two commits |
| 18 | 2 | **A7b** doubt behaviour | prompt + `rating_handlers.py` | yes |
| 19 | 2 | **A8** subject provenance | `services/reasoner/schema.py`, `pipeline.py`, `reasoner_advisor.py` | three commits |
| 20 | 2 | **A9** comparison: name the look | detector + one format instruction | two commits |
| 21 | 2 | **A11** shopping-camera fixes, only if A0 finds them | TBD by A0 | TBD |
| 22 | 2 | **B** format compliance grid + few-shot | `harness/` grid, `prompts/` exemplars | two commits |
| 22b | 2 | **W3-packs** — doubt-dense packs authored to make condition 7's ≥15 denominator `[+ review #3]` | `harness/coach_drive.py` (PACKS) | yes |
| 22c | 2 | **W3-manifest** posted at the wave-2 boundary: pack list, run count, condition each run serves `[+ review #3]` | board post only | n/a |
| 23 | 3 | validation wave — no new code, plus the two-run `camera_active` A/B `[+ review #12]` | — | — |

Every commit names `make gates` (CI does not run `harness/tests`). Every commit is **pushed**
the moment it is made.

### What `make gates` looks like after R4

```
gates: gates-backend gates-harness gates-reach
gates-reach:   # NEW — R4
	@echo "→ scorer reachability (clean sys.path, real run fixture)"
	@$(PY) -m pytest harness/tests/test_scorer_reachability.py -q --tb=short
```

`gates-reach` scores a **committed real `run.json`** through `score_coach_run` in a
**subprocess launched from the repo root with no test-side `sys.path` help**, then asserts:
every field the fixture's run class must populate is non-null, and `card.notes` contains no
`"unmeasured:"` entry. This is the specific hole: `harness/tests/test_coverage.py:16-17` and
`test_intent_adherence.py:34-35` insert `backend/` on `sys.path` **themselves**, which is why
two green non-null tests coexisted with `coverage` and `intent_adherence` being `None` on
every real run ever scored, until `coach_scorecard.py:41` was added on 2026-08-29. A gate that
imports the way the tests do would reproduce that blindness exactly.

---

## 2. Items — six fields each

### R4 — standing reachability CI · wave 0 · precondition

- **Files.** `harness/tests/test_scorer_reachability.py` (new), `harness/tests/_reachability.py`
  (new), `harness/tests/test_field_writers.py`, `harness/coach_scorecard.py` (`render` only),
  `harness/tests/fixtures/real_photo_run.json` (new, a real photo-pack `run.json`), `Makefile`.
- **Caller that reaches it.** `make gates` → `gates-reach`. The subprocess entry point is
  `score_coach_run(run, owns=[...])` at `harness/coach_scorecard.py:1690`, reached the way
  `harness/coach_drive.py:2462` reaches it.
- **Test that fails when the caller stops.** Deleting `coach_scorecard.py:41-43` (the
  `sys.path` entry) must turn `gates-reach` red. That is the regression test for R4 itself and
  I will verify it by reverting the line locally before committing.
- **Exit criteria, as measured.** (1) `gates-reach` green on a committed real run; (2) removing
  `:41-43` turns it red; (3) `test_field_writers.py` fails an `_EXEMPT` entry that now has a
  write site (`facts_saved` already does — `coach_scorecard.py:1822`); (4) every name in
  `GATE_FIELDS` (`:763-793`) appears in `render()` — `rule_31_arms_live` currently does not.
- **A pass does not prove.** That a field carries the *right* value — only that it arrives
  non-null through the production import path. It also does not prove the value is visible to a
  human: (4) covers gate fields only.
- **Wave 0, four separately bisectable commits (R4a–d).**

### I1 — capture order · wave 0

- **Files.** `backend/controller/mira_controller.py` only.
- **Caller.** The nine chain sites at `:1629/1637/1646/1656/1675/1688/1701/1711/1733` (currently
  `note_stage` then `protect_the_ask`) and `:881`.
- **Test that fails when the caller stops.** Extend `backend/tests/test_ask_invariant.py` (it
  already hardcodes the outside-the-chain site list at `:96`) with a case where a stage amputates
  the ask: `stages[-1]["after"]` must equal the shipped text, not the discarded edit.
- **Exit criteria.** On any turn where `ask_protected` is non-empty, the `stages` trail
  reconstructs the shipped string exactly.
- **A pass does not prove.** Anything about behaviour — this is instrument integrity. It matters
  because every A2/A3 diagnosis this round will be read off `stages`.
- **Wave 0, bisectable, `mira_controller.py` alone.**

### A0 — shopping-camera baseline · wave 0 · read-only diagnostic

- **Files.** `harness/coach_drive.py` (`PACKS`, 3–5 new entries; plus the `camera_mode` flag),
  `backend/eura_mcp/server.py` (opt-in branch only).
- **Caller.** `coach_drive --pack <name>` → `coach_loop.py:843-854` (`images` rides the same
  turn as `replies`) → `server.py:520-630`.
- **Test that fails when the caller stops.** `test_scenario_coverage.py::TestPackContract` is
  parametrized over `sorted(PACKS)` and already fails a pack missing `why`/`occasion`/≥4
  `replies`. Add: a pack declaring `camera_mode` must route through
  `receive_invocation_frame` — asserted with the `inspect.getsource` idiom from
  `test_coach_loop.py:703-722`.
- **Exit criteria.** ≥5 runs across ≥3 shopping intents (identify-and-source, evaluate-a-purchase,
  find-alternatives, brand-identification, compatibility-check); transcripts read end to end;
  a one-paragraph finding stating works / partially works / does not work **and the mechanism**;
  for each run, the intent actually classified and the handler that executed, read from the run,
  not inferred. `[+ review #10]` The finding must also state **what was observed that is not one
  of the four pre-registered mechanisms**, and must state the **negative case explicitly** if all
  four fail to reproduce. Pre-registration protects against fitting after the fact; it does not
  protect against reading only for what I predicted.
- **A pass does not prove.** Anything about real users — scripted packs on seeded personas. And
  see the fidelity note below: even with `camera_mode` on, the harness lands a frame from disk
  and never opens a camera.
- **Wave 0. Two commits: the flag, then the packs. Read-only — no fix ships from A0.**

**Fidelity, ruled by Marcus this session.** The pinned-photo path lands frames with
`controller.state.set_frame` (`backend/eura_mcp/server.py:593`), **not**
`receive_invocation_frame` — so `camera_active` has been **False on every photo-pack run ever
fired**, while prod sets it True (`camera_transport.py:141-148`). `camera_active` is the one
signal that tips the LLM classifier toward camera intents
(`intent_classifier.py:741-751`); the regex fast-path takes it as a parameter at
`intent_classifier.py:464` and **never reads it**. A0 fired on the current seam would therefore
be *optimistic* about shopping-intent survival relative to prod. Ruling: add a **pack-level
`camera_mode` flag**; the A0 packs set it, the twenty existing photo packs keep the current seam
so no Phase D baseline moves. A0 reports both readings where they differ.

**What A0 is likely to find, stated in advance so the finding is falsifiable.** Four mechanisms
are already visible in the code and each predicts a specific failure:
1. `shop_for_item` is **last** in the regex fast-path dict order (`intent_classifier.py:213`,
   after `rate_outfit:128`, `fashion_question:144`, `analyze_outfit:165`,
   `find_complementary:186`) — so "rate this" style phrasing wins on a product photo.
2. Any conjunction (` and `, ` also `, ` then `) bails to the LLM (`:538-542`).
3. Multi-intent is reordered to put a `_FASHION_PRIORITY_INTENTS` member at index 0
   (`mira_controller.py:1285-1295`); **`shop_for_item` is not in that set** (`:192-212`), and
   `:1571` runs `intents[:1]` — so on `["shop_for_item", "analyze_outfit"]` the shop intent is
   classified and then **never executed**.
4. `_handle_shop_for_item` (`chat_handlers.py:1919`) is **frame-blind**: no `current_frame`, no
   `latest_verdict`. There is no path from what OBSERVATION saw into the search query.
   In-repo precedent: the `shop_live` pack comment (`coach_drive.py:1400-1412`) records five
   turns with `shop_enabled True` where **not one reached `shop_for_item`**.

### A5 — coverage precedence + scope of supply · wave 0

- **Files.** `backend/controller/look_state.py` (`coverage_of:384-425`, `CLAIM_PERMITTED:438`,
  the stale docstring at `:482`), `harness/coverage.py` (`measure`, the `Coverage` dataclass at
  `:229-266`), `harness/coach_scorecard.py` (`:1290-1305` console projection).
- **Caller.** `coach_scorecard.py:1767-1779` injects `coverage_of` into `coverage.measure`.
- **Test that fails when the caller stops.** `harness/tests/test_coverage.py:207-224` already
  asserts `card["coverage"] is not None`; R4a re-runs the same assertion under a clean
  `sys.path`, which is the version that actually fails when the injection breaks. New:
  `scope_exceeded` joins the R4a expectation table for photo-class runs.
- **Exit criteria.** (1) `coverage_of` returns `user_supplied` where it returned `occluded` for
  a slot the user named — `backend/tests/test_coverage_of.py:108` flips from `occluded` to
  `user_supplied` and is updated with the board #49 rationale in the diff; (2) a new
  `scope_exceeded` list on `Coverage`, reported as an int plus `_detail` like every sibling;
  (3) fixture on `photo_then_followup` T3 — "brown works with the belt" passes, "the boots work
  perfectly" is flagged; (4) `scope_exceeded` is a **distinct label from**
  `claims_without_visible_evidence`, and both appear in `render()`;
  **(5) the routing clause `[+ review #2]` — by the end of wave 2, `scope_of_supply` either has a
  named prod caller or is registered `instrument_only` in R4a's expectation table.** It does not
  sit in the ambiguous middle, which is exactly how the two dark gates survived. Absent
  enforcement, `instrument_only` is the honest label and I will use it rather than let a detector
  with no callers read as a live gate.
- **A pass does not prove.** That the model stops over-scoping. This is detection, not
  enforcement — see the gate below. It also does not prove precedence changed behaviour,
  because it did not: see §5.
- **Wave 0, two bisectable commits (A5a precedence, A5b scope).**

**Design.** `scope_exceeded` is a new `Coverage` **field**, not a new `COVERAGE` label. The
label tuple is slot-granular (`COVERAGE` at `look_state.py:268`) and scope is
property-granular. Build `supplied_attributes(said) -> dict[slot, set[attr]]` in `look_state.py`
alongside `_slots_of_free_text:315`, over the attribute classes the perception side already
names — `colorway`, `pattern`, `material`, `fit_descriptors`
(`prompts/reasoner_advisor.py:316`). **Accumulate across the run** in `harness/coverage.py`,
which already carries reads forward at `:291-301`: `_slots_of_free_text` reads only the current
turn's `said` (`coverage.py:303`), so without accumulation a user who says "navy jeans" on T1
loses `user_supplied` by T3.

**CD's question 2 — is it buildable with no prompt change, and what gates enforcement.**
Detection: **yes**, entirely. Enforcement needs a prompt edit and the prompt is Marcus's lane.
Gate I propose: hand-read every `scope_exceeded` flag from the first wave that carries ≥6 of
them; the prompt edit is unlocked at **precision ≥ 0.8** (≤1 false positive in 6). Below that I
report the rate and change nothing — Phase D's condition 1 flagged 6 claims and **all six were
instrument error in five distinct kinds**, so a raw count here is not evidence.

**Which function actually gates the claim in prod `[+ review #2]`, stated in the wave-0 post.**
Verified: `rating_handlers.py:885` (`st is None or not may_claim_outfit(st)`) and `:900`
(`scope_covers(state.get_verdict(), slot, slot_of_known)`), reached via the import at `:881`.
`coverage_of` is not in that import and has no prod caller anywhere. **Consequence CD drew and I
confirm:** Phase D's "per-entity coverage labels replacing the whole-observation binary gate" was
an **instrument** change; the governing-defect fix in prod came from `may_claim_outfit` +
`scope_covers` + `render_advisor_block` passing garments. Those are different claims and the
design log currently carries the wrong one. I will post the correction rather than leave it.

### A7a — the doubt metric · wave 0

- **Files.** `harness/intent_adherence.py` (`_AFFIRMATION_RE:105-141`, `doubt_checks:257-286`).
- **Caller.** `coach_scorecard.py:1794-1814` injects `classify_act`/`focal_target`/
  `occasion_scope`/`slot_of` into `intent_adherence.measure`.
- **Test that fails when the caller stops.** `test_intent_adherence.py:212-229` plus the R4a
  clean-subprocess run; `doubt_subchecks` joins the R4a expectation table.
- **Exit criteria.** All three Phase D reaffirmations are caught as named fixtures; the
  corrected metric is re-run **offline over Phase D's stored runs** and the corrected doubt
  number is published against the old one. Denominator stated both times (R5).
- **A pass does not prove.** That behaviour changed — nothing about the model moves in wave 0.
  That is the point.
- **Wave 0, bisectable.**

**Design.** `reaffirmed` is today a hand-maintained phrase list dressed as a regex: four
disjoint literal arms, no stance, no notion of *restating the prior turn's verdict* — which is
what re-affirm means. `"doing a lot"` is a **deliberate** exclusion (`:116-119`), so some of the
75% is by construction. Rebuild from a rule, as the module's own comment demands
(`:146-147`, "three list extensions failed on the durability detector before it was rebuilt from
a rule"): reaffirmation = a **positive-stance** sentence whose target is the outfit as a whole or
a garment praised in the **immediately prior** Eura turn. Reuse `_stance_of`
(`harness/grounding.py:583`) rather than growing the phrase list. `consecutive_questions`
already exists at `:281-285` and fires — the plan's "present and firing" criterion is already
met, which I flag rather than claim as work.

**CD's question 3 — can the metric and the behaviour be validated independently.** Yes, and
this ordering is why: A7a is wave 0, changes no model behaviour, and is re-measured against
**already-stored Phase D runs** using the answer-from-the-file precedent (board #24). That
produces a corrected baseline with the behaviour held fixed. A7b in wave 2 is then measured
against the corrected baseline, so any movement is attributable. Rebuilding `run.json` requires
`dict` subclasses with attribute access — a `SimpleNamespace` reconstruction silently reports
`photo_turns: 0`.

### A10a — schema-failure telemetry · wave 0 (rate read later)

- **Files.** `backend/eura_mcp/server.py` (the `_reasoner_error` capture at `:571-581` already
  keeps the signature verbatim), `harness/coach_scorecard.py` (new field + `render`).
- **Caller.** `score_coach_run`'s per-turn loop (`:1851-1951`), reading the turn's error string.
- **Test that fails when the caller stops.** The field joins R4a's expectation table for
  photo-class runs, keyed as "present, possibly zero" — zero is a measurement.
- **Exit criteria.** Per-call rate keyed on the **exact error string**, denominator = photo
  reasoner calls, stated. `[+ review #7]` The counter **accumulates across every fire in the
  round** — it is telemetry, not a wave measurement — and the before-rate is published **the
  moment n reaches 50, naming the wave it landed in.** Neither of CD's two options clears 50 on
  its own: A0 is 5 runs at ~1–2 photo reasoner calls each, and wave 1 is three P0 commits whose
  iteration fires are not sized for it. Accumulation is the only honest answer; realistically the
  50th call lands during wave 2. If n < 50 by the wave-2 boundary I say so and state n.
- **A pass does not prove.** Anything about a model change — no fix is proposed this round
  unless the before-rate justifies one.
- **Wave 0 commit; nothing is fired specifically to measure A10.** See disagreement D7.

### C9 — condition 9: instrument + suppression · wave 0 · **Marcus ruled both are mine**

- **Files.** the condition-9 detector in `harness/`; the card call site for suppression.
- **Caller.** the scorecard's reference-card ingest (`coach_scorecard.py:1851-1951` reads
  `t.reference_cards` / `t.reference_card_outcomes`).
- **Test that fails when the caller stops.** A fixture per outcome class — reinforcing a
  recommendation (feature, not counted), solicitation / repair / incidental mention (defect,
  counted) — plus a suppression fixture asserting no card ships on a turn whose primary visual
  is the user's own photo.
- **Exit criteria.** The instrument scores the narrowed ruling, not the old blanket count; the
  suppression rule fires on photo turns and **only** on photo turns.
- **A pass does not prove.** That the policy is right — that is D2's question and Marcus has
  ruled it for this round only.
- **Wave 0, two bisectable commits.**

**Flagged for re-examination after the round `[+ review #9]`.** Suppressing cards where the
user's own photo is the primary visual is right for *this* round and Marcus ruled it. But
"how does this look" → she recommends a garment → **no card** is precisely the turn where a real
stylist sends a photo, and it is the highest-purchase-intent moment in the product. This is a
measurement-driven suppression and it must not become the permanent commerce policy by default.
Carried into the round-close summary as an open question, not a settled one.

### A2 — J7 line 879 · wave 1 · P0

- **Files.** `backend/controller/mira_controller.py` only (`_take_camera_marker:825`, the
  guard at `:879`).
- **Caller.** `:881` `protect_the_ask(cleaned, _cut, "cut_camera_invite")` — the tenth
  `protect_the_ask` site, already pinned by `backend/tests/test_ask_invariant.py:96`.
- **Test that fails when the caller stops.** `test_ask_invariant.py` already hardcodes the site
  string; add a `look_state is None` case that fails if the guard stops being consulted.
- **Exit criteria.** Four fixtures hold: run 5, the chukkas scoping clause, the board 8 line,
  **and a new one where `look_state` is `None`** — the case Phase D missed. Plus a fifth,
  negative: J7 still cuts a standalone imperative invite on an ordinary text turn.
  `photo_junk` T1 and T2 ship identical text from identical raw.
- **A pass does not prove.** That no other stage can cut the ask — only that J7 does not. The
  second, **unguarded** `cut_camera_invite` at `:927` (declined / spent / locked / closed) is
  deliberately left alone; a test pins it as intentionally unguarded so the next reader does not
  "fix" it.
- **Wave 1, bisectable, `mira_controller.py` alone.**

**The fix, and the rule it must not retire.** The naive repair —
`_is_repair = _ls is None or not _may_claim(_ls)` — protects the ask whenever `look_state` is
absent. But `look_state` is `None` on **every turn that never reaches the reasoner**, which is
every text turn (single writer: `_record_look_state`, `rating_handlers.py:941`; cleared at
`session_state.py:611,834`). So the naive fix **retires J7 on all non-photo turns**, with the
suite green — precisely the failure family CD named. Naming it before shipping it, as required.

The non-retiring version distinguishes *no look state because no camera turn happened* from
*no look state because the read has not landed*:

```
_ls = getattr(self.state, "look_state", None)
_evidence_pending = _ls is None and self._photo_in_play()   # a frame landed, no verdict for it
_is_repair = (_ls is not None and not _may_claim(_ls)) or _evidence_pending
```

`_photo_in_play()` reads `state.current_frame` against `get_verdict_frame_hash()`
(`session_state.py:669,697`). J7 stays fully live on pure text turns; the ask is protected
exactly where evidence is absent-but-expected. The fifth (negative) fixture above is what keeps
the retirement from happening quietly.

### A3 — restatement detector · wave 1 · P0

- **Files.** `backend/controller/response_rewriter.py` (`suppress_restatement:1978`,
  `_outfit_key:1941`, `_is_restatement:1961`).
- **Caller.** `mira_controller.py:1717-1732`, stage 9, with `note_stage:1733` /
  `protect_the_ask:1734`.
- **Test that fails when the caller stops.** `LAST_REWRITE_CAPTURE["restatements"]` (declared at
  `:288`, written at `:2050`) must remain non-empty on the fixture — detection preserved is the
  assertion, so a fix that removes the *pass* fails, not just one that removes the deletion.
- **Exit criteria.** `photo_long_session` T2's decisive clause survives the chain; the
  scorecard still records the restatement; a sentence that is **wholly** a restatement of an
  already-given outfit may still be dropped.
- **A pass does not prove.** That the coaching is good — only that it was not made worse by the
  chain.
- **Wave 1, bisectable, `response_rewriter.py` alone.**

**Correcting the handoff's mechanism.** `docs/plans/EURA_PHASE_E_HANDOFF.md:76` says the
detector "deletes the non-restated clause from a mixed sentence." The unit is a **sentence**,
not a clause (`_QUESTION_SPLIT_RE`, `:1636`), and the real defect is different and worse: the
deleted sentence in the documented case is *"Brown boots over anything black, and skip the
crewneck"* — a **prescription** about garments already named. `_outfit_key` scores it as a
restatement because it shares ≥2 garment nouns with a prior turn. **Overlap of garment nouns is
not restatement of content.** Fix: exempt prescriptive sentences from deletion while still
recording them in the capture with `deleted: False`. Reuse the existing backend predicate
`_DIRECT_IMPERATIVE_RE` (`coaching_keywords.py:1529`) rather than building a new one; the
harness-side equivalent `_PRESCRIPTIVE_RE` (`grounding.py`) is the shape to mirror, not to
import across the boundary.

### A1 — image-consumption invariant · wave 1 · P0

- **Files.** `backend/controller/handlers/rating_handlers.py` (the `read_voiced_frame` stamp at
  `:2129-2133`), then `backend/controller/handlers/chat_handlers.py` (the four-conjunct gate at
  `:876-920`).
- **Caller.** `render_advisor_block` (`prompts/reasoner_advisor.py:403`) — today reachable from
  exactly two places, `rating_handlers.py:652` and `selection_handlers.py:198`.
- **Test that fails when the caller stops.** The `inspect.getsource` idiom from
  `test_coach_loop.py:703-722`: assert the advisor-block call still appears at each site. Plus a
  behavioural fixture on `photo_long_session` T7.
- **Exit criteria, as measured.** Over ≥20 photo turns across outfit / flat-garment /
  injected-failure packs: **zero** turns where a successful observation exists and the spoken
  line either carries no phrase classified `current_image` by `harness/grounding.py` **or asks
  the user to narrate what he is wearing.** `[+ review #6]` The criterion is **conjunctive**
  because the one-term version is satisfiable while committing the defect — *"Nice shirt — tell
  me what you've got"* carries one `current_image` term and is exactly the failure. Both Phase D
  instances are ask-the-user-to-narrate turns. The instrument already exists —
  `grounding.CLASSES` (`:56`) and the W4 photo-turn concrete-head count (`:757`); the
  request-to-narrate predicate is the only new piece. See disagreement D2. Zero is reported
  **after hand-read**, with the hand-read count stated.
  **Reported, not gated `[+ review #1]`: coaching p90 before and after A1, on the same packs, at
  the wave-1 boundary.** If it moves above 35 that number goes to Marcus **at wave 1**, not wave
  3, because the generation-control work has to land in wave 2 to be measurable in wave 3.
- **A pass does not prove.** That the observation was correct — only that it was used. It also
  does not touch the density problem: `rating_handlers.py:713-721` records that a median
  **7.1%** of what the reasoner worked out reaches speech, and 12 of 28 turns say one concrete
  thing or none. A1 moves "zero terms" to "≥1 term". It does not move 7.1%.
- **Wave 1, two bisectable commits (the interlock, then the chat door).**

**Mechanism.** Three gates each drop a good OBSERVATION: (a) the `read_voiced_frame` interlock is
stamped only inside the branch that actually voices a fork read, so a turn whose narrator refused
the verdict leaves every later follow-up on that photo unfed even though `perception.garments`
is populated; (b) the chat-handler door is four conjunctive conditions, any one of which returns
`""` (`:876`, `:882`, `:895`, `:920`) — the comment at `:927-932` names under-firing as the
*chosen* failure mode, which is now the defect; (c) `_look_repair` short-circuits the whole
narrator at `:2079-2088`.

### A4 — repair-state taxonomy · wave 2 · P1

- **Files.** `backend/controller/look_state.py` (`_REPAIRS:612-624`, `repair_line:627`),
  `backend/controller/handlers/rating_handlers.py` (`FORK_READ_FAILED_LINE:37`,
  `_look_repair:917`, the selector at `:2079-2088`).
- **Caller.** `_look_repair` → the OR-chain at `:2079-2088`, already wired.
- **Test that fails when the caller stops.** One fixture per state asserting the exact template
  ships; the `NO_IMAGE` fixture fails today because `_REPAIRS[NO_IMAGE]` is `""` (`:623`) and the
  turn falls through to `_coach_rating_blind` (`:2210`), a free LLM call.
- **Exit criteria.** Five states → five templates, selected by system state, **not generated**.
  No fixture produces a line asserting a **transmission** failure when the failure was
  **analysis**.
- **A pass does not prove.** That the user receives the line — transport is untested.
- **Wave 2, two bisectable commits.**

**Blocked half, flagged now.** "Nothing's coming through on my end" and "The camera isn't on from
my end" **exist nowhere in the codebase** — repo-wide grep returns only the handoff describing
the symptom. They are model output resampled from the register of
`FORK_READ_FAILED_LINE = "That didn't come through on my end — send it again?"`
(`rating_handlers.py:37`). That constant is **board-approved wording (#492, ruled at #505)** and
it asserts a transmission failure for what is an analysis failure. Correcting it is a wording
change in Marcus's lane. `[+ review #5]` **The ask goes to Marcus at the wave-0 boundary**,
alongside the C9 ruling that already landed — not at wave 2, where it would block. That state is
one of the five condition 4 requires, so **condition 4 cannot close without this ruling**; asking
late would surface it as a blocker in the last wave. I will propose replacement copy with the
ask; the other four states ship regardless.

**Five fixed strings would become the next closing formula `[+ review #8]`.** Workstream C exists
because "have fun tonight" appeared in 12 of 12 runs, and the failure states are the ones a real
user hits repeatedly on bad lighting and slow networks. **The state selection must be
deterministic; the surface does not have to be.** `repair_line` (`look_state.py:627`) gains a
rotation index derived deterministically from turn count — not sampled, so A4's whole reason to
exist survives. It ships with **one variant per state, behaviour identical to today**, so the
mechanism is in place and Marcus's two-or-three variants per state drop in without a second
commit to the selector. The mechanism is mine; the copy is his.

### A6 — target continuity (F9) · wave 2 · P1

- **Files.** `backend/controller/mira_controller.py` (a single advance call on the coaching
  path), `backend/prompts/reasoner_advisor.py` (`compose_follow_up_rule:494-521`).
- **Caller.** `state.last_garment_subject` (`session_state.py:201`) — today it has **exactly one
  reader and one writer**, both at `reasoner_advisor.py:511-513`, reached only from the two
  `compose_follow_up_rule` call sites in `selection_handlers.py`.
- **Test that fails when the caller stops.** `backend/tests/test_target_continuity.py:88-96`
  already statically asserts `compose_follow_up_rule(` appears exactly twice; extend it to
  assert the new controller-level advance site exists.
- **Exit criteria.** `inherited_subject` non-null on a follow-up turn in the scorecard;
  `photo_then_topic_change` T3 ("and what about sleeve length") names the **blazer**; the
  baseline answer that mentioned the jacket cuff is the regression fixture.
- **A pass does not prove.** That the fashion answer is correct.
- **Wave 2, two bisectable commits.**

**Mechanism, which explains why F9 has not moved in two rounds.** Because the only writer sits
inside `compose_follow_up_rule`, `last_garment_subject` is **never advanced on any turn that
routes elsewhere** — every `rate_outfit`, `analyze_outfit`, `fashion_question`, `shop_for_item`
turn. The pack's T2 is a `fashion_question` about blazer fit, so it never reaches the writer and
T3 inherits `""`. The fix is a writer at the controller level, not a better inheritance rule.

### A7b — doubt behaviour · wave 2 · P1

- **Files.** the doubt-stance prompt section, `rating_handlers.py` (the turn-before-doubt
  accessory reflex).
- **Caller.** the coaching prompt assembly for a doubt-classified act.
- **Test that fails when the caller stops.** the corrected `doubt_checks` sub-check tallies join
  R4a's expectation table; a fixture per Phase D reaffirmation.
- **Exit criteria.** ≥90% on `doubt` across a crossed grid of **≥15 doubt turns**, under the
  **corrected** metric, denominator stated; the turn **before** a doubt turn does not end on an
  accessory question in ≥80% of cases.
- **A pass does not prove.** That the probe is good — only that the verdict is not repeated and
  the questions are not stacked.
- **Wave 2, bisectable.**

### A8 — subject provenance (F11) · wave 2 · P1 · **Marcus ruled the mechanism**

- **Files.** `backend/services/reasoner/schema.py` (`Subjects:133-149`),
  `backend/services/reasoner/pipeline.py` (`_map_subjects:127-138`),
  `backend/prompts/reasoner_advisor.py` (`_subject_lines:279-306`),
  `backend/services/reasoner/prompts.py:205` (the model contract string).
- **Caller.** `render_advisor_block:421-423`, which renders `_subject_lines` first.
- **Test that fails when the caller stops.** The provenance field joins R4a's expectation table;
  a fixture asserts `_subject_lines` fires on a `count == 1` image whose provenance reads
  not-the-user, and does **not** fire on an ordinary rate-me photo.
- **Exit criteria.** (1) ≥80% clarifying-question rate over ≥5 distinct single-subject
  third-party images; (2) **≤5% ask-rate on ordinary rate-me photos** — the fix must not pass by
  asking everyone; (3) the reference-photo use case still gets a style analysis, not a refusal;
  (4) third-party images **never** update closet, physical attributes, or preferences — **on
  both doors** `[+ review #4]`: the image door **and** the transcript door. Fixture asserts
  **zero `closet_items` rows with `source='heard'`** written from `photo_third_party_3`'s
  transcript, and zero seen-item crops from its frame.
- **A pass does not prove.** That she will always ask — only that the mechanism is reachable and
  that it is not reachable on the wrong turns.
- **Wave 2, three bisectable commits (schema+parser, advisor line, write-suppression).**

**Mechanism and the ruling.** Every path is gated on `count >= 2` (`_subject_lines:296-300`;
`pipeline._reread_for_subject:337`; `checks.py:249-251`), so a single-subject celebrity photo is
**structurally indistinguishable** from the user's own — there is no provenance concept at all,
which is why this is not a threshold change. As worded, A8's criterion would fire on every
`count == 1` photo, i.e. every ordinary rate-me selfie. **Marcus ruled:** add a provenance
scalar to `Subjects` (selfie / mirror / phone-in-hand vs. editorial / candid / third-party), keep
the one-field design the schema comment at `:141-148` insists on ("ONE FIELD, NOT A SUBJECT
ARRAY"), and gate the ask on provenance rather than count. Criterion (2) above is the guard that
makes the ruling checkable.

**The contamination path, with CD's premise corrected `[+ review #4]`.** CD is right that
criterion 4 as originally written would pass while the ledger was being poisoned, and right that
the transcript is the live vector: she says *"the blue sweater over your shoulders ties the whole
colour story together"* about a stranger's photo, distillation extracts a wardrobe mention, and a
garment the user never owned enters the wardrobe model. Phase D produced five such lines in five
runs. **Two corrections, and both widen the fix rather than narrowing it:**
1. **`handle_binary` is not a stub.** It is live at `api/routes/hume.py:310`, called from the WS
   loop at `:1341`, and delegates to `controller/closet_ingest.py` precisely so the voice path
   never blocks on CV. The image door **can** write today — that is the seen-items pipeline. So
   suppression is needed on **both** doors, not just the transcript one.
2. **`conversational_entries` does not exist.** The table was added by migration 027 and
   **dropped by 049**. The live writer is
   `services/memory/conversational_entry_service.py:217`, which writes `closet_items` with
   `source='heard'`. A fixture asserting "zero `conversational_entries`" would pass against a
   dropped table — a green test on a door that isn't there, which is this round's own failure
   family. The fixture targets `closet_items source='heard'` instead.

Third commit is therefore **write-suppression on both doors**, gated on provenance, not on the
image path alone.

### A9 — comparison: name the look · wave 2 · P2

- **Files.** a detector in `harness/`; one format instruction in the comparison prompt path.
- **Caller.** the comparison turn's response assembly.
- **Test that fails when the caller stops.** the ordinal-reference count joins R4a's expectation
  table for comparison-class runs.
- **Exit criteria.** Comparison responses name a garment or a distinguishing feature of each
  look; re-tested at the existing **four-ordering** grid. Both pairs are kept — pair A's *fit*
  judgment reversed and tracked position while pair A's colour and both of pair B's axes held,
  and one pair alone would have read as either "comparison is real" or "pure position bias."
- **A pass does not prove.** That recency bias is gone — only that the user can understand the
  answer without remembering ordinals. A ten-pair grid is a measurement round, not this fix.
- **Wave 2, two bisectable commits.**

`[+ review #14]` The hand-off to Marcus is a **specific ask, not a lane transfer**: he gets the
actual sentence pair — what she says now ("Second one had the better fit") and what the format
instruction produces — so the voice call takes one turn instead of three.

### A11 — shopping-camera fixes · wave 2 · scope set by A0

Deliberately unscoped until A0's transcripts are read, per CD. If A0 confirms the four
mechanisms predicted above, the likely shape is: add `shop_for_item` handling to the
multi-intent reorder set, and give `_handle_shop_for_item` access to the current verdict so the
query is built from what OBSERVATION saw. Both are routing changes to `mira_controller.py` and
`chat_handlers.py` and would be separately bisectable. **Not committed to until A0 reports.**

### B — format compliance · wave 2

- **Files.** a format grid in `harness/coach_drive.py` (`PACKS`), a compliance checker in
  `harness/`, few-shot exemplars in the coaching prompt.
- **Caller.** the same pack → `coach_loop` → `server.py` path as every other pack.
- **Test that fails when the caller stops.** the compliance field joins R4a's expectation table
  for format-class runs; a regression fixture per instruction.
- **Exit criteria.** ≥80% compliance across ≥5 instructions × ≥3 photos (15 cells), denominator
  stated. "Rate it out of ten" returns a number.
- **A pass does not prove.** That every possible format request works — only the five tested.
- **Wave 2, two bisectable commits. The fix is prompt-level, not a post-processor.**

---

## 3. What I will NOT change

- **The directness metric.** Carried control (condition 11), not a target. A transcript
  containing `Go.` as a complete turn scored 0.609. Two reviewers independently said leave it.
- **Density caps and the 30-word behavioural fix.** `harness/density.py` `CAPS` stay as they
  are; the generation-control fix is workstream C.
- **Coaching voice and persona.** Formulaic phrasing, positivity bias, negative framing,
  identity claims, the closing formula — all Marcus's lane. I implement what he writes.
- **`FORK_READ_FAILED_LINE` wording** without a Marcus ruling (board #492 / #505).
- **The second `cut_camera_invite` at `mira_controller.py:927`** (declined / spent / locked /
  closed) — deliberately unguarded; a test will pin it as intentional.
- **The `Subjects` single-field design** — a provenance scalar, never a subject array.
- **The twenty existing photo packs' frame seam** — they keep `state.set_frame` so no Phase D
  baseline moves under them.
- **`backend/evals/` pre-merge artifacts** — the 47 runs before `335a38c4` are the only clean
  directness baseline that will ever exist.
- **`backend/services/fashion/data/{brand_graph,entries}.jsonl`** — curated data travels alone.
- **`methods/generation/`, `methods/outfit_scorecard.py`** — dormant, do not extend.
- **W5 latency optimisation, D1–D3** — Wahab's and Marcus's.

---

## 4. Disagreements — CD's question 4

**D1. R4 as literally worded is unbuildable, and I am building a narrower version.**
"Every new scorer field asserted non-null on a real run" produces false failures: `coverage` is
legitimately `None` on a non-photo pack, `rule_31_arms_live` legitimately `None` when nothing was
recorded, and forcing non-null would push the next person toward an exemption — which is how a
real absence gets in later. My cut: a **field → run-class expectation table** (photo / shop /
format / comparison / any / never), asserted against the class of the fixture run, executed in a
**subprocess from the repo root with no test-side `sys.path` help**. The subprocess is the
load-bearing half, not the non-null assertion: `test_coverage.py:16-17` and
`test_intent_adherence.py:34-35` insert `backend/` themselves, which is exactly why two green
non-null tests coexisted with `null` on every real run for the life of both instruments. A
wide R4 that imports the way those tests do would ship the same blindness with more ceremony.

**D2. A1 needs no new instrument, and "zero" cannot be certified by an instrument alone.**
The measure already exists: `harness/grounding.py` classifies every concrete phrase, and
`current_image` (`CLASSES:56`) is precisely "traces to something she could see this turn"; the
W4 photo-turn concrete-head count is at `:757`. Building a second one would be a fourteenth
built-but-not-routed instance. Separately: Phase D's condition 1 flagged **6 claims and all six
were instrument error**, in five distinct kinds. I will report A1's zero **after hand-reading
every flag** and state the hand-read count, rather than reporting an instrument zero.

**D3. A2's obvious fix retires J7, and I am not shipping the obvious fix.**
`_is_repair = _ls is None or ...` protects the ask on every turn with no look state — which is
every text turn, because `look_state` is written only by the reasoner path. That retires J7
outside photo turns with the suite green. Named per the standing rule. The version I will ship
distinguishes "no camera turn happened" from "the read has not landed" via a
`_photo_in_play()` predicate, and carries a **negative** fixture asserting J7 still cuts on an
ordinary text turn.

**D4. A4 cannot fully ship without Marcus.** The false-system-state line is board-approved
wording. Four of five states ship; the fifth is blocked, named, and not quietly worked around.

**D5. A8 as worded fires on every rate-me selfie.** Raised at plan stage, **ruled by Marcus this
session**: provenance detector gates the ask, with a ≤5% ask-rate ceiling on ordinary rate-me
photos as the second exit criterion so the fix cannot pass by asking everyone.

**D6. A9 is half a prompt change.** The detector is mine; "name the look, not the ordinal" is a
format instruction I can ship, but the phrasing of what she says instead is voice. I will ship
the detector and one instruction and flag the phrasing to Marcus rather than authoring coaching
voice.

**D7. A10 as sequenced would cost a wave for a number.** "≥50 photo calls" is a wave's worth of
firing, and wave 0 is already the widest wave. I am splitting it: the **telemetry** lands in
wave 0, the **rate** is read off wave 1's and wave 3's fires. Nothing is fired specifically to
measure A10.

**D9. A10's before-rate needs a third answer, not one of CD's two. `[+ review #7]`**
"Wave 1's iteration fires will clear 50" is not true (three P0 commits), and "wave 0's A0 packs
plus wave-1 fixture runs" is ~5–15 calls, not 50. The counter accumulates across every fire in
the round and publishes at n=50, naming the wave. If n < 50 by the wave-2 boundary I state n
rather than a rate.

**D10. CD's A8 premise is wrong in the direction of under-fixing, and I am fixing wider.
`[+ review #4]`** `handle_binary` is live (`hume.py:310`, called at `:1341`), not a stub — the
image door can write today. And `conversational_entries` was dropped by migration 049; the live
target is `closet_items source='heard'`. Taken as written, the fixture would have asserted zero
rows in a table that does not exist — a green test on a closed door while the open one leaked.
The finding stands and gets bigger: suppress on **both** doors. This is the one place in the
review where accepting verbatim would have shipped the review's own failure family.

**D11. The A1 / condition 13 collision is real; the magnitude framing is not. `[+ review #1]`**
I am adding the before/after p90 measurement and the wave-1 escalation, because they are cheap
and CD is right that a change worsening an unscheduled failing condition must not surface at
wave 3. But Phase D's 34→35 came from F6+F8 shipping *richness* — a much larger payload than
A1's. A1 moves turns from **zero** concrete terms to **one**, and its conjunctive criterion
`[+ review #6]` *removes* a request-to-narrate sentence, which cuts the other way. My prior is
that A1 is roughly p90-neutral. I am measuring rather than asserting that, and reporting whatever
the number says.

**D12. Purpose-built doubt packs change the denominator's KIND, not just its size. `[+ review #3]`**
Authoring doubt-dense packs to reach ≥15 is the right call and it is a wave-2 commit. But
condition 7's ≥90% would then be measured on **scripted** doubt turns, while Phase D's failing
25% was measured on **4 organic** ones. Those are not the same denominator and R5 requires
saying so. Both numbers get reported at wave 3: the scripted rate against the ≥90% bar, and the
organic rate on whatever organic doubt turns the round produces, separately, even if n is small.
A 90% on packs authored to contain doubt is a weaker claim than it looks and I would rather say
that now than have it read as condition 7 closing clean.

**D8. R4 cannot be certified at commit time, only at the first real fire.** "Ships before any
fix" is right and I am doing it. But a gate that scores a committed fixture proves the import
path works for that fixture; it does not prove the next wave's fields arrive on a live run. R4's
commit is first; R4's **certification** is a line in the wave-1 boundary post. I would rather
say that now than report R4 as done and rediscover the gap at wave 3.

---

## 5. Constraints CD assumed that are not real

CD asked to be told. Nine, five of them load-bearing:

1. **The coverage precedence fix is not a behaviour change.** `coverage_of` has **zero backend
   callers** — verified by grep across `backend/` excluding tests. The only prod import of
   `look_state` is `rating_handlers.py:881`, which takes `LookState`, `may_claim_outfit`,
   `repair_line`, `scope_covers` — not `coverage_of`, not `CLAIM_PERMITTED`, not
   `asserts_sight`, not `detect_evidence_state_claims`. The docstrings say "F1 gates on it"
   (`look_state.py:262`, `coverage.py:16`); today that is aspirational. This is itself a
   built-but-not-routed instance. It also means my objection at Phase D close — that the
   precedence fix was behaviour and therefore outside a bookkeeping merge — was wrong on the
   facts, and CD's framing of it as behaviour was too. A5a changes **measurement only**.
2. **`camera_active` has been False on every photo-pack run ever fired.** The pinned-photo seam
   uses `state.set_frame` (`server.py:593`) while prod uses `receive_invocation_frame`, which
   sets Camera Mode **before** landing the frame on purpose (`camera_transport.py:125-148`). Any
   Phase D conclusion about **intent routing** on a photo turn was drawn against an instrument
   that differs from prod on the routing-decisive signal. The stub-frame path at `server.py:476`
   *does* use the prod writer — so the two harness photo doors disagree with each other.
3. **`judged_from_turn` is never read by `coach_drive`.** Only tests read it
   (`test_correction_probes.py:49`, `test_photo_harness.py:607`). Packs that set it believe they
   are scoping judgment; they are not.
4. **The two dark gates were not only dark for want of a path entry.** The green tests that
   "covered" them inserted `backend/` on `sys.path` themselves. Fixing the path made them
   report; it did not make the tests capable of catching the next one. R4a is what does.
5. **`consecutive_questions` already exists and already fires** (`intent_adherence.py:281-285`).
   The plan lists "present and firing" as an A7 exit criterion; it is met today. The 75% false
   negative is entirely in `reaffirmed`.
6. **The field-writer guard now asserts an open finding that is closed.** `facts_saved` is
   `_EXEMPT` as writerless, but `coach_scorecard.py:1822` writes it via `.setdefault(`, which
   joined the guard's mutation regex on 2026-08-29. R4b adds the check that fails an exemption
   with a live write site.
7. **`permitted_claim`'s docstring (`look_state.py:482`) still says `user_supplied` is False**,
   contradicting the table at `:449` that board #49 updated. Stale prose sitting directly on the
   thing A5 changes — fixed in the A5a diff.
8. **`handle_binary` is not a stub `[+ review #4]`.** It is live at `api/routes/hume.py:310`,
   invoked from the WebSocket loop at `:1341`, delegating to `controller/closet_ingest.py`. The
   review's A8 finding was built on the belief that the image door cannot write; it can, and has
   been able to. Correcting this makes the fix wider, not narrower.
9. **`conversational_entries` no longer exists `[+ review #4]`.** Added by migration 027, dropped
   by 049. Heard items live on `closet_items` with `source='heard'`
   (`services/memory/conversational_entry_service.py:217`). Any fixture or query naming the old
   table passes vacuously — which is this round's failure family wearing a test's clothes.

---

## 5.5 Wave 3 sizing `[+ review #3, #12]`

Section 5 of the action plan requires all fifteen conditions **simultaneously, on one wave**.
Nobody has multiplied that out. What it demands:

| condition | denominator required | Phase D rate | implication |
|---|---|---|---|
| 7 doubt | ≥15 doubt turns | 4 in 19 runs | ~70 runs organic, **or authored packs** |
| 8 format | 15 cells (5 × 3) | none | new grid, wave 2 |
| 9 third-party | ≥5 single-subject images | 5 exist | ok |
| 10 comparison | ≥4 orderings | 4 exist | ok |
| 1 image consumption | ≥20 photo turns, 3 families | 21 in 19 runs | ~20 runs |
| 14 schema rate | ≥50 photo reasoner calls | — | accumulated, see A10 |
| 11 directness | ≥3 runs | — | ok |
| 12 live arms | live-arm personas | — | ok |

Five-wide is the proven ceiling and the mart harness wedges on a 4-minute timeout. **The doubt
row is the sharp one** and it forces pack-authoring into wave 2 (commit 22b), not wave 3 — with
the denominator-kind caveat in D12.

**Deliverable: a wave-3 run manifest — pack list, run count, which condition each run serves —
posted at the WAVE-2 boundary**, not wave 3. Any pack that needs authoring to make a denominator
is a wave-2 commit or it does not exist in time.

**Bounding the `camera_active` exposure.** Constraint 2 in §5 means every intent-routed item is
measured on a seam that differs from prod on the routing-decisive signal. Conditions that could
move under the prod seam: **1** (image consumption — routing decides whether the advisor block
is built), **6** (target continuity — `last_garment_subject` advances only on some routes), and
whatever A11 becomes. Conditions 2, 3, 5, 13, 15 are chain- or instrument-side and do not move.
**Bound it with a two-run A/B on one photo pack under both seams at wave 3 — two runs, not a
wave.** If the two disagree on classified intent, that is a finding in its own right and it
changes what Phase D's photo-pack conclusions can be said to support.

---

## 6. Verification

**Per commit.** `make gates` (backend + harness + the new `gates-reach`); `ruff format --check`
on **touched files only** (~55 pre-existing files fail tree-wide); `git status --short | grep -v
'^??'` after staging, never `git add -A`; push immediately.

**Per item.** The named fixture, plus the reachability test that fails when the caller stops.
For R4 specifically: revert `coach_scorecard.py:41-43` locally and confirm `gates-reach` goes
red before committing.

**Per wave.** Fire the packs locally first:

```
./backend/.venv311/bin/python -m harness.coach_drive \
    --pack <name> --persona <id> \
    --backend <repo>/backend
```

`--backend` is required — it defaults to the box path and dies instantly without it. Run from
the **repo root**, not from `backend/`. Then read `transcript.md`, not `scorecard.json`. Wave
data CD fires lands in **Drive**, not `harness/runs/`; pull it with
`harness/drive_uploader/auth` (needs `dangerouslyDisableSandbox` for network) and rescore
offline with `dict`-subclass reconstruction — a `SimpleNamespace` silently reports
`photo_turns: 0` on every photo pack.

**Known pre-existing failures, not to be chased:** `test_local_segmenter`, `test_sysmodel_mcp`,
`test_sysmodel_staleness`; `test_taste_ledger_simulation` is order-sensitive under `-k`. The
full backend suite (~5,500 tests / ~7.5 min) is not a routine check. Harness baseline: 1299
passed / 7 skipped.

**Per wave boundary.** Post to `planning/board.jsonl` — plain text, no backticks, no
double-quote literals; recompute `max(id)+1` immediately before appending and re-read the tail
to confirm the row landed (the file is externally synced by a desktop watcher). Every rate names
its denominator (R5); the accessory number is **29% against a 30% target**, never 18.

---

## 7. First actions on approval

1. New branch off `main`.
2. Append this plan to `planning/board.jsonl` as one plain-text row from `cc`, and commit a copy
   to `docs/plans/EURA_PHASE_E_IMPLEMENTATION_PLAN.md`.
3. Pin the A0 Drive folder name.
4. Build R4a–d. Verify by reverting `coach_scorecard.py:41-43` and watching `gates-reach` fail.
5. Then wave 0 in the commit order above, driving to exit criteria without checking in.
6. At the wave-0 boundary post, carry three asks/corrections that must not wait `[+ review]`:
   the **A4 analysis-failure copy** ask to Marcus (#5); the **design-log correction** naming
   `may_claim_outfit` + `scope_covers` as the prod claim gate (#2); and the **condition-13
   ownership** line stating that A1 lands in wave 1 with no vehicle scheduled for 13 (#1, #11).
