"""Gate 3a — "keep it black" is not a request to remove black.

THE FAILURE, from the 2026-09-04 sweep. The feedback classifier filed the object of a `keep`
clause as an AWAY term:

    hana   "more architectural shapes and volume, keep it black"  -> away={'black'}
    marcus "keep it rugged but considered"                        -> away={'rugged'},
                                                    demoting tag:outdoor and tag:workwear 3.0
    sofia  "keep the palette quiet"                               -> away={'palette'}

hana's typed arm then returned ZERO black-titled cards against her control's ten, replaced by
parchment, brown, olive, ivory and grey. She asked to keep the one thing the system removed,
and that is the cleanest single proof in the run that the typed path is actively harmful.

Neither of the two reviews found this. It is a POLARITY error rather than a vocabulary gap,
which is why it ships ahead of the intent compiler instead of inside it.
"""

from __future__ import annotations

import pytest

from services.mart.harness.mart import _repair_keep_polarity


class TestTheThreeObservedFailures:
    def test_hana_keeps_her_black(self):
        toward, away, moved = _repair_keep_polarity(
            "more architectural shapes and volume, keep it black", [], ["black"]
        )
        assert moved == ["black"]
        assert "black" in toward and away == []

    def test_marcus_keeps_his_own_lane(self):
        toward, away, moved = _repair_keep_polarity("keep it rugged but considered", [], ["rugged"])
        assert moved == ["rugged"] and "rugged" in toward and away == []

    def test_sofia_keeps_her_palette(self):
        _, away, moved = _repair_keep_polarity("keep the palette quiet", [], ["palette"])
        assert moved == ["palette"] and away == []


class TestItDoesNotOvercorrect:
    """The repair dragging genuine negatives into `toward` would be WORSE than the bug it
    fixes, because it would be silent in the direction the user cannot see."""

    def test_a_negator_inside_the_clause_keeps_the_avoid(self):
        _, away, moved = _repair_keep_polarity("keep it simple, not fussy", [], ["fussy"])
        assert moved == [] and away == ["fussy"]

    @pytest.mark.parametrize("neg", ["not", "no", "never", "less", "without", "nothing"])
    def test_every_negator_is_honoured(self, neg):
        _, away, moved = _repair_keep_polarity(f"keep it clean, {neg} logos", [], ["logos"])
        assert moved == [] and away == ["logos"]

    def test_the_span_stops_at_a_clause_boundary(self):
        """ "keep it black, less streetwear" must move `black` and leave `streetwear` — the
        second clause is a different instruction."""
        toward, away, moved = _repair_keep_polarity("keep it black, less streetwear", [], ["black", "streetwear"])
        assert moved == ["black"]
        assert away == ["streetwear"] and "black" in toward

    def test_a_sentence_with_no_keep_clause_is_untouched(self):
        toward, away, moved = _repair_keep_polarity("more elevated basics, nothing fussy", ["basics"], ["fussy"])
        assert moved == [] and away == ["fussy"] and toward == ["basics"]

    def test_a_term_only_outside_the_keep_clause_is_untouched(self):
        _, away, moved = _repair_keep_polarity("keep it black. I hate streetwear", [], ["streetwear"])
        assert moved == [] and away == ["streetwear"]


class TestEdges:
    def test_empty_away_is_a_no_op(self):
        assert _repair_keep_polarity("keep it black", ["x"], []) == (["x"], [], [])

    def test_empty_message_is_a_no_op(self):
        assert _repair_keep_polarity("", [], ["black"]) == ([], ["black"], [])

    def test_a_moved_term_is_not_duplicated_into_toward(self):
        toward, _, moved = _repair_keep_polarity("keep it black", ["black"], ["black"])
        assert toward == ["black"] and moved == ["black"]

    def test_keeping_is_matched_too(self):
        _, _, moved = _repair_keep_polarity("keeping it black", [], ["black"])
        assert moved == ["black"]

    def test_theo_keeps_tailored(self):
        """Not one of the three broken cells, but the same construction — it must behave the
        same way whether or not the classifier happened to mis-file it that run."""
        _, _, moved = _repair_keep_polarity(
            "keep it tailored and neutral, more quiet old-money pieces", [], ["tailored"]
        )
        assert moved == ["tailored"]
