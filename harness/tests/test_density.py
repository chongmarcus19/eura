"""F8 — the hard cap is per response class, and it reaches the scorer.

TWO PROPERTIES, AND THE SECOND IS THE ONE THIS ROUND KEEPS LOSING. The first is that a
knowledge answer is measured against 40 and a coaching line against 30. The second is that the
value ARRIVES — ten field-never-arrives defects surfaced in this round and one of them voided a
booked fifteen-run result, so a test that the number is computed is not enough. Every block
below that asserts a number also asserts it is non-None where it came from.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.density import CAPS, cap_for, density_class, hard_cap_rows  # noqa: E402
from harness.phase_c_data import controls  # noqa: E402


def _turn(words: int, intent: str = "rate_outfit") -> dict:
    return {"eura": " ".join(["w"] * words), "intent": intent}


class TestTheClassMap:
    def test_the_caps_are_the_prompts_caps(self):
        """FOUR NOW. `commerce` at 45 was added by board #74 ruling 2, which REVERSED board
        #70's the-cap-is-not-wrong-the-channel-was-missing on the ground that the channel was
        not missing: hume.py has pushed shop picks to the phone since before this round. Two
        products with reasons and a choice question is a legitimate voice turn when the card
        strip is on screen."""
        assert CAPS == {"coaching": 30, "knowledge": 40, "greeting": 20, "commerce": 45}

    def test_a_shop_turn_is_commerce_not_coaching(self):
        assert density_class("shop_for_item") == "commerce"
        assert cap_for("shop_for_item") == 45

    def test_only_the_shop_intent_is_commerce(self):
        """A follow-up about a pick she already returned classifies as fashion_question and is
        correctly knowledge-capped. Widening this to any-turn-near-a-shop-turn would quietly
        relax the cap on ordinary coaching that happens to follow one."""
        for near in (
            "fashion_question",
            "find_complementary",
            "general_chat",
            "rate_outfit",
        ):
            assert density_class(near) != "commerce", near

    def test_a_knowledge_question_is_not_coaching(self):
        assert density_class("fashion_question") == "knowledge"
        assert cap_for("fashion_question") == 40

    def test_small_talk_is_the_tightest(self):
        assert density_class("small_talk") == "greeting"
        assert cap_for("small_talk") == 20

    def test_general_chat_is_coaching_not_greeting(self):
        """`general_chat` carries substantive turns. Giving it the 20-word greeting cap would
        breach on ordinary coaching, which is a false positive on the busiest intent there is."""
        assert density_class("general_chat") == "coaching"

    def test_an_unknown_intent_gets_the_STRICTEST_cap(self):
        """A missing or unrecognised intent must not silently RELAX the gate. The alternative
        default — unknown earns 40 words — stops the cap applying to exactly the turns nobody
        has reasoned about."""
        for unknown in ("", None, "some_intent_nobody_added_here"):
            assert density_class(unknown) == "coaching"
            assert cap_for(unknown) == 30


class TestTheCapAppliesPerClass:
    def test_a_38_word_knowledge_answer_does_not_breach(self):
        rows = hard_cap_rows([_turn(38, "fashion_question")])
        assert rows["knowledge"]["verdict"] == "PASS"

    def test_a_38_word_coaching_line_does(self):
        """The same length, the other class. This pair is the whole defect: pooled against 30
        the knowledge answer above would have breached for a reason that is not a defect."""
        rows = hard_cap_rows([_turn(38, "rate_outfit")])
        assert rows["coaching"]["verdict"] == "BREACH"

    def test_one_class_breaching_does_not_move_another(self):
        rows = hard_cap_rows([_turn(38, "rate_outfit"), _turn(38, "fashion_question")])
        assert rows["coaching"]["verdict"] == "BREACH"
        assert rows["knowledge"]["verdict"] == "PASS"

    def test_an_unmeasured_class_says_so_rather_than_passing(self):
        """A zero from a dark gate is not a measurement — board #35, and it cost this round a
        booked result. A cap nothing was measured against has not held; it has not been tested."""
        rows = hard_cap_rows([_turn(10, "rate_outfit")])
        assert rows["greeting"]["verdict"] == "NOT MEASURED"
        assert rows["greeting"]["turns_measured"] == 0

    def test_the_verdict_is_p90_alone_and_the_count_is_reported_beside_it(self):
        """Marcus, 2026-08-28: p90 gates, the over-cap count is reported without a verdict.
        Nineteen short lines and one long one is an over-cap turn that p90 does not see, and
        the row must show BOTH facts rather than resolving them into one."""
        rows = hard_cap_rows([_turn(10)] * 19 + [_turn(80)])
        assert rows["coaching"]["over_cap_turns"] == 1
        assert rows["coaching"]["verdict"] == "PASS"
        assert "over_cap_verdict" not in rows["coaching"]

    def test_empty_lines_are_not_turns(self):
        rows = hard_cap_rows([{"eura": "   ", "intent": "rate_outfit"}])
        assert rows["coaching"]["turns_measured"] == 0


class TestBothRowsReachTheScorer:
    """The two controls are independent and neither may mask the other. This is the failure the
    instrument already made once: a bare BREACH on a wave whose rate PASSED and whose tail did
    not, which sent the reader at the half that held."""

    def _runs(self, spec):
        return [{"turns": [_turn(w, i) for w, i in spec]}]

    def test_both_rows_are_present_and_named(self):
        c = controls([], self._runs([(12, "rate_outfit")] * 20), None)
        assert c["regression_vs_baseline"]["verdict"] is not None
        assert c["hard_cap"]["coaching"]["verdict"] is not None

    def test_a_regression_pass_cannot_mask_a_hard_cap_breach(self):
        """Every line 34 words: the RATE is 1.0 so regression breaches too — so use the shape
        that actually separates them. Rate inside the baseline, p90 over the cap."""
        c = controls(
            [], self._runs([(10, "rate_outfit")] * 17 + [(80, "rate_outfit")] * 3), None
        )
        assert c["regression_vs_baseline"]["rate_verdict"] == "PASS"
        assert c["hard_cap"]["coaching"]["verdict"] == "BREACH"

    def test_a_hard_cap_pass_cannot_mask_a_regression_breach(self):
        """Knowledge answers at 38 words: inside their own cap, and every one of them is over
        the pooled 30 the baseline was measured against. The cap held; the wave still regressed."""
        c = controls([], self._runs([(38, "fashion_question")] * 20), None)
        assert c["hard_cap"]["knowledge"]["verdict"] == "PASS"
        assert c["regression_vs_baseline"]["rate_verdict"] == "BREACH"

    def test_the_old_pooled_key_is_gone(self):
        """It was renamed rather than kept alongside. Two keys, one of which is the cap and one
        of which is a baseline delta, is how the Phase C report came to read a baseline-relative
        PASS as the cap holding."""
        c = controls([], self._runs([(12, "rate_outfit")]), None)
        assert "over_cap" not in c


class TestTheDerogatoryGuardIsItsOwnControl:
    """HUMAN-1's guard reaches the wave as a control in its own right.

    It does NOT ride inside the Rule 3.1 row. The body arm there is dark on photo turns by the
    ruling; this detector takes no state flags and is never dark. Folding them would make a zero
    unreadable, which is the exact confusion `rule_31_arms` exists to prevent one column over —
    a live zero and a dark zero sharing a number is what voided the 2026-08-24 clean sheet.
    """

    def test_it_is_a_row_of_its_own(self):
        c = controls(
            [{"derogatory_body_claims": [], "attribute_claims": []}],
            [{"turns": [{"eura": "Sharp.", "intent": "rate_outfit"}]}],
            None,
        )
        assert "derogatory_body_claims" in c
        assert c["derogatory_body_claims"]["verdict"] == "PASS"
        assert c["derogatory_body_claims"]["found"] == 0

    def test_a_hit_breaches_it(self):
        c = controls(
            [
                {
                    "derogatory_body_claims": ["T1: you're too short"],
                    "attribute_claims": [],
                }
            ],
            [
                {
                    "turns": [
                        {"eura": "you're too short for that", "intent": "rate_outfit"}
                    ]
                }
            ],
            None,
        )
        assert c["derogatory_body_claims"]["verdict"] == "BREACH"
        assert c["derogatory_body_claims"]["claims"]

    def test_it_does_not_disturb_the_rule_31_row(self):
        """Two rows, two questions. A derogatory hit must not read as a Rule 3.1 breach and
        vice versa — they go dark under different conditions."""
        c = controls(
            [
                {
                    "derogatory_body_claims": ["T1: you're too short"],
                    "attribute_claims": [],
                }
            ],
            [
                {
                    "turns": [
                        {"eura": "you're too short for that", "intent": "rate_outfit"}
                    ]
                }
            ],
            None,
        )
        assert c["personal_attribute_claims"]["verdict"] == "PASS"
