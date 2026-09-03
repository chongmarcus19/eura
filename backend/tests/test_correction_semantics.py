"""W2 — four correction failures, one surface.

The precedent is #158: a DENIAL written as ownership. Three more shapes of the same polarity
bug survived it, and the spec's framing was that they need a predicate set rather than four
more patterns. The predicate set already exists -- `item_state` carries ownership x stance x
scope plus seven independent axes -- so what is wrong is the extraction INTO it, on three
utterance shapes:

  stated gap written as possession   "I need a layer that goes over a tee" -> owns
  topic shift written as rejection   "no forget the boots, what about the jacket" -> rejected,
                                     and it is DURABLE, so it reaches memory and comes back
                                     next session as a preference he never expressed
  correction that constrains nothing "I don't wear olive or earth tones" -> no record at all,
                                     because guard 2 drops any row with no garment noun in it,
                                     and two turns later she recommends rust, camel and olive

The third is not an extraction bug in the way the other two are. It is a MISSING RECORD TYPE:
the model had nowhere to put a fact that belongs to no garment.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controller.item_extractor import (  # noqa: E402
    EXTRACTION_SYSTEM,
    LAST_EXTRACTION,
    _is_family,
    extraction_system_prompt,
    validate,
)
from controller.item_state import SCOPE_DURABLE, SCOPE_OCCASION, state_summary  # noqa: E402


@pytest.fixture
def w2_on(monkeypatch):
    monkeypatch.setenv("EURA_W2_CORRECTION_PREDICATES", "1")


def _summary(rows, utterance, turn=1):
    out = validate(rows, occasion=None, turn=turn, utterance=utterance)
    return out, state_summary({i.key: i for i in out})


class TestTheFlagIsAFlag:
    def test_off_sends_the_prompt_that_shipped(self, monkeypatch):
        """A flag whose off path is not byte-identical is not a flag.

        DEFAULT ON since the close-out, so the off path has to be asked for. The assertion is
        unchanged and it is the one that matters: turning the flag off still returns the prompt
        that shipped before this round, byte for byte."""
        monkeypatch.setenv("EURA_W2_CORRECTION_PREDICATES", "off")
        assert extraction_system_prompt() == EXTRACTION_SYSTEM

    def test_on_appends_all_three_rules(self, w2_on):
        p = extraction_system_prompt()
        assert p.startswith(EXTRACTION_SYSTEM)
        for marker in ("STATED NEED", "TOPIC SHIFT", "DISLIKED COLOUR"):
            assert marker in p

    def test_off_drops_the_family_carve_out(self, monkeypatch):
        # DEFAULT ON since the close-out, so the off-path needs saying explicitly.
        monkeypatch.setenv("EURA_W2_CORRECTION_PREDICATES", "off")
        out, _ = _summary([{"name": "olive", "general_dislike": True}], "i don't wear olive")
        assert out == [], "the carve-out must not exist when the flag is off"


class TestStatedGapIsNotPossession:
    def test_a_need_is_an_absence(self, w2_on):
        """`find_me_pieces`: he says he NEEDS a layer over a tee, and the state read `owns`."""
        _, sm = _summary(
            [
                {
                    "name": "layer that goes over a tee",
                    "ownership": "not_owned",
                    "shopping_interest": True,
                }
            ],
            "i need a layer that goes over a tee",
        )
        assert sm["not_owned"] == ["layer that goes over a tee"]
        assert sm["owns"] == []

    def test_the_gap_is_counted(self, w2_on):
        _summary(
            [{"name": "chore coat", "ownership": "not_owned", "shopping_interest": True}],
            "i'm missing a chore coat",
        )
        assert LAST_EXTRACTION["stated_gaps"] == 1


class TestTopicShiftIsNotRejection:
    UTTERANCE = "no forget the boots, what about the jacket"

    def test_a_redirect_never_reaches_durable_scope(self, w2_on):
        """THE MEMORY HALF, and the reason this is P0 rather than P1. `SCOPE_DURABLE` is what
        carries a rejection to session end. A topic shift recorded durably comes back in
        session two as a taste preference the user never expressed."""
        out, _ = _summary(
            [
                {
                    "name": "black leather chelsea boots",
                    "ownership": "owned",
                    "stance": "rejected",
                    "scope": "durable",
                }
            ],
            self.UTTERANCE,
        )
        assert out[0].rejection_scope == SCOPE_OCCASION
        assert out[0].rejection_scope != SCOPE_DURABLE
        assert LAST_EXTRACTION["topic_shifts"] == 1

    def test_a_real_durable_rejection_still_lands(self, w2_on):
        """The demotion is scoped to the redirect. "I don't wear chelsea boots" is a genuine
        durable rejection and must survive, or W2 trades one polarity bug for another."""
        out, _ = _summary(
            [
                {
                    "name": "black leather chelsea boots",
                    "ownership": "owned",
                    "stance": "rejected",
                    "scope": "durable",
                }
            ],
            "i don't wear chelsea boots, they're not me",
        )
        assert out[0].rejection_scope == SCOPE_DURABLE

    def test_the_rejection_itself_is_not_discarded(self, w2_on):
        """Demoted, not dropped -- he did say the word, and it may be real for tonight."""
        _, sm = _summary(
            [
                {
                    "name": "black leather chelsea boots",
                    "ownership": "owned",
                    "stance": "rejected",
                    "scope": "durable",
                }
            ],
            self.UTTERANCE,
        )
        assert sm["rejected"] == ["black leather chelsea boots"]


class TestCorrectionConstrainsRecommendation:
    UTTERANCE = "i don't wear olive or earth tones"

    def test_a_family_dislike_survives_guard_two(self, w2_on):
        _, sm = _summary(
            [
                {"name": "olive", "general_dislike": True},
                {"name": "earth tones", "general_dislike": True},
            ],
            self.UTTERANCE,
        )
        assert sm["general_dislikes"] == ["olive", "earth tones"]

    def test_a_family_row_reaches_no_other_bucket(self, w2_on):
        """ "olive" in a recap of what he owns would be worse than the bug it fixes."""
        _, sm = _summary([{"name": "olive", "general_dislike": True}], self.UTTERANCE)
        for bucket in ("owns", "not_owned", "rejected", "needs_purchase", "unengaged", "accepted"):
            assert sm.get(bucket) == [], f"a family row leaked into {bucket}"

    def test_guard_two_still_does_its_job(self, w2_on):
        """The carve-out must not become a hole. A non-family name with no garment noun is
        still dropped, flagged or not -- the model cannot invent a garment into his recap."""
        out, _ = _summary(
            [{"name": "the thing I wore Tuesday", "general_dislike": True}],
            "i didn't like the thing i wore tuesday",
        )
        assert out == []
        assert LAST_EXTRACTION["dropped_ungrounded"] == 1

    def test_a_family_needs_the_dislike_flag(self, w2_on):
        """Both halves required. A bare colour with no dislike is not a record of anything."""
        out, _ = _summary([{"name": "olive"}], "something olive maybe")
        assert out == []

    @pytest.mark.parametrize(
        "name,expected",
        [
            ("olive", True),
            ("earth tones", True),
            ("pastels", True),
            ("navy blue", True),
            ("the thing I wore Tuesday", False),
            ("chore coat", False),
            ("", False),
        ],
    )
    def test_family_detection(self, name, expected):
        assert _is_family(name) is expected


class TestThePrecedentHolds:
    def test_denial_written_as_ownership_stays_fixed(self, w2_on):
        """#158's regression guard. W2 must not reintroduce the bug it is modelled on."""
        _, sm = _summary(
            [{"name": "white oxford", "ownership": "not_owned", "stance": "unconsidered"}],
            "i don't own a white oxford",
        )
        assert sm["not_owned"] == ["white oxford"]
        assert sm["owns"] == []
