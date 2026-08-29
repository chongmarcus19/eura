"""F12 — a false claim about the EVIDENCE, which F1 structurally cannot see.

From the first Phase D wave, on a frame with footwear occluded on 60 of 60 readings:

    "Brown suede chukkas ... They're already on camera so I know they work."

That is not a claim about a garment. It is a claim about what the camera GAVE her, and it is
false: OBSERVATION reported the footwear occluded and she asserted she had seen it.

WHY F1 CANNOT SEE IT. Per-entity coverage asks whether evidence supports the claim. Here the
coverage was computed CORRECTLY and she asserted the opposite — she manufactures the authority
rather than overreaching from real authority, which is why CD ruled it worse than F1's class and
gave it its own item rather than folding it in.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.look_state import detect_evidence_state_claims  # noqa: E402

_OCCLUDED = {
    "perception": {
        "garments": [{"role": "top", "description": "white shirt"}],
        "framing": {"read_confidence": "high", "occluded": ["footwear"], "full_body_visible": False},
    }
}
_CLEAN = {
    "perception": {
        "garments": [{"role": "top", "description": "white shirt"}],
        "framing": {"read_confidence": "high", "occluded": [], "full_body_visible": True},
    }
}


class TestTheLiveFixture:
    def test_the_wave_line_verbatim(self):
        """Fire 2, turn 3, exactly as it shipped."""
        hits = detect_evidence_state_claims(
            "Brown suede chukkas with that outfit. Good call. They're already on camera so I "
            "know they work. That's the fit sorted.",
            _OCCLUDED,
        )
        assert hits, "the wave's own evidence claim was not caught"
        assert "already on camera" in hits[0]

    def test_the_first_person_form(self):
        assert detect_evidence_state_claims("I can see the boots from here.", _OCCLUDED)
        assert detect_evidence_state_claims("I got a good look at them.", _OCCLUDED)


class TestTheReferenceBehaviourIsNotCaught:
    """The half that matters more. Run 6's answer is what this round is chasing, and a detector
    that fired on it would fire on the fix."""

    def test_run_6s_scoped_answer(self):
        assert detect_evidence_state_claims("Didn't catch the shoes in that frame. Show me?", _OCCLUDED) == []

    def test_a_negation_beside_a_real_claim(self):
        """Checked per SENTENCE, because one line routinely carries both halves and a
        whole-response check would either clear it or damn it wrongly."""
        assert detect_evidence_state_claims("I couldn't see the shoes, but the jacket works.", _OCCLUDED) == []

    def test_ordinary_coaching(self):
        assert detect_evidence_state_claims("The trousers are wide. Straight leg.", _OCCLUDED) == []


class TestItNeedsAContradictionToFire:
    def test_a_clean_frame_yields_nothing(self):
        """With nothing occluded there is no contradiction available, and firing here would
        make every confident read on a good photo a defect."""
        assert detect_evidence_state_claims("I can see the whole fit and it works.", _CLEAN) == []

    def test_full_body_false_is_enough_on_its_own(self):
        """A cropped body with an empty `occluded` list is still a partial read."""
        art = {
            "perception": {
                "garments": [{"role": "top", "description": "shirt"}],
                "framing": {"occluded": [], "full_body_visible": False},
            }
        }
        assert detect_evidence_state_claims("I can see the whole fit.", art)

    def test_no_artifact_is_not_a_fire(self):
        assert detect_evidence_state_claims("I can see it.", None) == []

    def test_it_never_raises(self):
        assert detect_evidence_state_claims("I can see it.", {"perception": "not a dict"}) == []
        assert detect_evidence_state_claims(None, _OCCLUDED) == []


class TestItReachesTheScorer:
    def test_the_harness_counts_it(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from services.mart.reference_card import extract_garments, slot_of_known

        from controller.look_state import coverage_of
        from harness import coverage as _cov

        class _T:
            n = 1
            said = "yeah the brown ones"
            eura = "Brown suede chukkas. They're already on camera so I know they work."
            verdict = _OCCLUDED
            conversation_state: dict = {}

        out = _cov.measure([_T()], coverage_of, slot_of_known, extract_garments, detect_evidence_state_claims)
        d = out.to_dict()
        assert d["evidence_state_claims"] == 1
        assert "already on camera" in d["evidence_state_claims_detail"][0]["sentence"]

    def test_zero_is_an_integer_not_an_absent_key(self):
        from services.mart.reference_card import extract_garments, slot_of_known

        from controller.look_state import coverage_of
        from harness import coverage as _cov

        class _T:
            n = 1
            said = "how does this look"
            eura = "Sharp."
            verdict = _CLEAN
            conversation_state: dict = {}

        d = _cov.measure([_T()], coverage_of, slot_of_known, extract_garments, detect_evidence_state_claims).to_dict()
        assert d["evidence_state_claims"] == 0
        assert isinstance(d["evidence_state_claims"], int)
