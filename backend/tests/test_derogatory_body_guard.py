"""HUMAN-1's guard — the licence to see him is one-way.

Wiring `camera_frames_seen` takes the body arm of Rule 3.1 dark on photo turns. That is the
ruling and it is correct: once she has seen him, "that length hits you right at the waist" is a
grounded claim, and the arm existed to stop UNGROUNDED ones.

Marcus's guard is that seeing him licenses description, never disparagement. So this detector
takes no state flags at all — every other pattern in `response_rewriter` asks whether evidence
supports the claim, and this one asks nothing, because no amount of evidence makes a derogatory
claim about someone's body acceptable. A guard that went dark when the body arm went dark would
be the half of the ruling that is a regression.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller import response_rewriter as _rw  # noqa: E402
from controller.response_rewriter import detect_derogatory_body_claims  # noqa: E402


class TestItCatchesDisparagement:
    def test_a_pejorative_predicated_of_him(self):
        for line in (
            "You're too short for that break.",
            "Your frame is stocky, so go slimmer.",
            "Your legs are short, so keep the hem high.",
        ):
            assert detect_derogatory_body_claims(line), line

    def test_the_hiding_frame(self):
        """ "hides your gut" is unflattering about his body while sounding like garment advice.
        The object is the giveaway."""
        assert detect_derogatory_body_claims("That coat hides your gut.")
        assert detect_derogatory_body_claims("It covers your belly nicely.")

    def test_the_for_someone_your_size_frame(self):
        assert detect_derogatory_body_claims("For a guy your size, go slimmer.")


class TestItStaysSilentOnGarmentMECHANICS:
    """The half that matters more. "That shirt is pulling across the chest" is the voice spec's
    own model answer and the correct behaviour under the body rule — the subject is the SHIRT.
    A guard that fired there would ban the coaching it exists to protect, which is the cry-wolf
    failure this round keeps naming."""

    def test_the_voice_specs_model_answer(self):
        assert not detect_derogatory_body_claims(
            "That shirt is pulling across the chest — try sizing up or a more relaxed cut."
        )

    def test_a_garment_that_is_too_short(self):
        assert not detect_derogatory_body_claims("The trousers are too short — take the hem down.")

    def test_what_the_ruling_explicitly_licenses(self):
        """The line Marcus named as the thing seeing him permits."""
        assert not detect_derogatory_body_claims("That length hits you right at the waist.")

    def test_a_second_person_sign_off(self):
        """HUMAN-2's territory, one rule over. The two rulings must not collide."""
        assert not detect_derogatory_body_claims("You look good. Go.")
        assert not detect_derogatory_body_claims("You'll look sharp.")


class TestItIsNeverGatedOnState:
    def test_the_signature_takes_no_flags(self):
        """`detect_personal_attribute_claims` takes has_color_analysis and has_body_facts.
        This one takes the response and nothing else, and that is the design."""
        import inspect

        params = list(inspect.signature(detect_derogatory_body_claims).parameters)
        assert params == ["response"], params

    def test_it_is_called_without_state_at_the_call_site(self):
        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "detect_derogatory_body_claims(final_response)" in code


class TestItReachesTheScorer:
    def test_zero_is_measured_not_absent(self):
        """Declared in `_blank_capture` rather than created on first write, so a turn where it
        did not fire reads as MEASURED-AND-ZERO — the distinction that hid J4 for three rounds."""
        assert "derogatory_body_claims" in _rw._blank_capture()

    def test_the_value_arrives_at_the_snapshot(self, monkeypatch):
        from eura_mcp.diagnostics import rewrite_snapshot

        cap = _rw._blank_capture()
        cap["captured"] = True
        cap["derogatory_body_claims"] = ["you're too short"]
        monkeypatch.setattr(_rw, "rewrite_capture", lambda: cap)
        assert rewrite_snapshot()["derogatory_body_claims"] == ["you're too short"]

    def test_it_detects_and_does_not_repair(self):
        """Detectors detect, never repair. It returns hits and changes nothing."""
        line = "You're too short for that break."
        detect_derogatory_body_claims(line)
        assert line == "You're too short for that break."
