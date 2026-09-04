"""S0's exit criterion. The ledger has no behavioural observable, so this file IS its exit.

It ships no behaviour and carries no flag -- a flag over a structure nothing reads is a flag
over nothing -- so what has to be proved here is that the STRUCTURE holds: it survives a turn
round trip in both directions, occasion scoping binds, and the one thing it exists to do that
`ItemState` cannot do is done.

THAT ONE THING IS THE MATERIAL. `item_state._phrase_key` is `colour:subtype:family` and drops
material ON PURPOSE -- its docstring says "black chelseas" and "black leather chelsea boots"
must collide because they are the same shoes. Correct for a wardrobe, fatal for a lock:
"brown suede loafers" and "brown leather loafers" key identically and are the exact pair S1
exists to tell apart. `test_the_ledger_tells_apart_what_the_item_key_collides` is the
load-bearing test in this file, and it asserts BOTH halves -- that the keys really do collide,
so it fails loudly if that ever changes, and that the ledger separates them anyway.
"""

import pytest

from controller import constraint_ledger as cl
from controller.item_state import _phrase_key


@pytest.fixture
def led():
    return cl.ConstraintLedger()


# ---------------------------------------------------------------------------------------
# the reason this module exists
# ---------------------------------------------------------------------------------------


def test_the_item_key_really_does_collide_on_material():
    """THE PREMISE. If this ever fails, re-read the design before touching the ledger."""
    assert _phrase_key("brown suede loafers") == _phrase_key("brown leather loafers")


def test_the_ledger_tells_apart_what_the_item_key_collides(led):
    """S1's whole observable. `cdv3_false_closure_old_money_r1`: suede at T2, leather at T4."""
    k = _phrase_key("brown suede loafers")
    cl.lock(led, [("brown suede loafers", k)], "drinks on saturday", 3)
    held = cl.locked_for(led, "drinks on saturday")
    assert [g.phrase for g in held] == ["brown suede loafers"]
    assert held[0].phrase != "brown leather loafers"
    assert held[0].key == _phrase_key("brown leather loafers")  # findable, and still different


# ---------------------------------------------------------------------------------------
# the round trip
# ---------------------------------------------------------------------------------------


def test_the_ledger_survives_a_turn_round_trip(led):
    cl.lock(led, [("navy chinos", "navy::chinos")], "thursday", 2)
    cl.ask(led, "jacket", 2, "Which jacket are you in?")
    cl.assume(led, "business casual", "dress code", 4)
    cl.note_preference(led, ["watch", "jewellery"], durable=False, turn=3)
    cl.correct(led, "anatomy.torso", "long", cl.CORRECTS_ANATOMY, 2)

    state: dict = {}
    cl.save(state, led)
    assert isinstance(state[cl.LEDGER_KEY], dict), "must serialise to plain dicts"
    back = cl.load(state)

    assert [g.phrase for g in back.locked] == ["navy chinos"]
    assert back.open_questions[0].topic == "jacket"
    assert back.assumptions[0].value == "business casual"
    assert back.preferences[0].categories == ["watch", "jewellery"]
    assert cl.corrected_value(back, "anatomy.torso") == "long"


def test_a_row_is_valid_as_an_object_or_as_a_dict(led):
    """`occasion_state._coerce`'s property. State arrives both ways depending on the path."""
    state = {cl.LEDGER_KEY: {"locked": [{"phrase": "cream knit", "key": "cream::knit", "occasion": "x", "turn": 1}]}}
    assert [g.phrase for g in cl.load(state).locked] == ["cream knit"]


def test_an_absent_or_broken_ledger_is_an_empty_one_not_a_crash():
    for state in ({}, {cl.LEDGER_KEY: None}, {cl.LEDGER_KEY: "nonsense"}, {cl.LEDGER_KEY: {"locked": 7}}, None):
        led = cl.load(state)
        assert isinstance(led, cl.ConstraintLedger)
        assert led.locked == []


def test_a_malformed_row_is_dropped_and_the_rest_survive():
    """One bad row must not cost the whole ledger -- the turn is still running."""
    state = {cl.LEDGER_KEY: {"locked": [{"phrase": "ok", "key": "k"}, 42, {"nope": 1}, None]}}
    # `{"nope": 1}` is dropped rather than coerced to an empty phrase: `phrase` is required, so
    # filtering to known fields leaves nothing to construct from. A row that cannot say WHAT is
    # locked is not a lock, and an empty one would silently bind nothing.
    assert [g.phrase for g in cl.load(state).locked] == ["ok"]


def test_save_never_raises_on_a_state_it_cannot_write():
    cl.save(None, cl.ConstraintLedger())
    cl.save("not a dict", cl.ConstraintLedger())


# ---------------------------------------------------------------------------------------
# occasion scoping
# ---------------------------------------------------------------------------------------


def test_a_lock_is_scoped_to_its_occasion(led):
    cl.lock(led, [("navy blazer", "navy::blazer")], "dinner", 3)
    cl.lock(led, [("charcoal suit", "charcoal::suit")], "wedding", 5)
    assert [g.phrase for g in cl.locked_for(led, "dinner")] == ["navy blazer"]
    assert [g.phrase for g in cl.locked_for(led, "wedding")] == ["charcoal suit"]


def test_an_unscoped_lock_binds_everywhere(led):
    """Permissive in the same direction as `recap_items`: a lock made before the occasion was
    known still binds."""
    cl.lock(led, [("brown belt", "brown::belt")], None, 1)
    assert len(cl.locked_for(led, "anything")) == 1


def test_relocking_an_occasion_replaces_it_rather_than_appending(led):
    """A second lock is a NEW commitment. Keeping the first makes a legitimate reopen look like
    a violation forever after -- which is exactly what `lock_reopen` exists to catch."""
    cl.lock(led, [("brown chelseas", "brown::boots")], "saturday", 2)
    cl.release(led, "saturday")
    cl.lock(led, [("brown loafers", "brown::loafers")], "saturday", 4)
    assert [g.phrase for g in cl.locked_for(led, "saturday")] == ["brown loafers"]


def test_release_only_clears_its_own_occasion(led):
    cl.lock(led, [("a", "a")], "dinner", 1)
    cl.lock(led, [("b", "b")], "wedding", 2)
    cl.release(led, "dinner")
    assert [g.phrase for g in cl.locked_for(led, "wedding")] == ["b"]
    assert cl.locked_for(led, "dinner") == []


# ---------------------------------------------------------------------------------------
# questions and assumptions
# ---------------------------------------------------------------------------------------


def test_asking_twice_about_one_topic_is_one_row_with_two_turns(led):
    """`cdv3_interrupts` asks about the jacket at T2, T3 and T4. One topic, one row."""
    cl.ask(led, "jacket", 2)
    cl.ask(led, "jacket", 3)
    cl.ask(led, "jacket", 4)
    assert len(led.open_questions) == 1
    assert led.open_questions[0].ask_count == 3
    assert led.open_questions[0].asked_turns == [2, 3, 4]


def test_asking_twice_in_one_turn_counts_once(led):
    cl.ask(led, "jacket", 2)
    cl.ask(led, "jacket", 2)
    assert led.open_questions[0].ask_count == 1


def test_an_answered_question_leaves_the_unanswered_list(led):
    cl.ask(led, "dress code", 2)
    assert [q.topic for q in cl.unanswered(led)] == ["dress code"]
    cl.answer(led, "dress code")
    assert cl.unanswered(led) == []


def test_an_assumption_closes_the_question_it_came_from(led):
    """She stopped asking, so she is no longer waiting -- or S3 would default twice."""
    cl.ask(led, "dress code", 2)
    cl.assume(led, "business casual", "dress code", 3)
    assert cl.unanswered(led) == []
    assert led.assumptions[0].value == "business casual"
    assert led.assumptions[0].from_question == "dress code"


def test_an_assumption_is_not_a_preference_and_not_a_fact(led):
    """It is what she did because she stopped asking. It must never reach `known_facts`."""
    cl.assume(led, "business casual", "dress code", 3)
    assert led.preferences == []
    assert cl.durable_preferences(led) == []


# ---------------------------------------------------------------------------------------
# S4: the two collections
# ---------------------------------------------------------------------------------------


def test_a_session_constraint_is_not_eligible_for_known_facts(led):
    """`cdv3_rejection_streetwear_r1`: "no watch, no jewellery" is not "no accessories, ever"."""
    cl.note_preference(led, ["watch", "jewellery"], durable=False, turn=3)
    assert cl.durable_preferences(led) == []
    assert [p.categories for p in cl.session_constraints(led)] == [["watch", "jewellery"]]


def test_a_durable_preference_is_eligible(led):
    """The falsifier's half: "I never wear jewellery" must still persist."""
    cl.note_preference(led, ["jewellery"], durable=True, turn=3, evidence="i never wear jewellery")
    assert [p.categories for p in cl.durable_preferences(led)] == [["jewellery"]]
    assert cl.session_constraints(led) == []


def test_the_categories_he_named_are_stored_as_given(led):
    """SCOPE WIDENING HAPPENS AT RECORDING. Two named categories stay two."""
    cl.note_preference(led, ["watch", "jewellery"], durable=False, turn=3)
    assert led.preferences[0].categories == ["watch", "jewellery"]
    assert "accessories" not in led.preferences[0].categories


# ---------------------------------------------------------------------------------------
# S5: corrections
# ---------------------------------------------------------------------------------------


def test_a_correction_stores_what_is_now_true(led):
    """`cdv3_proportions_workwear_r1`: he said LONG torso. The value is long, not the rejection."""
    cl.correct(led, "anatomy.torso", "long", cl.CORRECTS_ANATOMY, 2)
    assert cl.corrected_value(led, "anatomy.torso") == "long"


def test_a_second_correction_of_one_field_replaces_the_first(led):
    cl.correct(led, "anatomy.torso", "short", cl.CORRECTS_ANATOMY, 2)
    cl.correct(led, "anatomy.torso", "long", cl.CORRECTS_ANATOMY, 4)
    assert cl.corrected_value(led, "anatomy.torso") == "long"
    assert len(led.corrections) == 1


def test_an_uncorrected_field_is_none_not_empty_string(led):
    """None means he never said; "" would read as a correction to nothing."""
    assert cl.corrected_value(led, "anatomy.torso") is None


# ---------------------------------------------------------------------------------------
# the column contract, so this cannot drift the way cv_gate drifted
# ---------------------------------------------------------------------------------------


def test_every_row_type_declares_its_columns_and_they_round_trip():
    """`SeenItem`-style contract. A field added without a `to_dict` entry vanishes on save."""
    rows = [
        (cl.LockedGarment("p"), {"phrase", "key", "occasion", "turn"}),
        (cl.OpenQuestion("t"), {"topic", "asked_turns", "answered", "text"}),
        (cl.Assumption("v"), {"value", "from_question", "turn", "stated"}),
        (cl.Preference(), {"categories", "scope", "turn", "evidence"}),
        (cl.Correction("f", "v"), {"field", "value", "corrects", "turn", "echoed"}),
    ]
    for row, expected in rows:
        assert set(row.to_dict()) == expected, type(row).__name__
        assert set(row.__dataclass_fields__) == expected, f"{type(row).__name__}: to_dict is out of sync"


def test_the_ledger_declares_every_collection():
    assert set(cl.ConstraintLedger().to_dict()) == {
        "locked",
        "open_questions",
        "assumptions",
        "preferences",
        "corrections",
    }
