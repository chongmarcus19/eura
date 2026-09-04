"""The five turn stamps in `mira_controller` must count turns, not measure a truncated list.

THE DEFECT. `SessionState.add_to_history` trims `conversation_history` to the last 5, so
`len(conversation_history) + 1` returns 1, 2, 3, 4, 5, 6, 6, 6 ... -- the trim runs AFTER the
append, so the list holds five and the expression saturates at SIX, from turn 7 onward. Five
sites stamped turn
numbers with that expression: the LLM item extractor's `_turn_no`, `closed_at_turn`,
`locked_at_turn`, and the two `_observe_*_item_state` stamps that write `ItemState.first_turn`
/ `last_turn` and `OccasionState.last_turn`.

WHY IT WAS INVISIBLE, exactly. Every conversation pack in the harness runs five or six turns
and the expression is correct through turn 6 -- the saturation began on the first turn no pack
had. `_log_raw_session_turn` hit it first
and from the other side -- distillation reads its rows back `ORDER BY turn_number` and was
handed a shuffled transcript (see the note at `session_state.py:360-372`) -- and shipped
`turns_elapsed`. The remaining four were left. The state ledger carries turn indices and some
of its packs run to eight, so they are corrected together rather than one defect at a time.

WHY `+ 1`. `turns_elapsed` increments inside `add_to_history`, at the END of the turn, so
during turn N it reads N-1 at every stamp site. All four early-return paths in
`process_user_request` return before reaching any stamp, so no stamp site ever runs after
`add_to_history` has fired for its own turn.

These tests exercise `SessionState` directly rather than driving `MiraController`, which needs
a database. What they pin is the arithmetic the five sites now rely on -- that `turns_elapsed`
does not saturate where `len(conversation_history)` does, and that the two agree until it does.
"""

import pytest

from controller.session_state import SessionState


def _advance(state: SessionState, n: int) -> None:
    for i in range(n):
        state.add_to_history(f"user turn {i + 1}", f"eura turn {i + 1}", [])


@pytest.fixture
def state():
    return SessionState(user_id="test_turn_counter")


def test_the_stamp_expression_reaches_eight_without_saturating(state):
    """THE REGRESSION. Eight turns, eight distinct stamps -- the ledger's own requirement."""
    stamps = []
    for _ in range(8):
        stamps.append(state.turns_elapsed + 1)  # what the five sites now read
        _advance(state, 1)
    assert stamps == [1, 2, 3, 4, 5, 6, 7, 8]


def test_the_old_expression_still_saturates(state):
    """THE CONTROL. Without this the test above passes on the broken code too.

    Kept as an executable statement of the defect rather than a comment: if
    `_HISTORY_WINDOW` ever changes, this fails and says so.
    """
    stamps = []
    for _ in range(8):
        stamps.append(len(state.conversation_history or []) + 1)  # the expression that was there
        _advance(state, 1)
    assert stamps == [1, 2, 3, 4, 5, 6, 6, 6]
    assert stamps != [1, 2, 3, 4, 5, 6, 7, 8]


def test_the_two_expressions_agree_until_the_window_closes(state):
    """The first SIX turns are identical, which is exactly why no existing pack saw it.

    The boundary is the reason this went unmeasured rather than a detail: the longest pack in
    the harness is six turns, and turn 6 is the last one the broken expression gets right.
    """
    for _ in range(6):
        assert state.turns_elapsed + 1 == len(state.conversation_history or []) + 1
        _advance(state, 1)
    assert state.turns_elapsed + 1 != len(state.conversation_history or []) + 1


def test_the_counter_increments_at_the_end_of_the_turn_which_is_why_plus_one(state):
    """THE OFF-BY-ONE, pinned. A stamp site runs BEFORE `add_to_history` for its own turn."""
    assert state.turns_elapsed == 0  # nothing has happened; the next turn is turn 1
    assert state.turns_elapsed + 1 == 1
    _advance(state, 1)  # turn 1 is now complete
    assert state.turns_elapsed == 1
    assert state.turns_elapsed + 1 == 2  # the next stamp is turn 2


def test_history_is_still_truncated_and_that_is_deliberate(state):
    """The fix does not widen the window -- prompt size depends on it staying at five."""
    _advance(state, 10)
    assert len(state.conversation_history) == 5
    assert state.turns_elapsed == 10


def test_a_reset_clears_both_together(state):
    """A second counter that cleared separately would drift; this is why there is only one."""
    _advance(state, 7)
    assert state.turns_elapsed == 7
    state.clear_temporary_state()
    assert state.turns_elapsed == 0
