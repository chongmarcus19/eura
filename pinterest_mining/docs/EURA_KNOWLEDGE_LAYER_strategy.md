# Eura — Knowledge Layer Strategy (canonical)

> **One canonical doc.** Human-readable below; the **TL;DR** at top doubles as the
> LLM/Claude-Desktop quick-read (derived from this doc — if they ever disagree, the body wins).
> **Current as of 2026-06-04. Expect revision** — direction has moved several times; see §History.

---

## TL;DR (read this first)

- **What Eura is:** voice-first, taste-first AI style coach for men (iOS). Learns taste through
  conversation, no closet upload. Coaching model = Claude Haiku 4.5. Camera is **invocation-only**
  ("Eura, look at this"). Codebase still says "Mira."
- **The question this layer answers:** does grounding Eura in real, remembered outfits make her
  styling **more concrete / current / less bland** than her own generic model knowledge?
- **The unit is a complete remembered LOOK (exemplar), NOT a rule or a statistic.** e.g.
  *"baggy burgundy pants · black henley tucked · black Doc-Martens · custom-buckle belt · gold rings."*
  Store lots of these; **pick whole ones** for a user; adapt to what he owns. Never recite; taste outranks.
- **"Embeddings" = retrieval index, not an aesthetic judge.** Quality is *borrowed from vetted real
  looks*, not learned. Similarity clusters → the user's taste picks a neighborhood. Retrieve **whole**
  looks; never recombine pieces.
- **CURRENT STATUS (2026-06-04): mining is PAUSED.** We are first refining **coaching + prompting** to
  test whether Eura even *needs* a mine — many "gaps" may be promptable on the base model. See the
  **build-loop spec** (`EURA_BUILD_LOOP_mechanic_and_harness_spec_v0.md`) and the harness work on the
  `eura-build-loop` branch. The exemplar/embedding design below is **the plan IF coaching proves it
  needs grounding** — not a green-lit build.
- **Discipline:** we have over-claimed "validated" on proxy metrics 3× and been re-scoped each time.
  Validate on the **real, human-judged outcome** (more concrete / less bland), never a token-surfacing
  proxy. Don't build the mine before a thin slice proves retrieval + grounding actually help.
- **Hard parts (unchanged):** (1) **sourcing/coverage** of real on-body looks; (2) **retrieval
  relevance** — surfacing the *right* few looks for "this item + occasion + taste"; (3) **capture
  fidelity** — keeping the buckle/rings/tuck, not flattening to "pants, shirt, boots"; (4) **wrong-look
  containment** — strong injection can override correct defaults, so taste-gating is load-bearing and
  still untested with a real taste layer.

---

## 0. What Eura is (don't lose this)
Voice-first, taste-first AI **style coach for men** (iOS), **plus an on-demand camera** the user points
at something to show her. Learns taste through conversation — no closet upload. Coaching = Claude Haiku
4.5 (`backend/prompts/eura_coaching_system.py`, `build_coaching_prompt`). The fashion knowledge layer is
her center of gravity — the thing that makes her advice concrete and current instead of bland.

## 1. The reframe — exemplars, not rules
The unit is a **complete remembered look that works (an exemplar)** — not a rule, not a statistic.
Eura holds a large library of real looks and her job is to **pick the right whole ones** for a user,
then adapt them to what he owns and likes.

**Three things we explicitly rejected (founder calls):**
- **NOT per-slot frequency marginals** — a flat list a strong model already knows; neutral-to-harmful.
- **NOT conditional rules / aggregated stats** ("black jacket → dark base") — lossy and bland; turning
  real looks into rules destroys the specificity that *is* the value.
- **NOT a Pinterest/IG feed shown to the user** — this is Eura's **internal** knowledge base. She
  internalizes looks and styles in her own voice; she **never recites**. (Showing looks is an internal
  inspector for the team to audit what she knows — not a product surface.)

**Value proposition: SPECIFICITY → concrete, current, less-bland coaching.** Model cold: *"dark jeans and
a nice shirt."* Library: *the burgundy-henley-docs-buckle-rings look.* That granularity is the value, and
it's exactly what a rule/frequency-table flattens to nothing.

## 2. The honest mechanics of "embeddings"
- An embedding **does NOT judge aesthetics or learn quality** — it captures *what is similar to what*.
  No model training; use a **pretrained** (CLIP-style) embedding.
- **"It works" comes from the SOURCE, not the embedding** — store only looks that already work because a
  real person/stylist assembled them and they came from a trusted place (§4). No aesthetic judge to build.
- The embedding is the **index**: hold thousands of whole looks; retrieve the ones near a user's taste +
  the in-play item/occasion.
- **"Groups of people" emerge for free** — aesthetic clusters appear on their own; locate the user in
  that space (from likes/rejections + what he says) and pull from his neighborhood. Two axes: aesthetic
  (taste cluster) and physical (similar build/coloring, re-rank). Dissolves the old scope-cell explosion.
- **Discipline: retrieve WHOLE looks; never recombine.** Validity lives in the whole, not the parts.

## 3. The unit — a "remembered look"
Facts-only record of one real worn look:
```
look = { source:{account,platform,url}, items:[{role,type,color,material,fit,
         details:"custom buckle / gold rings / tucked / sockless"}…],
         moves:["henley tucked","sleeves pushed"], aesthetic:"rugged-streetwear",
         wearer:{coloring,build}, embedding:[…] }   # NO why, NO frequency, NO rule
```
**Capture fidelity is first-class.** The value is the granular specifics; if extraction flattens them,
the layer is pointless.

## 4. Sourcing — vetted accounts are the quality gate
The hard/impossible thing is judging item-by-item "is this stylish" with an algorithm. The robust thing
is **vetting the SOURCE, not the item.**
- **Allowlist trusted accounts/boards** → every look is pre-vetted by a human with taste; no aesthetic
  judge needed.
- **On-body image-type gate still runs** (admit single-person on-body; drop flatlays/charts/grids).
  Validated: dropped 11/11 flatlays/collages on the leather-jacket mine.
- **Net: vetted twice** — by source and by image-type.
- **Platform feasibility:** Reddit easiest (API, curated subs) → start here; Pinterest already wired
  (Kimi WebBridge + gate); Instagram hardest (anti-scrape/ToS, "possible but expensive", not the start).
- **Sourcing is the real hurdle, not the gate** — cold/logged-out sessions skew flatlay/SEO; logged-in
  curated returns on-body.

## 5. Serve — the delta loop
At turn time Eura: (1) sees/hears what the user has/wears (voice or on-demand camera), (2) retrieves the
few most-relevant **whole looks**, taste-matched, (3) runs the **delta loop**. The **delta** = whatever's
in a retrieved look the user doesn't have on. Per delta item:
- **Has it →** "you've got X, throw it on."
- **Likes it →** learn it; lean future suggestions that way.
- **Doesn't have it →** surface it to acquire (a shopping / "mart" path).

**Why it's the centerpiece:** every has/likes/doesn't-have answer is *both a styling move AND a taste
signal* — the taste profile **accretes from the conversation itself**, improving retrieval next time.
This answers "where does taste come from?". Whole looks (not rules) make this work: a rule can't generate
a rich, specific delta.

**Serve discipline (non-negotiable):** taste **outranks** the library (drop/down-rank rejected
pieces/moves); **never recited**; **commerce stays downstream of taste** (only deltas that fit his taste —
the moat is trust; let commerce lead and it erodes trust).

## 6. The internal inspector (team, not user)
Read-only view of the knowledge base for founder + Marcus. Answers **"what does Eura know?"** (browse the
library; the **delta over what a strong model already knows cold** is the only valuable part) and **"is it
accurate or editorial fantasy?"**. It says nothing about whether the right look gets **retrieved** for a
real user — that's §7.

## 7. Validate-FIRST — prove the spine on a thin slice before building anything
**Premise to test:** can we retrieve the RIGHT whole looks for a user + taste + in-play item such that
grounding Eura makes her measurably more concrete/current/less-bland — without serving wrong/off-taste
looks?

**Discipline:** dependent variable = **human-judged outcome** (founder + Marcus), **pre-registered with a
bar before running**. Not "did the look get retrieved" (true-by-construction). Not an LLM token metric.

**Thin slice:** ~20–30 real whole looks from 2–3 vetted accounts (on-body gated, one taste-neighborhood),
embedded with tags → inspector eyeball (capture fidelity + source quality) → seed one user's taste →
retrieval test (relevant + correctly taste-gated?) → **3-arm grounding test** (A cold / B cold-authored
look / **C retrieved whole look**), human-judged; **C must beat B**, taste ledger present. Gate to build
the mine: capture fidelity passes **AND** retrieval relevant + taste-gated **AND** C beats B.

> **But first (current):** test whether the *coaching prompt alone* on base Haiku already clears the bar
> on these behaviors — the build-loop spec's propose→gap→substitute mechanic. If a prompt fix closes the
> gap, the mining architecture may be solving a solved problem. That's why mining is paused.

## 8. What survives / what's shelved
- **Survives:** never-recite; taste-outranks; the Stage A extractor as capture base (+ gate fix +
  full-detail capture); the MCP A/B rig (archived on `knowledge-mining-pipeline`); Kimi WebBridge for
  sourcing; the `brand_graph` parallel-channel pattern (Marcus owns wiring).
- **Shelved:** conditional rules, per-slot marginals, frequency tables, season/formality cell explosion,
  Wilson hedging, soft-membership clusters — all the statistics machinery.

## History — how the direction moved (and where the old docs are)
1. **v2 — "consensus / what-layer" buildspec** (mine-everything, per-slot marginals). Validation showed
   marginals are a flat list the model knows → **shelved.** → `archive/EURA_CONSENSUS_WHAT_LAYER_v2_buildspec.md`
2. **v0 — "compositional what-works"** (drifted into *conditional rules*: cream→tonal, etc.). Rules are
   lossy/bland; founder rejected. Its **result appendices are real evidence** (P0 move-injection 31→81%
   but re-scoped as surfacing-not-outcome; leather-jacket over-generalization cream→dark 6/6). →
   `archive/EURA_COMPOSITIONAL_WHATWORKS_design_v0.md` (keep for the results).
3. **v0.2 — exemplar/embedding** (this doc consolidates it). Pulled back to **remembered whole looks** +
   the delta loop + vetted sourcing + camera.
4. **2026-06-04 — pause mining, coaching-first.** Test if the base model + prompt already clears the bar
   before investing in the mine.

## Pointers
- **Full narrative history (how we got here):** `EURA_HISTORY_how_we_got_to_the_build_loop.md` (this folder).
- **Active build spec (coaching harness):** `EURA_BUILD_LOOP_mechanic_and_harness_spec_v0.md` — lives on the
  **`eura-build-loop`** branch (`Mira/docs/`), **not here**: it's *unbuilt coaching work*, deliberately kept
  off this mining branch so it isn't merged before it's built.
- **Empirical records:** `divergence_map_001.md`, `consensus_validation_verdict.md`,
  `contrast_run_001_findings.md`, `aesthetic_cluster_derisk_001.md`, `aesthetic_extraction_validation_001.md`.
- **Branch/merge state:** `BRANCH_NOTES_clean_merge.md`. **Archive (superseded):** `archive/`.
- **Infra:** coaching prompt `backend/prompts/eura_coaching_system.py` (Haiku 4.5); mining pipeline
  `pinterest_mining/stage_a/`; MCP A/B rig on `knowledge-mining-pipeline`; keys in `backend/.env`.
