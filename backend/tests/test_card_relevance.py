"""F10 — cards on turns with no garment in play, and one identity for "the same card".

TWO DEFECTS FROM THE PHASE C READ.

(a) Run 1 carded `shoes` — illustrated with a shoe tree — during a REPAIR SOLICITATION with no
garment in play. The noun came from HER OWN QUESTION, "Top, bottom, shoes", and
`_is_interrogative` could not see it because that gate reads the whole response while the list
sits inside a repair.

(b) Run 7 suppressed `cream chinos` as a repeat while re-carding `navy polo` beside it with a
DIFFERENT image. `_is_novel` keys on the garment against recent user text; the repeat suppressor
keyed on the image URL. Two notions of one word, disagreeing inside a single turn.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.reference_card import card_identity  # noqa: E402


class TestOneIdentityForOneGarment:
    def test_a_rewording_is_the_same_card(self):
        """ "the cream chinos" and "those chinos" are one garment. A phrase-keyed memory
        re-cards on a rewording; a URL-keyed one re-cards on a different lookup result."""
        assert card_identity("the cream chinos") == card_identity("those chinos")
        assert card_identity("navy polo") == card_identity("the polo")

    def test_the_plural_does_not_split_it(self):
        assert card_identity("white sneakers") == card_identity("sneaker")

    def test_different_garments_stay_different(self):
        assert card_identity("chinos") != card_identity("polo")

    def test_the_slot_disambiguates(self):
        """Head noun alone is not enough — identity carries the slot so two garments that
        happen to share a head word are not collapsed."""
        assert "|" in card_identity("navy polo")

    def test_an_unparseable_phrase_has_no_identity(self):
        """ "" rather than a bogus key: an identity that matches everything would suppress
        every card, which is worse than showing one twice."""
        assert card_identity("") == ""
        assert card_identity("the") == ""


class TestTheSuppressorAndTheNoveltyCheckShareIt:
    def test_the_memory_carries_identities_not_only_urls(self):
        src = (Path(__file__).parent.parent / "controller" / "handlers" / "chat_handlers.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "card_identity" in code, "card memory still stores image URLs alone"

    def test_the_resolver_reads_them(self):
        src = (Path(__file__).parent.parent / "services" / "mart" / "reference_card.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "seen_identities" in code

    def test_identities_and_urls_stay_distinguishable_in_one_list(self):
        """The window is a list of strings on SessionState. Widening it to dicts would be a
        schema change across every reader for one extra field; a prefix no URL can carry keeps
        both facts in the existing shape."""
        from services.mart.reference_card import _IDENTITY_PREFIX

        assert not _IDENTITY_PREFIX.startswith("http")
        assert card_identity("navy polo") and not card_identity("navy polo").startswith("http")


class TestNoCardsWhenTheLookForbidsClaims:
    def test_the_suppression_reuses_w1_rather_than_a_fourth_notion(self):
        """`may_claim_outfit` already answers "is there a garment in play". Three private
        notions of that question have drifted in this codebase; a fourth would be the pattern
        the durability detector was rebuilt from a rule to escape."""
        src = (Path(__file__).parent.parent / "controller" / "handlers" / "chat_handlers.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "may_claim_outfit" in code
        assert "_maybe_reference_cards" in code
        assert code.index("may_claim_outfit") > code.index("async def _maybe_reference_cards")

    def test_a_none_look_state_does_not_suppress(self):
        """A text turn has no look state at all, and suppressing cards there would take the
        visual channel dark on every non-camera conversation."""
        from controller.look_state import may_claim_outfit

        # The guard is `_ls is not None and not may_claim_outfit(_ls)` — None short-circuits.
        assert may_claim_outfit(None) is True
