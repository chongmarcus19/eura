# Handoff → Marcus: the Pinterest extraction work + experiments

What we built to mine styling knowledge from Pinterest, every extraction approach we tried, and where
each one landed. Records only — the forward design is in `EURA_KNOWLEDGE_LAYER_strategy.md`.

## Kimi WebBridge — you'll need your own
It's not in the repo and can't be (a local daemon + browser extension on a personal machine, not a Python
dep). To set it up:
1. **Daemon:** `curl -fsSL https://cdn.kimi.com/webbridge/install.sh | bash` (installs the binary, starts it, drops in the skill).
2. **Extension:** install from https://www.kimi.com/features/webbridge and open your browser so it connects.
3. **Verify:** `~/.kimi-webbridge/bin/kimi-webbridge status` → want `running: true, extension_connected: true`.

Runs in a throwaway `mira_research` Chrome profile. Until both daemon + extension are up, the
`discover`/sourcing step won't run — **extraction on existing images still works with an API key.**

## The pipeline (what works)
`pinterest_mining/stage_a/`: **discover** (Kimi) → download (+sha256) → **gate + extract** (vision) →
validate → `observations.jsonl`. The **gate** admits only single-subject on-body photos and drops
flatlays/collages/graphics/grids — validated (dropped 11/11 flatlays on the leather-jacket run). Run it
with `ANTHROPIC_API_KEY` (`stage_a.py extract`) or manually (Claude-as-vision: `discover` → fill →
`ingest`). See `stage_a/README.md`.

## What we tried to extract, and where it got us
1. **Per-slot frequency palettes** ("loafer usually; trousers often") → **dead.** A flat list a strong
   model already knows; injecting it was neutral-to-harmful.
2. **Conditional rules** ("cream jacket → tonal base") → **rejected.** Turning real looks into rules is
   lossy and bland — it destroys the specificity that was the point.
3. **Divergence map** (model-cold vs reality, 30 cells) → models already hold **~83–97% of conventions
   cold**; the mine's *unique* value was **~3%**. A broad mine isn't justified just to teach conventions.
4. **P0 authored-move injection** (6 scopes) → move-surfacing **31% → 81%**, BUT that only measures "did
   the move appear," not whether the styling got better (re-scoped). It did prove: injection reliably
   places content, and current Eura reliably *omits* these moves unaided.
5. **Leather-jacket compositional mine + correctness probe** → real **conditionality from data** (black
   jacket 50% all-dark base vs cream 19%); current Eura **over-generalizes** (told cream, picks a dark
   base 6/6); **injection format is the lever** (weak "don't recite" hint 0/6, explicit directive 6/6).
   Caveat: both arms used the *mined* rule, so **mine-vs-authored was never tested → mine value unproven.**
6. **Aesthetic-cluster extraction** (assign a look's style) → single-label agreement **76%**, but
   **top-3-tag-set 93%** (two models pick the same style *set*, differ on the primary). Adopted soft /
   multi-cluster membership; disagreements all in the soft-casual middle, no wild misses.

## Where it landed
Extraction + the gate work and are reproducible (with an API key); **sourcing/discovery needs Kimi
(founder-side).** The load-bearing question — *does grounding beat a strong model authoring cold?* — is
**unproven**. So **mining is paused**: we're first testing whether coaching + prompting alone clears the
bar before investing more in the mine.

> Note (verify, don't redo): the old handoff's top item, **F1 — the Taste Ledger isn't learning**, looks
> already addressed by your L2b taste-extraction commits on `main`. The earlier baseline write-up is kept
> at `archive/handoff_to_marcus_phase1.md`.
