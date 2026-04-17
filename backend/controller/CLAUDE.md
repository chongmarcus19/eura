# Backend Controller — Eura's Orchestration Layer
<!-- Last verified: 2026-04-15 -->

The controller is Eura's "brain": a thin async router that classifies user intent, delegates to handler mixins, and formats responses for voice/text. This is what every coaching turn flows through — both the API `/conversation/*` routes and the Hume CLM endpoint call `MiraController.process_user_request()`.

## Layout
```
controller/
├── mira_controller.py     (392)  — 🔴 Thin orchestrator. Composition of handler mixins.
├── intent_classifier.py   (~750) — 🔴 Regex fast-path + gpt-4o-mini intent extraction
├── session_state.py       (~750) — 🟡 SessionState dataclass + ConversationFlow enum
├── eura_persona.py        (~400) — 🟡 Eura persona, style guidance, voice tone
├── response_formatter.py  (~700) — 🟢 Data → natural language (voice-aware verbosity tiers)
├── response_combiner.py   (~200) — 🟢 Merges multi-intent responses
├── clarification.py       (~450) — 🟡 Multi-turn clarification handling
├── taste_context.py       (~700) — 🟡 Loads Style DNA / taste ledger into prompt context
├── image_processing.py   (~1500) — 🔴 Camera frame analysis pipeline (CV + LLM)
├── constants.py            (~50) — 🟢 Shared enums/constants
└── handlers/              (7 files, ~2,638 lines)  — 🔴 Where handler logic actually lives
    ├── chat_handlers.py        (291) — General chat, greetings, follow-ups
    ├── closet_handlers.py      (400) — Add/remove/inspect closet items
    ├── generation_handlers.py  (804) — Outfit generation flows
    ├── rating_handlers.py      (127) — Rate user's outfit
    ├── scheduling_handlers.py  (268) — Calendar/outfit scheduling
    └── selection_handlers.py   (702) — Item picking inside multi-turn flows
```

## How a Request Flows
```
User input (text/voice) → process_user_request()
  → classify_intents()   [fast-path regex; falls back to gpt-4o-mini]
  → for each intent: _execute_handler(intent, params, ...)
       (handler mixins call methods/* and services/*)
  → format_*_response()  (verbosity tier picked by modality + generation_count)
  → combine_responses()  (single coherent reply)
  → state.add_to_history(); return text or {"response", "data", "images"}
```

## Critical Conventions
- **Intent name strings** (`"generate_outfit"`, `"rate_outfit"`, `"add_to_closet"`, etc.) are hardcoded in three places — `intent_classifier.py` prompt, handler routing in `mira_controller.py`, and `INTENT_STATE_MAP` in `intent_to_state.py` (when N1 lands). Renaming requires touching all three.
- **`process_user_request` signature is a public contract.** Adding optional kwargs (`fsm_state`, `camera_active`, etc.) is safe. Changing existing params breaks `hume/clm_server.py` and `api/routes/conversation.py`.
- **ConversationFlow enum** (`IDLE`, `RATING`, `GENERATION`, `ADDITION`, `SEARCH`) drives flow-aware intent classification. The N1 plan extends this to a 13-state FSM in `fsm_session.py` — read `EURA_CLAUDE_CODE_PLAN.md` before adding new states.
- **Handler return shape**: `{"response": str, "data": dict, "images": List[bytes]?}`. Don't return raw method output; always go through `response_formatter`.
- **Voice verbosity tiers** in `format_outfit_generation_response()`: full (1st outfit), abbreviated (2-3), minimal (4+). Voice changes must respect session position.

## Eura Personality (`eura_persona.py`)
"A friend who went to fashion school." Honest with warmth, comments on the **garment never the body**, backs down after a decision is made, genuine hype for great outfits. Coaching structure: partial read → ask one clarifying question → sandwich (working / one issue / specific fix). Adapts register to user's style (streetwear vs quiet luxury vs classic).

## Pre-Change Checklist
- [ ] Adding an intent: update classifier prompt + handler routing + add formatter
- [ ] Touching `mira_controller.py`: SEPARATE COMMIT, no incidental changes
- [ ] Modifying intent classifier prompt: test with multi-intent inputs ("rate this and add to closet")
- [ ] Don't clear session state aggressively — users expect context to persist for the 15-min window

## Pitfalls
- `image_processing.py` is the largest file in this directory and the trickiest — handheld vs worn vs laid-flat segmentation routing is encoded here, including the GPT-4V → FASHN bridge fix.
- Session state is in-memory (per-process). Multi-instance deploys would lose context — Railway is single-instance for now.
- `intent_classifier.py` regex fast-path skips ~30% of LLM calls — beware that adding intents only to the prompt without regex coverage doubles latency on common phrases.
- The `requires_4o` flag (when N2 lands) routes simple intents to gpt-4o-mini; when uncertain, default to `True` — false positives waste cents, false negatives waste user trust.
