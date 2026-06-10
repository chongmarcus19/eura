"""Venue research trust gate (#201) — deterministic unit tests.

The gate in `_handle_venue_dress_code` discards a research result that isn't
grounded (`_grounded` falsey / absent) and falls back to an empty research block
so the coaching model hedges unknown venues. These tests prove the gate fires on
the exact dangerous pairing — *fabricated content + not grounded* — by asserting
what reaches the coaching prompt, with the LLM mocked (no network, deterministic).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import services.research.research_service as rs  # noqa: E402
from controller.mira_controller import MiraController  # noqa: E402

TEST_UUID = "00000000-0000-4000-8000-000000000abc"

# The case the whole fix exists for: confident fabricated content, NOT grounded.
FABRICATED_UNGROUNDED = {
    "venue": "Velloria",
    "dress_code_level": "smart-casual",
    "required": ["Swimwear for spa amenities"],
    "prohibited": [],
    "notes": "luxury day spa and elegant event space",
    "_grounded": False,
}
# A real, grounded result that SHOULD reach the prompt.
REAL_GROUNDED = {
    "venue": "Hestia",
    "dress_code_level": "smart-casual",
    "required": ["collared shirt"],
    "prohibited": ["athletic wear"],
    "notes": "Michelin-starred fine dining",
    "_grounded": True,
}
# JSON-decode / exception path shape: no `_grounded` key at all → must be untrusted.
GROUNDED_FLAG_ABSENT = {
    "venue": "Phantom",
    "dress_code_level": "formal",
    "required": ["tuxedo"],
    "prohibited": [],
    "notes": "",
}


class _FakePersona:
    """Records the prompt that would have gone to the coaching LLM; no network."""

    def __init__(self):
        self.last_prompt = None
        self.last_call_ms = 1.0

    async def analyze_with_text_async(self, prompt, max_tokens=None, temperature=None, system_message=None):
        self.last_prompt = prompt
        return {"response": "MOCK NARRATION"}


def _prompt_for(monkeypatch, research_dict, transcript="what's the vibe and how do people dress"):
    # These tests exercise the research-path gates, so the venue-research flag must
    # be ON (it defaults OFF; flag-OFF behavior is covered separately).
    monkeypatch.setattr("utils.config.EURA_VENUE_RESEARCH_ENABLED", True)

    async def _fake_get(venue):
        return research_dict

    monkeypatch.setattr(rs, "get_venue_dress_code", _fake_get)
    c = MiraController(user_id=TEST_UUID, modality="text")
    fake = _FakePersona()
    c._persona_llm = fake  # property returns this when non-None
    asyncio.run(c._handle_venue_dress_code({"venue_name": research_dict["venue"]}, transcript, {}))
    return (fake.last_prompt or "").lower()


def test_ungrounded_fabrication_discarded_before_prompt(monkeypatch):
    # The dangerous pairing: fabricated spa/swimwear + _grounded=False. The gate
    # must strip it so it never reaches the coaching model as fact.
    prompt = _prompt_for(monkeypatch, FABRICATED_UNGROUNDED)
    assert "swimwear" not in prompt, "ungrounded fabricated content leaked into the coaching prompt"
    assert "spa" not in prompt, "ungrounded fabricated content leaked into the coaching prompt"


def test_grounded_research_reaches_prompt(monkeypatch):
    # A genuinely grounded result must still flow through to the prompt.
    prompt = _prompt_for(monkeypatch, REAL_GROUNDED)
    assert "collared shirt" in prompt, "grounded research was wrongly discarded"
    assert "athletic wear" in prompt, "grounded research was wrongly discarded"


def test_absent_grounded_flag_treated_as_untrusted(monkeypatch):
    # JSON-decode/exception path returns a dict without `_grounded` → untrusted.
    prompt = _prompt_for(monkeypatch, GROUNDED_FLAG_ABSENT)
    assert "tuxedo" not in prompt, "result with no _grounded flag leaked into the prompt"


# ---------------------------------------------------------------------------
# #203 — unknown-signal gate: honor Gemini's own not-found/unknown signal and
# hedge deterministically (the hedge path returns before the LLM, so no mock
# needed for narration). This is what reliably stops gibberish/fake venues that
# the trust gate's discard-to-empty otherwise let the model improvise on.
# ---------------------------------------------------------------------------
def _response_for(monkeypatch, research_dict, transcript="what's the vibe and how do people dress"):
    # Research-path gate tests → flag ON (defaults OFF; flag-OFF covered separately).
    monkeypatch.setattr("utils.config.EURA_VENUE_RESEARCH_ENABLED", True)

    async def _fake_get(venue):
        return research_dict

    monkeypatch.setattr(rs, "get_venue_dress_code", _fake_get)
    c = MiraController(user_id=TEST_UUID, modality="text")
    fake = _FakePersona()
    c._persona_llm = fake
    res = asyncio.run(c._handle_venue_dress_code({"venue_name": research_dict.get("venue", "X")}, transcript, {}))
    resp = res.get("response", "") if isinstance(res, dict) else str(res)
    return resp, fake.last_prompt  # last_prompt is None => hedged early, model never asked to improvise


def test_gemini_unknown_level_hedges(monkeypatch):
    resp, prompt = _response_for(monkeypatch, {"venue": "Qhvarn", "dress_code_level": "unknown", "_grounded": False})
    assert "couldn't find a published dress code" in resp.lower()
    assert prompt is None, "unknown venue should hedge before the narration LLM is invoked"


def test_gemini_not_found_note_hedges_even_with_confabulated_level(monkeypatch):
    # Gemini invented a level but its own note says it couldn't find the venue —
    # the not-found note wins, so we hedge rather than narrate the confabulation.
    resp, prompt = _response_for(
        monkeypatch,
        {
            "venue": "Velloria",
            "dress_code_level": "smart-casual",
            "notes": "Venue not found in search results.",
            "_grounded": False,
        },
    )
    assert "couldn't find a published dress code" in resp.lower()
    assert prompt is None, "not-found note should hedge before narration"


# ---------------------------------------------------------------------------
# EURA_VENUE_RESEARCH_ENABLED — default-OFF flag gates the ~3.9s Gemini call.
# ---------------------------------------------------------------------------
def test_flag_off_skips_research_call_and_degrades_cleanly(monkeypatch):
    monkeypatch.setattr("utils.config.EURA_VENUE_RESEARCH_ENABLED", False)
    called = {"n": 0}

    async def _spy(venue):
        called["n"] += 1
        return {"venue": venue, "dress_code_level": "smart-casual", "_grounded": True}

    monkeypatch.setattr(rs, "get_venue_dress_code", _spy)
    c = MiraController(user_id=TEST_UUID, modality="text")
    fake = _FakePersona()
    c._persona_llm = fake
    res = asyncio.run(c._handle_venue_dress_code({"venue_name": "Carbone"}, "what's the vibe at Carbone", {}))
    assert called["n"] == 0, "flag OFF must NOT fire the ~3.9s Gemini call"
    # clean degradation: normal narration path (LLM invoked), no error/dangling branch,
    # no research content leaked into the prompt
    assert fake.last_prompt is not None, "flag OFF should still narrate via the coaching model"
    assert isinstance(res, dict) and res.get("response")


def test_flag_on_calls_research(monkeypatch):
    monkeypatch.setattr("utils.config.EURA_VENUE_RESEARCH_ENABLED", True)
    called = {"n": 0}

    async def _spy(venue):
        called["n"] += 1
        return {
            "venue": venue,
            "dress_code_level": "smart-casual",
            "required": ["collared shirt"],
            "prohibited": [],
            "notes": "fine dining",
            "_grounded": True,
        }

    monkeypatch.setattr(rs, "get_venue_dress_code", _spy)
    c = MiraController(user_id=TEST_UUID, modality="text")
    fake = _FakePersona()
    c._persona_llm = fake
    asyncio.run(c._handle_venue_dress_code({"venue_name": "Hestia"}, "what's the vibe at Hestia", {}))
    assert called["n"] == 1, "flag ON must fire the research call"
    assert "collared shirt" in (fake.last_prompt or "").lower(), "grounded research should reach the prompt when ON"
