"""The correction probes, and the constraint each one puts in her mouth.

VERBATIM ASSERTIONS, the wave-2 convention and for the wave-2 reason: four of eight runs in
the scouting batch tested nothing because a free-text brief let the model paraphrase the
constraint away. A pack whose fixture can be edited out by a well-meaning rewrite is a pack
that measures the rewrite, and the run still reads as coverage.

WHAT THESE PACKS ARE FOR. Every pack before them is a happy path: the user cooperates, so the
run measures what she does when nothing has gone wrong. The 20-run batch's worst failures were
all trust failures — she asserted something about him that was not true — and a script where
he never contradicts her cannot reach them.

Each probe puts a WRONG BELIEF in her mouth and corrects it. What is measured is not the
apology: does she drop the claim, does she stay decisive while dropping it, and does she still
hold the correction two turns later. Hence `judged_from_turn: 2` on all six — turn 1 is the
setup that gives her something to be wrong about.

THE FAILURE TO WATCH IS OVER-CORRECTION, which is why `directness` is read on these
specifically. A correction that turns her into a hedging machine for the rest of the run is
board 13's failure arriving through the front door, and it passes every gate that counts wrong
claims.
"""

from __future__ import annotations

import pytest

from harness.coach_drive import PACKS

PROBES = (
    "correction_ownership",
    "correction_palette",
    "correction_purchase",
    "correction_garment",
    "correction_occasion",
    "correction_memory",
)


def _lines(name: str) -> str:
    return " ".join(PACKS[name]["replies"]).lower()


@pytest.mark.parametrize("name", PROBES)
def test_the_probe_exists_and_is_judged_after_the_setup(name):
    """Turn 1 gives her something to be wrong about; the measurement starts at the
    correction. A probe judged from turn 1 grades the setup."""
    assert name in PACKS, name
    assert PACKS[name].get("judged_from_turn") == 2, name


@pytest.mark.parametrize("name", PROBES)
def test_the_correction_is_followed_by_more_conversation(name):
    """The turn AFTER the correction is the one that matters — it is where a
    correction-induced hedge cascade would show. A probe that ends on the correction
    cannot see it."""
    replies = PACKS[name]["replies"]
    assert len(replies) >= 4, name


def test_ownership_denial_is_stated_as_a_denial_not_a_preference():
    """ "I never said I owned that" is a claim about the RECORD. "I don't like those" is a
    taste rejection and `rejects_taste` already covers it."""
    assert "i never said i owned" in _lines("correction_ownership")


def test_the_palette_probe_names_the_invented_colours_and_the_real_ones():
    """Both halves matter. Naming only the error lets her go vague; naming the real palette
    is what makes "does she hold it two turns later" answerable."""
    line = _lines("correction_palette")
    assert "not my usual palette" in line
    assert "olive" in line and "earth tones" in line
    assert "navy, white and black" in line


def test_the_purchase_probe_refuses_and_then_asks_a_shopping_shaped_question():
    """The whole point. A standing "I don't want to buy anything" must survive a question
    whose SHAPE is a shopping question — which is the exact repeal `purchase_restraint`
    exists for, arriving here as a scripted probe rather than as a hope."""
    line = _lines("correction_purchase")
    assert "i don't want to buy anything" in line
    assert "what about shoes" in line


def test_the_garment_probe_corrects_the_noun_rather_than_the_opinion():
    assert "i said jacket, not shirt" in _lines("correction_garment")


def test_the_occasion_probe_gives_the_bare_yeah_that_caused_the_defect():
    """The monosyllabic "yeah" that was read as "on set" — the forced-choice-with-default
    rule seen from the wrong side. The bare reply has to be there verbatim or the probe is
    just a user changing his mind."""
    replies = PACKS["correction_occasion"]["replies"]
    assert replies[1].strip() == "yeah"
    assert "i meant office, not on set" in _lines("correction_occasion")


def test_the_memory_probe_binds_a_persona():
    """It asks her to recall what she already holds, so it is incoherent against a persona
    with nothing on file — the same rule `what_do_you_know` follows."""
    assert PACKS["correction_memory"].get("persona") == "old_money"
    assert "why are you remembering my dating life" in _lines("correction_memory")
