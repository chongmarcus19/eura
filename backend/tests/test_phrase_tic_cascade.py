"""C2 — the tic families that survived, and the reason they survived. Pure: no LLM, no DB.

THE ORDERING BUG IS THE INTERESTING PART. scrub_phrase_tics collects every CUT and SWAP candidate
against the ORIGINAL text in one pass, which is deliberate: it is what lets overlapping spans be
de-duplicated against each other. But a CUT can CREATE a SWAP opportunity that pass cannot see, and
the swaps are anchored clause-finally on purpose (so "the tailoring is doing a lot FOR THE
SHOULDERS" survives, because it is saying something specific). Put a tic next to another tic and the
anchor does not match; the cut then removes the neighbour and leaves the tic behind, in the finished
line, having run the scrub.

So the tic survived precisely when it appeared NEXT TO another tic — which is the common case in a
line that has any of this register in it at all.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.response_rewriter import scrub_phrase_tics


def test_a_cut_that_exposes_a_swap_is_still_swapped():
    """The measured case. Before the fixed-point loop this returned "The jacket is doing a lot." —
    the scrub ran, reported success, and left the tic in place."""
    assert scrub_phrase_tics("The jacket is doing a lot without trying.") == "The jacket is the strongest part."


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("That blazer is doing exactly what you need.", "That blazer is right."),
        ("That blazer is doing exactly what you need tonight.", "That blazer is right tonight."),
    ],
)
def test_the_families_the_prompt_banned_and_could_not_hold(said, expected):
    """All five are on the founders' C2 list and all five were banned in both prompt copies already.
    The prompt not holding is this module's founding premise — "4 A/B iterations proved Haiku
    ignores prompt-level phrase bans regardless of format/position"."""
    assert scrub_phrase_tics(said) == expected


def test_number_agreement_survives_every_new_swap():
    """The verb is CAPTURED, never assumed. A fixed replacement string would be wrong half the
    time — "the socks IS what makes this work"."""
    assert scrub_phrase_tics("The socks are doing exactly what you need.") == "The socks are right."
    assert scrub_phrase_tics("The sock is doing exactly what you need.") == "The sock is right."


def test_a_specific_sentence_is_left_alone():
    """The clause-final anchor is what separates the tic from ordinary English, and the fixed-point
    loop must not erode it. "doing a lot FOR THE SHOULDERS" is saying something."""
    said = "The tailoring is doing a lot for the shoulders."
    assert scrub_phrase_tics(said) == said


def test_the_loop_terminates_on_pathological_input():
    """Bounded at three passes so a future self-feeding rule cannot spin."""
    said = "is doing a lot. " * 40
    assert isinstance(scrub_phrase_tics(said), str)


def test_an_untouched_line_is_returned_unchanged():
    said = "I like the way that sport coat sits on you."
    assert scrub_phrase_tics(said) == said


def test_the_swaps_this_module_does_not_make_and_why():
    """SCOPE CORRECTED AFTER MEASUREMENT. The first version of C2 swapped four phrases on the claim
    they were "on the founders' list". They were not — I measured them on the fixture, and counted
    over the baseline's 120 coaching draws they are: "doing exactly what you need/want" 11,
    "doing everything" 13, "doing too much" 0, "the one thing missing" 0.

    The two zeroes were speculative. An unmeasured swap is pure downside in a pass that runs on
    every coaching turn — one more pattern that can mangle an ordinary sentence for no observed
    benefit.

    "doing everything" is frequent and is still not swapped, because
    test_pipeline_vocabulary_leak::test_ordinary_language_is_untouched pins it as real speech. That
    file retires a control only on a founder ruling, and a measurement of my own is not one."""
    for untouched in (
        "The scarf is doing too much.",
        "Dress shoes are the one thing missing.",
        "Those peak lapels are doing everything.",
    ):
        assert scrub_phrase_tics(untouched) == untouched, untouched
