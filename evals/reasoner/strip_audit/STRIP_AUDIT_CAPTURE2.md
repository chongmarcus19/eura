# Strip-audit follow-up captures (board #363)

Profile `test_rm_rugged` (9f560197-a755-5038-aa03-653755f57ab4). Captured live at PersonaClient.analyze_with_text_async and get_system_prompt; no coaching source edited.

## CAPTURE 1 — rating-path USER MESSAGE (outside _PROMPT_SECTIONS, strongest position)

- call site: `rating_handlers.py:642 in _narrate_rating_coaching`  |  client task: `persona_response`  |  max_tokens=140 temp=0.7
- raw user message: `capture1_rating_user_message.txt` (1284 chars)

SELECTION vs DELIVERY inside this one message (line-level, per #357/#363):
    User said: "rate my outfit"
    Occasion context: a wedding tonight
    Rating data to translate into Eura's voice:
    - The score to deliver: 5.0/10.
    - Verdict: The oversized gray outer layer and loose-fitting trousers create an interesting silhouette, but it's too casual for a wedding setting.  <= SELECTION (migrates to C)
    - What's working: The oversized outer layer adds a trendy edge.  <= SELECTION (migrates to C)
    - The single most important fix: Consider swapping the loose trousers for a more tailored pair to elevate the look for the wedding.  <= SELECTION (migrates to C)
    1-2 short sentences, under 30 words total. Lead with the score ('Solid 8.' / 'I'd give it a 7.'), one reason, one short reaction question. The user AL  <= DELIVERY (tuned, stays; rewritten to voice the handed fix at same budget)
    STRICT RULES:
    - Never output raw schema labels like 'formality_alignment' or 'silhouette_balance'.
    - Never say 'what's working here' or 'the weak spot' — those are template leakage.  <= SELECTION (migrates to C)
    - Operate within the outfit's intent. If it's casual, don't recommend making it more formal unless the occasion explicitly requires it.
    - Respond as Eura, plain text, no preamble, no quotes.

## SIBLING SCAN — per-turn user-message injections on coaching paths

**Exercised this run (real call sites, from the stack):**

- chat_handlers.py:826 in _handle_fashion_question  (task=persona_response)
- rating_handlers.py:530 in _ask_rating_occasion_gate  (task=persona_response)
- rating_handlers.py:642 in _narrate_rating_coaching  (task=persona_response)

**All analyze_with_text_async sites in the coaching handlers (static, source-parsed) — each is a per-turn user message that outranks the system sections when it fires:**

- chat_handlers.py:1077 — _handle_celebrity_style
- chat_handlers.py:1151 — _handle_weather_check
- chat_handlers.py:1341 — _handle_venue_dress_code
- chat_handlers.py:1727 — _narrate_shop_products
- chat_handlers.py:605 — _handle_general_chat
- chat_handlers.py:680 — _handle_general_chat
- chat_handlers.py:724 — _handle_small_talk
- chat_handlers.py:826 — _handle_fashion_question
- generation_handlers.py:476 — _coach_generate_without_closet
- generation_handlers.py:573 — _narrate_outfit_coaching_voice
- rating_handlers.py:530 — _ask_rating_occasion_gate
- rating_handlers.py:642 — _narrate_rating_coaching
- rating_handlers.py:706 — _coach_rating_blind
- response_combiner.py:180 — _openai_combine
- selection_handlers.py:94 — _narrate_selection_coaching

## CAPTURE 2 — gated tails (cold + work occasion + pushback)

### T1 — cold opening (first substantive turn)

- handler: `fashion_question`  intent: `fashion_question`  chars: 79319  (raw: `capture2_t1.prompt.txt`)
- target tails this turn: _WEATHER_LAYER_16_1_DEEP_COLD=FIRED, _WEATHER_LAYER_16_1_COLD=FIRED, _WEATHER_LAYER_16_1_MILD=no, _LAYERING_ADD=FIRED, _OCCUPATION_CALIBRATION=FIRED, _COLD_DISCOVERY=no, _OPINION_HOLD_22=no, _COVERAGE_GAP_HEDGE=no
- weather predicate inputs: weather='35°F and windy' occasion='a day on the job site' prior_substantive_turn=False wardrobe_n=7

### T2 — pushback turn

- handler: `fashion_question`  intent: `suggest_improvements`  chars: 79340  (raw: `capture2_t2.prompt.txt`)
- target tails this turn: _WEATHER_LAYER_16_1_DEEP_COLD=no, _WEATHER_LAYER_16_1_COLD=no, _WEATHER_LAYER_16_1_MILD=no, _LAYERING_ADD=FIRED, _OCCUPATION_CALIBRATION=FIRED, _COLD_DISCOVERY=no, _OPINION_HOLD_22=no, _COVERAGE_GAP_HEDGE=no
- weather predicate inputs: weather='35°F and windy' occasion='a day on the job site' prior_substantive_turn=True wardrobe_n=7

### Target tails fired across BOTH turns (merged)

- eura_persona._WEATHER_LAYER_16_1_DEEP_COLD: **FIRED**
- eura_persona._WEATHER_LAYER_16_1_COLD: **FIRED**
- eura_persona._WEATHER_LAYER_16_1_MILD: **did not fire this run**
- eura_persona._LAYERING_ADD: **FIRED**
- eura_persona._OCCUPATION_CALIBRATION: **FIRED**
- eura_persona._COLD_DISCOVERY: **did not fire this run**
- eura_persona._OPINION_HOLD_22: **did not fire this run**
- eura_persona._COVERAGE_GAP_HEDGE: **did not fire this run**

