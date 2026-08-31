"""A1 — the image-consumption invariant, and the false positives it had to survive first.

THE RAW COUNT IS NOT THE FINDING, which is the whole reason this module is not two lines inside
`grounding`. Rolling `grounding` over every held-forward photo turn in the Phase D wave plus the
A0 runs gives 33 of 58 turns carrying no `current_image` phrase -- 56%. Most are correct. "Have
fun tonight." consumes nothing because there is nothing to consume. "What's not sitting right
for you?" is a probe the doubt ruling permits. "I can see this, but not the boots. Show me the
whole fit?" is a scoped repair and is the reference behaviour. Reporting 56% would have been the
sixth instrument-error finding of the round.

MEASURED BASELINE, hand-read, denominators stated: 58 turns with a read in hand, 25 carried a
term from it, and 9 asked him to supply what she was already holding. Eight of the nine are on
the shopping camera.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import pytest  # noqa: E402

from harness import grounding as _g  # noqa: E402
from harness import image_consumption as _ic  # noqa: E402


class _Turn(dict):
    __getattr__ = dict.get


def _read(*garments, occluded=None):
    return {
        "perception": {
            "garments": [{"role": "top", "description": g} for g in garments],
            "framing": {"occluded": occluded or [], "full_body_visible": True},
        }
    }


def _measure(turns):
    return _ic.measure(turns, _g.classify_turn)


class TestTheViolationIsAskingForWhatSheHas:
    def test_the_phase_d_case(self):
        """photo_long_session T7: vision succeeded at 9741ms and she asked him to narrate."""
        out = _measure(
            [
                _Turn(
                    n=7,
                    said="how does this look",
                    eura="Tell me what you've got.",
                    verdict=_read("navy blazer", "grey trousers"),
                )
            ]
        )
        assert out.asked_him_to_narrate, "the plan's own A1 fixture does not flag"
        assert out.asked_him_to_narrate[0]["n"] == 7

    def test_a_line_that_uses_the_read_is_not_flagged(self):
        out = _measure(
            [
                _Turn(
                    n=1,
                    said="how does this look",
                    eura="The navy blazer over grey trousers is doing the work here.",
                    verdict=_read("navy blazer", "grey trousers"),
                )
            ]
        )
        assert out.asked_him_to_narrate == []
        assert out.turns_that_used_it == 1

    def test_a_scoped_repair_is_never_a_violation(self):
        """THE RULED REPAIR BEHAVIOUR. She names the region she is missing and asks for it.

        Without this the fix would flag the one thing W1 spent a round making her do.
        """
        out = _measure(
            [
                _Turn(
                    n=2,
                    said="what about the boots",
                    eura="I can see this, but not the boots. Show me the whole fit?",
                    verdict=_read(
                        "white shirt", "grey trousers", occluded=["footwear"]
                    ),
                )
            ]
        )
        assert out.asked_him_to_narrate == [], out.asked_him_to_narrate

    def test_a_closing_is_silent_and_not_a_violation(self):
        """Reported separately so a reader can see it move, and NOT gated -- there is nothing
        to consume in "Have fun tonight", and counting it would put 9 of the round's closings
        into condition 1."""
        out = _measure(
            [
                _Turn(
                    n=6,
                    said="thanks",
                    eura="Have fun tonight.",
                    verdict=_read("navy blazer"),
                )
            ]
        )
        assert out.asked_him_to_narrate == []
        assert len(out.silent_turns) == 1

    @pytest.mark.parametrize(
        "line",
        [
            "Charcoal if you go for it. It'll slot right into what you've got.",
            "Nothing in what you've got clashes.",
        ],
    )
    def test_his_wardrobe_is_not_a_request_to_narrate(self, line):
        """THE TWO FALSE POSITIVES A HAND READ FOUND, pinned.

        The first pattern matched a bare "what you've got", which means HIS WARDROBE in both of
        these and is not a request for anything. The rule now requires the interrogative or
        imperative frame. Two in eleven is why the count is hand-read before it is quoted.
        """
        out = _measure([_Turn(n=4, said="ok", eura=line, verdict=_read("grey tee"))])
        assert out.asked_him_to_narrate == [], out.asked_him_to_narrate


class TestTheDenominatorIsEveryReadNotEveryFullRead:
    def test_a_partial_read_is_still_in_scope(self):
        """`read_is_full` was the first version and it excluded every product photo.

        A screenshot of a product page reports occlusions and full_body_visible False by
        construction, so the strict rule put all five A0 runs outside the denominator --
        including the turns where she read the garment and then asked him what it was. The
        invariant is about USING what she saw, not about having seen everything.
        """
        out = _measure(
            [
                _Turn(
                    n=1,
                    said="what brand is this",
                    eura="What is it?",
                    verdict=_read("grey pocket tee", occluded=["footwear"]),
                )
            ]
        )
        assert out.turns_with_a_read == 1
        assert out.asked_him_to_narrate, "a partial read still has to be used"

    def test_a_turn_before_any_read_is_out_of_scope(self):
        out = _measure([_Turn(n=1, said="hey", eura="What is it?", verdict=None)])
        assert out.turns_with_a_read == 0
        assert out.asked_him_to_narrate == []

    def test_the_read_carries_forward(self):
        """A follow-up is still about the last read; an instrument that skips follow-ups cannot
        see the governing diagnosis."""
        out = _measure(
            [
                _Turn(
                    n=1,
                    said="look",
                    eura="Navy blazer is right.",
                    verdict=_read("navy blazer"),
                ),
                _Turn(
                    n=2,
                    said="and the shoes",
                    eura="Tell me what you've got.",
                    verdict={},
                ),
            ]
        )
        assert out.turns_with_a_read == 2
        assert len(out.asked_him_to_narrate) == 1


class TestItIsInjectedNotImported:
    def test_no_classifier_means_no_measurement(self):
        """A partial environment reports NOTHING rather than half a measurement -- the same
        contract `coverage` and `intent_adherence` use."""
        assert _ic.measure([_Turn(n=1, eura="x", verdict=_read("tee"))], None) is None
