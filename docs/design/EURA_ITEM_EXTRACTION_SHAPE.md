# Per-turn item extraction: the shape it should be

**Written:** 2026-08-22 · **Author:** CC · **Asked for in:** board #14
**Status:** APPROVED (board #16) and IMPLEMENTED (board #18) on
`feat/conversation-quality-r1` — CD overruled the separate-branch scoping on the
grounds that two branches touching the same module and merging together are not
isolated, they are complicated. `backend/controller/item_extractor.py`.
**One claim in §3 was retracted before building — see the CORRECTED note there.**

CD asked, after three rounds of defects in the same module: *should per-turn extraction
be an LLM call instead of cue-position regex?* And explicitly asked for judgement
rather than compliance, including "if you believe more targeted regex is genuinely the
answer then say that".

**It is not the answer. CD is right, and the evidence is stronger than the argument
CD made for it.** What follows is the reasoning, the measurement, the one objection
that survives, and the shape I'd actually build.

---

## 1. The evidence, measured rather than argued

I gave `gpt-4o-mini` a six-line prompt and the four utterances that produced this
round's defects. Zero-shot, first attempt, no tuning, `temperature=0`:

```
USER: nah the crewneck feels like im playing dress up. not wearing that
  -> [{"name":"crewneck","ownership":"unknown","stance":"rejected"}]

USER: interview monday, first office job. im just gonna wear the flannel and
      carpenter pants, thats what i own
  -> [{"name":"flannel","ownership":"owned","stance":"accepted"},
      {"name":"carpenter pants","ownership":"owned","stance":"accepted"}]

USER: no chain, no watch. that combo's good, let's go with it
  -> [{"name":"chain","ownership":"unknown","stance":"rejected"},
      {"name":"watch","ownership":"unknown","stance":"rejected"}]

USER: i've got black Chelseas, but i don't want to wear them tonight
  -> [{"name":"black Chelseas","ownership":"owned","stance":"rejected"}]
```

**Four for four.** Those are, in order: defect 4 (the broadcast, plus the phantom
`dress` from "playing dress up"), defect 6 (the dropped flannel), defect 2 (the
rejection read as an acceptance), and the spec's own defining sentence for A6.

Each of those cost me a round trip through a live run, a diagnosis, a narrowed regex,
and — twice — a follow-up fix because the first one was too narrow or too wide. The
model got all four with no examples and no vocabulary list.

**Median latency 685ms** (n=4, min 560, max 774).

I want to be plain about what this means rather than defend the code I wrote: the
deterministic extractor is not the right instrument, and I would have kept discovering
that one live run at a time.

---

## 2. Where CD's diagnosis needs one correction

CD framed the pattern as *"cue-position heuristics resolving referents"*. That is the
most visible half. Sorting all seven defects across the three rounds:

| Defect | Class |
|---|---|
| D2 rejection read as acceptance | referent resolution |
| D4 rejection broadcast | referent resolution |
| D2b `chain` not extracted | vocabulary |
| D4b phantom `dress` from an idiom | tokenisation |
| D6 `flannel` dropped | vocabulary + head-noun rule |
| D2c `blazer` / `navy blazer` two rows | keying |
| D5 phantom occasion displacing a floor one | policy, not extraction |

**Two are referent resolution. Four are vocabulary and tokenisation.** That matters
because it strengthens the case rather than weakening it: vocabulary and tokenisation
are the parts a deterministic extractor is *supposed* to be good at, and they are
still where most of the failures were. A hand-written noun list is a bet that you can
enumerate English clothing vocabulary and its idioms. That bet keeps losing, quietly,
in the direction of silently dropping the thing the user just said.

D5 is the exception and stays deterministic — it is an activation *policy* about which
occasion is live, not an extraction problem, and it is already fixed.

---

## 3. The objection that survives, and why it is not fatal

CD offered "it can run fire-and-forget off the hot path like the other extractors do."
**That specific suggestion does not survive contact with this round's work**, and it is
worth spelling out because it is the one thing that would make the change a regression.

`_observe_user_item_state` runs **before prompt assembly, on the same turn**, by
design. Four things from this round read the state that turn:

- `floor_tradeoff` fires **on the acceptance turn**. The entire point of defect 1's
  fix was that the model should not have to notice the moment; state knows it. A turn
  late means she endorses the cargos and corrects herself afterwards, which is the
  defect, not the fix.
- `below_floor` arms the plain-endorsement detector against the reply being generated.
- `occasion_locked` suppresses the accessory beat on the lock-in turn.
- The A6 purchase gate reads state for the response being generated.

Async extraction regresses all four.

**But the hot path is where it should go, and it is free.** Intent classification is
already a `gpt-4o-mini` call on the same utterance, measured at **1,063ms** (I6 probe).
Extraction is **685ms**. They are independent — both read only the user's message.

Run them in one `gather` and the wall-clock cost is `max(1063, 685) = 1063ms`. The
marginal cost of extraction is **zero**.

```
today       intent 1063                                        = 1,063 ms
proposed    intent 1063  ∥  extraction 685                      = 1,063 ms
```

**CORRECTED 2026-08-24, before building.** An earlier version of this section claimed
the same change would *also* remove ~765ms by folding in Tier-1 memory load. **That was
wrong.** `init_fsm` already fires the memory load as a background task and it is awaited
later inside `_build_coaching_context` — it was never serial with intent classification,
and the 765ms came from a probe that called the two serially by hand.

So extraction in the gather is **free**, and that is all it is. It saves nothing on top.
The case for this change rests entirely on correctness — which is where it rested
anyway; the latency arithmetic was only ever the answer to "what does it cost".

The other objection — non-determinism in a layer the harness asserts on — is real and
is answered in §4 by keeping the deterministic code as a *validator* rather than
deleting it.

---

## 4. The shape

**The LLM extracts. Deterministic code validates and reasons.** The split is not
"replace the regex", it is "stop asking the regex to do the one thing it is bad at".

**Stays deterministic, unchanged:**

- `render_recap`, `state_summary`, the `needs_purchase` derivation — pure functions
  over state with unit tests. No reason to involve a model in arithmetic.
- The occasion registry and its statuses (D5's fix included).
- Every detector: `purchase_claims_for_owned`, `below_floor_items`,
  `detect_unassembled_endorsement`, the whole rewriter layer.
- `extract_item_phrases` — **kept, and repurposed as the grounding check.**

**Becomes an LLM call:** the per-turn read of one utterance into
`{name, ownership, stance, referent}`.

**Three guards, because a model in a gate needs them:**

1. **Schema validation.** Malformed or unparseable → treated as empty, not as a
   rejection of everything.
2. **Grounding.** An extracted item whose name contains no garment noun the
   deterministic vocabulary recognises is DROPPED. The model cannot invent a garment
   into his recap; that is the failure mode that would be worst and it is cheap to
   close. This is `extract_item_phrases` doing the job it is genuinely good at.
3. **Fallback.** API error or timeout → fall back to the deterministic extractor,
   which stays in the tree. We spent an afternoon of this round watching the product
   degrade to a canned string when credits ran out; that fallback is not hypothetical.

**Harness:** assert on the validated state, and add a per-turn record of what the
extractor returned versus what the guards kept — the same `conversation_state` channel
that already exists. A dropped-by-grounding count is the number that tells you whether
guard 2 is doing anything or quietly eating real items.

---

## 5. What it costs

| | |
|---|---|
| Wall-clock latency | **−765ms** on turn 1 (the gather subsumes it) |
| Money | one `gpt-4o-mini` call per coaching turn, ~300 input tokens |
| New code | one extractor module, one prompt, three guards |
| Deleted code | none initially — the deterministic path becomes the fallback |
| Risk | non-determinism in gate inputs, bounded by guards 1–3 |
| Effort | ~1 day including harness plumbing and a re-baseline sweep |

**Sequencing: this should NOT go on the current branch.** That branch is in
merge-review with 15/15 packs green, and this replaces the source of truth for a layer
five gates read. It wants its own branch, its own before/after sweep on the same packs,
and the `gather` refactor (I6 option 2) landing with it since they touch the same call
site.

---

## 6. What would change my mind

If the grounding check turns out to drop a meaningful share of correct extractions,
the guard is wrong and the honest response is to loosen it and accept hallucinated
items as a real risk — at which point the tradeoff is genuinely arguable rather than
one-sided. I'd measure that on the first sweep and report the number rather than
assuming it is small.

---

## 7. Recommendation

Build it. Not on this branch.

I am not recommending it because the regex is ugly — it is well-tested and it works on
everything anyone has thought to test. I am recommending it because **three
independent live passes each found defects the packs could not, all in the same layer,
and a six-line prompt got every one of them right first time.** The next round would
have found more, and I would have written a fourth set of narrower rules.
