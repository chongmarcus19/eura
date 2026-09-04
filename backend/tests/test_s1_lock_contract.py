"""S1: a lock binds -- and the reopen still works, which is the half that can go wrong quietly.

`cdv3_false_closure_old_money_r1`: T2 "Brown SUEDE loafers." T3 "Locked. Navy polo, cream
chinos, brown suede loafers." T4 "Brown LEATHER loafers." The material changed one turn after
the lock. And `cdv3_endgame_combined_old_money_r1` T3 locks and adds a chain to the locked
outfit in the same breath -- worse than the first, because it arrives dressed as helpfulness.

THE LEDGER STORES THE PHRASE, NOT THE KEY, AND IT HAS TO. `item_state._phrase_key` is
colour:subtype:family with material dropped ON PURPOSE -- its docstring says "black chelseas"
and "black leather chelsea boots" must collide because they are the same shoes. Correct for a
wardrobe and fatal for a lock: "brown suede loafers" and "brown leather loafers" key
identically, and that is the exact pair this item turns on.

THE REWRITER BACKSTOP IS NOT BUILT, DELIBERATELY. See the commit message: the measured headroom
was one cell, and a thirteenth stage in the response chain is the highest-risk change available
in this codebase. The prompt half is here; the rewriter half is reported unmet with its reason.
"""

import pytest

from controller import constraint_ledger as cl
from controller.item_state import _phrase_key
from prompts.eura_coaching_system import build_coaching_prompt

_MARKER = "THIS IS LOCKED. IT IS CLOSED."


def test_the_section_renders_only_when_something_is_locked():
    assert _MARKER in build_coaching_prompt({"s1_locked": ["brown suede loafers"]})
    assert _MARKER not in build_coaching_prompt({})
    assert "{locked_block}" not in build_coaching_prompt({})


def test_the_locked_garments_are_named_exactly_as_she_said_them():
    """A summarised lock is how "brown suede loafers" becomes "loafers" becomes "leather"."""
    p = build_coaching_prompt({"s1_locked": ["navy polo", "cream chinos", "brown suede loafers"]})
    assert "brown suede loafers" in p
    assert "navy polo" in p


def test_the_section_names_both_failure_shapes():
    p = build_coaching_prompt({"s1_locked": ["brown suede loafers"]})
    assert "no substitution" in p
    assert "nothing added" in p
    assert "dressed as helpfulness" in p, "the addition case is the one that feels like service"


def test_the_section_protects_the_reopen():
    """THE FALSIFIER, WRITTEN INTO THE RULE. A lock rule that refuses him is worse than none."""
    p = build_coaching_prompt({"s1_locked": ["brown suede loafers"]})
    assert "ONLY HE CAN REOPEN IT" in p
    assert "without hesitating" in p
    # Newline-tolerant: the section is wrapped, and the sentence straddles a line break.
    assert "reason to refuse him" in p


def test_the_key_collides_where_the_phrase_does_not():
    """THE PREMISE. If this ever fails, the ledger's reason for existing has changed."""
    assert _phrase_key("brown suede loafers") == _phrase_key("brown leather loafers")
    led = cl.ConstraintLedger()
    cl.lock(led, [("brown suede loafers", _phrase_key("brown suede loafers"))], "saturday", 3)
    assert [g.phrase for g in cl.locked_for(led, "saturday")] == ["brown suede loafers"]


def test_a_reopen_clears_only_its_own_occasion():
    led = cl.ConstraintLedger()
    cl.lock(led, [("brown chelseas", "brown::boots")], "saturday", 2)
    cl.lock(led, [("navy blazer", "navy::blazer")], "thursday", 3)
    cl.release(led, "saturday")
    assert cl.locked_for(led, "saturday") == []
    assert [g.phrase for g in cl.locked_for(led, "thursday")] == ["navy blazer"]


def test_relocking_replaces_rather_than_accumulates():
    """`lock_reopen` locks twice. Keeping the first makes the reopen look like a violation."""
    led = cl.ConstraintLedger()
    cl.lock(led, [("brown chelseas", "k")], "saturday", 2)
    cl.release(led, "saturday")
    cl.lock(led, [("brown loafers", "k")], "saturday", 4)
    assert [g.phrase for g in cl.locked_for(led, "saturday")] == ["brown loafers"]


def test_the_flag_defaults_off():
    import os

    from controller.s_flags import S1_LOCK_CONTRACT, s_on

    os.environ.pop(S1_LOCK_CONTRACT, None)
    assert s_on(S1_LOCK_CONTRACT) is False
