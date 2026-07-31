# Selector anchoring — measurement + proposal (board #435 §4)

**Status: PROPOSAL. Nothing in the selector is changed.** The prod coaching selector
(`services/fashion/knowledge_selector.py`) is on every coaching turn, so per #436 this is
instrument-first, propose, get Marcus's confirm, then build.

Instrument: `backend/scripts/reasoner_selector_probe.py` (offline, no LLM, no DB).

```
python -m scripts.reasoner_selector_probe                # attribution per context
python -m scripts.reasoner_selector_probe --whatif       # candidate-rule simulation
python -m scripts.reasoner_selector_probe --prevalence   # corpus-wide
```

## 0. Fixture disclosure (standing requirement, #420 §3)

The three outfit contexts are **real** gpt-4o Phase-A perceptions replayed from
`evals/reasoner/run1.json`, combined with the real-photo run's **actual** subject
(`reasoner_round7_realphoto.py`: utterance `"how does this look for date night"`, occasion
`"date night"`). Each photo is also replayed with a neutral, occasion-free utterance to separate
utterance-driven from garment-driven firing.

**The claim this makes untestable:** whether a fix generalizes beyond these three outfits. The
80s/kango fits named in the handoff were never persisted, so they are not in the probe. The two
on-topic controls are marked SYNTHETIC — they exist to show what a fix must not damage.

**Reproduction check (the reason to trust the rest):** on `grey_fit [realrun]` the probe's top-3
is `mens_chinos`, `tropical_formal`, `texture_invites_touch` — exactly the three entries #426
recorded firing for B on that photo. The defect reproduces offline, deterministically, for free.

## 1. What is actually broken

**Not the floor.** Confirmed again, and worse than #427 §A said. With IDF 2.3–4.2 and denominators
of `sqrt(13..28) ≈ 3.6–5.3`, a **single** matched keyword contributes 0.45–1.15 — at or above the
0.4 floor before any multiplier. Corpus-wide: **135/135** B-scope entries have at least one keyword
that fires them alone, and the **median entry has 1.00** — *every* keyword fires it alone. There is
no floor height that separates a 1-token accidental overlap from a 5-token topical one, because
they occupy the same range. Anchoring has to be a rule about the **shape** of the match, not a
threshold on its magnitude.

**The IDF inversion.** `_corpus_idf` computes IDF over the 279 curated **entry keyword sets**, not
over natural language. So a word that is rare among curated entries but ubiquitous in speech scores
as highly distinctive:

| token | corpus IDF | reality |
|---|---|---|
| `bottom` | 3.11 | emitted into **every** Phase-B transcript by `_b_context` (`f"{role} {description}"`) |
| `night` | 3.30 | any evening plan |
| `should` | 2.42 | an English modal |
| `wear` | 1.65 | the topic of the entire product |

**Two distinct noise channels, and they need different fixes:**

- **(a) Utterance/occasion words pulling in garment-property entries.** `texture_invites_touch`
  fired on all three photos purely on `date` + `night` from the utterance — score 1.56, zero fabric
  evidence anywhere in the perception. In the neutral arm it does not fire at all
  (`no_keyword_overlap`). Its topic is fabric psychology; what selected it was the calendar.
- **(b) Pipeline scaffolding words.** `mens_chinos` fired on **all six** outfit contexts, including
  gym shorts, on `bottom` (1.10 alone) and `trousers`. `bottom` is structurally present in every B
  transcript, so it carries exactly zero information — while scoring as one of the corpus's most
  distinctive tokens.

**The cost is eviction, not just addition.** The reasoner takes `max_entries=3`. On
`grey_fit [realrun]` those three noise/marginal entries **displaced** the three entries the neutral
arm ranks top-3 — `sandwiching_technique`, `imbalance_anchor_at_midsection`,
`tuck_as_wide_leg_counterbalance` — which are precisely the proportion mechanics a cropped jacket
over wide-leg trousers calls for. B's mechanics knowledge on that run was 2/3 noise *because
occasion words evicted garment mechanics*. This bears directly on slice 1: the claim that B carries
styling_knowledge's load runs through this selector.

## 2. Root cause under the two channels

`surfaces_when` is authored as **query-shaped phrases** — `"what fabric to wear on a date"`,
`"men's bottom weight styling"`, `"date night fabric"`. `_precompute_keywords` unions them into one
bag of unigrams, which **discards the conjunction the author wrote**. An entry that means
"date AND fabric" fires on "date" alone. The authoring intent is already in the data; the
tokenizer throws it away.

## 3. What was simulated (`--whatif`), and what the numbers say

| rule | result |
|---|---|
| **1** — strip pipeline role words from the B transcript | **REJECTED on measurement.** It drops `mens_chinos` from grey_fit, but `top`/`bottom` are *legitimately* topical for proportion entries: it also destroys `sandwiching_technique` (a rule about repeating a color top and bottom) and on `gym_fit [neutral]` it replaces all three proportion entries with worse ones. |
| **2** — require ≥2 matched keywords | **INSUFFICIENT.** Both suspects matched 2 tokens on grey_fit, so it changes nothing there. It only trims the 1-token tail. |
| **3** — require one authored `surfaces_when` phrase to be ≥50% covered | **The one that works, for channel (b).** |
| **3** at ≥0.67 or 1.00 | **REJECTED.** The corpus collapses — nothing fires on gym/biz neutral, and the chinos control itself dies (`"slim fit chino"` vs a transcript saying "chinos" — no stemming). |

Max phrase coverage, `mens_chinos`: **0.25–0.33 on all six outfit contexts, 0.67 on its own
control.** A 0.50 threshold separates them cleanly.

**Rule 3 at ≥0.50, measured:**
- suppresses `mens_chinos` on **all six** outfit contexts;
- keeps it **#1 at 5.80** on its own control;
- leaves `biz_casul [neutral]` and `gym_fit [neutral]` **identical to baseline**;
- on `grey_fit [neutral]` promotes `imbalance_anchor_at_midsection` into the fired set;
- both controls keep their correct #1 entry at all thresholds.

**Rule 3 does NOT fix channel (a).** `texture_invites_touch`'s own authored phrase
`"date night fabric"` is genuinely 2/3 covered by a date-night utterance — 0.67, above any workable
threshold. The one token that discriminates (`fabric`) gets the same weight as the two that do not.

## 4. Proposal

**Step 1 — reasoner-side, mine, zero prod risk.** Stop feeding the utterance's occasion words into
B's *keyword* transcript; the occasion is already passed to the selector as a structured `occasion`
field, so today it is double-counted. The `[neutral]` arm is exactly this configuration, and it
already measures the win: `texture_invites_touch` stops firing on all three photos
(`no_keyword_overlap`), and grey_fit's top-3 becomes proportion mechanics. Contained to
`services/reasoner/pipeline.py::_b_context`; prod untouched. Needs a predicted delta written first.

**Step 2 — prod-side, Marcus's call, propose only.** Add phrase-coverage as an anchor gate:
an entry clears only if at least one authored `surfaces_when` phrase is ≥50% covered. This is
additive to the existing `_context_anchor_ok` soft gate rather than a rewrite of `_score_entry`, it
uses data the corpus already carries, and the measured collateral above is small and visible. It
would want the same probe re-run over prod coaching transcripts (not just B contexts) before
landing — this measurement is on the reasoner path.

**Step 3 — data-side, NOT mine.** `texture_invites_touch`'s `"date night fabric"` and
`mens_chinos`'s `"men's bottom weight styling"` / `"what fit pants should i pull"` are phrases whose
unigrams are generic. `entries.jsonl` is curated-data-guarded — changes travel alone on a
`knowledge-rules-update-*` branch, which is Wahab's Monday knowledge-layer pass, not this branch.
This probe output is the input for it: it names the exact tokens doing the damage.

## 5. Flagged, not proposed

`opera_pump_apex_black_tie_conditional` survives even a 1.00 phrase-coverage threshold on grey_fit,
because the perception contains a **`tie`** (neckwear) and the color **`black`**, and unordered
bag-of-words matching reads that as the dress code **"black tie"**. Same root cause, one level
deeper: phrase coverage ignores order. A bigram/adjacency check would catch it. Naming it, not
proposing it — it needs its own measurement, and grey_fit is one photo.

---

## 6. Step 1 — PREDICTED DELTA (written BEFORE the code; board #372 protocol, #444 decision 2)

Marcus released **Step 1 only** (#444 §2: reasoner-only, zero prod risk). Step 2 is DEFERRED to
post-TestFlight, Step 3 stays Wahab's Monday lane. This section is the falsifiable forecast; it is
written first so that "no change observed" separates *the utterance was not the channel* from *the
fix no-opped*.

**THE CHANGE.** `pipeline._b_context` subtracts the tokens of the structured `occasion` from the
**utterance** before joining it into the keyword transcript. Garment text (perception + intake) and
the structured `occasion` field are both untouched. This removes a DUPLICATE, not a signal: the
occasion still reaches the selector once, as the hard gate `_score_entry` already applies it as.

**SCOPE — what this cannot affect.** `_b_context` feeds `fire_knowledge` and nothing else;
`run_verdict` receives `subject` and `perception_d` directly. So B still READS the full utterance,
occasion words included. This changes RETRIEVAL ONLY. Any observed change in what B *says* that is
not traceable to which entries fired is not this change.

### Predictions

1. **`texture_invites_touch` stops firing on all three probe photos.** Its only evidence was `date`
   + `night` from the utterance — zero fabric evidence in any perception, and it already shows
   `no_keyword_overlap` in the `[neutral]` arm. This is the load-bearing one: channel (a) is exactly
   this entry.
2. **`grey_fit` top-3 becomes proportion mechanics.** At least 2 of `sandwiching_technique`,
   `imbalance_anchor_at_midsection`, `tuck_as_wide_leg_counterbalance` — the entries the `[neutral]`
   arm ranks top-3 and that a cropped jacket over wide-leg trousers actually calls for. Hedged at 2
   of 3 rather than exact-match-neutral on purpose: unlike `[neutral]`, this arm KEEPS the structured
   occasion, so occasion-gated entries can still legitimately place.
3. **`mens_chinos` KEEPS firing.** It is channel (b) — `bottom` is emitted into every B transcript by
   the garment formatter, not by the utterance — and Step 1 does not touch garment text. Predicting
   the fix is INSUFFICIENT is the point: if `mens_chinos` disappears too, my channel attribution in
   §1 is wrong and Step 2's justification has to be re-derived.
4. **The two synthetic controls are byte-identical.** They do not route through `_b_context`. A
   change there means the fix leaked out of the reasoner path.
5. **The occasion hard-gate still fires.** The set of entries rejected with
   `filtered="occasion:… not in cond=…"` is UNCHANGED between the `[realrun]` and `[step1]` arms.
   This is the no-free-lunch check: it proves a duplicate was removed rather than the occasion
   signal being dropped. If this set shrinks, the fix broke occasion gating and must be reverted.
6. **Non-occasion utterance content survives.** "do these chinos look too slim for date night" keeps
   `chinos` and `slim` in the keyword transcript and loses only `date` and `night`. Unit-tested, not
   probe-measured.

### Failure signature

If `grey_fit [step1]`'s top-3 is still 2/3 noise, the utterance was not the eviction channel: the
noise traces to garment/scaffolding text and Step 1 is a no-op on the real defect. In that case the
remedy is Steps 2–3, both deferred out of this branch, and the honest report is "Step 1 landed,
measured, did not move the defect" — NOT a quiet re-scope of Step 1 into something bigger.

### Fixture disclosure (standing requirement, #420 §3)

Three replayed perceptions, one utterance, one occasion. **The claim this makes untestable:** that
occasion-word double-feeding is the dominant retrieval channel across the corpus of real turns.
Three photos on one occasion string cannot show that. It shows it for `date night` on these three.

---

## 7. Step 1 — OBSERVED (probe `[step1]` arm, offline/deterministic, no LLM, no DB)

Landed and measured. `[step1]` is a real arm in the probe and it calls the SHIPPED
`pipeline.strip_occasion_tokens`, so re-running the probe re-checks these numbers for free.

| # | prediction | verdict |
|---|---|---|
| 1 | `texture_invites_touch` stops firing on all three photos | **HELD** — `no_keyword_overlap` on grey_fit, biz_casul, gym_fit. It was `date` + `night` and nothing else. |
| 2 | grey_fit top-3 becomes proportion mechanics | **FAILED** — top-3 is still `mens_chinos` / `tropical_formal` / `bomber_jacket_black_colorway`. See below; the failure is the finding. |
| 3 | `mens_chinos` keeps firing (channel (b) untouched) | **HELD** — fires on all three, unchanged score. Step 1 is insufficient, as forecast. |
| 4 | the two synthetic controls are unchanged | **HELD** — they do not route through `_b_context`. |
| 5 | the occasion hard-gate's filtered set is unchanged `realrun` → `step1` | **HELD** — identical, entry for entry, with identical reasons. |
| 6 | non-occasion utterance content survives | **HELD** — unit-tested in `tests/test_reasoner_anchoring.py`. |

Net: **one of the two noise entries is gone from B's knowledge on every probe photo, for free, with
the occasion signal fully intact.** That is the whole of what Step 1 claimed and it is real. It is
also smaller than §1 implied, and prediction 2 is why.

### The prediction-2 failure is a bigger defect than the one Step 1 fixes — §1's "eviction" reading was WRONG

`[step1]` and `[neutral]` differ in exactly one thing: `[neutral]` drops the structured occasion,
`[step1]` keeps it. The proportion mechanics appear in `[neutral]` and are absent from `[step1]`.
So they were never *evicted by noise at `max_entries=3`* — they were **disqualified by the occasion
hard gate before ranking**, in the `[realrun]` baseline too:

```
imbalance_anchor_at_midsection   filtered="occasion:'date night' not in cond=['casual', 'going-out']"
sandwiching_technique            filtered="occasion:'date night' not in cond=['casual', 'smart-casual']"
tuck_as_wide_leg_counterbalance  filtered="occasion:'date night' not in cond=['casual','smart-casual','business-casual']"
```

`_score_entry` tests the occasion by **exact string membership**. The context carries the user's raw
free text (`"date night"`); the corpus is authored against a controlled vocabulary
(`casual` / `smart-casual` / `going-out` / `business-casual` / `formal` / `wedding`). `"date night"`
is in none of them — including `going-out`, which is semantically exactly what it is. So on that
turn **every occasion-constrained entry in the corpus is filtered**, and what survives to the top-3
is the subset with no occasion condition at all: the generic entries. The noise did not out-compete
the mechanics. The mechanics were disqualified and the noise was what was left standing.

This reverses the causal story in §1 ("the cost is eviction"). It also plausibly connects to the
blind-A/B occasion result (#441: 14/25 flat "no" for "a night out") — same root, a free-text
occasion meeting a controlled vocabulary — though that is B's `occasion_floor`, a different
consumer, and saying so would need its own measurement.

**NOT BUILT, deliberately.** The fork is paused after P0 (#444). Fixing this means either
normalizing free-text occasion onto the corpus vocabulary or relaxing the gate — both land in
`knowledge_selector`, i.e. the **prod** coaching path, which is exactly what #444 §2 deferred to
post-TestFlight as Step 2, and the vocabulary half is Wahab's data lane. Flagged for the board, with
the reproduction above. Per §6's failure-signature rule this is reported as a finding, not used to
re-scope Step 1 into something bigger.
