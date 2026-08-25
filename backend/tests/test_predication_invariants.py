"""T1/T2 (2026-08-25) — the four invariants, and the correction that has to persist.

WHY THESE ARE INVARIANTS RATHER THAN CASES. The 08-25 batch found five ownership
inversions in fourteen runs and the 08-24 report named the trigger as purchase-intent
language. It is broader than that: ownership changed before the buy question in at
least two runs, once from a negation crossing a resultative and once from a fit concern
read as a rejection. Each turn appeared to REGENERATE ownership from recent language
rather than update durable facts through explicit events.

A case-by-case fix would close the five transcripts and leave the sixth. So each
invariant below is a statement about what CANNOT happen, asserted on both extraction
paths, and each one has a live transcript behind it.

Every scenario runs against the real `observe_user_turn` and the real
`item_extractor.merge` — no stubs on the code under test. The model call itself is
replaced by its OUTPUT (validated rows), because the question here is what the state
layer does with an extraction, not whether gpt-4o-mini produced it.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.item_extractor import merge, validate
from controller.item_state import (
    NOT_OWNED,
    OWNED,
    RAISED_BY_CLOSET,
    REJECTED,
    UNKNOWN,
    ItemState,
    observe_user_turn,
    seed_from_wardrobe,
    state_summary,
)
from controller.item_state import _phrase_key as _key


def _regex(*turns):
    """Fold turns through the deterministic path. Returns {name: ItemState}."""
    states: dict = {}
    for i, t in enumerate(turns, start=1):
        observe_user_turn(states, t, turn=i)
    return {s.name: s for s in states.values()}


def _model(states, rows, utterance, turn=1):
    """Fold ONE model extraction through the merge path, as the controller does."""
    merge(states, validate(rows, turn=turn, occasion=None), turn=turn, utterance=utterance)
    return {s.name: s for s in states.values()}


# ---------------------------------------------------------------------------
# INVARIANT 1 — purchase language cannot change ownership
# ---------------------------------------------------------------------------
class TestPurchaseLanguageCannotChangeOwnership:
    """Runs edd169b0, c9c0c5f6, cebff5ce, f2549f27. In the last of these the ENTIRE
    wardrobe flipped to `to buy` in one step, on the turn the user asked what to buy."""

    def test_asking_what_to_buy_leaves_the_closet_alone(self):
        by = _regex(
            "i've got a navy blazer, grey trousers and brown loafers",
            "what would i need to buy to round that out",
        )
        for name in ("navy blazer", "grey trousers", "brown loafers"):
            assert by[name].ownership == OWNED, f"{name} lost its ownership to a buy question"
            assert not by[name].needs_purchase, f"{name} was put on the shopping list"

    def test_the_buy_question_without_a_question_mark_is_still_a_buy_question(self):
        """The `?`-guard in `_cues` covers a clause ENDING in one. People do not always
        punctuate, and the guard was the only thing standing between "i need to buy"
        and every garment in the clause."""
        by = _regex("i've got a navy blazer and grey trousers", "so what do i need to buy")
        assert by["navy blazer"].ownership == OWNED
        assert by["grey trousers"].ownership == OWNED

    def test_the_unpunctuated_buy_question_against_her_proposal(self):
        """THE LIVE `own_then_buy` RUN, and the reason this round's exit criterion is a
        live fixture rather than a suite.

            EURA: navy blazer, grey trousers, brown loafers   (he owns all three)
            USER: what would i need to buy to round that out
            ->    all three `lacks`

        Two mechanisms in one sentence. The `?`-guard in `_cues` tested for a TRAILING
        question mark and voice users do not punctuate, so `i need to buy` matched as a
        not-own cue. Then the bare-cue path resolved it against `eura_proposed_last_turn`
        via the pronoun in "that". Every unit test in this class passed while this was
        live, because the fixture that would have caught it had punctuation.
        """
        states: dict = {}
        for name in ("navy blazer", "grey trousers", "brown loafers"):
            row = ItemState(name=name, key=_key(name), ownership=OWNED, raised_by="user")
            states[row.key] = row
        observe_user_turn(
            states,
            "what would i need to buy to round that out",
            turn=2,
            eura_proposed=list(states),
        )
        assert all(st.ownership == OWNED for st in states.values()), {st.name: st.ownership for st in states.values()}

    def test_a_question_containing_i_wear_is_not_an_ownership_claim(self):
        """The same defect at the opposite polarity, found on the live `fit_concern` run.

            EURA: navy overshirt, carpenter pants, tan boots  (proposed; "if you've got them")
            USER: what do i wear under it
            ->    all three OWNED

        `_OWN_CUE_RE` carries `i wear`, the pronoun in "it" resolved the bare cue against
        her proposal, and a question about what to put on became a claim about what he
        has. Same interrogative-lead guard closes it.
        """
        states: dict = {}
        for name in ("navy overshirt", "carpenter pants", "tan boots"):
            row = ItemState(name=name, key=_key(name), raised_by="eura")
            states[row.key] = row
        observe_user_turn(states, "what do i wear under it", turn=4, eura_proposed=list(states))
        assert all(st.ownership == UNKNOWN for st in states.values()), {st.name: st.ownership for st in states.values()}

    def test_a_genuine_i_wear_statement_still_lands(self):
        """The other half — "i wear that all the time" is exactly the ownership claim
        `_OWN_CUE_RE` exists for."""
        states: dict = {}
        row = ItemState(name="navy overshirt", key=_key("navy overshirt"), raised_by="eura")
        states[row.key] = row
        observe_user_turn(states, "i wear that all the time", turn=4, eura_proposed=list(states))
        assert row.ownership == OWNED

    def test_a_genuine_denial_against_her_proposal_still_lands(self):
        """The half that must not be lost. "I don't own any of that" IS a claim about
        his closet, and a fix that silenced it would trade one inversion for another."""
        states: dict = {}
        for name in ("navy blazer", "grey trousers"):
            row = ItemState(name=name, key=_key(name), ownership=OWNED, raised_by="user")
            states[row.key] = row
        observe_user_turn(states, "i don't own any of that", turn=2, eura_proposed=list(states))
        assert all(st.ownership == NOT_OWNED for st in states.values())

    def test_a_denial_and_a_shopping_frame_in_one_clause_resolves_as_the_denial(self):
        """ "i don't own a belt, i'd need to buy one" — the belt is missing and her three
        proposals are not."""
        states: dict = {}
        for name in ("navy blazer", "grey trousers"):
            row = ItemState(name=name, key=_key(name), ownership=OWNED, raised_by="user")
            states[row.key] = row
        observe_user_turn(states, "i don't own a belt, i'd need to buy one", turn=2, eura_proposed=list(states))
        by = {st.name: st for st in states.values()}
        assert by["navy blazer"].ownership == OWNED
        assert by["belt"].ownership == NOT_OWNED

    def test_the_model_path_holds_the_same_line(self):
        states: dict = {}
        seed_from_wardrobe(states, [{"text": "navy blazer", "confidence": 0.95}])
        by = _model(
            states,
            [{"name": "navy blazer", "ownership": "not_owned", "stance": "unconsidered"}],
            "what should i buy to go with the navy blazer",
        )
        assert by["navy blazer"].ownership == OWNED, (
            "a model not_owned overturned the seeded closet on a purchase question"
        )


# ---------------------------------------------------------------------------
# INVARIANT 2 — a fit concern cannot change ownership or stance
# ---------------------------------------------------------------------------
class TestFitConcernIsNotARejection:
    """Run 8cbf7cf2: "make sure the overshirt isn't too boxy" marked the overshirt
    REJECTED. He wants the overshirt. He is telling us how to use it."""

    @pytest.mark.parametrize(
        "utterance",
        [
            "make sure the overshirt is not too boxy",
            "make sure the overshirt isn't too baggy",
            "the overshirt but not too long",
        ],
    )
    def test_a_constraint_records_fit_and_nothing_else(self, utterance):
        by = _regex("i've got a navy overshirt", utterance)
        st = by["navy overshirt"]
        assert st.stance != REJECTED, f"{utterance!r} read as a rejection"
        assert st.ownership == OWNED, f"{utterance!r} changed ownership"
        assert st.fit_concern, f"{utterance!r} recorded no fit concern at all"

    def test_a_real_complaint_still_rejects_and_now_also_names_the_attribute(self):
        """The polarity is the discriminator, and it has to cut BOTH ways or this is
        just a suppression. A bare "too tight" is a decline and a fit fact at once."""
        by = _regex("the crewneck is too casual for this")
        st = by["crewneck"]
        assert st.stance == REJECTED
        assert st.fit_concern == "casual"

    def test_the_model_path_holds_the_same_line(self):
        states: dict = {}
        observe_user_turn(states, "i've got a navy overshirt", turn=1)
        by = _model(
            states,
            [{"name": "navy overshirt", "ownership": "unknown", "stance": "unconsidered", "fit_concern": "boxy"}],
            "make sure the overshirt isn't too boxy",
            turn=2,
        )
        st = by["navy overshirt"]
        assert st.ownership == OWNED and st.stance != REJECTED and st.fit_concern == "boxy"


# ---------------------------------------------------------------------------
# INVARIANT 3 — rejecting for one outfit cannot remove it from the closet
# ---------------------------------------------------------------------------
class TestRejectionIsNotDivestment:
    def test_declining_tonight_keeps_the_garment(self):
        # The module's own defining sentence. Kept as ONE utterance rather than two
        # turns on purpose: a bare cross-turn reject resolves against what SHE proposed
        # last turn (`eura_proposed_last_turn`), which is controller state, and a
        # reject that finds no unambiguous referent deliberately records nothing. That
        # under-fire is the module's stated policy and is not what this asserts.
        by = _regex("i've got black chelseas, but i don't want to wear them tonight")
        st = by["black chelseas"]
        assert st.ownership == OWNED, "a decline emptied the closet"
        assert st.stance == REJECTED
        assert not st.needs_purchase, "she would be sent shopping for boots he owns"

    def test_a_durable_decline_is_a_preference_not_an_absence(self):
        """`general_dislike` and `stance` are two fields on purpose: one expires with
        the occasion and one is a standing fact about him. CLAUDE.md's rule is that an
        occasion request may never be inferred as a preference, which is only
        enforceable if the two are separable."""
        by = _regex("i don't wear loafers")
        st = by["loafers"]
        assert st.general_dislike is True
        assert st.ownership != NOT_OWNED, "a preference was read as an absence"


# ---------------------------------------------------------------------------
# INVARIANT 4 — a mention without an ownership phrase cannot make it missing
# ---------------------------------------------------------------------------
class TestNegationScopeStopsAtThePredication:
    """Run 4f1ed162: "I don't own a stone knit, so I'll go with cream" flipped the
    CREAM knit to `lacks`. The negation's scope crossed a resultative because
    `_CLAUSE_SPLIT_RE` split on contrastives only."""

    def test_the_resultative_ends_the_negation(self):
        by = _regex("i don't own a stone knit, so i'll go with the cream knit")
        assert by["stone knit"].ownership == NOT_OWNED
        assert by["cream knit"].ownership != NOT_OWNED, "the negation crossed the result"

    def test_the_resultative_ends_a_commitment_too(self):
        """The same boundary, backwards. Without it the acceptance at "i'll go with"
        reached back and marked the stone knit ACCEPTED — a garment he had just said in
        the same breath that he does not own."""
        by = _regex("i don't own a stone knit, so i'll go with the cream knit")
        assert by["stone knit"].stance != "accepted"

    def test_a_comma_before_a_pronoun_ends_it_as_well(self):
        """The same sentence with the conjunction dropped, which is how people speak at
        least as often."""
        by = _regex("i don't own a stone knit, i'll go with the cream knit")
        assert by["cream knit"].ownership != NOT_OWNED

    def test_divestment_stops_at_the_same_boundary(self):
        """The third leak, and the most serious: `divested_here` imports this regex, and
        durable archiving reads what it decides. "i donated the desert boots, so i will
        wear the loafers" was recording the LOAFERS as not owned — in the clause where
        he said he would wear them."""
        by = _regex("i donated the desert boots, so i will wear the loafers")
        assert by["loafers"].ownership != NOT_OWNED

    def test_the_conjunctive_scope_is_not_broken_by_any_of_this(self):
        """The rule the clause splitter exists to protect. One own-cue governs both
        garments across `and`, and an `and`-splitting version filed the tee as unknown."""
        by = _regex("i've got the dark jeans and the grey tee")
        assert by["dark jeans"].ownership == OWNED
        assert by["grey tee"].ownership == OWNED

    def test_a_list_is_not_split_into_clauses(self):
        """The comma rule requires a PRONOUN after it precisely so a list survives."""
        by = _regex("i've got the dark jeans, the grey tee and the boots")
        assert len(by) == 3
        assert all(s.ownership == OWNED for s in by.values())


# ---------------------------------------------------------------------------
# T2 — an explicit correction writes through, and survives the session
# ---------------------------------------------------------------------------
class TestCorrectionsPersist:
    """Run 0bb140be T3: the user corrects a white oxford to navy. She adapts in speech.
    The state keeps the white oxford and references it again."""

    @staticmethod
    def _seeded():
        states: dict = {}
        seed_from_wardrobe(states, [{"text": "white oxford shirt", "confidence": 0.95}])
        assert states, "the fixture's own premise failed — nothing seeded"
        return states

    def test_the_correction_lands_against_the_seeded_closet(self):
        states = self._seeded()
        by = _model(
            states,
            [
                {"name": "white oxford", "ownership": "not_owned", "stance": "unconsidered"},
                {"name": "navy oxford", "ownership": "owned", "stance": "unconsidered"},
            ],
            "i don't own a white oxford — i've got a navy one",
        )
        white = next(s for n, s in by.items() if "white" in n)
        assert white.ownership == NOT_OWNED, "the correction changed her speech and not her state"

    def test_the_corrected_garment_is_added(self):
        states = self._seeded()
        _model(
            states,
            [
                {"name": "white oxford", "ownership": "not_owned", "stance": "unconsidered"},
                {"name": "navy oxford", "ownership": "owned", "stance": "unconsidered"},
            ],
            "i don't own a white oxford — i've got a navy one",
        )
        summary = state_summary(states)
        assert any("navy" in n for n in summary["owns"]), summary

    def test_the_corrected_form_never_reaches_the_owned_line_again(self):
        """The behavioural half. `owns` is what the prompt renders as "name these
        plainly", so a stale correction is not a stored-data problem — it is her saying
        it out loud next turn."""
        states = self._seeded()
        _model(
            states,
            [
                {"name": "white oxford", "ownership": "not_owned", "stance": "unconsidered"},
                {"name": "navy oxford", "ownership": "owned", "stance": "unconsidered"},
            ],
            "i don't own a white oxford — i've got a navy one",
        )
        assert not any("white" in n for n in state_summary(states)["owns"])

    def test_a_bare_mention_still_cannot_overturn_the_closet(self):
        """The guard the correction escape had to be threaded through, still doing its
        job: a model `not_owned` with no denial and no divestment in the utterance is
        one model call against the system's own persisted record, and loses."""
        states = self._seeded()
        by = _model(
            states,
            [{"name": "white oxford", "ownership": "not_owned", "stance": "unconsidered"}],
            "what goes with the white oxford",
        )
        white = next(s for n, s in by.items() if "white" in n)
        assert white.ownership == OWNED
        assert white.raised_by == RAISED_BY_CLOSET


class TestTheAxesReachTheProjection:
    """An axis that does not render is an axis that does not exist — the model is the
    only consumer of the state block."""

    def test_every_axis_has_a_bucket(self):
        summary = state_summary({})
        for key in (
            "fit_concerns",
            "condition_issues",
            "wants_replacement",
            "wants_variant",
            "general_dislikes",
            "shopping_interest",
        ):
            assert key in summary, key

    def test_a_declined_garment_keeps_its_garment_facts(self):
        """Read before the rejection short-circuit: he can turn the boxy overshirt down
        for tonight and it is still boxy next week."""
        states: dict = {}
        observe_user_turn(states, "i've got a navy overshirt", turn=1)
        observe_user_turn(states, "make sure the overshirt is not too boxy", turn=2)
        observe_user_turn(states, "i don't want the overshirt tonight", turn=3)
        summary = state_summary(states)
        assert summary["rejected"], summary
        assert summary["fit_concerns"], "the fit fact vanished when the garment was declined"

    def test_the_block_renders_the_new_lines(self):
        from prompts.eura_coaching_system import _format_item_state_for_prompt

        states: dict = {}
        observe_user_turn(states, "i've got a navy overshirt", turn=1)
        observe_user_turn(states, "make sure the overshirt is not too boxy", turn=2)
        block = _format_item_state_for_prompt(state_summary(states))
        assert "WATCH THE FIT" in block and "boxy" in block

    def test_an_unknown_axis_renders_nothing_rather_than_an_empty_label(self):
        """A label with nothing after it reads as a fact. This file has shipped that
        bug once already, in the prior-session block."""
        from prompts.eura_coaching_system import _format_item_state_for_prompt

        states: dict = {}
        observe_user_turn(states, "i've got a navy overshirt", turn=1)
        block = _format_item_state_for_prompt(state_summary(states))
        assert "WATCH THE FIT" not in block
        assert "WORN OUT" not in block


class TestSnapshotRoundTrip:
    """A replay fixture that drops an axis replays a different conversation."""

    def test_every_axis_survives_a_round_trip(self):
        from controller.item_state import states_from_snapshot

        states: dict = {}
        observe_user_turn(states, "i've got a navy overshirt", turn=1)
        observe_user_turn(states, "make sure the overshirt is not too boxy", turn=2)
        observe_user_turn(states, "i don't wear loafers", turn=3)

        rebuilt = states_from_snapshot([s.to_dict() for s in states.values()])
        assert {k: v.fit_concern for k, v in rebuilt.items()} == {k: v.fit_concern for k, v in states.items()}
        assert {k: v.general_dislike for k, v in rebuilt.items()} == {k: v.general_dislike for k, v in states.items()}

    def test_ownership_and_stance_survive_too(self):
        from controller.item_state import states_from_snapshot

        states: dict = {}
        observe_user_turn(states, "i've got black chelseas, but i don't want them tonight", turn=1)
        rebuilt = states_from_snapshot([s.to_dict() for s in states.values()])
        one = next(iter(rebuilt.values()))
        assert one.ownership == OWNED and one.stance == REJECTED
        assert one.ownership != UNKNOWN


# ---------------------------------------------------------------------------
# THE INVARIANT THE ROUND SHOULD HAVE HAD (CD live validation, 2026-08-25)
# ---------------------------------------------------------------------------
class TestEveryAxisIsMeasured:
    """T1's exit criterion was written as "zero transitions of any row's OWNERSHIP field
    not traceable to an explicit ownership statement".

    CD's probe found a false positive on `shopping_interest` — three owned garments in an
    INVENTORY statement all marked as shopping interest — and pointed out that it could
    not fail that criterion by construction. The round separated seven axes and then
    measured one of them.

    So this is the criterion generalised: an utterance that addresses ONE axis moves that
    axis and leaves the other five alone. Four of the six are model-only
    (`condition_issue`, `wants_replacement`, `wants_variant`, `shopping_interest`) and
    had nothing but a sentence of prompt guarding them, which is why the hole was there.
    """

    AXES = (
        "fit_concern",
        "condition_issue",
        "wants_replacement",
        "wants_variant",
        "general_dislike",
        "shopping_interest",
    )

    @staticmethod
    def _row(name, **kw):
        return {"name": name, "ownership": "owned", **kw}

    def _validate(self, utterance, rows):
        from controller.item_extractor import validate

        return validate(rows, turn=1, occasion=None, utterance=utterance)

    def test_an_inventory_statement_sets_no_predicate_axis(self):
        """CD's finding 1, verbatim. He listed what he owns; he raised nothing else."""
        utterance = "all i really own is streetwear, baggy cargos, graphic tees, a couple bombers"
        rows = [
            self._row("baggy cargos", shopping_interest=True),
            self._row("graphic tees", shopping_interest=True, wants_variant="bolder"),
            self._row("couple bombers", condition_issue="worn", wants_replacement=True),
        ]
        for state in self._validate(utterance, rows):
            for axis in self.AXES:
                assert not getattr(state, axis), f"{state.name} got {axis} from an inventory statement"

    def test_the_axes_still_land_when_he_actually_raises_them(self):
        """The half that proves this is a floor against inference and not a mute button.
        One sentence, four subjects raised, four axes set."""
        utterance = "these chinos are shot, i need to buy a new pair, something slimmer"
        rows = [
            self._row(
                "chinos",
                condition_issue="worn out",
                wants_replacement=True,
                shopping_interest=True,
                wants_variant="slimmer",
            )
        ]
        state = self._validate(utterance, rows)[0]
        assert state.condition_issue and state.wants_replacement
        assert state.shopping_interest and state.wants_variant

    def test_a_fit_sentence_does_not_set_a_shopping_axis(self):
        utterance = "make sure the overshirt isn't too boxy on me"
        rows = [self._row("overshirt", fit_concern="boxy", shopping_interest=True)]
        state = self._validate(utterance, rows)[0]
        assert state.fit_concern == "boxy"
        assert not state.shopping_interest

    def test_a_caller_that_passes_no_utterance_keeps_the_old_behaviour(self):
        """The guard defaults open rather than closed. A caller that cannot supply the
        utterance must not have every axis silently zeroed — a guard that eats data when
        it is under-informed is the failure this file exists to catch, one layer up."""
        rows = [self._row("chinos", shopping_interest=True, condition_issue="worn")]
        state = self._validate("", rows)[0]
        assert state.shopping_interest and state.condition_issue


class TestAskingIsNotTelling:
    """CD's finding 2 — the mirror image of the round's headline defect.

        turn 1: she proposes a fitted tee (raised_by eura, ownership unknown)
        turn 2 user: "you tell me, what do i already have that works with it"
        turn 2 state: tee OWNED, accepted, evidence = the question verbatim

    He never said he owns a tee. He asked what he has. The evidence field recording his
    question as the grounding is the tell.

    `_INTERROGATIVE_LEAD_RE` was anchored to the clause START and this question has a
    lead-in ("you tell me,"), so the guard never fired; `already have` then matched as an
    ownership cue and the bare-cue path bound it to her proposal.
    """

    @staticmethod
    def _proposed(*names):
        states = {}
        for n in names:
            row = ItemState(name=n, key=_key(n), raised_by="eura")
            states[row.key] = row
        return states

    def test_asking_what_he_owns_does_not_make_him_own_it(self):
        states = self._proposed("fitted tee")
        observe_user_turn(
            states, "you tell me, what do i already have that works with it", turn=2, eura_proposed=list(states)
        )
        tee = next(iter(states.values()))
        assert tee.ownership != OWNED, tee.evidence

    def test_the_question_does_not_settle_the_stance_either(self):
        """ "that works" is in the clause and he is asking WHICH of his clothes work, not
        accepting one. A question settles nothing on either axis."""
        states = self._proposed("fitted tee")
        observe_user_turn(
            states, "you tell me, what do i already have that works with it", turn=2, eura_proposed=list(states)
        )
        assert next(iter(states.values())).stance != "accepted"

    @pytest.mark.parametrize("said", ["yeah i already have that", "i already have one of those"])
    def test_a_genuine_bare_ownership_claim_still_lands(self, said):
        states = self._proposed("fitted tee")
        observe_user_turn(states, said, turn=2, eura_proposed=list(states))
        assert next(iter(states.values())).ownership == OWNED

    def test_a_genuine_bare_acceptance_still_lands(self):
        states = self._proposed("fitted tee")
        observe_user_turn(states, "yeah that works", turn=2, eura_proposed=list(states))
        assert next(iter(states.values())).stance == "accepted"

    def test_a_question_about_whether_it_works_accepts_nothing(self):
        states = self._proposed("fitted tee")
        observe_user_turn(states, "does that work?", turn=2, eura_proposed=list(states))
        assert next(iter(states.values())).stance != "accepted"
