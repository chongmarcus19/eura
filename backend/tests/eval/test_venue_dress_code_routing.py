"""A7 — venue_dress_code routing eval (live classifier).

Generic occasions/activities must NOT route to venue_dress_code (no named venue);
a named place must. Asserts the contract directly ("not venue_dress_code") rather
than a specific positive intent, so it's robust to unrelated routing nuances.

Lives in tests/eval/ (ignored by default pytest collection — see tests/conftest.py)
because it makes real gpt-4o-mini calls. Run explicitly:
    cd backend && pytest tests/eval/test_venue_dress_code_routing.py -v
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

from controller.intent_classifier import classify_intents

# The first 4 are the in-prompt examples; cookout / game night / study group are
# HELD OUT — not in the prompt — to prove generalization, not memorization.
_GENERIC_OCCASIONS = [
    "what should I wear for dinner?",
    "going to a house party Saturday, what's the vibe?",
    "brunch outfit ideas?",
    "what's the dress code for a gallery opening?",
    "cookout this weekend what should I wear?",
    "what do I wear to game night?",
    "outfit for a study group?",
]

_NAMED_VENUES = [
    "what should I wear to Carbone?",
    "dress code at Zuma Miami?",
]


@pytest.mark.parametrize("text", _GENERIC_OCCASIONS)
async def test_generic_occasion_not_venue_dress_code(text):
    intents = await classify_intents(text)
    names = [i.get("intent") for i in intents]
    assert "venue_dress_code" not in names, f"{text!r} misrouted to venue_dress_code (got {names})"


@pytest.mark.parametrize("text", _NAMED_VENUES)
async def test_named_venue_routes_to_venue_dress_code(text):
    intents = await classify_intents(text)
    names = [i.get("intent") for i in intents]
    assert "venue_dress_code" in names, f"{text!r} should route to venue_dress_code (got {names})"
