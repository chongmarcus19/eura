"""A3 — no products on an unresolved referent.

`recreate_the_look` T3 shipped five sweaters on a turn where she said, in the same breath,
"Honestly, I don't know which look you're referencing yet. You never landed on one." Retrieval
acted as though it held a valid query while she said the visual target was unresolved.

R6: that turn is the fixture, and `shop_cam_source_it` -- where the referent DOES resolve from
the observation -- is the negative one. The A0 fix that took shopping products 0 -> 5 must not
regress, which is the whole risk of this change.
"""

from __future__ import annotations

import pytest

from controller.handlers.chat_handlers import _referent_is_resolved


class TestTheVetoReadsResolutionStateNotHerWords:
    def test_recreate_the_look_t3_has_no_referent(self):
        """The motivating instance. He asks what to buy; nothing anywhere says what OF."""
        assert _referent_is_resolved("what would i need to buy") is False

    def test_a_held_read_resolves_it(self):
        """`shop_cam_source_it` -- she is looking at the thing. THE NEGATIVE FIXTURE, and the
        A0 win: this path took shopping products from zero to five and must keep working."""
        assert _referent_is_resolved("where can i get this", held_read="grey pocket tee") is True

    def test_a_garment_in_his_own_words_resolves_it(self):
        assert _referent_is_resolved("recommend me a crewneck") is True
        assert _referent_is_resolved("find me a navy field jacket under $300") is True

    def test_an_adjustment_of_a_prior_search_resolves_it(self):
        """ "cheaper" names no garment and is a perfectly good request."""
        assert _referent_is_resolved("cheaper", prior_query="broncos hoodie") is True
        assert _referent_is_resolved("in olive", prior_query="chore coat") is True

    def test_it_is_not_a_phrase_list_over_her_reply(self):
        """A detector that grepped her words for "I don't know" would be a phrase list -- the
        round's second constraint -- and would also fire on "I don't know if the boots work".
        The veto never sees her reply at all; it takes only resolution state."""
        import inspect
        import io
        import tokenize

        # GREP THE CODE, NOT THE PROSE. This guard read the raw source and so fired on a comment
        # that QUOTED the line it exists to keep out of the logic -- a guard failing on an
        # accurate description of itself. Strip comments and docstrings first: what is asserted
        # is that no phrase list is in the executable body, which is what the guard always meant.
        src = inspect.getsource(_referent_is_resolved)
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
        code = " ".join(
            t.string
            for i, t in enumerate(toks)
            if t.type != tokenize.COMMENT
            and not (
                t.type == tokenize.STRING and i and toks[i - 1].type in (tokenize.INDENT, tokenize.NEWLINE, tokenize.NL)
            )
        ).lower()
        assert "don't know" not in code
        assert "response" not in code

        # And the structural half the grep only approximated: her reply is not a parameter, so
        # the veto CANNOT be a phrase list over it however the body is later rewritten.
        params = set(inspect.signature(_referent_is_resolved).parameters)
        assert not (params & {"response", "reply", "assistant_text", "her_reply", "last_response"})


class TestItFailsOpen:
    """A vetoed search the user actually wanted is worse than a shaky one, so every ambiguous
    case resolves to True and only the fully-ungrounded turn is stopped."""

    @pytest.mark.parametrize(
        "utterance",
        [
            "find me some Sporty and Rich items",
            "skims tops",
            "just tops",
            "something like the boots you mentioned",
        ],
    )
    def test_real_requests_are_not_vetoed(self, utterance):
        assert _referent_is_resolved(utterance) is True

    def test_a_broken_extractor_does_not_veto(self, monkeypatch):
        """A missing extractor must cost the check, never the search."""
        import controller.item_state as item_state

        def _boom(*a, **k):
            raise RuntimeError("extractor down")

        monkeypatch.setattr(item_state, "extract_item_phrases", _boom)
        assert _referent_is_resolved("what would i need to buy") is True
