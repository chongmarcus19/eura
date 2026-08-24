# Eura Conversation Quality — Handoff

**Branch:** `feat/conversation-quality-r1` (**not merged — merge is Marcus's/Wahab's call**)
**Spec:** `docs/plans/EURA_CONVERSATION_QUALITY_SPEC_2026-08-21.md` (committed unmodified, first commit)
**Reports:** `docs/plans/EURA_CONVERSATION_QUALITY_REPORTS.md` (I6, I7, A15, A16 part 2 — measured, not quoted)
**Board thread:** `conversation-quality` — #1 spec, #2 greenlight + authority grant, #3 round-1 summary, #4 handoff, #5 continue, #6 round-2 summary
**Written:** 2026-08-22 · **Round 2 appended:** 2026-08-22, rebased onto `origin/main` (mart 8-item work)

> **ROUND 2 IS DONE. Read §11 first** — everything in §1's "not started" column has
> landed, and three of §6's items were answered differently than expected.

Read §1 and §2 before touching anything. §2 is the thing that makes this work fast; without it you will assume you need EC2 and you don't.

---

## 1. Where this stands

Round 1 (P0 reliability + measurement integrity) is **complete**. A meaningful chunk of rounds 2–3 landed too, because live runs kept surfacing the next failure and it was cheaper to fix it than to write it down.

| Item | State |
|---|---|
| A1 malformed, A2 empty | **Done.** One bug, root-caused offline, 6/6 fragments reproduced |
| A3 closure | **Done.** Detection + release + one-send-off + ack rotation |
| A4 mart signals | **Done.** `skip` sends nothing; one enum, imported |
| A8 answer-the-question | **Done** (prompt section, unmeasured — needs a batch) |
| A9 occasion floors | **Done** + superlative detector. Tradeoff-naming criterion not reliably met |
| A10 camera, A11 accessory | **Done.** Both suppressed on close and on rejection |
| A12 repetition | **Detection only.** Gated, not fixed |
| A14 personalization | **Done** + detector |
| A16 part 1 (harness sees cards) | **Done.** Part 2 (report + flag) not done |
| I1/I2 instrumentation | **Done.** `LAST_REWRITE_CAPTURE` → diagnostics → transcript → scorecard |
| I3 compatibility fabrication | **Done.** Reroutes to knowledge layer |
| I4 occasion override | **Done** |
| I5/I8 grader + metric defs | **Done.** Plus CI now runs `harness/tests/` |
| T4 + T2/T5 slice | **Done** as six scenario packs |
| **A5/A6 item state** | **Not started — largest remaining build** |
| **A7 multi-occasion** | Not started |
| A13, A15, I6/I7 reports, T1/T2/T3 | Not started |

**Current gate state** (live local runs, all six packs):
```
baseline, floor, multi_occasion, closure, cold_weather   PASS
rejection                                                FAIL — 1 verbatim repeat (real, see §6)
streetwear / old_money / workwear baselines              PASS
```
Gates measured: malformed, empty, validity rollbacks, repeats, attribute claims, floor superlatives — all 0 except the one above.

Tests: 1113 backend + 369 harness passing. Two `test_taste_ledger_simulation` failures under a broad `-k` are **pre-existing order-dependent pollution** — identical at the branch point, file passes 45/45 in isolation. Don't chase them.

---

## 2. How to run the loop (read this first)

**You do not need EC2.** The harness spawns `eura_mcp.server` as a **local stdio subprocess** (`harness/mcp_client.py`). EC2 is just a machine running the same code. The only GPU-bound piece is Qwen playing the user, and `--scripted-persona` replaces it.

```bash
# From repo root. Real MCP, real controller, real Anthropic calls, real DB.
backend/.venv311/bin/python -m harness.coach_drive \
  --persona smoke_jordan --pack closure --cold \
  --backend <repo>/backend \
  --out /tmp/run1
```

Artifacts land in `/tmp/run1/<stamp>_coach_<persona>_<mode>/`:
- `transcript.md` — human read; renders `[CARD]` payloads and `[!! MALFORMED]` / validity failures inline
- `scorecard.json` — machine read; every gate
- `run.json` — replay fixture; per-turn `rewrite` capture with before/after/patterns per stage

Six packs (`--pack`): `baseline`, `closure`, `floor`, `multi_occasion`, `rejection`, `cold_weather`. Each is defined in `harness/coach_drive.py:PACKS` with a stated `why` and the turn its behaviour is judged from. A pack **owns its occasion** — don't pass `--occasion` alongside it.

Cost: every turn is a real coaching call. A 6–8 turn pack is cheap; a sweep of all six is not free but is fine.

Personas: `harness/personas/*.yaml` — `smoke_jordan`, `streetwear`, `old_money`, `rugged_casual`, `workwear`.

**What this loop cannot do:** judge whether she sounds like a person. The scripted persona doesn't read her replies. A12 voice, A13 mirroring and A15 breadth need Qwen batches from Wahab.

---

## 3. Architecture facts (don't re-derive these)

Hard-won during this work. Each one cost real time to establish.

**Post-generation chain** — `mira_controller.process_user_request`, in order:
```
begin_rewrite_capture → rewrite_assertive_conversational → scrub_phrase_tics
→ reduce_em_dash_density → defuse_premature_closure → suppress_repeat_farewell
→ _take_camera_marker → detect_density_overage / _unqualified_superlative
→ _personal_attribute_claims / _self_repetition → add_to_history
```

**Voice and text share the post-rewrite string.** `hume.py:983` awaits `process_user_request` in full ("Await the full response — no filler", because Hume concatenates SSE chunks into one utterance), reads `result["response"]` at `:1012`, chunks at `:1115`. Any rewriter fix reaches voice.

**Three controller pools, not two.** The harness uses `eura_mcp/controller_pool.py`, keyed `(user_id, modality)`, `modality="voice"` by default. Same `MiraController`, same `fsm.in_session_state` as prod voice. The divergence is **eviction policy**: harness pool has no TTL; prod text door is `TTLCache(ttl=900)`. A long-session state test will pass in the harness and can still fail in prod.

**Session state is in-memory, per-process.** No DB, no redis. `conversation_history` capped at **5 exchanges**, which is why anything read off "recent conversation" *decays* — that's what made the accessory rejection come back before it was made sticky.

**Prompt cache split** (`persona_client._anthropic_system_blocks`): `[core 58,676 chars][conditional tail][per-turn]`. Adding a conditional section rewrites the **tail only**; the core hash stays `bb964989`. This is why new sections are cheap and why `_CORE_SECTIONS` is a named blocker.

**Session state keys added by this work** (`fsm.in_session_state`):
- `closed_at_turn` — A3, sticky, set once on first closure signal
- `accessory_rejected` — A11, sticky, outlives the 5-turn window

**Coaching context keys added:** `user_closed`, `accessory_rejected`. Plus `MiraController._has_color_analysis` (class attr, stashed in `_build_coaching_context` because the post-processing chain runs *outside* the handler and can't see the context dict).

**Existing floor layer:** `services/reasoner/floors.py` owns `FLOOR_BUCKETS`/`FloorSpec` but is wired to the **photo/verdict path only**. A9 here uses the occasion-name half (`_occasion_has_floor` in `eura_coaching_system.py`). `methods/scorecard_adapter.py` holds a third, unrelated formality scale — don't make it a fourth.

---

## 4. Authority and invariants (from board #2)

Full autonomy in `eura_coaching_system.py`, `eura_persona.py`, `mira_controller.py`, plus harness/rewriter/handlers/scorecard/diagnostics/tests. **No merge to main.**

1. **Section order and existing `_PROMPT_SECTIONS` key names are frozen.** Add anywhere; rename nothing; reorder nothing. A needed reorder is a *named blocker*, not a mid-pass edit.
2. **`_CORE_SECTIONS` membership changes are a named blocker.** It's the cached prefix. Still 13.
3. **Exemplar wording and floor copy: yours.** Write, commit, iterate. No sign-off wait.
4. **Every prompt-layer change ships the rendered before/after prompt diff** in the commit notes, not just the source diff.

Current conditional section order (tail): `… first_session, answer_the_question, occasion_floor, no_color_analysis, conversation_closed, verdict_active`. **`verdict_active` must stay last** — its own comment explains why (insertion order is recency; its job is overriding two core sections). Insert new sections *before* it.

---

## 5. Traps that cost me time

Read these. I hit several twice.

1. **String-replace edits break after `ruff format`.** The formatter reflows expressions; a replace anchored on pre-format text matches nothing and *reports success*. This silently dropped a gate condition (the scorecard printed `PASS … repeats 2`). **Re-read the file after formatting, before the next edit.**
2. **`eura_persona.py` has no module-level `logger`.** The file's idiom is a local `import logging as _logging`. Assuming one raises `NameError` *inside prompt assembly*, which the controller converts to a generic api_error — four of six turns came back "I'm having a temporary hiccup."
3. **Every unit test in the suite stubs the prompt build.** Section gates run on every coaching turn and had zero coverage. `tests/test_closure_state.py::test_the_prompt_builds_and_suppresses_the_beat` renders the real thing — extend that pattern for any new gate.
4. **Section gates cannot assume their input types.** `color_palette` can be the string `"winter"` (`test_malformed_color_context_does_not_crash`). Use `_palette_of(ctx)`.
5. **Never `git add <dir>`.** ~435 untracked eval/probe artifacts live under `backend/evals/`, `backend/probes/`, plus a `brand_graph.jsonl.bak`. I swept them into a commit once and had to unwind it. Stage explicit paths, then `git status --short | grep -v '^??'`.
6. **Detectors must be precise, not exhaustive.** A false positive is worse than a miss: it burns the zero-fires gate on correct English and people learn to wave the gate through. Three of mine fired on good sentences before being narrowed.
7. **A swap must not change the meaning.** My first replacement for "not like you're trying too hard" was "forced" — which inverts the sentence.
8. **Verify a regression is yours before fixing it.** `git stash` → run the same pack → `git stash pop`. This is how the "temporary hiccup" was pinned to my change in minutes.
9. **CI lint is warnings-only** (`ruff check . || true`); **`ruff format --check` is the hard gate**. Local ruff is 0.15.11, within CI's `<0.16` pin.

---

## 6. What to do next, in order

### 6a. A6 item state — the big one, and everything downstream needs it

**It is a build, not an extension.** `items_mentioned` is fed only from handler `data["items"]`, which the live coaching handlers (`fashion_question`, `general_chat`) never return — so it is **empty on essentially every real turn**. `decisions_made` is written only for three routing-severed intents. There is no accept/reject tracking anywhere (`grep accepted_item` = 0 hits).

Build per item, in `fsm.in_session_state`:
- `owned` / `not_owned` / `unknown`
- `accepted` / `rejected` / `unconsidered`
- `needs_purchase` (derived: `not_owned AND accepted`)
- `occasion_assignment`

The distinction that matters: *"I've got black Chelseas, but I don't want to wear them tonight"* → `owned=true, accepted=false`. Not `not_owned`, not `owned+use`.

Then **A5 recap** is a pure function over that state with unit tests, and it doubles as the last-resort floor behind the validity check.

Two constraints already established: session state is per-process and dies on eviction; and Tier 1 memory is loaded **once per session**, so heard items extracted *this* session can't reach *this* session's prompt.

**Persistence hook** (CD's review, accepted): durable rejections should feed the *existing* `on_session_end` sweep — `_extract_signals_and_memories(..., force=True)` at `mira_controller.py:581` then `distill_session_async` at `:589`. Must distinguish **"not tonight"** (occasion-scoped, discard) from **"not for me"** (durable). CLAUDE.md's conservative-extraction rule governs.

### 6b. A7 multi-occasion

`FSMSession.occasion` is a single `Optional[str]` with **two writers holding contradictory policies**: `fsm_session.py:207` overwrites unconditionally every turn; `rating_handlers.py:1386` writes once-if-empty. Fix the storage shape first. Track `unresolved`/`proposed`/`locked`. Wahab's preference: give a take on both immediately, then go deep on one.

**Do not pull A9 forward past this** — floors keyed on a badly-tracked occasion field will misfire.

### 6c. The one measured, unfixed failure

The `rejection` pack asks *"What shoes are you working with?"* on T3 and verbatim again on T4. The prompt's BACKOFF RULE ("one ask, one rephrase max") isn't holding. This is the same finding `rating_handlers.py:290-307` already recorded for closers — three prose attempts failed, `_CLOSER_RULE` is now `""`, and the recorded conclusion is that only *"a deterministic pass that REJECTS and re-asks, or a rotation that makes repetition structurally impossible"* will hold it. Belongs with A12/A13.

### 6d. Reports (no code)

- **A16 part 2** — does the card trigger fire on EC2, under what conditions. `EURA_VISUAL_CARDS_ENABLED` is default-off, call-time read. **Report, don't flip** — product call.
- **I6 latency** — start with this: turn-1 latency ran 7.2s / 7.4s / **12.3s** locally, and the slow draw tripped the **15s per-intent handler timeout**, returning "Sorry, that's taking longer than expected." The cold turn sits close enough to its own timeout that ordinary variance fails it outright. That's worse than a slow first turn. Then: parallelise intent classification with memory load, and skip the model call entirely for closures (`closed_at_turn` already exists).
- **I7 onboarding weighting.**

---

## 7. Open items needing someone else

**Wahab — Qwen batches.** The §5 convergence criteria are defined over 14 coaching + 3 mart + 4 onboarding runs. Deterministic gates run locally; naturalness cannot. Needed for A12/A13/A15 and final acceptance.

**Product calls, not CC's:**
- `EURA_VISUAL_CARDS_ENABLED` default (A16).
- Whether a soft-vs-hard **card** gesture should exist at all (A4). Adding one would amend ratified E1/E12 — soft de-emphasis already lives on the spoken channel (magnitude 3) via `feedback=`.

---

## 8. Spec corrections already established

Don't re-litigate these; they're settled and evidenced in commit messages.

1. A1's stated cause is wrong — it's `_PHRASE_CUT_PATTERNS`, not the closure SWAPs. 6/6 reproduced.
2. A1 and A2 are one bug. A2's "zero-length generation" hypothesis is wrong — `llm_resp_chars` proves generation was never empty.
3. **A3 as specced would break every politely-closed session.** `ENDED` is terminal and is already the session-end latch `_claim_session_end` claims. Used a flag.
4. A3's "Pass 2.3 classifier" already shipped as a regex fast-path (`intent_classifier.py:302-319`).
5. **A4:** the card-gesture path had never once executed end to end; 100% of mart signal testing went through typed `feedback`. `skip` sends nothing.
6. **A11's source is one exemplar** — `_CLOSING_SIGNAL` taught the offending line as a *Do* example on every turn.
7. I3 is a hardcoded f-string that deliberately bypassed persona narration, not a hallucination.
8. I4's cause is `coach_drive`'s two independent CLI defaults + a remote trigger forwarding one; the persona YAMLs have no `occasion` key at all.
9. I5 is two bugs: proactive use was *invisible* (not zero), and `turns[first_told:]` erased her earlier correct use then annotated it "asking is not listening".
10. A16 is merged to main (`1701a931`); only the flag is off.
11. **A2's acceptance criterion was replaced** — `[EMPTY_RESPONSE_FALLBACK] fires 0` measures a bug that doesn't exist. Use: zero empty post-rewrite responses **and** zero validity-check fires.

---

## 9. Key files

| Path | What changed / why you care |
|---|---|
| `backend/controller/response_rewriter.py` | All detectors, `_guard`, `LAST_REWRITE_CAPTURE`, `_is_malformed`, closure/farewell suppression |
| `backend/controller/coaching_keywords.py` | `is_closure_signal`, `has_accessory_rejection` |
| `backend/controller/mira_controller.py` | Chain wiring, sticky session flags, `_has_color_analysis` |
| `backend/controller/eura_persona.py` | `_CLOSING_SIGNAL` exemplar fix; 5C.1/5C.2 gates |
| `backend/prompts/eura_coaching_system.py` | 4 new conditional sections + `_occasion_has_floor`, `_palette_of` |
| `backend/eura_mcp/diagnostics.py` | `rewrite_snapshot()` |
| `backend/eura_mcp/server.py` | Lifts `rewrite` + `reference_cards` into `send_message` |
| `harness/coach_drive.py` | `PACKS`, `_derive_in_play`, `_ScriptedVLLM(occasion, replies)` |
| `harness/coach_scorecard.py` | All gates, `proactive_rate`, `_round`/`_pct` (None ≠ 0) |
| `harness/coach_loop.py` | `CoachTurn.rewrite` / `.reference_cards`; transcript renders both |
| `harness/persona_driver.py` | `_WIRE_SIGNALS` map |
| `.github/workflows/ci.yml` | Runs `harness/tests/` |

Tests to extend: `backend/tests/test_closure_state.py` (A3/A9/A10/A11/A14), `test_rewrite_snapshot.py` (I1/I2), `test_response_rewriter.py` (A1/A2 + precision), `harness/tests/test_coach_loop.py` (gates, packs, I5).

**Standing rule that shaped all of this** (`planning/DESIGN_LOG.md`): *a channel that cannot be read off the report is not finished*, and *logging is not instrumenting*. Anything you add must land in the artifact a reviewer opens — not in a log line.

---

# ROUND 2 (2026-08-22) — everything board #5 asked for

Appended rather than rewritten: §1–§10 above are the record of round 1 and are still
accurate about how the loop works and what the traps are. This section says what
changed. Where a §1 row or a §6 item is now wrong, it is corrected here rather than
edited in place.

## 11. Status after round 2

| Item | State |
|---|---|
| **A5 recap** | **Done.** Pure function over item state + last-resort floor behind the validity check |
| **A6 item state** | **Done.** `controller/item_state.py` — the largest remaining build in §6a |
| **A7 multi-occasion** | **Done.** `controller/occasion_state.py` + prompt section + BOTH acceptance criteria gated |
| **A8 direct-answer rate** | **Done**, then scoped down — see §13 |
| **A12 / §6c** | **Done.** `suppress_repeat_question`, the deterministic pass `rating_handlers` predicted |
| **A13 mirroring** | **Done.** Detector + `mirroring` prompt section |
| **A15 breadth** | **Reported, then FIXED** (board #7 granted the core edit). Partial — see §17 |
| **A16 part 2** | **Reported.** The pipeline works; the flag is off everywhere |
| **I6 latency** | **Reported.** Turn 1 is not slow, it is *failing* |
| **I7 onboarding** | **Reported** + the instrumentation the report could not be written without |
| **T1 messy mode** | **Done.** Persona brief + two packs + `--messy` |
| **T2 coverage** | **Done.** 5 new session types, 13 packs total |
| **T3 cold/warm pairs** | **Done.** `harness/pair_drive.py` + decoy seeding |

**Exit sweep — all 13 packs, `smoke_jordan`, cold, live controller and real calls:**

```
baseline PASS · closure PASS · floor PASS · multi_occasion PASS · rejection PASS
cold_weather PASS · knowledge PASS · discovery PASS · celebrity PASS
exploration PASS · correction PASS · messy PASS · messy_contradiction PASS
```

Gates on every one: malformed 0, empty 0, validity rollbacks 0, repeats 0, attribute
claims 0, floor superlatives 0, buy-what-he-owns 0, mirrored 0, unassembled
endorsements 0. Tests: 371 backend + 444 harness.

## 12. Five defects that shipped to the user, found by running the packs

Not by reading code. Each one was live in a transcript before it was a diff, and
**four of the five are the same class as A1** — a rewriter pattern that cuts or swaps
part of a sentence and leaves the rest standing.

1. **Severed infinitive.** `[\s,—-]+go\b\.?` excised the verb from *"how sharp we
   need to go."* → *"...how sharp we need to"*. Fixed at source; `_is_malformed` gained
   `severed_complement`.
2. **Doubled subject.** `\block it in\b` swapped a predicate without consuming its
   subject: *"That'll lock it in."* → *"That'll that's the base."* Gained
   `doubled_subject`.
3. **Stranded preposition, a FALSE positive.** *"simple enough to not think about."*
   failed the release gate. Correct English. The real signature is the **missing full
   stop** — a cut takes the punctuation with it.
4. **Repeated short ack, a FALSE positive.** A run failed for saying *"Good."* twice
   while every sentence in it was distinct.
5. **Unassembled endorsement.** *"Nice — go enjoy both of them."* with the wedding
   never built. A7's second criterion, previously ungated.

**The lesson, and it is the one to carry forward:** two of these five were gates
firing on correct behaviour. A gate that cries wolf is worse than no gate, and both
false positives came from a rule written against one observed failure and then applied
unconditionally. Every rule added in round 2 states its precision argument next to it.

## 13. Corrections to §6 and to the spec

Settled, evidenced in commit messages. Do not re-litigate.

1. **§6c's premise was right and incomplete.** A deterministic pass does hold the
   repeat — and with the verbatim repeat fixed she asked the same thing *three more
   ways in four turns*. Content-word keying cannot bridge "walk me through what you've
   got" and "what are you working with" (zero shared words), so there is a short,
   **evidence-driven** ask-topic table. Every entry earns its place by having been
   observed as a repeat in a run.
2. **The A8 metric as first built was over-reach, and I built it.** Requiring a lexical
   link between question and opening scored four consecutive *correct* turns of a live
   `discovery` run as misses — on synonymy, on morphology (tailored/tailor), and on the
   plain fact that an answer names something the question did not. Now scoped to the
   shape the spec actually recorded. **It does not measure whether the answer was right,
   and it does not catch the two-part-question failure.** That one needs its own metric.
3. **I6: the prompt cache is NOT the main cost.** Cold coaching call 2,416ms vs warm
   2,062ms — the cache write is ~350ms, not the 4.2s the spec attributed. Pre-warming
   is the *lowest*-value option, which inverts the spec's ordering. The biggest block is
   ~2,700ms that nothing currently times.
4. **A15 is the prompt, not "likely partly corpus".** Asked twice for alternatives on
   the one pack built to elicit them, she reproduced `taste_few_shots`' streetwear
   exemplar item for item. The brand graph is not implicated (82 streetwear-adjacent
   brands across 15 categories).
5. **A16's flag comment is wrong.** It claims a call-time read; `os.getenv` runs once
   at **module import**. Flipping the env var on a running box does nothing until restart.
6. **A pack owns its LENGTH**, not just its occasion. `max(turns, len(replies))` let
   `_ScriptedVLLM` cycle and re-ask T1's question, and the A12 gate failed the run for
   answering the same question the same way.

## 14. New traps, on top of §5

7. **A false positive in a gate is a defect with the same weight as a missed bug.**
   Two of round 2's five live defects were gates failing correct English. Both were
   rules written against one observed failure and then applied unconditionally.
8. **Verify a regression is yours — it works.** §5's trap 8 paid off twice. `git stash`
   → same pack → `git stash pop` pinned the "There's nothing locked yet" regression to
   the `item_state` section in one run. Do this before theorising.
9. **`ruff format` on the harness reformats ~40 untouched files.** Local ruff differs
   from CI's pin. Format only the files you changed, then
   `git status --short harness/` and revert the rest.
10. **`begin_rewrite_capture` REBINDS the module global.** A name imported at module
    load (`from ... import LAST_REWRITE_CAPTURE`) points at the previous turn's dict
    forever. Read through `rewrite_capture()`.
11. **`_ScriptedVLLM` cycles its replies.** A pack shorter than `--turns` silently
    re-asks turn 1, and the repetition gates then fail her for a harness artifact.

## 15. New surface (round 2)

| Path | What it is |
|---|---|
| `backend/controller/item_state.py` | A6 — ownership × stance × purchase need, folded from utterances |
| `backend/controller/occasion_state.py` | A7 — the occasion registry beside `fsm.occasion` |
| `backend/probes/i6_turn1_latency.py` | I6 — stage attribution for cold turn 1 |
| `harness/pair_drive.py` | T3 — controlled cold/warm pairs + decoy seeding |
| `docs/plans/EURA_CONVERSATION_QUALITY_REPORTS.md` | I6, I7, A15, A16 part 2 |

New detectors in `response_rewriter.py`: `detect_owned_purchase_claims`,
`detect_mirroring`, `detect_unassembled_endorsement`, `suppress_repeat_question`.
New prompt sections: `item_state`, `multi_occasion`, `mirroring` — all conditional,
inserted before `verdict_active`, `_CORE_SECTIONS` untouched.
New tests: `test_item_state.py`, `test_occasion_state.py`, `test_item_state_wiring.py`,
`test_mirroring.py`, `harness/tests/test_coach_state_gates.py`,
`harness/tests/test_scenario_coverage.py`.

## 16. What is left

**Blocked, unchanged:** Qwen batches from Wahab (the §5 convergence criteria are defined
over 14 coaching + 3 mart + 4 onboarding runs; the deterministic gates all run on a
laptop, naturalness does not, and the I7 miss-cause split needs a population to be worth
reading). Two product calls: the `EURA_VISUAL_CARDS_ENABLED` default, and whether a
soft-vs-hard **card** gesture should exist (A4).

**Named blocker — RESOLVED.** A15's core edit was granted in board #7 and shipped
(`0bd03043`). See §17 for the cache numbers and the honest half of the result.

**Not blocked, not done:** the two-part-question metric (§13.2), and I6's unexplained
~2,700ms, which needs the same `_Stage` treatment inside `_build_coaching_context`
before anyone can say what to do about it.

---

## 17. A15, after board #7 granted the core edit

`taste_few_shots` gave each taste direction exactly ONE exemplar outfit, which made
the taste direction and the outfit recipe the same object. Each lane now carries a
second exchange at a different occasion differing in three slots, plus two
instructions it never had: a lane is a RANGE not a recipe, and vary by occasion and
season within it.

**Cache split — the hash changes by construction.** Editing a `_CORE_SECTIONS` member
*is* editing the cached prefix; a stable hash would have meant the edit did not land.
What matters is that the split still lands, and it does.

| | before | after |
|---|---|---|
| core sections | 13 | 13 |
| core chars | 58,676 | 60,158 (+2.5%) |
| core `sha256[:8]` | `bb964989` | `2f3372b7` |
| assembled blocks | 3 | 3 — `[60158, 9492, 18073]` |
| `test_persona_client_cache_split.py` | 26/26 | 26/26 |

**Result: partial.** Her answer when asked for an alternative moved from
same-silhouette layering to a real proportion change. The DEFAULT recipe did not move.
The spec's stated criterion (differ in more than one slot across occasions) is met.

**This relocates the binding constraint.** The corpus was second on the report's list;
with the prompt fixed it is now first. `pleated` appears once across all 333 entries
and `cropped` three times, so there is very little to vary *from* even once she is
told to. The next A15 move is corpus authoring plus a STRUCTURED taste-direction field
— `source_aesthetic` is free-text provenance with 170+ values and cannot do that job.

## 18. Two more live defects, found writing the board's transcript request

Reviewing my own transcripts for board #7's Request 2 turned up two malformed turns
the gates had passed clean — and **both were the same two patterns already fixed once
this round**, escaping through the gaps those fixes left.

```
multi_occasion T2   "That decides how sharp we go."  ->  "...how sharp we"
correction T1       "...and I'll lock it in."        ->  "...and I'll that's the base."
```

**The mistake worth carrying forward: I repaired the SENTENCE in front of me instead
of the CLASS it belonged to. Twice.** The `go` cut got a `(?<!\bto)` lookbehind, which
fixed "need to go" and nothing else; the real rule is that the pattern's own comment
always said it matched "— go." / ", go" and the character class never enforced
punctuation. The lock-it-in swap listed the four subjects that had been observed, and
"I'll" arrived one run later.

Then widening `_DOUBLED_SUBJECT_RE` to catch the second one immediately **overshot** —
it fired on "what else do you have up top that you're thinking about", ordinary
English, and failed a good turn. A doubled subject is two CONTRACTED subjects in a
row; the apostrophe on both halves is what separates a stranded copula from a relative
pronoun doing its job.

**A11 also got a real behaviour fix from the same review.** The accessory ask was
firing after a PER-OCCASION lock-in:

```
before   USER: ok that's the dinner sorted
         EURA: Dinner's sorted. You wearing a watch or a chain with that blazer?
after    EURA: Dinner's locked. Want to do the wedding now?
```

`user_closed` was correctly False — he is not done, the wedding is still open — so the
session-level suppressor had nothing to fire on. A7's registry is what made
`occasion_locked` available, keyed on the ACTIVE occasion so steering to the still-open
one reopens the beat.

**And a test-fixture bug that makes tests lie**, worth its own trap: the 5C.1 gate
parses `Eura:` / `User:` with `startswith` on the capitalised form. A fixture using
`EURA:` parses to ZERO prior turns and silently disables the gate — so a suppression
test passes against a beat that was never firing. Always pair a suppression test with
a control that proves the thing fires.

---

## 19. Round 3 — CD's live MCP passes, and the trap that kept repeating

Two independent live passes (board #11, #14) on personas and scenarios outside the
packs found six defects the packs could not. All fixed. But the shape of my own
mistakes is the thing worth carrying forward.

**A RULE WRITTEN FROM ONE OBSERVED SENTENCE, APPLIED UNCONDITIONALLY. Four times.**

| what fired | on what | why it was wrong |
|---|---|---|
| `dangling_preposition` | "simple enough to not think about." | English strands prepositions at the end of finished sentences |
| `detect_self_repetition` | "Good." said twice | a one-word ack is not a template |
| `_DOUBLED_SUBJECT_RE` | "that you're thinking about" | a relative pronoun is not a subject |
| `_PLAIN_ENDORSEMENT_RE` | "We can make it work" | that is the OPPOSITE of an endorsement |

Every one failed a *correct* turn, and three of the four were written to fix a real
defect I had just found. **A gate that cries wolf is worse than no gate**, and the
tell is always the same: the rule was derived from a single sentence and never asked
what else matches it. Every rule added after this states its precision argument inline.

The mirror of it, twice: **I patched the instance instead of the class.** The `go`
send-off cut got a `(?<!\bto)` lookbehind that fixed one sentence and nothing else;
the `lock it in` swap listed the four subjects that had been observed and "I'll"
arrived a run later. Both were then fixed properly — punctuation-bearing separator,
any subject.

**And one fix caused the next defect.** The defect-2 repair (an item settled this turn
is not the referent) is what produced defect 4's broadcast: it made resolution fall
through to everything on the table. The correct rule is about CONTRADICTION, not
settledness, and it is asymmetric — a bare accept may mean the whole proposal, a bare
reject almost never does, so a reject with no unambiguous referent records nothing.

### The conclusion that came out of it

`docs/plans/EURA_ITEM_EXTRACTION_SHAPE.md`. Three live passes, seven defects, all in
one layer, none visible to the packs — and a six-line `gpt-4o-mini` prompt got four of
them right zero-shot, at 685ms, in a slot where the marginal wall-clock cost is zero
because intent classification already runs a model on the same utterance.

**The per-turn extractor should be a model call. The deterministic code stays as the
validator, the grounding guard and the fallback.** Not on this branch. Sorting the
defects by class is what makes the case: two were referent resolution, four were
vocabulary and tokenisation — and vocabulary is the half a regex was supposed to be
good at.

### New traps

12. **A suppression test needs a control that proves the thing fires.** The 5C.1 gate
    parses `Eura:` with `startswith` on the capitalised form; a fixture using `EURA:`
    parses to zero turns and silently disables the gate, so the suppression test
    passes against a beat that never fired.
13. **A scorecard can lie confidently.** When the API credit ran out, every turn
    shipped a canned handler string and the scorecard reported it repeating as
    `repeated_lines` — four packs FAILED for a repetition bug that did not exist. The
    infrastructure guard now names it. **Check that turns reached the model before
    reading any sweep**, whichever direction the result points.
14. **Re-run before explaining a failure away.** `rejection` failed once on a verbatim
    repeat and passed twice on re-run. The model is stochastic; one sample is not a
    finding, in either direction.

---

## 20. Round 4 — the state was right and the conversation was worse

CD read the `interview_pivot` transcript posted as *evidence that defects 4/5/6
landed* and found the coaching underneath it had regressed. The state was correct;
she named the problem and then interviewed him about it for three turns, and he left
wearing the exact combination she opened by calling too casual.

**That is the lesson: a state assertion passing is not a conversation working.** Every
gate was green on that run. Read the transcript.

### What it was

`floor_tradeoff` step 2 said "help him execute HIS choice" without marking it
mandatory; step 3 offered a purchase as an alternative-feeling option; nothing forbade
a trailing discovery question. She took 1, then 3, then asked. Step 2 is now **PUT THE
OUTFIT ON THE TABLE** — not optional, not a question — with an explicit ban on closing
that turn with a discovery question.

Verified the section *rendered* before changing it. It did, on the right turn, with the
right block — so this was content, not gating, and the ten minutes spent checking saved
a fix aimed at the wrong layer.

### CD's design rule, now standing practice

> Every detector written from a single observed string needs at least one deliberate
> false-positive test, written **at the same time**, from correct English that
> resembles it.

This is the answer to §19's four-times trap. It paid on its first application: the
near-repeat detector's false-positive set caught it collapsing *"What's the venue
like?"* and *"What's the dress code like?"* — two different questions merged by their
FRAME rather than their subject, because question scaffolding was being counted as
content.

### New traps

15. **Exact-match will never catch a rephrase**, and a rephrase is the only way
    repetition appears in the wild. Overlap coefficient, not Jaccard — the two asks are
    rarely the same length and dividing by the union punishes the longer phrasing. Keep
    a two-shared-word floor or every single-content-word ask collides.
16. **A pack that requires a persona must DECLARE it, not comment it.**
    `interview_pivot` puts a flannel and carpenter pants in the user's mouth and said
    "run with --persona workwear" in a comment. A sweep loop passing one persona to
    every pack ran it against a classic persona who owns neither — incoherent, measuring
    nothing, and looking like a behaviour failure. Packs carry `persona` now and the
    drive refuses a mismatch. **Second time this round a test looked like it was working
    while asserting against nothing** (the first was the `EURA:` fixture, trap 12).

---

## 21. Round 5 — the extractor is a model call now

`backend/controller/item_extractor.py`. Built on this branch, not a separate one: CD's
argument is that two branches touching the same module and merging together are not
isolated, they are complicated, and `git revert` works on a commit as well as a branch.

**The model reads one utterance into rows. Everything else stays deterministic** —
`render_recap`, `state_summary`, `needs_purchase`, the occasion registry, every
detector. `extract_item_phrases` is kept and repurposed as the grounding guard.

### The number the plan promised to report

```
15 packs · 90 turns · 25 extraction rows · 24 kept · 1 dropped · 0 fallbacks
```

The single drop is **correct**: `"dark blue"`, from *"they're dark blue"*, is a colour
and not a garment. The guard is not eating correct extractions.

It ate exactly one before that, and the falsification condition fired as written: a
live run extracted `jewellery` correctly and the guard dropped it. Fixed by adding the
word — legitimate **in the guard** in a way it was not in the extractor, because this
list answers *"is that a garment word at all"*, not *"parse this sentence"*, and a miss
costs one visible row rather than a silent loss.

### I RETRACTED MY OWN STRONGEST ARGUMENT

CD asked that the gather independence assumption be verified rather than assumed. It
held — but the **seriality** did not.

`init_fsm` already fires `_ensure_tier1_loaded()` as a background task, with a comment
saying exactly why, and awaits it later in `_build_coaching_context`. Memory load was
never serial with intent classification. **I6 option 2 is a no-op**, and the probe
measured 765ms only because *the probe called the two serially by hand* — the same
probe artifact the I6 report warns about two paragraphs earlier, for a different stage,
committed by the person writing the warning.

So "the change that adds correct extraction removes 765ms from the failing turn" was
half wrong, and CD had quoted it back. Extraction in the gather is **free** — the cost
is the slower of the two calls, not the sum — and saves nothing on top. Both documents
carry the retraction explicitly rather than a quiet amendment.

### New traps

17. **`None` and `[]` must be different in any extractor contract.** The OpenAI client
    returns PARSED json, not a `response` string. The reader asked for the wrong key and
    every utterance came back with **zero items and no error** — a broken reader and a
    quiet turn are indistinguishable unless the contract separates "did not produce an
    answer" from "read it and found nothing".
18. **A fix that protects one field can pollute another.** Round 3's defect-5 fix kept
    a phantom occasion out of the ACTIVE slot but still registered it — and the registry
    is what the A7 gate reads, so a run failed for closing with an occasion the user
    never raised. Ask what else reads the thing you just wrote to.
19. **The cue layer keeps one job.** "lock it in" names no garment, so the extractor
    correctly returns nothing; the referent is what SHE proposed last turn, which is
    session state the model never sees. The deterministic pass still runs on an empty
    extraction — and that is the job it was always good at.

---

## 22. Round 6 — statement repetition, and the licence that is spent after one turn

The near-repeat detector covered questions. Statements had the same problem and it was
the most visible texture issue left: three consecutive turns restating the same outfit
in near-identical words, on turns where the user had said something different each time.

**The discriminator is who asked, not what the sentence says.** The identical words are
correct on a lock-in — A5 exists to produce that recap — so nothing here can key on the
text. `coaching_keywords.asks_for_recap` is the licence, and both `suppress_restatement`
and the `already_stated` section read it.

An **outfit statement** is two or more garments in one sentence. ONE garment is an
answer about a slot ("brown, not black — warmer against the flannel"), which is exactly
what she should be doing, and is never caught.

### A recap ask does not license unlimited recaps

The sharpest finding, and it was a real **intermittent** rather than a sample — the
`rejection` pack failed 1 run in 2. It asks for the outfit on two CONSECUTIVE turns
("just tell me what works", then "ok lock it in"). She gave the full list both times,
verbatim, and the suppressor correctly stayed silent because *both were licensed*.

`_outfit_stated_turns()` returns `(stated at all, stated on the immediately preceding
turn)`. The licence is spent for one turn after it is used; a slot answer since then
restores it. 1-in-2 became 3/3 clean.

### Honest limit of the repair

The **model still generated all four restatements** across the sweep. The deterministic
pass repaired them; the `already_stated` section did not prevent them. Same shape as
the farewell rotation (§ round 1) — the deterministic pass is doing the work. The count
is on the scorecard so a repaired run does not read as a clean one.

A cut can remove the wrong sentence; it cannot supply the right one. On a rejection
turn the prompt asks her to acknowledge *and pivot to the replacing slot*; what shipped
was "Fair." — the acknowledgment survived, the pivot was never generated.

### New traps

20. **A guard that licenses is more dangerous than a guard that suppresses.** A false
    positive in `asks_for_recap` does not hide anything — it *permits* the recitation
    the detector exists to stop. That asymmetry is why its pattern is narrow and why
    its false-positive set is nine ordinary turns.
21. **Interrogative guards have to cover every field, not the one that broke.** The
    question guard covered stance and not ownership, so *"what would i need to buy to
    make that work?"* recorded every proposed piece as NOT_OWNED and the prompt then
    told her he had said he did not own them. He asked a question.

---

## 23. Round 7 — three blockers, two of them regressions of items already marked done

Board #22. CD ran a wide live pass and returned three blockers and four findings. The
number that matters is not seven; it is **two** — two of the three blockers were
regressions of behaviour a previous round had closed and I had reported as done.

### Blocker 1 — a cut fired inside a quotation

```
Both do the "looks considered without looking like you tried" thing ALD built its name on.
                                            ^^^^^^^^^^^^^^^^^ scrubbed
```

`scrub_phrase_tics` removed "trying too hard" — correctly, by its own rule — from
inside a phrase Eura was *quoting as a NAME for a look*. The sentence around it stayed
grammatical, so `_is_malformed` saw nothing, `validity_fires` was 0 and `malformed_out`
was null. The report said the turn was clean.

**The general shape, and the reason this one is worth writing down:** the validity check
tests the SENTENCE; the damage was inside a span the sentence does not depend on. No
grammatical test can catch it, because nothing ungrammatical happened. The fix is a
`_quoted_spans` mask — cuts refuse to fire inside quotation — plus `punct_artifact`
extended to `\s` hard against a closing quote, which is the only surface residue a
deleted span leaves.

**A limit, written down rather than papered over:** the ASCII `'` is the same character
opening and closing, so `\s'` matches every legitimate `the 'quiet luxury' look`. That
gap stays open deliberately; firing on correct English is the failure class the design
rule from #16 was written about. The model writes curly quotes.

### Blocker 2 — a spoken "no camera" was not a decline

`camera_declined` was set in exactly ONE place: a UI event the phone reports when the
user dismisses the sheet. Nothing read the user's WORDS. So:

> **user:** nah im not turning the camera on. just tell me what works
> **eura:** …want to show me how it's sitting?      ← two turns later

The flag stayed False all session. Fixed with `declines_camera` (spoken refusal) wired
into `_take_camera_marker`, which now also enforces the one-invite-per-session cap.

Two things the fix has to get right, and both have tests:
- **`cut_camera_invite` takes the sentence, not just the marker.** Stripping the marker
  alone leaves the ask standing as text with no camera behind it — the "ask into a
  void" the miss-logger already warns about.
- **It never empties a turn.** If the invite IS the whole reply it stands. Silence is
  worse than a suppressed-but-spoken invite; same rule the repeat-question and
  restatement passes follow.

The false-positive set is eight ordinary turns, and it is not decoration: a false
positive silences the camera for a whole session, and the camera is how she gets the
read that beats a chatbot.

### Blocker 3 — the seeded closet never reached item state

`wardrobe_knowledge` reached the coaching prompt and stopped there. Item state never
saw it. Every row of `conversation_state` on a warm run read `ownership=unknown`, and
the consequence was not cosmetic: a tan linen shirt he **owns** was recorded
`not_owned` with `needs_purchase` TRUE, and the recap renders off that field. She
offered to help him buy a shirt hanging in his wardrobe.

`seed_from_wardrobe` folds it in, as **UNCONSIDERED / OWNED** — owning something is not
choosing it, which is the distinction A6 is built on. A later "I got rid of it" still
wins; the closet is a prior, not a fact.

**Why sixteen green packs could not see it: every one of them ran `--cold`.** A cold
session has no closet to lose. See § *the process note* below.

### Findings 4–7, briefly

4. **`observe_eura_turn` read two things that are not proposals.** "For ALD try Rowing
   Blazers or Noah NYC" put a *blazer* on the table (brand name), and "linen or light
   wool, **not a dark business suit**" put a *suit* on it (the negative half of a
   contrast — the thing to avoid). `eura_proposed_last_turn` is the referent for a bare
   "yeah that works", so both attach his acceptance to a garment nobody offered.
5. **Two occasions in one breath were one row.** "my brother's wedding saturday and a
   deposition the day before" registered as a single occasion whose name was the whole
   sentence. The split only fired across sentences. A7 exists for precisely this case.
6. **An occasion renamed itself mid-session.** The classifier returned `date` one turn
   and `date night` the next and the active occasion flipped between them. `find`
   already resolved both to one registry row, so the registered name now wins. This is
   defect 5's mechanism (a floor occasion losing its identity) arriving by a second
   route — which is why the fix carries defect 5's assertions alongside its own.
7. **`begin_rewrite_capture` cleared its own dict and not `LAST_CALL_CAPTURE`.** On a
   canned path (commerce deflection, handler fallback) the model is never called, so
   the field held the PREVIOUS turn's `llm_resp_chars` — 242 against a `resp_chars_in`
   of 151. A turn the model never saw, carrying a plausible number, in the exact
   channel I2 uses to tell a generation failure from a post-processing one. PRESENT-vs-
   ZERO again: `None` has to be reachable.

### The process note, which is the real finding

CD's words: *"add at least one WARM pack with a seeded closet and one pack whose
utterances were not written from a known defect — otherwise the sweep is testing the
fixes rather than the product."*

That is the correct diagnosis of why seven defects survived sixteen green packs. Every
pack ran `--cold`, one persona per sweep, and every utterance in every pack was written
**from a defect we had already seen**. A suite built that way regresses well and
discovers nothing. Two packs answer it:

- **`warm_closet`** — runs WITHOUT `--cold`. Blocker 3 is invisible to any cold run.
- **`open_ended`** — written from no known defect at all: a vague opener, a half-answer,
  a tangent, a change of mind, and a question that is not about clothes. It carries no
  assertions beyond the standing gates, deliberately. Inventing acceptance criteria for
  a shape nobody has run is how you get criteria that measure the wrong thing. It
  exists to be **read**.

### New traps

22. **A cut can be invisible to a grammatical check.** If a suppressor can fire inside
    a span the sentence does not depend on — a quotation, a parenthetical, a list item
    — then "the output is well-formed" is not evidence the output is correct. Mask the
    span; do not strengthen the grammar check.
23. **A flag with one writer has one failure mode: the other route.** `camera_declined`
    was correct for every UI dismissal and blind to every spoken one. When a piece of
    state can be reached from both the app and the conversation, both have to write it.
24. **Green packs measure the packs.** Sixteen passing scenarios, all cold, all one
    persona, all authored from known defects, found none of the three blockers. Suite
    coverage is a claim about the input distribution, not about the code.
25. **A fix can arm a gate that has never run.** Blocker 3 marked items `owned` for the
    first time, so the hard gate keyed on ownership had never once executed its match
    arms against real input. Two false positives in two runs. When a change makes a
    dormant detector live, that detector is new code and needs reading like new code.
26. **The sweep is not the last word on a gate it just turned on.** Both warm-pack
    failures were the detector being wrong, not Eura. A red gate is a question, not a
    verdict — read the turn before you touch the model's behaviour.

### What the two new packs actually found

Both were green on every gate. Both found something anyway, which is the argument for
them.

**`multi_occasion` — a defect the new packs did not find, but the re-sweep did.** The
repeat-ask cut removed a question and left the sentence that justified it standing
alone: *"That changes how dressed up you actually need to be."* — the entire turn, a
demonstrative with no antecedent. It tripped `repeated_lines` (the same sentence had
shipped intact one turn earlier), so the gate caught the RESIDUE and not the cause.
Fixed: a cut question takes an immediately-following dependent rationale with it, and
the existing never-empty guard then restores the pair — which is right twice over, since
he never answered the question and re-asking it after he picked the dinner is the
conversation resuming, not a repeat.

**`open_ended` — one idea, four turns.** Gates all green. Reading it:

```
T4  High-rise or tuck. Pull your waistband up higher, or front-tuck whatever's on top…
T5  …they just need a tuck or a higher waistband to break the silhouette.
T6  The fit. Most boxy-feeling outfits just need a front tuck — try it…
T7  Try the front tuck tonight and see how it feels.
```

Four consecutive turns of the same advice, in fluent English, past every gate. **A12's
restatement pass keys on `_outfit_key` — it detects a repeated OUTFIT.** This session
never builds one; it is advice, and nothing covers repeated advice.

**Not fixed in this pass, deliberately.** The output is grammatical, on-topic and
correct; what is wrong with it is texture, and texture is CD's call. An advice-repetition
suppressor is also precisely the change class that the density work already ruled
against once (`guidance-tightening-not-a-density-fix`) — it would be a new suppressor on
the coaching loop's substance rather than its form. Flagged for a decision.

The general point stands regardless: **the pack that was not written from a known defect
found a defect class that had no gate.** That is what CD asked for and it worked on the
first run.

**`warm_closet` — the fix armed a gate that had never been able to fire, and it cried
wolf twice.** Before blocker 3 nothing was ever marked owned, so `buy-what-he-owns`
could not fire at all. Seeding the closet turned it on, and it failed the pack twice in
a row on turns where she recommended buying nothing:

```
1st  "…that's a clean, confident look for a client lunch…"     ← `look for a`, the NOUN
2nd  "If you want to add a layer, the navy overshirt on top…"  ← `add a`, styling
```

Both are the same shape and both are in `_PURCHASE_FRAME_RE`:

- **`look for` now needs a subject** — sentence-initial (imperative), or after `to` /
  `you` / `we`. "Then look for a belt" is a deliberate miss; this is a HARD gate and a
  false positive blocks a merge over a sentence that is fine.
- **`add a` is gone entirely, not narrowed.** It was never the right verb here.
  `purchase_claims_for_owned` only ever evaluates a sentence against items he ALREADY
  OWNS, and "add the overshirt" applied to something in his closet is styling *by
  definition*. Every real instance of this defect says pick up / grab / buy / you'll
  need / worth getting.

The passing run shows the fix doing its actual job on turn 1: *"White oxford, cream
chinos, brown leather loafers — that's your lunch. **You've got everything you need
already.**"* She reads the closet now.

One pre-existing gap noticed while in there and NOT fixed: the frame matches
`you're missing` but not `you are missing`. No live instance, so no change — widening a
hard gate on speculation is the same mistake in the other direction.

### Sweep result

**17/17 packs PASS**, after three fixes the sweep itself found (`multi_occasion`'s
orphaned rationale, and the warm pack's two gate false positives). Every turn reached
the model — `turns N/N answered` on every pack.
