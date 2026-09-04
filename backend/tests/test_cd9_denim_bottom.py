"""CD9 / board #204 — denim is a bottom, except when it is the head of a top.

WHAT PROMOTED THIS FROM A FOOTNOTE. `_BOTTOM_RE` has no "denim" at all, so

    "Dark indigo denim, white oxford, Chelsea boots. You've got all three."

names a top, a bottom and shoes and reads as no-outfit. On the cdv wave that was 9 turns
somewhere. On cdv2 — with CD7 resolving the shoe — it became the BINDING constraint on
`monosyllabic`, the pack CD4 is measured on, in 2 of 3 runs, and CD4 scored 0/3 on a defect it
had actually fixed.

WHY A LOOKAHEAD AND NOT A WORD, measured across 3,814 Eura turns: "denim" is followed by "jacket"
129 times and "jacket's" 7 more. A denim jacket is a TOP, and a bare `denim` in `_BOTTOM_RE`
would read every one of them as trousers. Excluding the top-heads leaves 128 matches with ZERO
misfires in the archive.

(My first framing of this at #201 was "114 bottoms vs 134 tops", which made it sound like a coin
flip. It is not: the tops are almost entirely the single phrase "denim jacket". The corrected
measurement is what board #204 ruled on.)
"""

from __future__ import annotations

import pytest

from controller.coaching_keywords import count_vague_garment_mentions, has_full_outfit

CD9 = "EURA_CD9_DENIM_BOTTOM"
CD7 = "EURA_CD7_SHOE_VOCAB"

#: Verbatim from cdv2_monosyllabic r1 T6 and r3 T5 — the two runs this unblocks.
REAL_TURNS = [
    "Dark indigo denim, navy blazer, white oxford, black Chelseas. That's the day.",
    "Dark indigo denim, white oxford, Chelsea boots. You've got all three.",
]

#: "denim" as the head of a TOP. A bare word in `_BOTTOM_RE` reads all of these as trousers.
DENIM_TOPS = [
    "That denim jacket over a white tee.",
    "A denim shirt with chinos.",
    "The denim overshirt works here.",
    "Your denim trucker with dark chinos.",
    "That denim jacket's a good layer.",
    "A denim chore coat over the tee.",
]


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.delenv(CD9, raising=False)
    monkeypatch.setenv(CD7, "1")  # CD7 already shipped; CD9 is measured on top of it


@pytest.mark.parametrize("said", REAL_TURNS)
def test_off_arm_cannot_see_the_outfit(said):
    """Today's behaviour, and it is the false failure CD4 was scored on."""
    assert has_full_outfit(said) is False


@pytest.mark.parametrize("said", REAL_TURNS)
def test_on_arm_sees_it(monkeypatch, said):
    monkeypatch.setenv(CD9, "1")
    assert has_full_outfit(said) is True


@pytest.mark.parametrize("said", DENIM_TOPS)
def test_a_denim_top_is_never_a_bottom(monkeypatch, said):
    """THE WHOLE RISK OF THIS CHANGE, and the reason it is a lookahead."""
    monkeypatch.setenv(CD9, "1")
    from controller.coaching_keywords import _BOTTOM_EXTRA_RE

    assert _BOTTOM_EXTRA_RE.search(said) is None


def test_a_denim_jacket_outfit_still_needs_a_real_bottom(monkeypatch):
    monkeypatch.setenv(CD9, "1")
    assert has_full_outfit("That denim jacket over a white tee, with boots.") is False
    assert has_full_outfit("That denim jacket over a white tee, dark chinos, boots.") is True


@pytest.mark.parametrize("arm", ["0", "1"])
def test_the_gate_still_needs_three_categories(monkeypatch, arm):
    monkeypatch.setenv(CD9, arm)
    assert has_full_outfit("Dark indigo denim and a white oxford.") is False
    assert has_full_outfit("Just the denim.") is False


@pytest.mark.parametrize("arm", ["0", "1"])
def test_the_vague_mention_metric_does_not_move(monkeypatch, arm):
    """Same shape as CD7: a separate pattern consulted only by `has_full_outfit`, so
    `_BOTTOM_RE`'s second consumer does not move as a side effect of fixing a gate."""
    monkeypatch.setenv(CD9, arm)
    assert count_vague_garment_mentions("That denim jacket over a white tee with dark chinos and boots.") == 2
    assert count_vague_garment_mentions(REAL_TURNS[0]) == 0
