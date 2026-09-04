"""CD3 / board #197 item 3 — the same send-off, and the guard that was silently reverting the fix.

TWO MEASURED SHAPES, both from this tree's own runs, and J5 reaches NEITHER:

  wave_j_lock_repeated_streetwear_ON_r1     T3 "...That's it. Go have fun tonight."
                                            T4 "That's it. Have fun tonight."
                                            T5 "Have fun tonight."
    Three send-offs with J5 ARMED. J5 requires the WHOLE response to be byte-identical to a
    whole prior turn, so T3 and T4 carry another sentence and were never candidates.

  wave_j_bereavement_old_money_ON_r1        T5 "Take care of yourself Saturday."
                                            T6 "Anytime. Take care Saturday."
    A VARIANT, not a verbatim. A byte comparison cannot see it.

AND THE HALF THAT MATTERS MORE. `preserve_meaning` reverted BOTH of CD3's edits before the guard
existed, reporting `lost=brand` — because `_brands_in` reads every capitalised word of three or
more letters as a brand, including the first word of every sentence. Deleting "Have fun tonight."
"loses the brand Have". A fix that ships and is then reverted by a guard is a fix that measures
as no effect, which is how `suppress_repeat_question` has been a no-op on every turn where the
repeat was the only question.
"""

from __future__ import annotations

import pytest

from controller.response_rewriter import (
    _brands_in,
    _sendoff_key,
    _sendoff_sentences,
    preserve_meaning,
    suppress_repeat_sendoff,
    suppress_repeat_sendoff_cd3,
)

CD3 = "EURA_CD3_SENDOFF_REGISTER"
GUARD = "EURA_CD5_BRAND_TOKEN_GUARD"
J5 = "EURA_J5_CLOSURE_ROTATION"

FUNERAL = "a funeral on saturday"
BIRTHDAY = "a friend's birthday thing tonight"


@pytest.fixture(autouse=True)
def _flags_off(monkeypatch):
    for f in (CD3, GUARD, J5):
        monkeypatch.delenv(f, raising=False)


@pytest.fixture
def cd3(monkeypatch):
    monkeypatch.setenv(CD3, "1")


# ---------------------------------------------------------------------------------------
# the key -- the move, with the occasion stripped off
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lines", "key"),
    [
        (["Have fun tonight.", "Have fun at brunch.", "Have fun Saturday.", "Have fun at dinner Friday."], "have fun"),
        (["Take care of yourself Saturday.", "Take care Saturday.", "Take care of yourself."], "take care"),
        (["Have a good one.", "Have a good dinner.", "Have a good Thursday."], "have good"),
        (["Good luck Friday.", "Good luck tonight."], "good luck"),
        (["You're set.", "You're set for tonight."], "you're set"),
    ],
)
def test_variants_of_one_move_share_a_key(lines, key):
    """Checked against every send-off in the local archive. The day is the part that varies."""
    assert {_sendoff_key(line) for line in lines} == {key}


def test_different_moves_do_not_collide():
    assert _sendoff_key("Have fun tonight.") != _sendoff_key("Take care of yourself.")


def test_finds_a_sendoff_inside_a_longer_turn():
    """The half J5 cannot see: the turn carries content AND a repeat."""
    assert _sendoff_sentences("That's it. Have fun tonight.") == ["Have fun tonight."]


# ---------------------------------------------------------------------------------------
# flag off is production
# ---------------------------------------------------------------------------------------


def test_off_arm_is_identity():
    said = "Have fun tonight."
    assert suppress_repeat_sendoff_cd3(said, [said], user_closed=True, occasion=BIRTHDAY) == said


def test_j5_is_untouched_by_cd3(monkeypatch):
    """J5 keeps its own flag and its own behaviour; the two are independently bisectable."""
    monkeypatch.setenv(J5, "1")
    said = "Take care of yourself."
    assert suppress_repeat_sendoff(said, [said]) != said  # J5 still rotates its own case
    assert suppress_repeat_sendoff_cd3(said, [said], user_closed=True, occasion=FUNERAL) == said


# ---------------------------------------------------------------------------------------
# the two measured shapes
# ---------------------------------------------------------------------------------------


def test_lock_repeated_drops_the_repeat_while_he_is_still_talking(cd3):
    """He has not closed. A second send-off is not a rotation problem, it is one send-off too many.

    Rotating here would produce three DIFFERENT send-offs, which is the same defect better dressed.
    """
    prior = ["Bomber, black cargos, graphic tee. That's it. Go have fun tonight."]
    t4 = suppress_repeat_sendoff_cd3("That's it. Have fun tonight.", prior, user_closed=False, occasion=BIRTHDAY)
    assert t4 == "That's it."
    prior.append(t4)
    t5 = suppress_repeat_sendoff_cd3("Have fun tonight.", prior, user_closed=False, occasion=BIRTHDAY)
    assert "have fun" not in t5.lower()
    assert t5.strip(), "a turn may never be emptied — Phase E reduced a purchase turn to 'Good.'"


def test_bereavement_variant_rotates_and_stays_in_register(cd3):
    """ "Take care Saturday." is a variant of "Take care of yourself Saturday.", not a repeat of it."""
    prior = ["Make sure the oxford is pressed. You're set.", "Take care of yourself Saturday."]
    out = suppress_repeat_sendoff_cd3("Anytime. Take care Saturday.", prior, user_closed=True, occasion=FUNERAL)
    assert "Take care Saturday" not in out
    assert out == "Anytime. Look after yourself."


def test_the_rotation_is_keyed_not_byte_compared(cd3):
    """The bug this caught: a byte comparison rotated "Take care Saturday." to "Take care of
    yourself." — a different string, the same sentence, and exactly the defect #197 names."""
    prior = ["Take care of yourself Saturday."]
    out = suppress_repeat_sendoff_cd3("Take care Saturday.", prior, user_closed=True, occasion=FUNERAL)
    assert _sendoff_key(out) != "take care"


def test_a_funeral_never_rotates_into_the_neutral_pool(cd3):
    """Rotating a bereavement send-off to "Anytime." trades a repetition for a colder defect."""
    prior = ["Take care of yourself Saturday."]
    out = suppress_repeat_sendoff_cd3("Take care Saturday.", prior, user_closed=True, occasion=FUNERAL)
    assert "anytime" not in out.lower()
    assert "have fun" not in out.lower()


def test_first_sendoff_of_a_session_is_never_touched(cd3):
    said = "Have fun tonight."
    assert suppress_repeat_sendoff_cd3(said, ["Bomber, cargos, tee."], user_closed=True, occasion=BIRTHDAY) == said


def test_a_turn_carrying_no_sendoff_is_untouched(cd3):
    said = "The shoes are the problem — that's a casual sneaker."
    assert suppress_repeat_sendoff_cd3(said, ["Have fun tonight."], user_closed=True, occasion=BIRTHDAY) == said


def test_never_returns_an_empty_turn(cd3):
    """Silence is not an option on the voice path."""
    out = suppress_repeat_sendoff_cd3("Have fun tonight.", ["Have fun tonight."], user_closed=False, occasion=BIRTHDAY)
    assert out.strip()


# ---------------------------------------------------------------------------------------
# the guard that was reverting all of the above
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("That's it. Have fun tonight.", "That's it."),
        ("Anytime. Take care Saturday.", "Anytime. Look after yourself."),
        ("Wedding then. What's the dress code on the invite?", "Wedding then."),
    ],
)
def test_guard_off_reverts_the_edit(before, after):
    """Today's behaviour, and it is the bug: deleting a sentence "loses a brand"."""
    assert preserve_meaning(before, after, "cd3", "voice") == before


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("That's it. Have fun tonight.", "That's it."),
        ("Anytime. Take care Saturday.", "Anytime. Look after yourself."),
    ],
)
def test_guard_on_lets_the_sendoff_edit_ship(monkeypatch, before, after):
    monkeypatch.setenv(GUARD, "1")
    assert preserve_meaning(before, after, "cd3", "voice") == after


def test_guard_on_still_protects_a_real_brand(monkeypatch):
    """Coach, Guess, Frame and Boss are NOT in the graph and DO reach this fallback. Excluding
    them by name would drop real protection; excluding by POSITION does not."""
    monkeypatch.setenv(GUARD, "1")
    before, after = "Try the Coach bag with it.", "Try it."
    assert "coach" in _brands_in(before)
    assert preserve_meaning(before, after, "x", "voice") == before


def test_guard_on_still_survives_the_em_dash_recapitalisation(monkeypatch):
    """The 2026-09-01 bug this scan was built for: `reduce_em_dash_density` upper-cases the word
    after an odd break, creating a new sentence start. The new capital is excluded on the after
    side, and was lowercase (uncounted) on the before side — so still no false loss."""
    monkeypatch.setenv(GUARD, "1")
    before = "Under $30 — the Fashion Nova hoodie in tan."
    after = "Under $30. The Fashion Nova hoodie in tan."
    assert preserve_meaning(before, after, "reduce_em_dash_density", "voice") == after


@pytest.mark.parametrize("arm", ["0", "1"])
def test_calendar_tokens_are_never_brands(monkeypatch, arm):
    monkeypatch.setenv(GUARD, arm)
    hit = "saturday" in _brands_in("Take care Saturday.")
    assert hit is (arm == "0")


# ---------------------------------------------------------------------------------------
# the celebratory register, signed off at board #200
# ---------------------------------------------------------------------------------------

BIRTHDAY_OCC = "a friend's birthday thing tonight"


@pytest.mark.parametrize(
    ("occasion", "register"),
    [
        ("a funeral on saturday", "bereavement"),
        ("a memorial on sunday", "bereavement"),
        # THE ONE THAT MATTERS: "celebration of life" carries "celebration". Reading it as
        # celebratory would send "Go enjoy it." into a funeral session -- the single mistake this
        # whole mechanism exists to avoid.
        ("a celebration of life on sunday", "bereavement"),
        ("a friend's birthday thing tonight", "celebratory"),
        ("a wedding next month", "celebratory"),
        ("drinks after work", "neutral"),
        ("a client dinner on thursday", "neutral"),
        (None, "neutral"),
        ("", "neutral"),
    ],
)
def test_the_register_is_chosen_by_occasion(occasion, register):
    from controller.response_rewriter import _sendoff_register

    assert _sendoff_register(occasion) == register


def test_the_celebratory_pool_is_the_signed_off_copy():
    from controller.response_rewriter import _SENDOFF_POOLS

    assert _SENDOFF_POOLS["celebratory"] == ("You're set.", "Anytime.", "Go enjoy it.", "")
    assert _SENDOFF_POOLS["neutral"] == ("You're set.", "Anytime.", "")


def test_a_celebratory_repeat_rotates_inside_its_own_pool(cd3):
    out = suppress_repeat_sendoff_cd3(
        "Have fun tonight.", ["Have fun tonight."], user_closed=True, occasion=BIRTHDAY_OCC
    )
    assert out in ("You're set.", "Anytime.", "Go enjoy it.")
    assert "take care" not in out.lower()


def test_a_funeral_never_reaches_the_celebratory_pool(cd3):
    """Belt and braces on the ordering above, at the level that ships text."""
    out = suppress_repeat_sendoff_cd3(
        "Take care Saturday.",
        ["Take care of yourself Saturday."],
        user_closed=True,
        occasion="a celebration of life on sunday",
    )
    assert "enjoy" not in out.lower()
    assert "anytime" not in out.lower()
