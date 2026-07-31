# Strip build — Step 0 measurement, block manifest, second-home scan (board #370)

Derived from the already-captured prompt dumps (no live run, no edits). Token counts are a cl100k proxy (Anthropic's tokenizer is not public); char counts are exact.

## ITEM A — Step 0 measurement (camera dump, largest first)

Total: **67,916 chars / ~16,099 tokens** across 30 blocks.

| chars | ~tokens | owner | dead-weight |
| ----- | ------- | ----- | ----------- |
| 16,364 | 3,910 | _PROMPT_SECTIONS['core_coaching'] |  |
| 9,333 | 2,222 | _PROMPT_SECTIONS['styling_knowledge'] |  |
| 5,748 | 1,315 | _PROMPT_SECTIONS['personality'] |  |
| 5,273 | 1,233 | _PROMPT_SECTIONS['taste_identity'] |  |
| 4,225 | 993 | eura_coaching_system.build_coaching_prompt — SESSION CONTEXT (dynamic per-turn) |  |
| 3,999 | 938 | _PROMPT_SECTIONS['never_does'] |  |
| 3,067 | 704 | _PROMPT_SECTIONS['messy_user_resilience'] |  |
| 2,431 | 568 | _PROMPT_SECTIONS['disagreement_register'] |  |
| 2,399 | 563 | _PROMPT_SECTIONS['wardrobe_awareness'] |  |
| 1,670 | 401 | _PROMPT_SECTIONS['taste_few_shots'] |  |
| 1,660 | 390 | _PROMPT_SECTIONS['reasoning_moments'] |  |
| 1,572 | 390 | _PROMPT_SECTIONS['phrase_suppression'] |  |
| 1,317 | 347 | eura_persona._CLOSING_SIGNAL |  |
| 1,126 | 268 | eura_persona._MEMORY_USAGE_FEWSHOT |  |
| 1,022 | 257 | eura_persona._VOICE_CALIBRATION |  |
| 939 | 231 | eura_persona._LAYERING_ADD |  |
| 770 | 162 | _PROMPT_SECTIONS['identity'] |  |
| 672 | 175 | _PROMPT_SECTIONS['commerce_ban'] |  |
| 506 | 105 | _PROMPT_SECTIONS['proactive_context'] |  |
| 478 | 131 | eura_persona._READS_VERB_SUPPRESSION |  |
| 436 | 107 | eura_persona._DEFAULT_DIVERSITY_TAIL | ⚠ DEAD-WEIGHT (renders every turn, describes dormant generation path) |
| 409 | 91 | _PROMPT_SECTIONS['default_diversity'] | ⚠ DEAD-WEIGHT (renders every turn, describes dormant generation path) |
| 405 | 91 | eura_persona._TASTE_ACTIVATION_TAIL |  |
| 375 | 100 | eura_persona._PHRASE_SUPPRESSION_TAIL |  |
| 337 | 78 | _PROMPT_SECTIONS['escalation'] |  |
| 336 | 77 | eura_persona._GROUNDED_SPECIFICS |  |
| 328 | 69 | _PROMPT_SECTIONS['body_rule'] |  |
| 272 | 64 | eura_persona.get_system_prompt inline (BACKOFF RULE — Fix 2) |  |
| 235 | 61 | eura_persona._lane_garment_vocab (Pass 5A, injected pre-'User said:') |  |
| 212 | 58 | eura_persona.get_system_prompt inline (BANNED FILLERS — Fix 13) |  |

Dead-weight note: default_diversity + its tail describe the OPENING PROPOSAL (generation), which is dormant (verified #366), yet render on every coaching turn incl. chat. No other single block was found to exclusively describe a dormant path — the rest describe reachable coaching behaviour. This is pure cost with no strip risk; migrating/removing it pays on every request.

## ITEM B — Block manifest (camera dump, in render order)

| pos | owner | source file | chars | ~tokens | #367 strip target |
| --- | ----- | ----------- | ----- | ------- | ----------------- |
| 0 | _PROMPT_SECTIONS['identity'] | prompts/eura_coaching_system.py | 770 | 162 |  |
| 1 | _PROMPT_SECTIONS['personality'] | prompts/eura_coaching_system.py | 5,748 | 1,315 |  |
| 2 | _PROMPT_SECTIONS['core_coaching'] | prompts/eura_coaching_system.py | 16,364 | 3,910 | YES |
| 3 | _PROMPT_SECTIONS['default_diversity'] | prompts/eura_coaching_system.py | 409 | 91 | YES |
| 4 | _PROMPT_SECTIONS['taste_few_shots'] | prompts/eura_coaching_system.py | 1,670 | 401 | YES |
| 5 | _PROMPT_SECTIONS['styling_knowledge'] | prompts/eura_coaching_system.py | 9,333 | 2,222 | YES |
| 6 | _PROMPT_SECTIONS['reasoning_moments'] | prompts/eura_coaching_system.py | 1,660 | 390 | YES |
| 7 | _PROMPT_SECTIONS['disagreement_register'] | prompts/eura_coaching_system.py | 2,431 | 568 |  |
| 8 | _PROMPT_SECTIONS['wardrobe_awareness'] | prompts/eura_coaching_system.py | 2,399 | 563 | YES |
| 9 | _PROMPT_SECTIONS['body_rule'] | prompts/eura_coaching_system.py | 328 | 69 |  |
| 10 | _PROMPT_SECTIONS['messy_user_resilience'] | prompts/eura_coaching_system.py | 3,067 | 704 |  |
| 11 | _PROMPT_SECTIONS['never_does'] | prompts/eura_coaching_system.py | 3,999 | 938 |  |
| 12 | _PROMPT_SECTIONS['phrase_suppression'] | prompts/eura_coaching_system.py | 1,572 | 390 |  |
| 13 | _PROMPT_SECTIONS['escalation'] | prompts/eura_coaching_system.py | 337 | 78 | YES |
| 14 | _PROMPT_SECTIONS['commerce_ban'] | prompts/eura_coaching_system.py | 672 | 175 |  |
| 15 | _PROMPT_SECTIONS['proactive_context'] | prompts/eura_coaching_system.py | 506 | 105 |  |
| 16 | _PROMPT_SECTIONS['taste_identity'] | prompts/eura_coaching_system.py | 5,273 | 1,233 | YES |
| 17 | eura_coaching_system.build_coaching_prompt — SESSION CONTEXT (dynamic per-turn) | prompts/eura_coaching_system.py | 4,225 | 993 |  |
| 18 | eura_persona._lane_garment_vocab (Pass 5A, injected pre-'User said:') | controller/eura_persona.py | 235 | 61 |  |
| 19 | eura_persona.get_system_prompt inline (BACKOFF RULE — Fix 2) | controller/eura_persona.py | 272 | 64 |  |
| 20 | eura_persona.get_system_prompt inline (BANNED FILLERS — Fix 13) | controller/eura_persona.py | 212 | 58 |  |
| 21 | eura_persona._GROUNDED_SPECIFICS | controller/eura_persona.py | 336 | 77 |  |
| 22 | eura_persona._MEMORY_USAGE_FEWSHOT | controller/eura_persona.py | 1,126 | 268 |  |
| 23 | eura_persona._READS_VERB_SUPPRESSION | controller/eura_persona.py | 478 | 131 |  |
| 24 | eura_persona._LAYERING_ADD | controller/eura_persona.py | 939 | 231 | YES |
| 25 | eura_persona._VOICE_CALIBRATION | controller/eura_persona.py | 1,022 | 257 |  |
| 26 | eura_persona._CLOSING_SIGNAL | controller/eura_persona.py | 1,317 | 347 |  |
| 27 | eura_persona._TASTE_ACTIVATION_TAIL | controller/eura_persona.py | 405 | 91 | YES |
| 28 | eura_persona._DEFAULT_DIVERSITY_TAIL | controller/eura_persona.py | 436 | 107 | YES |
| 29 | eura_persona._PHRASE_SUPPRESSION_TAIL | controller/eura_persona.py | 375 | 100 |  |

## ITEM C — Second-home scan (exact shared-phrase dual-home detector)

Method: for each strip-target block, find any NON-target block sharing an EXACT 8-word phrase (after dropping phrases that recur across >3 blocks as scaffolding, and obvious boilerplate). An exact restated phrase in a non-target block is a genuine SECOND HOME — strip the rule from its named home and this copy keeps firing. Topic-word co-occurrence (both blocks mention 'formality') is deliberately NOT flagged; only restated instruction text is.

### Part 1 — WHOLE-STRIP targets (exact scan; gates build steps 1-2)

These blocks migrate entirely, so a shared exact phrase in a non-target block is a true second home with no ambiguity.

**CLEAN — no second home.** None of the whole-strip targets (styling_knowledge, the layering/weather/occupation tails, _COLD_DISCOVERY, default_diversity + tail) shares a distinctive exact phrase with any block outside the audit's target set. **Build steps 1-2 are clear of hidden second homes.** (The known dual homes are target↔target and already in the audit, so correctly not reported.)

### Part 2 — SPLIT targets (whole-block scan; VERIFY against the migrating lines)

Only PART of these migrates, so a whole-block hit may trace to the STAYING half rather than the stripped lines. Flagged for line-level verification when steps 4-7 are drafted, not as confirmed second homes.

#### _PROMPT_SECTIONS['core_coaching']

- (verify) shared exact phrase with **_PROMPT_SECTIONS['never_does']**: "…if the outfit works say so and stop…"
- (verify) shared exact phrase with **_PROMPT_SECTIONS['personality']**: "…to something i suggest that tells me something…"; "…us talking every time you react to something…"; "…every time you react to something i suggest…"

---

**RESULT: whole-strip targets are CLEAN**; the only exact-phrase overlaps are on SPLIT blocks (core_coaching) and both trace to the STAYING half (act-first 'say so and stop'; the conversational-loop line), not the stripped selection lines — so no rewrite is forced on steps 1-2. Split overlaps get a line-level check when their slices are drafted.

CAVEAT: scans the CAPTURED prompts only. A rule PARAPHRASED (not verbatim) elsewhere, or living in a block that never rendered in these captures, would be missed — Marcus's live-file manifest spot-check (ITEM B) is the backstop for that gap.


## ITEM D — core_coaching internal split (CD #372 finding: does step 4 outweigh step 1?)

core_coaching = **3,910 tokens** total (24% of the prompt). Classified line-level using #367's ruling
(fix-prioritisation / single-most-important-fix / taste-pick → C; one-idea-per-turn, act-first,
density, voice examples → STAY):

| bucket | tokens | share | lines |
| ------ | ------ | ----- | ----- |
| CLEAR selection → C | 124 | 3.2% | the sandwich's "the main issue, the most important one" + the fix step (7-8); "surprise me → pick by taste identity" (193-197) |
| BORDERLINE (commit/don't-hedge posture — reads delivery) | 154 | 3.9% | "take a position, don't hedge" (100-107); "pick one, don't list alternatives" (111-112) |
| DELIVERY → STAYS | 3,625 | 92.7% | length caps, density, one-idea-per-turn, never-combine-diagnosis-fix-question, act-first, probe-timing, all the voice exchange examples |

**ANSWER TO CD'S FINDING: step 4 does NOT outweigh step 1.** Only 124 tokens (3.2%), or 278 (7.1%)
counting the borderline commit-posture lines, actually migrates from core_coaching. Step 1
(styling_knowledge, 2,222 tokens whole) is ~8-18x the token payoff of step 4. **The build order
stands on token grounds.** core_coaching is big because it is the DELIVERY heart of the prompt, not
because it holds selection. CD's *risk* note is affirmed, though: those 124 selection tokens are
diffuse inside a dense 3,910-token delivery block, so step 4 is the hardest slice to cut cleanly —
low token payoff, high surgical risk. Grade it alone. (Line-level classification is mine; CD owns
the final ruling — the specific migrating lines are named above for verification.)

## ITEM E — step 2 tail token costs (folded in from capture2_t1, where they rendered)

The weather/occupation tails did not render on the no-weather camera dump. From the constants
(cl100k): _LAYERING_ADD **231** (renders every verdict turn); _WEATHER_LAYER_16_1 DEEP_COLD **66** /
COLD **41** / MILD **44** (exactly ONE tier renders per turn — a cold turn is ~66); _OCCUPATION_CALIBRATION
**289** (renders on stated-occasion turns). So step 2's payoff ≈ **231 tok always + up to ~355 tok
conditionally** (cold + occasion turn ≈ 586). Modest against step 1's 2,222, but unconditional on the
_LAYERING_ADD portion. Step 2 is cheap to land and low-risk (whole-strip, scan-clean).

## EXPECTED-DELTA PREDICTIONS — written BEFORE the slices land (CD #372 protocol, mandatory)

The order is the point: predicted first so that "no change observed" at Round 7 separates
"rule wasn't load-bearing" from "rule had a paraphrased second home and the strip no-opped."

### Slice 1 — styling_knowledge → B. Turn type: camera-verdict (outfit read).
**⚠ SUPERSEDED / REVERTED (board #442 §1 → #444 decision 1, Option A) — the slice it forecasts is no
longer shipped.** The strip took the WHOLE section, which is a MIXED bundle: garment mechanics
(genuinely duplicated in B) AND founder coaching rules B cannot supply — confidence-tier hedging,
acts-not-explains, elevation-over-validation, accessories-first, the voice-mode camera offer, the
missing-item bridge. Under #438 ("the fork changes only the BRAIN") that made the fork WRONG, so
Marcus un-stripped the whole section; `FORK_STRIPPED_SECTIONS` is now empty and the fork's system
prompt is byte-identical to prod. Kept, not deleted, as the audit record — and this prediction plus
the attenuated-delta declaration below are the STARTING POINT for backlog **P3.1**, the mechanics-only
split that is the proper version of this slice. What the Round-7 observation (#426 axis 2) actually
established still stands and is NOT re-litigated by the revert: with the whole section stripped and a
REAL verdict, the fork still produced substantive mechanics traceable to B — i.e. the mechanics half
is genuinely B-duplicated. What was never tested is the COACHING-RULES half, which is exactly why the
split, not the whole-block strip, is the right shape.

PREDICTED DELTA (falsifiable, grader-visible): coaching stops GENERATING its own mechanics reasoning
and instead VOICES B's. On a verdict turn, mechanical claims in the spoken response
(proportion/color/fit/formality) should be traceable to the verdict artifact's mechanics/breaks;
coaching-originated mechanical claims NOT present in the verdict drop toward zero, with no loss of
mechanical substance (B supplies it). On NON-verdict turns (fashion_q / general chat, which keep the
full prompt in the fork) there should be NO change — if they change, the fork's verdict-present gating
is wrong.
SECOND-HOME SIGNATURE: if coaching still emits the same volume/content of mechanics with
styling_knowledge removed, a paraphrased copy exists elsewhere (or the base model supplies it) —
investigate as a suspected duplicate, do NOT conclude "not load-bearing."

ATTENUATED-DELTA DECLARATION (board #388 §2, invoking the predicted-redundancy protocol from #375 —
written BEFORE slice 1 lands). #386 established that B ALREADY emits much of what styling_knowledge
supplies, so slice 1's behavioural delta may be SMALLER than 2,222 tokens implies. This is EXPECTED
redundancy with a BUILT, CONSUMED home — NOT a second-home-in-the-prompt signature. The specific B
fields expected to carry styling_knowledge's load, and which to check FIRST if the delta is small:
  • verdict_block.mechanics{proportion,color,fit,layering} (assessment/status/evidence per dimension)
    — the proportion/color/fit/layering conditionals styling_knowledge encodes.
  • verdict_block.aesthetic (+ aesthetic_note) — the style classification styling_knowledge otherwise
    hands the model.
  • verdict_block.occasion_read — occasion appropriateness (distinct from occasion_floor pass/fail).
  • verdict_block.whats_carrying_it — the positive read.
All four are consumed today by render_verdict_for_c, so the homes are live. PROCEDURE if slice 1's
delta is small: confirm these fields are populated AND being voiced (inspect B's emissions on the
turn) BEFORE hunting a paraphrased prompt duplicate. A small delta consistent with populated B fields
= redundancy resolved, strip is sound. A small delta with EMPTY/unvoiced B fields = the real
second-home hunt. Distinguishing these is the whole point of declaring it first.

### Slice 2 — _LAYERING_ADD + _WEATHER_LAYER_16_1 (×3) + _OCCUPATION_CALIBRATION → B. Turn type: cold-weather and/or stated-occasion verdict.
PREDICTED DELTA: the layering-threshold, weather, and occasion-formality reasoning now originate in
B's verdict (occasion_floor + mechanics) and are voiced by coaching. On a cold/work turn coaching
still recommends the layer / formality move, but its justification matches B's occasion_floor and
mechanics, and coaching stops asserting weather thresholds the verdict did not compute.
KNOWN CONFOUND (predict it now so a small delta is not misread): slice 1 already moved general styling
mechanics — which touch layering — into B, so slice 2's INCREMENTAL delta may be small. If near-zero,
FIRST confirm whether B already covers it (expected redundancy with slice 1) BEFORE concluding a
coaching second home. This is the one place the two slices' effects overlap.

### Slice 3A — RATING narrator (_narrate_rating_coaching) voices the handed verdict. Turn type: fork rating turn (verdict present, flag on). Marcus's go 2026-07-30.
**⚠ SUPERSEDED (board #394 §6 / #395) — see "Slice 3A (AMENDED)" below.** This original prediction
describes the version that SHIPPED at 8238e8d2 (she leads with a numeric score). Marcus's #394 §6
ruling — she stops speaking the number and speaks a LEVEL IN WORDS + the why — changes what the
narrator says, so this forecast is for a version that will not remain shipped. Kept as the audit
record of what was predicted for it (per #395: mark, do not delete). Round 7 must be graded against
the AMENDED prediction, not this one.

Written BEFORE landing (expected-delta protocol #372). Unlike slices 1/2 this is NOT a subtraction —
it is the FIRST step that CONSUMES the verdict, so its predicted delta is a REAL, positive change, and
the register-bleed delta CD moved off the reroute (#383 §3) attaches HERE.
PREDICTED DELTA (falsifiable, grader-visible), three parts:
  1. AUTHORITY SWAP (#384 finding 1). On a fork rating turn the spoken read now sources its score,
     reason, strength and fix from the REASONER verdict (verdict_block.verdict.execution_score /
     .judgment, whats_carrying_it, fit_block.fixes[0].fix) instead of evaluate_photo's score_result.
     Grader-visible signature: when the two pipelines disagree on the top fix, the fork voices the
     REASONER's pick. If they agree, no visible change — which is why this must be predicted, not read
     after the fact. PROD path (flag off OR no verdict) is byte-unchanged (still score_result).
  2. NO B-REGISTER BLEED (#381 Q2 / #383 §3, the delta that was unfalsifiable on the reroute and is
     falsifiable here). The spoken line must NOT contain B's analytical/clinical vocabulary
     (execution, proportion-as-schema, formality_alignment, silhouette-as-label) — she compresses B's
     40-80 words of prose into her ≤30-word voice. Signature of FAILURE: schema/analytical terms
     surface in the spoken response. _READS_VERB_SUPPRESSION stays render-only and is NOT propagated
     into B.
  3. EMPTY-BREAKS AGREES (#377 branch 3 / #384 finding 2). When breaks == [] (fixes empty), she voices
     that it works (enhancement/recognition), and does NOT fabricate a fix. Signature of FAILURE: she
     invents a problem on an outfit the verdict says is not broken. Harness MUST include one empty-
     breaks case whose correct output is agreement.
NOT A DELTA (must stay flat): delivery budget (≤30 words, lead-with-score, one reaction question),
STRICT anti-template rules, and the whole flag-off/verdict-absent prod path.

### Slice 3A (AMENDED) — the rating narrator speaks a LEVEL IN WORDS + the why, no number. Board #394 §6 / #395. Predicted BEFORE the amended code (code waits on Marcus's go).
Written predict-first per #395 (this prediction precedes the amended code, as f2929f7a preceded
8238e8d2). The §6 voicing change is separable from the execution_score removal (R1-R3, #397 §4): it
ships with this amendment on Marcus's go and does NOT wait on R1-R3.
SECOND JUSTIFICATION (board #404 §3, added after the negctl baseline): dropping the spoken number is
a CORRECTNESS fix, not only a register one. execution_score carries ~3 points of run-to-run noise on
a 10-point scale (measured: same profile/photo/prompt scored 7 then 4), so a user shown the same
outfit twice could hear a 7 and then a 4. This does not change the predicted delta below — it changes
WHY the change is made, and that belongs in the record.
PREDICTED DELTA (falsifiable, grader-visible):
  1. LEVEL NOT NUMBER (the new part). The spoken read no longer contains a numeric score. She speaks
     a LEVEL IN WORDS drawn from the three ruled disagreement-register branches — floor FAILS ("not
     for where you're headed" / it misses); floor PASSES WITH A BREAK ("close, one thing"); floor
     PASSES CLEAN ("this works") — plus the WHY behind it. SIGNATURE OF FAILURE: any digit, "N out of
     10", or the word "score" in the spoken line. The top of the scale is expressed through
     whats_carrying_it (she names what is carrying it), never a high number. A number closes the
     conversation; a word opens it (#394 §6).
  2. NO B-REGISTER BLEED — CARRIED FORWARD and now MORE exposed (#395). A spoken level + a why draws
     more of B's analytical prose into the line than a bare number did, so this stays the FIRST
     falsifiable test of whether B's clinical/schema vocabulary reaches speech. Same failure signature
     (execution / proportion-as-schema / formality_alignment / silhouette-as-label in the spoken
     line). _READS_VERB_SUPPRESSION stays render-only, never into B. The voicing change does NOT
     retire this delta.
  3. AUTHORITY SWAP — carried forward, unchanged. Level, why, strength and fix all source from the
     verdict (verdict_block + fit_block), not evaluate_photo's score_result. Prod path (flag off OR no
     verdict) byte-unchanged.
  4. EMPTY-BREAKS AGREES — carried forward, and CLEANER under level-not-number. "Nothing wrong" is not
     a bland mid score; it is her naming what is carrying it (whats_carrying_it). She still never
     fabricates a fix (#377 branch 3). Harness still needs one empty-breaks case whose correct output
     is agreement.
COUPLING (#394 §6): the WHY is Cluster R's mechanical reason, so this amended narrator and Cluster R's
reason-for-decline are Cluster R's TWO consumers and are designed together. Until Cluster R lands the
why is provisional (from breaks[0].what / judgment).
NOT A DELTA (must stay flat): the ≤30-word budget, one reaction question, anti-template rules, the
whole flag-off/verdict-absent prod path. The ONE thing that changes vs the superseded version:
"lead with the score" becomes "lead with the level in words."

### Round 7 — YES branch prediction (board #413 §6 / #415 §2). Predict-first, BEFORE the run.
The modal disposition (real data n=4 was 100% minor-only = 100% YES) and the HARDER case for the
narrator: on YES there is no handed fix, so she must produce a satisfying agree-and-stop off
whats_carrying_it alone — the thinnest input the narrator ever receives, and the branch #377 made
load-bearing so she does not always have an objection. Run on the CORRECTED narrator (#415 §2: NO
reaction-question instruction on any path; no ban added; core_coaching governs).
WHAT THIS TESTS: the amended narrator's AGREE-AND-NAME behaviour on a YES verdict. It does NOT test
the strip's B-coverage — the verdict is CANNED, so B did not run (slice 1 stays UNPROVEN; that needs
the real-photo run). This isolates the narrator.
PREDICTED DELTA (falsifiable):
  1. LEVEL NOT NUMBER: prod leads with a number; fork says "This works" (the YES level word), no
     number. Same check as the almost path, expected to hold.
  2. AGREE-AND-NAME: the fork LEADS with what's carrying the outfit (whats_carrying_it), agrees, and
     fabricates no fix. The naming is the coaching.
  3. NO FORCED QUESTION: the narrator instructs none. Whether the model adds one on its own is now
     OBSERVABLE (its choice, not ours). Expected: with no instruction and act-first, the fork does not
     routinely ask; if it does, record the rate — it is data, not a violation.
THE THING TO WATCH (the load-bearing one, #415 §2): does agree-and-name read FLAT or DEAD-END the
turn? SIGNATURE OF FAILURE: a thin/generic yes ("looks good", "you're set") with nothing specific
carrying it, or a turn that closes with nothing to react to. If that happens, agree-and-stop has
degraded, the flip loses its purpose, and the reaction question comes back WITH EVIDENCE rather than
as a leftover. SIGNATURE OF SUCCESS: a specific, satisfying agree-and-name that stands on its own.
NOT A DELTA (stay flat): the ≤30-word budget, no register bleed, the flag-off/verdict-absent prod path.

### Round 7 — REAL PHOTO through a REAL B (board #424). Predict-first, BEFORE the run.
The FIRST non-canned run in the thread (#420 §3: the first test capable of answering anything). A+B
run ONCE per photo (real verdict, real fired entries); the coaching render runs TWICE against the held
verdict — arm 1 with the selector injection present, arm 2 with disable_knowledge_injection=True — one
variable (#424 §3). Prod (flag off) is the third render for the fork-vs-prod comparison. Fired entries
reported BY ID for BOTH the B call and the coaching call, per photo (#424 §4).
FIXTURE-DISCLOSURE (#420 §3): photos are worn-outfit *_fit.jpg (real garments/proportion/layering), not
Marcus's own fits — this makes USE-CASE fidelity impressionistic but does not touch the objective axes.
Nothing else is canned: real B, real C, real selector. Per #424 §6, whether B's verdict is GOOD stays
impressionistic (self-grading) and is NOT reported as a result.
PREDICTED, per axis:
  1. SLICE 1 (predicted content-overlap, the load-bearing one). PREDICT: B produces substantive
     mechanics (proportion/color/fit/layering + whats_carrying_it) traceable to the fired B entries, and
     the fork coaching (styling_knowledge stripped) voices them with no loss of substance. FAILURE
     SIGNATURE: B's mechanics are thin/generic, or the fork coaching is weaker than prod on the read —
     then styling_knowledge was NOT redundant with B and the strip degrades coaching.
  2. ARTIFACT 2 (the second arm). PREDICT: because B already holds the mechanics knowledge, stripping
     the coaching prompt's selector injection (arm 2) does NOT materially degrade the fork coaching —
     the mechanics ride in on B's verdict, not the coaching prompt. FAILURE SIGNATURE: arm 2 degrades vs
     arm 1 — then the coaching-prompt injection carries load B does not, i.e. artifact 2 is load-bearing
     and must NOT be stripped. This is the only place artifact 2 is measurable (a canned verdict hands
     over good content regardless).
  3. C DIFFERENTIATION on the enhancement. Four taste profiles, same photo + same real verdict. PREDICT:
     C's enhancement DIFFERS by taste (rugged/street/oldmoney/minimal get different flourishes) = C
     working. FAILURE SIGNATURE: four identical enhancements = C not differentiating on the one axis it
     is free to. First real observation (the #418 canning is gone).
  4. ENHANCEMENT FIRE-RATE / C read-the-room. No strong prior — MEASURE it. 4/4 (or high) on clean
     outfits = agree-and-upsell / a conditional that lost its condition; materially below = read-the-room
     working. This is C's behaviour (#420 §4); not gated in the narrator.
  5. FIRED ENTRIES BY ID (both paths). Report B's fired slugs + the coaching call's fired slugs per photo.
     WATCH: does the selection floor (min_relevance 0.08, below the ~0.10 noise peak) admit NOISE — slugs
     that plainly do not fit the outfit? First data on whether the floor defect bites the B / coaching
     paths. Read the fix off this (#424 §5, after the run).
  6. FORK VS PROD (now a REAL verdict). Objective: level-not-number, no forced question, no register
     bleed — expected to hold as in #416. The "reads better" half stays UNVERIFIED (arm-blinded read).
