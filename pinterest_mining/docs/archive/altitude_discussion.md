# Eura Rule-Mining — Altitude & Direction Discussion (for external review)

> **Purpose:** capture an in-progress strategic debate between the founder and Claude Code about
> the Eura styling-rule-mining project, written self-contained so an external reviewer (Claude
> Desktop) can critique the direction. Includes the founder's pushbacks on Claude Code, not just
> Claude Code's view — please weigh both.

---

## 1. Background — what Eura is, and what we built

**Eura** is a voice-first, taste-first AI **style coach** (iOS). No closet, no inventory, **no
outfit generation** (that pipeline exists but is dormant/routing-severed). The product's stated
center of gravity (from its own CLAUDE.md) is the **fashion knowledge layer**: ~276 curated
entries of "stylist-level judgment about proportion, color, occasion, layering, brand
positioning," structured as **conditional rules with exceptions**, each carrying an explicit
**`anti_chatgpt`** field (what ChatGPT would miss). On every coaching turn, `select_knowledge`
picks ~3 relevant entries and injects them into the coaching prompt (Claude Haiku 4.5). *That layer
is what's meant to make Eura "visibly better than ChatGPT from session one."*

**What we built (the mining pipeline):**
- **Stage A** — a vision model extracts structured *observations* from on-body outfit pins
  (garments+roles, proportion, color_palette, layering, footwear, occasion, aesthetic from a
  controlled vocab). A gate admits only single-subject on-body photos (drops flatlays, collages,
  infographics, groups). Versioned; drop-logged.
- **Stage B** — induces *conditional candidate rules* across the observation corpus, partitioned by
  aesthetic, with support counts + provenance.
- **Proven end-to-end:** on a 2-aesthetic corpus (streetwear 9 obs, smart-casual 9 obs) Stage B
  cleanly induced a *conditional* rule: **volume_balance is conditional — streetwear = double-volume
  (9/9), smart-casual = balanced (7/8)** — stored as separate rules, not one winner. Query control
  via an editable `cells.csv`. Extraction done by Claude-as-vision (no API key yet).

---

## 2. The finding that triggered this debate

Reading the *actual* knowledge corpus revealed the bar:
- It heavily covers the **same domains** mining produces: proportion 20, fit 19, color 18,
  layering 14, footwear 24, occasion 24 (~140 of 276 entries). So mining is **not** aimed at the
  wrong topic.
- But the **altitude** is high. Example proportion/layering entry:
  > *"specify the exact reveal zones — hem/cuff extension and neckline/waist windows — a minimum
  > threshold of at least one active reveal point, and the mechanism: without a reveal the
  > underlayer is **stylistically inert** regardless of intent."*
  > `anti_chatgpt`: "ChatGPT says 'let underlayers show'; these specify the exact zones + mechanism."

**Claude Code's concern:** our mined rule ("streetwear = double-volume") is *true* but **generic** —
right domain, below the specificity/mechanism/anti_chatgpt bar. Pinterest gives the **WHAT** (surface
co-occurrence), not the **WHY/mechanism**. The existing corpus was sourced from **editorial/video**
(creators *explaining* fashion), not outfit photos. So mining-alone may produce right-topic,
wrong-depth rules — and a corpus already deep on these domains won't be improved by generic
restatements.

---

## 3. The founder's pushbacks (please weigh these seriously)

**(a) "Knows" vs. "says/applies."** ChatGPT may *know* adjacent facts but wouldn't naturally
*articulate or apply* "carry volume on both halves" as a crisp proportional rule when describing
streetwear — it'd say "baggy, oversized." So the bar isn't "does ChatGPT know it" but "would
ChatGPT proactively **apply** it as specific actionable judgment." By that bar, mined rules sit in a
**middle zone** — more applicable than generic description, less deep than mechanism entries — not
worthless. *Claude Code conceded this: it overstated "what ChatGPT would say"; the wedge is
application + specificity, not secrecy.*

**(b) Mining still has real value as a "visual consensus" layer.** Even if it's not
mechanism-deep, "what [aesthetic] actually looks like *right now*, at scale" is a genuine knowledge
layer — and it plays to Pinterest's *strength* (visual aggregation) where the editorial corpus is
*weak* (essays go stale; don't capture current visual reality at volume). A coaching product
grounding advice in "here's what the look actually IS" is useful. *Claude Code agreed — different
job from the deep corpus: "what the look is" vs. "the mechanism/why"; they coexist.*

**(c) Reject manufactured specificity; shift to QUERY GRANULARITY (the key reframe).** Claude Code
proposed a "grounded-specific" example rule ("in streetwear, white crew socks are visible in 8/9
fits — the sock-reveal is part of the look"). The founder rejected it as **fake** — 9 pins showing
socks doesn't make "streetwear needs socks" a real rule; it's overfit coincidence. This kills the
"generate an anti_chatgpt edge" path (it produces confident fiction — the exact hallucination the
pipeline exists to avoid). The founder's alternative: **don't query abstract aesthetics; query
concrete items/combinations** — "leather jacket outfits", "brown pants streetwear", "denim
outfits", "dark-skinned men european summer". The observations then tell you **how a specific thing
actually gets worn**, and the *collective set of targeted queries* builds a map of "how to wear X."
*Claude Code agreed this is better:* (i) it's what a coach is actually asked ("what do I wear with
my leather jacket?"), not abstract theory; (ii) it's grounded (observed real pairings, not invented
mechanism); (iii) it shifts the value unit from **aesthetic→abstract principle** to
**item/combination→observed styling consensus** (item-conditioned, which is a sturdier condition).

---

## 4. Where the two of us landed (the proposed direction — critique this)

**Revised after pushback (c) — the value is QUERY GRANULARITY, not manufactured depth:**

1. **Mine at the item/combination granularity, not the abstract-aesthetic granularity.** Run
   concrete queries ("leather jacket outfits", "brown pants streetwear", "denim outfit men",
   "dark-skinned men european summer") so observations capture **how a specific thing is worn**.
   Stage B's output becomes **item/combination → observed styling consensus** (what it's paired
   with, in what proportions, for what occasions), conditioned on the item — NOT abstract
   aesthetic→principle rules.

2. **Drop the "generate an anti_chatgpt mechanism" idea** — it produced a fake rule (the
   sock-reveal). Don't invent the *why*. The value is the **grounded WHAT**: a faithful,
   current, visual map of how items/combinations are actually worn — which the editorial corpus
   lacks and which a coach can apply directly.

3. **Test against the coaching product:** format the item-consensus observations as knowledge
   entries, add to the corpus, A/B `send_message` **with vs. without** — does Eura's advice on
   "how do I wear X" get *more concrete and current*, or just more verbose? Judge usefulness +
   whether it stays grounded (no invented claims).

**First experiment (DONE — validated the reframe):** a single item query ("leather jacket outfit
men") → 12 pins → reviewed 10. The "how to wear a leather jacket" consensus that emerged, every
claim observable in the pins (nothing invented):
- base layer = plain solid tee/knit, black or white, no graphics (9/10)
- bottoms = dark (dark/raw denim or black trousers; almost no light wash) (~9/10)
- tonal tendency = brown leather skews to brown footwear, black leather to black/white (a
  distribution, ~3/5 not absolute — reported as support, not a hard rule)
- footwear is the register dial: leather boots/loafers → classic; clean sneakers → street
- proportion sets the sub-aesthetic: straight = retro-classic, baggy wide-leg = grunge/street

Verdict: **useful** (answers "how do I wear my leather jacket"), **grounded** (the consensus is
*observed*, not induced-then-embellished — structurally resistant to the sock-reveal failure), and
**above generic in the right places** (tonal echo, footwear-as-dial are stylist-grade, not
fabricated). → Mine at item/combination granularity; Stage B outputs item → pairing consensus with
support. Honest caveat retained: this is "what's commonly done well," not deep mechanism — but at
item granularity that's exactly what a coach needs.

---

## 5. Open questions for the reviewer

1. Is a **"visual consensus / what the look is right now"** layer genuinely valuable for a *coaching*
   product, or a distraction from the mechanism-depth that is Eura's actual wedge against ChatGPT?
2. Can **Pinterest-grounded specificity ever clear the `anti_chatgpt` bar**, or is real depth
   structurally only available from editorial/video sources — i.e., should we just build the
   **YouTube adapter** (always in the original spec) instead of pushing Pinterest deeper?
3. **Hallucination risk:** is it possible to have Stage B emit `anti_chatgpt`/mechanism framing that
   is *grounded* and not plausible-sounding filler? Or does any generated "why" cross the line the
   pipeline was built to avoid?
4. **Sequencing:** run the cheap `anti_chatgpt` filter + a small A/B on the ~4 rules we have *first*,
   or invest in more data/prompt changes before testing? (Founder leans: improve prompts + bigger
   test. Claude Code leans: cheap altitude test first, on current rules.)
5. Does adding a **visual-consensus layer risk pulling Eura toward the generic median** — the exact
   thing the product is positioned against — even if each rule is individually fine?
6. If mining is best as a **WHAT-signal feeding a deeper synthesis** (using video/editorial for the
   WHY), what's the minimal architecture for that, and does it make the Pinterest-only v0 a detour?

---

## 6. Stakes / why this matters now

We're at the fork *before* scaling: we can grow the corpus to 20–40 rules and build plumbing, or
we can first confront whether Pinterest-pattern mining clears Eura's actual bar. The founder's own
discipline throughout has been "test the real question cheaply before building the machine." This
document is that question, made explicit, for a second opinion.

---

## 7. Resolution after external review (converged direction)

A second reviewer (Claude Desktop) and the founder independently arrived at the same unlock, which
the team adopted. Recorded here as the current direction.

**The core resolution — split WHAT from WHY:**
- **Mine and store only the grounded WHAT** — item/combination consensus as *distributions with
  support counts* ("9/10 leather-jacket fits use a plain dark base"). **No causal/intentional
  language ever enters the store** ("because the jacket leads" is forbidden as stored data). This is
  already enforced *structurally*: `stage_b_items.py` can only emit counts.
- **Generate the WHY at turn-time.** The coaching model (Haiku) produces the mechanism by *reasoning
  over* the grounded WHAT + the user's Taste Ledger, fresh each turn. The why is
  reasoning-over-grounded-data — Eura's stated "reasoning over retrieval" philosophy — never a
  retrieved claim. This forecloses the sock-reveal failure class while still giving coaching its why.
- *Residual honesty:* the generated WHY is the model's **in-context reasoning, not mined truth** —
  keep it hedge-able; don't let it harden into "Eura knows why." Eura *reasons* why, like a real
  stylist in the moment.

**Mining is multi-dimensional — item-pairing is one dimension, not the whole thing (founder
clarification).** A collection of on-body photos is a rich grounded source across several
stylist-knowledge dimensions, and different queries surface different ones:
- **item / combination pairing** — "how to wear a leather jacket" (the validated test).
- **proportion grammar** — how volume sits on the body, by aesthetic/context (already induced:
  streetwear double-volume vs. smart-casual balanced) — not item-level.
- **color / palette** — what colors recur together, what pairs with brown trousers, and —
  conditioned on coloring via *color-theory* queries (e.g. "deep complexion summer", the
  "dark-skinned men blue shirt" example) — which palettes recur on a given complexion. This
  **grounds Eura's existing season/undertone color theory** (`color_analysis.py`) in real visual data.
- **layering / fit / footwear conventions** — also observable across a set.

All of it stays **grounded distributions** (the WHAT), the floor not the moat, model reasons the WHY.
The leather-jacket item test was the cleanest *first* proof of the grounded approach — not its ceiling.
The point: photos can improve **the actual stylist** (proportion, color, pairing sense), not just
answer "what goes with item X."

**The corpus is the FLOOR, not the moat.** The defensible moat is the per-user **Taste Ledger +
voice relationship**, which was absent from this whole debate — that was the tell. The corpus's job
is cold-start coverage + visual grounding. It has *two tiers*: deep-editorial entries (real
differentiation, `anti_chatgpt` mechanism) and the visual-consensus layer we mine (the floor). Once
you stop asking the consensus layer to be the moat, the "does it clear the anti_chatgpt bar" angst
dissolves.

**Mined output is INTERNAL grounding, never a spoken script.** The distributions are *thinking
material* the model reasons over — a voice coach must never read stats aloud. Two consequences:
- **Separate channel, not a shared budget.** `select_knowledge` picks ~3 entries/turn; the consensus
  WHAT should NOT compete with deep mechanism entries for those slots — it's a parallel grounding
  input in its own prompt section, so adding it can't dilute depth.
- **The eval judges the spoken TURN, not the entry** — concreteness, currency, groundedness (any
  claim absent from observations = fail), and *spoken-register naturalness* (the gate the old eval
  missed).

**"Currency" reframed to "visual grounding at scale."** Pinterest is algorithm-curated and
aspiration-skewed, so raw "freshness" is shaky (add a crude date/source check, don't overclaim it).
But the durable value survives: the editorial corpus *describes* looks in words; Pinterest shows the
actual *visual distribution*. That's the value prop.

**Close the query loop.** Mine what users actually ask Eura (coaching transcripts / Taste Ledger),
not founder intuition alone — that ties mining to the moat and compounds with usage. Caveat:
pre-launch there are no transcripts → seed with intuition now, close the loop once there's usage.

**The cheap test (do this, on the right artifact):** feed the model the leather-jacket consensus as
internal grounding vs. not, and **judge the spoken turn** via the MCP `send_message` coaching path.
NOT the discarded abstract-aesthetic rules.

**Code facts (read from the repo — these resolve the open questions concretely):**
- **Selection:** `select_knowledge(context, max_entries=3, max_tokens=2500, min_score=0.08)` —
  intent-gated (non-fashion turns inject nothing), keyword+context scored, top-3 token-capped. The
  "3 slots" is real (`max_entries=3`).
- **Median-drift → already solvable.** The codebase already runs a *parallel channel* pattern:
  `BRAND_GRAPH_SECTION_TEMPLATE` is injected as its own `{brand_graph_block}` alongside
  `{fashion_knowledge_block}` (`eura_coaching_system.py:1064`). A consensus-WHAT layer is a **third
  parallel section with its own selector** — it does NOT compete for the 3 knowledge slots. Idiomatic
  addition, not a rearchitecture.
- **Modality → structurally handled.** The knowledge section header is *"apply silently… Don't recite
  them — apply them naturally."* Entries render as structured grounding (Rule/Logic/Applies-when/
  Exceptions/Differentiation via `format_for_voice`), never a spoken script. The system already
  treats knowledge as internal thinking-material — exactly the "internal grounding" model. (Eval
  still must check the spoken turn for stat-leak.)
- **A/B toggle exists:** `build_coaching_prompt(context, disable_knowledge_injection=...)`. With-vs-
  without is a one-flag flip; the consensus A/B is a small extension; `send_message` (MCP) runs it.

**Still needed:** 2–3 real coaching transcripts — to verify the spoken turn stays natural with
consensus grounding, and to seed the query loop (mine what users actually ask Eura).

---

## 8. Corrections after stress-testing §7 (accepted, with two refinements)

- **Commit to a separate channel with its OWN selector; drop the "two tiers of the corpus" wording.**
  Canonical: consensus is a parallel section (mirroring `brand_graph_block`) with its own selector —
  NOT entries in the main `entries.jsonl` ranked by the same `select_knowledge`. (The "two tiers"
  phrasing was loose; if read as one corpus/one selector, median drift returns through the 3 slots.)
- **"Forecloses the sock-reveal class" was overstated → fabrication is RELOCATED to turn-time.** The
  structural guarantee (Stage B emits counts only) covers *stored* data; Haiku can still invent a
  *causal gloss* at talk-time, which in a warm voice is more persuasive, not less.
- **Eval — split groundedness into two checks:** (a) **pairing-facts** must match the observations
  (hard fail if not); (b) **causal-glosses** (mechanism) are not in observations by nature, so they
  get a separate check — *hedge-detection + theory-backing*: a mechanism claim must be either backed
  by Eura's existing theory OR hedged as reasoning, never asserted as fact. Flag confident, unhedged,
  unsupported mechanism. (Refinement of the reviewer's stricter "must be a stored entry," which would
  forbid the model from reasoning at all.)
- **Median-drift: slot-contention (solved) ≠ salience-dilution (open).** Separate channel fixes slot
  contention; it does NOT prevent more co-equal grounding sections from flattening the model's
  attention toward generic. Must be MEASURED (diff turns before/after), not declared solved.
- **Latency/TTFT budget — it's a voice product.** A third selector + section grows time-to-first-token
  on the latency-critical path. The A/B must measure the TTFT delta, not just answer quality.
- **Color-on-complexion — resolved by NOT mining it (founder).** Eura already knows the user's colors
  (`color_analysis.py` → season/undertone), so the *flattery* question ("what suits you") is answered
  by **color theory + the user's known colors directly — no Pinterest needed.** That removes the risky
  complexion-conditioned mining (biased, thin, worst data for the users who need it most) entirely.
  Clean division: **flattery → Eura's theory + known user colors; pairing/trend → Pinterest consensus,
  mined GENERALLY (not complexion-conditioned).** (Theory governs flattery; consensus = trend signal
  only — and we never have to ground flattery in Pinterest.) Store no facial images.
- **Causal-gloss check is a soft quality norm, NOT a fail-gate (founder + Claude Code, vs reviewer).**
  The model must be able to reason/explain like a stylist — don't hard-fail mechanism. Guard: the why
  should be *hedged or theory-grounded*, not confidently asserted as fact. Quality signal, not a gate.
- **Style/aesthetic queries are a valid dimension** ("old money", "japanese denim outfits"): proportion/
  palette/pairing consensus per style. For *niche* aesthetics they complement the deep editorial corpus
  (Pinterest = what it looks like; editorial = the why/history). Same discipline (distributions, floor).
- **Gate the multi-dimensional expansion behind the item-pairing spoken-turn A/B.** The dimensions are
  real (scope is right), but only item-pairing is validated, and only at the data level. Prove it in
  the spoken turn first; proportion/color/layering wait behind that gate.
- **Pre-launch query seed from the Taste Ledger schema, not raw intuition** — mine the dimensions
  Eura's personalization actually conditions on; ties mining to the moat now.
- **Modality is prompt-mitigated + eval-verified, not "structurally handled."** "Don't recite, apply
  naturally" is a soft instruction Haiku can ignore (esp. with distributions). Keep the eval funded.

**Meta (reviewer agrees):** the recurring questions — modality + median-drift — "get answered
empirically rather than by inspection" only via real transcripts + the spoken-turn A/B. We're at
diminishing returns on document review. Fold these in; the genuine next move is the live transcripts
(plan §5), then the A/B.
