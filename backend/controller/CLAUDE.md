# Backend Controller — Eura's Orchestration Layer
<!-- Last verified: 2026-09-08 -->

The controller is Eura's "brain": a thin async router that classifies user intent, delegates to handler mixins, and formats responses for voice/text. This is what every coaching turn flows through — both the API `/conversation/*` routes and the Hume CLM endpoint call `EuraController.process_user_request()`.

## Layout
```
controller/
├── eura_controller.py     (1900)  — 🔴 Orchestrator. Composition of handler mixins.
├── intent_classifier.py   (878)   — 🔴 Regex fast-path + gpt-4o-mini intent extraction
├── session_state.py       (~750)  — 🟡 SessionState dataclass + ConversationFlow enum
├── eura_persona.py        (1295)  — 🟡 Eura persona, style guidance, voice tone
├── response_formatter.py  (~700)  — 🟢 Data → natural language (voice-aware verbosity tiers)
├── response_combiner.py   (~200)  — 🟢 Merges multi-intent responses
├── clarification.py       (~450)  — 🟡 Multi-turn clarification handling (mostly dormant Phase 0)
├── taste_context.py       (871)   — 🟡 Loads Style DNA / taste ledger into prompt context
├── image_processing.py    (1284)  — 🔴 Camera frame analysis pipeline (CV + LLM)
├── constants.py            (85)  — 🟢 Shared enums/constants
└── handlers/              (8 files)
    ├── chat_handlers.py       (1660) — 🔴 Chat, fashion Q&A, weather, celebrity, venue, unclear (with fashion-aware redirect)
    ├── rating_handlers.py      (~630) — 🔴 Rate / analyze user's outfit (camera-on)
    ├── selection_handlers.py   (~846) — 🔴 find_complementary, check_compatibility, suggest_improvements (LIVE). select_previous and reject_item are file-resident but routing-severed.
    ├── closet_handlers.py      (~400) — ⚫ ROUTING-SEVERED Phase 0. Do not extend.
    ├── generation_handlers.py (~1127) — ⚫ ROUTING-SEVERED Phase 0. Do not extend.
    ├── outfit_creation_handlers.py — LIVE focused create-outfit coaching path.
    └── scheduling_handlers.py  (~268) — ⚫ ROUTING-SEVERED Phase 0. Do not extend.
```

## How a Request Flows
```
User input (text/voice) → process_user_request()
  → classify_intents()   [fast-path regex; falls back to gpt-4o-mini]
  → for each intent: _execute_handler(intent, params, ...)
       (handler mixins call methods/* and services/*)
  → format_*_response()  (verbosity tier picked by modality + generation_count)
  → combine_responses()  (single coherent reply)
  → state.add_to_history(); return text or {"response", "data"}
```

## Critical Conventions
- **Intent name strings** (`"rate_outfit"`, `"analyze_outfit"`, `"weather_check"`, etc.) are hardcoded in three places — `intent_classifier.py` prompt + regex, handler routing in `eura_controller.py`, and `INTENT_STATE_MAP` in `intent_to_state.py`. Renaming requires touching all three. **Live taxonomy after Phase 0** includes `create_outfit` alongside `analyze_outfit`, `rate_outfit`, `suggest_improvements`, `find_complementary`, `check_compatibility`, `shop_for_item`, `general_chat`, `small_talk`, `fashion_question`, `accessory_question`, `scent_question`, `grooming_question`, `weather_check`, `celebrity_style`, and `venue_dress_code`. The old `generate_outfit` and `refine_outfit` intents remain unrouted.
- **`create_outfit` is first-class.** It uses `outfit_creation_handlers.py` and the current coaching/card stack; the old `generation_handlers.py` pipeline remains routing-severed.
- **`process_user_request` signature is a public contract.** Adding optional kwargs (`fsm_state`, `camera_active`, etc.) is safe. Changing existing params breaks `api/routes/hume.py` (the CLM endpoint) and `api/routes/conversation.py`.
- **ConversationFlow enum** (`IDLE`, `RATING`, `GENERATION`, `ADDITION`, `SEARCH`). After Phase 0, only `RATING` (set by `rate_outfit`) and `SEARCH` (set by `find_complementary`) have live writers. `GENERATION` and `ADDITION` are retained for test compatibility but no kept handler sets them.
- **Handler return shape**: `{"response": str, "data": dict}`. Don't return raw method output; always go through `response_formatter`.
- **Unclear handler is fashion-aware.** If an outfit-creation phrase misses classification, it falls through to the focused create-outfit handler (or fashion coaching when its rollback flag is off). Closet and scheduling phrases still redirect intentionally.

## Eura Personality (`eura_persona.py`)
"A friend who went to fashion school." Honest with warmth, comments on the **garment never the body**, backs down after a decision is made, genuine hype for great outfits. Coaching structure: partial read → ask one clarifying question → sandwich (working / one issue / specific fix). Adapts register to user's style (streetwear vs quiet luxury vs classic).

## Pre-Change Checklist
- [ ] Adding an intent: update classifier prompt + handler routing + add formatter
- [ ] Touching `eura_controller.py`: SEPARATE COMMIT, no incidental changes
- [ ] Modifying intent classifier prompt: test with multi-intent inputs ("rate this and add to closet")
- [ ] Don't clear session state aggressively — users expect context to persist for the 15-min window

## Pitfalls
- `image_processing.py` is the trickiest file in this directory (though not the largest — `eura_controller.py` and `eura_persona.py` are both bigger) — handheld vs worn vs laid-flat segmentation routing is encoded here, including the GPT-4V → FASHN bridge fix.
- Session state is in-memory (per-process). Multi-instance deploys would lose context — Railway is single-instance for now.
- `intent_classifier.py` regex fast-path skips ~30% of LLM calls — beware that adding intents only to the prompt without regex coverage doubles latency on common phrases.
- The `requires_4o` flag is already live (`intent_classifier.py`), not a future N2 item — it routes simple intents to gpt-4o-mini; when uncertain, default to `True` — false positives waste cents, false negatives waste user trust.

## This layout is incomplete — `controller/` is 41 modules, not 11
Numbers previously quoted in this file were 2-5x low; check with `wc -l`. Load-bearing modules
that had no entry here at all:

- `fsm_session.py` + `intent_to_state.py` — the `EuraState` FSM. **This is a whole stage that
  "How a Request Flows" above does not show.**
- `response_rewriter.py` — post-processes every coaching response. The largest file in the repo.
- `coaching_keywords.py` — shared keyword surface on the coaching path.
- Transports: `camera_transport.py` (sets `camera_active` when a frame lands),
  `shop_transport.py`, `ack_transport.py`.
- Per-turn state: `item_state.py`, `look_state.py`, `occasion_state.py`, `constraint_ledger.py`,
  `contradiction.py`, `buy_verdict.py`, `sensory_truth.py`, `mechanism.py`.
