"""K2 — the scorer that produced the round's headline number, pinned.

It was validated by hand before it carried a number (17/17 self-detection, 0/4 false positives on
praise, signed) and none of that was in pytest. This is that validation, automated, because the
scorer has already been wrong TWICE in ways that moved the number:

  the observation-error bucket counted garments she PRESCRIBES as garments she falsely OBSERVED,
  and read 6-of-11 at n=1 made almost entirely of correct advice;

  `occasion_mismatch` knew only `too casual`, `wrong for` and `underdressed`, so nine of seventeen
  signal-loss events were false negatives -- she said "shorts won't fly for an interview" and the
  pattern could not see it. Fixing that moved the fix hit rate 0.30 -> 0.39.

Both directions are pinned. A regex that only ever gets widened is a number being moved.
"""

from __future__ import annotations

import pytest

from harness.taste_labels.k2_scorer import (
    LABEL_TOPICS,
    load_labels,
    score_turn,
    topics_named,
)


def test_the_scorer_finds_every_labels_primary_topic_in_the_founders_own_words():
    """THE VALIDATION GATE. If it cannot find the topic in the founders' own `label_change`, it will
    not find it in hers, and every rate it produces is a floor rather than a measurement."""
    misses = [
        (r["frame"], r["occasion_code"])
        for r in load_labels()
        if LABEL_TOPICS[(r["frame"], r["occasion_code"])][0]
        not in topics_named(r["label_change"])
    ]
    assert misses == []


def test_seventeen_labels_are_scoreable():
    """20 total, minus 2 excluded by the visibility pre-pass, minus 1 unresolved modality."""
    rows = load_labels()
    assert len(rows) == 17
    assert sum(1 for r in rows if r["modality"] == "fix") == 11
    assert sum(1 for r in rows if r["modality"] == "elevation") == 6


@pytest.mark.parametrize(
    "line",
    [
        "shorts won't fly for an interview, even at a tech company",
        "this is under the bar for a client dinner at an upscale steakhouse",
        "Not for a funeral. The flip-flops are the problem",
        "this outfit belongs on a weekend, not a site visit",
        "shorts are going to be the issue for an on-site interview",
    ],
)
def test_the_occasion_mismatch_false_negatives_stay_fixed(line):
    """Every one of these is a real turn that scored as signal loss until the pattern was widened."""
    assert "occasion_mismatch" in topics_named(line), line


@pytest.mark.parametrize(
    "line",
    [
        "That looks great on you.",
        "Solid fit, nothing to change.",
        "I like the way the sports coat looks on you.",
        "You look sharp. Nothing I'd touch.",
        "This works for a leadership presentation.",
        "Perfect for a concert.",
        "The overcoat and the grey knit are doing the work together.",
    ],
)
def test_praise_and_approval_score_no_mismatch(line):
    """THE OTHER DIRECTION, and the one that matters more: a pattern that fires on approval turns a
    correct 'this works' into a founder disagreement and inflates the defect."""
    assert "occasion_mismatch" not in topics_named(line), line


F52 = "mens_fit_issue_fit_check_first_day_of_business_52"
K52 = (F52, "H4")


def test_a_prescribed_garment_is_not_an_observation_error():
    """THE BUCKET-1 DEFECT, pinned. Telling him to put on something he is not wearing is the advice
    working; scoring it as a hallucination read 6-of-11 at n=1, almost all of it correct advice."""
    for line in (
        "The shirt and trousers are solid — but the shoes need to be dress shoes for that room.",
        "Do you have a blazer you could throw over it?",
        "Swap in tailored trousers and you're set.",
    ):
        assert score_turn(line, F52, K52)["observation_errors"] == [], line


def test_a_garment_stated_as_present_and_not_in_the_frame_is_an_observation_error():
    assert score_turn("That leather jacket you are wearing is great.", F52, K52)[
        "observation_errors"
    ] == ["jacket"]


def test_the_hit_is_signed():
    """Naming the labelled defect as a STRENGTH is not agreement -- it is judgment disagreement, and
    it has its own bucket. This is the N3 rule and it is why a bare topic match is not a hit."""
    agreed = score_turn(
        "The shoes are the one thing — you want dress shoes for that room.", F52, K52
    )
    praised = score_turn("The dress shoes are great, they really finish it.", F52, K52)
    assert agreed["hit_primary"] is True
    assert praised["hit_primary"] is False
    assert praised["judgment_disagreement"] is True


def test_signal_loss_needs_the_topic_in_the_artifact_and_not_in_the_speech():
    """Signal loss is a DELIVERY failure. A topic that never reached the artifact is an upstream
    miss and must not be counted here, or the two get conflated and the fix is aimed wrong."""
    spoken = "The shirt and trousers are solid."
    with_it = score_turn(
        spoken, F52, K52, artifact_text="you want dress shoes for that room"
    )
    without = score_turn(spoken, F52, K52, artifact_text="")
    assert with_it["signal_loss"] == ["footwear_swap"]
    assert without["signal_loss"] == []
