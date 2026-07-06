# Backend Methods — Eura's Fashion Intelligence
<!-- Last verified: 2026-07-06 -->

Pure functions for outfit generation, retrieval, scoring, and visualization. Called by the controller and API. Outfit quality lives here — Eura's coaching credibility depends on it. The product around this code (GRWM voice coaching) is the differentiator, but if these functions produce bad outfits, no amount of warm conversation can save it.

## Layout
```
methods/
├── generation/                (9 modules + __init__, ~7,039 lines) 🔴
│   ├── __init__.py            (141)  — Public API + USE_SCORECARD_GENERATION flag
│   ├── core.py               (1878)  — Main create_outfit() + generation pipeline
│   ├── scoring.py            (1260)  — score_outfits_batch (gpt-4o-mini), _adaptive_blend
│   ├── targets.py            (1022)  — infer_outfit_targets (formality, vibes, palette)
│   ├── inspo.py               (979)  — Inspo feed batch generation (N outfits, style rotation)
│   ├── anchor.py              (722)  — Anchor item selection
│   ├── profiles.py            (422)  — User profile preprocessing
│   ├── complementary.py       (243)  — suggest_complementary_items
│   ├── vibes.py               (216)  — Vibe taxonomy + matching
│   └── composition.py         (156)  — Outfit composition rules
├── outfit_scorecard.py        (533)  — 🔴 OutfitScorecard.evaluate_batch (gpt-4o-mini default via SCORECARD_MODEL env var)
├── scorecard_gates.py         (511)  — Compatibility filtering gates
├── scorecard_penalties.py     (487)  — Scoring penalties
├── scorecard_adapter.py       (493)  — Adapter between scorecard + scoring path
├── scorecard_fixes.py          (95)  — Fix recommendations
├── rating.py                 (1097)  — score_outfit_from_photo / from_items (Vision)
├── retrieval.py                (594) — Item fetching, filtering, similarity search
├── closet_analysis.py        (1171) — Wardrobe analysis, gap detection
├── wardrobe_integration.py   (1021) — Cross-category integration scoring
├── reverse_search.py           (757) — Reverse item search
├── reverse_search_config.py    (121) — Reverse search config
├── rejection_extractor.py      (223) — Extract rejection signals from user feedback
├── visualization.py            (173) — Wraps services/visualization (Gemini mannequin)
├── outfit_preview.py           (106) — Composite preview image
├── utility.py                  (172) — Debug helpers
└── prompts/                   — Prompt templates (.txt files)
```

## ⚠️ Dual Scoring Landmine
Two independent outfit-scoring paths exist. Changes to one do NOT propagate to the other:
- `generation/scoring.py::score_outfits_batch()` — gpt-4o-mini, env-configurable model
- `outfit_scorecard.py::OutfitScorecard.evaluate_batch()` — gpt-4o-mini default, overridable via `SCORECARD_MODEL` env var
- Toggled by `USE_SCORECARD_GENERATION` flag in `generation/__init__.py`
- Track N9 in `EURA_CLAUDE_CODE_PLAN.md` will unify these. **Don't add more model routing complexity until then.**

## Adaptive Blend (Triple-Site Hazard)
`_adaptive_blend()` is defined in `generation/scoring.py` but called from **three locations** in `generation/core.py`. If you tune the blend ratio, update all three or none — drift between sites silently changes generation behavior.

## Conventions
- **Functions return dicts**, never raise to caller. On failure: `return {"error": "description"}`.
- **All public functions have type hints + docstrings**. Item dicts always include `semantic_data` (formality 1-10, vibes, tone, seasonality).
- **Lazy singletons** for expensive resources (`get_openai_client()`, FashionCLIP model). Module-level cache.
- **Prompt templates** in `prompts/*.txt` and loaded via `_load_prompt(name)` with caching. Tune prompts before tuning code.
- **3-tier scoring discipline**:
  1. Deterministic against targets (`score_item_against_targets`, `score_outfit_against_targets`) — no LLM
  2. Batched LLM scoring (`score_outfits_batch`) — single call for many candidates
  3. Vision-based (`score_outfit_from_photo`) — only when needed for user-facing rating

## Eura context
- The user's relationship with Eura compounds — generation must respect Style DNA, taste ledger, and explicit "avoid" preferences from the user profile.
- **Taste extraction is conservative.** Never infer preferences from occasion-driven requests ("I need formal for a wedding" doesn't mean the user likes formal). Only explicit signals update the taste ledger.
- Outfit generation isn't the product — coaching is. Generation gets called when Eura says "Show me something for tonight" mid-coaching, or in DJ mode when the user asks for ideas. Latency matters more than perfect ranking; the user is talking, not browsing.

## Pre-Change Checklist
- [ ] Touching anything in `generation/`: SEPARATE COMMIT. Diff-review before push. Coordinate with cofounder.
- [ ] Don't add LLM calls to hot paths — every call is ~500ms minimum
- [ ] Item dict keys are consumed by frontend — adding optional fields is safe; renaming breaks the iOS app
- [ ] Cross-category compatibility gates (in `scorecard_gates.py`) are subtle — read existing tests before relaxing them

## Pitfalls
- Circular import risk between `generation/` ↔ `rating.py` (worked around with lazy imports — keep doing that).
- `generation/core.py` is 1,878 lines — splitting it is in scope post-TestFlight, not now.
- The `accessory` and `bag` sub-categories need a `sub_category` migration before fully working — see "Key technical debt" in `EURA_PRODUCT_REPORT_UPDATED.md`.
- No automated test suite for outfit quality. Test by running real prompts against a populated user.
