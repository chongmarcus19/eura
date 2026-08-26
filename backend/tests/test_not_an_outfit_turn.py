"""Post-calibration defect 6 — one loop, run on everything.

CD's scouting batch: three of five non-outfit conversations ended in an outfit lock
nobody asked for. A trend-literacy question closed "Locked. Navy overshirt, white
oxford, cream chinos, brown loafers." A proportions question closed "That is the one.
Go wear it." A career change became a two-item shopping list with a lock.

The knowledge was good in all three. The SHAPE was wrong, which is why this is prompt
architecture and not a detector: Eura has one conversational loop — propose, refine,
confirm, lock — and runs it regardless of what was asked.

The gate keys off the intent the classifier already produces, per board 41. That makes
"only HE can turn it into a build" structural rather than aspirational: the moment he
asks for an outfit the intent changes and the section stops rendering.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS, _CORE_SECTIONS, _PROMPT_SECTIONS

GATE = _CONDITIONAL_SECTIONS["not_an_outfit_turn"]


class TestGate:
    @pytest.mark.parametrize(
        "intent",
        [
            "fashion_question",
            "celebrity_style",
            "grooming_question",
            "scent_question",
            "research_request",
        ],
    )
    def test_renders_on_a_teach_me_turn(self, intent):
        assert GATE({"intent": intent})

    @pytest.mark.parametrize(
        "intent",
        [
            # He is getting dressed. This is the loop working.
            "suggest_improvements",
            "analyze_outfit",
            "rate_outfit",
            "find_complementary",
            "shop_for_item",
            # Mid-build questions about garments already on the table, and an ask with
            # a live occasion behind it. Rendering "this is not an outfit" on any of
            # these would suppress the answer he came for.
            "accessory_question",
            "check_compatibility",
            "venue_dress_code",
        ],
    )
    def test_silent_on_a_build_turn(self, intent):
        assert not GATE({"intent": intent})

    def test_reads_the_fallback_key(self):
        """`_primary_intent` is the older of the two keys and both are threaded."""
        assert GATE({"_primary_intent": "fashion_question"})

    @pytest.mark.parametrize("flag", ["outfit_locked", "user_closed"])
    def test_stands_down_once_a_stricter_section_owns_the_turn(self, flag):
        assert not GATE({"intent": "fashion_question", **{flag: True}})

    @pytest.mark.parametrize("ctx", ["not a dict", None, 17, {}, {"intent": None}])
    def test_never_raises_on_a_malformed_context(self, ctx):
        assert GATE(ctx) is False


class TestSection:
    def test_conditional_not_core(self):
        assert "not_an_outfit_turn" not in _CORE_SECTIONS
        assert "not_an_outfit_turn" in _CONDITIONAL_SECTIONS

    def test_it_says_who_is_allowed_to_turn_it_into_a_build(self):
        body = _PROMPT_SECTIONS["not_an_outfit_turn"]
        assert "ONLY HE" in body

    def test_it_carries_both_exemplar_pairs(self):
        body = _PROMPT_SECTIONS["not_an_outfit_turn"]
        assert body.count("NOT ") >= 2 and body.count("YES ") >= 2

    def test_it_covers_the_principle_reversal(self):
        """Proportions T1 said keep the halves in one colour family; T2 said a
        contrast breaks the line up nicely. Opposite claims, one turn apart, on a
        knowledge surface — C4 where C4 was never pointed."""
        assert "ONE POSITION PER CONVERSATION" in _PROMPT_SECTIONS["not_an_outfit_turn"]
