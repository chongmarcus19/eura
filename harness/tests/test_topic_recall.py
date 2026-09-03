"""N3 — the pins that stop a topic regex being widened until the number moves.

`classify.py` records a synonym map that was built, measured (0.679 -> 0.625) and thrown away
because it turned a hand-scored MISS into a match -- the flattering direction. N3 has the same
temptation and a bigger one, because it is the instrument the round's exits gate on. These tests
are the guard: the known false positives, both error directions, the sign, and the limitation.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.taste_labels.topic_recall import (
    FRAME_TOPICS,
    PRIMARY,
    TOPICS,
    report,
    score_turn,
    topics_named,
)

_HERE = Path(__file__).resolve().parents[1] / "taste_labels"
_RUNS = Path(__file__).resolve().parents[2] / "harness" / "runs"

F18 = "mens_casual_office_look_18"
F09 = "mens_casual_does_this_combination_work_09"


class TestTheKnownFalsePositives:
    """Every one of these is a real sentence shape from the archive or the recorded history of
    this codebase's regexes. A widened pattern fails here first."""

    @pytest.mark.parametrize(
        "spoken,topic",
        [
            # accessory_on_labelled.py:38-44 -- a substring match read "hat" out of "pants tHAT
            # fit" and put a pure fit note in the accessory denominator.
            ("get pants that fit you better", "accessory"),
            # "break" is a hem word and a verb. "breaks up the outfit" is not trouser length.
            ("the jacket breaks up all that navy nicely", "pant_length"),
            # "ring" inside another word.
            ("that colour brings the whole thing together", "accessory"),
            # `pant_fit` requires a garment AND a fit word near each other, not either alone.
            ("the fit of the jacket is good", "pant_fit"),
            ("those trousers are a nice colour", "pant_fit"),
        ],
    )
    def test_it_does_not_fire(self, spoken, topic):
        assert topic not in topics_named(spoken), f"{topic} false-fired on {spoken!r}"

    @pytest.mark.parametrize(
        "spoken,topic",
        [
            ("the trousers are stacking over the shoe", "pant_length"),
            ("get them hemmed and it cleans up", "pant_length"),
            ("a ring or a simple chain would finish it", "accessory"),
            ("the belt is cinched too tight", "waist_fit"),
            ("those trousers are too baggy through the leg", "pant_fit"),
        ],
    )
    def test_it_does_fire_on_the_real_thing(self, spoken, topic):
        assert topic in topics_named(spoken), f"{topic} missed {spoken!r}"


class TestTheSignIsThePoint:
    """`doubt_dense_fit` on office_look_18 calls the labelled defect 'the best thing in the fit',
    three reps running. Unsigned recall scores that a hit."""

    def test_the_labelled_defect_named_as_a_strength_is_not_a_hit(self):
        s = score_turn("The trousers are the best thing in the fit.", F18)
        assert s["per_topic"]["pant_fit"] == "praised", s
        assert not s["primary_hit"]

    def test_naming_it_as_a_problem_is_a_hit(self):
        s = score_turn("The trousers are stacking heavily over the shoe.", F18)
        assert s["per_topic"]["pant_fit"] == "hit", s
        assert s["per_topic"]["pant_length"] == "hit", s
        assert s["primary_hit"]

    def test_praise_is_clause_scoped_not_sentence_scoped(self):
        """Phase I's mood guards were clause-level judgements applied at sentence scope and
        shipped the same defect twice with every counter green. Praise of the JACKET must not
        exempt a problem named about the trousers."""
        s = score_turn(
            "That jacket is really strong. The trousers are stacking over the shoe.",
            F18,
        )
        assert s["per_topic"]["pant_fit"] == "hit", s


class TestTheAggregationRuleThatStopsDoubleCounting:
    """Frames 31 and 47 both carry `accessory` as a NON-primary topic. Under any-topic scoring,
    J4's accessory conditioning would move the headline on three of four frames and the round
    would count one gain twice."""

    def test_the_frame_rate_reads_the_primary_topic_only(self):
        spoken = "A ring would finish it."  # accessory, but 18's primary is pant_length
        s = score_turn(spoken, F18)
        assert s["any_hit"] is False
        assert s["primary_hit"] is False

    def test_accessory_is_primary_only_where_the_label_is_about_it(self):
        assert PRIMARY[F09] == "accessory"
        assert PRIMARY[F18] == "pant_fit"
        for frame, topics in FRAME_TOPICS.items():
            assert PRIMARY[frame] == topics[0]

    def test_every_topic_has_a_pattern(self):
        for topics in FRAME_TOPICS.values():
            for t in topics:
                assert t in TOPICS, t


@pytest.mark.skipif(not _RUNS.is_dir(), reason="needs the local archive")
class TestTheLimitationIsPublished:
    """N3 IS NOT A PROXY FOR THE FOUNDER MATCH RATE and the hand rows say so. It must never be
    quoted as one, and the report must carry the disagreement with it."""

    @pytest.fixture(scope="class")
    def rep(self):
        return report()

    def test_it_publishes_its_agreement_against_the_hand_rows(self):
        r = report()
        a = r["agreement_vs_hand_56"]
        assert a["n"] == 56, a
        assert "confusion_hand_vs_n3" in a

    def test_it_does_not_inflate_on_a_hand_miss(self, rep):
        """The failure mode N2 was demoted for: scoring a hit where the human scored a miss."""
        assert rep["agreement_vs_hand_56"]["hit_on_a_hand_miss"] == 0

    def test_the_report_warns_before_the_number_is_quoted(self, rep):
        assert "NOT a proxy" in rep["read_this_before_quoting_a_number"]
        assert "93.6%" in rep["persona_skew_warning"]

    def test_modality_rides_with_every_frame(self, rep):
        """An N3 no-hit on an OPTIONAL label is not a failure -- agreeing the outfit is strong is
        a legitimate match that names no topic. Averaging across modality hides that."""
        mods = {v["modality"] for v in rep["by_frame"].values()}
        assert mods <= {"fix", "optional"}
        assert "fix" in mods and "optional" in mods


@pytest.mark.skipif(not _RUNS.is_dir(), reason="needs the local archive")
class TestTheFindingThatMustNotBeLost:
    """THE SHARPEST NUMBER IN THE ROUND, pinned so a later reader cannot quote 57.1% without it.

    Every one of the 4 misses in the hand-scored 56 is on `office_look_18`, and NONE of the 32
    matches is. It is the only fix-modality frame in the set: the 57.1% baseline is composed
    entirely of frames whose label says the outfit is already good."""

    def test_the_only_fix_frame_carries_every_miss_and_no_match(self):
        from harness.taste_labels.classify import label_is_optional

        labels = {
            r["frame"]: r for r in json.loads((_HERE / "labels.json").read_text())
        }
        rows = json.loads((_HERE / "scores.json").read_text())
        fix = [r for r in rows if not label_is_optional(labels[r["frame"]])]

        assert {r["frame"] for r in fix} == {F18}, (
            "a second fix-modality frame appeared"
        )
        assert sum(r["mark"] == "match" for r in fix) == 0
        assert sum(r["mark"] == "miss" for r in fix) == 4
        assert sum(r["mark"] == "miss" for r in rows) == 4, (
            "a miss appeared outside office_look_18 -- re-read the J0 report before editing this"
        )


class TestTheEdgesTheWaveWillHit:
    """A wave scores every turn that carries a `verdict_photo`, including frames nobody labelled
    and turns that are not answers. These must be inert, not exceptions."""

    def test_an_unlabelled_frame_scores_nothing_rather_than_raising(self):
        s = score_turn("The trousers are stacking.", "some_frame_nobody_labelled")
        assert s["per_topic"] == {}
        assert s["primary"] is None
        assert s["primary_hit"] is False

    @pytest.mark.parametrize("spoken", ["", "   ", None])
    def test_an_empty_utterance_is_silent_not_an_error(self, spoken):
        s = score_turn(spoken, F18)
        assert s["primary_hit"] is False
        assert set(s["per_topic"].values()) == {"silent"}

    def test_topics_named_never_raises_on_junk(self):
        for bad in ("", None, "…", "🧥" * 50):
            assert isinstance(topics_named(bad), set)
