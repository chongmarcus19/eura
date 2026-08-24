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
    REJECTED,
    SCOPE_DURABLE,
    SCOPE_OCCASION,
    UNCONSIDERED,
    UNKNOWN,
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
