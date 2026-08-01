"""Situation layer conditional reads + needs_clarification signal (board #467b).

When the stated occasion is AMBIGUOUS across formality levels ("a night out" = beach bar OR upscale
lounge) and the outfit is right for one reading but not another, the situation stage emits
occasion_fit='conditional' + needs_clarification + hinges_on + clarifying_question instead of
guessing the strict reading. This PR emits the SIGNAL and voices the conditional read; board #467c
wires the defer-and-ask + partial re-run that CONSUMES needs_clarification.
"""

from __future__ import annotations

from controller.handlers.rating_handlers import _build_fork_rating_user_msg
from services.reasoner.config import derive_disposition
from services.reasoner.pipeline import _map_situation_block


# --- parser: the conditional read + signal round-trips, guarded --------------------------------
def test_map_situation_block_reads_conditional_signal():
    sb = _map_situation_block(
        {
            "occasion_fit": "conditional",
            "what_clashes": "",
            "bridge": "great for a beach bar; dress it up for somewhere upscale",
            "needs_clarification": True,
            "hinges_on": "venue formality",
            "clarifying_question": "where are you headed tonight?",
        }
    )
    assert sb.occasion_fit == "conditional"
    assert sb.needs_clarification is True
    assert sb.hinges_on == "venue formality"
    assert sb.clarifying_question == "where are you headed tonight?"


def test_needs_clarification_ignored_without_a_conditional_fit():
    # a model that sets the flag on a non-conditional read must NOT trigger a spurious ask
    sb = _map_situation_block(
        {"occasion_fit": "on", "needs_clarification": True, "hinges_on": "venue formality", "clarifying_question": "x?"}
    )
    assert sb.needs_clarification is False
    assert sb.hinges_on == "" and sb.clarifying_question == ""


def test_map_situation_defaults_when_signal_fields_absent():
    sb = _map_situation_block({"occasion_fit": "on"})  # legacy shape, pre-#467b
    assert sb.needs_clarification is False
    assert sb.hinges_on == "" and sb.clarifying_question == ""


# --- disposition: 'conditional' is the non-committal 'almost' interim (until #467c) ------------
def test_conditional_derives_almost():
    assert derive_disposition("conditional", None) == "almost"
    assert derive_disposition("conditional", "minor") == "almost"
    assert derive_disposition("off", None) == "no"  # only 'off' still vetoes


# --- narrator: a conditional read ENGAGES and voices the bridge, not a prod fallback -----------
def _conditional_verdict(bridge):
    return {
        "derived": {"disposition": "almost"},
        "subject": {"occasion": "a night out"},
        "situation_block": {
            "occasion_fit": "conditional",
            "bridge": bridge,
            "what_clashes": "",
            "needs_clarification": True,
            "hinges_on": "venue formality",
            "clarifying_question": "where are you headed tonight?",
        },
        "verdict_block": {
            "verdict": {"judgment": "clean, well-made"},
            "whats_carrying_it": "the linen shirt",
            "breaks": [],
        },
        "fit_block": {"fixes": []},
    }


def test_conditional_read_engages_via_bridge():
    v = _conditional_verdict("great for a beach bar; dress it up for somewhere upscale")
    msg = _build_fork_rating_user_msg(v, "how's this look", "a night out", False, True)
    assert msg is not None  # engages (conditional is occasion-driven), not a prod fallback
    assert "dress it up for somewhere upscale" in msg  # the conditional dependency is voiced
