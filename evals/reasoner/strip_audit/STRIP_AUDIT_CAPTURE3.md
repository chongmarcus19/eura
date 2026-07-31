# Strip-audit final captures (board #365)

Live profile `test_rm_rugged` (9f560197-a755-5038-aa03-653755f57ab4); sparse profile `test_r4_marcus` (d1324d16-cde6-5b0d-a376-316552463ec2). Captured live; no coaching source edited.

## ITEM 2 — reachability on a live path TODAY (verified, not inferred from presence)

### selection_handlers._narrate_selection_coaching

- reachable today: **YES**
- gate: none extra — wired directly in _execute_handler's intent map (mira_controller.py:2119-2138)
- intents: suggest_improvements -> _handle_improvement_suggestions; find_complementary -> _handle_complementary_search; check_compatibility -> _handle_check_compatibility

### generation_handlers._narrate_outfit_coaching_voice

- reachable today: **NO (DORMANT)**
- gate: no generation intent in _execute_handler's map (2119-2138); its only entry _handle_outfit_generation is unrouted — the clarification bridge into generation is SEVERED (mira_controller.py:1075-1087) and _handle_refine_outfit requires a prior generated outfit that can never be produced
- intents: (none — no live intent routes here)

### generation_handlers._coach_generate_without_closet

- reachable today: **NO (DORMANT)**
- gate: called only from _handle_outfit_generation:198, which nothing routes to (same severance as above); the cold-start-without-closet branch is dead with generation
- intents: (none — no live intent routes here)

Corroboration: in #364 Capture 2, the utterance 'build me an outfit for a day on the job site' routed to intent=fashion_question, NOT generation — confirming no live path reaches the generation narrators.

> Net: TWO of the three (both generation narrators) are DORMANT — 'present and unreachable'. Named in the audit as inheritors-in-waiting; nothing is stripped from them, but they are a landmine for whoever re-enables generation (they re-introduce local fix-selection after the reasoner owns it). _narrate_selection_coaching is LIVE — a strip target on equal footing with the rating narrator.

## ITEM 1 — the three selection narrators' raw user messages (unannotated files)

- **selection_handlers._narrate_selection_coaching — LIVE** — `capture_selection_user_message.txt` (307 chars), captured at `selection_handlers.py:94 in _narrate_selection_coaching`
- **generation_handlers._coach_generate_without_closet — DORMANT (invoked in-process)** — `capture_generation_without_closet_user_message.txt` (645 chars), captured at `generation_handlers.py:476 in _coach_generate_without_closet`
- **generation_handlers._narrate_outfit_coaching_voice — DORMANT (invoked in-process)** — `capture_generation_narrate_voice_user_message.txt` (877 chars), captured at `generation_handlers.py:573 in _narrate_outfit_coaching_voice`

## ITEM 3 — the two remaining tails

- **_COLD_DISCOVERY**: **FIRED** on sparse profile (wardrobe_n=0, handler=fashion_question) — raw: `capture3_cold_discovery.prompt.txt`
- **_OPINION_HOLD_22**: **FIRED** on the pushback turn (handler=general_chat, intent=general_chat) — raw: `capture3_opinion_hold.prompt.txt`. Rendered by SEEDING the gate's real condition — a prior Eura turn that made a suggestion (via add_to_history) + a pushback. The natural improvements turn produced 'looks great, no suggestions' so the gate correctly stayed closed with nothing to hold; seeding reproduces a genuine declined-suggestion. The generation-build premise is moot (Item 2: generation dormant).
  - gate inputs: prior_had_suggestion_language=True, pushback_matched=True. Both must be true to fire (Pass 22 is documented as under-firing ~30% — the miss is a real fire-rate observation, not a harness fault).
  - Eura's prior turn (excerpt): "I'd go with the charcoal overshirt over a tee, and swap the sneakers for brown boots — that'll land the smart-casual better."
