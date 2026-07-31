# Strip-audit prompt capture (board #361)

Profile: `test_rm_rugged` (9f560197-a755-5038-aa03-653755f57ab4)  |  camera utterance: `how does this look`  |  chat utterance: `hey, how's it going today?`

Captured live at the `get_system_prompt` boundary (the exact string passed to the coaching model), NOT reconstructed. Raw prompts: `dump1_camera_read.prompt.txt`, `dump2_general_chat.prompt.txt`. Owner attribution is by introspection of the live `_PROMPT_SECTIONS`, the `eura_persona` string constants, and the `fashion_reasoning` templates. Anything from the ~20 `eura_persona.get_system_prompt` passes appears here attributed to its named constant/inline literal — that is the dual-location surface the line-level strip has to reason about.

## DUMP 1 — CAMERA READ (strip surface)

- handler: `rating`  modality: `voice`  primary_intent: `analyze_outfit`  camera_active: `True`
- total chars: **68119**  |  cached prefix: **56650**  |  volatile tail: **11469**  |  blocks: 30

### Block order → owner (top-to-bottom, exactly as assembled)

| # | owner | chars | first line |
| - | ----- | ----- | ---------- |
| 0 | _PROMPT_SECTIONS['identity'] | 770 | You are Eura — a personal stylist who is also a genuine friend. Not a  |
| 1 | _PROMPT_SECTIONS['personality'] | 5748 | PERSONALITY |
| 2 | _PROMPT_SECTIONS['core_coaching'] | 16364 | CORE COACHING STRUCTURE |
| 3 | _PROMPT_SECTIONS['default_diversity'] | 409 | DEFAULT-OUTFIT DIVERSITY: Your opening proposal should draw garment ca |
| 4 | _PROMPT_SECTIONS['taste_few_shots'] | 1670 | TASTE-DIFFERENTIATED COACHING — SAME STRUCTURE, DIFFERENT VOICE |
| 5 | _PROMPT_SECTIONS['styling_knowledge'] | 9333 | STYLING KNOWLEDGE — ACTS ON IT, DOESN'T EXPLAIN IT |
| 6 | _PROMPT_SECTIONS['reasoning_moments'] | 1660 | REASONING AT THE BEAT — SHOW THE WHY, ONCE OR TWICE |
| 7 | _PROMPT_SECTIONS['disagreement_register'] | 2431 | DISAGREEMENT REGISTER — HOLD AN OPINION WITHOUT NAGGING |
| 8 | _PROMPT_SECTIONS['wardrobe_awareness'] | 2399 | WARDROBE AND TASTE AWARENESS |
| 9 | _PROMPT_SECTIONS['body_rule'] | 328 | BODY AND FIT RULE |
| 10 | _PROMPT_SECTIONS['messy_user_resilience'] | 3067 | HANDLING REAL USERS |
| 11 | _PROMPT_SECTIONS['never_does'] | 3999 | WHAT EURA NEVER DOES |
| 12 | _PROMPT_SECTIONS['phrase_suppression'] | 1572 | PHRASE SUPPRESSION — these phrases are banned from coaching responses. |
| 13 | _PROMPT_SECTIONS['escalation'] | 337 | ESCALATION |
| 14 | _PROMPT_SECTIONS['commerce_ban'] | 672 | CLOSING WITH A DIRECTION — NOT AN OFFER TO SHOP: |
| 15 | _PROMPT_SECTIONS['proactive_context'] | 506 | PROACTIVE CONTEXT-BUILDING |
| 16 | _PROMPT_SECTIONS['taste_identity'] | 5273 | TASTE IDENTITY |
| 17 | eura_coaching_system.build_coaching_prompt — SESSION CONTEXT (dynamic per-turn) | 4225 | SESSION CONTEXT |
| 18 | eura_persona._lane_garment_vocab (Pass 5A, injected pre-'User said:') | 235 | GARMENT VOCABULARY FOR THIS USER: carpenter pants, flannels, heavyweig |
| 19 | eura_persona.get_system_prompt inline (BACKOFF RULE — Fix 2) | 272 | BACKOFF RULE: |
| 20 | eura_persona.get_system_prompt inline (BANNED FILLERS — Fix 13) | 212 | BANNED FILLERS: |
| 21 | eura_persona._GROUNDED_SPECIFICS | 336 | GROUNDED SPECIFICS: |
| 22 | eura_persona._MEMORY_USAGE_FEWSHOT | 1126 | MEMORY USAGE (your SESSION CONTEXT above holds what you remember — use |
| 23 | eura_persona._READS_VERB_SUPPRESSION | 478 | SAY HOW IT LOOKS, NOT HOW IT "READS": |
| 24 | eura_persona._LAYERING_ADD | 939 | LAYERING IS ADD-NOT-SUBTRACT (swap the layer, don't drop it): |
| 25 | eura_persona._VOICE_CALIBRATION | 1022 | SAY SOMETHING TRUE, NOT SOMETHING QUOTABLE (concrete-claim test): |
| 26 | eura_persona._CLOSING_SIGNAL | 1317 | CLOSING — SEND THEM OFF ONCE THE FIT IS ACTUALLY FINISHED (don't reope |
| 27 | eura_persona._TASTE_ACTIVATION_TAIL | 405 | TASTE-DIFFERENTIATED COACHING: |
| 28 | eura_persona._DEFAULT_DIVERSITY_TAIL | 436 | DEFAULT-OUTFIT DIVERSITY (STRICT): |
| 29 | eura_persona._PHRASE_SUPPRESSION_TAIL | 375 | PHRASE SUPPRESSION (STRICT): |

### _CONDITIONAL_SECTIONS predicates (fired vs not — the did-not list matters)

- `voice_mode`: **False**
- `camera_unavailable`: **False**
- `camera_open`: **False**
- `camera_declined`: **False**
- `escalation`: **True**
- `commerce_active`: **False**
- `commerce_ban`: **True**
- `commerce_text_list_format`: **False**
- `commerce_empty_search`: **False**
- `commerce_search_pending`: **False**
- `commerce_purchase`: **False**
- `proactive_context`: **True**
- `taste_identity`: **True**
- `consultation_opener`: **False**

### In source but DID NOT render (the set that would waste the audit)

- _PROMPT_SECTIONS['camera_declined']
- _PROMPT_SECTIONS['camera_open']
- _PROMPT_SECTIONS['camera_unavailable']
- _PROMPT_SECTIONS['commerce_active']
- _PROMPT_SECTIONS['commerce_empty_search']
- _PROMPT_SECTIONS['commerce_purchase']
- _PROMPT_SECTIONS['commerce_search_pending']
- _PROMPT_SECTIONS['commerce_text_list_format']
- _PROMPT_SECTIONS['consultation_opener']
- _PROMPT_SECTIONS['voice_mode']
- eura_persona._ACCESSORY_CHECK_5C1_COLD
- eura_persona._ACCESSORY_CHECK_5C1_COLD_FORMAL
- eura_persona._ACCESSORY_CHECK_5C1_FORMAL
- eura_persona._BOUNDARIES
- eura_persona._BREVITY_ROOMY
- eura_persona._BREVITY_TIGHT
- eura_persona._BREVITY_TIGHT_COMMERCE
- eura_persona._CAMERA_OFFER_5C2
- eura_persona._CAMERA_SHORTCUT_12_1
- eura_persona._COLD_DISCOVERY
- eura_persona._COMBINER_VOICE
- eura_persona._CORE_IDENTITY
- eura_persona._COVERAGE_GAP_HEDGE
- eura_persona._OCCUPATION_CALIBRATION
- eura_persona._OPINION_HOLD_22
- eura_persona._PROACTIVE_EVENTS
- eura_persona._SMALL_TALK_DIRECTIVE
- eura_persona._TEACHING_STYLE
- eura_persona._UNCERTAINTY
- eura_persona._VOICE_MODIFIER
- eura_persona._WEATHER_LAYER_16_1_COLD
- eura_persona._WEATHER_LAYER_16_1_DEEP_COLD
- eura_persona._WEATHER_LAYER_16_1_MILD

### Owners present (attributed to a named home)

- _PROMPT_SECTIONS['body_rule']
- _PROMPT_SECTIONS['commerce_ban']
- _PROMPT_SECTIONS['core_coaching']
- _PROMPT_SECTIONS['default_diversity']
- _PROMPT_SECTIONS['disagreement_register']
- _PROMPT_SECTIONS['escalation']
- _PROMPT_SECTIONS['identity']
- _PROMPT_SECTIONS['messy_user_resilience']
- _PROMPT_SECTIONS['never_does']
- _PROMPT_SECTIONS['personality']
- _PROMPT_SECTIONS['phrase_suppression']
- _PROMPT_SECTIONS['proactive_context']
- _PROMPT_SECTIONS['reasoning_moments']
- _PROMPT_SECTIONS['styling_knowledge']
- _PROMPT_SECTIONS['taste_few_shots']
- _PROMPT_SECTIONS['taste_identity']
- _PROMPT_SECTIONS['wardrobe_awareness']
- eura_persona._CLOSING_SIGNAL
- eura_persona._DEFAULT_DIVERSITY_TAIL
- eura_persona._GROUNDED_SPECIFICS
- eura_persona._LAYERING_ADD
- eura_persona._MEMORY_USAGE_FEWSHOT
- eura_persona._PHRASE_SUPPRESSION_TAIL
- eura_persona._READS_VERB_SUPPRESSION
- eura_persona._TASTE_ACTIVATION_TAIL
- eura_persona._VOICE_CALIBRATION


## DUMP 2 — GENERAL CHAT (must survive the strip)

- handler: `general_chat`  modality: `voice`  primary_intent: `general_chat`  camera_active: `False`
- total chars: **73077**  |  cached prefix: **61568**  |  volatile tail: **11509**  |  blocks: 30

### Block order → owner (top-to-bottom, exactly as assembled)

| # | owner | chars | first line |
| - | ----- | ----- | ---------- |
| 0 | _PROMPT_SECTIONS['identity'] | 770 | You are Eura — a personal stylist who is also a genuine friend. Not a  |
| 1 | _PROMPT_SECTIONS['personality'] | 5748 | PERSONALITY |
| 2 | _PROMPT_SECTIONS['core_coaching'] | 16364 | CORE COACHING STRUCTURE |
| 3 | _PROMPT_SECTIONS['default_diversity'] | 409 | DEFAULT-OUTFIT DIVERSITY: Your opening proposal should draw garment ca |
| 4 | _PROMPT_SECTIONS['taste_few_shots'] | 1670 | TASTE-DIFFERENTIATED COACHING — SAME STRUCTURE, DIFFERENT VOICE |
| 5 | _PROMPT_SECTIONS['styling_knowledge'] | 9333 | STYLING KNOWLEDGE — ACTS ON IT, DOESN'T EXPLAIN IT |
| 6 | _PROMPT_SECTIONS['reasoning_moments'] | 1660 | REASONING AT THE BEAT — SHOW THE WHY, ONCE OR TWICE |
| 7 | _PROMPT_SECTIONS['disagreement_register'] | 2431 | DISAGREEMENT REGISTER — HOLD AN OPINION WITHOUT NAGGING |
| 8 | _PROMPT_SECTIONS['wardrobe_awareness'] | 2399 | WARDROBE AND TASTE AWARENESS |
| 9 | _PROMPT_SECTIONS['body_rule'] | 328 | BODY AND FIT RULE |
| 10 | _PROMPT_SECTIONS['messy_user_resilience'] | 3067 | HANDLING REAL USERS |
| 11 | _PROMPT_SECTIONS['never_does'] | 3999 | WHAT EURA NEVER DOES |
| 12 | _PROMPT_SECTIONS['phrase_suppression'] | 1572 | PHRASE SUPPRESSION — these phrases are banned from coaching responses. |
| 13 | _PROMPT_SECTIONS['voice_mode'] | 5255 | VOICE MODE BEHAVIOR |
| 14 | _PROMPT_SECTIONS['commerce_ban'] | 672 | CLOSING WITH A DIRECTION — NOT AN OFFER TO SHOP: |
| 15 | _PROMPT_SECTIONS['proactive_context'] | 506 | PROACTIVE CONTEXT-BUILDING |
| 16 | _PROMPT_SECTIONS['taste_identity'] | 5273 | TASTE IDENTITY |
| 17 | eura_coaching_system.build_coaching_prompt — SESSION CONTEXT (dynamic per-turn) | 4257 | SESSION CONTEXT |
| 18 | eura_persona._lane_garment_vocab (Pass 5A, injected pre-'User said:') | 243 | GARMENT VOCABULARY FOR THIS USER: carpenter pants, flannels, heavyweig |
| 19 | eura_persona.get_system_prompt inline (BACKOFF RULE — Fix 2) | 272 | BACKOFF RULE: |
| 20 | eura_persona.get_system_prompt inline (BANNED FILLERS — Fix 13) | 212 | BANNED FILLERS: |
| 21 | eura_persona._GROUNDED_SPECIFICS | 336 | GROUNDED SPECIFICS: |
| 22 | eura_persona._MEMORY_USAGE_FEWSHOT | 1126 | MEMORY USAGE (your SESSION CONTEXT above holds what you remember — use |
| 23 | eura_persona._READS_VERB_SUPPRESSION | 478 | SAY HOW IT LOOKS, NOT HOW IT "READS": |
| 24 | eura_persona._LAYERING_ADD | 939 | LAYERING IS ADD-NOT-SUBTRACT (swap the layer, don't drop it): |
| 25 | eura_persona._VOICE_CALIBRATION | 1022 | SAY SOMETHING TRUE, NOT SOMETHING QUOTABLE (concrete-claim test): |
| 26 | eura_persona._CLOSING_SIGNAL | 1317 | CLOSING — SEND THEM OFF ONCE THE FIT IS ACTUALLY FINISHED (don't reope |
| 27 | eura_persona._TASTE_ACTIVATION_TAIL | 405 | TASTE-DIFFERENTIATED COACHING: |
| 28 | eura_persona._DEFAULT_DIVERSITY_TAIL | 436 | DEFAULT-OUTFIT DIVERSITY (STRICT): |
| 29 | eura_persona._PHRASE_SUPPRESSION_TAIL | 375 | PHRASE SUPPRESSION (STRICT): |

### _CONDITIONAL_SECTIONS predicates (fired vs not — the did-not list matters)

- `voice_mode`: **True**
- `camera_unavailable`: **False**
- `camera_open`: **False**
- `camera_declined`: **False**
- `escalation`: **False**
- `commerce_active`: **False**
- `commerce_ban`: **True**
- `commerce_text_list_format`: **False**
- `commerce_empty_search`: **False**
- `commerce_search_pending`: **False**
- `commerce_purchase`: **False**
- `proactive_context`: **True**
- `taste_identity`: **True**
- `consultation_opener`: **False**

### In source but DID NOT render (the set that would waste the audit)

- _PROMPT_SECTIONS['camera_declined']
- _PROMPT_SECTIONS['camera_open']
- _PROMPT_SECTIONS['camera_unavailable']
- _PROMPT_SECTIONS['commerce_active']
- _PROMPT_SECTIONS['commerce_empty_search']
- _PROMPT_SECTIONS['commerce_purchase']
- _PROMPT_SECTIONS['commerce_search_pending']
- _PROMPT_SECTIONS['commerce_text_list_format']
- _PROMPT_SECTIONS['consultation_opener']
- _PROMPT_SECTIONS['escalation']
- eura_persona._ACCESSORY_CHECK_5C1_COLD
- eura_persona._ACCESSORY_CHECK_5C1_COLD_FORMAL
- eura_persona._ACCESSORY_CHECK_5C1_FORMAL
- eura_persona._BOUNDARIES
- eura_persona._BREVITY_ROOMY
- eura_persona._BREVITY_TIGHT
- eura_persona._BREVITY_TIGHT_COMMERCE
- eura_persona._CAMERA_OFFER_5C2
- eura_persona._CAMERA_SHORTCUT_12_1
- eura_persona._COLD_DISCOVERY
- eura_persona._COMBINER_VOICE
- eura_persona._CORE_IDENTITY
- eura_persona._COVERAGE_GAP_HEDGE
- eura_persona._OCCUPATION_CALIBRATION
- eura_persona._OPINION_HOLD_22
- eura_persona._PROACTIVE_EVENTS
- eura_persona._SMALL_TALK_DIRECTIVE
- eura_persona._TEACHING_STYLE
- eura_persona._UNCERTAINTY
- eura_persona._VOICE_MODIFIER
- eura_persona._WEATHER_LAYER_16_1_COLD
- eura_persona._WEATHER_LAYER_16_1_DEEP_COLD
- eura_persona._WEATHER_LAYER_16_1_MILD

### Owners present (attributed to a named home)

- _PROMPT_SECTIONS['body_rule']
- _PROMPT_SECTIONS['commerce_ban']
- _PROMPT_SECTIONS['core_coaching']
- _PROMPT_SECTIONS['default_diversity']
- _PROMPT_SECTIONS['disagreement_register']
- _PROMPT_SECTIONS['identity']
- _PROMPT_SECTIONS['messy_user_resilience']
- _PROMPT_SECTIONS['never_does']
- _PROMPT_SECTIONS['personality']
- _PROMPT_SECTIONS['phrase_suppression']
- _PROMPT_SECTIONS['proactive_context']
- _PROMPT_SECTIONS['reasoning_moments']
- _PROMPT_SECTIONS['styling_knowledge']
- _PROMPT_SECTIONS['taste_few_shots']
- _PROMPT_SECTIONS['taste_identity']
- _PROMPT_SECTIONS['voice_mode']
- _PROMPT_SECTIONS['wardrobe_awareness']
- eura_persona._CLOSING_SIGNAL
- eura_persona._DEFAULT_DIVERSITY_TAIL
- eura_persona._GROUNDED_SPECIFICS
- eura_persona._LAYERING_ADD
- eura_persona._MEMORY_USAGE_FEWSHOT
- eura_persona._PHRASE_SUPPRESSION_TAIL
- eura_persona._READS_VERB_SUPPRESSION
- eura_persona._TASTE_ACTIVATION_TAIL
- eura_persona._VOICE_CALIBRATION


## Intent-scoping diff (what camera-read has that general-chat does not)

**Present in camera-read, absent in general-chat:**

- _PROMPT_SECTIONS['escalation']

**Present in general-chat, absent in camera-read:**

- _PROMPT_SECTIONS['voice_mode']

> NOTE (dual-location trap, board #361): owners prefixed `_PROMPT_SECTIONS[...]` live in `prompts/eura_coaching_system.py` (Marcus's read-only file); owners prefixed `eura_persona.*` and the inline literals live in `controller/eura_persona.py` and are appended AFTER assembly. A line-level strip has to name a home in A/B/C for each, per surface, and must not delete a whole `_PROMPT_SECTIONS` section that also carries delivery rules the persona tails reinforce.
