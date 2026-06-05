# Eura — Compositional "What-Works" layer (design v0.1)

> **Status:** design exploration, **not** a build spec. **v0.1 folds in the Claude Desktop review:**
> §6 reordered around a **P0 causal probe** (does injecting an *authored* move reduce inconsistency, before
> any mine), taste wired into the serve resolver (D6), coloring/build captured as attributes (D4), per-move
> stratified extraction (P2), clustering key + voice-form specified. Next step is **running P0**, not another
> review. Supersedes the *direction* of the v2.2 consensus
> buildspec (`EURA_CONSENSUS_WHAT_LAYER_v2_buildspec.md`) — that doc's **mine-everything / per-slot
> marginals** half is **shelved**; its serve-side discipline survives (§7). Built from a long validation
> session whose verdict is in `pinterest_mining/docs/consensus_validation_verdict.md`. **For Claude Desktop
> review:** the goal here is to pressure-test the *approach + the decisions/trade-offs*, and especially the
> **validate-first plan (§6)** — we are deliberately going slow and will not build until the premise is tested.

## 0. The reframe (what changed, and why)
The v2.2 layer stored **per-slot frequency marginals** ("footwear: loafer usually; bottom: pleated
trousers often") — independent counts per garment slot. Validation showed that's **a flat list a strong
model already knows**, so it added little, and on common scopes injecting it was neutral-to-harmful.

The new unit is a **remembered combination that works** — a *path*, not per-slot counts. Eura holds a
library of *"these go together, worn like this"* exemplars **so she's consistent about them**, the way a
seasoned stylist just *knows* a set of moves. It is **internal knowledge, not a generator** and **never
recited** (§7).

**The value proposition is CONSISTENCY, not new knowledge.** The divergence map showed models *know* most
conventions; the A/B showed current Eura still got the scope-correct call **0/12** under coaching load —
it *knows but doesn't reliably apply.* So the layer's job is to make Eura **consistent** about the good
paths she already half-knows. (This is the one value claim our data actually supports — and the one §6 must
re-test for the compositional version.)

## 1. Hard-won constraints (so the design respects them)
- Models already hold ~83–97% of conventions cold (divergence map) → **don't store what models know; store
  what they apply *inconsistently* or miss.**
- **Facts-only, no "why."** Store the combination + the observable moves; never the mechanism
  ("contrast carries it"). (We even had a lint for this.) The *why* is generated live if needed.
- **On-body source, not flatlays.** The valuable part — the *moves* (collar open, sleeves rolled, sweater
  draped, half-tuck, cuffed, belt↔shoe coordinated) — is **how it's worn**, only visible **on a body**.
  Flatlays/grids show *which items combine* but are blind to the moves, to fit on a real build, and to how
  color reads on skin. (Reason on-body wins; see Decision D2.)
- **The gate is currently broken** — it admitted a color-chart infographic and a 20-tile flatlay grid as
  single outfits, polluting the data. A clean restart **must** fix this (Decision D1).
- **Taste outranks this layer, always** (§7) — it's the floor Eura pushes against, never the verdict.

## 2. The unit — an "outfit recipe"
A facts-only record of one *worn* look:
```
recipe = {
  scope:       { gender, theme, season, formality },          # where this lives
  combination: [ {role, type, color, texture, fit} … ],        # the items, worn together
  moves:       [ {move: "sweater draped over shoulders",
                  voice_form: "drape a sweater over your shoulders"} … ],   # screenless spoken form (D5)
  hero:        "the standout piece, if any (e.g. statement belt, the jacket)",
  wearer:      { coloring, build },     # DESCRIPTIVE attributes for serve-time match (D4) — NOT a scope key
  # NO 'why'. NO per-slot frequency.
}
```
The **moves** are the differentiator — compositional knowledge a flat item-list (and often a model under
load) misses. Each move carries a **`voice_form`** because Eura is voice-first/screenless (review Gap). The
**`wearer`** attributes let serve match a move to the actual user's build/coloring (D4).

## 3. Architecture (source → extract → represent → serve)
1. **Source:** on-body outfit photos for a scope (existing Kimi/Pinterest pipeline) — **with the gate fixed**
   to keep on-body and drop graphics/flatlays/grids (D1).
2. **Extract:** per image, the `recipe` (§2) — combination + **moves** + hero. Extends the current Stage A
   extractor (which already has `layering`/`details`) with explicit move-capture.
3. **Represent:** a **library of recipes**, deduped/clustered into the **recurring moves/combos** per scope
   (D3). Not a frequency table.
4. **Serve:** inject the few most-relevant recipes/moves for the in-play scope into the coaching prompt as
   **internal grounding** — so Eura *consistently* reaches for them. Never recited; gated to fire only when
   relevant + confident (D6). Reuses the v2.2 serve-side (§7).

## 4. Design decisions & trade-offs (the forks Desktop should weigh)
- **D1 — Gate: on-body only.** *Decision:* the extractor must classify image-type and **admit only
  single-person on-body looks**; drop infographics/color-charts, flatlays, and multi-look grids. *Alt:* also
  *use* grids by splitting tiles (rejected — grids lack moves/fit/coloring, the part we want). *Trade-off:*
  stricter gate → fewer admitted images per mine (throughput cost) but clean data. **The pollution we found
  makes this non-negotiable.**
- **D2 — Source: on-body over flatlay.** *Decision:* on-body. *Trade-off:* on-body is lower-density (one
  look/image) and harder to extract (occlusion) — but it's the **only** source for all three of: the
  **moves**, **fit on a real build**, and **how color reads on skin**. Flatlay grids are denser/curated but
  blind to all of that. Because **revised D4 now CAPTURES all three** (not just moves), the on-body premium
  buys three signals, not one — resolving the "single point of failure" the review flagged.
- **D3 — Library vs clustered patterns (the sparsity question).** Because we want *remembered paths*, not a
  frequency distribution, the v0 "conjunctions are too sparse" wall **doesn't bite** — each recipe is a valid
  exemplar, no statistical recurrence required. *Decision:* extract recipes → **cluster/dedupe** to surface
  the **recurring moves/combos** per scope. *Clustering key (per review):* **within-scope first → by
  move-set signature (the §2 differentiator) → core-combo (top/bottom/shoe roles+types) as secondary —
  NEVER by exact items, and NEVER across scopes** (a half-tuck reads differently in smart-casual vs
  streetwear; cross-scope clustering would collapse meaningfully different recommendations). *Trade-off:*
  clustering loses individuality but yields a usable, non-bloated "these moves recur" set.
- **D4 — Capture the wearer's coloring + build.** *Decision (revised — founder call: "use coloring/build
  when applicable"):* **YES, but as descriptive recipe ATTRIBUTES used at SERVE time, NOT as mining scope
  keys.** Each recipe tags the model's apparent coloring (warm/cool/deep/light) and build (slim/athletic/
  broad…) when legible, so a move/combo can be matched/ranked against the actual user. *Why not a scope
  key:* conditioning the *mine* on complexion re-creates the cell-explosion + bias risk we rejected — and
  it's unnecessary (the user's own coloring/build come from Eura's profile, not the mine). *Trade-off:*
  attributes add light extraction + a serve-time match, but make on-body **earn its premium** (resolves
  review Blocker 2).
- **D5 — Move taxonomy (= the §6 STEP-0 authored baseline — build it FIRST).** *Decision:* a small
  controlled vocab of moves (open-collar, rolled-sleeve, shoulder-drape, half-tuck/full-tuck/untucked,
  cuffed, layered-open, belt-shoe-coordinated, tonal, contrast-base) + a logged fallback; **each move carries
  a `voice_form`** (§2). *Key insight (review):* enumerating canonical moves per scope **IS** ~80% of the
  "hand-authored move list" that's the cheaper alternative — so **author it first** and it doubles as the
  taxonomy, the P0 baseline, and a possible ship-without-mine v0. *Trade-off:* closed vocab is
  canonicalizable but may miss novel moves; **move-extraction reliability is UNTESTED (risk §5, gated by P2).**
- **D6 — Serve: TASTE-gated injection (taste is a CODE PATH, not just a contract).** *Decision:* inject
  recipes only on (a) scope-match + confident cluster, **AND (b) after filtering/ranking through the Taste
  Ledger** — drop/down-rank any recipe whose pieces or moves the user has **rejected**, bias toward stated
  preferences + matching wearer attributes (D4). *Why:* injecting a population move the user already said no
  to is **relationship erosion** — the opposite of the moat; §7's "taste outranks" must be **implemented
  here**, not merely asserted (review Blocker 3). *Trade-off:* the resolver needs Taste-Ledger access +
  a match step, but blanket scope-only injection both hurt on common cells (A/B) and erodes taste.

## 5. Open risks — what Desktop should pressure-test
1. **Does INJECTING a remembered move actually reduce inconsistency — enough in real use?** This (not "does
   inconsistency exist") is the load-bearing premise. *Partly proven:* in the quant A/B, injecting content
   moved non-obvious cells **0/12 → 8/12 under coaching load** — so it's not a pure attention failure that
   content can't fix. *But conditional:* the help was only **modest in free multi-turn** (Eura recovers, the
   user surfaces details). So the open question is whether it helps **enough in realistic multi-turn use**.
   **P0 (§6) tests exactly this, with authored moves, before any mine.**
2. **Move-extraction reliability.** Can the extractor reliably read the *subtle* moves (shoulder-drape,
   belt↔shoe coordination, half-tuck) — not just the easy ones (tuck-state, cuffing)? Untested. **P2 must be
   STRATIFIED with enough instances per move and report per-move agreement** — a blended number hides
   failure on exactly the rare/subtle moves that justify the layer.
3. **Recurrence vs idealization.** On-body Pinterest skews aspirational/model-shot — do the "moves" reflect
   real wear or editorial styling? (Same source-bias caveat as before.)
4. **It risks violating §1 ("don't store what models know").** Rolled sleeves / half-tuck ARE things a strong
   model knows cold. The "store for *consistency*, not knowledge" defense is **only valid if P0 confirms
   injection-improves-consistency.** Without P0, this is per-slot marginals in a new coat — the trap to avoid.
5. **The bar the mine must clear is the AUTHORED list, not bare Haiku.** A strong model can author canonical
   moves cheaply (D5 = that list). So the mine is justified **only if mined moves beat the authored list** —
   i.e. real on-body data holds moves/combos the model *doesn't* produce even when prompted to. The §6 gate
   sets exactly this bar.
6. **Voice expressibility** — handled by the `voice_form` field (D5/§2); minor, but the layer must improve a
   metric the screenless user can actually act on.

## 6. Validate-FIRST plan — REORDERED to test the CAUSAL premise (per review)
The premise is **not** "inconsistency exists" — it's "**injecting a remembered move reduces inconsistency,
enough to matter in real coaching.**" So: author first, test the *mechanism*, mine only if it clears the
authored bar. Steps in order:

- **STEP 0 — Author the move list per scope.** A strong model writes the canonical moves per scope (D5
  vocab). Cheap, and it triples as: the **move taxonomy**, the **P0 baseline**, and — if P0 passes — a
  **shippable v0 with no mine at all.** Build this first; everything downstream uses it.
- **P0 — The causal probe (MAKE-OR-BREAK; no mine needed).** Inject the **authored** moves via the kept MCP
  rig (`set_consensus`), **with vs without**, on the **same realistic multi-turn** coaching turns. Measure
  the **scope-correct-move consistency delta** (hit-rate / variance across N runs), **taste-filtered** (D6).
  - *Bar:* must help **enough in realistic multi-turn use** — not just the easy fixed-user regime. (We know
    injection helps **conditionally**: 0/12→8/12 under load on non-obvious cells, but only modestly in free
    multi-turn. P0 measures the delta in that *harder, realistic* regime.)
  - ***If P0 doesn't help enough → STOP.*** No mine helps; it's a prompt/attention problem, and the authored
    list (or a prompt fix) is the ceiling. **This is the probe that kills or de-risks the whole layer.**
- **P1 — Characterize the inconsistency (informs, doesn't gate).** Run the same turns **with/without
  coaching load** to isolate whether the failure is load-induced (→ points to prompt structure) vs genuine.
  (The 0/12 is n=12 — de-risk the motivation.)
- **P2 — Move-extraction reliability (gates the MINE specifically).** Hand-label moves on a **stratified**
  sample (enough positive instances of each move, esp. the subtle ones); run the extractor; report
  **per-move** agreement. If the subtle moves can't be extracted, the mine can't capture the part that
  justifies it.
- **GATE TO BUILD THE MINE:** **P0 positive** (authored moves help enough in real use) **AND** **P2 passes**
  (subtle moves extractable) **AND** a small pilot shows **mined moves beat the authored list** (the mine
  must clear the authored baseline, not bare Haiku). Otherwise: **ship/keep the authored list; no mine.**

> **Highest-leverage move (review): STEP 0 + P0 first.** Author the moves, inject through the rig, measure
> the consistency delta — before any mining. That one probe either kills the layer or de-risks it, and the
> authored artifact is needed for the taxonomy regardless.

## P0 RESULT (2026-06-04) — PASSED. The mechanism works; the mine is now optional.
Ran P0 (`backend/tests/_p0_move_injection.py`): 6 scopes, N=6 runs/condition, fixed user script (never
mentions the move), blind judge on "did Eura surface the target move?". **A (current Eura) 11/36 = 31% →
B (+ authored move) 29/36 = 81%, +50 pts.** Per scope: streetwear 0→6/6, workwear 0→6/6 (clean wins);
old-money 0→3/6, smart-casual 0→2/6 (**partial — the move still leaked even when injected → injection
FORMAT matters, a prompt lever, Desktop's attention point half-confirmed**); minimal 5→6/6, leather-jacket
6→6/6 (already consistent, nothing to add). Current Eura **reliably MISSES** the gap moves (all A=0/6) — not
variance, consistent absence.
**Implications:**
- ⚠️ **RE-SCOPED (Desktop review):** P0 scored *move-surfacing* (did the injected token appear) — which for
  a strong instruction-follower is close to true-by-construction. It confirms **injection reliably places
  content**, and that **current Eura reliably OMITS these moves unaided (A=0/6)** — but NOT that surfacing
  them improves the *styling* (a surfaced move can be *wrong* — e.g. the smart-casual half-tuck under a
  blazer). **Outcome-consistency is unmeasured; "mechanism works / validated" overstated it.**
- The **authored-move list + gated injection** is a *plausible cheap layer*, but the +50 is injection-format
  efficacy, not better coaching. The **mine remains unproven** (mined-beats-authored never ran).

## LEATHER-JACKET MINE + CORRECTNESS PROBE (2026-06-04) — SERVE mechanism validated; MINE UNPROVEN; gating untested.
First real compositional mine (black vs cream leather jacket, on-body, gate-fixed; `compile_ways.py`).
**Mine findings:**
- **Conditionality proven from real data:** black jacket **50% all-dark base** vs cream **19%** — the rule
  forks on jacket color (my flat authored "leather→dark base" was right for black, wrong for cream). The
  *dominant* cream way is **tonal-light (cream-on-cream)**; dark-base is a cream *minority*.
- **Multiple ways captured** (black 5, cream 7), ranked by frequency — variety stored, not collapsed.
- **The gate WORKS** — it cleanly dropped 11/11 black flatlays/collages ("clothing laid flat, no body";
  one "mood-board collage with price labels"). The pollution risk is handled.
- **Sourcing is the real hurdle, not the gate.** "black leather jacket *outfit*" returned all flatlays in a
  cold/throttled session; "*street style*" returned on-body. Note: a **logged-out/disposable scraping
  session skews to SEO/product/flatlay** vs a logged-in personalized feed (founder's phone showed on-body
  for the same query). And the gate filters by image-*type*, so **flatlay/product ADS are dropped but clean
  on-body ADS pass** (acceptable — still real looks; a prod version might down-weight shopping pins).

**Correctness-in-context probe (`backend/tests/_correctness_lj.py`, N=6, same wardrobe, only color changes):**
- **Current Eura OVER-GENERALIZES:** told the jacket is **cream**, it recommended a **dark base 6/6**
  ("dark jeans / black trousers") — treats cream exactly like black. Black it gets right 6/6 (no help needed).
- **Injecting the mined ways HELPED but did NOT fully fix it:** cream B went 6/6-over-generalized →
  3 mixed / 2 over-generalized / 1 wrong (**0/6 fully correct**). It nudged the *top* lighter but **still
  defaulted to a dark bottom** — the sticky dark-base default **overrode** the injected rule.
- **VERDICT (re-scoped after Desktop review): SERVE mechanism validated; MINE UNPROVEN; gating untested.**
  - *Serve (validated):* the injection-FORMAT finding is real and isolated. A *weak* "internal, don't
    recite" injection is overridden (0/6); an explicit **directive** flips Eura to color-appropriate
    **6/6** — in her own voice, not reciting (§9 survives). Rule: *inject as a directive, not passive trivia.*

    | injection format | cream correct |
    |---|---|
    | none / weak "internal, don't recite" hint | **0/6** |
    | explicit directive / negative / item-specific / combined | **6/6** |
  - *Mine (UNPROVEN):* this experiment varied only **format** — **both arms used the MINED rule** — so it
    does NOT validate the mine. The §6 gate (mined must beat **authored**) never ran, and "cream→tonal-light"
    is a conventional rule a model authors cold, so **authored+strong would plausibly also hit 6/6.** Mine
    value = untested.
  - *Real outcome finding:* current Eura **over-generalizes** the conditional (cream jacket → dark base 6/6).
    Genuine gap — but whether a MINED or an AUTHORED rule fixes it is the open question.
- **LOAD-BEARING CAVEAT: strong injection overrides the default → a WRONG/mis-matched rule does STRONG
  damage.** D6 gating + taste-filter are the only mitigation and are **design-only — no experiment included a
  taste layer.** Strong-override + untested-gate = the **production blocker.**
- **GATES STILL OUTSTANDING before any build:** (1) **authored-vs-mined on NON-OBVIOUS conditionals** (does
  the mine beat what a model writes cold? — the build-or-drop decider); (2) a **gating / wrong-rule
  containment** probe with a taste layer present; (3) a **human-graded outcome** subsample. Until (1), the
  mine stays shelved per §6. Also missing: a **no-inject-when-already-correct** D6 signal (minimal/LJ scopes
  were 5→6 / 6→6 = pure downside), and a **voice-modality** check (everything ran on text).

## 7. What survives from prior work / what's shelved
- **Survives:** internal-palette-**never-recited** (§9 of v2.2); **taste-outranks-consensus** (§9.1, the moat
  guard); the **brand_graph parallel-channel** integration pattern (Marcus owns the wiring); the Stage A
  extractor as the base (with the gate fix + move-capture added); the MCP A/B rig
  (`eura_mcp/consensus_injection.py` + `set_consensus`) for testing.
- **Shelved:** the mine-everything pipeline, per-slot marginals, soft-membership clusters, the season/
  formality cell explosion, Wilson hedging, observable-slots, dedup-at-scale — all overkill for a small
  remembered-moves library.
