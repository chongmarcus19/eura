"""Pass 5A — inject_only lane garment-vocab.

The A/B winner (board id=11): prompt-prose bans did nothing (0/6 lanes); injecting
positive lane-specific garment vocab next to the user turn flipped all three lanes
(6/6). These tests lock in (a) the keyword anchor->lane mapping incl. its
womenswear / no-match fallback, and (b) that get_system_prompt actually injects the
block exactly once, before the user turn, only when a lane matches.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.eura_persona import _lane_garment_vocab, get_system_prompt


class TestLaneMapper:
    def test_three_lanes_map_to_their_vocab(self):
        assert "cargos" in _lane_garment_vocab({"synthesized_anchor": "streetwear, loud graphic pieces"})
        assert "trousers" in _lane_garment_vocab({"synthesized_anchor": "classic / clean, tailored, quiet"})
        assert "carpenter pants" in _lane_garment_vocab({"synthesized_anchor": "workwear, rugged, heavyweight"})

    def test_marcus_rugged_casual_maps_to_workwear(self):
        # Desktop's persona: "rugged-casual" overlaps workwear via the "rugged" keyword.
        assert "carpenter pants" in _lane_garment_vocab({"synthesized_anchor": "rugged-casual, utilitarian"})

    def test_noor_feminine_anchor_injects_nothing(self):
        # Menswear lanes/vocab only until Phase F — a feminine anchor must map to None.
        assert _lane_garment_vocab({"synthesized_anchor": "feminine, classic with edge"}) is None

    def test_womenswear_gender_preference_injects_nothing(self):
        assert _lane_garment_vocab({"synthesized_anchor": "streetwear graphic"}, gender_preference="womenswear") is None

    def test_no_anchor_or_empty_injects_nothing(self):
        assert _lane_garment_vocab({}) is None
        assert _lane_garment_vocab({"synthesized_anchor": ""}) is None
        assert _lane_garment_vocab(None) is None
        assert _lane_garment_vocab({"synthesized_anchor": "no idea yet"}) is None

    def test_classic_checked_last_does_not_shadow_streetwear(self):
        # A streetwear anchor that also says "clean" must still map to streetwear,
        # not classic (classic is the broadest set, checked last).
        assert "cargos" in _lane_garment_vocab({"synthesized_anchor": "clean streetwear, graphic"})


class TestInjectionIntoPrompt:
    def _ctx(self, anchor):
        ctx = {"camera_active": False, "modality": "voice", "transcript": "bar tonight, pick something"}
        if anchor is not None:
            ctx["taste_identity"] = {"confidence": 0.85, "synthesized_anchor": anchor}
        return ctx

    def test_vocab_injected_once_before_user_turn(self):
        p = get_system_prompt("fashion_question", modality="voice", coaching_context=self._ctx("streetwear graphic"))
        assert p.count("GARMENT VOCABULARY FOR THIS USER") == 1
        assert "cargos" in p
        # lands before the (first/real) user-turn marker
        assert p.find("GARMENT VOCABULARY FOR THIS USER") < p.find("User said:")

    def test_no_injection_without_a_lane(self):
        p = get_system_prompt("fashion_question", modality="voice", coaching_context=self._ctx(None))
        assert "GARMENT VOCABULARY FOR THIS USER" not in p

    def test_adversarial_transcript_does_not_double_inject(self):
        # A transcript that itself contains "User said:" must not split the injection.
        ctx = self._ctx("workwear rugged")
        ctx["transcript"] = 'he said "User said: hi"'
        p = get_system_prompt("fashion_question", modality="voice", coaching_context=ctx)
        assert p.count("GARMENT VOCABULARY FOR THIS USER") == 1
        assert "carpenter pants" in p
