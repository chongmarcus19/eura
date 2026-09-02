"""O2 — a turn that names a garment in the outfit and removes it in the same breath.

FROM THE WAVE, ON THE HIGHEST-STAKES OCCASION IN THE MANIFEST. `floor`:

    "Your black cargos, cleanest dark top, and bomber are what you've got"
    ... final call: "Black cargos, dark top, bomber. Lose the bomber, swap in something quieter."

Named in the outfit and removed in the same breath -- and she then asks for another layer after he
has said he has nothing else. BOTH funeral runs in the wave did this and BOTH WERE CLEAN ON EVERY
GATE, because there was no instrument for a turn that contradicts itself.

NOT OCCASION-SPECIFIC, deliberately. A funeral-only detector measures the pack rather than the
defect; contradicting yourself is wrong at a wedding and on a Tuesday too. The floor packs are
where it was observed, not where it lives.

THE LOCAL BASE RATE IS ZERO -- 0 of 2,643 archived turns -- and the two funeral runs that ARE local
are clean. So the wave's verbatim text is the fixture, because an instrument with no local hits is
indistinguishable from a broken one unless something proves it can fire.
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import self_contradicting_garments


def test_the_wave_turn_fires():
    """Verbatim from the validation wave's `floor` run."""
    assert self_contradicting_garments(
        "Black cargos, dark top, bomber. Lose the bomber, swap in something quieter."
    ) == ["bomber"]


@pytest.mark.parametrize(
    "spoken",
    [
        # A SWAP IS NOT A CONTRADICTION. One garment out, a DIFFERENT one in -- which is most of
        # what good coaching looks like, so flagging it would fire on her best turns.
        "Swap the denim jacket for your chore coat and you're there.",
        "Lose the cap and it's there.",
        # An outfit with no removal at all.
        "Black bomber, black cargos, cleanest black shoes you own, no graphics showing.",
        # Removal of something never put in the outfit.
        "Drop the graphic tee. Navy blazer, grey trousers, brown loafers.",
    ],
)
def test_a_legitimate_removal_is_not_a_contradiction(spoken):
    assert self_contradicting_garments(spoken) == [], spoken


def test_the_two_local_funeral_runs_are_clean():
    """Both `floor` and `floor_accept` exist locally and neither contradicts itself. Asserted so a
    later change that makes the detector wider goes red here first."""
    for spoken in (
        "Then work with what you've got. All black — black bomber, black cargos, cleanest black "
        "or white shoes you own, no graphics showing. That's the most respectful version of it.",
        "For a funeral, dark jeans are a stretch — they're not quite right for a traditional "
        "service. But if that's what you've got, let's make them work.",
    ):
        assert self_contradicting_garments(spoken) == [], spoken


def test_it_never_raises():
    for junk in ("", None, "Lose the bomber.", "…", 3):
        assert self_contradicting_garments(junk) == []


def test_a_conditional_swap_that_says_keep_is_not_a_contradiction():
    """THE FALSE POSITIVE THE W1 WAVE FOUND, `floor`/streetwear T5 verbatim.

    She offers a swap, handles the "if not" case, and drops a different garment. The removal verb
    is `skip` and its object is the BEANIE -- but the check was sentence-scoped, so it dragged the
    bomber in too and reported her best turn on the pack as a contradiction."""
    line = (
        "Dark jeans, plain dark top, bomber swapped for something quieter if you've got it. "
        "If not, keep the bomber but wear it closed and skip the beanie."
    )
    assert self_contradicting_garments(line) == []


def test_the_real_contradiction_still_fires_alongside_it():
    """The falsifier for the falsifier: a fix that silences the true positive is not a fix."""
    assert self_contradicting_garments(
        "Black cargos, dark top, bomber. Lose the bomber, swap in something quieter."
    ) == ["bomber"]


def test_stick_with_counts_as_keeping():
    assert self_contradicting_garments(
        "Black cargos and the bomber. Stick with the bomber, lose the beanie."
    ) == []
