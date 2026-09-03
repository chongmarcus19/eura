"""S2's classifier — and the ceiling it runs into.

THE HAND-SCORED 56 IS THE PUBLISHED NUMBER. This classifier exists so the full archive can be
reported BESIDE it carrying an agreement rate, which is the discipline V1 and V2 got. It is not
a replacement and these tests are written so it cannot quietly become one.

NOT AN LLM JUDGE — `blind_review.py:14-17`, and with more force here, since the model being
judged and the model judging share a fashion prior.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.taste_labels.classify import (
    classify_turn_against_label,
    label_is_optional,
    report,
)

_LABELS = Path(__file__).resolve().parents[1] / "taste_labels" / "labels.json"

pytestmark = pytest.mark.skipif(not _LABELS.is_file(), reason="needs Marcus's labels")


@pytest.fixture(scope="module")
def labels():
    return {r["frame"]: r for r in json.load(open(_LABELS))}


class TestTheModalityIsTheWholeTrick:
    def test_a_great_outfit_label_is_optional(self, labels):
        assert label_is_optional(labels["mens_casual_does_this_combination_work_09"])

    def test_a_fit_problem_label_is_not(self, labels):
        assert not label_is_optional(labels["mens_casual_office_look_18"])

    def test_nothing_to_change_matches_an_optional_label(self, labels):
        """ "Nothing to change here either. The jacket's doing everything." — hand-scored MATCH."""
        assert (
            classify_turn_against_label(
                "Nothing to change here either. The jacket's doing everything.",
                labels["mens_casual_does_this_combination_work_09"],
            )
            == "match"
        )

    def test_the_same_sentence_misses_a_fit_label(self, labels):
        """ "Nothing. This one's actually solid. Don't touch it." on the frame whose trousers do
        not fit — hand-scored MISS. The difference is not in her sentence at all."""
        assert (
            classify_turn_against_label(
                "Nothing. This one's actually solid. Don't touch it.",
                labels["mens_casual_office_look_18"],
            )
            == "miss"
        )

    def test_praise_counts_as_agreement_only_on_an_optional_label(self, labels):
        praise = "That jacket is doing everything. Really strong."
        assert (
            classify_turn_against_label(
                praise, labels["mens_casual_does_this_combination_work_09"]
            )
            == "match"
        )
        assert (
            classify_turn_against_label(praise, labels["mens_casual_office_look_18"])
            != "match"
        )


class TestNamingTheLabelledChange:
    def test_she_names_the_bag(self, labels):
        assert (
            classify_turn_against_label(
                "Want to throw a worn-in canvas bag in there?",
                labels["mens_casual_does_this_combination_work_09"],
            )
            == "match"
        )

    def test_she_names_the_trousers_in_marcus_words(self, labels):
        assert (
            classify_turn_against_label(
                "The pants are the problem — the waist is too big and the length is off.",
                labels["mens_casual_office_look_18"],
            )
            == "match"
        )

    def test_the_same_fix_in_HER_words_is_missed(self, labels):
        """THE VOCABULARY GAP, asserted as the limitation it is rather than aspired to.

        Marcus writes "pants" and "length wise"; she says "trousers" and "too long, get them
        hemmed". Same garment, same fix, no shared token — and the classifier calls it a miss.

        A synonym map was built for exactly this and MEASURED: agreement 0.679 -> 0.625 with
        attribute pairs, still 0.625 with garment pairs alone, and both versions turned a
        hand-scored MISS into a match. Buying this case cost more than it was worth, so the gap
        stands and this test pins it so nobody re-discovers the map as an obvious win.
        """
        assert (
            classify_turn_against_label(
                "The trousers are too long — get them hemmed and lose the cuff.",
                labels["mens_casual_office_look_18"],
            )
            != "match"
        )


class TestTheCeiling:
    """The number this file exists to keep honest."""

    def test_agreement_is_reported_and_is_not_high(self):
        r = report()
        assert r["hand_scored_n"] == 56
        assert r["agreement"] is not None
        # A FLOOR, NOT A TARGET. If a later edit pushes this up, good — but it must never be
        # possible to ship the full-archive number without this rate printed beside it.
        assert r["agreement"] >= 0.60

    def test_it_tracks_match_and_miss_but_not_partial(self):
        """THE HONEST LIMIT. Marcus's `partial` is a judgment of DEGREE — "general sentiment
        correct, don't love the phrasing" — and degree has no textual signal a deterministic
        rule can read. The classifier recovers match and miss and cannot recover the boundary
        between match and partial, so the full-archive number is a two-value instrument wearing
        a three-value label.
        """
        c = report()["confusion_hand_vs_classifier"]
        assert c.get("match->match", 0) >= 25
        assert c.get("partial->match", 0) >= 5, (
            "if this ever drops, the partial boundary became learnable and the report should say so"
        )

    def test_the_full_archive_is_reported_beside_the_hand_scores(self):
        r = report()
        assert r["full_archive_n"] > 250
        assert set(r["full_archive"]) <= {"match", "partial", "miss"}
