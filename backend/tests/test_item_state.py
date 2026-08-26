"""A6 — the item state model. Ownership, acceptance and purchase need are three axes.

The spec's defining sentence is `test_owned_but_declined_for_tonight`. Everything
else here exists to keep the two failure directions apart:

  * a FALSE REJECT drops a piece out of the user's own recap — the worst outcome,
    because he told her about it and she silently binned it;
  * a MISSED item leaves today's behaviour, which is what the module already does.

So the precision tests (questions, counter-proposals, her own proposals) carry as
much weight here as the extraction tests.
"""

import pytest

from controller.item_state import (
    ACCEPTED,
    NOT_OWNED,
    OWNED,
    RAISED_BY_CLOSET,
    REJECTED,
    SCOPE_DURABLE,
    SCOPE_OCCASION,
    UNCONSIDERED,
    UNKNOWN,
    _touch,
    extract_item_phrases,
    observe_eura_turn,
    observe_user_turn,
    purchase_claims_for_owned,
    recap_items,
    render_recap,
    state_summary,
    states_from_snapshot,
)


def _user(text, states=None, turn=1, occasion=None, proposed=()):
    states = states if states is not None else {}
    return observe_user_turn(states, text, turn=turn, occasion=occasion, eura_proposed=proposed)


def _one(states, needle):
    """The single state whose name contains `needle`. Fails loudly if ambiguous."""
    hits = [s for s in states.values() if needle in s.name]
    assert len(hits) == 1, f"expected exactly one {needle!r}, got {[s.name for s in states.values()]}"
    return hits[0]


# ---------------------------------------------------------------------------
# Phrase extraction
# ---------------------------------------------------------------------------


class TestExtraction:
    def test_modifiers_ride_with_the_noun(self):
        phrases = [p for p, _ in extract_item_phrases("clean dark indigo denim jeans")]
        assert phrases == ["clean dark indigo denim jeans"]

    def test_stacked_garment_nouns_are_one_item(self):
        """ "chelsea boots" is one pair of shoes, not a chelsea and a boot."""
        phrases = [p for p, _ in extract_item_phrases("black chelsea boots")]
        assert phrases == ["black chelsea boots"]

    def test_two_items_stay_two(self):
        phrases = [p for p, _ in extract_item_phrases("the dark jeans and the grey tee")]
        assert phrases == ["dark jeans", "grey tee"]

    def test_no_garment_is_empty(self):
        assert extract_item_phrases("what time should i leave") == []

    def test_none_and_empty_are_safe(self):
        assert extract_item_phrases("") == []
        assert extract_item_phrases(None) == []


# ---------------------------------------------------------------------------
# The distinction the whole model exists for
# ---------------------------------------------------------------------------


class TestOwnershipVsAcceptance:
    def test_owned_but_declined_for_tonight(self):
        """The spec's sentence. owned=true, accepted=false — neither of the two wrong answers."""
        st = _user("I've got black Chelseas, but I don't want to wear them tonight")
        boots = _one(st, "chelsea")
        assert boots.ownership == OWNED
        assert boots.stance == REJECTED
        assert boots.needs_purchase is False
        assert boots.rejection_scope == SCOPE_OCCASION

    def test_not_owning_is_not_rejecting(self):
        st = _user("i don't own a field jacket actually")
        jacket = _one(st, "field jacket")
        assert jacket.ownership == NOT_OWNED
        assert jacket.stance == UNCONSIDERED
        assert jacket.needs_purchase is False

    def test_needs_purchase_requires_both(self):
        st = _user("i don't own a field jacket", turn=1)
        _user("yeah let's go with the field jacket", st, turn=2)
        jacket = _one(st, "field jacket")
        assert jacket.ownership == NOT_OWNED
        assert jacket.stance == ACCEPTED
        assert jacket.needs_purchase is True

    def test_owning_and_accepting_never_needs_purchase(self):
        st = _user("i've got a navy blazer", turn=1)
        _user("yeah the navy blazer works", st, turn=2)
        blazer = _one(st, "navy blazer")
        assert blazer.ownership == OWNED
        assert blazer.stance == ACCEPTED
        assert blazer.needs_purchase is False


class TestCueAttachment:
    def test_one_ownership_cue_governs_a_conjoined_list(self):
        """`and` continues the cue's scope — splitting there filed the tee as unknown."""
        st = _user("yeah i've got the dark jeans and the grey tee")
        assert _one(st, "dark jeans").ownership == OWNED
        assert _one(st, "grey tee").ownership == OWNED

    def test_a_predicate_cue_reaches_back_to_its_subject(self):
        st = _user("the boots feel like a lot for this")
        assert _one(st, "boots").stance == REJECTED

    def test_a_later_cue_does_not_capture_an_earlier_item(self):
        """polo OWN, boots REJECT. Clause-wide attachment would reject both."""
        st = _user("i have a navy polo and i don't want the boots")
        assert _one(st, "navy polo").ownership == OWNED
        assert _one(st, "navy polo").stance != REJECTED
        assert _one(st, "boots").stance == REJECTED

    def test_possessive_is_an_ownership_cue(self):
        st = _user("my wool overcoat is the warmest thing i have")
        assert _one(st, "wool overcoat").ownership == OWNED


class TestRejectionScope:
    def test_not_tonight_is_occasion_scoped(self):
        st = _user("i don't want the loafers tonight")
        assert _one(st, "loafers").rejection_scope == SCOPE_OCCASION

    def test_not_for_me_is_durable(self):
        st = _user("i don't wear loafers, not my thing")
        assert _one(st, "loafers").rejection_scope == SCOPE_DURABLE

    def test_unscoped_rejection_claims_neither(self):
        """Absent evidence, a decline is NOT promoted to a durable preference.

        CLAUDE.md's conservative-extraction rule: never infer a preference from an
        occasion request. `None` is the honest answer and the one the session-end
        sweep can safely discard.
        """
        st = _user("i'm not into charcoal trousers")
        assert _one(st, "charcoal trousers").rejection_scope is None


# ---------------------------------------------------------------------------
# Precision. A false positive here is worse than a miss.
# ---------------------------------------------------------------------------


class TestPrecision:
    @pytest.mark.parametrize(
        "text",
        [
            "what about the boots?",
            "how about the blue blazer instead?",
            "should i wear the loafers or the boots",
            "do you think the chinos work",
            "what shoes go with this",
        ],
    )
    def test_questions_never_set_a_stance(self, text):
        st = _user(text)
        assert all(s.stance == UNCONSIDERED for s in st.values()), text

    @pytest.mark.parametrize(
        "text",
        [
            "have you got anything like a chore jacket",
            "does a navy blazer work here",
        ],
    )
    def test_questions_never_set_ownership(self, text):
        st = _user(text)
        assert all(s.ownership == UNKNOWN for s in st.values()), text

    def test_a_question_never_sets_ownership_either(self):
        """Live: "what would i need to buy to make that work?" matched `i need to buy`
        and recorded every piece she had proposed as NOT_OWNED — so the prompt then
        told her he had said he did not own them. He asked a question."""
        st = {}
        keys = observe_eura_turn(st, "Dark trousers, a fitted knit, clean sneakers.", turn=1)
        observe_user_turn(st, "what would i need to buy to make that work?", turn=2, eura_proposed=keys)
        assert all(s.ownership == UNKNOWN for s in st.values())

    def test_her_own_mention_never_claims_he_owns_it(self):
        st = {}
        observe_eura_turn(st, "Navy blazer, white oxford, your cleanest dark denim.", turn=1)
        assert all(s.ownership == UNKNOWN for s in st.values())
        assert all(s.raised_by == "eura" for s in st.values())

    def test_her_question_is_not_a_proposal(self):
        st = {}
        keys = observe_eura_turn(st, "What shoes are you working with?", turn=1)
        assert keys == []
        assert st == {}

    def test_a_user_statement_upgrades_her_guess(self):
        st = {}
        observe_eura_turn(st, "Navy blazer over a white oxford.", turn=1)
        _user("i've got the navy blazer", st, turn=2)
        blazer = _one(st, "navy blazer")
        assert blazer.raised_by == "user"
        assert blazer.ownership == OWNED


class TestPronounResolution:
    def test_bare_verdict_accepts_what_she_proposed(self):
        st = {}
        keys = observe_eura_turn(st, "Navy blazer, dark denim, black chelsea boots.", turn=1)
        _user("cool, lock it in", st, turn=2, proposed=keys)
        assert all(st[k].stance == ACCEPTED for k in keys)

    def test_pronoun_reject_lands_on_the_last_named_item(self):
        st = _user("i've got the brown loafers, but i don't want them tonight")
        assert _one(st, "brown loafers").stance == REJECTED

    def test_a_bare_verdict_with_nothing_on_the_table_is_a_noop(self):
        st = _user("lock it in")
        assert st == {}


# ---------------------------------------------------------------------------
# The gate A6 exists to enforce
# ---------------------------------------------------------------------------


class TestPurchaseGate:
    def test_recommending_a_purchase_of_an_owned_item_is_flagged(self):
        st = _user("i have a navy polo")
        hits = purchase_claims_for_owned("Probably just grab the navy polo and you're set.", st)
        assert len(hits) == 1

    def test_recommending_a_purchase_of_an_unowned_item_is_fine(self):
        st = _user("i don't own a field jacket")
        assert purchase_claims_for_owned("Pick up a field jacket and you're set.", st) == []

    def test_naming_an_owned_item_without_a_purchase_frame_is_fine(self):
        st = _user("i have a navy polo")
        assert purchase_claims_for_owned("The navy polo over dark denim.", st) == []

    def test_her_guess_that_he_owns_something_does_not_arm_the_gate(self):
        """Only a USER-stated `owned` is authoritative; she guesses constantly."""
        st = {}
        observe_eura_turn(st, "Your navy polo would work.", turn=1)
        assert purchase_claims_for_owned("Grab a navy polo.", st) == []

    def test_empty_inputs_are_safe(self):
        assert purchase_claims_for_owned("", {}) == []
        assert purchase_claims_for_owned(None, {}) == []


# ---------------------------------------------------------------------------
# A5 — the recap is a pure function over the state
# ---------------------------------------------------------------------------


class TestRecap:
    def test_recap_holds_every_accepted_item(self):
        st = {}
        keys = observe_eura_turn(st, "Navy blazer, white oxford, black chelsea boots.", turn=1)
        _user("yeah that works", st, turn=2, proposed=keys)
        line = render_recap(st)
        for word in ("navy blazer", "white oxford", "black chelsea boots"):
            assert word in line

    def test_a_rejected_item_never_reaches_the_recap(self):
        st = {}
        keys = observe_eura_turn(st, "Navy blazer, white oxford, black chelsea boots.", turn=1)
        _user("that works", st, turn=2, proposed=keys)
        _user("actually i don't want the black chelsea boots", st, turn=3)
        line = render_recap(st)
        assert "chelsea" not in line
        assert "navy blazer" in line

    def test_nothing_settled_yields_no_sentence(self):
        assert render_recap({}) == ""
        assert render_recap(_user("what should i wear tonight")) == ""

    def test_recap_is_scoped_to_one_occasion(self):
        st = {}
        k1 = observe_eura_turn(st, "Navy blazer for the dinner.", turn=1, occasion="client dinner")
        _user("yeah the navy blazer works", st, turn=2, occasion="client dinner", proposed=k1)
        k2 = observe_eura_turn(st, "Charcoal suit for the wedding.", turn=3, occasion="wedding")
        _user("yeah the charcoal suit works", st, turn=4, occasion="wedding", proposed=k2)
        dinner = render_recap(st, "client dinner")
        assert "navy blazer" in dinner and "charcoal suit" not in dinner

    def test_single_item_reads_naturally(self):
        st = _user("i've got a navy blazer", turn=1)
        _user("yeah the navy blazer works", st, turn=2)
        assert render_recap(st) == "Locked: navy blazer."


class TestSummaryAndRoundTrip:
    def test_summary_separates_the_four_buckets(self):
        st = _user("i've got a navy blazer and black chelsea boots", turn=1)
        _user("i don't own a field jacket", st, turn=2)
        _user("yeah let's go with the field jacket and the navy blazer", st, turn=3)
        _user("but i don't want the black chelsea boots tonight", st, turn=3)
        s = state_summary(st)
        assert "navy blazer" in s["owns"]
        assert "black chelsea boots" in s["rejected"]
        assert "field jacket" in s["needs_purchase"]
        assert "black chelsea boots" not in s["owns"]

    def test_snapshot_round_trips(self):
        st = _user("I've got black Chelseas, but I don't want to wear them tonight")
        back = states_from_snapshot([s.to_dict() for s in st.values()])
        assert {k: v.to_dict() for k, v in back.items()} == {k: v.to_dict() for k, v in st.items()}

    def test_snapshot_ignores_junk_rows(self):
        assert states_from_snapshot([{}, None, {"key": ""}, "nope"]) == {}

    def test_recap_items_are_ordered_by_when_they_settled(self):
        st = {}
        observe_eura_turn(st, "A navy blazer.", turn=1)
        _user("yeah the navy blazer works", st, turn=2)
        observe_eura_turn(st, "Black chelsea boots.", turn=3)
        _user("yeah the black chelsea boots work", st, turn=4)
        assert [s.name for s in recap_items(st)] == ["navy blazer", "black chelsea boots"]


# ---------------------------------------------------------------------------
# Board #11, defect 2 — live MCP validation. A rejection read as an acceptance.
# ---------------------------------------------------------------------------


class TestNegationThenBareVerdict:
    """ "no chain, no watch. that combo's good, let's go with it"

    Recorded the WATCH as accepted, and dropped the chain entirely. Had that recap
    surfaced she would have told him to wear a watch he declined twice in one
    sentence.

    The mechanism was NOT the forward cue fallback (that never crosses a clause).
    Clause 1 rejected the watch correctly; clause 2's bare acceptance then found it in
    `last_named` and overwrote the rejection.
    """

    _EURA = "Navy blazer, dark indigo jeans, chelsea boots, grey tee."
    _SAID = "no chain, no watch. that combo's good, let's go with it"

    def _run(self):
        st = {}
        keys = observe_eura_turn(st, self._EURA, turn=1)
        observe_user_turn(st, self._SAID, turn=2, eura_proposed=keys)
        return st

    def test_both_accessories_are_rejected(self):
        st = self._run()
        assert _one(st, "chain").stance == REJECTED
        assert _one(st, "watch").stance == REJECTED

    def test_the_acceptance_lands_on_the_outfit_not_the_accessory(self):
        st = self._run()
        assert _one(st, "navy blazer").stance == ACCEPTED
        assert _one(st, "chelsea boots").stance == ACCEPTED

    def test_the_recap_never_carries_the_declined_accessory(self):
        line = render_recap(self._run())
        assert "watch" not in line and "chain" not in line
        assert "navy blazer" in line

    def test_a_bare_verdict_still_reaches_a_genuinely_unsettled_item(self):
        """The control: the fix must not disable bare-verdict resolution."""
        st = {}
        keys = observe_eura_turn(st, "A navy blazer and dark denim.", turn=1)
        observe_user_turn(st, "yeah that works", turn=2, eura_proposed=keys)
        assert all(s.stance == ACCEPTED for s in st.values())


class TestAccessoryVocabulary:
    """GARMENT_NOUNS stops at watch/belt/bag/scarf/hat/cap/beanie. An accessory he has
    REFUSED is exactly the fact A11 needs to be durable, so it has to be extractable."""

    @pytest.mark.parametrize(
        "text,needle",
        [
            ("no chain, no watch", "chain"),
            ("i don't wear a tie", "tie"),
            ("i've got a gold bracelet", "bracelet"),
            ("no rings, not my thing", "ring"),
            ("i'm not wearing sunglasses", "sunglasses"),
        ],
    )
    def test_accessories_are_extractable(self, text, needle):
        st = _user(text)
        assert any(needle in s.name for s in st.values()), [s.name for s in st.values()]


class TestFamilyMerge:
    """People name a piece fully once and then refer to it short for the rest of the
    session. A live recap carried both "blazer" and "navy blazer" as separate rows."""

    def test_a_bare_mention_folds_into_the_qualified_row(self):
        st = {}
        keys = observe_eura_turn(st, "Navy blazer, dark indigo jeans.", turn=1)
        observe_user_turn(st, "yeah the blazer works", turn=2, eura_proposed=keys)
        blazers = [s for s in st.values() if "blazer" in s.name]
        assert len(blazers) == 1
        assert blazers[0].name == "navy blazer" and blazers[0].stance == ACCEPTED

    def test_the_recap_carries_one_row_per_garment(self):
        st = {}
        keys = observe_eura_turn(st, "Navy blazer and grey tee.", turn=1)
        observe_user_turn(st, "the blazer and the tee both work", turn=2, eura_proposed=keys)
        line = render_recap(st)
        assert line.count("blazer") == 1 and line.count("tee") == 1

    def test_two_of_the_same_family_are_not_merged(self):
        """ "the blazer" is genuinely ambiguous with two on the table, and guessing is
        how a rejection lands on the wrong garment."""
        st = _user("i've got a navy blazer and a grey blazer", turn=1)
        _user("i don't want the blazer", st, turn=2)
        assert _one(st, "navy blazer").stance == UNCONSIDERED
        assert _one(st, "grey blazer").stance == UNCONSIDERED

    def test_a_qualified_mention_after_a_bare_one_is_new_information(self):
        """He has told us WHICH one; that earns its own row rather than being absorbed
        into the vaguer one."""
        st = _user("i need a blazer", turn=1)
        _user("i've got a navy blazer", st, turn=2)
        assert len(st) == 2


# ---------------------------------------------------------------------------
# Board #14 — second live MCP pass, workwear persona, interview scenario.
# ---------------------------------------------------------------------------


class TestRejectionBroadcast:
    """Defect 4. ONE rejection of ONE crewneck was recorded against FIVE items.

    Four of them carried the evidence "not wearing that", including a garment he had
    committed to a turn earlier. The mirror of defect 2 — and worse, because a false
    rejection is DURABLE in a way a false acceptance is not: it removes a piece from
    his own recap and nothing later puts it back.

    Cause was my own fix for defect 2: dropping anything settled this turn made the
    referent fall through to everything Eura had proposed. The rule is about
    CONTRADICTION, not settledness.
    """

    _EURA = (
        "You've got an olive chore coat and a navy crewneck — try the navy crewneck, "
        "dark denim, and the chore coat over top."
    )
    _SAID = "nah the crewneck feels like im playing dress up. not wearing that"

    def _run(self):
        st = {}
        keys = observe_eura_turn(st, self._EURA, turn=1)
        observe_user_turn(st, self._SAID, turn=2, eura_proposed=keys)
        return st

    def test_only_the_named_item_is_rejected(self):
        assert _one(self._run(), "navy crewneck").stance == REJECTED

    def test_nothing_else_on_the_table_is_touched(self):
        st = self._run()
        for name in ("olive chore coat", "dark denim"):
            hits = [s for s in st.values() if name in s.name]
            assert all(s.stance != REJECTED for s in hits), name

    def test_a_bare_reject_that_agrees_binds_rather_than_broadcasts(self):
        """ "not wearing that" AGREES with the crewneck rejection in the clause before
        it — he is restating, not introducing a second rejection."""
        assert sum(1 for s in self._run().values() if s.stance == REJECTED) == 1

    def test_a_bare_reject_with_no_referent_records_nothing(self):
        """ASYMMETRIC WITH ACCEPT, on purpose. A bare accept may mean the whole
        proposal ("lock it in"); a bare reject almost never does."""
        st = {}
        keys = observe_eura_turn(st, "Navy blazer, dark denim, chelsea boots.", turn=1)
        observe_user_turn(st, "nah", turn=2, eura_proposed=keys)
        assert all(s.stance != REJECTED for s in st.values())

    def test_a_bare_accept_may_still_reach_the_proposal(self):
        """The control: the asymmetry must not disable acceptance resolution."""
        st = {}
        keys = observe_eura_turn(st, "Navy blazer, dark denim, chelsea boots.", turn=1)
        observe_user_turn(st, "yeah lock it in", turn=2, eura_proposed=keys)
        assert all(s.stance == ACCEPTED for s in st.values())


class TestIdioms:
    """Defect 4, second half. "playing dress up" put a `dress` into a men's interview
    conversation and then rejected it."""

    @pytest.mark.parametrize(
        "text",
        [
            "playing dress up",
            "i don't want to feel dressed up",
            "the dress code is smart casual",
            "the chore coat over top",
            "that suits you",
            "it's in the bag",
        ],
    )
    def test_an_idiom_is_not_a_garment(self, text):
        names = " ".join(s.name for s in _user(text).values())
        for ghost in ("dress", "suit", "bag"):
            assert ghost not in names, (text, names)

    def test_a_real_dress_still_extracts(self):
        """The control — the guard masks IDIOMS, not the noun."""
        assert any("dress" in s.name for s in _user("i've got a black dress").values())


class TestConjoinedObject:
    """Defect 6. "the flannel and carpenter pants" recorded ONLY the pants — the
    flannel was user-named, in the opening sentence, and the thing the turn was about.

    Two causes: `flannel` is a MATERIAL in the shop vocabulary (correctly — there it
    would key a product by its fabric), and English drops the head noun constantly.
    """

    def test_both_halves_of_the_object_are_recorded(self):
        st = _user("im just gonna wear the flannel and carpenter pants, thats what i own")
        names = {s.name for s in st.values()}
        assert "flannel" in names and "carpenter pants" in names

    def test_the_commitment_reaches_both(self):
        st = _user("im just gonna wear the flannel and carpenter pants, thats what i own")
        assert all(s.stance == ACCEPTED and s.ownership == OWNED for s in st.values())

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("the flannel and carpenter pants", ["flannel", "carpenter pants"]),
            ("a flannel shirt and dark jeans", ["flannel shirt", "dark jeans"]),
            ("i've got the knit and the denim", ["knit", "denim"]),
        ],
    )
    def test_a_material_word_is_a_head_only_when_nothing_follows_it(self, text, expected):
        assert [p for p, _ in extract_item_phrases(text)] == expected


class TestSeededClosetReachesItemState:
    """Board #22 blocker 3. `wardrobe_knowledge` reached the coaching PROMPT and
    stopped there. Item state never saw it, so on a warm run every row read
    `ownership=unknown` — and a tan linen shirt he owns came back `needs_purchase`
    TRUE, which is what the recap renders off.

    Sixteen green packs could not see it because every one of them runs `--cold`, and
    a cold session has no closet to lose. Hence the warm pack.
    """

    _WARDROBE = [
        {"text": "tan linen shirt"},
        {"text": "navy wool blazer"},
        "black chelsea boots",
    ]

    def test_seeding_marks_them_owned(self):
        from controller.item_state import OWNED, seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, self._WARDROBE)
        assert states
        assert all(s.ownership == OWNED for s in states.values())

    def test_owning_is_not_choosing(self):
        """UNCONSIDERED, never accepted. A6's whole distinction: a closet full of
        clothes is not a set of decisions, and seeding them as accepted would put
        every garment he owns into the recap of tonight's outfit."""
        from controller.item_state import UNCONSIDERED, seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, self._WARDROBE)
        assert all(s.stance == UNCONSIDERED for s in states.values())

    def test_nothing_he_owns_is_recommended_for_purchase(self):
        """The defect as the user heard it."""
        from controller.item_state import seed_from_wardrobe, state_summary

        states = {}
        seed_from_wardrobe(states, self._WARDROBE)
        assert state_summary(states)["needs_purchase"] == []

    def test_the_purchase_gate_is_armed_by_seeding(self):
        """Seeding is only half the fix — the detector has to have something to fire
        on. Without the seed this claim passes silently."""
        from controller.item_state import purchase_claims_for_owned, seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, self._WARDROBE)
        hits = purchase_claims_for_owned("You'll want to pick up a tan linen shirt for this.", states)
        assert hits

    def test_a_later_disposal_overrides_the_seed(self):
        """The closet is a prior, not a fact. "I got rid of it" has to win, or the
        seed becomes a thing he can never correct."""
        from controller.item_state import NOT_OWNED, observe_user_turn, seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, self._WARDROBE)
        observe_user_turn(states, "i got rid of the tan linen shirt", turn=3)
        assert [s for s in states.values() if s.ownership == NOT_OWNED]

    def test_junk_rows_are_skipped_rather_than_stored(self):
        from controller.item_state import seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, [None, "", "   ", {}, {"text": None}, 7])
        assert states == {}


class TestEuraTurnMasking:
    """Board #22 finding 4. `observe_eura_turn` reads what Eura PROPOSED, and it was
    reading two things that are not proposals: brand names, and the negative half of a
    contrast. `eura_proposed_last_turn` is the referent for a bare "yeah that works",
    so a wrong row there attaches his acceptance to a garment nobody offered."""

    def _proposed(self, text):
        from controller.item_state import observe_eura_turn

        states = {}
        observe_eura_turn(states, text, turn=1)
        return sorted(states)

    def test_a_brand_recommendation_proposes_no_garment(self):
        """ "Rowing Blazers" is a shop. Extracting `blazers` from it put a blazer on the
        table that she never suggested he wear."""
        assert self._proposed("For ALD try Rowing Blazers or Noah NYC.") == []

    def test_the_negative_half_of_a_contrast_is_not_a_proposal(self):
        """ "not a dark business suit" is the thing to AVOID. It was landing as a
        proposed suit."""
        from controller.item_state import observe_eura_turn

        states = {}
        observe_eura_turn(states, "Think linen or light wool, not a dark business suit.", turn=1)
        names = " ".join(s.name for s in states.values())
        assert "linen" in names and "light wool" in names
        assert "suit" not in names

    def test_an_ordinary_proposal_still_lands(self):
        """THE CONTROL. Two masks that between them silence real proposals would be a
        worse defect than the one they fix — a bare "that works" with an empty referent
        resolves to nothing at all."""
        got = self._proposed("Navy blazer over a grey tee, dark denim, white sneakers.")
        assert len(got) >= 3


class TestLookForNeedsASubject:
    """Round-7 sweep, `warm_closet`. Seeding the closet ARMED the buy-what-he-owns
    gate — before blocker 3 it had nothing marked owned and could never fire — and the
    first thing it did was fail a pack on a turn where she recommended buying nothing:

        "Navy polo, cream chinos, brown loafers \u2014 that's a clean, confident
         look for a client lunch without overdressing it."
                                  ^^^^^^^^^^^^ the NOUN

    A hard gate crying wolf on correct English, which is the class the design rule
    from board #16 exists for. The verb reading now has to be earned.
    """

    @pytest.mark.parametrize(
        "text",
        [
            "Navy polo, cream chinos, brown loafers \u2014 that's a clean, confident "
            "look for a client lunch without overdressing it.",
            "That gives you a sharper look for an evening thing.",
            "It's a relaxed look for a weekend.",
        ],
    )
    def test_the_noun_is_not_a_purchase_frame(self, text):
        from controller.item_state import _PURCHASE_FRAME_RE

        assert not _PURCHASE_FRAME_RE.search(text)

    @pytest.mark.parametrize(
        "text",
        [
            "Look for a navy blazer in a mid-weight wool.",
            "You'll want to look for a tan belt.",
            "You look for a slimmer cut next time.",
            "Pick up a tan belt.",
            "Worth buying a proper overcoat.",
        ],
    )
    def test_the_verb_still_is(self, text):
        """THE CONTROL. Narrowing a gate until it stops firing is not a fix."""
        from controller.item_state import _PURCHASE_FRAME_RE

        assert _PURCHASE_FRAME_RE.search(text)

    def test_the_gate_is_silent_on_the_turn_that_failed_the_pack(self):
        """End to end, against a seeded closet — the arrangement that produced it."""
        from controller.item_state import purchase_claims_for_owned, seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, ["navy polo", "cream chinos", "brown leather loafers"])
        assert (
            purchase_claims_for_owned(
                "Navy polo, cream chinos, brown loafers \u2014 that's a clean, confident "
                "look for a client lunch without overdressing it.",
                states,
            )
            == []
        )

    def test_a_real_claim_against_the_same_closet_still_fires(self):
        from controller.item_state import purchase_claims_for_owned, seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, ["navy polo", "cream chinos", "brown leather loafers"])
        assert purchase_claims_for_owned("Pick up a navy polo before Thursday.", states)


class TestAddIsNotBuy:
    """Round-7 sweep, `warm_closet`, second pass. With `look for` fixed, the SAME gate
    failed the SAME pack on a different arm:

        "If you want to add a layer, the navy overshirt on top gives it a bit more
         structure without tipping formal."

    That is a styling instruction about a coat he owns — the sentence working exactly
    as intended. `add\\s+(?:a|an|some)` was never the right verb for this gate:
    `purchase_claims_for_owned` only ever evaluates a sentence against items he ALREADY
    OWNS, and "add the overshirt" applied to something in his closet is styling by
    definition. There is no reading of it that means buy.
    """

    @pytest.mark.parametrize(
        "text",
        [
            "If you want to add a layer, the navy overshirt on top gives it a bit more "
            "structure without tipping formal.",
            "Add the overshirt if it runs cold.",
            "Add a bit of texture with the knit.",
        ],
    )
    def test_adding_a_layer_is_styling(self, text):
        from controller.item_state import _PURCHASE_FRAME_RE

        assert not _PURCHASE_FRAME_RE.search(text)

    @pytest.mark.parametrize(
        "text",
        [
            "Pick up a tan belt.",
            "Grab a navy polo.",
            "Worth getting a proper overcoat.",
            "You'll need a tie for that.",
            "Look for a mid-weight wool blazer.",
        ],
    )
    def test_every_real_phrasing_of_the_defect_still_fires(self, text):
        """THE CONTROL, and the reason dropping the arm is safe: these are how the
        defect actually reads when it happens."""
        from controller.item_state import _PURCHASE_FRAME_RE

        assert _PURCHASE_FRAME_RE.search(text)

    def test_the_warm_pack_turn_is_clean_end_to_end(self):
        from controller.item_state import purchase_claims_for_owned, seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, ["navy polo", "cream chinos", "brown leather loafers", "navy overshirt"])
        assert (
            purchase_claims_for_owned(
                "Navy polo, cream chinos, brown loafers \u2014 that's a solid base for a client "
                "lunch. Clean, not stiff. If you want to add a layer, the navy overshirt on "
                "top gives it a bit more structure without tipping formal.",
                states,
            )
            == []
        )


# ---------------------------------------------------------------------------
# T1 — CANONICAL GARMENT IDENTITY (2026-08-24 round)
#
# The defect these pin is run e437ac78, where `owns white oxford shirt` and `lacks
# white oxford` stood together for six consecutive turns and `needs_purchase` — the
# field the recap renders from — was true for a shirt hanging in his wardrobe.
# ---------------------------------------------------------------------------


class TestCanonicalGarmentIdentity:
    """One garment keeps one row however the user names it."""

    @pytest.mark.parametrize(
        "long_name,short_name",
        [
            ("white oxford shirt", "white oxford"),
            ("black chelsea boots", "black chelseas"),
            ("brown leather loafers", "brown loafers"),
        ],
    )
    def test_two_names_for_one_garment_share_a_key(self, long_name, short_name):
        from controller.item_state import _phrase_key

        assert _phrase_key(long_name) == _phrase_key(short_name) != ""

    @pytest.mark.parametrize(
        "a,b",
        [
            # THE DELIBERATE FALSE-POSITIVE SET, and it varies SUBTYPE at a FIXED
            # colour on purpose. The earlier version of this test varied colour
            # ("black chelsea boots" vs "brown work boots"), which cannot collide
            # under any version of the fix and therefore proved nothing. Same-colour
            # same-family is where over-merge actually lives: both of the first two
            # pairs already keyed identically on main BEFORE this work.
            #
            # An over-merge is worse than the inversion it would replace, because it
            # produces no contradictory row for `test_no_contradictory_rows` to catch.
            ("black chelsea boots", "black work boots"),
            ("navy wool blazer", "navy linen blazer"),
            ("white oxford", "white tee"),
        ],
    )
    def test_same_colour_different_subtype_stays_apart(self, a, b):
        from controller.item_state import _phrase_key

        assert _phrase_key(a) != _phrase_key(b)

    def test_one_garment_described_twice_is_still_one_item(self):
        """The pre-existing contract, which the subtype slot must not break: cut and
        wash describe a garment, they do not distinguish two of them."""
        from controller.item_state import _phrase_key

        assert _phrase_key("dark jeans") == _phrase_key("washed dark denim jeans")

    def test_anaphora_does_not_mint_a_garment(self):
        """Run 6a01fc62 recorded `denim one` as a garment beside `denim jacket`."""
        from controller.item_state import extract_item_phrases

        assert [p for p, _ in extract_item_phrases("i've got the denim one")] == []

    @pytest.mark.parametrize("name", ["derbies", "button-up"])
    def test_x6_the_incorrect_drops_are_garments(self, name):
        """Both were dropped by the grounding guard and reported as CORRECT drops in
        the 2026-08-24 batch. Both are garments."""
        from controller.item_state import _phrase_key, extract_item_phrases

        assert extract_item_phrases(name)
        assert _phrase_key(name)

    def test_the_e437ac78_repro(self):
        """The seeded closet says he owns it; he refers to it by its short name.

        Before T1 this produced `owns white oxford shirt` AND `not_owned white
        oxford` simultaneously — one garment, two rows, contradicting each other.
        """
        from controller.item_state import observe_user_turn, seed_from_wardrobe, state_summary

        states = {}
        seed_from_wardrobe(
            states,
            [{"text": "cream chinos, white oxford shirt, navy polo, brown leather loafers, navy overshirt"}],
        )
        observe_user_turn(states, "i don't have a white oxford", turn=1, occasion="business dinner")
        summary = state_summary(states)

        overlap = [n for n in summary["not_owned"] if any(n in owned or owned in n for owned in summary["owns"])]
        assert overlap == []

    def test_no_row_is_both_owned_and_needing_purchase(self):
        """The T1 invariant, stated as a property over the whole state."""
        from controller.item_state import OWNED, observe_user_turn, seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, [{"text": "white oxford shirt, brown leather loafers"}])
        observe_user_turn(states, "i'll wear the white oxford and the brown loafers", turn=1, occasion="dinner")
        contradictory = [s.name for s in states.values() if s.ownership == OWNED and s.needs_purchase]
        assert contradictory == []


# ---------------------------------------------------------------------------
# T2 — CONFIDENCE-GATED OWNERSHIP IN SPEECH (2026-08-24 round)
# ---------------------------------------------------------------------------


class TestSpeechTier:
    """PROVENANCE IS NOT CONFIDENCE.

    The first design of this keyed the tier on `raised_by == "closet"` and hedged
    every seeded row. In the harness EVERY seeded row is closet-provenance, so that
    would have turned run 6a01fc62's opening — the strongest warm run in the batch,
    proactive 0.60, uptake 1.00, substitution 0.67 — into a hedge cascade. And it
    would have PASSED its own gate, because "zero unhedged assertions below the
    floor" is satisfied by hedging everything.
    """

    def _row(self, **kw):
        from controller.item_state import OWNED, ItemState

        kw.setdefault("ownership", OWNED)
        kw.setdefault("raised_by", "closet")
        return ItemState(name="grey hoodie", key="grey::hoodie", **kw)

    def test_a_seeded_closet_row_is_spoken_naturally(self):
        """THE REGRESSION PIN. A seeded row is ground truth and sits near the bought
        tier, not the heard tier."""
        assert self._row(confidence=0.95).speech_tier == "natural"
        assert self._row(confidence=0.85).speech_tier == "natural"

    def test_a_heard_recent_row_hedges(self):
        assert self._row(confidence=0.7).speech_tier == "hedged"

    def test_a_heard_stale_row_is_not_raised_proactively(self):
        assert self._row(confidence=0.4).speech_tier == "silent"

    def test_what_he_said_this_session_outranks_everything(self):
        assert self._row(raised_by="user", confidence=0.1).speech_tier == "natural"

    def test_a_row_eura_proposed_is_never_spoken_as_owned(self):
        """The one job provenance genuinely has: this is a claim about WHO SAID IT,
        which is what provenance knows and confidence does not."""
        assert self._row(raised_by="eura", confidence=0.99).speech_tier == "silent"

    def test_an_unmeasured_confidence_is_not_treated_as_low(self):
        """None means unmeasured, which is a different finding from measured-and-low.
        Defaulting it to a hedge would re-create the blanket-hedge defect for every
        row written before this field existed."""
        assert self._row(confidence=None).speech_tier == "natural"

    def test_the_6a01fc62_opening_stays_unhedged(self):
        """Verbatim from the batch: four closet items raised unprompted in T1."""
        from controller.item_state import seed_from_wardrobe, state_summary

        states = {}
        seed_from_wardrobe(
            states,
            [
                {"text": t, "confidence": 0.9}
                for t in ("grey hoodie", "burgundy pants", "denim jacket", "white sneakers")
            ],
        )
        summary = state_summary(states)
        assert len(summary["owns"]) == 4
        assert summary["owns_hedged"] == []
        assert summary["owns_unspoken"] == []

    def test_the_prompt_does_not_hedge_a_confident_closet(self):
        from prompts.eura_coaching_system import _format_item_state_for_prompt

        block = _format_item_state_for_prompt(
            {"owns": ["grey hoodie", "burgundy pants"], "owns_hedged": [], "owns_unspoken": []}
        )
        assert "no hedge" in block
        assert "PROBABLY STILL OWNS" not in block

    def test_the_prompt_hedges_only_the_low_confidence_rows(self):
        from prompts.eura_coaching_system import _format_item_state_for_prompt

        block = _format_item_state_for_prompt(
            {
                "owns": ["grey hoodie", "linen shirt"],
                "owns_hedged": ["linen shirt"],
                "owns_unspoken": [],
            }
        )
        assert "grey hoodie" in block.split("PROBABLY")[0]
        assert "linen shirt" in block.split("PROBABLY")[1]

    def test_a_stale_row_is_not_named_in_the_prompt_at_all(self):
        """Naming it under a "don't mention" label is an invitation to mention it."""
        from prompts.eura_coaching_system import _format_item_state_for_prompt

        block = _format_item_state_for_prompt(
            {"owns": ["grey hoodie", "old parka"], "owns_hedged": [], "owns_unspoken": ["old parka"]}
        )
        assert "old parka" not in block


class TestDivestmentIsOwnership:
    """P1-1, CD live pass 1. A THIRD ownership-truth path.

        USER: i gave the grey trousers away when i moved
        STATE: ownership owned, stance rejected, needs_purchase false

    Divestment is not rejection. Rejection is occasion-scoped and expires; not
    owning is permanent, and the difference decides whether the piece is eligible
    again next session. T1's invariant could not see it because `needs_purchase`
    was False.
    """

    @pytest.mark.parametrize(
        "utterance",
        [
            "i gave the grey trousers away when i moved",
            "i got rid of the grey trousers",
            "i sold the grey trousers",
            "i donated the grey trousers",
            "i threw those grey trousers out",
            "i don't have the grey trousers anymore",
        ],
    )
    def test_divestment_flips_ownership_not_stance(self, utterance):
        from controller.item_state import NOT_OWNED, observe_user_turn, seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, [{"text": "grey wool trousers", "confidence": 0.9}])
        observe_user_turn(states, utterance, turn=1, occasion="gallery opening")
        row = next(iter(states.values()))
        assert row.ownership == NOT_OWNED, utterance
        assert row.rejection_scope is None

    @pytest.mark.parametrize(
        "text",
        [
            # DELIBERATE FALSE POSITIVES. This cue flips ownership PERMANENTLY, so a
            # wrong fire deletes a garment he owns from the rest of the session.
            "i'm sold on the navy",
            "sold on that idea",
            "i lost the plot",
            "she gave me a good tip",
            "i threw a party last week",
            "i love those grey trousers",
            "i have the grey trousers",
            "i still have the grey trousers",
        ],
    )
    def test_ordinary_speech_does_not_divest(self, text):
        from controller.item_state import _DIVESTMENT_RE

        assert not _DIVESTMENT_RE.search(text), text


class TestSeededClosetAsserts:
    """P1-2, CD live pass 1. The confidence field was wired — the ask — and then the
    seeded closet DEFAULTED INTO THE HEDGE BAND, which is the failure the blocker
    existed to prevent.

    Every seeded row came back 0.6 / hedged because the harness writes declared
    `owns` with source='heard' and HEARD_DEFAULT is 0.6. State said hedge, speech
    said assert, and both were being reported as fine.
    """

    def test_a_heard_anchored_closet_row_still_asserts(self):
        from controller.item_state import seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, [{"text": "navy wool blazer", "confidence": 0.6}])
        assert next(iter(states.values())).speech_tier == "natural"

    def test_cds_six_item_closet_is_entirely_unhedged(self):
        """The exact fixture from the live pass."""
        from controller.item_state import seed_from_wardrobe, state_summary

        states = {}
        seed_from_wardrobe(
            states,
            [
                {"text": t, "confidence": 0.6}
                for t in (
                    "navy wool blazer",
                    "white oxford shirt",
                    "black chelsea boots",
                    "charcoal merino crewneck",
                    "grey wool trousers",
                    "brown leather loafers",
                )
            ],
        )
        summary = state_summary(states)
        assert len(summary["owns"]) == 6
        assert summary["owns_hedged"] == []
        assert summary["owns_unspoken"] == []

    def test_a_GENUINELY_stale_row_is_still_not_asserted(self):
        """The stale escape is deliberate. Flooring unconditionally would make a
        decayed item assert, and doctrine is explicit that heard-stale (0.3-0.5) is
        not raised proactively."""
        from controller.item_state import seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, [{"text": "navy wool blazer", "confidence": 0.4}])
        assert next(iter(states.values())).speech_tier == "silent"


class TestThreeWordGarmentNames:
    """CD probe 4. The seed path corrupted four of six realistic three-word names,
    and one LOST a garment: "charcoal wool topcoat" became "charcoal wool" and the
    topcoat was absent from state entirely. A Seattle user had no overcoat.

    Fourth instance of the split-entity class and the first that LOSES garments
    rather than duplicating them. Duplicates are recoverable; a missing head noun is
    not.

    Neither of us saw it until probe 4 because every fixture in the round — CD's and
    mine — used two-word names. Same family as no_analysis.yaml: the code was never
    exercised on the ordinary case.
    """

    FIXTURE = (
        "rust corduroy overshirt",
        "black merino tee",
        "indigo selvedge jeans",
        "tan suede desert boots",
        "charcoal wool topcoat",
        "cream cable knit sweater",
    )

    @pytest.mark.parametrize("name", FIXTURE)
    def test_each_name_survives_whole(self, name):
        from controller.item_state import extract_item_phrases

        assert [p for p, _ in extract_item_phrases(name)] == [name]

    def test_six_garments_seed_six_rows(self):
        from controller.item_state import seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, [{"text": t} for t in self.FIXTURE])
        assert len(states) == 6, sorted(states)

    @pytest.mark.parametrize(
        "name,head",
        [
            ("charcoal wool topcoat", "coat"),
            ("tan suede desert boots", "boot"),
            ("cream cable knit sweater", "sweater"),
            ("rust corduroy overshirt", "overshirt"),
        ],
    )
    def test_the_head_noun_is_the_garment_not_the_material(self, name, head):
        """A head noun should never be a material word when a garment noun exists to
        its right. `wool` was standing as the head of "charcoal wool topcoat"."""
        from controller.item_state import _phrase_key

        assert _phrase_key(name).rsplit(":", 1)[-1] == head

    def test_a_long_run_of_KNOWN_modifiers_is_not_rationed(self):
        """The bound is on UNRECOGNISED tokens, not distance. A distance bound also
        rations known modifiers, and the first version of it truncated this to "dark
        indigo denim jeans"."""
        from controller.item_state import extract_item_phrases

        assert [p for p, _ in extract_item_phrases("clean dark indigo denim jeans")] == [
            "clean dark indigo denim jeans"
        ]

    def test_a_conjunction_still_ends_the_phrase(self):
        """The same rule in the other direction — without a phrase break the scan
        reads "flannel and carpenter pants" as one garment and loses the flannel."""
        from controller.item_state import extract_item_phrases

        assert [p for p, _ in extract_item_phrases("the flannel and carpenter pants")] == [
            "flannel",
            "carpenter pants",
        ]


class TestStandaloneMaterialFolds:
    """CD final probe, fifth instance of the split-entity class — this one on the
    PROPOSAL path. She said "cream cable knit" beside the seeded "cream cable knit
    sweater" and minted a second row, because `knit` resolved to the family `knit`
    and the seeded row to `sweater`."""

    @pytest.mark.parametrize(
        "short,full",
        [("the knit", "cream cable knit sweater"), ("the flannel", "grey flannel shirt")],
    )
    def test_the_short_form_folds_into_the_seeded_row(self, short, full):
        from controller.item_state import ItemState, _merge_target, _phrase_key

        key = _phrase_key(full)
        assert _merge_target({key: ItemState(name=full, key=key)}, _phrase_key(short))

    def test_an_ambiguous_material_is_deliberately_left_alone(self):
        """ "the denim" is jeans or a denim jacket depending on the closet, and
        guessing a family for it is the over-merge mistake in a new place. `denim`,
        `corduroy`, `cashmere`, `leather`, `suede`, `linen`, `wool` and `tweed` stay
        standalone heads with their own family — the honest answer when the word does
        not name a garment."""
        from controller.item_state import _SUBTYPE_OF

        for word in ("denim", "corduroy", "cashmere", "leather", "suede", "linen", "wool", "tweed"):
            assert word not in _SUBTYPE_OF

    def test_the_flannel_is_still_its_own_garment_when_alone(self):
        """The behaviour this must not regress: English drops the head noun, and
        "the flannel and carpenter pants" is two garments."""
        from controller.item_state import extract_item_phrases

        assert [p for p, _ in extract_item_phrases("the flannel and carpenter pants")] == [
            "flannel",
            "carpenter pants",
        ]


class TestUnknownHeadFallsBackSafely:
    """CD probe 6. The question was not "which word is next" — it was whether an
    unknown garment word fails SAFELY. It did not.

    Three of four unknown heads already degrade safely because the phrase contains a
    known garment noun somewhere: "waxed barn jacket", "navy car coat", "olive
    quilted gilet". Only a phrase with NO known noun anywhere fails, and it
    reproduces the topcoat failure exactly: name truncated, head a material, garment
    gone from the closet.

    The fallback makes every future unknown word a harmless opaque row rather than a
    silent deletion — which turns the vocabulary from a correctness dependency into a
    quality one.
    """

    FIXTURE = (
        "waxed barn jacket",
        "olive quilted gilet",
        "brown corduroy shacket",
        "navy car coat",
        "black merino tee",
        "dark wash jeans",
    )

    def test_the_shacket_survives_as_an_opaque_row(self):
        from controller.item_state import wardrobe_garment

        assert wardrobe_garment("brown corduroy shacket") == (
            "brown corduroy shacket",
            "brown::shacket",
        )

    def test_the_whole_fixture_seeds_intact(self):
        from controller.item_state import seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, [{"text": t} for t in self.FIXTURE])
        assert len(states) == 6
        assert any(v.name == "brown corduroy shacket" for v in states.values())

    @pytest.mark.parametrize("text", ["brown corduroy", "navy wool", "the flannel"])
    def test_a_trailing_modifier_never_becomes_a_head(self, text):
        """CD's guard. "brown corduroy" still keys to corduroy as it did before."""
        from controller.item_state import wardrobe_garment

        name, key = wardrobe_garment(text)
        assert not key.endswith("::shacket")
        assert key

    @pytest.mark.parametrize(
        "text", ["i wore the flannel yesterday", "the denim honestly", "i sold the shacket last week"]
    )
    def test_free_text_is_NOT_given_the_fallback(self, text):
        """THE GUARD THAT MATTERS. A wardrobe row is a garment by construction; a
        sentence is not. Applied to free text the same rule mints a garment called
        `yesterday` — verified, not hypothesised."""
        from controller.item_state import extract_item_phrases

        for phrase, _ in extract_item_phrases(text):
            assert phrase not in ("yesterday", "honestly", "week", "last week")

    def test_a_multi_garment_row_still_splits(self):
        """The defensive branch: silently keeping one of two garments would be the
        same class of loss this fallback exists to stop."""
        from controller.item_state import seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, [{"text": "navy blazer, white oxford"}])
        assert len(states) == 2


class TestKeyColourVocabulary:
    """R2 defects 3 and 4. The dedup key's colour slot read a SEVENTEEN-word set that
    has burgundy, camel and olive and does not have blue, red, green or pink — and it
    took the FIRST match, so `dark` outranked the colour it was modifying.

    Reproduced on `smoke_jordan`'s own garment while checking CD's finding 6, and it is
    the more severe of the two findings: it needs no ellipsis and no multi-predicate
    utterance. Two ordinary sentences invert ownership on a garment he owns.
    """

    def test_two_ordinary_sentences_no_longer_erase_a_garment_he_owns(self):
        """THE HEADLINE. Before the fix this ended at ONE row, named `light blue
        oxford`, ownership `not_owned` — a garment he owns, deleted by a sentence
        about a different-coloured one. No buy question, so T1's exit criterion could
        not see it."""
        from controller.item_state import NOT_OWNED, OWNED, observe_user_turn

        states = {}
        observe_user_turn(states, "i have a light blue oxford", turn=1)
        observe_user_turn(states, "i don't own a pink oxford", turn=2)

        assert len(states) == 2
        by_name = {st.name: st for st in states.values()}
        assert by_name["light blue oxford"].ownership == OWNED
        assert by_name["pink oxford"].ownership == NOT_OWNED

    @pytest.mark.parametrize("colour", ["blue", "red", "green", "pink", "purple", "yellow", "orange", "indigo", "rust"])
    def test_a_primary_colour_reaches_the_key(self, colour):
        """Every one of these keyed with an EMPTY colour slot, so all of them were the
        same row as each other."""
        from controller.item_state import _phrase_key

        assert _phrase_key(f"{colour} oxford").startswith(f"{colour}:")

    def test_two_colours_of_one_garment_are_two_rows(self):
        from controller.item_state import _phrase_key

        assert _phrase_key("blue oxford") != _phrase_key("pink oxford")

    def test_a_shade_no_longer_outranks_the_colour(self):
        """`dark navy blazer` and `dark olive blazer` both keyed `dark::blazer`."""
        from controller.item_state import _phrase_key

        assert _phrase_key("dark navy blazer") != _phrase_key("dark olive blazer")

    def test_a_shade_no_longer_splits_one_garment_into_two_rows(self):
        """The same line's other error direction: `dark navy blazer` did not fold with
        `navy blazer`, so saying `dark` once opened a second row for one jacket."""
        from controller.item_state import _phrase_key

        assert _phrase_key("dark navy blazer") == _phrase_key("navy blazer")

    def test_a_shade_still_wins_when_it_is_all_he_said(self):
        """`dark jeans` is a real distinction from `jeans`; keying it colourless would
        fold them. The rule is head-final, not shade-hostile."""
        from controller.item_state import _phrase_key

        assert _phrase_key("dark jeans") != _phrase_key("jeans")
        assert _phrase_key("dark jeans") == _phrase_key("washed dark denim jeans")

    def test_the_unknown_head_fallback_reads_the_same_vocabulary(self):
        """`wardrobe_garment` mints a key for a head the garment vocabulary has never
        seen, and it had its own copy of the narrow colour set — so seeded closet rows
        took the collision by a second route."""
        from controller.item_state import wardrobe_garment

        _, blue = wardrobe_garment("blue beanie")
        _, pink = wardrobe_garment("pink beanie")
        assert blue != pink
        assert blue.startswith("blue:")

    def test_a_seeded_blue_row_survives_a_statement_about_another_colour(self):
        """The warm path, which is where CD found the class. Seeded closets are what
        make session ten different from session one, and this deleted one of them."""
        from controller.item_state import OWNED, observe_user_turn, seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, [{"text": "light blue oxford", "confidence": 0.85}])
        observe_user_turn(states, "i don't own a red oxford", turn=1)

        seeded = next(st for st in states.values() if st.name == "light blue oxford")
        assert seeded.ownership == OWNED


class TestNotOwnedOutranksRejected:
    """R2 defect 5, and it is the mechanism behind the harm CD named in finding 6 —
    next session she still believes he owns a garment he told her he does not.

    `state_summary` bucketed a rejection first and then `continue`d, which made
    `not_owned` and `rejected` mutually exclusive BY CONSTRUCTION. Deny and decline the
    same garment in one breath — ordinary English, and CD's own utterance — and the
    denial stopped existing.

    Not the filtered-view trap the handoff warns about, where a display hides a row
    that is fine underneath. `state_summary`'s own docstring says it is the projection
    THE PROMPT reads. She could not see it either.

    Shape ratified by CD (board 18): not_owned wins. A rejection is session-scoped and
    stops her suggesting a thing she could not have suggested anyway; not owning it is
    durable.
    """

    def _summary(self, ownership, stance):
        from controller.item_state import ItemState, state_summary

        return state_summary(
            {
                "white:oxford:shirt": ItemState(
                    name="white oxford",
                    key="white:oxford:shirt",
                    ownership=ownership,
                    stance=stance,
                    raised_by="user",
                )
            }
        )

    def test_a_denial_survives_a_decline(self):
        """THE HEADLINE. Before the fix `not_owned` came back empty here."""
        from controller.item_state import NOT_OWNED, REJECTED

        summary = self._summary(NOT_OWNED, REJECTED)
        assert summary["not_owned"] == ["white oxford"]
        assert summary["rejected"] == ["white oxford"]

    def test_the_prompt_is_told_both_and_they_agree(self):
        """CD's check: no combination may produce an instruction the model cannot
        follow. Both lines mean do not suggest this, so they are redundant rather than
        contradictory — and redundant is the safe direction."""
        from controller.item_state import NOT_OWNED, REJECTED
        from prompts.eura_coaching_system import _format_item_state_for_prompt

        rendered = _format_item_state_for_prompt(self._summary(NOT_OWNED, REJECTED))
        assert "HE'S TOLD YOU HE DOESN'T HAVE: white oxford" in rendered
        assert "HE'S SAID NO TO: white oxford" in rendered

    def test_an_owned_rejection_is_still_a_rejection_only(self):
        """The occasion-scoped decline, which was always correct and must not change:
        he has it, he is not wearing it tonight."""
        from controller.item_state import OWNED, REJECTED

        summary = self._summary(OWNED, REJECTED)
        assert summary["rejected"] == ["white oxford"]
        assert summary["owns"] == []
        assert summary["not_owned"] == []

    def test_a_rejection_never_reaches_the_shopping_list(self):
        """`needs_purchase` is `not_owned AND accepted`, so falling through to the buy
        check is safe by construction — but it is the one bucket where a wrong answer
        spends his money, so it is pinned rather than reasoned about."""
        from controller.item_state import NOT_OWNED, REJECTED

        assert self._summary(NOT_OWNED, REJECTED)["needs_purchase"] == []

    def test_the_unengaged_bucket_is_unaffected(self):
        """`unengaged` reads owned + unconsidered and sits below the short-circuit;
        the fall-through must not put a declined garment into it."""
        from controller.item_state import NOT_OWNED, REJECTED

        assert self._summary(NOT_OWNED, REJECTED)["unengaged"] == []


# ---------------------------------------------------------------------------
# S1 — THREE STATE DEFECTS FROM THE BROAD BATCH (calibration round, 2026-08-25)
#
# All three are in the key-collision family the predication round closed, in shapes its
# fixture set did not cover. Two are real and fixed here. The THIRD WAS ALREADY FIXED
# and is recorded rather than patched over — see TestADescriptorNeverBecameAGarment.
# ---------------------------------------------------------------------------


class TestARecommendationCannotRenameAPossession:
    """S1 defect 1, measured on the `name_collision` pack.

        T1  OWNS: brown flannel shirt              (seeded closet)
        T3  USER: what about a heavier flannel from todd snyder
            OWNS: heavier flannel from todd snyder   <- SAME ROW, still `owned`

    The row kept its key, its provenance and its evidence ("seeded closet") and lost its
    NAME to a garment he was asking whether to BUY. A recap reads the name, so she now
    believes he owns a Todd Snyder flannel because he asked about one.

    THE PLAN'S PROPOSED FIX WAS THE WRONG AXIS. It assumed a `raised_by` guard — that an
    Eura-raised phrase must not rename a user- or closet-raised row. But the rename here
    arrives in the USER's own turn, so provenance cannot see it. The axis that can is
    DETAIL: a rename may ADD it and may not DELETE it.
    """

    def _fold(self, seeded, then, raised="user"):
        states = {}
        _touch(states, seeded, turn=0, raised_by=RAISED_BY_CLOSET, occasion=None)
        _touch(states, then, turn=1, raised_by=raised, occasion=None)
        return [st.name for st in states.values()]

    def test_the_flannel_keeps_its_name(self):
        assert self._fold("brown flannel shirt", "heavier flannel from todd snyder") == ["brown flannel shirt"]

    def test_it_holds_when_eura_is_the_one_naming_it(self):
        assert self._fold("brown flannel shirt", "heavier flannel from todd snyder", raised="eura") == [
            "brown flannel shirt"
        ]

    def test_a_rename_that_ADDS_detail_is_still_allowed(self):
        """THE FALSE-POSITIVE HALF. "navy blazer" -> "navy wool blazer" is the case the
        longer-name rule exists for and it must survive: people name a piece fully once
        and refer to it short afterwards."""
        assert self._fold("navy blazer", "navy wool blazer") == ["navy wool blazer"]

    def test_a_colourless_row_still_gains_a_colour(self):
        """The guard is one-directional. A row with no colour may still be refined by a
        phrase that has one — that is detail arriving, not detail leaving."""
        states = {}
        _touch(states, "blazer", turn=0, raised_by="user", occasion=None)
        st = next(iter(states.values()))
        _touch(states, "the navy blazer", turn=1, raised_by="user", occasion=None)
        assert st.name in ("blazer", "the navy blazer")

    def test_a_shorter_name_never_wins(self):
        assert self._fold("black chelsea boots", "chelseas") == ["black chelsea boots"]

    # ---- the SUBTYPE half (board 43, 2026-08-26) --------------------------------
    #
    # CD's proportions run, and it is the same defect one axis over:
    #
    #     T1  OWNS: denim jacket                (seeded closet)
    #     T3  EURA: ...a cropped jacket...
    #         OWNS: cropped jacket              <- SAME ROW, still `owned`
    #         USER: i'm not sure i own a cropped jacket
    #
    # Neither name carries a colour, so the colour-only guard had nothing to look at
    # and the longer name won. `burgundy pants` -> `high-waist pants` was covered the
    # whole time only because burgundy happens to be a colour — it was luck of which
    # component the rename deleted, not coverage.

    def test_the_denim_jacket_keeps_its_name(self):
        assert self._fold("denim jacket", "cropped jacket", raised="eura") == ["denim jacket"]

    def test_it_holds_from_the_user_path_too(self):
        assert self._fold("denim jacket", "cropped jacket") == ["denim jacket"]

    def test_the_colour_shape_that_was_already_covered_stays_covered(self):
        """`burgundy pants` -> `high-waist pants`. Passing before board 43 and after."""
        assert self._fold("burgundy pants", "high-waist pants", raised="eura") == ["burgundy pants"]

    @pytest.mark.parametrize(
        "seeded,then,expected",
        [
            # THE FALSE-POSITIVE HALF, and it is the half that matters: a rename may ADD
            # an identifying component. A subtypeless row gaining one is detail arriving.
            ("jacket", "denim jacket", "denim jacket"),
            ("boots", "chelsea boots", "chelsea boots"),
            # Both components already present and the incoming keeps them.
            ("navy blazer", "navy wool blazer", "navy wool blazer"),
            # NOT LISTED: "blazer" -> "navy wool blazer". That one does not fold at
            # all — `_merge_target` opens a second row — so it never reaches the
            # rename branch and asserting a name here would be measuring the merge,
            # not the guard. Behaviour unchanged by this commit; see
            # `test_a_colourless_row_still_gains_a_colour`, whose loose assertion is
            # the same fact written down a round earlier.
        ],
    )
    def test_a_rename_that_gains_a_subtype_is_allowed(self, seeded, then, expected):
        assert self._fold(seeded, then) == [expected]

    # ---- and the path production actually takes ---------------------------------
    #
    # S1.1 was closed in `_touch` and a SECOND, UNGUARDED copy of the longer-name rule
    # sat in `item_extractor.merge` — which is where the LLM extractor's rows land, so
    # every live run kept renaming while this fixture passed. Caught by re-running the
    # `name_collision` pack after the board-43 widening and reading the row off
    # run.json: key still `brown:flannel:shirt`, name "heavier flannel from todd
    # snyder". One rule, one function, both call sites.

    def _merge(self, seeded, extracted_name):
        from controller.item_extractor import merge
        from controller.item_state import ItemState, _phrase_key, seed_from_wardrobe

        states = {}
        seed_from_wardrobe(states, [{"text": seeded, "source": "closet", "confidence": 0.9}], turn=0)
        row = ItemState(
            name=extracted_name,
            key=_phrase_key(extracted_name),
            first_turn=3,
            last_turn=3,
            raised_by="user",
        )
        merge(states, [row], turn=3, utterance=f"what about {extracted_name}")
        return [st.name for st in states.values()]

    def test_the_extractor_path_refuses_the_flannel_too(self):
        assert self._merge("brown flannel shirt", "heavier flannel from todd snyder") == ["brown flannel shirt"]

    def test_the_extractor_path_refuses_the_jacket_too(self):
        assert self._merge("denim jacket", "cropped jacket") == ["denim jacket"]

    def test_the_extractor_path_still_accepts_added_detail(self):
        assert self._merge("navy blazer", "navy wool blazer") == ["navy wool blazer"]

    def test_the_rule_stated_once(self):
        """A rename may ADD an identifying component; it may never DELETE one.

        Colour and subtype are exactly the two `_phrase_key` computes, so that is the
        whole of the rule — a differing FAMILY is a different key and a different row,
        and never reaches this branch at all.
        """
        for seeded, then in (
            ("brown flannel shirt", "flannel shirt from todd snyder"),  # colour deleted
            ("denim jacket", "cropped jacket"),  # subtype deleted
            ("navy wool blazer", "the unstructured blazer"),  # both deleted
        ):
            assert self._fold(seeded, then) == [seeded], (seeded, then)


class TestAHedgedPurchaseDeclineIsADecline:
    """S1 defect 3. `to buy leather jacket` set at T2, declined at T3, still on the
    shopping list at T6 through lock-in.

    NOT A `needs_purchase` WRITE, which is what the spec asked for: `needs_purchase` is
    DERIVED (`not_owned AND stance == ACCEPTED`), so nothing sets it and nothing can
    clear it. The row was still ACCEPTED because the cue list had no word for a soft no.
    """

    @pytest.mark.parametrize(
        "said",
        [
            "i'm not sure i want to buy one just for this",
            "i don't think i want to buy one",
            "not looking to spend on that right now",
            "i'm not buying a whole new jacket for one night",
            "i don't want to buy anything new",
        ],
    )
    def test_a_soft_no_to_a_purchase_reads_as_a_decline(self, said):
        from controller.item_state import _REJECT_CUE_RE

        assert _REJECT_CUE_RE.search(said), said

    @pytest.mark.parametrize(
        "said",
        [
            # FALSE POSITIVES ARE THE EXPENSIVE DIRECTION. Each of these is uncertainty
            # about WHICH, not a refusal to buy, and reading them as declines would drop
            # a garment out of a live conversation.
            "not sure which one",
            "not sure what you mean",
            "i'm not sure about the colour",
            "not sure if the brown works",
            "i'm not sure yet",
        ],
    )
    def test_uncertainty_is_not_a_decline(self, said):
        from controller.item_state import _REJECT_CUE_RE

        assert not _REJECT_CUE_RE.search(said), said


class TestADescriptorNeverBecameAGarment:
    """S1 defect 2 — ALREADY FIXED BEFORE THIS ROUND, and recorded rather than patched.

    The spec reports `all-black` as an `owns` row on `coach-streetwear-warm-0cd8c704`
    and asks for the X4 action-phrase mask to be widened to colour-scheme descriptors.
    IT DOES NOT NEED WIDENING. Probed on current main, both entry paths already refuse:

        extract_item_phrases("all-black")   ->  []          (deterministic path)
        _grounded("all-black")              ->  False       (model path's guard)

    and `item_extractor` drops any model row failing `_grounded`. `plain tee` normalises
    to `tee` rather than opening a second row. The guard landed in 935feea7 — "J5 / X4 /
    X1 / X5: actions that became garments" — on 2026-08-25, and the evidence batch
    predates it.

    So this is the shape CD's board #25 item 4 exists to catch: a defect that would read
    as fixed by this round's work when an earlier merge fixed it. Struck from the
    acceptance set, named as pre-fixed, and NOT given a speculative regex — writing one
    over an unproven mechanism is the E1a pattern in miniature.

    These assertions protect the closure. They are not a fix.
    """

    @pytest.mark.parametrize("descriptor", ["all-black", "all black", "tonal", "monochrome"])
    def test_the_deterministic_path_never_yields_a_descriptor(self, descriptor):
        assert extract_item_phrases(descriptor) == []

    @pytest.mark.parametrize("descriptor", ["all-black", "all black", "tonal", "monochrome"])
    def test_the_model_paths_grounding_guard_refuses_it(self, descriptor):
        from controller.item_extractor import _grounded

        assert _grounded(descriptor) is False

    def test_a_descriptor_in_a_sentence_yields_only_the_garments(self):
        assert [p for p, _ in extract_item_phrases("Keep it all black — bomber, tee, cargos.")] == [
            "bomber",
            "tee",
            "cargos",
        ]

    def test_plain_tee_folds_into_tee_rather_than_opening_a_row(self):
        assert [p for p, _ in extract_item_phrases("a plain tee")] == ["tee"]

    def test_a_colour_MODIFYING_a_garment_is_a_name_not_a_descriptor(self):
        """The distinction that keeps the above from being over-broad."""
        assert [p for p, _ in extract_item_phrases("black jeans")] == ["black jeans"]
