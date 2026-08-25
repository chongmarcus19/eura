"""A7 — two occasions in one session, and neither of them silently dropped.

The storage shape is the thing under test. `FSMSession.occasion` is one slot; these
tests are about the registry that sits beside it, because the second occasion was
never dropped by a decision — there was nowhere to put it.
"""

import pytest

from controller.occasion_state import (
    LOCKED,
    PROPOSED,
    UNRESOLVED,
    find,
    focus_target,
    mark,
    mentioned_occasions,
    occasion_head,
    register,
    split_occasions,
    summary,
    unresolved,
)


class TestSplitting:
    def test_two_occasions_split_on_and(self):
        assert split_occasions("a wedding next month and a client dinner on thursday") == [
            "wedding next month",
            "client dinner on thursday",
        ]

    def test_a_single_occasion_stays_single(self):
        assert split_occasions("drinks with friends tonight") == ["drinks with friends tonight"]

    def test_a_comma_that_is_not_a_second_occasion_does_not_split(self):
        """ "dinner downtown tonight, it's 38 degrees out" is one occasion and a weather note."""
        assert split_occasions("dinner downtown tonight, it's 38 degrees out") == [
            "dinner downtown tonight, it's 38 degrees out"
        ]

    def test_leading_article_is_stripped(self):
        assert split_occasions("a funeral service on saturday") == ["funeral service on saturday"]

    def test_empty_is_empty(self):
        assert split_occasions("") == []
        assert split_occasions(None) == []

    @pytest.mark.parametrize(
        "phrase,head",
        [
            ("a client dinner on thursday", "client dinner"),
            ("the wedding next month", "wedding"),
            ("an important client meeting tomorrow", "client meeting"),
            ("drinks with friends tonight", "drinks"),
            ("a thing on saturday", ""),
        ],
    )
    def test_head_noun(self, phrase, head):
        assert occasion_head(phrase) == head


class TestMentionedOccasions:
    """Registering from the UTTERANCE, not only from the classifier's single slot.

    On a live multi_occasion run the user opened with "i've got a wedding next month
    and a client dinner on thursday" and the classifier returned `occasion="wedding"`.
    The dinner was never registered, the multi-occasion section never rendered, and
    the A7 gate reported "not measurable" on the one run built to measure it.
    """

    def test_a_compound_opener_yields_both(self):
        assert mentioned_occasions(
            "i've got a wedding next month and a client dinner on thursday — what should i wear"
        ) == ["wedding next month", "client dinner on thursday"]

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("what should i wear for drinks with friends tonight", ["drinks with friends tonight"]),
            (
                "what should i wear for an important client meeting tomorrow",
                ["important client meeting tomorrow"],
            ),
            ("hey, got first date at a wine bar coming up — what should i wear", ["first date at a wine bar"]),
            ("i've got a funeral service on saturday — what should i wear", ["funeral service on saturday"]),
        ],
    )
    def test_the_question_half_is_never_the_occasion_name(self, text, expected):
        """The question can sit on EITHER side of the occasion, and an occasion named
        "i wear for drinks with friends tonight" matches nothing later in the session."""
        assert mentioned_occasions(text) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "i'm not doing a photoshoot, just tell me what works",
            "i don't want the loafers tonight",
            "what would i need to buy to make that work?",
            "yeah that works, but the boots feel like a lot for this",
            "thanks, i'm good",
        ],
    )
    def test_an_ordinary_turn_registers_nothing(self, text):
        """A wrong registration puts an event on his calendar he never mentioned, and
        then asks him about it before he can close."""
        assert mentioned_occasions(text) == []

    def test_it_never_raises(self):
        for bad in ("", None, 3, "a" * 3000):
            assert mentioned_occasions(bad) == [] or isinstance(mentioned_occasions(bad), list)


class TestNameCleaning:
    """Board #11, defect 3. A live registry stored the second occasion as
    "client dinner thursday. what do i need to buy for these" — the whole utterance.

    That string is what she reads back on close ("wedding's still open"), so a
    swallowed question becomes a spoken sentence fragment.
    """

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("client dinner thursday. what do i need to buy for these", ["client dinner thursday"]),
            (
                "i have a wedding next month and a client dinner thursday. what do i need to buy",
                ["wedding next month", "client dinner thursday"],
            ),
            ("a funeral service on saturday. can i wear jeans", ["funeral service on saturday"]),
        ],
    )
    def test_the_question_is_not_part_of_the_name(self, text, expected):
        assert split_occasions(text) == expected

    def test_a_reference_that_is_all_question_survives(self):
        """ "what about the wedding" is ALL interrogative; trimming it to "" would lose
        a real reference to a registered occasion."""
        assert mentioned_occasions("so what about the wedding") == ["wedding"]

    def test_a_comma_inside_the_name_is_kept(self):
        """Only SENTENCE boundaries truncate — the weather clause is part of the scene."""
        assert split_occasions("dinner downtown tonight, it's 38 degrees out") == [
            "dinner downtown tonight, it's 38 degrees out"
        ]

    def test_the_cleaned_name_is_what_gets_registered(self):
        reg = register([], split_occasions("client dinner thursday. what do i need to buy"), 1)
        assert [r.name for r in reg] == ["client dinner thursday"]
        assert "?" not in reg[0].name and "what do i need" not in reg[0].name


class TestRegistry:
    def test_both_occasions_are_carried(self):
        reg = register([], split_occasions("a wedding next month and a client dinner on thursday"), 1)
        assert len(reg) == 2
        assert unresolved(reg) == ["wedding next month", "client dinner on thursday"]

    def test_the_same_event_named_twice_is_one_row(self):
        """ "a client dinner on thursday" and "the dinner" are the same event."""
        reg = register([], ["a client dinner on thursday"], 1)
        reg = register(reg, ["the dinner"], 3)
        assert len(reg) == 1
        assert reg[0].last_turn == 3

    def test_status_advances_and_never_regresses(self):
        reg = register([], ["client dinner on thursday"], 1)
        mark(reg, "the dinner", PROPOSED, turn=2)
        assert reg[0].status == PROPOSED
        mark(reg, "the dinner", LOCKED, turn=3)
        assert reg[0].status == LOCKED
        mark(reg, "the dinner", UNRESOLVED, turn=4)
        assert reg[0].status == LOCKED

    def test_marking_an_unregistered_occasion_is_a_noop(self):
        reg = register([], ["wedding next month"], 1)
        mark(reg, "gym session", LOCKED)
        assert reg[0].status == UNRESOLVED

    def test_unresolved_names_only_what_is_open(self):
        reg = register([], ["wedding next month", "client dinner on thursday"], 1)
        mark(reg, "the dinner", LOCKED, turn=4)
        assert unresolved(reg) == ["wedding next month"]

    def test_registry_round_trips_through_session_state(self):
        """in_session_state is a plain dict that other code serialises; rows must survive."""
        reg = register([], ["wedding next month", "client dinner on thursday"], 1)
        mark(reg, "the dinner", LOCKED, turn=4)
        rows = summary(reg)
        assert unresolved(rows) == ["wedding next month"]
        assert find(rows, "the dinner").status == LOCKED

    def test_mark_writes_through_to_dict_rows(self):
        """`mark` must not silently no-op on the serialised form of the registry."""
        rows = summary(register([], ["wedding next month"], 1))
        mark(rows, "the wedding", LOCKED, turn=5)
        assert rows[0]["status"] == LOCKED
        assert unresolved(rows) == []

    def test_a_descriptor_cannot_become_a_second_occasion(self):
        """The first row is the session's subject; a SECOND row is a claim that
        renders the multi_occasion section and arms the A7 gate, so it needs a real
        event behind it.

        Measured on the closure pack: the classifier returned occasion="casual" at
        T2 and the run failed A7 for "closing with casual unresolved and unnamed".
        """
        reg = register([], ["drinks with friends tonight"], 1)
        reg = register(reg, ["casual"], 2)
        assert [r.name for r in reg] == ["drinks with friends tonight"]

    def test_a_real_second_occasion_still_registers_without_a_known_noun(self):
        """A real event registers even when it is not a shape this module has seen.

        T3 CHANGED HOW THIS IS HONOURED, and the change is deliberate. The head-noun
        check is now unconditional, so the noun list IS the gate — which means the
        list has to carry real events rather than the gate staying loose enough to
        let anything through. `bar mitzvah` and the rest of the rite-of-passage and
        bereavement block were added for exactly this test's case. The cost of the
        old leniency was six phantom occasions across thirteen runs and an A7
        denominator made of sentence fragments."""
        reg = register([], ["drinks with friends tonight"], 1)
        reg = register(reg, ["my nephew's bar mitzvah on saturday"], 2)
        assert len(reg) == 2

    def test_a_bare_descriptor_is_not_an_occasion(self):
        """INVERTED BY T3, on this module's own evidence.

        This test used to assert that the FIRST occasion takes whatever it is given,
        so `register([], ["casual"])` yielded a row named "casual". The comment
        beside the old gate in `register` records what that cost: on the closure pack
        the classifier returned occasion="casual" at T2, it registered as the first
        row, and the run failed A7 for "closing with casual unresolved". A descriptor
        is not an event, and admitting it as the first row was hole one of three that
        the phantoms came through."""
        assert register([], ["casual"], 1) == []

    def test_junk_rows_are_ignored(self):
        assert unresolved([None, {}, "nope", 3]) == []


class TestFocus:
    def test_user_steers_to_one_of_two(self):
        reg = register([], ["wedding next month", "client dinner on thursday"], 1)
        assert focus_target("let's do the dinner first", reg) == "client dinner on thursday"

    def test_returning_to_the_other_one(self):
        reg = register([], ["wedding next month", "client dinner on thursday"], 1)
        assert focus_target("so what about the wedding", reg) == "wedding next month"

    def test_a_bare_mention_is_not_a_steer(self):
        """Recapping "the dinner outfit" must not re-focus the session."""
        reg = register([], ["wedding next month", "client dinner on thursday"], 1)
        assert focus_target("the dinner outfit sounds good", reg) is None

    def test_steering_to_something_unregistered_is_none(self):
        reg = register([], ["wedding next month"], 1)
        assert focus_target("what about the gym", reg) is None

    def test_empty_is_safe(self):
        assert focus_target("", []) is None
        assert focus_target(None, []) is None


class TestFloorOccasionNotDisplaced:
    """Board #14 defect 5. On an INTERVIEW turn the classifier inferred an occasion
    called "work" from garment context; it became active for one turn and the
    interview floor was OFF for the length of it.

    The gate did not misjudge — it was looking at the wrong occasion. It happened not
    to cost anything because that turn was a rejection rather than a below-floor
    acceptance. It would cost something on the turn where it counts.
    """

    def _fsm(self, first):
        from controller.fsm_session import FSMSession

        f = FSMSession(user_id="u")
        f.update_in_session_state(occasion=first)
        return f

    def test_an_inferred_occasion_cannot_displace_a_floor_one(self):
        f = self._fsm("a job interview on monday")
        f.update_in_session_state(occasion="work")
        assert f.occasion == "a job interview on monday"

    def test_the_classifier_cannot_add_a_second_row(self):
        """Protecting the ACTIVE slot was not enough. The registry still took the
        phantom, and the registry is what the A7 completion gate reads — a live
        rejection run registered an inferred "work" alongside "important client
        meeting tomorrow" and FAILED for closing with "work" unresolved, an occasion
        the user never raised."""
        f = self._fsm("an important client meeting tomorrow")
        f.update_in_session_state(occasion="work")
        assert [r.name for r in f.in_session_state["occasions"]] == ["important client meeting tomorrow"]

    def test_a_genuine_multi_occasion_opener_still_registers_both(self):
        """The UTTERANCE path is the trustworthy one and carries a real second
        occasion. Blocking the classifier path must not break it."""
        f = self._fsm("a wedding next month and a client dinner on thursday")
        assert len(f.in_session_state["occasions"]) == 2

    def test_a_non_floor_occasion_may_still_be_replaced(self):
        """The active slot still means "what are we working on right now" everywhere
        it did before; only a floor occasion is protected."""
        f = self._fsm("drinks tonight")
        f.update_in_session_state(occasion="work")
        assert f.occasion == "work"

    def test_an_occasion_the_user_actually_raised_may_take_over(self):
        """Explicit multi-occasion focus must keep working — both are registered, so
        moving between them is a re-focus, not a displacement."""
        f = self._fsm("a wedding next month and a client dinner on thursday")
        f.update_in_session_state(occasion="client dinner on thursday")
        assert f.occasion == "client dinner on thursday"

    def test_the_phantom_is_still_recorded_even_when_not_activated(self):
        """Recorded, not activated — dropping it entirely would hide a real second
        occasion that happened to arrive while a floor one was active."""
        f = self._fsm("a job interview on monday")
        f.update_in_session_state(occasion="a client dinner on thursday")
        names = [r.name for r in f.in_session_state["occasions"]]
        assert any("interview" in n for n in names)
        assert f.occasion == "a job interview on monday"


class TestTwoOccasionsInOneBreath:
    """Board #22 finding 5. Two occasions arriving in ONE utterance were registered as
    a single row whose name was the whole sentence. A7 exists for exactly this — the
    registry is what lets the second one still be nameable at turn 8 — and the split
    was only firing across sentences."""

    def test_a_compound_utterance_yields_two_rows(self):
        from controller.occasion_state import mentioned_occasions

        got = mentioned_occasions("i've got my brother's wedding saturday and a deposition the day before")
        assert len(got) == 2
        assert any("wedding" in g for g in got) and any("deposition" in g for g in got)

    # DELIBERATE FALSE-POSITIVE SET. An over-eager splitter invents occasions, and a
    # phantom occasion in the registry FAILS the A7 completion gate for something the
    # user never raised — which is defect 5, already fixed once.
    @pytest.mark.parametrize(
        "text",
        [
            "i think i dress kind of boring honestly",
            "everything's navy or grey and i'm bored of it",
            "what about the boots and the jacket",
            "my girlfriend says i should wear more colour",
            "is that a money thing or a shopping thing",
            "yeah that works, let's go with it",
        ],
    )
    def test_an_ordinary_turn_raises_no_occasion(self, text):
        from controller.occasion_state import mentioned_occasions

        assert mentioned_occasions(text) == []


class TestAnOccasionDoesNotRenameItself:
    """Board #22 finding 6. The classifier returned "date" one turn and "date night"
    the next, and `active_occasion` flipped between them across turns. They resolve to
    ONE registry row — `find` already knew that — so the name it was registered under
    is the name it keeps. A floor occasion renaming itself is the mechanism defect 5
    fixed once, arriving by a second route."""

    def _fsm(self):
        from controller.fsm_session import FSMSession

        return FSMSession(user_id="u")

    def test_a_variant_does_not_replace_the_registered_name(self):
        fsm = self._fsm()
        fsm.update_in_session_state(occasion="date night")
        fsm.update_in_session_state(occasion="date")
        assert fsm.occasion == "date night"

    def test_a_repeat_of_the_exact_name_is_stable(self):
        """The near-miss draft corrected only a MISMATCH, and the next branch
        overwrote it straight back."""
        fsm = self._fsm()
        fsm.update_in_session_state(occasion="date night")
        fsm.update_in_session_state(occasion="date night")
        assert fsm.occasion == "date night"
        assert len(fsm.in_session_state["occasions"]) == 1

    def test_a_genuinely_new_occasion_still_takes_over_a_floorless_one(self):
        """THE CONTROL. Pinning the name must not pin the SLOT — refocusing onto a real
        second occasion is the thing A7 was built to allow."""
        fsm = self._fsm()
        fsm.update_in_session_state(occasion="drinks with friends")
        fsm.update_in_session_state(occasion="job interview")
        assert fsm.occasion == "job interview"

    def test_a_phantom_may_not_displace_a_floor_occasion(self):
        """Defect 5's fix, re-asserted here because finding 6 edits the same branch."""
        fsm = self._fsm()
        fsm.update_in_session_state(occasion="job interview")
        fsm.update_in_session_state(occasion="work")
        assert fsm.occasion == "job interview"

    def test_a_phantom_may_not_enter_the_registry_either(self):
        """Protecting the active slot alone was not enough: the registry is what the
        A7 completion gate reads, and it FAILED for closing with an unresolved "work"
        the user never said."""
        fsm = self._fsm()
        fsm.update_in_session_state(occasion="job interview")
        fsm.update_in_session_state(occasion="work")
        assert [r.name for r in fsm.in_session_state["occasions"]] == ["job interview"]


# ---------------------------------------------------------------------------
# T3 — OCCASION REGISTRY POLLUTION (2026-08-24 round)
#
# Six of thirteen runs in the 2026-08-24 batch registered a phantom. Five of them
# are one word: `work`, which is in _OCCASION_NOUNS as the workplace and is also the
# most common verb in a styling conversation. A phantom is not cosmetic —
# `unresolved()` counts everything not LOCKED, so one permanently arms
# detect_unassembled_endorsement and makes the A7 denominator garbage.
# ---------------------------------------------------------------------------


class TestPhantomOccasions:
    @pytest.mark.parametrize(
        "text",
        [
            # Verbatim from the batch. Every one registered.
            "dark indigo jeans or tailored chinos would work",
            "if i can't swap the tee for a button-up, what's the minimum i'd need to buy to make this work",
            "flannel's fine, but i'm not wearing the work version",
            "Stone trousers would work",
            "work ones",
            # The generalisation of the same verb reading.
            "that would work",
            "this works",
            "i need to work on it",
            "we can make it work",
            # A descriptor is not an event (the documented A7 "casual" failure).
            "casual",
        ],
    )
    def test_a_phantom_registers_nothing(self, text):
        assert register([], [text], 1) == []

    @pytest.mark.parametrize(
        "text",
        [
            # THE DELIBERATE FALSE-POSITIVE SET. Workplace dressing is plausibly the
            # most common occasion the product has, and all three of the first three
            # resolved on main before this rule. A qualifier whitelist
            # (`work event`/`work dinner`/`at work`) would have killed every one of
            # them — `work tomorrow` matches none of those forms.
            "what should i wear to work tomorrow",
            "wearing this to work",
            "something for work",
            "i have work in the morning",
            "i wear this into work",
            "got a thing at work",
        ],
    )
    def test_a_real_workplace_occasion_still_registers(self, text):
        assert occasion_head(text) == "work"
        assert register([], [text], 1) != []

    @pytest.mark.parametrize(
        "text,expected_head",
        [
            ("client meeting", "client meeting"),
            ("funeral service in nyc", "funeral"),
            ("weekend brunch", "brunch"),
            # `concert` is unambiguous; before the fix `work` matched first and the
            # WHOLE utterance became the occasion name (run 6d862e05).
            ("out for a concert this weekend, this'll work", "concert"),
            # J5 bereavement vocabulary — a wake and a shiva are floor occasions and
            # this module had no word for either.
            ("my grandmother's wake on sunday", "wake"),
            ("sitting shiva on tuesday", "shiva"),
            ("a celebration of life next week", "celebration of life"),
        ],
    )
    def test_an_unambiguous_occasion_is_untouched(self, text, expected_head):
        assert occasion_head(text) == expected_head

    def test_the_registered_name_is_a_noun_phrase_not_an_utterance(self):
        """The name is what she reads back on close, so a run-on becomes a spoken
        fragment. Run 6d862e05 stored the entire utterance."""
        reg = register([], ["out for a concert this weekend, this'll work"], 1)
        assert [r.name for r in reg] == ["concert this weekend"]

        reg = register([], ["what should i wear to work tomorrow"], 1)
        assert [r.name for r in reg] == ["work tomorrow"]

    def test_a_short_clean_name_is_left_alone(self):
        """Narrowing every name would throw away detail worth keeping."""
        assert [r.name for r in register([], ["my brother's wedding saturday"], 1)] == ["brother's wedding saturday"]
