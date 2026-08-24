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
            "identity": {
                "occupation": "product designer",
                "location": "brooklyn",
                "body_notes": ["shorter legs"],
            },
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
        "taste_identity": {
            "synthesized_anchor": "clean, considered",
            "user_phrasing": ["clean but not stiff"],
        },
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
        _learned(
            taste_identity={"synthesized_anchor": "x"},
            aesthetic_references=["clean but not stiff"],
        ),
    )
    phrasing = next(c for c in via_lane.checks if c.category == "phrasing")
    assert phrasing.found is True


def test_a_missing_anchor_is_called_out_with_the_reason_to_check(persona):
    card = score_run(persona, _learned(taste_identity={}))

    anchor = next(c for c in card.checks if c.category == "anchor")
    assert anchor.found is False
    assert any("anchor gate" in n for n in card.notes), (
        "point at the gate, don't just report a zero"
    )


def test_plurals_and_punctuation_do_not_manufacture_misses(persona):
    """Textual matching would otherwise report a miss for 'shorter legs' vs
    'shorter leg', which sends someone chasing a fix that isn't needed."""
    card = score_run(
        persona,
        _learned(
            disliked_attributes=["streetwear."], gravitates_toward=["Navy", "Olive"]
        ),
    )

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


# ---------------------------------------------------------------------------
# I7 — WEIGHTING, AND THE TWO KINDS OF MISS (2026-08-22)
# ---------------------------------------------------------------------------


class TestI7MissCause:
    """A fact he never said and a fact the extractor dropped read identically in a
    score and need OPPOSITE fixes. Four onboarding runs could not be acted on in
    either direction because of it."""

    def _persona(self):
        from harness.scenario import Persona

        return Persona(
            id="t",
            known_facts={
                "identity": {"occupation": "architect"},
                "rejections": ["ties"],
            },
            colors={"gravitates_toward": ["washed grey"]},
        )

    def test_a_miss_he_said_out_loud_is_an_extractor_problem(self):
        card = score_run(self._persona(), {"known_facts": {}}, transcript="i hate ties")
        ties = next(c for c in card.checks if c.expected == "ties")
        assert ties.diagnosis == "extractor"
        assert ties in card.extractor_misses

    def test_a_miss_that_never_came_up_is_a_flow_problem(self):
        card = score_run(
            self._persona(), {"known_facts": {}}, transcript="i work in an office"
        )
        ties = next(c for c in card.checks if c.expected == "ties")
        assert ties.diagnosis == "never-said"
        assert ties in card.never_said_misses

    def test_no_transcript_diagnoses_nothing(self):
        """ "not checked" and "he never said it" are different findings, and a
        fabricated diagnosis next to every miss is worse than no diagnosis."""
        card = score_run(self._persona(), {"known_facts": {}})
        assert all(c.said is None for c in card.checks)
        assert card.extractor_misses == [] and card.never_said_misses == []
        assert "MISSES, SPLIT BY CAUSE" not in card.render()

    def test_a_hit_is_never_diagnosed(self):
        card = score_run(
            self._persona(),
            {"known_facts": {"occupation": "architect"}},
            transcript="i'm an architect",
        )
        hit = next(c for c in card.checks if "architect" in c.expected)
        assert hit.found and hit.diagnosis == ""

    def test_the_split_reaches_the_render(self):
        """A finding that cannot be read off the report is not finished."""
        card = score_run(self._persona(), {"known_facts": {}}, transcript="i hate ties")
        out = card.render()
        assert "MISSES, SPLIT BY CAUSE" in out
        assert "[extractor]" in out


class TestI7Weighting:
    def test_a_hard_dislike_outweighs_a_slogan(self):
        from harness.scenario import Persona

        heavy_lost = score_run(
            Persona(
                id="t",
                known_facts={"rejections": ["ties"]},
                taste_identity={"user_phrasing": ["clean"]},
            ),
            {"taste_identity": {"user_phrasing": ["clean"], "synthesized_anchor": "a"}},
        )
        light_lost = score_run(
            Persona(
                id="t",
                known_facts={"rejections": ["ties"]},
                taste_identity={"user_phrasing": ["clean"]},
            ),
            {"color_avoids": ["ties"], "taste_identity": {"synthesized_anchor": "a"}},
        )
        # Same flat score — one of three checks missed either way. That parity is
        # exactly what made 50-77% with high variance uninterpretable.
        assert heavy_lost.score == light_lost.score
        assert heavy_lost.weighted_score < light_lost.weighted_score

    def test_the_flat_score_is_unchanged_for_continuity(self):
        """The 08-19/08-20 numbers have to stay comparable, so both are reported."""
        from harness.scenario import Persona

        card = score_run(Persona(id="t", known_facts={"rejections": ["ties"]}), {})
        assert card.score == 0.0
        assert "flat" in card.render() and "weighted" in card.render()

    def test_weighted_is_none_not_zero_when_there_is_nothing_to_weigh(self):
        from harness.scenario import Persona

        card = Scorecard = score_run(Persona(id="t"), {})
        # The anchor check is always appended, so there is always something; assert
        # the guard directly rather than contriving an empty card.
        card.checks.clear()
        assert card.weighted_score is None
