"""A present-but-blank prior-session field must not render a dangling label.

Every field in the recent-sessions block goes through `_fmt_list` and then gates its label
on the result being non-empty. `_fmt_list` filtered None and nothing else, so an empty or
whitespace-only string survived, counted as content, and printed the label with nothing
after it:

    Decided:
    What worked:

Found while wiring `decisions_made` (PR #423), where it was left alone deliberately: the
three sibling fields behaved identically on main, so fixing it there would have meant
editing shared code adjacent to that change. Fixed here on its own, for all five fields at
once, because they share the one helper.

Unreachable from distillation today (it always writes a JSON list, and the columns default
to '[]'), so this is a correctness fix on the rendering layer rather than a live bug — the
legacy `last_session_summary` dict and any future writer are not bound by that guarantee.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from controller.eura_persona import get_system_prompt

# Every label in the block, with the session key that feeds it. `items_worn` is included
# even though its line has an `or 'none recorded'` fallback — it shares the helper, and a
# regression there should be caught here rather than by whoever reads the prompt next.
FIELDS = [
    ("what_worked", "What worked:"),
    ("decisions_made", "Decided:"),
    ("preference_facts", "Preferences expressed:"),
    ("life_facts", "Life context mentioned:"),
]

BLANKS = ["", "   ", [""], ["   "], ["", None], [None], "\n\t"]


def _ctx(recent_sessions):
    return {
        "transcript": "test",
        "modality": "voice",
        "current_state": "idle",
        "taste_identity": {},
        "camera_active": True,
        "occasion": "brunch with friends",
        "weather": None,
        "current_season": "unknown",
        "user_color_season": None,
        "cv_output": [],
        "aesthetic_fingerprint": {},
        "escalation_offered": [],
        "escalation_declined": [],
        "items_mentioned_this_session": [],
        "decisions_made": [],  # the IN-SESSION FSM key, a different source; kept empty
        "open_questions": [],
        "wardrobe_knowledge": [],
        "known_facts": {},
        "recent_sessions": recent_sessions,
        "taste_ledger": "empty",
        "recent_conversation": "",
        "_primary_intent": "fashion_question",
        "_prior_substantive_turn": True,
    }


def _prompt(recent_sessions):
    return get_system_prompt("general_chat", "voice", coaching_context=_ctx(recent_sessions))


def _session(**kw):
    base = {"occasion": "client dinner", "outcome": "felt sharp"}
    base.update(kw)
    return base


@pytest.mark.parametrize("key,label", FIELDS)
@pytest.mark.parametrize("blank", BLANKS)
def test_blank_value_renders_no_dangling_label(key, label, blank):
    assert label not in _prompt([_session(**{key: blank})])


@pytest.mark.parametrize("key,label", FIELDS)
def test_real_value_still_renders(key, label):
    """The guard must drop blanks WITHOUT suppressing genuine content."""
    out = _prompt([_session(**{key: ["a real value"]})])
    assert label in out and "a real value" in out


@pytest.mark.parametrize("key,label", FIELDS)
def test_bare_string_value_still_renders(key, label):
    """A non-empty bare string (not a list) is still accepted, as before."""
    out = _prompt([_session(**{key: "a bare string value"})])
    assert label in out and "a bare string value" in out


@pytest.mark.parametrize("key,label", FIELDS)
def test_blanks_are_dropped_from_a_mixed_list(key, label):
    """A list of real values with blanks mixed in keeps the real ones and drops the rest,
    rather than rendering an empty slot between two separators."""
    out = _prompt([_session(**{key: ["first real", "", None, "  ", "second real"]})])
    assert "first real" in out and "second real" in out
    assert "first real; ; second real" not in out
    assert "first real, , second real" not in out


def test_surviving_strings_are_not_trimmed():
    """This change DROPS blank entries; it must not silently reformat the ones that stay."""
    assert "spaced   out   value" in _prompt([_session(what_worked=["spaced   out   value"])])


def test_items_worn_blank_falls_back_to_none_recorded():
    """items_worn has its own fallback rather than a gated label — it must keep using it."""
    assert "Items: none recorded" in _prompt([_session(items_worn=[""])])


def test_items_worn_real_value_unaffected():
    assert "charcoal trousers" in _prompt([_session(items_worn=["charcoal trousers"])])
