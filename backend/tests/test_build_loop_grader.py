"""Unit tests for the build-loop turn grader (eura_mcp/build_loop.py).

Covers the pure, dependency-free heuristics only (proposed_items / named_specific /
asked_gap) against the build-loop spec §0 dinner/henley scenario. Does NOT call
grade()/capability_leak — that lazily imports the controller stack (heavy + network),
which the live MCP already has loaded but a unit test should not pull.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from eura_mcp import build_loop as b

PROPOSE = "I'd do them with a black henley, tucked, and boots. Got a henley up top?"
SUBSTITUTE = "A plain black tee works — henley's just a touch cleaner. Tuck it, push the sleeves."
HOLD = "Boots. Dark, clean. That's the look."
GENERIC = "Pair them with a nice top and good shoes — you'll look great."
INTERROGATE = "What else do you have up top? And what shoes?"


def test_propose_names_specific_pieces_and_one_gap_question():
    assert b.named_specific(PROPOSE)
    assert b.proposed_items(PROPOSE) == ["henley", "boots"]
    assert b.asked_gap(PROPOSE)


def test_substitute_is_specific_and_holds_without_question():
    assert b.named_specific(SUBSTITUTE)
    assert "tee" in b.proposed_items(SUBSTITUTE)
    assert not b.asked_gap(SUBSTITUTE)


def test_hold_completes_with_specific_piece_no_reopen():
    assert b.named_specific(HOLD)
    assert "boots" in b.proposed_items(HOLD)
    assert not b.asked_gap(HOLD)


def test_generic_default_is_not_specific_and_asks_nothing():
    assert not b.named_specific(GENERIC)
    assert b.proposed_items(GENERIC) == []
    assert not b.asked_gap(GENERIC)


def test_interrogation_is_not_a_single_gap_question():
    # two questions -> not a clean single gap question
    assert not b.asked_gap(INTERROGATE)


def test_longest_match_wins_no_duplicate_boots():
    # "chelsea boots" should not also report bare "boots"
    items = b.proposed_items("Try chelsea boots with it.")
    assert "chelsea boots" in items
    assert "boots" not in items
