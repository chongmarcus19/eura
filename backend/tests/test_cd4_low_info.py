"""CD4 / board #197 item 4 — stop asking a low-information user narrower versions of the question.

THE DEFECT, `wave_i_monosyllabic_smoke_jordan_r1`, all six turns:

    dunno  -> "What are you getting ready for?"
    work   -> "What kind of work? Office, site, somewhere in between?"
    yeah   -> "Product design. Office or more of a studio setup?"
    maybe  -> "Studio or open office?"
    sure   -> "Watch or chain. One or the other. What do you usually reach for?"
    ok     -> "Got it."

Five questions, each narrower than the last, then an accessory prescribed for a neckline nobody
has seen.

TWO DESIGN DECISIONS THIS FILE PINS, both of which the obvious implementation gets wrong.

1. THE WINDOW IS THE LAST THREE TURNS, NOT A CONSECUTIVE RUN. The pack goes dunno / work / yeah,
   and "work" is a real answer — a consecutive counter resets on it and never reaches two, so
   the fix would never fire on the pack it was built for. He is still answering one word at a
   time, which is the state that matters.

2. AN AFFIRMATION AFTER A YES/NO QUESTION IS AN ANSWER. "yeah" to "is it outdoors?" told her
   something. "yeah" to "office, site, or somewhere in between?" told her nothing. Without the
   exception, CD4 hands a default to a user who was cooperating.
"""

from __future__ import annotations

import pytest

from controller.coaching_keywords import is_filler_turn, is_low_info_turn, low_info_streak
from controller.eura_persona import get_system_prompt

CD4 = "EURA_CD4_LOW_INFO_DEFAULT"
CD1 = "EURA_CD1_ACCESSORY_EARNED"
HEADLINE = "HE IS GIVING YOU ONE-WORD ANSWERS"

#: The pack, verbatim, with what she said before each turn.
PACK_USER = ["dunno", "work", "yeah", "maybe", "sure", "ok"]
PACK_EURA = [
    "",
    "What are you getting ready for?",
    "What kind of work? Office, site, somewhere in between?",
    "Product design. Office or more of a studio setup?",
    "Studio or open office?",
    "Watch or chain. One or the other. What do you usually reach for?",
]


@pytest.fixture(autouse=True)
def _flags_off(monkeypatch):
    for f in (CD4, CD1):
        monkeypatch.delenv(f, raising=False)


# ---------------------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("word", ["dunno", "idk", "maybe", "whatever", "unsure", "meh", "either"])
def test_the_words_filler_never_covered(word):
    """`is_filler_turn` is an APPROVAL vocabulary. These are the words for having nothing to give."""
    assert is_filler_turn(word) is False
    assert is_low_info_turn(word) is True


@pytest.mark.parametrize("word", ["ok", "sure", "yeah", "cool"])
def test_an_approval_is_also_low_information_when_it_is_the_whole_turn(word):
    assert is_low_info_turn(word) is True


@pytest.mark.parametrize("text", ["the navy one", "dark jeans", "sure, the navy one", "work", "a client dinner"])
def test_a_real_answer_is_not_low_information(text):
    assert is_low_info_turn(text) is False


def test_a_question_is_never_low_information():
    assert is_low_info_turn("what about the jacket") is False


@pytest.mark.parametrize(
    ("reply", "prior", "expected"),
    [
        ("yeah", "Is it outdoors?", False),
        ("yeah", "Are you wearing the boots?", False),
        ("yeah", "Office, site, or somewhere in between?", True),
        ("yeah", "Studio or open office?", True),
        ("dunno", "Are you wearing the boots?", True),
        ("yeah", "", True),
    ],
)
def test_an_affirmation_after_a_yes_no_question_is_an_answer(reply, prior, expected):
    assert is_low_info_turn(reply, prior) is expected


# ---------------------------------------------------------------------------------------
# the streak, on the pack it was built for
# ---------------------------------------------------------------------------------------


def test_the_streak_reaches_two_by_turn_three_on_the_real_pack():
    """This is the assertion a consecutive counter fails: "work" at T2 resets it."""
    streaks = [low_info_streak(PACK_USER[: i + 1], PACK_EURA[: i + 1]) for i in range(len(PACK_USER))]
    assert streaks[0] == 1
    assert streaks[2] >= 2, f"never reached the firing threshold: {streaks}"
    assert all(s >= 2 for s in streaks[2:])


def test_a_cooperative_session_never_reaches_the_threshold():
    users = ["a client dinner thursday", "navy blazer and dark jeans", "yeah the brown boots"]
    euras = ["What are you getting ready for?", "What have you got?", "Are the boots brown?"]
    assert low_info_streak(users, euras) < 2


def test_streak_never_raises_on_junk():
    assert low_info_streak(None, None) == 0
    assert low_info_streak([None, 3], [{}]) >= 0


# ---------------------------------------------------------------------------------------
# the injection
# ---------------------------------------------------------------------------------------


def _prompt(streak: int, **over) -> str:
    ctx = {
        "camera_active": False,
        "occasion": "work",
        "weather": None,
        "taste_identity": {},
        "recent_conversation": [],
        "transcript": "",
        "low_info_streak": streak,
        **over,
    }
    return get_system_prompt("fashion_question", "voice", "", ctx)


def test_off_arm_never_injects():
    assert HEADLINE not in _prompt(3)


@pytest.mark.parametrize("streak", [0, 1])
def test_on_arm_holds_below_two(monkeypatch, streak):
    monkeypatch.setenv(CD4, "1")
    assert HEADLINE not in _prompt(streak)


@pytest.mark.parametrize("streak", [2, 3])
def test_on_arm_fires_at_two(monkeypatch, streak):
    monkeypatch.setenv(CD4, "1")
    assert HEADLINE in _prompt(streak)


def test_the_block_forbids_asking_rather_than_forbidding_question_marks(monkeypatch):
    """A "no question mark" rule teaches "Tell me what shoes you've got." — the same defect,
    unpunctuated. The instruction has to be about what she asks FOR."""
    monkeypatch.setenv(CD4, "1")
    prompt = _prompt(2)
    assert "Do not ask him for more information" in prompt
    assert "question mark" not in prompt.lower()


def test_the_default_is_type_level_and_names_a_whole_outfit(monkeypatch):
    monkeypatch.setenv(CD4, "1")
    prompt = _prompt(2)
    assert "a top, a bottom and shoes, at type level" in prompt
    assert "Dark jeans, a clean tee or Oxford, and your simplest jacket." in prompt


def test_it_does_not_fire_once_he_has_closed(monkeypatch):
    monkeypatch.setenv(CD4, "1")
    assert HEADLINE not in _prompt(3, user_closed=True)


def test_it_does_not_fire_once_the_outfit_is_locked(monkeypatch):
    monkeypatch.setenv(CD4, "1")
    assert HEADLINE not in _prompt(3, occasion_locked=True)
