# Eura — Compatibility Graph: Considerations & Decisions (for review)

> **Purpose:** Marcus proposed representing the Pinterest Stage-A data as an item-**compatibility
> graph**. This doc captures the idea, the trade-offs, and four design decisions — with where
> **Claude Code** lands on each. Self-contained for external review (Claude Desktop). Marcus + Wahab
> add their answers (§4); we want a real back-and-forth on the considerations, honest trade-offs over
> agreement.

---

## 0. Context (self-contained — skip if you know it)
- **Eura** is a voice style **coach** (iOS). No closet, **no generated outfits** (the generation
  pipeline exists but is dormant/routing-severed). Its center of gravity is a curated fashion
  **knowledge layer** (~276 conditional entries with `anti_chatgpt` differentiation). Its defensible
  **moat** is the per-user **Taste Ledger** (personalization), *not* the population corpus.
- We built a **Pinterest mining pipeline**: Stage A extracts a structured **observation** per on-body
  outfit pin (garments + roles, proportion, color, footwear, aesthetic from a controlled vocab).
  Stage B induces grounded **distributions** ("how item X is worn") — **distributions only, never
  invented mechanism** (strategy detail in `altitude_discussion.md`).
- A coaching-transcript **baseline** surfaced two issues that are sequenced **before** any of this:
  the Taste Ledger isn't learning from conversation (the moat), and the knowledge **selector**
  mis-ranks on item/color. The graph work is **downstream** of those.

## 1. The proposal (Marcus)
Represent Stage-A data as a graph: **nodes = items**, **edges = a compatibility weight** (how
strongly two items go together), built by **counting co-occurrence across observed outfits**. E.g.
leather jacket—dark jeans = strong edge; leather jacket—joggers = weak. Eura then answers "what goes
with X" grounded in real outfits.

Companion call (Claude Code **agrees**): keep **aesthetic/proportion principles in the knowledge
layer** (conditional rules) and **item-compatibility in the graph** (pairwise weights) — different
structures for different jobs.

## 2. What already exists (partially verified)
- `services/compatibility.py` is a substantial existing service — Eura **already has a
  compatibility-graph concept**, historically fed by **user feedback** (wore/saved/liked).
- **Not yet verified** (we stopped to discuss before reading code): its exact storage, and whether
  it's wired to **live coaching** or only the **dormant generation** path. *This matters and should
  be confirmed before building* — we don't want a parallel graph if one is already plumbed in.

---

## 3. The four decisions (with where Claude Code lands)

### Q1 — Frame the graph as PRIOR + POSTERIOR?
The same structure can be fed by **population visual consensus (Pinterest)** *or* **per-user feedback**.
Pinterest = a day-one **prior** (solves cold-start: the user-feedback graph is empty for a new user);
user behavior then **updates** it toward that person.
- *Trade-off:* adds a blending/decay design — how fast should personal feedback override the prior?
- **Claude Code: YES.** Cleanest fit, and it maps onto the strategy directly — **Pinterest graph =
  the floor, per-user graph = the moat. One structure, two layers.** This is the strongest version of
  the idea.

### Q2 — Build the graph for COACHING, or because ASSEMBLY/GENERATION is coming back? *(the real fork)*
A graph's distinctive power — **multi-hop traversal to *assemble* outfits**, clustering coherent
"looks" — is a **generation** use case, and generation is dormant. For conversational **coaching**
("what goes with my leather jacket?"), you mostly need *one node's neighbors*, which the per-item
**consensus already gives you**.
- *Trade-off:* build the graph now = better long-term structure but more complexity than coaching
  strictly needs; stay with per-item consensus = simpler and sufficient for coaching, but you rebuild
  if assembly returns.
- **Claude Code: depends on the roadmap — and this is a product question, not a technical one.** If
  outfit-assembly/generation is on the roadmap, build the graph (it earns its complexity). If it's
  **coaching-only** for the foreseeable future, the per-item consensus is ~equivalent and simpler —
  **don't over-build.** *This is the decision everything else hangs on.*

### Q3 — Edge weight = LIFT, not raw co-occurrence?
Raw co-occurrence over-weights **ubiquitous basics** — white tee, dark jeans, white sneakers appear
in *everything*, so they get huge edges to everything (true but useless: "a leather jacket goes with
a white tee" — so does everything). **Lift / PMI** ("do X and Y co-occur *more than chance*?")
surfaces **distinctive** pairings.
- *Trade-off:* lift is slightly more complex and needs enough support to be stable; raw count is
  simpler but trivial.
- **Claude Code: LIFT (or PMI).** Raw frequency makes the graph say the same basics over and over.
  Design decision, not a tuning knob.

### Q4 — Treat the graph as POSITIVE-only (suggest, don't veto)?
Co-occurrence reliably says *"these go together"* (observed). It **cannot** reliably say *"these
don't"* — a low/zero edge may just mean **nobody pinned it** (absence of evidence ≠ incompatibility),
and Pinterest is aspiration-skewed.
- *Trade-off:* positive-only = safe but can't rule things out; allowing negative edges = more
  opinionated but **confidently wrong** on undersampled-but-valid combos.
- **Claude Code: POSITIVE-only.** Suggest pairings, never veto. Marcus's "joggers = low score"
  example is exactly the risky case — a low edge ≠ incompatible.

---

## 3b. A worked example that refines everything — the "white socks" rule
We traced one early mined rule — *"In streetwear, finish with chunky/retro sneakers + visible white
crew socks"* — back to its 9 source pins. It taught two things that apply to **all** of this (graph
or consensus):

**(a) Condition on the real DRIVER, not just the aesthetic; speak it as a FREQUENCY.**
All 9 source pins were wearing **shorts/jorts**. The visible socks are a **bare-ankle effect** — with
long trousers the sock disappears. So the rule was overstated: the true condition is **aesthetic +
bottom-type** (`streetwear + shorts`), not `streetwear`. And it should be voiced as a *frequency*, not
a rule: *"most times, streetwear with shorts finishes with retro sneakers + visible white socks."* The
support count **is** the hedge word (9/9 → "almost always"; 6/9 → "usually"; 4/9 → "sometimes").
→ **Consensus/edges must be conditioned on the real driver (we already capture bottom-type), and
expressed as frequency, never as a hard rule.**

**(b) The WHY splits in two — and only one is safe to generate.**
We'd loosely said "the model reasons the why at turn-time." Correction (founder): that's fine for
**light logical connective** ("with shorts you see the sock"), but the **cultural / historical** why is
a *fact the model can get wrong*. The real why here is cultural — *white socks + sneakers is a
streetwear signal popularized via NBA/basketball culture; the white sock makes the sneaker pop.* A
model inventing that origin could be confidently incorrect.
→ **The cultural WHY must be GROUNDED / sourced (with examples), never invented — it belongs in the
deep editorial knowledge layer, not turn-time generation.** This maps onto Eura's two tiers:
**Pinterest = the visual WHAT** (streetwear+shorts → white socks, 9/9); **the editorial layer = the
cultural WHY** (and Eura's streetwear-cultural entries already fire well — e.g. the Nigo entries in
the baseline). "Model reasons the why" is narrowed to connective tissue only.

## 4. Where Marcus + Wahab land *(fill in)*
- **Q1 (prior + posterior):**
- **Q2 (coaching vs assembly — the fork):**
- **Q3 (lift vs raw):**
- **Q4 (positive-only):**
- **Other considerations / disagreements:**

## 5. For Claude Desktop — what we want
Pressure-test the four positions. The one we most want challenged is **Q2** — *is a graph worth
building for a coaching-first product, or is it premature optimization for a dormant generation
feature?* Also flag anything we're missing (node granularity — "leather jacket" vs "brown leather
jacket"; conditioning edges on aesthetic/occasion vs keeping them flat; support/sparsity thresholds).
Honest trade-offs over agreement.

Also weigh **§3b** — the *condition-on-the-driver + frequency-hedge* point, and especially the
**WHAT vs. cultural-WHY split** (Pinterest supplies the visual WHAT; cultural why must be sourced in
the editorial layer, never model-generated). Is that division right — and where exactly is the line
between "safe to reason live" and "must be grounded"?
