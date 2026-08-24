# Conversation Quality — Reports (I6, I7, A15, A16 part 2)

**Branch:** `feat/conversation-quality-r1` · **Written:** 2026-08-22
**Spec:** `EURA_CONVERSATION_QUALITY_SPEC_2026-08-21.md` · **Handoff:** `EURA_CONVERSATION_QUALITY_HANDOFF.md`

These are the four items the spec and board #5 asked for as **reports**, not fixes. Each
one is measured on this branch rather than quoted from the 2026-08-20 batch, because
three of the four turned out to have moved since. Where a finding implied a piece of
instrumentation the report could not be written without, that instrumentation shipped
and is named; nothing else was changed.

Every number below is reproducible from this branch. The commands are in each section.

---

## I6 — Latency. Turn 1 is no longer slow, it is failing.

### The headline the spec did not have

The spec called cold turn 1 "a real UX problem" at ~11s and asked for options with
estimated savings. It is worse than that now, and the difference is a category change
rather than a degree:

> On 2026-08-22, **three of six** live scripted-persona runs answered turn 1 with
> *"Sorry, that's taking longer than expected. Want to try again?"*

That string is `_HANDLER_TIMEOUTS`' 15s default firing in `mira_controller._execute_handler`.
A slow first turn is a UX problem. A first turn sitting close enough to its own timeout
that ordinary variance fails it outright is a **correctness** problem — the user gets an
error on the first thing they ever say to the product, and every downstream item
measured in that run is measuring a session that started with an apology.

Live per-turn latency, six runs, seconds:

| run | T1 | T2 | T3 | T4 | T5 | T6 |
|---|---|---|---|---|---|---|
| baseline | **12.7 ✗** | 4.8 | 4.7 | 4.9 | 4.5 | 2.6 |
| multi_occasion | 11.3 | 7.2 | 6.2 | 4.4 | 2.7 | 2.5 |
| rejection | 7.6 | 7.2 | 5.1 | 3.8 | 2.4 | 1.7 |
| correction | **12.2 ✗** | 9.3 | 3.9 | 5.0 | 8.9 | 3.4 |
| messy_contradiction | **11.8 ✗** | 4.7 | 7.1 | 4.8 | 5.0 | 3.9 |
| rejection (branch point) | 8.8 | 4.6 | 3.7 | 3.7 | 3.6 | 3.4 |

✗ = timed out. The failures are not a regression from this branch: the branch-point run
in the last row is the same shape, and the two clean runs on this branch are its two
fastest turn-1s. Turn 1 has simply always been a coin flip against a 15s ceiling.

### Where the time goes

`backend/probes/i6_turn1_latency.py` (new; run it with
`backend/.venv311/bin/python -m probes.i6_turn1_latency`) times the stages separately
against the real controller, the real dev DB and real model calls. Medians of 3:

```
  dev DB round trip (SELECT 1)       422 ms   <- subtract from any DB stage
  tier1_memory                       765 ms
  intent_classify                   1063 ms
  coaching_llm_cold                 2416 ms
  coaching_llm_warm                 2062 ms
  full_turn_cold                    6944 ms   (min 6819, max 9118 across probes)
  full_turn_warm                    2989 ms
  cold-start premium                3955 ms
```

Read that as: of a ~7s cold turn, **~2.4s is the coaching model**, ~1.8s is memory load
plus intent classification running back to back, ~0.4s is one unavoidable round trip to
a remote dev DB, and the remaining **~2.7s is everything else** — knowledge selection,
enrichment routing, prompt assembly, the rewriter chain, and the DB writes.

Two things the probe settles that the summary log could not:

1. **The prompt cache is not the main cost.** `coaching_llm_cold` (2,416ms) and
   `coaching_llm_warm` (2,062ms) differ by ~350ms. The spec attributed 4.2s to a cold
   coaching call with `cache_write=17208`; on this branch the cache write costs about a
   third of a second. Pre-warming the prompt cache is therefore the **lowest**-value of
   the options below, not the highest, and that inverts the spec's ordering.
2. **The first DB round trip in a fresh process costs 2.5–5.8s**, against ~620ms for
   every subsequent one — pool creation plus a remote connect. This does **not** hit
   prod: `api/main.py`'s lifespan runs migrations at startup, which creates the pool
   before the first request. It also does not hit the harness, which calls `set_profile`
   before `send_message`. It is named here only so the next person measuring this does
   not "fix" a warm-up cost that no user ever pays.

### Options, with estimated savings

Ordered by savings-per-unit-of-risk. Nothing here is implemented — board #5 asked for the
report.

| # | Change | Est. saving on T1 | Risk | Notes |
|---|---|---|---|---|
| 1 | **Skip the model call entirely on a closure turn** | **2.0–2.4s**, and it lands on the turn that should be the session's fastest | Low | `closed_at_turn` already exists (A3) and the `conversation_closed` section already reduces the reply to an acknowledgment. A rotation from `_CLOSED_ACKS` needs no model at all. Applies to T5–T8, not T1. |
| 2 | ~~Overlap Tier-1 memory load with intent classification~~ **RETRACTED — it is already overlapped** | **0ms** | — | **This option was wrong and the error was mine.** `init_fsm` already fires `_ensure_tier1_loaded()` as a background task, with a comment saying exactly why ("saves ~2.3s combined on the first coaching turn"), and it is awaited later inside `_build_coaching_context`. It is not serial with intent classification in production. The probe measured 765ms of "serial memory + intent" **because the probe called them serially by hand** — the same probe artifact this report warns about two paragraphs above, for a different stage, committed by the person writing the warning. Verified 2026-08-24 at CD's request before building on the number. |
| 3 | **Raise the `fashion_question` timeout above 15s, or make it adaptive on turn 1** | Converts 3 failures in 6 into 3 slow turns | Low | Not a speed fix and should not be sold as one. But "slow" is strictly better than "error", and today the product ships the error. Recommend 25s for turn 1 specifically. |
| 4 | **Attribute and attack the unexplained ~2.7s** | unknown, potentially the largest single win | Low to measure, unknown to fix | This is now the biggest block and nothing in the codebase times it. It needs the same `_Stage` treatment inside `_build_coaching_context` / knowledge selection / enrichment before anyone can say what to do. **This is the recommended next step.** |
| 5 | Pre-warm the prompt cache | **~350ms** | Medium | Measured, and much smaller than the spec assumed. Touches `_CORE_SECTIONS` behaviour, which is a named blocker. Not worth it at this size. |

**Recommendation (revised 2026-08-24, after #2 was retracted):** ship #3 first — it
converts a failure into a delay for one line of config — then measure #4, which is now
the only remaining lever of any size. #1 is the largest per-turn win in the session but
does not touch T1, which is the turn that is actually failing.

**What the retraction of #2 costs elsewhere.** `EURA_ITEM_EXTRACTION_SHAPE.md` argued
that gathering per-turn extraction with intent classification would *also* remove
~765ms from turn 1. That half is wrong. Extraction in the gather is still **free** —
the cost is the slower of the two calls (intent ~1,060ms vs extraction ~685ms), not the
sum — but it saves nothing on top. The case for the extractor rests on correctness,
which is where it always actually rested.

**Out of CC's lane:** #2 and #3 touch `mira_controller.py` and its timeout table. The
authority grant covers editing that file, but a timeout change alters production
behaviour on every intent and should be a deliberate call, not a side effect of a
latency pass.

---

## I7 — Onboarding carry-across weighting

The spec asked two questions. Both are answerable now; the first needed instrumentation
that did not exist, and it shipped with this report.

### (a) Are the misses extraction failures, or Qwen never surfacing the content?

**The scorecard could not tell you, and that is the finding.** `score_run` compares the
persona YAML against `learned` — the post-run snapshot — and never looked at the
transcript. So a fact the user *never said* and a fact the user said that the *extractor
dropped* produced an identical `MISS` line.

Those need opposite fixes. A never-said miss is a **flow** problem: the conversation
did not ask, or the persona brief did not make it available. A dropped miss is an
**extractor** problem: the prompt did not key on it. Four onboarding runs in the
2026-08-20 report could not be acted on in either direction because of this, and the
"50–77% with high variance between identical configurations" reads exactly as you would
expect a mixed population of two unrelated failures to read.

**Shipped:** `Check.said` and `Scorecard.extractor_misses` / `never_said_misses`.
`score_run(persona, learned, transcript=...)` now splits every miss by cause and the
split renders on the card:

```
  MISS  avoids       (w3) ties  [extractor]
  MISS  phrasing     (w1) "clean but not stiff"  [never-said]

MISSES, SPLIT BY CAUSE — these need OPPOSITE fixes:
  extractor  4  he said it, it did not land -> extraction prompt
  never-said 1  it never came up -> conversation flow / persona brief
```

`transcript` is optional and defaults to empty, in which case every `said` is `None` and
the split is absent — *"not checked"* and *"he never said it"* are different findings,
and putting a fabricated diagnosis next to every miss on a transcript-less run would be
worse than no diagnosis. `backend/scripts/onboarding_drive.py` now collects the user's
half and passes it.

**What is still needed to answer (a) with a number:** a batch. The instrumentation is in;
the population is Wahab's Qwen runs. That is the one part of this report that is blocked,
and it is blocked on the same thing everything else is.

### (b) Should facts be weighted?

**Yes, and the parity is measurably harmful rather than merely inelegant.** Every check
was worth exactly 1, so *"he will not wear a tie"* and *"he likes bright accents"* moved
the score by the same amount. They are not the same fact: a hard dislike, a fit
constraint and a dress code are things Eura will be visibly wrong about on the next turn;
an aspirational slogan is colour on an anchor she rebuilds every few sessions anyway.

That parity is also the most likely explanation for the high variance between identical
configurations — with 7–10 checks and every one worth ~10–14%, the score moves on
whichever slogan happened to survive.

**Shipped:** `_WEIGHTS`, one table, and `Scorecard.weighted_score` reported *alongside*
the flat score rather than replacing it.

| category | weight | why |
|---|---|---|
| `avoids` | 3.0 | a hard dislike; getting this wrong is the visible failure |
| `fit` | 3.0 | fit constraints; wrong here means clothes that do not work |
| `identity` | 2.0 | occupation/location drive dress codes and availability |
| `life` | 2.0 | the occasions he actually dresses for |
| `colour` | 1.5 | what he reaches for; real, and recoverable if missed |
| `phrasing` | 1.0 | his own words — the payload that outlives the anchor |
| `anchor` | 1.0 | rebuilt every few sessions |

Both numbers render (`33% flat, 38% weighted`) so the 08-19 and 08-20 figures stay
comparable. **The weights are a first pass and are meant to be argued with** — that is
why they are in one table rather than scattered through the scoring function.

**Recommendation:** steer on the weighted number, keep reporting the flat one, and
re-baseline once a batch has run with the miss-cause split on. Do not act on the
50–77% range from the 08-20 report at all — it is a mixed population of two unrelated
failure modes with every fact weighted equally.

---

## A15 — Persona breadth: it is the **prompt** first, the corpus second, and not the brand graph

The spec asked whether the uniform problem is a knowledge-corpus gap, a brand-graph gap,
or a prompt gap, and guessed "likely partly corpus". The evidence points somewhere else.

### The measurement

Live run, `--persona streetwear --pack exploration --cold`. The `exploration` pack
(new, T2) is the strongest available probe for this: no occasion, no brief, and the user
explicitly asks for alternatives — *"what else could i try"*. There is nothing
constraining her to one silhouette except her own defaults.

```
USER: what would that actually look like on a normal tuesday
EURA: Same cargos and graphic tee you already own — just swap the order you reach
      for them. Cargos instead of jeans, louder tee instead of the safe one.

USER: hm. what else could i try
EURA: Layer something unexpected over what you already own — a flannel left open
      over a graphic tee, or a camp collar over a plain one.
```

Asked directly for breadth, twice, she stayed entirely inside **cargos, graphic tee,
camp collar, flannel**. The spec's own suggestions — a knit polo with wide trousers, a
cropped work jacket, a nylon shell with straight-leg trousers — do not appear.

### Why: the exemplar *is* the uniform

`_PROMPT_SECTIONS["taste_few_shots"]`, streetwear block, in full:

> *"You want to show up. Graphic piece or a camp collar up top, wide pants, shoes with
> some weight. What've you got that's loud?"*

That is the outfit she proposed, item for item. The model is reproducing the exemplar,
which is exactly what few-shots are for — the defect is that there is **one** exemplar
per taste direction, so the taste direction and the outfit recipe are the same object.

`default_diversity` confirms the framing:

> *"A streetwear user gets cargos and graphic pieces, not 'dark jeans and a clean tee.'"*

Both sections defend **between-persona** diversity, which works — the persona-to-persona
differentiation the spec calls "distinct across personas" is real and should not be
regressed. **Neither section says anything about within-persona diversity across
occasions or seasons.** There is no instruction to vary, and one exemplar to copy.

### The corpus is a contributing constraint, but it is not the cause

`services/fashion/data/entries.jsonl`, 333 entries. Silhouette vocabulary across all of
them:

```
slim 16 · drape 13 · oversized 12 · relaxed 11 · straight-leg 8 · wide-leg 7
cropped 3 · boxy 3 · tapered 2 · wide leg 2 · column 2 · pleated 1
```

`pleated` appears **once** in the entire corpus; `cropped` three times; `tapered` twice.
So even if the prompt asked her to vary the silhouette, there is very little in the
knowledge layer to vary it *from*.

Worse for retrieval: `source_aesthetic` is a free-text **provenance** field with 170+
distinct values (`"contemporary New York streetwear-adjacent, function-forward
minimalist"`, and 169 more). It is not an index. There is no field on an entry that says
*"this is an alternative silhouette within taste direction X"*, so the selector cannot
retrieve one even where the entry exists.

### The brand graph is not implicated

156 brands. Of these, **82 are streetwear-adjacent**, and they cover 15 categories:

```
outerwear 44 · shirts 28 · tees 25 · activewear 25 · sneakers 19 · bags 16
boots 16 · sweatshirts 16 · knitwear 14 · belts 14 · denim 14 · blazers 13
suits 13 · accessories 11 · shorts 9
```

Every alternative the spec names is already sourceable — knitwear (14 brands), blazers
(13), suits (13). The graph is not what is stopping her.

**One secondary finding worth recording anyway:** graph-wide, the bottom half is the
thinnest surface — `trousers` 15 brands, `chinos` 10, `pants` 5, against `outerwear` 71.
Every alternative silhouette the spec names is a *bottom* ("wide trousers", "pleated
trousers", "straight-leg trousers"). So the graph is not the cause but it will become
the constraint immediately after the prompt is fixed, and it should be filled before
anyone measures whether the prompt fix worked.

### Recommendation, and what happened when it was done

**UPDATE 2026-08-22: item 1 was granted (board #7) and is now shipped** — see
"Outcome" below. Items 2–4 stand.

1. **Prompt, and it is the whole first move.** Give each taste direction 2–3 exemplar
   outfits that differ in more than one slot, and add an explicit instruction to vary
   by occasion and season within a taste direction. `taste_few_shots` is a CORE
   section, so this touches the cached prefix — a named blocker per the authority
   grant, which is why this was a recommendation before board #7 granted it.
2. **Corpus, second.** Author entries that name alternative silhouettes per taste
   direction, and give an entry a *structured* taste-direction field so the selector can
   retrieve one. `source_aesthetic` cannot do this job and should not be extended to try.
3. **Brand graph, third and only for bottoms.** Fill `trousers`/`chinos`/`pants` before
   measuring, or the prompt fix will look like it failed.
4. **Do not** treat the persona-to-persona differentiation as the problem. It works.

**Correction to the spec:** "likely partly corpus" understates the prompt's share. The
model reproduced the streetwear exemplar item for item, on the one pack designed to make
it do anything else.

### Outcome (2026-08-22, after board #7 granted the core edit)

Each lane now carries a second exchange at a different occasion, differing in three
slots, plus two instructions the section never had: a lane is a range not a recipe, and
vary by occasion and season within it.

**Cache split.** The core hash changes by construction — editing a `_CORE_SECTIONS`
member *is* editing the cached prefix, and a stable hash would have meant the edit did
not land. What matters is that the split still lands, and it does:

| | before | after |
|---|---|---|
| core sections | 13 | 13 |
| core chars | 58,676 | 60,158 (+2.5%) |
| core `sha256[:8]` | `bb964989` | `2f3372b7` |
| assembled blocks | 3 | 3 — sizes [60158, 9492, 18073] |
| `test_persona_client_cache_split.py` | 26/26 | 26/26 |

Core is still a literal prefix of the stable half, so `_anthropic_system_blocks` still
emits three blocks rather than falling back to a single breakpoint. Cost is a one-time
cache write of +1,482 chars on the first turn after deploy; against the ~350ms measured
for the whole 58,676-char core (see I6), 2.5% more is not measurable.

**Behaviour: partial, and worth stating as partial.** Same pack, same persona:

> **before** — *"a flannel left open over a graphic tee, or a camp collar over a plain one"*
> **after** — *"Try flipping the proportions — oversized top with slim or tapered pants
> instead of the baggy-on-baggy combo."*

A real silhouette change where there was none. But the turn before it still proposes
cargos + graphic tee + bomber, so the **default recipe is intact**; what moved is her
answer when she is asked for an alternative.

**The spec's stated criterion is met.** Across four occasions the streetwear persona's
proposals differ in more than one slot — first date → slim trouser/sneaker; funeral →
shirt/jeans/boot; 38°F dinner → overcoat; no-occasion → cargos/graphic tee/bomber. The
residual uniform lives specifically in the register where nothing constrains her, which
is exactly what item 2 predicts: with `pleated` appearing once across 333 entries and
`cropped` three times, there is very little to vary *from* even once she is told to.

**So item 2 is now the binding constraint, not item 1.** The prompt has taken this as
far as it can on its own.

---

## A16 part 2 — Visual cards: the pipeline works, the flag is off everywhere

The spec asked whether the card trigger is wired on the EC2 backend at all and whether
the flag is on. **Report, don't flip** — the default is a product decision.

### The flag

`backend/utils/config.py:566`:

```python
EURA_VISUAL_CARDS_ENABLED = os.getenv("EURA_VISUAL_CARDS_ENABLED", "").strip().lower() in ("1","true","yes","on")
```

- **Default OFF**, and it is set **nowhere in the repo** — absent from `backend/.env` and
  from `backend/.env.example`. Anywhere it is not set in the process environment, it is
  `False`.
- `services/mart/reference_card.py:768` gates on it and returns `[]` immediately with
  `Outcome.FLAG_OFF` logged, before any DB work.
- **A correction to the flag's own comment.** It claims a "call-time read (mirrors
  `EURA_SHOP_ENABLED`) so a flip takes effect on the next request rather than the next
  deploy." Only half of that is true: the *attribute lookup* is call-time (which is what
  makes it monkeypatchable in tests), but `os.getenv` runs once at **module import**. On
  a live process, changing the environment variable does nothing until the process
  restarts. If someone flips this on EC2 or Railway expecting it to take effect on the
  next request, it will not.

### Does the trigger fire?

Yes, and it fires well. Same pack, same persona, flag forced on:

```
EURA_VISUAL_CARDS_ENABLED=1 backend/.venv311/bin/python -m harness.coach_drive \
  --persona smoke_jordan --pack baseline --cold --backend <backend> --out /tmp/r_cards
```

**13 cards across a 6-turn run**, real products from real brands:

| turn | cards | her line |
|---|---|---|
| T1 | 4 | "Dark jeans, a fitted knit or a crisp button-down left open over a tee, and…" |
| T2 | 1 | "Clean white sneakers then — keeps it relaxed for a wine bar…" |
| T3 | 0 | "No worries — what other jackets do you have?" |
| T4 | 4 | "Just a jacket. Something like a bomber or a lightweight overshirt…" |
| T5 | 4 | "Dark jeans, a fitted knit or button-down open over a tee, clean white sneakers…" |
| T6 | 0 | "That's the base." |

The gating is behaving as designed: **zero cards on the two turns that name no new
garment** (T3 is a question, T6 is a close), and cards on exactly the turns where she
names pieces. Examples: *"The Golden Bear Snap Bomber in Midnight Wool — Taylor Stitch"*,
*"The Ridgeline Overshirt in Fatigue Olive — Taylor Stitch"*, *"Levi's 1933 501®
Original Jean — Kith"*.

### Two quality observations, for the product call rather than against it

1. **T5 re-cards T1's pieces.** The recap turn names the same garments and gets the same
   four cards. `_is_recap` exists as a gate and did not catch this one; if cards ship,
   a recap showing the same strip a second time is the visual version of the repetition
   problem this whole round is about.
2. **One card is off-taste.** An *ASICS x Stefon Diggs GEL-DS Trainer* was carded for a
   classic persona at a wine bar, from her line "clean white sneakers". The card layer
   is picking a product for a phrase, and the phrase was more general than the pick.

Neither is a reason not to ship. Both are reasons to look at a live strip before
deciding.

### Recommendation

Flipping the default is Marcus's and Wahab's call and this report does not make it. What
it can say: **the pipeline is not the reason it is off.** It works end to end, it fires
on the right turns, it is silent on the wrong ones, and it costs nothing when the flag is
off (the gate returns before any DB work). If it stays off, the flag's comment should be
corrected so the next person does not flip an env var on a running box and conclude the
feature is broken.

---

## What is still blocked, and on whom

Unchanged from the handoff, and not re-listed as new:

- **Wahab — Qwen batches.** The §5 convergence criteria are defined over 14 coaching +
  3 mart + 4 onboarding runs. The deterministic gates all run on a laptop; naturalness
  does not, and neither does the I7 miss-cause split, which needs a population to be
  worth reading.
- **Product calls:** the `EURA_VISUAL_CARDS_ENABLED` default (above), and whether a
  soft-vs-hard **card** gesture should exist at all (A4).

New, and small:

- **A15's first move touches `taste_few_shots`, a `_CORE_SECTIONS` member.** Per
  invariant 2 of the authority grant, that is a named blocker rather than something to
  do mid-pass. It is the highest-value change in this document.
