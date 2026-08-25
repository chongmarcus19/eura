"""P2-1 — `oxford` is a homograph and the corpus is full of shoes.

CD live pass 1. A turn mentioning "white oxford" (the SHIRT) returned three
entries, ALL footwear — oxford_closed_throat_formality_mechanism,
black_oxford_evening_wear_split, derby_over_oxford_for_non_suit_contexts. The whole
three-entry budget went to shoe rules and the knowledge layer was 0% useful on the
turn. It did not leak into speech that time; a J3-class wrong rationale is one
sampling away.

The mirror of item_state's own limit: `_phrase_key` resolves `oxford` to SHIRT, the
selector resolved it to SHOE. Same homograph, two subsystems, opposite answers.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.knowledge_selector import _disambiguate_oxford


class TestOxfordDisambiguation:
    @pytest.mark.parametrize(
        "text",
        [
            "i have a white oxford shirt and grey trousers",
            "the oxford, collar open, under the blazer",
            "should i tuck the oxford",
            "roll the sleeves on the oxford",
        ],
    )
    def test_a_shirt_turn_repoints_oxford_at_shirts(self, text):
        out = _disambiguate_oxford(text, {"oxford", "grey"})
        assert "shirt" in out
        assert "oxford" not in out

    @pytest.mark.parametrize(
        "text",
        [
            # A FOOTWEAR CUE WINS OUTRIGHT. These must still reach the shoe entries.
            "what shoes go with navy, black oxfords or brown derbies",
            "the oxford has a closed throat, the derby doesn't",
            "oxford boots or loafers for this",
            "a plain-toe oxford in black leather",
        ],
    )
    def test_a_footwear_turn_is_untouched(self, text):
        out = _disambiguate_oxford(text, {"oxford", "navy"})
        assert "oxford" in out
        assert "shirt" not in out

    def test_an_ambiguous_turn_is_left_alone(self):
        """No cue either way: change nothing. Guessing is how a homograph fix
        becomes a second homograph bug."""
        out = _disambiguate_oxford("i've got an oxford", {"oxford"})
        assert out == {"oxford"}

    def test_it_is_a_noop_without_the_token(self):
        assert _disambiguate_oxford("navy blazer and grey trousers", {"navy"}) == {"navy"}

    def test_it_never_raises(self):
        for bad in ("", None, 3):
            assert isinstance(_disambiguate_oxford(bad, {"oxford"}), set)


class TestSelectorEndToEnd:
    def test_a_shirt_turn_no_longer_spends_the_budget_on_shoes(self):
        from services.fashion.knowledge_selector import select_knowledge

        picked = (
            select_knowledge(
                {
                    "transcript": "i have a white oxford shirt and grey trousers, what works",
                    "occasion": "gallery opening",
                }
            )
            or []
        )
        domains = [e.get("domain") for e in picked]
        assert domains, "selector returned nothing"
        assert domains.count("footwear") < len(domains), domains
