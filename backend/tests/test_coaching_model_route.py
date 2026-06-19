"""Pin the coaching model route after the Pass 7 switch (Haiku → Sonnet 4.6).

Catches an accidental revert of MODEL_ROUTES['persona_response'] / ['coaching_read'],
and guards that the switch didn't sweep the intent classifier (must stay gpt-4o-mini).
No network — get_route is a pure table lookup (+ env overrides).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.llm.model_router import get_route


def test_coaching_routes_are_sonnet():
    for task in ("persona_response", "coaching_read"):
        route = get_route(task)
        assert route["provider"] == "anthropic", f"{task} provider regressed: {route}"
        assert route["model"] == "claude-sonnet-4-6", f"{task} model regressed to {route['model']}"


def test_intent_classification_not_swept_into_switch():
    route = get_route("intent_classification")
    assert route["provider"] == "openai"
    assert route["model"] == "gpt-4o-mini"
