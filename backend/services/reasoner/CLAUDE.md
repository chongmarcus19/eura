# Backend Services — Reasoner (structured read + verdict)
<!-- Last verified: 2026-09-08 -->

The structured read/verdict pipeline. Where `services/fashion/` supplies what Eura *knows*, this
package is where she *applies* it to a specific look and commits to a judgement. ~7,100 lines
across 16 modules, plus `prompts/reasoner_advisor.py` at the prompt layer.

This subsystem post-dates the root CLAUDE.md's original architecture tree, which is why it went
undocumented for so long. In practice a large share of the "fashion judgement is the product"
claim now runs here.

## Layout
```
services/reasoner/
├── prompts.py       (largest) — the reasoner prompt surface
├── pipeline.py      (large)   — orchestration: phases in order, floors applied, verdict emitted
├── phases.py                  — the phase stack (perception -> fit -> taste -> verdict).
│                                THE canonical one. A truncated fork briefly lived at
│                                services/llm/phases.py; it was unimportable and is deleted.
├── config.py                  — models + prompt versions per phase
├── schema.py                  — the verdict/read shapes
├── checks.py                  — post-conditions on a produced verdict
├── negative_control.py        — the "would she say this about a blank frame" control
├── c_invariance.py            — invariance checks across phrasings
├── floors.py                  — occasion/formality floors
├── retriever.py / knowledge.py / diet.py / taste.py — what reaches the prompt
└── persistence.py             — writes verdict_artifacts
```

## Persistence
Verdicts land in the `verdict_artifacts` table (migrations 055-059). 055 created it as an
offline instrument; 057-059 added `user_id`/`frame_hash` and renamed `adopted` to
`read_narrated`, at which point the verdict became wired and narrated rather than observed.

## Conventions
- **A channel that cannot be read off the report is not finished.** This package is where that
  standing rule was learned — see the 2026-08-10 entries in the root `DESIGN_LOG.md`. A counter
  computed and never surfaced is the same defect as one never computed. Absent data must render
  as absent, never as zero.
- Several modules (`floors`, `knowledge`, `persistence`, `retriever`, `taste`, `diet`) currently
  have test-only importers. That is **not** evidence they are dead — this is an actively moving
  round. Check `git log` before concluding anything here is cold.
- Model routing is per-phase via `config.py`, not through the global `model_router` defaults.
