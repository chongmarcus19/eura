"""An acknowledgment must not fire a live product search.

BOARD #157, from the post-Phase-G validation wave, run `correction_ownership` warm-aeaf2ad8:

    EURA: What are you hunting for? Name the piece and I'll pull some options.
    USER: ok that's useful
    EURA: Wait — "that's useful" isn't a product. Did you mean you want to add a piece to the
          Friday outfit, or were you just reacting to what we worked out?

    [SHOP-QUERY] "that's useful"
    [SHOP] count 5 · all_image True · all_url True

Five cards with buy links shipped on that turn — Gramicci cargos, FB County sweatpants, a BRUNT
work pant, a $225 ANIÁN field coat and a tank three-pack — every one with an image, every one
renderable in the sidecar.

THE JUDGMENT ALREADY EXISTED AND RAN AFTER THE SEARCH. Her own speech names the defect in the same
turn. The fix is ordering, not vocabulary: the veto now sits inside `_is_searchable`, which is in
front of all three shop call sites.

WHY IT IS A CLOSED CLASS AND NOT A GARMENT LIST. `_is_searchable` replaced a `has_garment_noun`
gate that deflected "some Sporty and Rich items", "skims tops" and "just tops" — real requests the
engine answers well. A vocabulary can only reject language it has not met yet. This rejects a
small enumerable set of utterances that are assessments OF HER, and only when the WHOLE utterance
is one.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.chat_handlers import _is_a_reaction, _is_searchable  # noqa: E402


class TestAnAcknowledgmentProducesNoSearch:
    @pytest.mark.parametrize(
        "utterance",
        [
            "ok that's useful",  # the wave's utterance, verbatim
            "that's useful",  # the query as extracted, which is what reached the engine
            "that helps",
            "that's really helpful",
            "makes sense",
            "good to know",
            "got it",
            "fair enough",
            "that's great",
            "i see",
            "ok cool thanks",  # politeness with no core: `thanks` alone was already filtered
            "nice",
        ],
    )
    def test_it_is_not_searchable(self, utterance):
        assert not _is_searchable(utterance)


class TestARealRequestStillSearches:
    """The regression this guard could cause is worse than the one it fixes, so it is tested
    harder. Every string here is either from the board's own list of wrongly-deflected prod
    requests, or a reaction with a request attached."""

    @pytest.mark.parametrize(
        "utterance",
        [
            "chelsea boots",
            "just tops",
            "some Sporty and Rich items",
            "skims tops",
            "a field coat",
            "mens overshirt",
            "boots",
            "what would i need to buy",
            # A reaction with a request attached is a REQUEST. Whole-utterance anchoring is what
            # makes this work, and it is the case that decides the anchoring.
            "that's useful, find me a field coat",
            # `useful` as an ordinary adjective must survive — the veto is not a word ban.
            "something useful for winter",
            "a useful jacket",
        ],
    )
    def test_it_is_still_searchable(self, utterance):
        assert _is_searchable(utterance)


class TestTheVetoNeverCostsATurn:
    def test_an_empty_utterance_is_not_a_reaction(self):
        """With the core optional the pattern matches "", and answering True there would move an
        empty query out of the filler floor that owns it."""
        assert not _is_a_reaction("")

    @pytest.mark.parametrize("bad", [None, 7, [], {}])
    def test_it_never_raises(self, bad):
        assert _is_a_reaction(bad) is False
