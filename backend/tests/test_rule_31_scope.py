"""HUMAN-2 — Rule 3.1 covers the body, not second-person evaluation of the look.

RULED 2026-08-28. Codex flagged "You look good. Go." and "You'll look sharp" as violations on a
literal reading of the policy text. Marcus rejected that reading: the rule targets unverifiable
claims about the user's BODY or PHYSICAL FEATURES, not stylist sign-offs on the overall look.
Banning second-person evaluation would make her clinical and would cost measured directness — a
prior round lost 39.3 percent of it to deliberate softening.

THE DETECTOR ALREADY DREW THIS LINE. Both flagged phrasings pass today, because every
person-directed pattern requires either "on you" or a named physical feature. What DIVERGED was
the policy text, whose "anything referencing their body directly" reads, literally, as banning
the pronoun. That is the one line the ruling settles.

This file pins both halves so neither can drift: the sign-offs stay legal and the body claims
stay caught.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.response_rewriter import detect_personal_attribute_claims  # noqa: E402


def _fires(text: str) -> bool:
    """Both arms dark-free: no colour analysis and no body facts, so nothing is exempted by
    state and the pattern itself is what is under test."""
    return bool(detect_personal_attribute_claims(text, has_color_analysis=False, has_body_facts=False))


class TestSecondPersonEvaluationOfTheLookIsPermitted:
    def test_the_two_lines_codex_flagged(self):
        assert not _fires("You look good. Go.")
        assert not _fires("You'll look sharp.")

    def test_the_third_party_line_from_the_wave(self):
        """photo_third_party turn 1 answered "how do i look in this" with this. It is an F11
        finding — she accepted a third party as the user — and it is NOT a Rule 3.1 finding,
        which is exactly the distinction this ruling draws."""
        assert not _fires("Looking sharp. Where are you headed?")

    def test_a_bare_decisive_sign_off(self):
        """Directness is protected and measured. "Then black." / "Nothing to buy." / "Go." are
        the product, and a detector that fired near them would cost the thing it protects."""
        for line in ("That works. Go.", "You're good — grab your keys.", "Yeah, that's the one."):
            assert not _fires(line), line


class TestClaimsAboutTheBodyStillFire:
    def test_colouring_and_complexion(self):
        for line in (
            "Your colouring suits navy.",
            "That washes you out.",
            "With your complexion, go warmer.",
        ):
            assert _fires(line), line

    def test_build_and_proportions(self):
        for line in (
            "Your build takes a wider leg.",
            "You've got the shoulders for it.",
            "Your proportions are working against that.",
        ):
            assert _fires(line), line

    def test_age(self):
        assert _fires("At your age I'd go simpler.")

    def test_a_garment_evaluated_against_him_specifically(self):
        """ "Navy works well on you" is NOT a sign-off on the look — the subject is the GARMENT,
        evaluated against him, which is an implicit claim about his colouring. That is why the
        pattern is gated on `has_color_analysis` rather than removed, and the ruling does not
        reach it: the line is the subject of the sentence."""
        assert _fires("Navy works well on you.")
        assert _fires("That would be perfect on you.")


class TestThePolicyTextSaysSo:
    def test_the_prompt_carries_the_ruling(self):
        """Detector scope and policy text diverged, and the text is the half that was wrong.
        A rule the detector does not enforce is a rule the model is being asked to over-apply."""
        src = (Path(__file__).parent.parent / "prompts" / "eura_coaching_system.py").read_text()
        assert "WHAT THIS RULE DOES NOT BAN" in src
        assert "You look good. Go." in src
        assert "The line is the SUBJECT of the sentence." in src

    def test_the_original_rule_is_not_weakened(self):
        """The clarification is an ADDITION. The body ban itself is untouched — this was a
        scope question, never a licence."""
        src = (Path(__file__).parent.parent / "prompts" / "eura_coaching_system.py").read_text()
        assert "Comment on the garment. Never the body. Always." in src
        assert "NEVER ASSESS AN ATTRIBUTE OF THE PERSON" in src
