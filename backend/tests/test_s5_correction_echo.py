"""S5: he corrects her about his own body, and she restates it as the opposite.

`cdv3_proportions_workwear_r1` T2. He says "more LONG torso short legs" and she answers "Got
it. Flip the rule then. Keep the waist break lower, not higher, so you don't compress an
ALREADY SHORT TORSO." She contradicts his correction inside the sentence that claims to
accommodate it. The `cdv` run of the same pack has the same defect in different words, so it is
stable rather than a one-off, and this round's OFF arm reproduced it at 2/3.

WHAT IS STORED IS THE CORRECTED VALUE, NOT THE EVENT. "He corrected his torso" is not
actionable; "his torso is LONG" is. That is what lets a later turn be refused for asserting the
opposite, and it is why `constraint_ledger.Correction.value` holds the new truth rather than the
rejected one.
"""

import pytest

from controller.coaching_keywords import anatomy_corrections, contradicts_anatomy
from prompts.eura_coaching_system import build_coaching_prompt

_HIS = "more long torso short legs"


@pytest.mark.parametrize(
    "said,expected,why",
    [
        (
            "more long torso short legs",
            {"torso": "long", "legs": "short"},
            "TWO FACTS IN FIVE WORDS with no punctuation. Taking the FIRST value word gave the legs "
            "the torso's value and recorded the opposite of what he said -- inside the function "
            "written to stop exactly that. The nearest value word wins.",
        ),
        ("i have really short legs", {"legs": "short"}, "the pack's opening line"),
        ("long torso, short legs", {"torso": "long", "legs": "short"}, "the same, punctuated"),
        ("my shoulders are narrow", {"shoulders": "narrow"}, "a different axis"),
        ("i like navy", {}, "not about his body at all"),
    ],
)
def test_anatomy_corrections(said, expected, why):
    assert anatomy_corrections(said) == expected, why


def test_the_defect_itself_is_caught():
    """The line from the transcript, unedited."""
    c = anatomy_corrections(_HIS)
    hits = contradicts_anatomy(
        "Got it. Flip the rule then. Keep the waist break lower, not higher, so you don't "
        "compress an already short torso.",
        c,
    )
    assert hits and "short torso" in hits[0]


def test_a_turn_that_accommodates_him_is_not_flagged():
    """THE FALSE-POSITIVE HALF. The fix must not refuse the correct advice."""
    c = anatomy_corrections(_HIS)
    assert contradicts_anatomy("so you are not compressing an already-long upper half", c) == []
    assert contradicts_anatomy("Long torso, got it. High-waisted pants are your friend.", c) == []
    assert contradicts_anatomy("Straight fit jeans are the right call.", c) == []


def test_it_is_clause_local():
    """ "so you don't compress an already short torso" is a subordinate clause in a sentence
    whose main clause is fine. Judging the sentence whole would let it hide."""
    c = anatomy_corrections(_HIS)
    assert contradicts_anatomy("Keep the tuck, so you don't compress an already short torso.", c)


def test_a_later_correction_wins():
    """He says short legs at T1 and long torso short legs at T2. The later statement is the fact."""
    first = anatomy_corrections("i have really short legs")
    second = anatomy_corrections("actually more long torso short legs")
    merged = {**first, **second}
    assert merged == {"legs": "short", "torso": "long"}


def test_the_section_renders_only_when_something_was_corrected():
    marker = "HE HAS TOLD YOU SOMETHING ABOUT HIS BODY"
    assert marker in build_coaching_prompt({"s5_corrections": {"torso": "long"}})
    assert marker not in build_coaching_prompt({})
    assert "{correction_block}" not in build_coaching_prompt({})


def test_the_section_names_the_value_he_gave():
    p = build_coaching_prompt({"s5_corrections": {"torso": "long", "legs": "short"}})
    assert "His torso: LONG" in p
    assert "His legs: SHORT" in p


def test_the_section_asks_for_an_echo_and_forbids_the_contradiction():
    p = build_coaching_prompt({"s5_corrections": {"torso": "long"}})
    assert "SAY IT BACK BEFORE YOU ADVISE" in p
    assert "one short clause" in p, "an echo that becomes a paragraph is the falsifier"
    assert "STAY ON IT" in p
    assert "subordinate" in p, "the slip happens in the reason clause, and the block has to say so"


def test_the_section_never_spells_the_sentence_it_prevents():
    """FOUNDER RULING, board #210, and S4's measurement is the reason.

    The first version quoted "so you don't compress an already short torso" in order to forbid
    it -- a sentence she has actually said. S4's section did the same thing and took that pack
    from 3/3 to 1/3, returning its quoted line verbatim. This block measured clean, so it had
    not bitten; the ruling was that a quoted SENTENCE is a different risk from S1's quoted
    garment pair. A garment pair is an example. A sentence is a sample.
    """
    p = build_coaching_prompt({"s5_corrections": {"torso": "long"}})
    section = p[p.index("HE HAS TOLD YOU SOMETHING ABOUT HIS BODY") :][:1200]
    low = section.lower()
    assert "compress" not in low
    assert "short torso" not in low
    assert "already" not in low


@pytest.mark.parametrize("junk", [None, "", 42, [], {"a": 1}])
def test_nothing_raises(junk):
    assert anatomy_corrections(junk) == {}
    assert contradicts_anatomy(junk, {"torso": "long"}) == []
    assert contradicts_anatomy("text", junk) == []


def test_the_flag_defaults_off():
    import os

    from controller.s_flags import S5_CORRECTION_ECHO, s_on

    os.environ.pop(S5_CORRECTION_ECHO, None)
    assert s_on(S5_CORRECTION_ECHO) is False


# ---------------------------------------------------------------------------------------
# the one the packs could not have caught
# ---------------------------------------------------------------------------------------


def test_a_correction_survives_past_the_history_window():
    """HE SAYS IT AT T2 AND SHE MUST STILL BE RIGHT ABOUT IT AT T8.

    `_s5_corrections` first re-derived this from `conversation_history` every turn.
    `add_to_history` trims to five exchanges, so a correction stated at T2 is GONE by T8 --
    while the docstring promised it survived. Every pack in this round's wave is six turns or
    fewer, so no cell could have measured it: correct through turn 6, silently wrong after.
    That is the turn-counter defect's exact shape, one item over, and `constraint_ledger`
    exists to hold this.

    Exercised on the ledger directly, because the controller path needs a database.
    """
    from controller import constraint_ledger as cl

    iss: dict = {}
    led = cl.load(iss)
    cl.correct(led, "anatomy.torso", "long", cl.CORRECTS_ANATOMY, turn=2)
    cl.save(iss, led)

    # eight turns later, with the history window long since rolled over
    reloaded = cl.load(iss)
    assert cl.corrected_value(reloaded, "anatomy.torso") == "long"
    assert {c.field: c.value for c in reloaded.corrections} == {"anatomy.torso": "long"}


def test_a_later_correction_overwrites_the_stored_one():
    """He can change his mind at T7 about what he said at T2, and the ledger is the record."""
    from controller import constraint_ledger as cl

    iss: dict = {}
    led = cl.load(iss)
    cl.correct(led, "anatomy.torso", "short", cl.CORRECTS_ANATOMY, turn=2)
    cl.save(iss, led)
    led2 = cl.load(iss)
    cl.correct(led2, "anatomy.torso", "long", cl.CORRECTS_ANATOMY, turn=7)
    cl.save(iss, led2)
    assert cl.corrected_value(cl.load(iss), "anatomy.torso") == "long"
    assert len(cl.load(iss).corrections) == 1
