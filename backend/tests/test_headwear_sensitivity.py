"""C9 — headwear and medical devices are never the thing to fix. Pure: no LLM, no DB.

WHY IT NEEDED SAYING. Photo 4's subject wears a durag, and THE TASTE emitted "Replace the black
knit beanie with an oatmeal..." on a neighbouring cell. Wahab, watching the review: "It might be a
religious thing, to be fair. If it is, don't intrude on that."

The rule is not really about religion. A durag, a kufi, a turban, a hijab, a wig, a headwrap, a cap
worn every day, a brace, a hearing aid — you cannot tell faith from hair from health from habit in a
photograph, and the cost of being wrong is not a bad styling note, it is telling someone to take off
something they do not take off.

IT LANDS IN TWO PROMPTS BECAUSE TWO STAGES CAN SAY IT. THE TASTE writes the fixes; COACHING writes
the line. Banning it in one leaves the other free, and the audit's instance came from THE TASTE.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.eura_coaching_system import _CORE_SECTIONS, _PROMPT_SECTIONS
from services.reasoner.prompts import build_fit_prompt


def _fit_prompt() -> str:
    vb = {
        "direction_read": "d",
        "aesthetic": [],
        "intent": "i",
        "whats_carrying_it": "w",
        "occasion_read": "o",
        "occasion_floor": {"resolved": "pass"},
        "breaks": [{"id": "b1", "mechanic": "fit", "what": "w", "severity": "minor"}],
    }
    system, user = build_fit_prompt(vb, "taste", [], "", None)
    return system + user


def test_the_taste_stage_may_not_prescribe_headwear_away():
    """The audit's actual instance came from here — THE TASTE writes the fixes."""
    assert "NEVER A FIX THAT REMOVES HEADWEAR" in _fit_prompt()


def test_coaching_may_not_either():
    assert "remove headwear" in _PROMPT_SECTIONS["never_does"]


def test_the_rule_ships_on_every_coaching_turn():
    """never_does is a core section; a conditional one would leave the rule off on the turns that
    matter most."""
    assert "never_does" in _CORE_SECTIONS


def test_it_names_the_range_rather_than_only_religion():
    """Scoping this to "religious headwear" would leave the durag, the wig and the brace uncovered
    — and would ask the model to make exactly the judgement it cannot make from a photo."""
    rule = _PROMPT_SECTIONS["never_does"].lower()
    for token in ("durag", "hijab", "wig", "medical"):
        assert token in rule, f"{token} missing from the C9 rule"


def test_it_says_what_to_do_instead():
    """A ban with no alternative flattens the turn — the same failure the ban-list parity test
    exists to prevent. A head covering under a formal dress code is a real tension; the answer is
    to style around it, not to go quiet."""
    rule = _PROMPT_SECTIONS["never_does"]
    assert "style" in rule.lower() and "AROUND" in rule
