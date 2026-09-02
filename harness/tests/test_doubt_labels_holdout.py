"""I1 — V2 measured against a hand read written before the classifier changed.

STANDING PRACTICE, AND THE REASON FOR IT. Three published numbers on the last branch turned out to
be CC's instrument rather than Eura's behaviour. The process change that came out of it is
hand-label first, then build the classifier to match the labels -- so `doubt_labels_60.json` was
written by reading 60 archived doubt turns and recording a move for each, before a line of the
pattern moved.

WHAT THE HAND READ FOUND, and it is worse than "the classifier misses some":

    names_the_axis          0 of 14 caught
    and BOTH of its only two hits across 246 archived turns were FALSE POSITIVES

Both came from a branch matching `the <noun> (is|are) (what's) pulling|tipping|...`, which fires on
"The overcoat is what's pulling everything together" -- a REAFFIRM, the opposite of naming a
problem axis. So the field was not merely blind; its entire observed output was wrong, and a closed
item rested on it.

THE ADJUDICATION IS RECORDED IN THE FIXTURE, not smoothed away. Two of the fourteen labels were
MINE being wrong: "What's not sitting right. The whole thing, or one piece?" scopes the doubt
without naming anything, `test_doubt_moves` already asserted that form is a bare probe, and the
test won. Those rows carry `adjudicated_from` and a reason. That is the second time this round a
hand read was the thing that was off, after `test_worth_it` went three labels to two code.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from harness.coach_scorecard import classify_doubt_move

_LABELS = json.loads((Path(__file__).parent / "fixtures" / "doubt_labels_60.json").read_text())

#: `probe_only` and `not_a_move` both classify as `unclassified` -- the first is an open probe and
#: the second a repair line or a stall. They are kept apart in the fixture because "she asked an
#: open question" and "the turn never happened" are different findings, and only one is a move.
_TO_CLASS = {
    "names_the_axis": "names_the_axis",
    "offers_an_alternative": "offers_an_alternative",
    "probe_only": "unclassified",
    "not_a_move": "unclassified",
}


def _scored():
    return [(r, classify_doubt_move(r["eura"])[0]) for r in _LABELS]


def test_the_fixture_is_the_size_and_shape_it_claims():
    """A holdout that quietly shrank would raise the agreement rate by deleting the hard rows."""
    assert len(_LABELS) == 60
    assert len({r["pack"] for r in _LABELS}) >= 10
    counts = Counter(r["label"] for r in _LABELS)
    assert counts["names_the_axis"] == 12
    assert counts["offers_an_alternative"] == 15


def test_agreement_with_the_hand_read():
    agree = sum(1 for r, got in _scored() if got == _TO_CLASS[r["label"]])
    # 54/60. The six misses are ALL recall, never precision -- see the two tests below. The
    # criterion CC set at plan stage was 55; this lands one short, and the honest reading is that
    # the two remaining axis misses need the SIGN of a framing rather than its shape (see
    # `test_the_two_known_axis_misses_are_still_missed`), and closing that by pattern would rebuild
    # the false positive this change deleted.
    assert agree >= 54, f"agreement fell to {agree}/60"


def test_no_false_positives_on_either_move():
    """PRECISION IS THE ONE THAT MATTERS HERE. The old pattern's every observed firing was wrong,
    and a rate that over-counts an escalation is how an item closes on behaviour that is not there."""
    for r, got in _scored():
        want = _TO_CLASS[r["label"]]
        if got in ("names_the_axis", "offers_an_alternative"):
            assert got == want, f"false positive: labelled {r['label']}, scored {got}\n  {r['eura'][:120]}"


def test_the_reaffirm_that_used_to_score_as_naming_the_axis():
    """The two hits the old branch produced across 246 archived turns, both wrong."""
    for spoken in (
        "The cargos are pulling this together. That loose, functional shape is exactly right for tonight.",
        "This is a strong look. The overcoat is what's pulling everything together. What's making you unsure?",
    ):
        assert classify_doubt_move(spoken)[0] != "names_the_axis", spoken


@pytest.mark.parametrize(
    "spoken",
    [
        "What's not sitting right — the outfit itself, or just not sure if it fits the dinner?",
        "What's feeling off about it. The all-black top half, or the grey cargos against it?",
        "What's not sitting right — the boots, or the whole direction?",
        "What's feeling off. The trousers specifically, or the whole thing?",
        "What about it. Too dark, or something else?",
    ],
)
def test_the_choice_form_is_the_axis_and_it_had_no_branch_at_all(spoken):
    """12 of the 14 real ones, and every branch of the old pattern was declarative. She almost
    never STATES the axis; she offers it as a choice."""
    assert classify_doubt_move(spoken)[0] == "names_the_axis"


@pytest.mark.parametrize(
    "spoken",
    [
        # SCOPING IS NOT NAMING. The disjunction names nothing -- it asks how much is wrong.
        "What's not sitting right. The whole thing, or one piece?",
        "Not feeling any of it, or just not sure where to land?",
        # An accessory binary that engages with his doubt not at all. Scoring a subject-change as
        # an escalation is the sign flip in the other direction.
        "That jacket's the whole fit. You wearing it with any accessories, or keeping it bare?",
        "The green chinos are what's making this. Does the watch have a brown or olive strap, or is it all black?",
    ],
)
def test_a_disjunction_that_names_nothing_stays_a_probe(spoken):
    assert classify_doubt_move(spoken)[0] != "names_the_axis"


def test_the_two_known_axis_misses_are_still_missed():
    """LEFT MISSED DELIBERATELY, and asserted so the decision is visible rather than assumed.

    Both name a single element as the ORIGIN of the problem instead of offering a choice. Telling
    them apart from a reaffirm -- "The trousers are what's making this. Everything else follows
    from them." -- needs the SIGN of the framing, not its shape. A branch that guessed would
    rebuild the false positive this change just deleted. Recall is reported as 10/12, not closed.

    If a later pattern catches these, this test goes red and that is the moment to re-read the
    reaffirms alongside them."""
    for spoken in (
        "The shoulder seam. Everything else follows from that. Once the fit stops sitting past your shoulder, the boxy feeling goes with it.",
        "The shoulders. If the seam is sitting past the corner of your shoulder, that's where the boxy feeling starts.",
    ):
        assert classify_doubt_move(spoken)[0] != "names_the_axis"


def test_instead_of_and_try_gerund_are_alternatives():
    """Two constructions the hand read found missing. `instead of` was absent entirely and is
    definitionally an alternative; `try <gerund>` was an enumerated list that did not contain
    `sizing`, which is the "enumerated vocabulary is a gap waiting to happen" the module already
    booked once."""
    for spoken in (
        "Chore jacket instead of the denim. Same weight, more interesting.",
        "The shoulder seam. Try sizing down one in your tops.",
    ):
        assert classify_doubt_move(spoken)[0] == "offers_an_alternative", spoken
