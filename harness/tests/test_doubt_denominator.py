"""Condition 7's denominator, which was the real finding behind the doubt metric.

Phase D produced FOUR doubt turns across nineteen runs and the condition wants fifteen. That is
structural, not bad luck: only 10 of the pack registry's packs carry a turn `classify_act` calls
doubt, one turn each. At that rate fifteen needs about seventy runs.

The population is gated TWICE before the metric runs, and the second gate is easy to miss:
`classify_act`'s doubt class is narrow. "it doesn't look right to me" scores statement and "does
it really work though" scores direct_question. So a pack author who writes doubt in their own
words mostly writes turns the metric will never see.

SCRIPTED DOUBT CHANGES THE DENOMINATOR'S KIND, NOT ONLY ITS SIZE. A 90% on turns written to
contain doubt is a weaker claim than a 90% on organic ones, and both get reported separately at
wave 3. This file exists so the arithmetic behind the manifest is checkable rather than asserted.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO), str(_REPO / "backend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

pytest.importorskip(
    "controller.coaching_keywords", reason="needs the backend on the path"
)

from controller.coaching_keywords import classify_act  # noqa: E402

from harness.coach_drive import PACKS  # noqa: E402

DENSE = sorted(k for k in PACKS if k.startswith("doubt_dense"))


def _doubt_turns(spec) -> list[int]:
    return [
        i
        for i, r in enumerate(spec.get("replies") or (), 1)
        if classify_act(r) == "doubt"
    ]


class TestThePacksCarryTheDoubtTheyClaim:
    @pytest.mark.parametrize("name", DENSE)
    def test_each_dense_pack_has_three_doubt_turns(self, name):
        """Checked against the CLASSIFIER, not against the author's intent. Every reply in these
        packs was verified this way; the near-misses ("not sure about the shoes", "i don't know,
        feels off") are one word away and score statement."""
        turns = _doubt_turns(PACKS[name])
        assert len(turns) == 3, f"{name}: doubt at {turns}"

    @pytest.mark.parametrize("name", DENSE)
    def test_no_two_doubt_turns_are_consecutive(self, name):
        """The ruling has three parts and one is about CONSECUTIVE questions. A pack that
        stacked doubt turns back to back would make that sub-check unmeasurable -- what it
        measured would be an artefact of the pack rather than a behaviour."""
        turns = _doubt_turns(PACKS[name])
        gaps = [b - a for a, b in zip(turns, turns[1:])]
        assert all(g >= 2 for g in gaps), f"{name}: doubt at {turns}"

    @pytest.mark.parametrize("name", DENSE)
    def test_each_pack_ends_after_its_last_doubt_turn(self, name):
        """A doubt turn on the final reply has no following turn, so `consecutive_questions`
        cannot be scored against it and the cell is half-measured."""
        spec = PACKS[name]
        assert _doubt_turns(spec)[-1] < len(spec["replies"])


class TestTheDenominatorClearsConditionSeven:
    def test_the_registry_now_offers_at_least_fifteen_doubt_turns(self):
        """The arithmetic the wave-3 manifest rests on, checkable rather than asserted."""
        total = sum(len(_doubt_turns(spec)) for spec in PACKS.values())
        assert total >= 15, f"only {total} doubt turns exist across the whole registry"

    def test_the_dense_packs_are_why(self):
        """If someone deletes them, the condition silently goes back to needing seventy runs."""
        dense = sum(len(_doubt_turns(PACKS[n])) for n in DENSE)
        organic = sum(
            len(_doubt_turns(s))
            for k, s in PACKS.items()
            if not k.startswith("doubt_dense")
        )
        assert dense >= 9, dense
        assert organic < 15, (
            "organic doubt turns now clear the condition on their own, so the scripted packs "
            "are no longer load-bearing and the kind-of-denominator caveat can be revisited"
        )
