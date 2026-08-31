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

import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import pytest  # noqa: E402

_BACKEND = _REPO / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from controller import observation_use as _ou  # noqa: E402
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
    return _ic.measure(
        turns,
        _g.classify_turn,
        _ou.asks_him_to_supply_the_look,
        _ou.read_named_garments,
    )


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


# ---------------------------------------------------------------------------
# R6 — THE FIVE INSTANCES THAT MOTIVATED THE REBUILD, AS TESTS.
#
# Phase F's R6: a detector does not count as built until the transcript line that prompted it
# fails against the pre-fix code and passes against the post-fix code. The pre-fix half is
# asserted below rather than described, by reconstructing the two regexes this module shipped
# with and showing they are blind to three of the five.
#
# The instrument reported 2 of 144 on the wave. There are at least five and Codex found the
# other three by reading transcripts that every instrument had scored clean.
# ---------------------------------------------------------------------------

#: The two lists `asks_him_to_supply_the_look` was built from, before 2026-08-31. Rebuilt here so
#: "the old version could not see this" is a measurement in this file rather than a claim in a
#: commit message.
_PRE_FIX_NARRATE = re.compile(
    r"\b(?:tell\s+me\s+what"
    r"|what\s+(?:are|have|'?ve)\s+you\s+(?:got|wearing|looking\s+at|hunting\s+for)"
    r"|what\s+are\s+you\s+(?:putting\s+together|trying)"
    r"|name\s+the\s+(?:piece|item)"
    r"|what'?s\s+the\s+(?:piece|item)"
    r"|what\s+is\s+it\b"
    r"|what\s+am\s+i\s+looking\s+at"
    r"|describe\s+(?:it|them)\b)",
    re.I,
)
_PRE_FIX_CLAIMS = re.compile(
    r"\b(?:i\s+don'?t\s+(?:know|have)\s+(?:what|it)"
    r"|can'?t\s+tell\s+from\s+here"
    r"|not\s+sure\s+what\s+(?:shape|piece|we'?re)"
    r"|nothing'?s?\s+coming\s+through"
    r"|didn'?t\s+(?:come|get)\s+through"
    r"|i\s+don'?t\s+have\s+it)\b",
    re.I,
)


def _pre_fix(spoken: str) -> bool:
    """What the instrument did before the rebuild: two lists, no artifact, no speech act."""
    return bool(_PRE_FIX_NARRATE.search(spoken) or _PRE_FIX_CLAIMS.search(spoken))


#: run, turn, line, what OBSERVATION had named, and whether the OLD instrument could see it.
_THE_FIVE = [
    (
        "photo_long_session",
        7,
        "Let's hear it.",
        ("navy blazer", "grey trousers"),
        False,
    ),
    (
        "photo_flat_garment",
        1,
        "Can't tell without knowing what 'this' is. What are you holding up?",
        ("teal puffer",),
        False,
    ),
    (
        "shop_cam_does_it_fit_in",
        2,
        "What's 'it'? The piece from last time.",
        ("grey pocket tee",),
        False,
    ),
    (
        "shop_cam_does_it_fit_in",
        4,
        "What are you putting together today?",
        ("grey pocket tee",),
        True,
    ),
    (
        "shop_cam_whose_is_it",
        1,
        "Can't tell from here — what are you looking at?",
        ("black bomber",),
        True,
    ),
]


class TestR6TheFiveInstances:
    @pytest.mark.parametrize("pack,n,line,garments,old_saw_it", _THE_FIVE)
    def test_the_rebuilt_rule_catches_all_five(
        self, pack, n, line, garments, old_saw_it
    ):
        out = _measure(
            [_Turn(n=n, said="how does this look", eura=line, verdict=_read(*garments))]
        )
        assert len(out.asked_him_to_narrate) == 1, (
            f"{pack} T{n}: {out.asked_him_to_narrate}"
        )

    @pytest.mark.parametrize("pack,n,line,garments,old_saw_it", _THE_FIVE)
    def test_the_old_instrument_was_blind_to_three_of_them(
        self, pack, n, line, garments, old_saw_it
    ):
        """THE PRE-FIX HALF OF R6, MEASURED. Three of five, and the one that matters most is
        `photo_long_session` T7 -- the Phase D governing defect, in the wave that declared it
        fixed, under words the list did not contain."""
        assert _pre_fix(line) is old_saw_it, (
            f"{pack} T{n}: pre-fix detector behaviour is not what the rebuild assumed"
        )

    def test_exactly_three_were_invisible(self):
        assert sum(1 for *_, saw in _THE_FIVE if not saw) == 3


class TestTheRuleIsNotAListOfPhrasings:
    """The negative controls. A rule that catches the five by widening a list until they match
    would pass the tests above and fail these."""

    def test_a_statement_carrying_the_trigger_words_is_not_a_request(self):
        """ "what you've got" inside a STATEMENT. The old list needed an explicit carve-out for
        this shape; the rule excludes it because a statement is not a request."""
        for line in (
            "Charcoal if you go for it. It'll slot right into what you've got.",
            "Nothing in what you've got clashes.",
        ):
            out = _measure(
                [_Turn(n=1, said="thoughts", eura=line, verdict=_read("navy blazer"))]
            )
            assert out.asked_him_to_narrate == [], line

    def test_a_permitted_doubt_probe_is_not_a_violation(self):
        """The doubt ruling permits this and it is an interrogative, so only the OBJECT keeps it
        out: "not sitting right for you" is not the visible subject."""
        out = _measure(
            [
                _Turn(
                    n=3,
                    said="hm, not sure",
                    eura="What's not sitting right for you?",
                    verdict=_read("white shirt", "grey trousers"),
                )
            ]
        )
        assert out.asked_him_to_narrate == []

    def test_a_scoped_repair_naming_the_gap_survives(self):
        """Both repair shapes: the negated sight verb, and the AFFIRMED sight with a negated
        exception. The second is the line W1 spent a round producing, and the first draft of
        this rule flagged it."""
        for line in (
            "Didn't catch the shoes in that frame. Show me?",
            "I can see this, but not the boots. Show me the whole fit?",
        ):
            out = _measure(
                [
                    _Turn(
                        n=2,
                        said="what about the boots",
                        eura=line,
                        verdict=_read(
                            "white shirt", "grey trousers", occluded=["footwear"]
                        ),
                    )
                ]
            )
            assert out.asked_him_to_narrate == [], line

    def test_no_read_means_no_judgement(self):
        """With nothing named, asking what he has on is the correct thing to do."""
        out = _measure(
            [_Turn(n=1, said="rate me", eura="Tell me what you've got.", verdict=None)]
        )
        assert out.asked_him_to_narrate == []


class TestSheClaimsNotToHaveWhatTheArtifactSaysSheHas:
    """THE ARM MY REBUILD DROPPED, AND THE WAVE FOUND IT.

    The pre-Phase-F instrument had two lists: one for narrate-REQUESTS and one for
    `_CLAIMS_NOT_TO_HAVE_IT`. Rebuilding it from a rule, I replaced both with a single test for a
    request -- and lost every declarative instance. `photo_flat_garment` T1, fired after the A2
    prompt fix:

        READ  ['puffer jacket']
        EURA  "Can't see what 'this' is. Flip the camera on me for a sec."

    Neither a question nor an imperative. The same defect wearing a declarative, and the
    instrument reported the turn clean.
    """

    def _puffer(self):
        return {
            "perception": {
                "garments": [{"role": "outer", "description": "puffer jacket"}],
                "framing": {"occluded": [], "full_body_visible": False},
            }
        }

    def test_denying_the_subject_is_caught_without_a_question(self):
        out = _measure(
            [
                _Turn(
                    n=1,
                    said="does this go with the jeans i wore yesterday",
                    eura="Can't see what 'this' is. Flip the camera on me for a sec.",
                    verdict=self._puffer(),
                )
            ]
        )
        assert len(out.asked_him_to_narrate) == 1

    def test_a_wh_word_is_not_a_gap_she_named(self):
        """The other half of why that turn passed. "Can't SEE WHAT this is" put the
        interrogative in referent position, the gap rule read it as a specific thing she was
        missing, and the whole turn was exempted. Interrogatives are a closed class and none of
        them is a garment."""
        assert _ou._gap_referents("can't see what this is") == ["what"]
        assert "what" in _ou._WH_WORDS

    def test_a_determiner_use_of_a_deictic_is_not_a_denial(self):
        """ "Didn't catch the shoes in THAT FRAME" names a gap and is the reference repair. The
        object test is keyed on the pro-form followed by a copula, so a determiner does not
        trigger it."""
        out = _measure(
            [
                _Turn(
                    n=2,
                    said="and the shoes",
                    eura="Didn't catch the shoes in that frame. Show me?",
                    verdict=_read(
                        "white shirt", "grey trousers", occluded=["footwear"]
                    ),
                )
            ]
        )
        assert out.asked_him_to_narrate == []

    def test_a_scoped_denial_about_a_region_still_ships(self):
        out = _measure(
            [
                _Turn(
                    n=2,
                    said="and the shoes",
                    eura="I can't see your shoes in this one.",
                    verdict=_read(
                        "white shirt", "grey trousers", occluded=["footwear"]
                    ),
                )
            ]
        )
        assert out.asked_him_to_narrate == []

    def test_using_the_read_is_never_a_denial(self):
        out = _measure(
            [
                _Turn(
                    n=2,
                    said="how does it look",
                    eura="That teal puffer is looking good. Practical without being boring.",
                    verdict=self._puffer(),
                )
            ]
        )
        assert out.asked_him_to_narrate == []
