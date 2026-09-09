"""The distilled transcript must be in the order the session happened.

MEASURED IN PRODUCTION FIRST (board #133's item, session `cf0e6255`, 2026-09-01). Ten turns,
seven of them written with `turn_number=5`, and distillation read them back `ORDER BY
turn_number`. The tail came out in Postgres's order: the session's goodbye landed fourth and the
two turns naming garments landed last, reversed. Same rows, same prompt, same model, three reps
each: `items_worn` 0/0/0 on the shipped order and 3/3/3 chronologically -- which is the
production `items_worn=0` reproduced and then removed.

The cause is one expression. `turn_number` was `len(conversation_history)`, and
`add_to_history` trims that list to the last five, so it counts 1, 2, 3, 4, 5, 5, 5, 5 ...
"""

from __future__ import annotations

import asyncio

import pytest

import services.memory.distillation_service as _dsvc
from controller.mira_controller import MiraController
from controller.session_state import SessionState


class TestTheTurnNumberIsACounter:
    def test_the_old_formula_collides_and_the_new_one_does_not(self):
        """THE FIXTURE IS THE COLLISION, not the presence of a field. Eight turns through the
        real `add_to_history`, with both expressions computed off the same state: the shipped
        one repeats 5, the counter does not. This fails on the old code by producing duplicate
        turn numbers, which is the defect itself rather than a missing attribute."""
        state = SessionState(session_id="s", user_id="u")
        old_formula, new_counter = [], []
        for i in range(8):
            # `turns_elapsed` is incremented BY `add_to_history` itself -- it was already on this
            # class, which is why the counter I added for this got dropped in the rebase.
            state.add_to_history(f"user {i}", f"eura {i}", ["general_chat"])
            old_formula.append(len(state.conversation_history))
            new_counter.append(state.turns_elapsed)

        assert old_formula == [1, 2, 3, 4, 5, 5, 5, 5]
        assert len(set(old_formula)) < len(old_formula), "the trap: turn numbers repeat"
        assert new_counter == [1, 2, 3, 4, 5, 6, 7, 8]

    def test_history_is_still_capped_at_five(self):
        """The cap is correct and is not what changed — the prompt window is deliberately
        short. Only the LOG's turn number stopped being derived from it."""
        state = SessionState(session_id="s", user_id="u")
        for i in range(8):
            state.add_to_history(f"user {i}", f"eura {i}", [])
        assert len(state.conversation_history) == 5

    def test_the_writer_emits_the_counter(self):
        """Bound to a stub rather than a constructed controller: the method reads six
        attributes and writes one row, and this asserts the turn numbers that reach the INSERT
        across eight turns are the ones a reader can order by.

        `modality` is the sixth, added when the method also began upserting `session_activity`
        (migration 071). The stub deliberately mirrors exactly what the method reads, so a new
        attribute failing here is this test working — extend the stub, don't defend the read."""
        written: list[int] = []

        class _Cur:
            def execute(self, sql, params=None):
                if "INSERT INTO raw_session_logs" in sql:
                    written.append(params[2])

        class _Conn:
            def cursor(self):
                return _Cur()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class _Db:
            def get_connection(self):
                return _Conn()

        class _Fsm:
            class state:
                value = "idle"

        state = SessionState(session_id="s", user_id="u")
        stub = type(
            "Stub",
            (),
            {
                "state": state,
                "fsm": _Fsm(),
                "camera_active": False,
                "db": _Db(),
                "user_id": "u",
                "modality": "voice",
            },
        )()

        for i in range(8):
            state.add_to_history(f"user {i}", f"eura {i}", [])
            asyncio.run(MiraController._log_raw_session_turn(stub, f"user {i}", f"eura {i}"))

        assert written == [1, 2, 3, 4, 5, 6, 7, 8]


class TestTheReadIsOrderedByTime:
    def test_the_select_asks_the_database_for_chronological_order(self):
        """ORDER IS THE DATABASE'S TO APPLY, so the only thing this code can be held to is what
        it ASKED FOR. A fake cursor cannot reorder rows it was handed; asserting the returned
        transcript would pass on the broken SQL too."""
        seen = {}

        class _Cur:
            rowcount = 0

            def execute(self, sql, params=None):
                if "FROM raw_session_logs" in sql:
                    seen["sql"] = " ".join(sql.split())

            def fetchall(self):
                return []

        class _Conn:
            def cursor(self):
                return _Cur()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class _Db:
            def get_connection(self):
                return _Conn()

        class _LLM:
            pass

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr("services.storage.ClosetDatabase", lambda *a, **k: _Db(), raising=False)
            mp.setattr("services.llm.OpenAIClient", lambda *a, **k: _LLM(), raising=False)
            asyncio.run(_dsvc.distill_session_async("sess-1", "user-1"))

        # `turn_number, timestamp`, not `timestamp, turn_number`: once the writer stamps a real
        # counter the column is authoritative and the timestamp is the tiebreak that repairs every
        # row already in the table, where the counter saturates at 5. Both orderings fix the
        # measured session; this one keeps the counter in charge where it is correct.
        assert "ORDER BY turn_number, timestamp" in seen["sql"], seen


class TestIdentityKeysCountedNulls:
    """`identity_keys=6` was the ONLY non-zero field in production's 18:58 line, and the prompt's
    identity block has exactly six keys. Six reps of the shipped prompt over six fixtures returned
    a full skeleton of nulls every time: the number that looked alive was counting them."""

    _NULL_SKELETON = {
        "name": None,
        "pronouns": None,
        "occupation": None,
        "relationship_status": None,
        "body_notes": None,
        "location": None,
    }

    def test_the_null_skeleton_counts_as_six_keys_and_zero_facts(self):
        assert len(self._NULL_SKELETON) == 6, "the number production logged"
        assert _dsvc._non_null(self._NULL_SKELETON) == 0

    def test_it_counts_what_the_merge_would_keep(self):
        facts = {"name": "Marcus", "occupation": "", "location": None, "pronouns": "he/him"}
        assert _dsvc._non_null(facts) == 2
        merged = _dsvc._merge_identity_facts({}, facts)
        assert _dsvc._non_null(facts) == len(merged)

    @pytest.mark.parametrize("bad", [None, "", 3, [], "six"])
    def test_it_never_raises_on_a_non_dict(self, bad):
        assert _dsvc._non_null(bad) == 0

    def test_the_log_line_reports_facts_as_well_as_keys(self):
        """`identity_keys` was read off the log by two people as six extracted facts. The fix is
        a SECOND number beside it, not a rename: asserted on the source so the pair cannot
        quietly collapse back to the one that misled."""
        src = __import__("pathlib").Path(_dsvc.__file__).read_text() if hasattr(_dsvc, "__file__") else ""
        # `identity_keys` KEPT and `identity_set` ADDED, rather than the rename I wrote: the raw
        # key count is what distinguishes "the model returned an empty six-key skeleton" from
        # "the model returned nothing at all", and both readings were live on the same log line.
        assert "identity_set={sum(1 for v in identity_facts.values() if v)}" in src
        assert "identity_keys={len(identity_facts)}" in src


class TestUserClaimsAreGrounded:
    """`preference_facts`, `what_worked` and `taste_signals` are the USER'S, and the prompt says
    so in its own CRITICAL section. Measured against a control transcript where every claim is
    Eura's and the user says only "Yeah" and "Okay": the shipped prompt produced a
    preference_fact on 5 of 5 reps, twice as the literal example string from the prompt's own
    shape. Same class as the board #52 name leak, one field family over."""

    _CONTROL = (
        "User: What should I wear?\n"
        "Eura: You look better in a low-contrast palette, and you want a relaxed fit "
        "through the chest.\n"
        "User: Yeah.\n"
        "Eura: Navy and charcoal is clean. Go with that."
    )
    _REAL = (
        "User: I hate skinny jeans, they never sit right on me.\n"
        "Eura: Noted. Straight or relaxed leg then.\n"
        "User: And I always feel overdressed at work, everyone there is in tees.\n"
        "Eura: Then we dial the formality down."
    )

    def test_eura_s_own_words_are_not_persisted_as_his(self):
        """The measured fabrication, verbatim from the run: she said it, he said "Yeah"."""
        out = _dsvc._ground_user_claims({"preference_facts": ["I prefer relaxed fit through the chest"]}, self._CONTROL)
        assert out["preference_facts"] == []

    def test_the_prompt_s_own_example_string_is_dropped(self):
        """ "I prefer loose fits" is a literal value from the shape in the prompt, and gpt-4o-mini
        copied it into 2 of 3 control reps. A few-shot leak into permanent memory."""
        out = _dsvc._ground_user_claims({"preference_facts": ["I prefer loose fits"]}, self._CONTROL)
        assert out["preference_facts"] == []

    def test_a_real_paraphrase_survives(self):
        """FALSE NEGATIVES ARE THE COST AND THEY ARE MEASURED. Paraphrase is the extractor's
        job; the test is one content word he actually said, not a literal quote."""
        out = _dsvc._ground_user_claims(
            {
                "preference_facts": [
                    "I hate skinny jeans",
                    "I always feel overdressed at work",
                ]
            },
            self._REAL,
        )
        assert len(out["preference_facts"]) == 2

    def test_a_signal_abstracted_past_his_vocabulary_survives_on_a_grounded_fact(self):
        """ "prefers lower formality at work" shares no content word with anything he said, and
        it is a correct reading of a fact that IS grounded. The per-item lexical test dropped it
        on 5 of 5 reps before the fallback."""
        out = _dsvc._ground_user_claims(
            {
                "preference_facts": ["I always feel overdressed at work"],
                "taste_signals": [{"signal": "prefers lower formality at work", "direction": "positive"}],
            },
            self._REAL,
        )
        assert len(out["taste_signals"]) == 1

    def test_signals_go_when_no_fact_survives(self):
        """The control: nothing he said grounds anything, so there is nothing for a signal to be
        a reshaping of."""
        out = _dsvc._ground_user_claims(
            {
                "preference_facts": ["I prefer loose fits"],
                "taste_signals": [{"signal": "prefers relaxed fits", "direction": "positive"}],
            },
            self._CONTROL,
        )
        assert out["preference_facts"] == []
        assert out["taste_signals"] == []

    def test_an_empty_or_odd_summary_is_returned_unchanged(self):
        assert _dsvc._ground_user_claims({}, self._REAL) == {}
        assert _dsvc._ground_user_claims({"preference_facts": None}, self._REAL)["preference_facts"] == []
        assert _dsvc._ground_user_claims("not a dict", self._REAL) == "not a dict"

    def test_a_transcript_with_no_user_turns_grounds_nothing_and_drops_nothing(self):
        """No evidence either way. Dropping everything here would delete real facts from a
        transcript whose labels are malformed, which is a worse failure than keeping them."""
        summary = {"preference_facts": ["I hate skinny jeans"]}
        assert _dsvc._ground_user_claims(summary, "Eura: hello")["preference_facts"] == ["I hate skinny jeans"]

    def test_only_the_users_side_grounds(self):
        """The whole point: the word has to appear in a User turn, not anywhere in the
        transcript. Eura says "charcoal"; he never does."""
        assert "charcoal" not in _dsvc._user_said(self._CONTROL)
        assert "skinny" in _dsvc._user_said(self._REAL)
