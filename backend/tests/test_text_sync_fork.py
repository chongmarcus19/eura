"""SYNCHRONOUS TEXT FORK — the text turn waits for the real answer (board #488/#492).

Text is one-message-in-one-reply-out: no second beat to voice a considered read on, and no
head-start to hide the wait behind. So the turn runs the fork itself. No bound, no fallback — the
fork is the product, and a failed read is a failed TURN that says so.

Pure: the reasoner core and the prod scorer are stubbed. Whether the wait is tolerable is a product
call already made (#485); whether the reply is good is graded live.
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

import controller.handlers.rating_handlers as rh
from controller.handlers.rating_handlers import FORK_READ_FAILED_LINE, RatingHandlersMixin


class _State:
    def __init__(self, frame=b"jpg"):
        self.current_frame = frame
        self.verdict = "UNSET"
        self.verdict_frame_hash = "UNSET"
        self.session_id = "s1"
        self.conversation_history = []

    def set_verdict(self, v, frame_hash=None):
        self.verdict = v
        self.verdict_frame_hash = frame_hash

    # R2 (board #497): the join path asks what actually landed before deciding whether its own run
    # is still needed, so the double has to answer those two questions rather than only record.
    def get_verdict(self):
        return None if self.verdict == "UNSET" else self.verdict

    def get_verdict_frame_hash(self):
        return None if self.verdict_frame_hash == "UNSET" else self.verdict_frame_hash


def _me(*, inflight=None):
    me = SimpleNamespace(
        state=_State(),
        user_id="u1",
        modality="text",
        _frame_hash=lambda f=None: "H",
        _reasoner_run_task=inflight,
        _reasoner_ab_cache=None,
    )
    # Both entry points delegate to the shared core; bind it onto the double so the delegation is
    # exercised rather than mocked away (board #488 — voice swallows failures here, text does not).
    me._compute_and_store_verdict = lambda *a, **kw: RatingHandlersMixin._compute_and_store_verdict(me, *a, **kw)
    me._run_verdict_once = lambda *a, **kw: RatingHandlersMixin._run_verdict_once(me, *a, **kw)
    # Real, not stubbed (board #494): the run compresses the frame it CAPTURED. Leaving this off the
    # double raised AttributeError inside the run — which the voice path swallows, so tests here went
    # red and the sibling F1 test went quietly VACUOUS while still reporting green.
    me._compress_frame_for_vision = lambda *a, **kw: RatingHandlersMixin._compress_frame_for_vision(me, *a, **kw)
    # #530: bound REAL, not stubbed. The double has no _ensure_tier1_loaded, so the real method's
    # except-Exception path runs and returns {} — which is the resilience being asserted: a
    # memory failure must never take down a reasoner run, it just means THE ROOM asks.
    me._setting_facts_for_reasoner = lambda *a, **kw: RatingHandlersMixin._setting_facts_for_reasoner(me)
    return me


def _stub_reasoner(monkeypatch, *, raises=None):
    import services.reasoner as reasoner_mod

    async def fake_run_ab(image_bytes, subject, verdict_model=None, **_):
        if raises:
            raise raises
        return SimpleNamespace(tag="ab")

    async def fake_run_c(ab, **kw):
        return SimpleNamespace(derived=SimpleNamespace(disposition="almost"), phase_runs=[])

    monkeypatch.setattr(reasoner_mod, "run_ab", fake_run_ab)
    monkeypatch.setattr(reasoner_mod, "run_c", fake_run_c)
    monkeypatch.setattr(reasoner_mod, "artifact_to_dict", lambda a: {"derived": {"disposition": a.derived.disposition}})


def test_await_text_verdict_stores_and_reports_ready(monkeypatch):
    """The happy path: the turn waits, the verdict lands, and it is STORED — so a follow-up message
    about the same photo is instant instead of paying ~42s twice (board #488)."""
    _stub_reasoner(monkeypatch)
    me = _me()
    ok = asyncio.run(RatingHandlersMixin._await_text_verdict(me, "date night", "how's this"))
    assert ok is True
    assert me.state.verdict == {"derived": {"disposition": "almost"}}
    assert me.state.verdict_frame_hash == "H"  # stamped, so the narrator can check photo identity


def test_reasoner_failure_returns_false_rather_than_raising(monkeypatch):
    """A reasoner exception must not become a 500 at the app. It becomes False, and the caller turns
    that into a spoken failure — the difference between a broken request and a bad-news turn."""
    _stub_reasoner(monkeypatch, raises=RuntimeError("B timed out"))
    me = _me()
    ok = asyncio.run(RatingHandlersMixin._await_text_verdict(me, "date night", "how's this"))
    assert ok is False
    assert me.state.verdict == "UNSET"  # nothing stored on failure


def test_no_frame_is_not_a_failure_state(monkeypatch):
    _stub_reasoner(monkeypatch)
    me = _me()
    me.state.current_frame = None
    assert asyncio.run(RatingHandlersMixin._await_text_verdict(me, "x", "y")) is False


def test_voice_wrapper_still_swallows(monkeypatch):
    """Voice keeps the two-beat, failure-tolerant shape: a reasoner failure there just means the fork
    sits this beat out. Only TEXT escalates a failure to the user."""
    _stub_reasoner(monkeypatch, raises=RuntimeError("boom"))
    me = _me()
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "x", "y"))  # must not raise
    assert me.state.verdict == "UNSET"


def test_an_impatient_second_message_joins_the_run_instead_of_failing(monkeypatch):
    """R2 (board #497). A ~42s wait is exactly when a user sends again. This used to hit a boolean
    guard, return False, and render as "that didn't come through — send it again?" — and the retry it
    asked for hit the same guard. Now the second turn waits for the run already going.

    Still ONE pipeline run: the concern behind the old guard is intact, only its answer changed.
    """
    _stub_reasoner(monkeypatch)
    me = _me()

    async def two_turns():
        first = asyncio.ensure_future(RatingHandlersMixin._await_text_verdict(me, "date night", "rate this"))
        await asyncio.sleep(0)  # the first turn claims the handle
        second = await RatingHandlersMixin._await_text_verdict(me, "date night", "well??")
        return await first, second

    first_ok, second_ok = asyncio.run(two_turns())
    assert first_ok is True and second_ok is True
    assert me.state.verdict == {"derived": {"disposition": "almost"}}


def test_text_branch_is_gated_on_modality():
    """WIRING ASSERTION (not behaviour - board #497 flagged these greps as claiming more than they
    check). The synchronous wait is TEXT-ONLY. Voice keeps its two-beat flow - it has a head-start and
    a next beat, and making it wait would undo the whole latency campaign. The flag half of the gate
    went with the flag (board #711)."""
    src = inspect.getsource(RatingHandlersMixin._rate_or_analyze_outfit)
    assert '_text_fork = self.modality == "text"' in src
    assert "coaching_fork_enabled" not in src


def test_prod_scorer_runs_concurrently_not_serially():
    """WIRING ASSERTION. #492 keeps the prod scorer for the divergence comparison until it is deleted (before Aug 7).
    Keeping it must not cost the user 3-6s on a wait that is already long, so it runs alongside the
    reasoner rather than ahead of it."""
    src = inspect.getsource(RatingHandlersMixin._rate_or_analyze_outfit)
    assert "asyncio.gather(" in src
    assert "_prod_score," in src
    assert "self._await_text_verdict(" in src


def test_failure_turn_is_not_a_quiet_prod_fallback():
    """WIRING ASSERTION — it proves the constant is REACHED here, not that no quiet prod fallback
    exists anywhere. Fable found two real ones this grep was blind to (Y3's numeric-score fallback in
    the narrator, fixed on the #488 branch). Behaviour lives in test_fork_no_prod_leakage.py.

    NO FALLBACK (#488). Narrating the prod read on fork failure would hide a broken brain behind a
    plausible answer, and would build the UX on a scorer that is being deleted."""
    src = inspect.getsource(RatingHandlersMixin._rate_or_analyze_outfit)
    assert "FORK_READ_FAILED_LINE" in src
    assert FORK_READ_FAILED_LINE  # a real line, not an empty string
    # THE RETRY, NOT THE OLD PHRASING. This asserted "send it again", which was the wording of
    # the #505 line replaced in Phase E A4 -- that line claimed a TRANSMISSION failure for an
    # ANALYSIS failure and asked him to re-send a photo that was fine. What the constraint
    # actually is, and what #505 cited, is that the line leaves him somewhere to go.
    assert "one more" in FORK_READ_FAILED_LINE.lower()
    assert "come through" not in FORK_READ_FAILED_LINE.lower(), (
        "the line is claiming the photo did not arrive again; it did, and the reasoner is what failed"
    )


def test_failure_line_stays_in_her_register():
    """It must not blame the outfit (nothing was read), must not be error boilerplate, and must leave
    the user somewhere to go."""
    line = FORK_READ_FAILED_LINE
    assert len(line.split()) <= 14
    assert "?" in line  # ends in the retry, not a dead end
    for banned in ("error", "500", "server", "exception", "failed", "unable to process"):
        assert banned not in line.lower()


def test_the_wording_stays_a_reviewable_constant():
    """Board #492 asked for the wording to be BROUGHT, not invented silently; #505 approved it.

    The banner moved PROPOSED -> APPROVED, which is why this test changed — but its intent did not:
    a user-facing line that two paths depend on stays a NAMED CONSTANT with its reasoning attached,
    so the next person to question it finds the constraints it was written to rather than an
    f-string at a call site.
    """
    src = inspect.getsource(rh)
    assert "APPROVED WORDING" in src
    assert "board #492" in src and "#505" in src
    assert "PROPOSED WORDING" not in src  # the ruling landed; the pending banner should not linger


def test_joining_a_run_for_a_different_photo_triggers_one_retry(monkeypatch):
    """He re-attached mid-wait, so the run in flight is for the OLD photo. Joining it is not enough —
    the verdict that lands does not answer THIS turn. So: join, notice it served a different frame,
    and take one run of our own.

    (First draft of this test parked a COMPLETED future on the handle, which skips the join branch
    entirely — it passed while testing nothing. The future here is genuinely in flight.)
    """
    _stub_reasoner(monkeypatch)
    me = _me()
    me._frame_hash = lambda f=None: "NEW"  # this turn is about the new photo

    async def run():
        inflight = asyncio.get_running_loop().create_future()
        me._reasoner_run_task = inflight

        async def other_run_lands_for_the_old_photo():
            await asyncio.sleep(0.01)
            me.state.verdict = {"derived": {"disposition": "yes"}}
            me.state.verdict_frame_hash = "OLD"
            inflight.set_result(True)

        _resolver = asyncio.ensure_future(other_run_lands_for_the_old_photo())  # noqa: RUF006 (awaited via inflight)
        return await RatingHandlersMixin._await_text_verdict(me, "date night", "well??")

    assert asyncio.run(run()) is True
    # The retry ran and stored a verdict for THIS frame — not the one it joined.
    assert me.state.verdict_frame_hash == "NEW"


def test_the_retry_is_bounded(monkeypatch):
    """_retry=False is the floor: a second failure reports rather than recursing."""
    _stub_reasoner(monkeypatch)
    me = _me()
    src = inspect.getsource(RatingHandlersMixin._compute_and_store_verdict)
    assert "_retry: bool = True" in src
    assert "_retry=False" in src  # the recursive call disarms itself
    assert "if not _retry:" in src


def test_every_no_verdict_cause_logs_its_own_reason():
    """Fable: the three causes of False collapsed into one log line and the in-flight case logged
    nothing at all, so FORK_READ_FAILED could not be triaged into "pipeline broken" vs "user was
    impatient". Each cause now names itself."""
    src = inspect.getsource(RatingHandlersMixin._compute_and_store_verdict)
    once = inspect.getsource(RatingHandlersMixin._run_verdict_once)
    assert "no_verdict=no_frame" in src
    assert "joining=run_already_in_flight" in src
    assert "no_verdict=joined_run_did_not_serve_this_frame" in src
    assert "no_verdict=frame_superseded_mid_run" in once


def test_the_venue_question_is_asked_after_the_text_fork_not_before(monkeypatch):
    """Y1 (board #497). The gate ahead of the fork is right on VOICE, where the verdict was pre-warmed
    a beat earlier. On TEXT the verdict is computed by this turn, so at gate time there was nothing to
    be conditional about — the gate no-op'd and the turn committed a read for an occasion the
    situation layer had just said it could not resolve. c1 inverted: she guesses exactly where she was
    built to ask."""
    src = inspect.getsource(RatingHandlersMixin._rate_or_analyze_outfit)
    first_gate = src.index("_venue_gate = await self._venue_clarification_gate")
    sync_fork = src.index("self._await_text_verdict(")
    after_gate = src.index("_venue_gate_after = await self._venue_clarification_gate")
    assert first_gate < sync_fork < after_gate  # the second gate reads a verdict that now exists


def test_the_text_door_initialises_the_fsm():
    """Y1: hume.py called init_fsm and conversation.py never did, so `self.fsm is None` on every text
    turn — which made the venue ask-once guard (venue_asked_frame) dead code on the one door where a
    stubbornly-conditional read could otherwise re-ask on every message."""
    import api.routes.conversation as conversation_route

    assert "controller.init_fsm()" in inspect.getsource(conversation_route)


def test_a_joined_run_that_FAILS_does_not_escape_as_an_exception(monkeypatch):
    """The run we join belongs to someone else, so its exception is theirs. Ours must not become a
    500 at the app: the shield suppresses it, we see no verdict landed, we take our own turn — and
    when that fails too, the turn REPORTS (False -> the failure line) rather than raising."""
    _stub_reasoner(monkeypatch, raises=RuntimeError("B timed out"))
    me = _me()

    async def run():
        inflight = asyncio.get_running_loop().create_future()
        me._reasoner_run_task = inflight

        async def other_run_blows_up():
            await asyncio.sleep(0.01)
            inflight.set_exception(RuntimeError("their run died"))

        _r = asyncio.ensure_future(other_run_blows_up())  # noqa: RUF006 (awaited via inflight)
        return await RatingHandlersMixin._await_text_verdict(me, "date night", "well??")

    assert asyncio.run(run()) is False  # reported, not raised
    assert me.state.verdict == "UNSET"


def test_the_retry_floor_returns_false_instead_of_recursing(monkeypatch):
    """_retry=False is the bottom of the recursion. Joining a run that serves a different photo at
    the floor must return False — if this ever recursed, a frame flip-flop would spin forever inside
    one HTTP request."""
    _stub_reasoner(monkeypatch)
    me = _me()
    me._frame_hash = lambda f=None: "NEW"

    async def run():
        inflight = asyncio.get_running_loop().create_future()
        me._reasoner_run_task = inflight

        async def lands_for_the_old_photo():
            await asyncio.sleep(0.01)
            me.state.verdict = {"derived": {"disposition": "yes"}}
            me.state.verdict_frame_hash = "OLD"
            inflight.set_result(True)

        _r = asyncio.ensure_future(lands_for_the_old_photo())  # noqa: RUF006 (awaited via inflight)
        return await RatingHandlersMixin._compute_and_store_verdict(
            me, "date night", "well??", stage="text_sync", _retry=False
        )

    assert asyncio.run(run()) is False
    assert me.state.verdict_frame_hash == "OLD"  # untouched — the floor did not run its own pass


def test_voice_cannot_reach_the_post_fork_venue_gate():
    """Y1's second gate belongs to the text turn only. On voice the verdict was pre-warmed a beat
    earlier, so the ORIGINAL gate already had something to look at — asking again there would be a
    second question about a read she has already committed to."""
    src = inspect.getsource(RatingHandlersMixin._rate_or_analyze_outfit)
    text_branch = src.index("if _text_fork:")
    else_branch = src.index("score_result = await _prod_score", text_branch)
    after_gate = src.index("_venue_gate_after")
    assert text_branch < after_gate < else_branch  # inside the text arm, before the else
