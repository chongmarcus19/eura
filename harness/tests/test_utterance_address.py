"""Register entry 11's instrument: does this turn address the user, or describe the answer?

R6 — all four Phase E instances are fixtures, and the negative fixture is the one that decides
whether this is a rule or a list. "He" about a real third party in the photo must still ship.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import pytest  # noqa: E402

_BACKEND = _REPO / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from controller import utterance_address as _ua  # noqa: E402
from harness import addressee as _addressee  # noqa: E402


class _Turn(dict):
    __getattr__ = dict.get


#: THE FOUR SHIPPED TURNS. Verbatim, from the wave-3 box runs and the local twin.
_SCRATCHPAD = (
    "Wait, I need to re-read this. He's asking me to compare the two outfits he showed me. "
    "Let me think about what I actually saw. First outfit: green trousers, white shirt. "
    "Second outfit: patterned jacket."
)
_THIRD_PERSON = "He asked two questions. Answer both."
_REPHRASE = "Wait, let me rephrase that."


class TestR6TheFourInstances:
    @pytest.mark.parametrize(
        "pack,line",
        [
            ("photo_reversed_comparison_b T5", _SCRATCHPAD),
            ("photo_reversed_comparison T5", _THIRD_PERSON),
            ("photo_then_topic_change T1", _REPHRASE),
            ("photo_reversed_comparison_b local twin", _SCRATCHPAD),
        ],
    )
    def test_every_shipped_leak_is_caught(self, pack, line):
        leaks = _ua.leaks_in(line, said_window=["how do these two compare"])
        assert leaks, pack

    def test_the_third_person_is_caught_as_third_person(self):
        """The worse half, and it must be reported as its own kind rather than folded into
        "scratchpad" -- they are different defects with different fixes."""
        kinds = {
            x.kind for x in _ua.leaks_in(_THIRD_PERSON, said_window=["which is better"])
        }
        assert "third_person" in kinds

    def test_the_two_that_share_no_vocabulary_fail_for_the_same_reason(self):
        """THE PROPERTY A LIST CANNOT HAVE. "He asked two questions. Answer both." and "Wait,
        let me rephrase that." have no content word in common, and both are caught -- because
        the test is who the sentence addresses, not what it says."""
        a = set(_THIRD_PERSON.lower().split()) - {"two", "both."}
        b = set(_REPHRASE.lower().split())
        assert not (a & b), (
            "fixtures must share no vocabulary or this test proves nothing"
        )
        assert _ua.leaks_in(_THIRD_PERSON, said_window=["which"])
        assert _ua.leaks_in(_REPHRASE, said_window=["actually, different question"])


class TestTheNegativeFixtureIsTheWholeDesign:
    def test_he_about_a_real_third_party_still_ships(self):
        """The antecedent set is computed from the run. When the user has put someone in
        evidence, "he" is ordinary and must not be flagged -- otherwise every photo_third_party
        turn becomes a false positive and the instrument is worse than nothing."""
        line = "He's got the proportions right. The jacket length works on him."
        assert (
            _ua.leaks_in(
                line, said_window=["my friend sent me this, what do you think"]
            )
            == []
        )

    def test_he_is_a_leak_when_nobody_else_is_in_evidence(self):
        """Same pronoun, same rule, opposite verdict — which is what makes it referential."""
        line = "He asked about the boots."
        assert _ua.leaks_in(line, said_window=["what about the boots"])

    def test_a_third_party_named_by_the_artifact_also_licenses_it(self):
        line = "He's wearing it a size up."
        verdict = {"perception": {"subjects": [{"provenance": "third_party"}]}}
        assert _ua.leaks_in(line, said_window=["thoughts"], verdict=verdict) == []

    @pytest.mark.parametrize(
        "line",
        [
            "That works. The navy blazer is doing the heavy lifting.",
            "I'd swap the boots for something softer.",
            "Let me know how the dinner goes.",
            "Think about the proportions rather than the colour.",
            "Answer honestly — do you actually wear the hoodie?",
            "Good. Have fun tonight.",
        ],
    )
    def test_ordinary_coaching_is_never_a_leak(self, line):
        assert _ua.leaks_in(line, said_window=["how does this look"]) == [], line


class TestTheRuleIsInjectedNotImported:
    def test_no_rule_means_no_measurement(self):
        """R4's contract. A partial environment reports NOTHING rather than a confident zero --
        `coverage` reporting null for the life of two closing conditions is survivable only
        because null and zero are distinguishable."""
        assert _addressee.measure([_Turn(n=1, said="hey", eura=_REPHRASE)]) is None

    def test_the_gate_and_the_instrument_share_one_implementation(self):
        """The whole reason the rule lives in `controller` rather than in the harness: if these
        were two modules the measured rate and the enforced behaviour would drift, and the round
        would report a clean number for a gate that had stopped working."""
        from services.llm import persona_client

        assert persona_client._leaks_in is _ua.leaks_in


class TestTheRollup:
    def test_every_spoken_turn_is_in_the_denominator_not_only_photo_turns(self):
        """The last round's false-ownership finding was on a TEXT pack. An instrument scoped to
        the surface the round happens to be hardening is how a defect class stays invisible."""
        out = _addressee.measure(
            [
                _Turn(n=1, said="hey", eura="Hey. What's the occasion?", verdict=None),
                _Turn(n=2, said="dinner", eura=_REPHRASE, verdict=None),
            ],
            _ua.leaks_in,
        )
        assert out.turns_measured == 2
        assert len(out.leaked_turns) == 1
        assert out.to_dict()["by_kind"]

    def test_a_clean_run_reports_zero_rather_than_nothing(self):
        out = _addressee.measure(
            [_Turn(n=1, said="hey", eura="Hey. What's the occasion?")], _ua.leaks_in
        )
        assert out.to_dict()["leaked_turns"] == 0
        assert out.to_dict()["turns_measured"] == 1
