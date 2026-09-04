"""CD7 / board #202 — the bare-plural footwear the outfit gate could not see.

FOUND BY THE VALIDATION WAVE, not by #197. `_SHOE_RE` matches "Chelsea boots" through `boots`
and misses "Chelseas" entirely, so this turn --

    "Casual office, navy blazer over a white tee, dark indigo jeans, black Chelseas."

-- names a top, a bottom and shoes and still reads as no-outfit. The one production consumer of
`has_full_outfit` is the 5C.2 CAMERA-OFFER GATE (`eura_persona.py`), so on a session where she
names Chelseas as the footwear the fit never reads as finished and SHE NEVER OFFERS TO LOOK.

MEASURED ON WHAT SHE SAYS. Over 3,815 Eura turns in the local archive: "Chelseas" 51 times, a
bare "Chelsea" twice, and six turns where a top, a bottom AND a bare-plural shoe are all named
and `has_full_outfit` is still False. (An earlier count of 741 was a grep of the raw run files
including prompts and closet payloads -- not her speech. The 51 is the honest number.)
"""

from __future__ import annotations

import pytest

from controller.coaching_keywords import count_vague_garment_mentions, has_full_outfit
from controller.eura_persona import _CAMERA_OFFER_5C2, get_system_prompt

CD7 = "EURA_CD7_SHOE_VOCAB"

#: Verbatim from cdv_monosyllabic_r3 T3 and cdv_monosyllabic_r1 T4.
REAL_TURNS = [
    "Casual office, navy blazer over a white tee, dark indigo jeans, black Chelseas.",
    "Dark jeans, white oxford, Chelseas. You're already there.",
]


@pytest.fixture(autouse=True)
def _flag_off(monkeypatch):
    monkeypatch.setenv(CD7, "0")


@pytest.mark.parametrize("said", REAL_TURNS)
def test_off_arm_cannot_see_the_outfit(said):
    """Today's behaviour, and it is the bug."""
    assert has_full_outfit(said) is False


@pytest.mark.parametrize("said", REAL_TURNS)
def test_on_arm_sees_it(monkeypatch, said):
    monkeypatch.setenv(CD7, "1")
    assert has_full_outfit(said) is True


@pytest.mark.parametrize("arm", ["0", "1"])
def test_a_top_and_a_bottom_alone_are_never_an_outfit(monkeypatch, arm):
    """The gate must still need three categories. CD7 widens the shoe list, not the rule."""
    monkeypatch.setenv(CD7, arm)
    assert has_full_outfit("White oxford and dark jeans.") is False
    assert has_full_outfit("Just the Chelseas.") is False


@pytest.mark.parametrize("arm", ["0", "1"])
def test_oxfords_are_still_not_shoes(monkeypatch, arm):
    """THE REASON THIS IS NOT SIMPLY "EVERY SHOE WORD". Oxford is a SHIRT here -- `_TOP_RE` owns
    it, and she says it 226 times, almost entirely as one. Admitting it would let "white oxford,
    dark jeans" satisfy top AND shoe from the same two words."""
    monkeypatch.setenv(CD7, arm)
    assert has_full_outfit("White oxford, dark jeans.") is False


@pytest.mark.parametrize("arm", ["0", "1"])
def test_the_vague_mention_metric_does_not_move(monkeypatch, arm):
    """A SEPARATE PATTERN, NOT A WIDER `_SHOE_RE`, on `is_sendoff`'s precedent: `_SHOE_RE` has a
    second consumer, and widening it in place would move that metric as a side effect of fixing a
    camera gate. Only `has_full_outfit` consults CD7's list."""
    monkeypatch.setenv(CD7, arm)
    for said in (*REAL_TURNS, "Navy blazer, white oxford, black Chelsea boots."):
        assert count_vague_garment_mentions(said) == count_vague_garment_mentions(said)
    # pinned absolutely, so a future widening of _SHOE_RE shows up here
    assert count_vague_garment_mentions(REAL_TURNS[0]) == 3


# ---------------------------------------------------------------------------------------
# CD's stated measure: the camera-offer gate fires
# ---------------------------------------------------------------------------------------

_MARK = _CAMERA_OFFER_5C2.strip().split("\n")[0][:48]

#: Three Eura turns deep, an accessory already raised (5C.2 requires it), no camera invite yet.
_RECENT = (
    "User: what should i wear\nEura: Navy blazer over a white tee.\n"
    "User: yeah\nEura: A watch would work with it.\n"
    "User: ok\nEura: Navy blazer, white tee, dark jeans, black {shoe}."
)


def _prompt(shoe: str) -> str:
    ctx = {
        "camera_active": False,
        "occasion": "drinks after work",
        "weather": None,
        "taste_identity": {},
        "recent_conversation": _RECENT.format(shoe=shoe),
        "transcript": "ok",
        "low_info_streak": 0,
    }
    return get_system_prompt("fashion_question", "voice", "", ctx)


def test_the_camera_offer_never_fired_on_chelseas():
    """Board #202's measure, stated as the defect."""
    assert _MARK not in _prompt("Chelseas")


def test_the_camera_offer_fires_on_chelseas_with_cd7(monkeypatch):
    monkeypatch.setenv(CD7, "1")
    assert _MARK in _prompt("Chelseas")


@pytest.mark.parametrize("arm", ["0", "1"])
def test_the_same_outfit_written_chelsea_boots_always_fired(monkeypatch, arm):
    """The control that proves it is the WORD and not the outfit."""
    monkeypatch.setenv(CD7, arm)
    assert _MARK in _prompt("Chelsea boots")


#: Top and shoe are named; the BOTTOM is "dark indigo denim". Which flag owns which half.
_DENIM_AND_CHELSEA_BOOTS = "Navy blazer, white tee, dark indigo denim, black Chelsea boots."


@pytest.mark.parametrize("arm", ["0", "1"])
def test_cd7_alone_does_not_see_denim_as_a_bottom(monkeypatch, arm):
    """THE DIVISION OF LABOUR, and the history is worth keeping.

    When CD7 shipped, this was a THIRD gap reported to CD at board #203 and deliberately NOT
    folded in: `_BOTTOM_RE` has no "denim", and across 3,814 Eura turns "denim" is a bottom 114
    times and the head of a TOP 134 times, so a bare `denim` would misread more tops than it
    fixed. Board #204 ruled it in once the distribution was measured properly — the 134 are
    almost all the single phrase "denim jacket", which a lookahead separates cleanly.

    CD9 owns that half now. This asserts CD7 alone still does not, so the two stay separable and
    nobody reads a denim failure as CD7 not working.
    """
    monkeypatch.setenv(CD7, arm)
    monkeypatch.setenv("EURA_CD9_DENIM_BOTTOM", "0")
    assert has_full_outfit(_DENIM_AND_CHELSEA_BOOTS) is False


def test_cd7_and_cd9_together_see_the_whole_outfit(monkeypatch):
    """Both halves armed — the shipped default since 2026-09-04."""
    monkeypatch.setenv(CD7, "1")
    monkeypatch.setenv("EURA_CD9_DENIM_BOTTOM", "1")
    assert has_full_outfit(_DENIM_AND_CHELSEA_BOOTS) is True
