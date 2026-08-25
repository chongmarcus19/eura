"""The heard-item writer must not create an owned row from a divestment sentence.

THE ROOT CAUSE OF TWO LIVE FAILURES (CD durable probes 2 and 3). This writer
extracts "clothing items the user said they OWN" from the whole transcript, so "i
sold the olive vest on grailed" produced a NEW OWNED ROW named olive vest — a garment
created by the sentence saying he no longer owns it. The divestment archive then had
to clean up after it, twice, each time one duplicate shape behind the next.

Marcus opened `services/memory/` for this fix (board #21).
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.memory.conversational_entry_service import _divested_here


class TestDivestedItemsAreNotWritten:
    @pytest.mark.parametrize(
        "transcript,item",
        [
            # CD's stated test case.
            ("i donated the chore coat to goodwill two weeks ago", "chore coat"),
            # Probe 2 and probe 3, verbatim.
            ("i sold the olive vest on grailed", "olive vest"),
            (
                "heads up, i gave the quilted vest to my brother over christmas. gone for good",
                "quilted vest",
            ),
            ("i sold the corduroy overshirt at a stoop sale last month", "corduroy overshirt"),
        ],
    )
    def test_a_divested_garment_is_skipped(self, transcript, item):
        assert _divested_here(transcript, item)

    def test_a_mixed_sentence_writes_only_the_kept_garment(self):
        """CD's second stated test, and the reason this is CLAUSE-scoped rather than
        transcript-scoped. A transcript-level bail would refuse the hoodie too."""
        transcript = "i sold the vest but i am keeping the hoodie"
        assert _divested_here(transcript, "vest")
        assert not _divested_here(transcript, "hoodie")

    @pytest.mark.parametrize(
        "transcript,item",
        [
            ("i have a navy blazer and dark jeans", "navy blazer"),
            ("i just bought a grey hoodie", "grey hoodie"),
            # The near-miss guard has to hold here too: he KEPT it.
            ("i nearly gave the chore coat away but i kept it", "chore coat"),
            ("my brother gave me a good tip about that shop", "navy blazer"),
        ],
    )
    def test_ordinary_ownership_is_untouched(self, transcript, item):
        assert not _divested_here(transcript, item)

    def test_a_divestment_of_a_DIFFERENT_garment_does_not_block_this_one(self):
        """The failure mode of a careless fix: one divestment anywhere in the turn
        suppressing every item in it."""
        transcript = "i got rid of the parka. i still have the navy blazer"
        assert _divested_here(transcript, "parka")
        assert not _divested_here(transcript, "navy blazer")

    def test_it_never_raises(self):
        for transcript in ("", None, 3):
            for item in ("", None, "navy blazer"):
                assert _divested_here(transcript, item) in (True, False)

    def test_it_matches_through_the_shared_canonicalisation(self):
        """ "the chore coat" in the clause and "chore coat" from the extractor resolve
        through `_phrase_key` — the same canonicalisation the session and archive
        layers use, rather than a third string comparison."""
        assert _divested_here("i donated the denim chore coat to goodwill", "chore coat")


class TestContrastiveClauseScoping:
    """CD's final probe, and the most serious finding of the round.

        "i donated the desert boots to goodwill last month, but i am definitely
         keeping the chore coat"

    `item_extractor.merge` asked `is_divestment(utterance)` — the WHOLE sentence —
    so the cue applied to every garment the sentence named. The chore coat was
    recorded not_owned by the clause in which he said he was KEEPING it. Durable
    archiving reads that state, so the garment would have been permanently removed
    from his closet by an affirmative statement, and reversal cannot rescue it
    because the reversal utterance and the deletion utterance are the same words.

    Meanwhile the heard writer's own copy split on "and", so "i sold the vest and
    the parka" leaked the parka. Two copies of one question, two scopes, both wrong,
    in opposite directions. There is now one implementation.
    """

    _MIXED = "i donated the desert boots to goodwill last month, but i am definitely keeping the chore coat"
    _MIRROR = "i am definitely keeping the chore coat, but i donated the desert boots to goodwill"

    @pytest.mark.parametrize("transcript", [_MIXED, _MIRROR])
    def test_only_the_divested_garment_is_marked(self, transcript):
        """BOTH ORDERS. A splitter that took the first clause's polarity would pass
        the probe and fail the mirror — CD asked for this case by name."""
        from controller.item_state import divested_here

        assert divested_here(transcript, "desert boots")
        assert not divested_here(transcript, "chore coat")

    def test_a_conjunctive_divestment_covers_both_garments(self):
        """Polarity FLIPS across a contrastive conjunction and CARRIES across a
        conjunctive one. The writer's old splitter broke on "and" and leaked this."""
        from controller.item_state import divested_here

        assert divested_here("i sold the vest and the parka", "vest")
        assert divested_here("i sold the vest and the parka", "parka")

    @pytest.mark.parametrize(
        "transcript,garment,expected",
        [
            ("i donated the desert boots", "desert boots", True),
            ("i am keeping the chore coat", "chore coat", False),
        ],
    )
    def test_the_single_clause_cases(self, transcript, garment, expected):
        from controller.item_state import divested_here

        assert divested_here(transcript, garment) is expected

    def test_the_state_layer_gets_it_right_end_to_end(self):
        """The path that actually failed: the LLM merge, not the regex fallback."""
        from controller.item_extractor import merge, validate
        from controller.item_state import NOT_OWNED, OWNED, ItemState, _phrase_key

        states = {}
        for name in ("tan suede desert boots", "Taylor Stitch chore coat"):
            key = _phrase_key(name)
            states[key] = ItemState(name=name, key=key, ownership=OWNED, raised_by="closet", confidence=0.9)
        rows = validate(
            [
                {"name": "desert boots", "ownership": "not_owned", "stance": "unconsidered", "referent": ""},
                {"name": "chore coat", "ownership": "unknown", "stance": "accepted", "referent": ""},
            ],
            turn=2,
            occasion="dinner",
        )
        merge(states, rows, turn=2, utterance=self._MIXED)
        by_name = {v.name: v.ownership for v in states.values()}
        assert by_name["tan suede desert boots"] == NOT_OWNED
        assert by_name["Taylor Stitch chore coat"] == OWNED

    def test_there_is_only_one_implementation(self):
        """Three defects this round came from one question answered in two places."""
        import inspect

        from services.memory import conversational_entry_service as ces

        src = inspect.getsource(ces._divested_here)
        assert "from controller.item_state import divested_here" in src


class TestSeededBrandLandsInItsOwnColumn:
    """CD's final probe, P1. A seeded "Taylor Stitch chore coat" stored its name and
    dropped the brand, so an A.P.C. pair and a Levi's pair both key ::jeans —
    indistinguishable to coaching, and the ambiguity guard then correctly refuses to
    archive either when he divests one."""

    @pytest.mark.parametrize(
        "text,brand",
        [
            ("Taylor Stitch chore coat", "Taylor Stitch"),
            ("A.P.C. petit standard jeans", "A.P.C."),
            ("my Uniqlo oxford", "Uniqlo"),
        ],
    )
    def test_a_named_brand_is_extracted(self, text, brand):
        from eura_mcp.profiles import _seed_brand

        assert _seed_brand(text) == brand

    @pytest.mark.parametrize("text", ["navy blazer", "charcoal wool topcoat", ""])
    def test_an_unbranded_item_gets_none(self, text):
        """Inventing a brand would have Eura say "your Uniqlo blazer" about a garment
        nobody identified. The detector is grounded in the curated brand graph."""
        from eura_mcp.profiles import _seed_brand

        assert _seed_brand(text) is None

    def test_the_session_row_carries_it(self):
        from controller.item_state import seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, [{"text": "Taylor Stitch chore coat", "brand": "Taylor Stitch"}])
        assert next(iter(states.values())).brand == "Taylor Stitch"
