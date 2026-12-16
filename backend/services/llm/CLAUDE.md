# Backend Services — LLM (OpenAI Wrapper)
<!-- Last verified: 2026-09-08 -->

OpenAI client + per-task model router. GPT-4o / GPT-4o-mini / Vision API calls flow through `openai_client.py`; `model_router.py` also routes several coaching/knowledge tasks (`persona_response`, `coaching_read`, `knowledge_rule_sourcing`, `brand_intake_research`, `need_generation`, `feed_judge`, `sim_coaching_judge`) to Anthropic's `claude-sonnet-4-6` — this layer is not OpenAI-only. Used by the controller (intent classification, response combining, persona), the methods layer (generation, rating), the API layer (image analysis), and the Hume CLM endpoint.

## Layout
```
llm/
├── openai_client.py   (990 lines)  — 🔴 OpenAIClient: sync + async wrapper, vision, batched analysis
├── model_router.py    (219 lines)  — Per-task model routing (replaces the cut MCP server idea); MODEL_ROUTES dict, OpenAI + Anthropic
├── persona_client.py  (337 lines)  — PersonaClient: task-routed Anthropic/OpenAI-compatible client used by eura_controller.py
├── task_completer.py   (63 lines)  — complete(); used by brand_edge_intake.py, brand_graph_research.py, knowledge_intake.py, mart/sim harnesses
├── prompts/
│   └── analyze_clothing_with_taxonomy.txt   — Semantic extraction template
└── __init__.py        — Exports OpenAIClient
```

## What This Layer Owns
- **Vision calls** with base64 image encoding (`analyze_with_vision`, `analyze_frame_comprehensive`)
- **Text-only chat completions** (`analyze_with_text`)
- **Batched comprehensive frame analysis** — image_type + items_detected + segmentation prompt in a single call (60-70% cost saving over separate calls)
- **Clothing semantic extraction** — 13 descriptors (type, color, material, pattern, fit, style, formality 1-10, vibes, seasonality, etc.)
- **Safe defaults on API failure** — never raises; returns a structurally valid dict so callers don't crash

## Sync / Async Tension
There's known tension between the sync `OpenAIClient` (used by methods) and `AsyncOpenAI` (used by controller + API + Hume CLM). The async path matters for voice latency. When adding new call sites in the voice path, prefer the async client. Don't introduce a third pattern.

## Conventions
- **Image data passed as `bytes`**, not file paths
- **JSON responses are parsed defensively** — GPT sometimes wraps JSON in markdown code fences. Strip ``` markers before parsing.
- **Token caps**: 800 max_tokens for batched comprehensive analysis (`analyze_frame_comprehensive`/`_async`), ~300 for semantic extraction. Don't bump these without a reason — output bloats prompt cost.
- **Logging**: log token counts and model name for cost tracking, never log raw image bytes or full responses.
- **Model selection**: within `openai_client.py`, prefer mini for routing/classification, 4o only when a call genuinely needs vision/quality. The `requires_4o` flag (already live in `controller/intent_classifier.py`, not a future item) gates this — when in doubt, default to True. Separately, `model_router.py` routes the actual coaching read (`persona_response`/`coaching_read`) to Claude Sonnet 4.6, not gpt-4o at all.

## Output Schema (load-bearing)
`analyze_frame_comprehensive()` returns:
```python
{
  "image_type": "handheld" | "worn" | "laid_flat",
  "items_detected": [{"base_type", "base_category", "display_name", "color",
                      "color_secondary", "style", "season", "material",
                      "description", "formality", "vibes", "seasonality"}],
  "clipseg_prompt": str | None,    # only handheld/laid_flat
  "item_count": int,
}
```
Storage layer expects the 13 semantic fields — removing any breaks the CV→DB pipeline.

## Pre-Change Checklist
- [ ] Adding a new method? Use facade pattern — domain-specific name, return safe defaults on failure
- [ ] Changing prompt templates: test on real images; semantic accuracy is hard to measure but easy to silently degrade
- [ ] If you raise an exception from this layer, the caller will not handle it gracefully — return error dicts instead
- [ ] Cost: a routine that calls `analyze_with_vision()` per item in a loop is a budget bug. Batch.

## Eura context
- This is where Eura's "Personality" gets injected. The coaching system prompt (track N5) lives in `eura_persona.py` (controller layer) and is concatenated into chat completions. Don't add a parallel prompt here.
- Voice path latency is the user-felt metric. A bad prompt is cheaper to fix than a slow one — check timing before adding any preprocessing in this layer.

## Pitfalls
- The "13 semantic fields" contract is enforced by the database schema (`semantic_data` JSONB) and several downstream readers (`generation/`, `closet_analysis.py`). Adding fields is safe; removing/renaming is not.
- `model_router.py` is the in-process replacement for the originally-planned MCP server. Don't reintroduce a separate process for routing — it's just a config dict + function call.
- Hume EVI uses BYOLLM via the CLM endpoint — that endpoint calls back into `EuraController` which calls back into this client. Don't introduce circular imports.

## Routes worth knowing (check `model_router.py`, don't trust this list to stay current)
- `persona_response` and `coaching_read` -> **claude-sonnet-4-6**. `persona_client.py` is the
  client that carries them and is one of the largest files in `services/` — an order of
  magnitude bigger than any figure previously quoted in this doc.
- `need_generation` -> **gpt-5.6-terra**, moved off Sonnet in the Mart cost pass. Terra
  **rejects `temperature != 1`** — see the note at the call site before reusing that route.
- Intent classification, memory extraction and `onboarding_anchor` -> gpt-4o-mini.

`services/llm/phases.py` was **deleted** in the post-TestFlight cleanup. It had been
unimportable for an unknown length of time (`from .config import ...`, and `services/llm/config.py`
never existed) and was a truncated fork of `services/reasoner/phases.py`, which is the real one.
