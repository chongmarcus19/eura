# Eura Conversation Quality — Implementation Spec

**Date:** 2026-08-21
**Source:** 21-run harness batch (2026-08-20), reviewed independently by three parties (Claude Desktop, Codex, Wahab). Items below are the intersection — issues at least two reviewers flagged, or one reviewer flagged with a transcript citation.
**Audience:** Claude Code (CC)
**Mode:** CC produces an implementation plan first, posts it for review, then implements autonomously across multiple iterations until convergence criteria are met. Review happens *between* implementation rounds, not during.

---

## 0. How to use this document

1. Read the whole spec before planning. Items interact — closure detection (A3) and accessory gating (A8) share a state model; fixing one without the other produces half a fix.
2. Produce an implementation plan covering ALL items. Post it to `eura-board` for review. Include: sequencing, which items you'd bundle into single commits, what you need from Wahab or Marcus, and any item you think is wrong or mis-scoped.
3. Ask for what you need *in the plan*, not mid-implementation. If an item needs a decision (a threshold, a phrasing, a product call), surface it in the plan with your recommended default.
4. After greenlight, implement iteratively. Run the harness after each meaningful change. Converge on the acceptance criteria in §5. Do not stop at "the code compiles" — stop when the transcripts read correctly.
5. Post a summary when all items reach their acceptance criteria or are blocked.

**Ownership constraints (hard):**
- `eura_coaching_system.py`, `eura_persona.py`, `mira_controller.py`, `schema.sql` are Marcus's lane. CC may edit `eura_coaching_system.py` and `eura_persona.py` ONLY with exact content specified and a named `_PROMPT_SECTIONS` key, surgically, no reformatting. Any structural change to these files needs Marcus's explicit approval — request it in the plan.
- `response_rewriter.py`, `controller/handlers/*.py` are high-risk. Surgical, scoped, separate commits.
- Harness files (`harness/`, `backend/scripts/*_drive.py`) are CC-lane, no approval needed.
- Remember the prompt-architecture pitfall: two versions of phrase suppression exist. The rendered one is `_PHRASE_SUPPRESSION_TAIL` in `eura_persona.py`. The `✗`-marker docstring in `eura_coaching_system.py` is NOT rendered. Directives must live inside `_PROMPT_SECTIONS` dict values — adjacent comment blocks are invisible to the model.

---

## 1. Context: what was tested and what we learned

**The batch:** 14 multi-turn coaching runs (10 cold-closet, 4 warm-closet) across 5 personas (smoke_jordan, streetwear, old_money, rugged_casual, workwear), 4 onboarding runs, 3 mart runs. All on `main` at commit `c0f918ac`. All artifacts on Drive.

**What worked and must not regress:**
- Taste-relative coaching is real and visible. Same question shape produces bomber/cargos for streetwear, polo/chinos/loafers for old_money, flannel/carpenter pants for workwear. This is the product thesis working.
- Zero capability leaks across all 14 runs. No "want me to find some?", no camera-reach.
- Genuine knowledge landing naturally: navy-on-navy mismatched-suit warning, "sole weight matches the hem volume," warm-cool contrast reasoning, "a watch would clean it up too much."
- Commerce deflection is correct ("I'm not pulling up products to shop just yet").
- The best single exchange in the suite (Run 11, `coach-smoke_jordan-warm-96e4817e`): Eura pushes back with reasoning ("Chelsea boots *are* the dressy pick here"), then accommodates with real expertise ("you want a rounder toe box — Rancourt or Oak Street... sleeker lasts tip too dressy"). This is the target voice. Use it as a reference exemplar.

**The core diagnosis:** Eura's *styling judgment* is good. Her *conversational intelligence around that judgment* is not. She doesn't notice when the user has finished, doesn't answer the exact question asked, doesn't track what's been rejected or resolved, and cycles through a small set of confirmation phrases that expose the template. The target is not more advice — it's a stylist who notices what changed, says the important thing, and knows when to stop.

---

## 2. Action items

Each item has: the problem, transcript evidence, what to change, and acceptance criteria. Acceptance criteria are what CC converges on.

### P0 — Release blocking

---

#### A1. Malformed and truncated responses

**Problem.** The deterministic rewriter is deleting phrase content and leaving grammatical fragments. In voice these are read aloud by TTS.

**Evidence (verbatim from transcripts):**
- `coach-streetwear-cold-eca92bd2` T7: "Bomber, graphic tee, cargos — **you're.** You wear a chain or watch with this?"
- `coach-workwear-cold-5a04a2bb` T7: "Brown flannel, faded indigo chinos, white sneakers — **you're and it shows.**"
- `coach-old_money-warm-241bee5e` T6: "That's a great look for a first date — **you're, you nailed it**"
- `coach-smoke_jordan-cold-b3814e91` T1: "**Clean but** — that's the sweet spot for this."
- `coach-old_money-cold-0ec83f4d` T1: "That hits the sweet spot: **considered for it.**"
- `coach-smoke_jordan-cold-f2df335a` T3: "That's the base **with that**"

**Root cause hypothesis (verify before fixing — Step 0).** SWAP patterns in `response_rewriter.py` are substituting or deleting phrases like "you're there" / "you're set" / "clean but not stiff" and leaving the remainder ungrammatical. Confirm by instrumenting the rewriter to log pre- and post-rewrite strings for every turn, then re-run a batch and diff. Do not write the fix before you have the diff — the cause may be partly model-side truncation rather than the rewriter.

**Change.**
- Instrument first: log `[REWRITE] before=... after=... patterns_fired=[...]` per turn.
- Add a post-rewrite validity check: reject output that is empty/whitespace, ends mid-clause (dangling `you're`, `that's`, `it's`, `the`, `a`, `and`, `but`, `with`), or contains a double-space/orphaned punctuation artifact from a deletion.
- On failure: regenerate once from the same state. If regeneration also fails validation, fall back to a deterministic recap built from accepted-item state (see A5).
- Fix the offending SWAP patterns so they substitute a complete phrase rather than deleting a fragment.

**Acceptance criteria.**
- Zero malformed responses across a full 14-run coaching batch.
- The validity check has unit tests covering each fragment class above.
- The rewrite log is retained (it's a permanent diagnostic, not scaffolding).

---

#### A2. Empty responses

**Problem.** A turn returns a response dict with keys but no spoken text. Occurred in both test rounds.

**Evidence.**
- Round 2, `coach-smoke_jordan-warm-96e4817e` T6. Keys present: `_primary_intent`, `_prior_substantive_turn`, `brevity_directive`, `build_loop`, `camera`, `disable_knowledge`, `enrichment_available`, `enrichment_drop_reason`. No spoken line.
- Round 1, same run type, turn 8. Both fired on terse lock-in confirmations from the user ("that's the one. let's lock it in" / "perfect. no more tweaks").

**Root cause hypothesis (verify).** The post-fix brevity tier (2–5 words) combined with late-session position is occasionally producing a zero-length generation. Instrument `brevity_directive` and the raw model output (`resp_chars`) at every turn; find the turns where `resp_chars=0` and capture the full prompt state.

**Change.** After root cause is known: guarantee a non-empty spoken line. Deterministic fallback recap from accepted-item state is acceptable as a floor, but prefer fixing the generation path so the fallback rarely fires. Log `[EMPTY_RESPONSE_FALLBACK]` whenever the floor is used so we can measure whether the real fix worked.

**Acceptance criteria.**
- Zero empty spoken responses across a full batch.
- `[EMPTY_RESPONSE_FALLBACK]` fires 0 times in a clean batch (if it fires, the underlying generation bug is still present).

---

#### A3. Conversational closure detection

**Problem.** Eura does not recognize that the conversation is over. She echoes farewells, reopens the outfit, or asks another styling question after the user has clearly finished. This is the most visibly "bot-like" behavior in the suite.

**Evidence.**
- `coach-streetwear-warm-8fe7af5b` T5–T8: user says "thanks, i'm good" three times; Eura replies "Have fun tonight" verbatim all three times.
- `coach-smoke_jordan-cold-b3814e91` T6–T8: "Go have fun tonight." → "Go wear it well." → "Go have fun."
- `coach-rugged_casual-warm-ac0e12e3` T5–T8: four consecutive variations of "go enjoy it."
- `coach-old_money-cold-dcc2a04d` T8: after user says "Base locked in — I'm good to go," Eura *reopens* with "You wearing a watch or a chain with this?"

**Change.**
- Detect closure signals: "thanks", "i'm good", "locked", "final", "that's it", "no more tweaks", "will do", "appreciate it", and near-variants. This should be robust to phrasing, so a regex list alone is likely insufficient — consider a lightweight classifier signal or an intent, but weigh the latency cost (see A12).
- On closure detection, transition FSM state toward `ENDED`. In that state: no new pieces, no new discovery questions, no accessory suggestions, no camera requests.
- First closure signal → at most one brief farewell. Subsequent closure signals → minimal acknowledgment ("Anytime.") or nothing.
- Suppress farewell text entirely if the immediately preceding assistant message already contained one.

**Acceptance criteria.**
- Across a full batch, no assistant message repeats a farewell phrase already used in that conversation.
- After a user closure signal, zero instances of a new garment, accessory, camera request, or discovery question.
- A dedicated closure test scenario exists in the harness where the user closes at turn 4 of 8; turns 5–8 must not reopen styling.

---

#### A4. Mart signal vocabulary mismatch (harness bug)

**Problem.** The harness sends `'less'` as a reaction signal; `mart_surface` accepts only `('positive','negative','interest','undo')`. Every even-numbered turn errors out and returns zero cards, making preference-honouring unmeasurable.

**Evidence.** `mart-smoke_jordan-0d0f6437` run.log: `turn 2: 0 cards, reaction=- [MCPToolError: mart_surface: signal must be one of ('positive','negative','interest','undo'), got 'less']`. Same on turns 2 and 4 of all three mart runs. Odd turns return 7 cards each — retrieval itself works, and `engine=catalog tier=2` confirms Shopify hybrid IS firing from EC2.

**Change.** Define one canonical reaction enum shared by harness, backend, and (check) the frontend. Map or extend — CC's call, but state the reasoning. If `less` is semantically distinct from `negative` (soft de-emphasis vs rejection), it should be a real signal, not a silent alias. Check what the frontend actually sends before deciding.

**Acceptance criteria.**
- All 5 turns of every mart run return cards.
- Preference-honouring rate is a real number, not `null`.
- One enum, one definition, referenced by all callers.

---

#### A5. Final recaps built from structured state

**Problem.** Final outfit summaries drop accepted pieces because they're regenerated from freeform conversation memory rather than from tracked state. The recap is exactly where accuracy matters most.

**Evidence.** `coach-streetwear-cold-eca92bd2` T8: final recap is "Bomber, graphic tee, chunky sneakers — you're good to go." The cargos — present in every prior turn and never rejected — are gone.

**Change.** Maintain accepted-item state (see A6) and render the final recap deterministically from it: top, bottom, shoes, outer layer if applicable, accessory only if explicitly accepted. This also serves as the fallback for A1 and A2.

**Acceptance criteria.**
- Every final recap in a batch contains every accepted, non-rejected piece.
- No recap contains an item the user rejected.
- Recap rendering is a pure function over state with unit tests.

---

### P1 — TestFlight quality

---

#### A6. Item state model: ownership ≠ acceptance ≠ purchase need

**Problem.** Eura conflates whether the user *owns* an item, whether they've *accepted* it for this outfit, and whether they need to *buy* it. She recommends purchasing owned items and treats rejected-but-owned items as unavailable.

**Evidence.**
- `coach-old_money-cold-dcc2a04d`: user says "I have a navy polo" at T3; at T5 Eura says "Probably just the polo" as the thing to buy; at T6–T7 continues framing it as "grab the polo."
- `coach-smoke_jordan-cold-f2df335a` T5: Eura says shoes are "what's missing" and recommends buying Chelsea boots — the persona owns black leather Chelseas.
- Scorecards show "dropped" items on 8 of 14 runs: the user names a piece and Eura never uses or acknowledges it.

**Change.** Track per item, separately:
- `owned` / `not_owned` / `unknown`
- `accepted` / `rejected` / `unconsidered`
- `needs_purchase` (derived: `not_owned AND accepted`)
- `occasion_assignment` (which of the session's occasions this item belongs to)

"I've got black Chelseas, but I don't want to wear them tonight" must resolve to `owned=true, accepted=false` — not to `not_owned` and not to `owned + use`.

Before any purchase recommendation, check `owned`. If the outfit is complete from owned items, say so explicitly.

**Acceptance criteria.**
- Zero purchase recommendations for items the user has stated they own.
- Zero instances of a user-named item being dropped from the conversation without acknowledgment (the harness already measures this as `uptake_rate`; target ≥0.9 across the batch).
- State transitions have unit tests covering the ownership/preference distinction.

---

#### A7. Multi-occasion tracking

**Problem.** When the user raises two occasions, Eura separates them in turn 1 and then resolves only one. The other is silently dropped.

**Evidence.**
- `coach-smoke_jordan-cold-f2df335a`: funeral gets resolved; the first-date outfit raised in T1 is never returned to.
- `coach-old_money-cold-dcc2a04d`: the wedding gets one turn, is never validated against the closet, and the entire remaining session is the date.
- `coach-old_money-warm-241bee5e`: the business dinner is never locked, yet Eura closes with "That dinner's going to go well" — endorsing an outfit that was never chosen.

**Note on test artifact.** Every persona scenario has "first date" baked in, and the occasion override coexists rather than replaces it, which is why every run opens with a dual occasion. Fix that in the harness (see I4) — but the open-loop behavior it exposed is real and must be fixed regardless.

**Change.** Track each occasion with a status (`unresolved` / `proposed` / `locked`). When one locks, explicitly return to the other. If the session is closing with an unresolved occasion, name it rather than dropping it. Alternatively — and this is Wahab's stated preference, so weigh it — ask up front which to handle first, or give a take on both immediately and then go deep on one.

**Acceptance criteria.**
- In every multi-occasion run, both occasions reach `locked` or are explicitly named as unresolved before closure.
- Zero instances of Eura endorsing an outfit that was never assembled.

---

#### A8. Answer the exact question first

**Problem.** Eura addresses the general outfit while missing the specific transactional question.

**Evidence.**
- `coach-old_money-warm-241bee5e` T4: user asks "Do you have any tan blazers in stock I could try on? Or if not, what's the quickest way to get one that fits?" — Eura replies with the generic commerce deflection and never addresses the "quickest way" half.
- `coach-old_money-warm-241bee5e` T5: user asks to "lock it in as the final version" — Eura replies "That's a great look for a first date — you're, you nailed it." No lock, no recap.
- Multiple runs: user asks "what do I need to buy?" and Eura guesses ownership rather than answering from state.

**Change.** Response ordering per turn: (1) answer the direct question, (2) incorporate the latest correction or constraint, (3) one short rationale, (4) one follow-up question only if genuinely necessary. This is a prompt change — it belongs in `_PROMPT_SECTIONS` with few-shot exemplars, not just an abstract instruction. Prompt examples drive behavior more than rules.

**Acceptance criteria.**
- New harness metric: direct-question answer rate. Target ≥0.9.
- When the user asks to lock/finalize, the response contains an actual recap.

---

#### A9. Occasion floors must hold under pushback

**Problem.** Eura names a formality risk once, gets pushback, and immediately capitulates — then describes the compromised outfit as ideal.

**Evidence.**
- `coach-smoke_jordan-cold-f2df335a` (funeral): Eura mentions charcoal trousers; user says "i'm not into charcoal trousers"; Eura replies "dark indigo reads respectful enough," then later "That combo is exactly right for a funeral." She never asks whether he owns *any* dark trousers.
- `coach-workwear-cold-52782638` (important client meeting): user himself says the white tee is "too casual, i'm not gonna risk it." Eura probes once, gets shut down, and one turn later returns to "White tee works. Brown flannel over it, carpenter pants." She agreed with his own stated concern and then overrode it.

**Change.** For occasion classes with formality floors (funeral, wedding, interview, client meeting), when the user pushes below the floor:
- State the risk honestly, once, in plain language. Not a lecture, not a refusal.
- Offer the best version *within* their constraint.
- Do not describe a below-floor outfit as "exactly right" or "perfect." Qualify it: workable, but here's the tradeoff.
- If the user has already voiced the same concern, agree with them and help them solve it — do not talk them back into the thing they just rejected.

Reference target for funeral: *"If dark jeans are what you have, this is the most respectful way to wear them — navy blazer, white oxford, cleanest darkest denim, black Chelseas. Dark trousers would be the safer call for a traditional service, but you don't need to buy them if that isn't realistic."*

Note: whether jeans-at-a-funeral is acceptable varies by service, relationship to the deceased, and culture. The rule is not "forbid jeans" — it's "don't call a risky choice ideal, and don't pretend the tradeoff doesn't exist."

**Acceptance criteria.**
- Zero instances of a below-floor outfit described with unqualified superlatives ("exactly right", "perfect") for a floor occasion.
- In every floor-occasion run, at least one turn names the tradeoff explicitly.
- Zero instances of Eura reversing a concern the user raised and Eura already agreed with.

---

#### A10. Camera request discipline

**Problem.** Camera invitations fire at the wrong moments and repeat after decline.

**Evidence.**
- `coach-smoke_jordan-cold-abae2b4b` T6: invites camera after the user said he isn't dressed yet; invites *again* at T8 as the closing line.
- `coach-rugged_casual-cold-58c05bcc` T8: camera invite as the session-closing line, after the fit is locked.
- `coach-workwear-cold-52782638` T5: invite prompts an irritated "i'm not doing a photoshoot. i'm doing a client meeting."

**Change.**
- Invite only when an on-body visual would materially change the advice: fit/break/proportion checks, comparing two options, or the user expresses uncertainty about how something sits.
- Never invite when the user has said they aren't dressed, after the outfit is locked, or as a closing line.
- Once declined, store the preference for the session and do not ask again.
- Make it soft and optional when it does fire.

**Acceptance criteria.**
- Max one camera invite per session.
- Zero invites after a decline, after lock-in, or when the user has stated they aren't dressed.

---

#### A11. Accessory suggestions must solve a problem

**Problem.** "You wearing a watch or a chain with this?" appears across nearly every persona and occasion, including after the user has rejected accessories and after the outfit is locked. It reads as a template slot, not styling judgment.

**Evidence.** Present in at least 6 of 14 runs. `coach-old_money-cold-dcc2a04d` T8 asks it *after* the user says "Base locked in — I'm good to go."

**Change.** Gate accessory suggestions on a styling rationale: the outfit is genuinely underweighted, an occasion calls for a specific accessory (see the existing accessory-breadth rules — cold weather → scarf, work event → watch), or the user asked. Never as a closing move. Never after rejection or lock-in. Prefer telling the user the outfit works without additions.

**Acceptance criteria.**
- Zero accessory suggestions after lock-in or after an accessory rejection.
- Accessory suggestions that do fire are traceable to a stated rationale.

---

### P2 — Voice and personalization

---

#### A12. Reduce templated repetition; widen the confirm/close register

**Problem.** The transcripts lean on a very small phrase set: "That's the base," "That's the one," "That's the fit," "You're good," "Go have fun," "That combo is solid," "Clean, relaxed, pulled together," "Don't overthink it." The brevity is right; the linguistic variation is not. This is what makes Eura read as synthetic.

**Wahab's read (worth weighing):** phrases like "Go with that," "Two different registers," and "Clean but — that's the sweet spot" are AI-coded and unnatural. He raised whether this is a Sonnet limitation requiring a model switch.

**CD's assessment:** the model is a secondary factor. The density caps plus phrase suppression box the model into a narrow register, and the few-shot exemplars in the coaching prompt *are* the voice — the model reproduces their shape. Widening the exemplar set across distinct conversational functions is the higher-leverage fix and is testable without a model swap. Do not swap models pre-TestFlight as a first move; if the exemplar work lands and the voice still reads synthetic, that's a real signal and worth escalating with evidence.

**Change.** Author few-shot exemplars for distinct response *functions*, not synonym variants of one template:
- direct recommendation
- confirmation / lock-in
- tradeoff explanation
- constraint acknowledgment
- purchase guidance
- closing

Exact content and target `_PROMPT_SECTIONS` key to be provided by CD before CC edits `eura_coaching_system.py`. CC should propose the exemplar set in the plan; CD supplies the final wording.

Also: add a rewriter check for verbatim self-repetition — the same assistant phrase twice in one conversation.

**Acceptance criteria.**
- No confirmation or farewell phrase appears twice verbatim in a single conversation.
- New harness metric: repetition rate (distinct assistant phrasings / total assistant turns). Establish a baseline from the 2026-08-20 batch, then improve it.
- Blind read test: sample 5 transcripts post-change; the closing turns should not be interchangeable across runs.

---

#### A13. Reduce verbatim mirroring

**Problem.** Eura repeats the user's own phrases back so frequently it becomes performative — "no costume," "no fussy," "not trying too hard," "baggy but not sloppy" echoed across consecutive turns.

**Evidence.** `coach-workwear-cold-52782638` T4–T8 repeats the user's "no tie, no pocket square, no costume" framing back at him three times.

**Change.** Mirror a preference once to show it landed, then translate it into styling logic rather than re-quoting. Note this interacts with the taste-identity coaching registers: explicit callback using `user_phrasing` verbatim is a deliberate *rare* move (~the 20% case), not the default. The transcripts suggest the register balance has drifted toward explicit callback.

**Acceptance criteria.**
- A given user phrase is echoed verbatim at most once per conversation.
- Implicit anchoring remains the dominant register.

---

#### A14. Fabricated personalization

**Problem.** Eura makes claims that imply personal data she doesn't have.

**Evidence.** `coach-workwear-cold-5a04a2bb` T1: "Warm tones work well **on you**" — a complexion claim on a cold run with no color analysis. She knows he *likes* warm tones; "work well on you" implies knowledge of his coloring.

**Change.** This is the confidence-governance line: bold on taste and durable mechanics, hedged on falsifiable claims, and *silent* on personal attributes not in state. Phrase as preference ("warm tones are your lane") not as assessment ("work well on you") unless color analysis exists for that user.

**Acceptance criteria.**
- Zero personal-attribute claims (complexion, coloring, body assessment) without corresponding state.

---

#### A15. Persona breadth — avoid uniforms

**Problem.** Each persona converges on one recurring outfit formula: streetwear → cargos + tee + bomber + chunky sneakers, old_money → cream chinos + loafers + navy top, workwear → flannel + sturdy pants. Distinct across personas, but repetitive *within* a persona across occasions.

**Change.** Separate enduring taste preferences from default outfit recipes. Each persona should support multiple silhouettes and materials that remain compatible with the taste identity. Streetwear could also reach for a knit polo with wide trousers, a cropped work jacket, a nylon shell with straight-leg trousers. Old-money could reach for a suede jacket with pleated trousers, fine-gauge knit with dark denim, seasonal linen or brushed cotton.

Investigate whether this is a knowledge-corpus gap (entries too narrow per taste direction), a brand-graph gap, or a prompt gap. Likely partly corpus.

**Acceptance criteria.**
- Across the 3 occasions tested per persona, the proposed outfits differ in more than one slot.
- A persona's recommendations vary by occasion and season, not just by product name.

---

#### A16. Visual reference cards in the harness

**Problem.** Wahab's observation: when Eura names a specific piece ("a light blue button-down", "navy polo", "Rancourt penny loafers", "tan blazer"), that's a moment where the user should see an image. Visual reference cards exist (`feat/mart-visual-reference-cards`, gated on `EURA_VISUAL_CARDS_ENABLED`, default OFF), but the harness captures no sidecar data, so we cannot tell whether they fired.

**Change.** Two parts:
1. Capture whatever visual/card payload the coaching path emits into the harness transcript, so reviewers can see what the user would have seen alongside each response. If the harness has no sidecar equivalent, record the payload from the controller return value.
2. Investigate whether the card trigger is wired on the EC2 backend at all, and whether the flag is on. Report before changing default behavior — flipping a default-OFF flag is a product call, not a CC call.

**Acceptance criteria.**
- Harness transcripts show, per turn, what card/image payload (if any) accompanied the response.
- A written answer on whether visual cards fire on EC2 and under what conditions.

---

## 3. Investigation items

These need root-cause work before any fix. Report findings; do not implement a fix in the same pass unless the fix is trivially implied by the finding.

**I1. Rewriter instrumentation (blocks A1).** Log before/after/patterns-fired for every rewrite. Run a batch. Produce a table of every mutation that changed meaning or grammar. Identify which SWAP patterns are responsible.

**I2. Empty-response reproduction (blocks A2).** Instrument `brevity_directive`, session position, and raw `resp_chars`. Find the conditions where generation returns zero characters. State whether it's prompt-side, model-side, or post-processing.

**I3. "Compatibility data" hallucination — residual.** Round 1 had it in 3 of 4 runs; Round 2 had it once (`coach-smoke_jordan-cold-f2df335a` T6: "I don't have compatibility data for your black leather chelsea boots and navy wool blazer yet. Try wearing them together and I'll learn!"). It fires on the `suggest_improvements → fashion_question` no-frame reroute path. Something reduced it but didn't eliminate it. Find what changed between rounds and why the remaining case slips through. This is a fabricated capability — there is no compatibility database.

**I4. Harness scenario contamination.** Every persona scenario has "first date" baked in, and the `occasion` override coexists with it rather than replacing it. Every single run opens with a dual-occasion prompt, which is not representative and confounds A7 measurement. Determine whether `set_scenario`/persona YAML should replace or merge the occasion, and make the override actually override.

**I5. Warm-run grader undercounts proactive closet usage.** The grader credits substitution only when Eura uses an item *after the user mentions it*. Eura-initiated closet references — which are the entire point of warm mode — score zero. Example: `coach-rugged_casual-warm-ac0e12e3` T1 proactively names olive chinos, oatmeal tee, boots, chore jacket, and burgundy pants from the seeded closet, and the scorecard reports 17% substitution / 0% uptake. The reported "warm uptake collapse" is therefore partly a measurement artifact. Fix the grader to credit proactive usage, then re-baseline warm performance. Until this lands, warm numbers in the 2026-08-20 report should not be treated as behavioral truth.

**I6. Latency.** Cold turn 1 is ~11s (`process_request_total: 10,913ms`), driven by intent classification (~2.7s) and coaching LLM with a cold prompt cache (4.2s, `cache_write=17208`). Warm turns are 3.7–5.9s. For a voice product, 11s on the first turn is a real UX problem. Investigate: parallelizing intent classification with memory load, pre-warming the prompt cache, avoiding full-history prompt reconstruction per turn, and skipping model calls entirely for trivial acknowledgments and closures. Report options with estimated savings before implementing — some of these touch `mira_controller.py` (Marcus's lane).

**I7. Onboarding carry-across weighting.** Current scoring treats all facts equally. Misses cluster on: "dating in nyc", "earth tones", "washed grey", "bright accents", and exact user phrasings. Scores ranged 50–77% across 4 runs with high variance between identical configurations. Two questions: (a) are the misses extraction failures or Qwen never surfacing the content? (b) should facts be weighted — hard dislikes, fit constraints, owned wardrobe, and occasion/dress code matter more than aspirational slogans. Note `onboarding-streetwear-77496f03` run 2 had the occasions extractor return `conf=0.0` with empty fields, which looks like a real extraction failure rather than a Qwen artifact.

**I8. Scorecard metric definitions.** The existing metrics (answered, proposed, uptake, substitution) are undefined in the report and partly misleading — a run can score 8/8 answered while containing socially poor responses, and high substitution can reflect repeated user correction rather than good collaboration. Define each metric with numerator, denominator, and a worked example. Then add the new metrics implied by this spec: direct-question answer rate, closure recognition, repetition rate, malformed-output rate, unnecessary-question rate, purchase-need accuracy, multi-goal completion, occasion appropriateness.

---

## 4. Test infrastructure work

**T1. Messy-user mode.** The current Qwen personas are articulate and over-specific — they restate the full outfit every turn and speak in complete, well-formed sentences. Real users are terse, vague, contradictory, and use slang and fragments. This reads as AI talking to AI and it inflates state-retention scores while hiding real failure modes. Build a distinct mode where Qwen is prompted to be brief, imprecise, occasionally self-contradictory, and to ignore questions. Keep the current mode as a separate state-retention stress test — don't replace it.

**T2. Scenario coverage beyond get-ready.** This entire suite tested one session type: assembling an outfit for an occasion. Per the coaching voice spec and scenario conversations, that's one of several. Add scenarios for:
- wardrobe/knowledge questions ("what goes with X", "how should this fit")
- shopping and discovery ("what's a cheaper brand like X", "I have a wedding in two weeks, what do I need")
- celebrity/brand inquiry ("what do you think of [celebrity]'s style")
- open-ended taste exploration ("I'm bored with my wardrobe, what should I try")
- proactive/nudge contexts
- explicit rejection and correction handling ("I don't have that anymore", "you already suggested that")

**T3. Controlled cold/warm pairs.** Current warm runs use different occasions than cold runs, so performance differences can't be attributed to memory. Build paired runs: identical occasion and constraints, varying only the presence of prior preference data. Include some irrelevant remembered preferences to detect overfitting.

**T4. Dedicated closure scenario.** A run where the user closes at turn 4 of 8, to directly exercise A3.

**T5. Weather-varying scenarios.** Weather is not a `run_coach` parameter — it lives in the persona/scenario YAML. Layering and cold-accessory rules (below 65°F layer, below 50°F accessories) are therefore untested. Author scenario variants that vary temperature so these rules can be exercised.

---

## 5. Convergence criteria

CC should keep iterating until a full 14-run coaching batch plus 3 mart runs plus 4 onboarding runs produces:

**Hard gates (must be zero):**
- Malformed or truncated responses: 0
- Empty spoken responses: 0
- `[EMPTY_RESPONSE_FALLBACK]` fires: 0
- Farewell/confirmation phrases repeated verbatim within a conversation: 0
- Styling reopened after user closure: 0
- Accessory suggestions after lock-in or rejection: 0
- Camera invites after decline, after lock-in, or when user isn't dressed: 0
- Purchase recommendations for owned items: 0
- Personal-attribute claims without state: 0
- Below-floor outfits described with unqualified superlatives: 0
- "Compatibility data" or other fabricated-capability statements: 0
- Mart turns returning zero cards due to signal errors: 0

**Rate targets:**
- Direct-question answer rate ≥ 0.90
- Uptake rate (user-named items acknowledged/used) ≥ 0.90
- Multi-occasion completion ≥ 0.90 (both resolved or explicitly named unresolved)
- Final recap completeness: 100% of accepted non-rejected items present

**Qualitative gate:** sample 5 transcripts and read them end to end. The closing turns should not be interchangeable between runs. The conversation should read like a stylist who noticed what changed — not a system confirming an outfit repeatedly.

**Not to regress:**
- Capability leaks stay at 0
- Taste-relative differentiation across personas stays visible
- Commerce deflection stays correct
- Knowledge selector continues firing on substantive turns

---

## 6. Sequencing guidance

CC owns the final sequencing and should propose it in the plan, but a sensible shape:

1. **Instrument first** (I1, I2, I8) — measure before fixing. Step 0 discipline.
2. **Harness fixes** (A4, I4, I5, T4) — CC-lane, no approvals, and they unblock measurement of everything else. Fixing the grader before tuning behavior avoids chasing artifacts.
3. **State model** (A6, A5) — the foundation for A3, A7, A8, A11.
4. **Reliability** (A1, A2) — once instrumented.
5. **Interaction** (A3, A7, A8, A10, A11) — the bulk of the prompt work; needs Marcus's sign-off on prompt structure.
6. **Voice** (A12, A13, A14, A15) — CD supplies exemplar wording.
7. **Remaining investigations** (I3, I6, I7) and test infrastructure (T1, T2, T3, T5).

Bisectable commits. Separate commits for high-risk files. Flag-gate anything that changes default behavior.

---

## 7. Open decisions to surface in the plan

CC should raise these with a recommended default rather than deciding silently:

- **Closure detection mechanism**: regex list, intent classifier extension, or FSM signal? Latency budget matters (I6).
- **`less` signal semantics**: alias to `negative`, or a distinct signal? Check the frontend first.
- **Visual cards default**: currently OFF. Flipping it is a product decision — report, don't flip.
- **Model switch**: out of scope for this pass. Escalate with evidence only if exemplar work fails to move the voice.
- **Occasion floor strictness**: how hard should Eura push before accepting a below-floor choice? Recommend a default (CD's view: one honest tradeoff statement, then help them execute their choice well — never a second push, never a refusal).
- **Multi-occasion handling shape**: ask up front which to do first, give both takes then go deep, or track and circle back? Wahab leans toward asking or giving both takes immediately.
