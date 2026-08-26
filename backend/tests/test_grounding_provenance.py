"""Goal 2 — she only claims what she knows.

THE TAXONOMY WAS ALREADY BUILT AND IT LEAKED. `ItemState.raised_by` ∈ {user, eura, closet} IS
the Known / Inferred / Proposed split the action plan proposed adding, and `speech_tier` already
fuses it with confidence and already states the rule in its own docstring: "a row EURA proposed
is never spoken as owned, however confident she feels about it." No migration was needed. This
is repair, not construction.

FOUR LAUNDERING ROUTES WERE NAMED IN THE PLAN. Two were real, and I am recording the other two
as wrong because the round's own working rule asks for it.

  ROUTE C — REAL, and the mechanism for the black-Chelsea case. `item_extractor.validate`
  stamped `raised_by="user"` on EVERY row it emitted, and `merge` re-stamped existing rows
  while exempting `closet` and not `eura`. The model cannot tell "the boots" (hers, from last
  turn) from "my boots", and nothing downstream could tell either.

  ROUTE A — REAL, and stranger than the plan describes. The bare-cue branch wrote
  `ownership = OWNED` and left `raised_by` alone, so the row was OWNED for every reader asking
  "does he have it" and `silent` for the one asking "may she say so". That is not a state the
  model means. Board Goal 2 says a bare "yeah I already have that" IS evidence, so the fix
  RECORDS the promotion rather than suppressing it.

  ROUTE B — NOT A DEFECT ON INSPECTION. `observe_user_turn` only reaches that line when a
  garment phrase was found in the clause, so he did name it; and ownership is written only on
  an explicit cue, so a question settles nothing.

  ROUTE D — NOT A DEFECT ON INSPECTION, and it is write-order dependent in the SAFE direction.
  Measured both ways below: a fold never turns `eura` into `user`. What order changes is
  whether two rows collapse into one, which `_merge_target` refuses on purpose in one
  direction ("navy blazer" after a bare "blazer" is new information). That is duplication, not
  laundering, and it is a different finding.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.item_extractor import validate
from controller.item_state import (
    OWNED,
    _touch,
    observe_user_turn,
    seed_from_wardrobe,
    state_summary,
    wardrobe_speech_tier,
)


class TestRouteCTheExtractorStopsLaunderingHerOwnProposal:
    ROWS = [{"name": "black chelsea boots", "ownership": "owned", "stance": "accepted"}]

    @pytest.mark.parametrize("said", ["yeah those work", "i like that", "sure, go with it"])
    def test_a_referent_to_her_proposal_is_not_his_statement(self, said):
        """The black-Chelsea case. He named no garment; the row came from her last turn."""
        rows = validate(self.ROWS, turn=2, occasion=None, utterance=said)
        assert [r.raised_by for r in rows] == ["eura"], said
        assert [r.speech_tier for r in rows] == ["silent"], "never spoken as owned"

    @pytest.mark.parametrize(
        "said",
        [
            "yeah i have black chelsea boots",
            "my boots are black",
            # THE UNDER-FIRE IS DELIBERATE. Any garment word from the name appearing anywhere
            # in the utterance counts, so a definite article still reads as his. Downgrading a
            # real statement would make her hedge something he plainly said, which board 13
            # forbids; leaving a genuine referent `eura` costs one hedge.
            "the boots work",
        ],
    )
    def test_a_garment_he_actually_named_is_still_his(self, said):
        rows = validate(self.ROWS, turn=2, occasion=None, utterance=said)
        assert [r.raised_by for r in rows] == ["user"], said
        assert [r.speech_tier for r in rows] == ["natural"], said

    def test_a_caller_with_no_utterance_keeps_the_old_behaviour(self):
        """The argument is optional and predates this guard. A path that cannot answer the
        question must not answer it with the harsher option."""
        rows = validate(self.ROWS, turn=2, occasion=None)
        assert [r.raised_by for r in rows] == ["user"]


class TestRouteATheBareCuePromotionIsRecorded:
    def test_a_bare_ownership_claim_marks_the_row_his(self):
        """He confirmed it, so it is his and she may say so. What must not happen is the row
        sitting OWNED and `eura` — owned for one reader, unspeakable for the other."""
        states = {}
        _touch(states, "navy blazer", turn=1, raised_by="eura", occasion=None)
        observe_user_turn(states, "yeah i already have that", turn=2, eura_proposed=["navy::blazer"])
        st = states["navy::blazer"]
        assert st.ownership == OWNED
        assert st.raised_by == "user", "the promotion is recorded, not implicit"
        assert st.evidence, "and the clause that did it is on the row"

    def test_a_bare_stance_does_not_promote_provenance(self):
        """ "yeah that works" settles nothing about who owns what."""
        states = {}
        _touch(states, "navy blazer", turn=1, raised_by="eura", occasion=None)
        observe_user_turn(states, "yeah that works", turn=2, eura_proposed=["navy::blazer"])
        assert states["navy::blazer"].raised_by == "eura"


class TestRouteDIsWriteOrderDependentInTheSafeDirection:
    """The plan called this a laundering route with no test. It is neither — but it had no
    test, so here is one, written against what it actually does."""

    def test_her_proposal_first_leaves_two_rows_and_neither_is_laundered(self):
        states = {}
        _touch(states, "chelsea boots", turn=1, raised_by="eura", occasion=None)
        _touch(states, "black chelsea boots", turn=2, raised_by="user", occasion=None)
        by_name = {st.name: st.raised_by for st in states.values()}
        assert by_name == {"chelsea boots": "eura", "black chelsea boots": "user"}

    def test_his_statement_first_folds_and_keeps_his_provenance(self):
        states = {}
        _touch(states, "black chelsea boots", turn=1, raised_by="user", occasion=None)
        _touch(states, "chelsea boots", turn=2, raised_by="eura", occasion=None)
        assert len(states) == 1
        assert next(iter(states.values())).raised_by == "user", "a fold never downgrades him"


class TestTheTwoRenderersAgreeAboutOneGarment:
    """The finding I would land first, and did. `seed_from_wardrobe` read `confidence` and
    `brand` off the wardrobe row and DROPPED `source`, so `speech_tier` had nothing to read
    but a floored number while the prompt's own wardrobe block bucketed the same garment by
    its raw source and told her to hedge it. One garment, one prompt, opposite instructions."""

    def test_the_source_survives_the_seed(self):
        states = {}
        seed_from_wardrobe(states, [{"text": "navy polo", "source": "heard", "confidence": 0.6}], turn=0)
        st = next(iter(states.values()))
        assert st.source == "heard", "the field the seed used to drop"

    def test_the_tier_a_seeded_row_gets_is_the_tier_the_prompt_renders(self):
        for source, conf in (("heard", 0.6), ("heard", 0.4), ("bought", 0.95), ("seen", 0.85)):
            states = {}
            seed_from_wardrobe(states, [{"text": "navy polo", "source": source, "confidence": conf}], turn=0)
            st = next(iter(states.values()))
            assert st.speech_tier == wardrobe_speech_tier(st.source, st.confidence), (source, conf)

    def test_a_genuinely_decayed_row_is_never_asserted(self):
        """CLAUDE.md's bottom tier: not proactively referenced, but available for matching."""
        states = {}
        seed_from_wardrobe(states, [{"text": "old parka", "source": "heard", "confidence": 0.35}], turn=0)
        st = next(iter(states.values()))
        assert st.speech_tier != "natural"


class TestTheProjectionShowsWhatThePromptSuppresses:
    def test_owns_is_split_by_how_loudly_she_may_speak_it(self):
        """`state_summary()["owns"]` is a flat list, and the harness printed only that — so a
        heard item at 0.6 read identically to a bought item at 0.95 in the artifact, which is
        the exact gap Goal 2 is about. The transcript's [STATE] line now marks each one."""
        states = {}
        seed_from_wardrobe(
            states,
            [
                {"text": "navy polo", "source": "bought", "confidence": 0.95},
                {"text": "ancient tee", "source": "heard", "confidence": 0.35},
            ],
            turn=0,
        )
        s = state_summary(states)
        assert "navy polo" in s["owns"]
        assert "tee" in s["owns_unspoken"]

    def test_the_hedge_tier_is_unreachable_from_the_closet_and_that_is_a_finding(self):
        """FOR CD, and stated as a test so it cannot be forgotten.

        `CLOSET_FLOOR` lifts any confidence in [0.5, 0.9) to 0.9, and `speech_tier` hedges
        [0.55, 0.85). The lift range strictly CONTAINS the hedge range, so no seeded row can
        ever land hedged: a closet row either asserts or is silent, and "I think you have a
        navy blazer…" — the third of CLAUDE.md's four tiers — cannot fire for a closet row at
        all. `seed_from_wardrobe` is the only writer of `confidence`, so `owns_hedged` is a
        sixth field with no live writer, of exactly the class the round wanted a standing gate
        for.

        This is a CONSEQUENCE of P1-2, not a regression from it, and it predates this round.
        Whether the four-tier discipline should survive contact with it is a product call.
        """
        states = {}
        for conf in (0.55, 0.6, 0.7, 0.8, 0.84):
            states.clear()
            seed_from_wardrobe(states, [{"text": "navy polo", "source": "heard", "confidence": conf}], turn=0)
            assert next(iter(states.values())).speech_tier == "natural", conf
        assert state_summary(states)["owns_hedged"] == []


class TestReplacementIntentBindsWithoutTheModel:
    """CD's local probe, 2026-08-26: "i'm replacing my work jacket" left
    `wants_replacement` False.

    It was MODEL-ONLY BY DESIGN — `item_extractor` documents it as one of four axes whose
    entire guard is the prompt, with no deterministic writer. So when the extractor misses
    the sentence, or falls back, the axis is lost silently and nothing downstream can tell
    that from "he never said it".

    The floor can only ADD: `item_extractor.merge` folds this axis with
    `existing.wants_replacement or row.wants_replacement`, so it cannot un-set what the model
    found. And it is first-person INTENT rather than the bare verb, because "I'd replace the
    tie with a knit" is a styling swap.
    """

    @pytest.mark.parametrize(
        "said",
        [
            "i am replacing my work jacket",
            "i'm replacing my work jacket",
            "i need to replace my work jacket",
            "i want to replace my work jacket",
            "looking to replace my work jacket",
            "my work jacket needs replacing",
            "time to replace the work jacket",
            "the work jacket is due for a new one",
        ],
    )
    def test_stated_replacement_intent_binds(self, said):
        states: dict = {}
        observe_user_turn(states, said, turn=1)
        assert any(st.wants_replacement for st in states.values()), said

    @pytest.mark.parametrize(
        "said",
        [
            # A QUESTION SETTLES NOTHING, which this inherits for free — `_cues` returns
            # before the replacement scan on an interrogative, the same rule ownership and
            # stance already follow.
            "should i replace my work jacket?",
            "do i need to replace the work jacket",
            # And an ordinary statement about the same garment is not an intent.
            "i love my work jacket",
            "my work jacket is navy",
        ],
    )
    def test_it_does_not_fire_on_a_question_or_a_plain_statement(self, said):
        states: dict = {}
        observe_user_turn(states, said, turn=1)
        assert not any(st.wants_replacement for st in states.values()), said


class TestRouteCSecondHalfTheMergeRestamp:
    """`merge` re-stamped provenance while exempting `closet` and not `eura`, so a row SHE
    proposed became `user` the moment the model emitted anything that folded onto it.

    Asserted in a commit message and never pinned by a test, which is the gap this closes. The
    incoming row's own provenance is the authority — `validate` has already decided whether HE
    named the garment — so the matrix is what matters, not any single case.
    """

    ROW = [{"name": "black chelsea boots", "ownership": "owned", "stance": "accepted"}]

    def _merged(self, existing_raised_by: str, utterance: str):
        from controller.item_extractor import merge, validate
        from controller.item_state import ItemState

        states = {
            "black:chelsea:boot": ItemState(
                name="black chelsea boots",
                key="black:chelsea:boot",
                ownership=OWNED,
                raised_by=existing_raised_by,
            )
        }
        merge(states, validate(self.ROW, turn=2, occasion=None, utterance=utterance), turn=2)
        return states["black:chelsea:boot"]

    def test_her_own_proposal_is_not_promoted_by_a_bare_confirm(self):
        """The black-Chelsea case arriving through `merge` instead of through the constructor."""
        st = self._merged("eura", "yeah those work")
        assert st.raised_by == "eura"
        assert st.speech_tier == "silent", "never spoken as owned"

    def test_a_garment_he_names_does_promote_her_proposal(self):
        """The upgrade is real evidence and must still happen — under-firing here would make
        her hedge something he plainly said."""
        st = self._merged("eura", "i have those boots")
        assert st.raised_by == "user"
        assert st.speech_tier == "natural"

    @pytest.mark.parametrize("said", ["i have those boots", "yeah those work"])
    def test_the_closet_is_never_downgraded_either_way(self, said):
        """The exemption that was already there, pinned so the new condition cannot drop it:
        a passing mention must not overwrite the closet's own knowledge of itself."""
        from controller.item_state import RAISED_BY_CLOSET

        assert self._merged(RAISED_BY_CLOSET, said).raised_by == RAISED_BY_CLOSET

    def test_an_existing_user_row_stays_his(self):
        assert self._merged("user", "yeah those work").raised_by == "user"


class TestTheFifthShapeAnInventedAdjectiveOnARealRow:
    """CD's validation wave, `celebrity_decode` f75e9257:

        T1  OWNS: a heavyweight tee                  (seeded closet)
        T2  EURA: "the consistent through-line is a RELAXED heavyweight tee"
            OWNS: relaxed heavyweight tee            <- SAME ROW, still `closet`

    Provenance held — the row never became `user`, so the four routes this round closed all
    did their job — and the NAME still took an adjective he never said, from her own prose, on
    a garment he really does own. A recap reads the name. The row is real and the adjective is
    invented, which is a different shape from any of the four.

    THE COMPONENT TEST DOES NOT CATCH IT, and that is worth pinning: "heavyweight tee" and
    "relaxed heavyweight tee" are BOTH `::tee`, because "relaxed" is neither a colour nor a
    subtype. The adjective is invisible to `_phrase_key`, which is the only thing `may_rename`
    can compare. So the rule is about who owns the words, not about which component moved.
    """

    def _rename(self, row_by: str, existing: str, incoming: str, by: str) -> list[str]:
        from controller.item_state import _touch

        states: dict = {}
        _touch(states, existing, turn=1, raised_by=row_by, occasion=None)
        _touch(states, incoming, turn=2, raised_by=by, occasion=None)
        return [st.name for st in states.values()]

    def test_her_prose_does_not_put_an_adjective_on_a_closet_row(self):
        assert self._rename("closet", "heavyweight tee", "relaxed heavyweight tee", "eura") == ["heavyweight tee"]

    def test_the_same_adjective_from_him_is_kept(self):
        """Under-firing here would be the opposite failure: he refines his own garment and she
        forgets the refinement."""
        assert self._rename("closet", "heavyweight tee", "relaxed heavyweight tee", "user") == [
            "relaxed heavyweight tee"
        ]

    def test_she_may_still_elaborate_her_own_proposal(self):
        """ "chelseas" to "black chelsea boots" on a row SHE raised is her sentence getting more
        specific, and there is no claim about him in it."""
        assert self._rename("eura", "chelseas", "black chelsea boots", "eura") == [
            "chelseas",
            "black chelsea boots",
        ]

    def test_the_component_rule_it_was_added_beside_still_holds(self):
        """S1 defect 1: a rename may add an identifying component and may never delete one."""
        from controller.item_state import _phrase_key, may_rename

        old, new = "brown flannel shirt", "heavier flannel from todd snyder"
        assert not may_rename(_phrase_key(old), old, _phrase_key(new), new)

    def test_the_key_cannot_see_the_adjective_which_is_why_the_rule_is_about_provenance(self):
        """Pinned so nobody re-derives the component test I tried first and had to throw away."""
        from controller.item_state import _phrase_key

        assert _phrase_key("heavyweight tee") == _phrase_key("relaxed heavyweight tee")


class TestTheExtractorStopsBakingArticlesIntoNames:
    """`celebrity_decode` f75e9257 filed a seeded row as "a heavyweight tee".

    The KEY was always fine — `_phrase_key` ignores articles — but a recap reads the NAME, and
    "you own a heavyweight tee, the navy blazer, an overshirt" is a list nobody wrote. It also
    decides renames: the articled form is LONGER, so it wins `may_rename` on length and the
    article sticks for the rest of the session.
    """

    @pytest.mark.parametrize(
        "emitted,expected",
        [
            ("a heavyweight tee", "heavyweight tee"),
            ("the navy blazer", "navy blazer"),
            ("an overshirt", "overshirt"),
            ("those chelsea boots", "chelsea boots"),
            # NOT an article, and the hyphen is why it is worth a case: a naive prefix strip
            # takes the "a" off "a-line" and leaves "-line skirt".
            ("a-line skirt", "a-line skirt"),
            ("thermal top", "thermal top"),
        ],
    )
    def test_the_leading_article_is_dropped_and_nothing_else_is(self, emitted, expected):
        from controller.item_extractor import validate

        rows = validate(
            [{"name": emitted, "ownership": "owned"}],
            turn=1,
            occasion=None,
            utterance=f"i have {emitted}",
        )
        assert [r.name for r in rows] == [expected]
