"""The coaching session has ONE end.

A session used to end two ways through two different bodies of code — an
explicit/live end and a transport / 15-min-inactivity end — and they drifted.
#107 is what the drift cost: the taste-identity dispatch existed on only one of
them, so for every real user identity was never written and read "frozen".

These tests hold the collapse in place. They are deliberately about CONVERGENCE
and ORDER rather than about any one stage:

  * every entry point runs `_run_session_end`, and nothing else;
  * the stages run in the order the data dependencies require;
  * the boundary is claimed exactly once, across entry points.

The per-stage behaviour is tested where that stage lives (identity dispatch in
test_taste_identity.py, the shop drop in test_session_end.py, the transport
teardown in test_session_end.py). Nothing here re-tests those.

No DB, no LLM: ClosetDatabase / OpenAIClient / UserMemoryModel are patched at
construction, and every stage is stubbed so the sequencing is what's observed.
"""

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.fsm_session import EuraState


def _make_controller(user_id="test-user-session-end"):
    with (
        patch("controller.mira_controller.ClosetDatabase"),
        patch("controller.mira_controller.OpenAIClient"),
        patch("controller.mira_controller.UserMemoryModel"),
    ):
        from controller.mira_controller import MiraController

        ctrl = MiraController(user_id=user_id)
        ctrl.init_fsm()
        ctrl._tier1_memory = {"taste_identity": None}
        ctrl._user_profile_cache = {}
        ctrl._pending_bg_tasks = []
        return ctrl


async def _drain_scheduled_tasks():
    """Await everything the non-blocking entry point scheduled."""
    pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


class TestBothEntryPointsConverge:
    """Each public entry point runs THE path — the same coroutine, once."""

    @pytest.mark.asyncio
    async def test_awaited_entry_runs_the_path(self):
        ctrl = _make_controller()
        ctrl._run_session_end = AsyncMock()

        await ctrl.on_session_end_async()

        ctrl._run_session_end.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_non_blocking_entry_runs_the_path(self):
        ctrl = _make_controller()
        ctrl._run_session_end = AsyncMock()

        ctrl.on_session_end()
        await _drain_scheduled_tasks()

        ctrl._run_session_end.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_non_blocking_entry_holds_a_strong_ref_to_its_task(self):
        """asyncio keeps only a weak ref to a bare create_task result, so
        without the controller holding one the GC can cancel the session end
        mid-flight and the session is never distilled."""
        started = asyncio.Event()

        async def _slow():
            started.set()
            await asyncio.sleep(0.05)

        ctrl = _make_controller()
        ctrl._run_session_end = MagicMock(side_effect=lambda: _slow())

        ctrl.on_session_end()
        await started.wait()
        assert len(ctrl._session_end_tasks) == 1

        await _drain_scheduled_tasks()
        assert ctrl._session_end_tasks == set()  # self-removes when done

    def test_there_is_no_second_session_end_helper(self):
        """The pre-unification sync path lived in `_trigger_distillation`. It is
        gone, and nothing may reintroduce a parallel boundary alongside
        `_run_session_end` — that is how #107 happened."""
        from controller.mira_controller import MiraController

        assert not hasattr(MiraController, "_trigger_distillation")


class TestStageOrder:
    """The order is a data dependency, not a style preference.

    Drain must precede distillation (distillation reads raw_session_logs, which
    the drained tasks write). Distillation must precede the identity dispatch
    (the dispatch counts distilled_sessions to pick formation vs review, so it
    has to see THIS session's row).
    """

    def _instrument(self, ctrl, order):
        ctrl._drop_pending_shop = MagicMock(side_effect=lambda: order.append("drop_shop"))
        ctrl._extract_signals_and_memories = AsyncMock(side_effect=lambda *a, **k: order.append("sweep"))
        ctrl._dispatch_taste_identity_after_distill = AsyncMock(side_effect=lambda *a, **k: order.append("dispatch"))
        ctrl.state.conversation_history = [{"user": "no more beige", "mira": "noted", "intents": ["small_talk"]}]

        async def _bg():
            # Sleeps so "already finished before the drain" can't fake a pass:
            # this can only land first if the drain actually awaited it.
            await asyncio.sleep(0.02)
            order.append("drain")

        ctrl._pending_bg_tasks = [asyncio.create_task(_bg())]

    @pytest.mark.asyncio
    async def test_stages_run_in_dependency_order(self):
        order: list[str] = []
        ctrl = _make_controller()
        self._instrument(ctrl, order)

        with patch(
            "services.memory.distillation_service.distill_session_async",
            new_callable=AsyncMock,
            side_effect=lambda *a, **k: order.append("distill"),
        ):
            await ctrl.on_session_end_async()

        assert order == ["drop_shop", "drain", "sweep", "distill", "dispatch"]

    @pytest.mark.asyncio
    async def test_non_blocking_entry_runs_the_same_stages_in_the_same_order(self):
        """The divergence that shipped #107 was a stage present on one path and
        absent from the other. Same list, same order, or the paths have split
        again."""
        order: list[str] = []
        ctrl = _make_controller()
        self._instrument(ctrl, order)

        with patch(
            "services.memory.distillation_service.distill_session_async",
            new_callable=AsyncMock,
            side_effect=lambda *a, **k: order.append("distill"),
        ):
            ctrl.on_session_end()
            await _drain_scheduled_tasks()

        assert order == ["drop_shop", "drain", "sweep", "distill", "dispatch"]

    @pytest.mark.asyncio
    async def test_forced_taste_sweep_reaches_the_non_blocking_path(self):
        """Board decision, this branch: the sweep used to fire only on the
        awaited path, so a taste stated on the last turn before a 15-min timeout
        was lost. It fires on every end now, forced, over the final turn."""
        ctrl = _make_controller()
        ctrl._extract_signals_and_memories = AsyncMock()
        ctrl._dispatch_taste_identity_after_distill = AsyncMock()
        ctrl.state.conversation_history = [
            {"user": "I hate boxy jackets", "mira": "got it", "intents": ["small_talk"]},
        ]

        with patch(
            "services.memory.distillation_service.distill_session_async",
            new_callable=AsyncMock,
        ):
            ctrl.on_session_end()
            await _drain_scheduled_tasks()

        ctrl._extract_signals_and_memories.assert_awaited_once()
        assert ctrl._extract_signals_and_memories.call_args.args[0] == "I hate boxy jackets"
        assert ctrl._extract_signals_and_memories.call_args.kwargs["force"] is True

    @pytest.mark.asyncio
    async def test_a_task_appended_during_the_drain_is_not_dropped(self):
        """Not hypothetical: the 15-min-timeout entry is non-blocking, so the
        turn that tripped it keeps running and keeps appending bg tasks (log
        writes, extraction) while the drain is in flight. Clearing the list
        AFTER the gather — rather than swapping it out before — would silently
        drop those, and a dropped log write is a turn missing from the next
        session's transcript."""
        ctrl = _make_controller()
        ctrl._dispatch_taste_identity_after_distill = AsyncMock()
        ctrl.state.conversation_history = []
        late = asyncio.Event()

        async def _slow_bg():
            await asyncio.sleep(0.03)

        async def _late_bg():
            late.set()

        ctrl._pending_bg_tasks = [asyncio.create_task(_slow_bg())]

        async def _append_midway():
            await asyncio.sleep(0.01)  # while the drain is awaiting _slow_bg
            ctrl._pending_bg_tasks.append(asyncio.create_task(_late_bg()))

        appender = asyncio.create_task(_append_midway())

        with patch(
            "services.memory.distillation_service.distill_session_async",
            new_callable=AsyncMock,
        ):
            await ctrl.on_session_end_async()

        await appender
        assert len(ctrl._pending_bg_tasks) == 1, "the late task was cleared away"
        await asyncio.gather(*ctrl._pending_bg_tasks)
        assert late.is_set()

    @pytest.mark.asyncio
    async def test_an_early_stage_cannot_starve_a_later_one(self):
        """A raise in the shop drop or the drain must not cost the session its
        distillation and identity dispatch — that is #107's failure mode
        arriving through a different door."""
        ctrl = _make_controller()
        ctrl._drop_pending_shop = MagicMock(side_effect=RuntimeError("drop boom"))
        ctrl._extract_signals_and_memories = AsyncMock()
        ctrl._dispatch_taste_identity_after_distill = AsyncMock()
        ctrl.state.conversation_history = []

        async def _bad_bg():
            raise RuntimeError("bg boom")

        ctrl._pending_bg_tasks = [asyncio.create_task(_bad_bg())]

        with patch(
            "services.memory.distillation_service.distill_session_async",
            new_callable=AsyncMock,
        ) as mock_distill:
            await ctrl.on_session_end_async()  # must not raise

        mock_distill.assert_awaited_once()
        ctrl._dispatch_taste_identity_after_distill.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_cancellation_is_not_swallowed(self):
        """CancelledError must propagate — if the caller's timeout fired
        (hume.py bounds this at 30s), abandoning the path is correct, and
        swallowing it would leave the cancelling caller waiting on stages it
        already gave up on."""
        ctrl = _make_controller()
        ctrl._drop_pending_shop = MagicMock()
        ctrl._pending_bg_tasks = []
        # The class, not an async fn — AsyncMock calls a function side_effect
        # and TypeErrors on the coroutine, which the stage would log as an
        # ordinary failure and the assertion below would miss.
        ctrl._extract_signals_and_memories = AsyncMock(side_effect=asyncio.CancelledError)
        ctrl.state.conversation_history = [{"user": "hi", "mira": "hey", "intents": []}]

        with pytest.raises(asyncio.CancelledError):
            await ctrl.on_session_end_async()

    @pytest.mark.asyncio
    async def test_a_failed_stage_does_not_abort_the_rest(self):
        """Each stage is individually non-fatal. A blown sweep or a blown
        distillation must not cost the session its identity dispatch."""
        ctrl = _make_controller()
        ctrl._extract_signals_and_memories = AsyncMock(side_effect=RuntimeError("sweep boom"))
        ctrl._dispatch_taste_identity_after_distill = AsyncMock()
        ctrl.state.conversation_history = [{"user": "hi", "mira": "hey", "intents": []}]

        with patch(
            "services.memory.distillation_service.distill_session_async",
            new_callable=AsyncMock,
            side_effect=RuntimeError("distill boom"),
        ):
            await ctrl.on_session_end_async()  # must not raise

        ctrl._dispatch_taste_identity_after_distill.assert_awaited_once()
        assert ctrl.fsm.state == EuraState.ENDED


class TestBoundaryClaimedOnce:
    """One boundary. Whichever entry point gets there first owns it."""

    @pytest.mark.asyncio
    async def test_awaited_entry_is_idempotent(self):
        ctrl = _make_controller()
        ctrl._run_session_end = AsyncMock()

        await ctrl.on_session_end_async()
        await ctrl.on_session_end_async()

        ctrl._run_session_end.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_second_end_through_the_other_entry_point_is_a_no_op(self):
        """A transport disconnect landing on a session the live path already
        ended must not distil it twice."""
        ctrl = _make_controller()
        ctrl._run_session_end = AsyncMock()

        await ctrl.on_session_end_async()
        ctrl.on_session_end()
        await _drain_scheduled_tasks()

        ctrl._run_session_end.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_the_claim_closes_before_the_stages_run(self):
        """The window that a bottom-of-path latch would leave open: a second end
        arriving while the first is still mid-flight. The FSM is ENDED from the
        moment the boundary is claimed, so the second call finds it closed."""
        ctrl = _make_controller()
        runs = []

        async def _slow_path():
            runs.append("run")
            await asyncio.sleep(0.05)

        ctrl._run_session_end = MagicMock(side_effect=_slow_path)

        ctrl.on_session_end()
        assert ctrl.fsm.state == EuraState.ENDED  # claimed already, before the awaits
        ctrl.on_session_end()
        await ctrl.on_session_end_async()
        await _drain_scheduled_tasks()

        assert runs == ["run"]

    def test_no_event_loop_degrades_instead_of_raising(self):
        """The non-blocking entry is called from transport teardown. With no
        running loop there is nothing to schedule, but raising there would take
        down a disconnect handler — it must degrade quietly (loudly logged) and
        leave no un-awaited coroutine behind."""
        import gc
        import warnings

        ctrl = _make_controller()
        # Flush orphans the process is ALREADY carrying before opening the
        # recording window. gc.collect() is process-global: an un-awaited
        # AsyncMock coroutine left behind by any earlier test (e.g.
        # test_rejection_extraction's fire-and-forget mocks) would otherwise be
        # collected inside the window below and reported as this test's leak.
        # Whether that happened depended on allocation timing, so the failure
        # moved around as unrelated test files were added — pairing this file
        # with tests/test_rejection_extraction.py reproduces it directly.
        gc.collect()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            ctrl.on_session_end()  # no running loop; must not raise
            # The "coroutine was never awaited" RuntimeWarning is emitted when
            # the orphaned coroutine is collected, not at the call — so force
            # collection HERE, inside the recording block, or the assertion
            # below passes whether or not the coroutine was closed.
            gc.collect()

        never_awaited = [w for w in caught if "never awaited" in str(w.message)]
        assert not never_awaited, f"orphaned coroutine left behind: {[str(w.message) for w in never_awaited]}"
        assert ctrl.fsm.state == EuraState.ENDED
        assert ctrl._session_end_tasks == set()

    def test_no_fsm_is_a_no_op_not_a_crash(self):
        ctrl = _make_controller()
        ctrl.fsm = None
        ctrl._run_session_end = AsyncMock()

        ctrl.on_session_end()

        ctrl._run_session_end.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_fsm_is_a_no_op_on_the_awaited_entry_too(self):
        ctrl = _make_controller()
        ctrl.fsm = None
        ctrl._run_session_end = AsyncMock()

        await ctrl.on_session_end_async()

        ctrl._run_session_end.assert_not_called()


class TestInactivityTimeoutUsesTheSamePath:
    """The 15-min inactivity end inside process_user_request used to inline its
    own teardown — it fired distillation directly and never dropped an in-flight
    shop search or swept taste. It goes through the one boundary now."""

    @pytest.mark.asyncio
    async def test_expired_session_ends_through_the_boundary(self):
        class _Sentinel(Exception):
            pass

        ctrl = _make_controller()
        # Short-circuit the consultation gate (it would hit the mocked DB).
        ctrl._tier1_memory = {"taste_identity": {"practical": "x"}}
        ctrl.state.is_session_expired = MagicMock(return_value=True)
        ctrl.on_session_end = MagicMock(side_effect=_Sentinel)

        # The expiry branch sits ahead of intent routing, so the sentinel proves
        # it was reached without driving a full (LLM-backed) turn.
        with pytest.raises(_Sentinel):
            await ctrl.process_user_request("what should I wear")

        ctrl.on_session_end.assert_called_once()
