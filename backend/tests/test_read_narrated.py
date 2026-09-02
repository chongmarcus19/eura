"""WAS THIS READ SPOKEN? — board #616 renamed it, #617 planned it, #618 ruled it.

`read_narrated` answers one narrow question: DID EURA VOICE THIS VERDICT TO THE USER AS THE RATING?

THREE STATES, THREE DIFFERENT FACTS (#618, and they must not be collapsed):
    True  = spoken as the rating.
    False = a turn TRIED and it did not land.
    None  = nobody ever asked. No compatible turn came.

Why the third state is not laziness: "nobody asked" is the COMMON case, and folding it into False
would make the True/False ratio a statement about a biased subset — only the turns that tried. That
is the same flattery #588 refused when it insisted reads which LOST the frame race still get written.

TWO FINDINGS FROM THE TRACE (#617) SHAPE EVERY TEST HERE, and both would have produced a column
that looks right and undercounts:

  1. THE MARK POINT IS NOT WHERE IT LOOKS LIKE IT IS. The obvious home is _narrate_from_fork_verdict
     — the function named after voicing the fork's read. But the fork branch lives inside
     _narrate_rating_coaching, and THREE call sites reach it. Marking in the one named for it would
     record False-or-NULL for reads voiced through the other two.

  2. "THE FORK MESSAGE WAS USED" IS NOT "THE READ WAS SPOKEN." _last_narration_used_fork is set
     BEFORE the model call. A short/empty response or an exception falls back, and the flag is still
     True — so keying on it alone marks True on exactly the turns where the user heard "give me
     another second on that one".
"""

from __future__ import annotations

import asyncio

import pytest

import controller.handlers.rating_handlers as rh


class _Recorder:
    """Captures what would have been written, without a database."""

    def __init__(self):
        self.calls: list[tuple[str, bool]] = []

    def __call__(self, artifact_id, narrated):
        self.calls.append((artifact_id, narrated))


def _install(monkeypatch) -> _Recorder:
    rec = _Recorder()
    import services.reasoner as reasoner_pkg

    monkeypatch.setattr(reasoner_pkg, "mark_read_narrated", rec)
    return rec


def _verdict(artifact_id="a-1"):
    return {"artifact_id": artifact_id, "derived": {"disposition": "almost"}}


def _drain(pending):
    if pending:
        asyncio.get_event_loop().run_until_complete(asyncio.gather(*pending))


# --------------------------------------------------------------------------------------------
# The write itself
# --------------------------------------------------------------------------------------------
def test_a_spoken_read_is_marked_true(monkeypatch):
    rec = _install(monkeypatch)

    async def go():
        pending: list = []
        rh._mark_read_narrated(_verdict(), True, pending)
        await asyncio.gather(*pending)

    asyncio.run(go())
    assert rec.calls == [("a-1", True)]


def test_a_declined_read_is_marked_false(monkeypatch):
    rec = _install(monkeypatch)

    async def go():
        pending: list = []
        rh._mark_read_narrated(_verdict("a-2"), False, pending)
        await asyncio.gather(*pending)

    asyncio.run(go())
    assert rec.calls == [("a-2", False)]


def test_no_artifact_id_writes_nothing_and_leaves_it_null(monkeypatch):
    """NULL is a REAL third value, not a gap. A turn with no held verdict — prod narration with the
    fork off, or a verdict that never landed — has nothing to record against, and inventing a row
    to mark would be the wrong-default mistake (#588) in a new place."""
    rec = _install(monkeypatch)

    async def go():
        pending: list = []
        for v in (None, {}, {"artifact_id": None}, {"artifact_id": ""}, "not a dict"):
            rh._mark_read_narrated(v, True, pending)
        if pending:
            await asyncio.gather(*pending)

    asyncio.run(go())
    assert rec.calls == []


def test_a_dead_database_cannot_break_the_coaching_turn(monkeypatch, caplog):
    """THE INVARIANT THAT MATTERS MOST, inherited from store_artifact: a column added for
    observability must never be able to cost a user their read."""
    import logging

    import services.reasoner as reasoner_pkg

    def boom(artifact_id, narrated):
        raise RuntimeError("connection pool exhausted")

    monkeypatch.setattr(reasoner_pkg, "mark_read_narrated", boom)

    async def go():
        pending: list = []
        rh._mark_read_narrated(_verdict(), True, pending)
        await asyncio.gather(*pending)

    with caplog.at_level(logging.WARNING):
        asyncio.run(go())  # must not raise

    assert any("[REASONER_PERSIST]" in r.message for r in caplog.records), (
        "a silent failure drops the signal while every turn still looks healthy — WARNING is how anyone finds out"
    )


def test_no_event_loop_is_survivable(monkeypatch):
    """Sync harnesses and scripts reach this path; absence of a loop is not an error."""
    _install(monkeypatch)
    rh._mark_read_narrated(_verdict(), True, None)  # no loop, no pending list, no raise


# --------------------------------------------------------------------------------------------
# The wiring — the two findings, pinned statically so a refactor cannot quietly undo them
# --------------------------------------------------------------------------------------------
def test_the_mark_lives_in_the_function_all_three_callers_reach():
    """FINDING 1. _narrate_rating_coaching is where the fork branch actually is, and three call
    sites reach it — _narrate_from_stashed_rating, _narrate_from_fork_verdict, and the main
    rate/analyze path. Marking in _narrate_from_fork_verdict would silently undercount."""
    import inspect

    src = inspect.getsource(rh.RatingHandlersMixin._narrate_rating_coaching)
    assert "_mark_read_narrated" in src, "the mark belongs where the fork branch is"

    fork_only = inspect.getsource(rh.RatingHandlersMixin._narrate_from_fork_verdict)
    assert "_mark_read_narrated" not in fork_only, (
        "marking here would miss the reads voiced through the other two call sites"
    )


def test_the_success_return_and_the_fallback_return_are_marked_differently():
    """FINDING 2. The flag is set BEFORE the model call, so it cannot be the whole answer. The
    success return marks it; the short/empty fallback marks FALSE, because the user heard the
    fallback line and not the read."""
    import inspect

    src = inspect.getsource(rh.RatingHandlersMixin._narrate_rating_coaching)
    fallback_idx = src.index("if not narrated or len(narrated) < 10:")
    fallback_block = src[fallback_idx : src.index("return narrated")]

    assert "_mark_read_narrated" in fallback_block, "a failed narration is an honest False, not a True"
    assert "False" in fallback_block


def test_not_ready_is_deliberately_not_marked():
    """The decline that must stay NULL: `not_ready` has no stored artifact to mark yet - the verdict
    is still computing or absent. (`fork_off` was the other one and went with the flag, board #711.)"""
    import inspect

    src = inspect.getsource(rh.RatingHandlersMixin._has_fresh_fork_read)
    not_ready_line = src[src.index('"not_ready"') - 200 : src.index('"not_ready"')]
    assert "_mark_read_narrated" not in not_ready_line
    assert '"fork_off"' not in src, "the flag is deleted; the decline reason must be gone with it"
    # ...while the three that ARE about this held verdict being unusable do get marked.
    for reason in ('"malformed"', '"frame_mismatch"', '"occasion_mismatch"'):
        window = src[src.index(reason) - 260 : src.index(reason)]
        assert "_mark_read_narrated" in window, f"{reason} is a turn that asked and did not get served"


def test_the_superseded_read_is_marked_false():
    """A newer photo landed mid-run, so that read is terminal and will never be voiced. #588 keeps
    those rows on purpose — writing only the reads that WON would flatter the pipeline — and this is
    what stops them sitting at NULL forever pretending nobody asked."""
    import inspect

    src = inspect.getsource(rh.RatingHandlersMixin._run_verdict_once)
    # From the supersede log line to the `return False` it guards — the whole branch, rather than a
    # character count that breaks the moment somebody edits a comment.
    start = src.index("frame_superseded_mid_run")
    branch = src[start : src.index("return False", start)]
    assert "_mark_read_narrated" in branch
    assert "False" in branch


# --------------------------------------------------------------------------------------------
# T1 — SHE STALLED ON A TURN SHE COULD HAVE COACHED
# --------------------------------------------------------------------------------------------
class TestCoachingRatherThanStalling:
    """16 of the 23 stalls in the run archive are ONE turn of one pack, and the trace is identical
    every time — `doubt_dense_colour`:

        T1  photo, verdict, read delivered
        T2  "hmm not sure about the colour"  -> suggest_improvements, coached fine
        T4  "hm, i dunno"                    -> unclear,              coached fine
        T6  "i don't know about this one"    -> ANALYZE_OUTFIT,       STALLED

    Three turns of the same shape, five turns after the only photo. The two that classified as
    something else coached the outfit from session state; the one that re-classified as
    `analyze_outfit` reached the rating narrator, found no verdict for THIS frame, and said "give
    me another second on that one" about a read that was never coming, because no new photo was.

    It ate a third of the third-doubt denominator in all four V2 framings — the exact turn that
    item was measuring.
    """

    class _State:
        def __init__(self, latest_verdict=None):
            self.latest_verdict = latest_verdict

    _DOUBT = "i don't know about this one"

    def test_the_measured_turn_no_longer_stalls(self):
        """`doubt_dense_colour` T6, verbatim, with the session state it actually had: a verdict
        from T1 and a bare doubt with no garment in it."""
        assert rh.can_coach_without_a_read(self._State({"artifact_id": "a-1"}), self._DOUBT)

    def test_a_description_still_reroutes_with_no_read_at_all(self):
        """`fork_read_failed` T3 — the case this branch was built for, unchanged."""
        assert rh.can_coach_without_a_read(self._State(), "it's navy chinos, a white oxford and brown loafers")

    def test_nothing_seen_and_nothing_described_still_stalls(self):
        """THE LINE IS NOT RETIRED. When she has genuinely never seen an outfit and he names
        none, there is nothing to coach from and the honest line is the right one."""
        assert not rh.can_coach_without_a_read(self._State(), self._DOUBT)

    def test_it_does_not_license_narrating_the_stale_read(self):
        """The reroute goes to `_coach_rating_blind`, which claims no sight at all. Speaking
        T1's photo as though it were now is the worse defect and it is what the frame-hash check
        upstream exists to prevent — so what this returns is permission to COACH, never to SEE."""
        import inspect

        src = inspect.getsource(rh.can_coach_without_a_read)
        assert "latest_verdict" in src
        # the verdict's CONTENT is never read — only whether one exists
        assert "latest_verdict, " not in src and ".get(" not in src.split("latest_verdict")[1][:40]

    @pytest.mark.parametrize("bad", [None, object(), "not a state"])
    def test_it_never_raises(self, bad):
        assert rh.can_coach_without_a_read(bad, "anything") in (True, False)
