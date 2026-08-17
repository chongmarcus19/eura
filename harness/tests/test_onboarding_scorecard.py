"""Scoring an onboarding run against the persona that generated it.

Pure — no database, no model. The scorecard's job is to turn "read this
transcript" into "6 of 9 carried across, here's what didn't", which is the only
way a volume run is worth anything.

Most of these tests are about NOT lying in either direction: a miss that isn't
real is as damaging as a hit that isn't, because the first sends someone chasing
a fix that isn't needed and the second hides the fix that is.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.onboarding_scorecard import score_run  # noqa: E402
from harness.scenario import Persona  # noqa: E402


@pytest.fixture
def persona():
    return Persona(
        id="test_guy",
        taste_identity={"user_phrasing": ["clean but not stiff"]},
        known_facts={
            "identity": {"occupation": "product designer", "location": "brooklyn", "body_notes": ["shorter legs"]},
            "rejections": ["streetwear", "yellow"],
            "life_context": ["dating in nyc"],
        },
        colors={"gravitates_toward": ["navy", "olive"]},
    )


def _learned(**over):
    base = {
        "known_facts": {
            "occupation": "product designer",
            "location": "brooklyn",
            "body_notes": "trousers always too long",
            "life_context": "dating in nyc",
        },
        "taste_identity": {"synthesized_anchor": "clean, considered", "user_phrasing": ["clean but not stiff"]},
        "aesthetic_references": ["minimal"],
        "gravitates_toward": ["navy", "olive"],
        "color_avoids": ["yellow"],
        "disliked_attributes": ["streetwear"],
    }
    base.update(over)
    return base


def test_a_run_that_carried_everything_scores_full(persona):
    card = score_run(persona, _learned())

    assert card.score == 1.0
    assert card.misses == []
    assert "carried across" in card.render().lower()


def test_what_fell_on_the_floor_is_named(persona):
    """The number is only useful with the misses next to it — 'colour: navy' tells
    you where to look, '78%' does not."""
    card = score_run(persona, _learned(gravitates_toward=[]))

    assert card.score < 1.0
    missed = {m.expected for m in card.misses}
    assert "navy" in missed and "olive" in missed
    assert "colour" in card.render()


def test_an_avoid_counts_from_either_lane(persona):
    """A dislike routes by kind — colours to `color_avoids`, everything else to
    `disliked_attributes`. A scorecard that only checked one would report false
    misses for half the vocabulary."""
    card = score_run(persona, _learned())

    avoid_checks = {c.expected: c for c in card.checks if c.category == "avoids"}
    assert avoid_checks["yellow"].where == "color_avoids"
    assert avoid_checks["streetwear"].where == "disliked_attributes"


def test_body_notes_are_scored_on_arrival_not_on_wording(persona):
    """The extractor is REQUIRED to translate "shorter legs" into garment language
    ("trousers always too long") — that's the persona rule, not a defect. Scoring
    it on textual match would punish the correct behaviour."""
    card = score_run(persona, _learned())

    fit = next(c for c in card.checks if c.category == "fit")
    assert fit.found is True


def test_his_own_words_count_from_the_phrasing_store_or_the_style_lane(persona):
    """Both are real homes for a phrase, so either counts as carried across."""
    via_lane = score_run(
        persona,
        _learned(taste_identity={"synthesized_anchor": "x"}, aesthetic_references=["clean but not stiff"]),
    )
    phrasing = next(c for c in via_lane.checks if c.category == "phrasing")
    assert phrasing.found is True


def test_a_missing_anchor_is_called_out_with_the_reason_to_check(persona):
    card = score_run(persona, _learned(taste_identity={}))

    anchor = next(c for c in card.checks if c.category == "anchor")
    assert anchor.found is False
    assert any("anchor gate" in n for n in card.notes), "point at the gate, don't just report a zero"


def test_plurals_and_punctuation_do_not_manufacture_misses(persona):
    """Textual matching would otherwise report a miss for 'shorter legs' vs
    'shorter leg', which sends someone chasing a fix that isn't needed."""
    card = score_run(persona, _learned(disliked_attributes=["streetwear."], gravitates_toward=["Navy", "Olive"]))

    assert card.misses == []


def test_an_empty_run_scores_zero_rather_than_crashing(persona):
    """The interesting failure — she learned nothing — must produce a readable
    report, not a traceback."""
    card = score_run(persona, {})

    assert card.score == 0.0
    assert card.total > 0
    assert card.render()


def test_the_scorecard_says_what_it_cannot_tell_you(persona):
    """It counts whether stated facts arrived. It cannot say whether the anchor is
    any good or whether she'd be pleasant to talk to — and a number that looks
    like a quality score invites being read as one."""
    import harness.onboarding_scorecard as module

    assert "WHAT THIS IS NOT: a quality judgement" in module.__doc__
