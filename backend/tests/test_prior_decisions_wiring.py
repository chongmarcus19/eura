"""Wiring test — distilled_sessions.decisions_made reaches the assembled coaching prompt.

Board #100/#101 flagged `items_worn` AND `decisions_made` as discarded. Driving it first
(board #104) showed that was half true:

  items_worn      -> ALREADY rendered ("Items: ..." at the recent-sessions block).
                     Its write_only verdict is the collector's documented blind spot —
                     the read arrives through a function argument (build_coaching_prompt's
                     `context`), which the AST walk does not track. NOT a gap; not touched.
  decisions_made  -> genuinely absent. A seeded sentinel did not appear in an 80,945-char
                     assembled prompt. That is what this pins.

Both fields arrive in the same dict via the Tier-1 `SELECT *`, so no query change is needed
— the render is the whole fix, and the render is what a regression would silently drop.

NB: `context["decisions_made"]` (a separate key, rendered elsewhere) is the IN-SESSION FSM
value for the current session. It is a different source from the per-prior-session
`decisions_made` under recent_sessions, and one is not evidence of the other — hence the
explicit test below.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from controller.eura_persona import get_system_prompt

_DECISION = "swapped the tie for an open collar"
_OLDER_DECISION = "went with the suede over the leather"


def _ctx(recent_sessions, **overrides):
    base = {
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
        # The IN-SESSION FSM key — deliberately empty so anything found below came from
        # the prior-session render and not from this one.
        "decisions_made": [],
        "open_questions": [],
        "wardrobe_knowledge": [],
        "known_facts": {},
        "recent_sessions": recent_sessions,
        "taste_ledger": "empty",
        "recent_conversation": "",
        "_primary_intent": "fashion_question",
        "_prior_substantive_turn": True,
    }
    base.update(overrides)
    return base


def _prompt(recent_sessions, **overrides):
    return get_system_prompt("general_chat", "voice", coaching_context=_ctx(recent_sessions, **overrides))


def _session(**kw):
    base = {"occasion": "client dinner", "outcome": "felt sharp", "items_worn": ["charcoal trousers"]}
    base.update(kw)
    return base


def test_prior_session_decisions_reach_the_prompt():
    assert _DECISION in _prompt([_session(decisions_made=[_DECISION])])


def test_decisions_render_for_each_of_the_three_recent_sessions():
    """The block renders up to 3 sessions; a decision in the tail must not be dropped."""
    out = _prompt(
        [
            _session(decisions_made=[_DECISION]),
            _session(occasion="wedding"),
            _session(occasion="office", decisions_made=[_OLDER_DECISION]),
        ]
    )
    assert _DECISION in out and _OLDER_DECISION in out


def test_prior_decisions_are_not_the_in_session_fsm_key():
    """`context["decisions_made"]` is the CURRENT session's FSM list, rendered elsewhere.
    An empty one must not suppress the prior-session render — they are different sources."""
    out = _prompt([_session(decisions_made=[_DECISION])], decisions_made=[])
    assert _DECISION in out


@pytest.mark.parametrize("raw", [None, [], {}])
def test_session_without_decisions_renders_no_empty_label(raw):
    """Additive only — a session with nothing decided must not gain a dangling label.

    A bare empty STRING is deliberately not in this list. `_fmt_list("")` returns `[""]`,
    which is truthy, so it renders a dangling "Decided:" — but that is pre-existing shared
    behaviour, not something this change introduced: `what_worked=""` renders a dangling
    "What worked:" on main today, as do the other two sibling fields. This field is wired
    exactly like its three neighbours on purpose. Distillation always writes decisions_made
    as a JSON list (json.dumps of a list, column default '[]'), so the case is unreachable
    in production; fixing it would mean editing shared code adjacent to this change.
    """
    out = _prompt([_session(decisions_made=raw)])
    assert "Decided:" not in out


def test_items_worn_still_renders_untouched():
    """Regression guard for the half of board #100 that was already working. If a later
    edit to this block breaks `Items:`, that is a loss, not a no-op."""
    assert "charcoal trousers" in _prompt([_session(decisions_made=[_DECISION])])


def test_no_prior_sessions_is_unaffected():
    assert "Decided:" not in _prompt([])
