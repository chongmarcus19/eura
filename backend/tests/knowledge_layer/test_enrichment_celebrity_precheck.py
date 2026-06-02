"""A8 — regression tests for the celebrity curated pre-check in web_enrichment.

Deterministic: regex + the in-memory corpus, no Tavily/LLM/DB. Covers
  - a covered celebrity (a cultural_reference entry exists) no longer fires the
    Tavily celebrity branch (it was a ~6-11s fetch-then-discard at injection),
  - an uncovered celebrity STILL fires (it legitimately needs the live search),
  - a drift guard: the fire-time `_is_curated_celebrity` must agree with the
    injection-time predicate `has_entity_specific_entry` uses, so as the corpus
    grows the two code paths can never diverge.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from services.fashion import web_enrichment as we  # noqa: E402
from services.fashion.knowledge_store import get_entries  # noqa: E402


def _injection_time_covered(entity: str) -> bool:
    """Exactly the predicate has_entity_specific_entry applies to a celebrity query."""
    return any(e.get("domain") == "cultural_reference" and we._entry_matches_entity(e, entity) for e in get_entries())


def test_covered_celebrity_skips_tavily_branch():
    # Jacob Elordi has cultural_reference entries — the pre-check must suppress the
    # celebrity Tavily fetch that would only be discarded at injection time.
    assert _injection_time_covered("Jacob Elordi"), "fixture assumption: Jacob Elordi is curated"
    assert we.detect_enrichment_trigger("I want to dress like Jacob Elordi") is None


def test_uncovered_celebrity_still_fires():
    assert not _injection_time_covered("Ryan Gosling"), "fixture assumption: Ryan Gosling is NOT curated"
    assert we.detect_enrichment_trigger("dress like Ryan Gosling") == ("celebrity", "Ryan Gosling")


def test_explain_drop_reports_curated_covered_for_celebrity():
    # So enrichment_routing() shows WHY the search was skipped, not a vague "other".
    assert we._explain_drop("Jacob Elordi") == "curated_covered"


@pytest.mark.parametrize(
    "entity",
    ["Jacob Elordi", "ASAP Rocky", "Tyler", "Ryan Gosling", "Travis Scott"],
)
def test_firetime_matches_injectiontime(entity):
    # The reason for reusing _entry_matches_entity verbatim: fire-time and
    # injection-time must return the same verdict for every entity.
    assert we._is_curated_celebrity(entity) == _injection_time_covered(entity)


@pytest.mark.parametrize(
    "transcript",
    [
        "dress like Jacob Elordi",
        "I want to dress like ASAP Rocky",
        "Jacob Elordi's style",
        "I want to dress like Tyler the Creator",
    ],
)
def test_covered_celebrity_in_celebrity_phrasing_skips_the_fetch(transcript):
    # The guard is scoped to the celebrity ("dress like X" / "X's style") branch — the
    # Round 1 fetch-then-discard case. Covered -> None, no Tavily call.
    assert we.detect_enrichment_trigger(transcript) is None


def test_brand_namedropped_in_celebrity_entry_still_fires():
    # Rick Owens is name-dropped in cultural_reference (health-goth) decodes, so the loose
    # _is_curated_celebrity matches him. A brand query must NOT be suppressed by that — the
    # guard is deliberately scoped to the celebrity branch, NOT the brand/definition branches.
    # (Guarding the brand branches over-suppressed real brands — caught in pre-PR validation.)
    trig = we.detect_enrichment_trigger("who is rick owens")
    assert trig is not None and trig[0] == "brand"


def test_uncovered_brand_still_fires_after_the_guard():
    trig = we.detect_enrichment_trigger("is Samuel Zelig worth it")
    assert trig is not None and trig[0] == "brand"
