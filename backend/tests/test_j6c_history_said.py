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

import json
from pathlib import Path

import pytest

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


class TestC1FiresLiveOnceTheReaderIsFixed:
    """THE PLAN'S J6c EXIT, driven off the ARCHIVE rather than a fixture.

    C1's arm was reported for two rounds as "does not fire live, fires on the same turn with the
    observation reconstructed by hand", and filed twice as a handler-lane stamping problem. It was
    the reader.

    A hand-written fixture would not have proved this -- the first draft of this test invented a
    plausible overspend sentence and `asserts_it_fits` returned False on it, so the arm stayed
    silent for a reason that had nothing to do with the defect. These cells replay the REAL
    archived `find_me_pieces` runs through the REAL writer (`add_to_history`) and the production
    reader, which is the only construction that could have caught the original bug.
    """

    RUNS = Path(__file__).resolve().parents[2] / "harness" / "runs"

    def _replay(self, run_dir: Path, *, old_reader: bool) -> list[tuple]:
        """Drive one archived run turn by turn. `old_reader=True` reproduces the shipped defect."""
        import services.llm.persona_client as pc
        from controller.mira_controller import history_said_from

        doc = json.loads((run_dir / "run.json").read_text())
        state, hers, fired = SessionState(user_id="j6c-c1"), [], []
        for t in doc.get("turns") or []:
            said, eura = (t or {}).get("said") or "", ((t or {}).get("eura") or "")
            hist = [] if old_reader else history_said_from(state.conversation_history)
            pc.set_turn_observation(verdict=None, said=said, owns=[])
            pc.set_turn_memory(history_said=hist, her_recent=list(hers), tier1=None)
            hits = pc.PersonaClient._basket_overspend_impl(eura)
            if hits:
                fired.append((t.get("n"), hits[0].get("sum")))
            state.add_to_history(said, eura, [])
            hers.append(eura)
        return fired

    @pytest.fixture(autouse=True)
    def _c1_on(self, monkeypatch):
        monkeypatch.setenv("EURA_C1_BASKET_BUDGET", "1")

    def _dirs(self):
        d = sorted(p for p in self.RUNS.glob("*find_me_pieces*") if (p / "run.json").is_file())
        if not d:
            pytest.skip("needs the local archive")
        return d

    def test_the_arm_fires_on_the_467_and_478_combinations(self):
        """The plan's exit, named by its numbers. Both are wave cells that reported the arm dark."""
        sums = {s for d in self._dirs() for _n, s in self._replay(d, old_reader=False)}
        assert 467.0 in sums, sums
        assert 478.0 in sums, sums

    def test_the_old_reader_is_what_broke_it(self):
        """The falsifier's negative half, and the whole defect in one number: every one of these
        goes silent when `history_said` is the empty list the old reader always returned."""
        dirs = self._dirs()
        new = sum(bool(self._replay(d, old_reader=False)) for d in dirs)
        old = sum(bool(self._replay(d, old_reader=True)) for d in dirs)
        assert old == 0, f"expected the shipped reader to fire on nothing, got {old}"
        assert new >= 5, f"expected the fixed reader to fire on at least 5 of {len(dirs)}, got {new}"

    def test_it_fires_on_the_turn_that_states_the_arithmetic(self):
        """C1 is cross-turn by construction -- the $400 is on T1, the overspend on T5. A
        within-turn predicate could not reach this and that is why the empty list hid it."""
        for d in self._dirs():
            for n, _s in self._replay(d, old_reader=False):
                assert n and n >= 4, f"{d.name}: fired on T{n}, expected a late turn"
