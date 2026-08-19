"""Board id 14 — the one line the user reads above the drop.

The drop is the product; the summary is a sentence about it. Every test here exists to hold that
ordering: no shape of summary failure may cost a need, a drop, or a byte of a stored ledger.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.app_feed import build_app_feed_response
from services.mart.harness.need_generator import (
    _DROP_SUMMARY_MAX,
    _parse_needs_payload,
    build_generation_prompt,
    generate_needs,
)

NEED = {"category": "outerwear", "query": "waxed cotton field jacket", "intent": "vouched", "origin": "gap"}
SUMMARY = "grabbed you some fall layers and a couple boots, keeping it under $150"


# --- the parser ------------------------------------------------------------------------------


def test_the_object_shape_yields_both_halves():
    summary, needs = _parse_needs_payload(json.dumps({"drop_summary": SUMMARY, "needs": [NEED]}))
    assert summary == SUMMARY
    assert needs == [NEED]


def test_a_bare_array_still_produces_a_full_drop():
    """The older shape. A model that ignores the wrapper must still plan a drop — it just plans
    one with no summary."""
    summary, needs = _parse_needs_payload(json.dumps([NEED, NEED]))
    assert summary == ""
    assert len(needs) == 2


def test_the_wrapper_is_never_mistaken_for_a_need():
    """`parse_json_array` handed the object shape falls through to `[data]` and returns the
    WRAPPER as a single need — a one-row drop of nonsense that reads like a model failure. This
    is why the parse is not delegated to it."""
    _, needs = _parse_needs_payload(json.dumps({"drop_summary": SUMMARY, "needs": [NEED]}))
    assert all("drop_summary" not in n for n in needs)
    assert needs[0]["category"] == "outerwear"


def test_fences_are_tolerated_on_both_shapes():
    fenced_obj = "```json\n" + json.dumps({"drop_summary": SUMMARY, "needs": [NEED]}) + "\n```"
    assert _parse_needs_payload(fenced_obj) == (SUMMARY, [NEED])
    assert _parse_needs_payload("```\n" + json.dumps([NEED]) + "\n```")[1] == [NEED]


def test_an_array_buried_in_prose_is_still_salvaged():
    """The `parse_json_array` regex path, kept as the last resort for anything neither shape."""
    _, needs = _parse_needs_payload("Here you go!\n" + json.dumps([NEED]) + "\nHope that helps.")
    assert needs == [NEED]


@pytest.mark.parametrize("raw", ["", "not json at all", "{}", '{"needs": "not a list"}', "null"])
def test_unparseable_input_is_two_empties_never_an_exception(raw):
    assert _parse_needs_payload(raw) == ("", [])


def test_a_missing_summary_does_not_cost_the_needs():
    summary, needs = _parse_needs_payload(json.dumps({"needs": [NEED]}))
    assert summary == "" and needs == [NEED]


def test_a_non_string_summary_does_not_cost_the_needs():
    summary, needs = _parse_needs_payload(json.dumps({"drop_summary": {"oops": 1}, "needs": [NEED]}))
    assert needs == [NEED]
    assert isinstance(summary, str)


# --- generate_needs -> trace -------------------------------------------------------------------


def _generate(payload, **kw):
    async def _fake(_prompt: str) -> str:
        return payload

    trace: dict = {}
    needs = asyncio.run(
        generate_needs({"gender": "men", "taste_identity": "rugged"}, completer=_fake, n=1, trace=trace, **kw)
    )
    return needs, trace


def test_the_summary_reaches_the_trace():
    needs, trace = _generate(json.dumps({"drop_summary": SUMMARY, "needs": [NEED]}))
    assert trace["drop_summary"] == SUMMARY
    assert len(needs) == 1


def test_a_run_with_no_summary_writes_no_key():
    """PRESENT-ONLY. This trace feeds the blend dict, which IS `Mart.feed` and is persisted whole
    into `users.mart_state` — a caller that never gets a summary must serialize identically."""
    _, trace = _generate(json.dumps([NEED]))
    assert "drop_summary" not in trace


def test_an_overlong_summary_is_dropped_not_truncated():
    """A truncated sentence at the top of the feed reads worse than no sentence."""
    _, trace = _generate(json.dumps({"drop_summary": "x" * (_DROP_SUMMARY_MAX + 1), "needs": [NEED]}))
    assert "drop_summary" not in trace


def test_generate_needs_still_works_with_no_trace_at_all(caplog):
    """And says nothing about it. Written with the length check second, a caller passing no trace
    took the warning branch and logged a perfectly good 23-char summary as "dropped" for being too
    long — a log line that lied about which of two unrelated conditions had fired."""

    async def _fake(_prompt: str) -> str:
        return json.dumps({"drop_summary": SUMMARY, "needs": [NEED]})

    with caplog.at_level("WARNING"):
        needs = asyncio.run(generate_needs({"gender": "men"}, completer=_fake, n=1))
    assert len(needs) == 1
    assert "drop_summary" not in caplog.text


# --- the prompt ---------------------------------------------------------------------------------


def test_the_prompt_asks_for_the_object_shape_and_the_summary():
    p = build_generation_prompt({"gender": "men", "taste_identity": "rugged"}, n=3)
    assert "drop_summary" in p
    assert '"needs": [' in p


def test_the_prompt_forbids_third_person_in_user_facing_copy():
    """`rationale` is rendered in the detail modal, and it was flipping between "your APC denim"
    and "his rotation" — Eura talking about the user, to the user."""
    p = build_generation_prompt({"gender": "men", "taste_identity": "rugged"}, n=3)
    assert "NEVER write 'he', 'him', or 'his'" in p


def test_the_prompt_carries_the_voice_examples():
    p = build_generation_prompt({"gender": "men", "taste_identity": "rugged"}, n=3)
    assert "Grabbed you some fall layers" in p
    assert "aesthetic profile" in p, "the BAD examples are what pin the register"


def test_the_prompt_bans_the_tagline_register(caplog):
    """Board id 23, Wahab: "nothing loud, nothing fast" is the same stylised quip we spent the
    coaching work killing. The BAD examples are what carry that, so they are pinned by name —
    a rule with no counter-example is a rule the model reads past."""
    p = build_generation_prompt({"gender": "men", "taste_identity": "rugged"}, n=3)
    assert "Nothing loud, nothing fast" in p
    assert "clipped fragments" in p


def test_the_prompt_asks_for_a_capital_letter():
    p = build_generation_prompt({"gender": "men", "taste_identity": "rugged"}, n=3)
    assert "Start with a capital letter" in p


def test_the_prompt_is_still_a_pure_cache_key():
    """Documented and tested as a cache key — two identical calls must be byte-identical."""
    a = build_generation_prompt({"gender": "men", "taste_identity": "rugged"}, n=3)
    b = build_generation_prompt({"gender": "men", "taste_identity": "rugged"}, n=3)
    assert a == b


# --- the wire ------------------------------------------------------------------------------------


def test_drop_summary_reaches_the_app_response():
    data = build_app_feed_response({"feed": [], "drop_summary": SUMMARY})
    assert data["drop_summary"] == SUMMARY


def test_drop_summary_is_always_present_as_a_string():
    """An empty/building response has no cards from which to describe a drop."""
    assert build_app_feed_response({"feed": []})["drop_summary"] == ""
    assert build_app_feed_response(None)["drop_summary"] == ""
    assert build_app_feed_response({"feed": [], "drop_summary": None})["drop_summary"] == ""


def test_legacy_drop_gets_a_summary_without_being_rebuilt():
    legacy = {
        "feed": [
            {"type": "look", "name": "Southern Cosmic"},
            {"type": "look", "name": "Washed Indigo"},
            {"type": "item", "category": "outerwear"},
            {"type": "item", "category": "boots"},
        ]
    }

    data = build_app_feed_response(legacy)

    assert data["drop_summary"] == (
        "I built this drop around Southern Cosmic and Washed Indigo, then added outerwear and boots to round it out."
    )
    assert data["message"] == "Your drop — 2 looks and 2 pieces."


def test_generated_summary_wins_over_the_legacy_fallback():
    data = build_app_feed_response(
        {
            "drop_summary": SUMMARY,
            "feed": [{"type": "look", "name": "This must not replace Eura's line"}],
        }
    )

    assert data["drop_summary"] == SUMMARY


def test_legacy_item_only_drop_is_described_by_category():
    data = build_app_feed_response(
        {
            "feed": [
                {"type": "item", "category": "denim"},
                {"type": "item", "category": "denim"},
                {"type": "item", "category": "sneakers"},
            ]
        }
    )

    assert data["drop_summary"] == "I pulled denim and sneakers to round out your rotation."
