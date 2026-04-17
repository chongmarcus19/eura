"""
Maps classified intents to FSM coaching states.

Intents not in INTENT_STATE_MAP execute within the current state
(no FSM transition). This covers utility intents like add_to_closet,
show_closet, general_chat, etc.
"""

from .fsm_session import EuraState

INTENT_STATE_MAP = {
    # Existing intents -> coaching states
    "analyze_outfit": EuraState.COACHING_CLOTHING,
    "rate_outfit": EuraState.COACHING_CLOTHING,
    "suggest_improvements": EuraState.COACHING_CLOTHING,
    "find_complementary": EuraState.COACHING_CLOTHING,
    "check_compatibility": EuraState.COACHING_CLOTHING,
    "fashion_question": EuraState.COACHING_CLOTHING,
    "generate_outfit": EuraState.BUILDING_OUTFIT,
    "refine_outfit": EuraState.BUILDING_OUTFIT,
    # New intents (added to classifier in Phase 1D)
    # coaching_read intentionally omitted — analyze_outfit already covers those patterns
    "accessory_question": EuraState.COACHING_ACCESSORIES,
    "scent_question": EuraState.COACHING_ACCESSORIES,
    "grooming_question": EuraState.COACHING_GROOMING,
    # Future intents (mapped for forward-compat, not yet in classifier)
    "trip_planning": EuraState.BUILDING_OUTFIT,
    "inspo_request": EuraState.SWIPING,
    "research_request": EuraState.RESEARCHING,
    "weather_check": EuraState.RESEARCHING,
    "celebrity_style": EuraState.RESEARCHING,
    "sleep_request": EuraState.SLEEP,
    "session_end": EuraState.ENDED,
    # Unmapped intents (no state change, execute within current state):
    # general_chat, small_talk, add_to_closet, remove_from_closet,
    # get_item_info, show_closet, wardrobe_analytics, schedule_outfit,
    # check_schedule, select_previous, reject_item
}

# Intents that never need gpt-4o — mini handles them directly.
# Used by intent_classifier to set `requires_4o` flag (Phase 4).
#
# Flag semantics (two orthogonal flags coexist on every classified intent):
#   - `requires_4o`:       True when the intent is NOT in MINI_ONLY_INTENTS
#                          (i.e. coaching complexity warrants gpt-4o over mini).
#                          Consumed by the transport layer (Hume CLM) to decide
#                          whether to wait for CV context before calling backend.
#   - `requires_research`: True when the intent IS in RESEARCH_INTENTS (see
#                          intent_classifier.py — weather_check, celebrity_style).
#                          Signals that handler execution will call external
#                          APIs (Tomorrow.io, Gemini+Search grounding).
#
# A single intent can be both, neither, or one. They are independent signals.
MINI_ONLY_INTENTS = {
    "general_chat",
    "acknowledgment",
    "session_end",
    "sleep_request",
    "simple_clarification",
    "small_talk",
}
