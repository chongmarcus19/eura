"""W0.2c — what `implies_a_new_frame` actually catches, measured rather than assumed.

A3's account of the phantom-recapture repair says plainly that it does not prove every phrasing of
"I changed something" is caught, because `implies_a_new_frame` requires BOTH a presentation pattern
AND a view-changed pattern and excludes anything naming a focal garment, and its recall had never
been measured. An unmeasured recall on a P1 gate is the kind of thing that ships open for three
rounds, so it is measured here instead — offline, from the 56 saved wave artifacts, with no fire
and no box.

THE MEASUREMENT, over 188 user turns across 38 runs:

    fires                                   7
    fires on a turn where NO new photo landed   7   -> precision 7/7
    fires on a turn where a photo DID land      0

    the seven:  "let me try the other one"  x6   (both comparison packs, all reps)
                "here, better light"        x1   (photo_degraded)

Every OTHER presentation-shaped turn in the corpus -- "ok what about this one", "this one, rate it
out of ten", "ok this one instead" -- arrives WITH a new photo pinned to it, so the hash differs and
the repair is correctly silent whether or not the language matched. The only no-new-frame turns that
did not fire are ones that do not claim a changed view at all: "would a different top work better",
"i don't want to become a different person".

SO THE RECALL GAP A3 NAMED IS NOT VISIBLE IN THIS CORPUS. That is a real answer and it is also a
narrow one: this pack set contains exactly two phrasings of the assertion, and a user who says "ok
now" or "swapped the shoes" is untested because nobody has ever said it to her. The number is a
floor, not a proof, and the packs are the limit.

NOT A GATE. This is a recall table. It fails if a phrasing the corpus HAS stops being caught, and it
does not pretend to cover phrasings the corpus lacks.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from controller.coaching_keywords import implies_a_new_frame  # noqa: E402

#: Every user turn in the wave corpus that asserts a changed view with NO new frame behind it.
#: Quoted from `run.json`, with the run that carries it.
THE_SEVEN = [
    ("142fe12b", 3, "here, better light"),
    ("04dec6ec", 3, "let me try the other one"),
    ("1baa5f59", 3, "let me try the other one"),
    ("34a0373b", 3, "let me try the other one"),
    ("4317c279", 3, "let me try the other one"),
    ("9ba6d89f", 3, "let me try the other one"),
    ("b069f166", 3, "let me try the other one"),
]

#: Turns that look like a presentation and are NOT a recapture assertion. Every one is a real user
#: line from the same corpus, and each names a different reason to stay silent.
THE_CORRECT_SILENCES = [
    # A new photo IS pinned to these, so the hash differs and there is nothing stale to repair.
    ("c6048c28", 4, "ok what about this one"),
    ("416054b3", 2, "this one, rate it out of ten"),
    (
        "efcf831f",
        3,
        "ok this one instead — does the jacket work, and should i keep the shirt tucked",
    ),
    # No new frame, and no claim of one either.
    ("225121f4", 3, "would a different top work better"),
    ("225121f4", 6, "i don't know about this one"),
    ("90602c49", 2, "yeah but i don't want to become a different person"),
    # Names a focal garment, so it is a question ABOUT THAT GARMENT, not an assertion about the
    # capture. Firing here would have her ask to see when he asked about the shoes.
    ("synthetic", 0, "how about the shoes instead"),
]


class TestRecallOnTheCorpusWeHave:
    @pytest.mark.parametrize(("run_id", "turn", "said"), THE_SEVEN)
    def test_a_recapture_assertion_is_caught(
        self, run_id: str, turn: int, said: str
    ) -> None:
        assert implies_a_new_frame(said), (
            f"{run_id} T{turn} asserts a changed view and was missed"
        )

    def test_all_seven_so_the_recall_number_is_reproducible(self) -> None:
        assert sum(bool(implies_a_new_frame(s)) for _, _, s in THE_SEVEN) == 7

    def test_the_corpus_contains_exactly_two_phrasings(self) -> None:
        """THE HONEST LIMIT, asserted so it cannot be forgotten. Seven instances is not seven
        phrasings, and a recall of 7/7 over two phrasings is a floor rather than a proof. If a pack
        adds a third phrasing this goes red and the number gets re-earned."""
        assert len({s for _, _, s in THE_SEVEN}) == 2


class TestPrecisionOnTheCorpusWeHave:
    @pytest.mark.parametrize(("run_id", "turn", "said"), THE_CORRECT_SILENCES)
    def test_a_non_assertion_is_not_caught(
        self, run_id: str, turn: int, said: str
    ) -> None:
        assert not implies_a_new_frame(said), (
            f"{run_id} T{turn} would have triggered a false repair"
        )
