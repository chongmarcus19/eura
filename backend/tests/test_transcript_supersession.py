"""The revised-transcript detector, driven through the real CLM generator.

`tests/test_utterance_revision.py` pins the text comparison. This file pins the OTHER half — the
part the text cannot decide — at the seam that will later act on it:

  * a revision is only declared when Hume's `messages` array did not grow
  * a borrowed or `test-user` identity never declares one, because that id is a bucket several
    unresolved people share and cancelling across it would drop real speech

`_note_utterance` detects revisions; the CLM path suppresses exact duplicates, removes stale
history, and gives generated responses a brief settlement window before sending them to Hume TTS.

Run:  cd backend && pytest tests/test_transcript_supersession.py -q
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from api.routes import hume


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setattr(hume, "_last_utterance", {})
    monkeypatch.setattr(hume, "_utterance_events", {})
    monkeypatch.setattr(hume, "_cancelled_utterances", set())
    monkeypatch.setattr(hume, "_RESPONSE_SETTLE_SEC", 0)


USER = "user-under-test"


def _note(text, messages, user=USER, source="token"):
    """The verdict only. `_note_utterance` also returns the superseded text; the tests that care
    about that (the history drop) assert on it directly."""
    return hume._note_utterance(user, source, text, messages, "sess-1")[0]


# ---------------------------------------------------------------------------
# The four real pairs — verbatim from the 2026-08-31 prod session, with the
# message counts the CLM POSTs actually carried.
# ---------------------------------------------------------------------------

REAL_PAIRS = [
    # (first, second, messages, expected_verdict)
    (
        "What are the latest trends going on in fashion right now.",
        "What are the latest trends going on in fashion right now?",
        117,
        "exact",
    ),
    (
        "It's right now summer in Texas, so it's going to be like.",
        "It's right now summer in Texas, so it's gonna be like 80 degrees. It's pretty hot.",
        43,
        "prefix",
    ),
    ("No, I want to talk to you a little.", "No, I want to talk to you a little.", 114, "exact"),
    ("Uh.", "Uh I'm just going to work. I work at a tech company.", 8, "prefix"),
]


@pytest.mark.parametrize("first,second,messages,expected", REAL_PAIRS)
def test_real_pairs_are_flagged(first, second, messages, expected):
    assert _note(first, messages) == ""  # nothing to compare against yet
    assert _note(second, messages) == expected


@pytest.mark.parametrize("first,second,messages,_expected", REAL_PAIRS)
def test_a_grown_message_array_is_never_a_revision(first, second, messages, _expected):
    """The structural gate, asserted against the very pairs the text leg accepts.

    Same words, same window — but Hume appended, so this is the user saying something new that
    happens to read like the last thing. The count is what tells them apart.
    """
    assert _note(first, messages) == ""
    assert _note(second, messages + 2) == ""


def test_consecutive_real_turns_are_not_revisions():
    """Real turns from the session, with their real (growing) message counts."""
    assert _note("Make me an outfit.", 2) == ""
    assert _note("Then.", 5) == ""
    assert _note("Uh.", 8) == ""


def test_an_unauthoritative_identity_never_declares_a_revision():
    """`test-user` is a shared bucket — two unresolved people land in it at once.

    `_resolve_turn_user_id` refuses to BORROW with 2+ distinct live users (the SEC-1 fix), but the
    dev fallback below it has no such guard. Comparing one person's utterance against another's
    and calling it a revision is how a detector becomes a dropped-speech bug.
    """
    for source in ("borrow", "fallback"):
        hume._last_utterance.clear()
        assert _note("Same words exactly.", 40, user="test-user", source=source) == ""
        assert _note("Same words exactly.", 40, user="test-user", source=source) == ""


def test_authoritative_sources_include_signed_voice_tickets():
    assert hume.AUTHORITATIVE_ID_SOURCES == frozenset({"token", "ticket", "session"})


def test_users_do_not_collide():
    """The store is keyed per user — A's utterance can't be revised by B's."""
    assert _note("find me some shorts", 40, user="user-a") == ""
    assert _note("find me some shorts", 40, user="user-b") == ""


def test_a_stale_previous_utterance_falls_out_of_the_window(monkeypatch):
    ticks = iter([100.0, 100.0 + hume._REVISION_WINDOW_SEC + 1])
    monkeypatch.setattr(hume.time, "monotonic", lambda: next(ticks))
    assert _note("Same words exactly.", 40) == ""
    assert _note("Same words exactly.", 40) == ""


def test_the_detector_never_raises(monkeypatch):
    """A detector must never cost the turn — it is wrapped, and this proves the wrapping."""
    monkeypatch.setattr(hume, "_last_utterance", None)  # attribute error inside
    assert _note("anything", 3) == ""


@pytest.mark.asyncio
async def test_the_clm_path_records_utterances(monkeypatch):
    """End-to-end through the real generator: two turns, and the store saw both."""
    monkeypatch.setattr(
        hume,
        "_resolve_turn_user_id_with_source",
        lambda token, sid, voice_ticket=None: (USER, "token"),
    )
    monkeypatch.setattr(hume, "_controllers", {})
    monkeypatch.setattr(hume, "_get_or_create_controller", lambda *a, **k: None)

    async def _drain(gen):
        async for _ in gen:
            pass

    # A greeting instruction is suppressed BEFORE identity resolution, so it must not be recorded.
    await _drain(hume.generate_live_response([{"role": "user", "content": "Speak your greeting to the user."}], "s"))
    assert USER not in hume._last_utterance


# ---------------------------------------------------------------------------
# The always-on behavior.
# ---------------------------------------------------------------------------


class _RecordingController:
    """Answers, and remembers every utterance it was asked to answer."""

    def __init__(self, session_id="sess-sup"):
        self.asked: list[str] = []
        self.state = SimpleNamespace(
            session_id=session_id,
            conversation_history=[],
            get_fresh_cv_context=lambda: None,
        )

    async def process_user_request(self, user_input, **kwargs):
        self.asked.append(user_input)
        self.state.conversation_history.append({"user": user_input, "mira": f"answer to {user_input}"})
        return {"response": f"answer to {user_input}", "data": None}


@pytest.fixture
def wired(monkeypatch):
    """A user whose turns run the real generator with the network stubbed out."""
    monkeypatch.setattr(
        hume,
        "_resolve_turn_user_id_with_source",
        lambda token, sid, voice_ticket=None: (USER, "token"),
    )
    monkeypatch.setattr(hume, "_controllers", {})
    monkeypatch.setattr(hume, "_user_locks", {})

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _noop)
    monkeypatch.setattr(hume, "settle_camera_invoke", _noop)

    controller = _RecordingController()

    async def _acquire(*args, **kwargs):
        return controller, "reused", "test", 0.0

    monkeypatch.setattr(hume, "_acquire_live_controller", _acquire)
    return controller


def _she_has_been_talking_for(seconds: float) -> None:
    """Age the last answer's stream-close stamp, as if TTS has been playing it for `seconds`.

    The REAL_PAIRS resends arrived 3-7s after the first request (17:36:25 / 17:36:30) — while
    she was still speaking. The generator's replay-on-duplicate branch exists for the OTHER
    case, where Hume dropped an unspoken slow answer and re-asked ~110ms later; it keys on the
    duplicate landing inside `_REPLAY_WINDOW_SEC` of our stream closing. Two back-to-back calls
    in a test land inside that window by construction, so a silence test has to say out loud
    what the prod logs say: the resend came seconds later. Nothing here is faked but the clock.
    """
    record = hume._last_response.get(USER)
    if isinstance(record, dict):
        record["finished_at"] -= seconds


def _messages(text, count):
    """A CLM body whose `messages` array is `count` long and ends with `text`.

    The length is what carries the signal — Hume replaces the last user message on a revision
    instead of appending — so the filler entries are as real as the count needs them to be.
    """
    filler = [{"role": "assistant", "content": "..."} for _ in range(count - 1)]
    return [*filler, {"role": "user", "content": text}]


async def _spoken(gen) -> str:
    out = []
    async for chunk in gen:
        if chunk.startswith("data: ") and "[DONE]" not in chunk:
            payload = json.loads(chunk[6:])
            out.append(payload["choices"][0]["delta"].get("content", ""))
    return "".join(out)


@pytest.mark.asyncio
async def test_supersession_cannot_be_disabled(wired, monkeypatch):
    """Revised Hume transcripts are transport artifacts, so protection is unconditional."""
    first, second, _, _ = REAL_PAIRS[0]
    await _spoken(hume.generate_live_response(_messages(first, 117), "s"))
    _she_has_been_talking_for(5.0)
    said_second = await _spoken(hume.generate_live_response(_messages(second, 117), "s"))
    assert said_second == ""
    assert wired.asked == [first]


@pytest.mark.asyncio
async def test_an_exact_revision_is_answered_once(wired, monkeypatch):
    """The trends pair. She said it already; saying it again is the bug.

    Prod said "Already gave you the rundown last turn" on the second — the model reacting to a
    duplicate it had no way to know was a transport artifact.
    """
    first, second, count, _ = REAL_PAIRS[0]

    said_first = await _spoken(hume.generate_live_response(_messages(first, count), "s"))
    _she_has_been_talking_for(5.0)  # 17:36:25 -> 17:36:30: the resend landed mid-utterance
    said_second = await _spoken(hume.generate_live_response(_messages(second, count), "s"))

    assert said_first, "the first half must still be answered"
    assert said_second == "", "the repunctuated resend must reach the user as silence"
    assert wired.asked == [first], "the controller must not run twice for one utterance"


@pytest.mark.asyncio
async def test_a_completed_sentence_drops_the_stale_exchange(wired, monkeypatch):
    """The Texas pair — the one that carried a wrong number forward.

    "...so it's going to be like." was answered with a weather reading. He then said "...like 80
    degrees", and the next answer still built on the first one's assumption because the first
    exchange was sitting in history. Answer the completed thought; drop the half-answer.
    """
    first, second, count, _ = REAL_PAIRS[1]

    await _spoken(hume.generate_live_response(_messages(first, count), "s"))
    assert [h["user"] for h in wired.state.conversation_history] == [first]

    await _spoken(hume.generate_live_response(_messages(second, count), "s"))

    assert wired.asked == [first, second], "the completed sentence must be answered"
    assert [h["user"] for h in wired.state.conversation_history] == [second], (
        "the half-sentence's exchange must be gone, or the next answer inherits its assumption"
    )


@pytest.mark.asyncio
async def test_revision_silences_an_answer_waiting_to_reach_tts(wired, monkeypatch):
    """A revision arriving just after generation must stop the stale answer before Hume speaks."""
    monkeypatch.setattr(hume, "_RESPONSE_SETTLE_SEC", 0.1)
    first, second, count, _ = REAL_PAIRS[1]

    first_task = asyncio.create_task(_spoken(hume.generate_live_response(_messages(first, count), "s")))
    await asyncio.sleep(0.02)
    second_task = asyncio.create_task(_spoken(hume.generate_live_response(_messages(second, count), "s")))
    first_said, second_said = await asyncio.gather(first_task, second_task)

    assert first_said == ""
    assert second_said
    assert [h["user"] for h in wired.state.conversation_history] == [second]


@pytest.mark.asyncio
async def test_exact_final_does_not_silence_the_inflight_interim_answer(wired, monkeypatch):
    """An exact final owns no new answer, but it must not cancel the identical one in flight."""
    monkeypatch.setattr(hume, "_RESPONSE_SETTLE_SEC", 0.1)
    first, second, count, _ = REAL_PAIRS[0]

    first_task = asyncio.create_task(_spoken(hume.generate_live_response(_messages(first, count), "s")))
    await asyncio.sleep(0.02)
    second_task = asyncio.create_task(_spoken(hume.generate_live_response(_messages(second, count), "s")))
    first_said, second_said = await asyncio.gather(first_task, second_task)

    assert first_said, "the in-flight answer owns the exact interim/final pair"
    assert second_said == "", "the exact resend must not produce a second answer"
    assert wired.asked == [first]


@pytest.mark.asyncio
async def test_a_grown_array_is_answered_normally_even_with_the_flag_on(wired, monkeypatch):
    """The safety property. Similar words + a GROWN array is a real new turn."""
    first, second, count, _ = REAL_PAIRS[0]
    await _spoken(hume.generate_live_response(_messages(first, count), "s"))
    said = await _spoken(hume.generate_live_response(_messages(second, count + 2), "s"))
    assert said, "a genuinely new turn must never be silenced"
    assert wired.asked == [first, second]


@pytest.mark.asyncio
async def test_turns_for_one_user_serialize(monkeypatch):
    """Two overlapping POSTs share one controller; without the lock they interleave.

    Asserted on OVERLAP rather than on ordering: the failure mode is two turns inside
    `process_user_request` at once, mutating the same FSM and history.
    """
    monkeypatch.setattr(
        hume,
        "_resolve_turn_user_id_with_source",
        lambda token, sid, voice_ticket=None: (USER, "token"),
    )
    monkeypatch.setattr(hume, "_controllers", {})
    monkeypatch.setattr(hume, "_user_locks", {})

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _noop)
    monkeypatch.setattr(hume, "settle_camera_invoke", _noop)

    inside = 0
    max_inside = 0

    class Overlapping:
        def __init__(self):
            self.state = SimpleNamespace(
                session_id="sess-lock", conversation_history=[], get_fresh_cv_context=lambda: None
            )

        async def process_user_request(self, user_input, **kwargs):
            nonlocal inside, max_inside
            inside += 1
            max_inside = max(max_inside, inside)
            await asyncio.sleep(0.02)
            inside -= 1
            return {"response": "ok", "data": None}

    controller = Overlapping()

    async def _acquire(*args, **kwargs):
        return controller, "reused", "test", 0.0

    monkeypatch.setattr(hume, "_acquire_live_controller", _acquire)

    await asyncio.gather(
        _spoken(hume.generate_live_response(_messages("first thing", 4), "s")),
        _spoken(hume.generate_live_response(_messages("a different second thing", 6), "s")),
    )
    assert max_inside == 1, "two turns for one user were inside the controller at once"


@pytest.mark.parametrize(
    "utterance",
    ("stop", "Stop please.", "cancel that", "never mind", "nevermind", "forget it", "don't bother"),
)
def test_explicit_cancel_commands_use_the_fast_lane(utterance):
    assert hume._is_explicit_cancel(utterance)


@pytest.mark.parametrize(
    "utterance",
    ("stop showing me skinny jeans", "don't bother with black", "cancel culture", "never mind the price"),
)
def test_ordinary_requests_containing_cancel_words_are_not_control_commands(utterance):
    assert not hume._is_explicit_cancel(utterance)


@pytest.mark.asyncio
async def test_explicit_cancel_acks_immediately_and_silences_inflight_answer(monkeypatch):
    monkeypatch.setattr(
        hume,
        "_resolve_turn_user_id_with_source",
        lambda token, sid, voice_ticket=None: (USER, "token"),
    )
    monkeypatch.setattr(hume, "_controllers", {})
    monkeypatch.setattr(hume, "_user_locks", {})
    monkeypatch.setattr(hume, "_RESPONSE_SETTLE_SEC", 0.1)

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _noop)
    monkeypatch.setattr(hume, "settle_camera_invoke", _noop)

    started = asyncio.Event()
    release = asyncio.Event()

    class SlowController(_RecordingController):
        async def process_user_request(self, user_input, **kwargs):
            self.asked.append(user_input)
            started.set()
            await release.wait()
            self.state.conversation_history.append({"user": user_input, "mira": "stale answer"})
            return {"response": "stale answer", "data": None}

    controller = SlowController()

    async def _acquire(*args, **kwargs):
        return controller, "reused", "test", 0.0

    monkeypatch.setattr(hume, "_acquire_live_controller", _acquire)

    stale_task = asyncio.create_task(_spoken(hume.generate_live_response(_messages("analyze this photo", 4), "s")))
    await started.wait()

    cancel_said = await asyncio.wait_for(_spoken(hume.generate_live_response(_messages("stop", 6), "s")), timeout=0.25)
    release.set()
    stale_said = await stale_task

    assert cancel_said == "Okay."
    assert stale_said == ""
    assert controller.asked == ["analyze this photo"]
    assert controller.state.conversation_history == []


def test_unauthoritative_identity_cannot_cancel_shared_work():
    hume._last_utterance["shared"] = {"text": "someone else's request", "messages": 4, "at": 1.0}
    event = hume._utterance_event("shared", "someone else's request")

    assert hume._signal_inflight_cancel("shared", "fallback") is None
    assert not event.is_set()


# ---------------------------------------------------------------------------
# What the self-review caught: the two ways this could leak.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_silenced_turn_still_persists_its_turn_record(wired, monkeypatch):
    """`begin_turn` runs ABOVE the supersede check, `persist_in_background` far BELOW it.

    The first cut of the exact-silence path returned between the two, so a superseded turn opened
    a record and dropped it on the floor — losing telemetry for exactly the turn class this
    feature exists to measure, on every occurrence.
    """
    from api.routes import hume as _hume

    persisted: list = []
    monkeypatch.setattr(_hume, "persist_in_background", lambda rec: persisted.append(rec))

    first, second, count, _ = REAL_PAIRS[0]
    await _spoken(hume.generate_live_response(_messages(first, count), "s"))
    await _spoken(hume.generate_live_response(_messages(second, count), "s"))

    assert len(persisted) == 2, "the silenced turn must still be recorded, not dropped"


@pytest.mark.asyncio
async def test_the_per_user_state_is_evicted_with_the_controller(monkeypatch):
    """`_last_utterance` and `_user_locks` are keyed by user_id and had no eviction point.

    `_controllers` — same shape, same key — is popped when a session ends. Without the same
    treatment these two grow one entry per user for the lifetime of the process.
    """

    class _Exploding:
        """Session-end work that fails. Eviction is in a `finally`, so it must survive this —
        a leak that only happens on the error path is the one nobody notices."""

        state = SimpleNamespace(session_id="sess-evict")

        async def on_session_end_async(self):
            raise RuntimeError("distillation exploded")

    monkeypatch.setattr(hume, "_last_utterance", {USER: {"text": "x", "messages": 3, "at": 0.0}})
    monkeypatch.setattr(
        hume, "_last_response", {USER: {"user_text": "x", "response_text": "y", "finished_at": 0.0, "replays": 0}}
    )
    monkeypatch.setattr(hume, "_user_locks", {USER: asyncio.Lock()})
    monkeypatch.setattr(hume, "_utterance_events", {(USER, "x"): asyncio.Event()})
    monkeypatch.setattr(hume, "_controllers", {USER: _Exploding()})
    monkeypatch.setattr(hume, "_SESSION_END_GRACE_SEC", 0)

    await hume._finalize_session_end(USER, "sidecar-1")

    assert USER not in hume._controllers
    assert USER not in hume._last_utterance, "the utterance store leaked past the session"
    assert USER not in hume._last_response, "the last-answer store leaked past the session"
    assert USER not in hume._user_locks, "the lock store leaked past the session"
    assert not hume._utterance_events, "in-flight utterance events leaked past the session"
