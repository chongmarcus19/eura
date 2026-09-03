"""J6c — the integration test that would have caught it, written before the fix.

WHY AN INTEGRATION TEST AND NOT ANOTHER UNIT TEST. Every C1, C2 and G2 test in this suite
hand-stamps the observation -- `pc.set_turn_memory(history_said=HIS[:3], ...)` -- so all of them
pass against a production path that has never once produced a non-empty `history_said`. The
codebase already names this pattern at persona_client.py:733-736 ("THE OWNERSHIP ARM WAS INERT ON
THE TURNS THAT MATTER AND ITS UNIT TESTS ALL PASSED... Every unit test passed because every one of
them hands `owns` in directly"). The join between the WRITER and the READER is the thing with no
test, and the join is where the defect is.

THE DEFECT. session_state.add_to_history appends {"user", "mira", "timestamp", "intents"}.
mira_controller._build_coaching_context read {"role": "user"} / {"content"}. No such keys, so
`history_said` was [] on every live turn, forever -- while `her_recent`, built four lines below
off m.get("mira"), was correct. C1 is cross-turn by construction, so it could never fire.
"""

from __future__ import annotations

from controller.session_state import SessionState


def _history_said(state) -> list[str]:
    """THE READER, extracted verbatim from mira_controller._build_coaching_context.

    Kept as a copy on purpose: the controller's own line sits inside a 200-line async method
    behind an LLM call, and a test that needed the whole method to run would not have been
    written. What this pins is the SHAPE CONTRACT between the two modules, which is all the
    defect ever was.
    """
    from controller.mira_controller import history_said_from

    return history_said_from(getattr(state, "conversation_history", []) or [])


class TestTheWriterAndTheReaderAgree:
    def test_a_real_two_turn_session_yields_what_he_said(self):
        """The falsifier. Drive the writer the way production drives it, then read."""
        state = SessionState(user_id="j6c")
        state.add_to_history("i have about 400 to spend", "Two gaps. Let's split it.", ["shop"])
        state.add_to_history("ok now the boots", "The Diplomat at 199.", ["shop"])

        said = _history_said(state)

        assert said, "history_said is empty after two real turns -- this is the J6c defect"
        assert "i have about 400 to spend" in said, said
        assert "ok now the boots" in said, said

    def test_it_carries_his_words_and_not_hers(self):
        """A reader that picked up `mira` would ground her own inventions on her own text --
        the source-3 self-grounding failure, which is worse than reading nothing."""
        state = SessionState(user_id="j6c")
        state.add_to_history("i wear a lot of navy", "Navy suits you.", ["chat"])

        said = _history_said(state)

        assert said == ["i wear a lot of navy"], said
        assert not any("Navy suits you." in s for s in said)

    def test_the_shape_the_writer_actually_writes(self):
        """Pins the contract itself. If add_to_history's keys change, this fails HERE rather than
        silently emptying four gate arms in production."""
        state = SessionState(user_id="j6c")
        state.add_to_history("hello", "hi", [])

        row = state.conversation_history[-1]
        assert "user" in row and "mira" in row, row.keys()
        assert "role" not in row and "content" not in row, (
            "the reader's old keys are back -- re-read the J6c commit before changing this"
        )

    def test_an_empty_session_is_empty_not_an_error(self):
        assert _history_said(SessionState(user_id="j6c")) == []

    def test_malformed_rows_cost_their_own_row_and_nothing_else(self):
        """A gate must never cost the turn."""
        state = SessionState(user_id="j6c")
        state.add_to_history("real turn", "reply", [])
        state.conversation_history.insert(0, "not a dict")
        state.conversation_history.insert(0, {"unexpected": "shape"})

        assert _history_said(state) == ["real turn"]
