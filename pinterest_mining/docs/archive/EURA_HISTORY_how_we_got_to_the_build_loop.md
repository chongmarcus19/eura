# How we got here — the road to the build-loop MCP decision

> A human-readable narrative of where we came from, what we built, what each step taught us, and why
> that chain ended in the decision (2026-06-04) to **pause mining and build the MCP build-loop harness.**
> Companion to `EURA_KNOWLEDGE_LAYER_strategy.md` (the forward design). Records, not theory.

---

## The goal that never changed
Eura is a voice-first, taste-first style coach for men. Her **fashion knowledge layer** is the center of
gravity — the thing meant to make her visibly better than ChatGPT from session one. From the start, the
**one question** has been:

> Does grounding Eura in real outfits make her styling advice **more concrete / current / less bland**
> than her own generic model knowledge?

Everything below is us trying to answer that honestly — and repeatedly discovering the answer was subtler
than the experiment we'd just run.

---

## Chapter 1 — Mine everything, store per-slot "marginals" → DEAD
**What we built:** a Pinterest mining pipeline (`pinterest_mining/stage_a/`): discovery via **Kimi
WebBridge** browser automation, vision extraction via **Claude Sonnet**, a **gate** to drop
flatlays/graphics, and a store of **per-slot frequency marginals** ("footwear: loafer usually; bottom:
pleated trousers often") — the v2 "consensus / what-layer" buildspec.

**What it taught us:** per-slot marginals are **a flat list a strong model already knows.** Injecting them
was neutral-to-harmful on common scopes. → **Shelved.** First hard lesson: *don't store what the model
already holds.*

## Chapter 2 — The divergence map → the mine DOES know *some* things
**What we built:** a comparison of model-cold answers vs mined reality on non-obvious cells.

**What it taught us:** on 6 non-obvious cells they diverged **5/6** — the model over-refines / defaults
heritage / blands out, while real Pinterest showed more casual, current, specific reality (carpenter pants
*with loafers* despite the model's "never dress shoes"; chunky sneakers as streetwear not smart-casual;
burgundy with light blue). So there **is** signal a strong model misses. **Caveat that haunts everything
after:** the queries ("street style") biased the results — the mine reflects what you search.

## Chapter 3 — The "compositional / what-works" pivot → and the rules trap
We reframed the unit from per-slot counts to **remembered combinations** ("these go together, worn like
this"). But under the pressure to make it testable, the design **drifted into conditional RULES**
("cream jacket → tonal-light base", "leather → dark base"). We ran two real experiments:

- **P0 — authored-move injection** (`backend/tests/_p0_move_injection.py`): injecting an authored move
  moved move-surfacing **31% → 81%** across 6 scopes. Looked like a win — **then re-scoped:** that metric
  is *did the injected token appear*, which for a strong instruction-follower is ~true-by-construction. It
  proved **injection reliably places content** and **current Eura reliably omits these moves unaided**
  (A=0/6) — but **not** that surfacing them makes the *styling* better. ("Mechanism works / validated"
  overstated it — overclaim #2.)

- **Leather-jacket mine + correctness probe** (`compile_ways.py`, `backend/tests/_correctness_lj.py`):
  real data proved **conditionality** (black jacket 50% all-dark base vs cream 19%); the gate cleanly
  dropped 11/11 flatlays; **current Eura over-generalizes** — told a *cream* jacket it recommended a dark
  base **6/6**, treating cream like black. Injecting the mined rule helped but didn't fully fix it. And
  the decisive flaw: **both arms used the MINED rule**, so it varied only injection *format* — it
  **never tested whether the mine beats an authored rule.** VERDICT: *serve mechanism validated; mine
  unproven; gating untested.*

**Two findings survived as real:** (a) **injection FORMAT is a lever** — a weak "internal, don't recite"
hint is overridden (0/6); an explicit **directive** flips Eura to color-appropriate **6/6**, in her own
voice. (b) **A strong/wrong injection can override Eura's *correct* default** — so a mis-matched rule does
*strong damage*, and taste-gating (the only mitigation) was **never tested with a taste layer present.**

## Chapter 4 — The founder call: kill the rules, go back to exemplars
Turning real looks into rules/statistics is **lossy and bland** — it destroys the specificity that is the
whole point. The unit should be the **complete remembered look** (*baggy burgundy pants · black henley
tucked · Doc-Martens · custom-buckle belt · gold rings*), retrieved **whole**, matched to the user's
taste — with **embeddings as the retrieval index** (not an aesthetic judge; quality borrowed from vetted
real sources). This is **v0.2** (`EURA_KNOWLEDGE_LAYER_strategy.md`), plus the **delta loop**, **vetted-
account sourcing**, and the **on-demand camera**.

## Chapter 5 — The realization that reframed the priority
Step back across all of it and one finding is load-bearing, and it's **not** "the mine knows things." It's:

> **Eura knows but doesn't reliably apply.** Under coaching load she got the scope-correct call **0/12**
> — she knows the convention, she just doesn't reach for it consistently.

If the wall is *application*, not *knowledge*, then **a mine is not obviously the fix** — a prompt might
be. And the honest, cheapest test of the real premise ("does injecting a remembered move actually improve
coaching, *enough*, in realistic multi-turn use?") doesn't need a corpus at all: **author the moves and
inject them under realistic coaching load.** If a prompt mechanic closes the gap, the entire mining
architecture is solving a problem ten lines of prompt already solve. If it doesn't, we've isolated whether
it's a prompt/attention problem vs a genuine knowledge gap — *before* spending anything on sourcing.

## Chapter 6 — The decision (2026-06-04): build the MCP build-loop harness; pause mining
So the next move is **not** more mining — it's to test the **propose → gap → substitute build-loop**
mechanic on the base model (Haiku 4.5) + a prompt, under live coaching load. To run that test
deterministically you must **control what the simulated user owns** ("has burgundy pants, has a tee, does
NOT have a henley"), the **in-play item**, and the **occasion** — so the substitute path can be set up
reproducibly and graded.

That is exactly **Workstream A of the build-loop spec**
(`EURA_BUILD_LOOP_mechanic_and_harness_spec_v0.md`): extend the existing **`eura_mcp`** seeding tool with
`owns` / `in_play` / `occasion` + a `build_loop` grading block, drive scenarios through the **real
MiraController**, and watch how Eura coaches a seeded user. **Pause mining** until coaching proves it
actually needs grounding (the v0.2 gate: a retrieved look must beat a cold-authored one, human-judged).

---

## What we actually built along the way (inventory)
- **Mining pipeline** — `pinterest_mining/stage_a/` (extractor, gate, configs/runs); discovery via **Kimi
  WebBridge**; vision via Claude Sonnet. Gate validated (drops flatlays/collages). `compile_ways.py`
  compiles ways from a contrast mine.
- **Validation experiments** — `backend/tests/_p0_move_injection.py`, `_correctness_lj.py`,
  `_injection_format_lj.py`, `_author_cold.py` (throwaway probes; archived on `knowledge-mining-pipeline`).
- **MCP A/B rig** — `eura_mcp/consensus_injection.py` + `set_consensus` (monkeypatches the coaching
  prompt to inject grounding; archived on `knowledge-mining-pipeline`).
- **MCP seeding tool (the live base for the build loop)** — `eura_mcp/` (`set_profile`, `send_message`,
  `inspect_state`, `reset`) routing through the real controller on `test_`-prefixed users.
- **Findings records** — `divergence_map_001.md`, `consensus_validation_verdict.md`,
  `contrast_run_001_findings.md`, `aesthetic_cluster_derisk_001.md`, `aesthetic_extraction_validation_001.md`.

## The discipline thread (why this history reads cautious)
We over-claimed **"validated"** three times — marginals "added little" (caught early), P0 "mechanism works"
(re-scoped to surfacing-not-outcome), leather-jacket "validated" (re-scoped to serve-format-not-mine).
External review caught each. The standing rule: **validate on the real, human-judged outcome — more
concrete / less bland — not a token-surfacing proxy; and don't build the mine before a thin slice proves
retrieval + grounding actually help.** The build-loop harness is the cheapest next probe that respects it.
