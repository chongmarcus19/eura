"""F8 — length by example, because the directive has been measured and does not work.

THE EVIDENCE FOR PREFERRING EXEMPLARS. The 30-word cap is prompt text in four places and is
enforced nowhere in code. `detect_density_overage` is detection-only by an explicit decision
record that names both rewriter-side levers as measured and rejected. And on 2026-06-03, cutting
injected content 34-60 percent did not shorten responses at all — which is what an
instruction-shaped lever failing looks like.

THEY SHIP WITH F6 OR F6'S RICHNESS ARRIVES AS LENGTH. Each exemplar names two garments across
two categories — F6's grounding floor — and lands one judgment and one fix inside the cap. That
pairing is the point: the two items pull against each other only if the exemplars show richness
without showing brevity.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.reasoner_advisor import CHOOSE_RULE  # noqa: E402

COACHING_CAP = 30


def _exemplars() -> list[str]:
    tail = CHOOSE_RULE[CHOOSE_RULE.index("THE LENGTH AND THE SHAPE") :]
    return [ln[2:].strip() for ln in tail.splitlines() if ln.startswith("- ")]


class TestTheExemplarsAreWhatTheyClaimToBe:
    def test_there_are_three_and_they_are_reachable(self):
        assert len(_exemplars()) == 3

    def test_every_one_is_inside_the_coaching_cap(self):
        """An exemplar over the cap teaches the cap is negotiable, which is worse than no
        exemplar at all."""
        for line in _exemplars():
            assert len(line.split()) <= COACHING_CAP, f"{len(line.split())} words: {line}"

    def test_marcuss_reference_line_is_carried_verbatim(self):
        """Board #3, ruled and not to be relitigated: keep one JUDGMENT, drop one THING. This
        is the line that clears the bar, and paraphrasing it here would be relitigating it."""
        assert any(
            "The bomber is cropped at the waist and the chinos are wide" in line and "Switch to straight leg" in line
            for line in _exemplars()
        )

    def test_the_scoped_answer_is_one_of_them(self):
        """Run 6's behaviour, which is the reference for a partial frame — and its presence
        here is what shows a scoped claim is SHORT, not an apology that costs words."""
        assert any("Didn't catch the shoes" in line for line in _exemplars())

    def test_the_scoped_one_names_a_single_region_on_purpose(self):
        """It is the exception to the two-garment floor and the exception is correct: a scoped
        answer is ABOUT one region it could not see, and naming a second garment would be
        padding the very line that exists to show brevity."""
        from services.mart.reference_card import extract_garments

        scoped = [ln for ln in _exemplars() if "Didn't catch" in ln][0]
        assert len(extract_garments(scoped)) == 1

    def test_a_decisive_clean_yes_is_one_of_them(self):
        """Directness is protected and measured; deliberate softening cost 39.3 percent in a
        prior round. Exemplars that only ever hedge would teach the wrong half."""
        assert any("Nothing to change" in line for line in _exemplars())

    def test_each_one_names_two_garments(self):
        """F6's floor and F8's cap in the same line. If an exemplar showed brevity without
        richness the two items would read as opposed, which is the tension CD flagged."""
        from services.mart.reference_card import extract_garments

        # The scoped exemplar is exempt by design — see the test above.
        full_reads = [ln for ln in _exemplars() if "Didn't catch" not in ln]
        for line in full_reads:
            assert len(extract_garments(line)) >= 2, f"only one garment named: {line}"


class TestTheDirectiveIsStillThereToo:
    def test_the_word_caps_were_not_removed(self):
        """The exemplars are an ADDITION. Removing the stated cap would trade a lever that is
        weak for no lever, and the caps are also what the harness control measures against."""
        src = (Path(__file__).parent.parent / "prompts" / "eura_coaching_system.py").read_text()
        assert "NEVER exceed 30 words" in src
        assert "NEVER exceed 40 words" in src
