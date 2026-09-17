"""Pin the coaching model route, and pin that the DEFAULT is what production runs.

History: Gemini 2.5 Flash → Haiku 4.5 (2026-05-08) → Sonnet 4.6 (Pass 7, 2026-06-19) →
gpt-5.6-terra (2026-09-17).

The reason this file exists in its current shape is the 2026-09-17 flip. Terra shipped on
`MODEL_ROUTE_PERSONA_RESPONSE` on Railway while `MODEL_ROUTES` still read Sonnet, so the default
and the truth were different things for a day: every production turn ran terra, and a service
recreate, a fresh environment, or a local backend would silently have run Sonnet instead. No log
line names the model, so that divergence only surfaces as behaviour drift. The table now says
what we ship.

No network — get_route is a pure table lookup (+ env overrides).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.llm.model_router import get_route


def test_the_default_coaching_route_is_terra():
    """The coaching model with NO environment set. This is the assertion that would have caught
    the day the table and production disagreed."""
    route = get_route("persona_response")
    assert route["provider"] == "openai", f"persona_response provider regressed: {route}"
    assert route["model"] == "gpt-5.6-terra", f"persona_response model regressed to {route['model']}"


def test_sonnet_is_still_reachable_as_the_rollback(monkeypatch):
    """The rollback has to be a Railway variable change with no deploy, or it is not a rollback.

    Pinned because the override is the ONLY way back to Sonnet now that it is not the default —
    if `_apply_env_overrides` ever stopped parsing `provider:model`, we would discover it while
    trying to roll back, which is the worst possible moment.
    """
    monkeypatch.setenv("MODEL_ROUTE_PERSONA_RESPONSE", "anthropic:claude-sonnet-4-6")
    route = get_route("persona_response")
    assert route == {"provider": "anthropic", "model": "claude-sonnet-4-6"}


def test_coaching_read_did_not_move_with_it():
    """`coaching_read` is unrouted today — its only consumers are in the routing-severed
    generation_handlers, and the reasoner passes an explicit model=. There is no evidence for or
    against terra on it, and an unrouted route is exactly where an unevidenced swap sits
    undetected until something routes to it again."""
    route = get_route("coaching_read")
    assert route["provider"] == "anthropic"
    assert route["model"] == "claude-sonnet-4-6"


def test_intent_classification_not_swept_into_switch():
    route = get_route("intent_classification")
    assert route["provider"] == "openai"
    assert route["model"] == "gpt-4o-mini"
