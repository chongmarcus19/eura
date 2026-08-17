"""The /onboarding endpoints (board #137 §2, shape ruled in #138).

The store is faked in memory and transcription is stubbed, so these tests are
about the DOOR: the sequence guard, the replay guard, the flag, the error codes,
and the two shape decisions the frontend animation depends on — that `learned` is
cumulative, and that extraction is dispatched rather than awaited.
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.onboarding.voice import store
from services.onboarding.voice.prompts import PROMPT_SEQUENCE
from services.onboarding.voice.transcribe import TranscriptionResult

_USER = {"user_id": str(uuid.uuid4()), "email": "test@example.com"}
GOOD_ANSWER = "I'm a software engineer in Brooklyn and I mostly wear workwear."


class _FakeStore:
    """In-memory stand-in with the same contracts as the real one: idempotent
    record, CAS on finalize, user-scoped reads."""

    def __init__(self):
        self.runs: dict[str, store.OnboardingRun] = {}
        self.turns: dict[str, list[store.OnboardingTurn]] = {}
        self.extractions: list[tuple[str, dict, str]] = []

    def start_or_resume_run(self, user_id, prompt_set_version, audio_manifest_version, **kw):
        for run in self.runs.values():
            if run.user_id == user_id and run.is_open:
                return run, True
        run = store.OnboardingRun(
            run_id=str(uuid.uuid4()),
            user_id=user_id,
            status=store.RUN_IN_PROGRESS,
            prompt_set_version=prompt_set_version,
            audio_manifest_version=audio_manifest_version,
            reask_count=0,
            started_at=None,
            last_turn_at=None,
        )
        self.runs[run.run_id] = run
        self.turns[run.run_id] = []
        return run, False

    def get_run(self, run_id, user_id):
        run = self.runs.get(run_id)
        if not run or run.user_id != user_id:
            raise store.RunNotFound(run_id)
        return run

    def list_turns(self, run_id):
        return list(self.turns.get(run_id, []))

    def record_turn(
        self, run_id, user_id, sequence_num, prompt_id, prompt_version, transcript, status_, duration, input_mode=None
    ):
        run = self.get_run(run_id, user_id)
        if run.status != store.RUN_IN_PROGRESS:
            raise store.RunNotWritable(run_id)
        for existing in self.turns[run_id]:
            if existing.sequence_num == sequence_num:
                return existing, False
        turn = store.OnboardingTurn(
            id=str(uuid.uuid4()),
            run_id=run_id,
            user_id=user_id,
            sequence_num=sequence_num,
            prompt_id=prompt_id,
            prompt_version=prompt_version,
            transcript=transcript,
            transcript_status=status_,
            audio_duration_ms=duration,
            input_mode=input_mode,
        )
        self.turns[run_id].append(turn)
        return turn, True

    def set_extraction(self, turn_id, extracted, status_, confidence=None, extractor_version=1):
        self.extractions.append((turn_id, extracted, status_))
        return True

    def bump_reask(self, run_id, user_id):
        run = self.get_run(run_id, user_id)
        from dataclasses import replace

        self.runs[run_id] = replace(run, reask_count=run.reask_count + 1)
        return self.runs[run_id].reask_count

    def mark_awaiting_finalize(self, run_id, user_id):
        run = self.get_run(run_id, user_id)
        if run.status != store.RUN_IN_PROGRESS:
            return False
        from dataclasses import replace

        self.runs[run_id] = replace(run, status=store.RUN_AWAITING_FINALIZE)
        return True


@pytest.fixture
def fake_store():
    return _FakeStore()


@pytest.fixture
def client(fake_store, monkeypatch):
    from api.auth import get_current_user
    from api.routes import onboarding as route

    monkeypatch.setenv("EURA_VOICE_ONBOARDING_ENABLED", "true")
    for name in (
        "start_or_resume_run",
        "get_run",
        "list_turns",
        "record_turn",
        "set_extraction",
        "bump_reask",
        "mark_awaiting_finalize",
    ):
        monkeypatch.setattr(route.store, name, getattr(fake_store, name))

    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[get_current_user] = lambda: _USER

    with patch.object(route, "rate_limiter") as rl:
        rl.is_rate_limited.return_value = (False, 99, 0)
        with TestClient(app) as c:
            yield c
    app.dependency_overrides.clear()


def _stub_extractor():
    """An AsyncMock returning a real result — patching with a plain MagicMock makes
    the awaited call blow up inside the background task's except block, so the test
    passes while exercising nothing."""
    from services.onboarding.voice.extractors import ExtractionResult

    return patch(
        "api.routes.onboarding.extract_for_turn",
        new_callable=AsyncMock,
        return_value=ExtractionResult(
            fields={"occupation": "engineer"}, chips=["engineer"], confidence=0.7, status="ok"
        ),
    )


def _stub_transcription(text=GOOD_ANSWER, status_="ok"):
    async def _fake(audio_bytes, filename="answer.m4a", duration_ms=None, client=None):
        return TranscriptionResult(text if status_ == "ok" else None, status_)

    return patch("api.routes.onboarding.transcribe_answer", _fake)


def _post_turn(client, run_id, prompt_id, seq, action="answer", audio=b"fake-audio"):
    files = {"audio": ("answer.m4a", audio, "audio/m4a")} if action == "answer" else None
    return client.post(
        "/onboarding/turn",
        data={"run_id": run_id, "prompt_id": prompt_id, "sequence_num": seq, "action": action},
        files=files,
    )


def _start(client):
    body = client.get("/onboarding/state").json()["data"]
    return body["run_id"], body


# --------------------------------------------------------------------------- #
# The flag
# --------------------------------------------------------------------------- #


def test_every_route_is_dark_until_the_flag_is_set(client, monkeypatch):
    monkeypatch.setenv("EURA_VOICE_ONBOARDING_ENABLED", "false")
    for method, path in (("get", "/onboarding/state"), ("get", "/onboarding/manifest")):
        response = getattr(client, method)(path)
        assert response.status_code == 503
        assert response.headers["X-Error-Code"] == "ONBOARDING_DISABLED"


def test_the_flag_is_read_per_request_not_at_import(client, monkeypatch):
    """So it can be flipped without a redeploy having baked the old value into a
    module global."""
    assert client.get("/onboarding/state").status_code == 200
    monkeypatch.setenv("EURA_VOICE_ONBOARDING_ENABLED", "")
    assert client.get("/onboarding/state").status_code == 503


# --------------------------------------------------------------------------- #
# State
# --------------------------------------------------------------------------- #


def test_state_starts_a_run_and_opens_on_the_first_prompt(client):
    _, body = _start(client)
    assert body["status"] == "in_progress"
    assert body["next_prompt"]["prompt_id"] == PROMPT_SEQUENCE[0].prompt_id
    assert body["next_prompt"]["sequence_num"] == 0
    assert body["progress"] == {"settled": 0, "total": 7}
    assert body["done"] is False
    assert body["learned"] == []


def test_state_is_idempotent(client):
    """It's the entry point on first open, on returning to the screen, and on cold
    resume — all three have to be the same call."""
    first, _ = _start(client)
    second_body = client.get("/onboarding/state").json()["data"]
    assert second_body["run_id"] == first
    assert second_body["resumed"] is True


def test_the_manifest_lists_every_clip_plus_the_apology(client):
    data = client.get("/onboarding/manifest").json()["data"]
    assert len(data["clips"]) == 7
    assert data["reask"]["audio_key"].startswith("reask.")
    assert all(c["audio_url"] for c in data["clips"])
    assert all(c["text"] for c in data["clips"]), "captions ship with the audio — some users have no headphones"


# --------------------------------------------------------------------------- #
# A turn
# --------------------------------------------------------------------------- #


def test_answering_advances_and_returns_the_next_prompt(client):
    run_id, _ = _start(client)
    with _stub_transcription():
        body = _post_turn(client, run_id, "intro_who", 0).json()["data"]

    assert body["transcript"] == GOOD_ANSWER
    assert body["transcript_status"] == "ok"
    assert body["next_prompt"]["prompt_id"] == PROMPT_SEQUENCE[1].prompt_id
    assert body["progress"]["settled"] == 1


def test_extraction_is_dispatched_not_awaited(client, fake_store):
    """The whole latency shape. If this ever becomes an await, every turn grows a
    second of dead air in the one experience whose job is to prove she isn't a
    form."""
    run_id, _ = _start(client)
    with _stub_transcription(), _stub_extractor() as extractor:
        _post_turn(client, run_id, "intro_who", 0)

    # TestClient runs background tasks after the response, so it HAS been called —
    # what matters is that it went through BackgroundTasks rather than inline.
    assert extractor.called
    source = Path(__file__).parent.parent / "api" / "routes" / "onboarding.py"
    assert "background_tasks.add_task(_extract_and_store" in source.read_text()
    assert "await _extract_and_store" not in source.read_text()


def test_learned_is_cumulative_and_carries_chips(client, fake_store):
    """The animation's source of truth. A client that dropped a response or
    backgrounded the app gets the whole picture back rather than needing to have
    kept every delta."""
    run_id, _ = _start(client)
    with _stub_transcription(), _stub_extractor():
        _post_turn(client, run_id, "intro_who", 0)

    # Simulate the extractor having landed on turn 0.
    turn = fake_store.turns[run_id][0]
    from dataclasses import replace

    fake_store.turns[run_id][0] = replace(
        turn,
        extracted={"fields": {"occupation": "engineer"}, "quotes": [], "chips": ["engineer"]},
        extraction_status="ok",
    )

    with _stub_transcription(), _stub_extractor():
        body = _post_turn(client, run_id, "style_now", 1).json()["data"]

    learned = body["learned"]
    assert len(learned) == 2, "every turn so far, not just this one"
    assert learned[0]["chips"] == ["engineer"]
    assert learned[0]["status"] == "ok"
    assert learned[1]["status"] == "pending", "a still-running extraction holds its slot"


def test_a_skip_needs_no_audio_and_moves_on(client):
    run_id, _ = _start(client)
    body = _post_turn(client, run_id, "intro_who", 0, action="skip", audio=None).json()["data"]

    assert body["transcript_status"] == "skipped"
    assert body["next_prompt"]["prompt_id"] == PROMPT_SEQUENCE[1].prompt_id


def test_silence_re_asks_the_same_prompt_and_spends_the_budget(client, fake_store):
    run_id, _ = _start(client)
    with _stub_transcription(status_="empty"):
        body = _post_turn(client, run_id, "intro_who", 0).json()["data"]

    assert body["next_prompt"]["prompt_id"] == "intro_who"
    assert body["next_prompt"]["is_reask"] is True
    assert body["next_prompt"]["audio_key"] == "reask", "the apology plays, not the question again"
    assert fake_store.runs[run_id].reask_count == 1


def test_a_skip_never_spends_the_re_ask_budget(client, fake_store):
    """It's the user's decision, not a failure to hear them."""
    run_id, _ = _start(client)
    _post_turn(client, run_id, "intro_who", 0, action="skip", audio=None)
    assert fake_store.runs[run_id].reask_count == 0


def test_the_last_answer_dispatches_finalize_without_waiting_for_it(client, fake_store):
    """The last turn's response must land as fast as every other one — the client
    sees `done` immediately and the writers run behind it."""
    run_id, _ = _start(client)
    with (
        _stub_transcription(),
        _stub_extractor(),
        patch("api.routes.onboarding.finalize_run", new_callable=AsyncMock) as finalize,
    ):
        for seq, prompt in enumerate(PROMPT_SEQUENCE):
            _post_turn(client, run_id, prompt.prompt_id, seq)

    assert finalize.await_count == 1
    source = (Path(__file__).parent.parent / "api" / "routes" / "onboarding.py").read_text()
    assert "background_tasks.add_task(_finalize_quietly" in source


def test_a_run_that_never_finalized_is_re_kicked_on_the_next_state(client, fake_store):
    """The retry. A run stuck at awaiting_finalize is one whose writers never ran —
    app killed between the last answer and the background task, or finalize threw."""
    run_id, _ = _start(client)
    with _stub_transcription(), _stub_extractor(), patch("api.routes.onboarding.finalize_run", new_callable=AsyncMock):
        for seq, prompt in enumerate(PROMPT_SEQUENCE):
            _post_turn(client, run_id, prompt.prompt_id, seq)

    with patch("api.routes.onboarding.finalize_run", new_callable=AsyncMock) as finalize:
        client.get("/onboarding/state")

    assert finalize.await_count == 1


def test_a_finalize_failure_never_reaches_the_user(client, fake_store):
    """They just finished onboarding. Whatever went wrong behind the screen, the
    screen says done — and the next /state retries it."""
    run_id, _ = _start(client)
    with (
        _stub_transcription(),
        _stub_extractor(),
        patch("api.routes.onboarding.finalize_run", new_callable=AsyncMock, side_effect=RuntimeError("db down")),
    ):
        for seq, prompt in enumerate(PROMPT_SEQUENCE):
            response = _post_turn(client, run_id, prompt.prompt_id, seq)

    assert response.status_code == 200
    assert response.json()["data"]["done"] is True


def test_finalize_refuses_an_unfinished_conversation(client):
    run_id, _ = _start(client)
    with _stub_transcription(), _stub_extractor():
        _post_turn(client, run_id, "intro_who", 0)

    response = client.post("/onboarding/finalize")
    assert response.status_code == 409
    assert response.headers["X-Error-Code"] == "ONBOARDING_INCOMPLETE"


def test_the_last_answer_leaves_the_run_awaiting_finalize(client, fake_store):
    run_id, _ = _start(client)
    with _stub_transcription(), _stub_extractor(), patch("api.routes.onboarding.finalize_run", new_callable=AsyncMock):
        for seq, prompt in enumerate(PROMPT_SEQUENCE):
            body = _post_turn(client, run_id, prompt.prompt_id, seq).json()["data"]

    assert body["done"] is True
    assert body["next_prompt"] is None
    assert body["status"] == "awaiting_finalize"
    assert body["progress"] == {"settled": 7, "total": 7}


# --------------------------------------------------------------------------- #
# Guards
# --------------------------------------------------------------------------- #


def test_a_replayed_turn_is_not_transcribed_again(client, fake_store):
    """Checked BEFORE transcription: a retransmit that got as far as the API would
    otherwise be billed twice for an answer already stored."""
    run_id, _ = _start(client)
    calls = []

    async def _counting(audio_bytes, filename="a.m4a", duration_ms=None, client=None):
        calls.append(1)
        return TranscriptionResult(GOOD_ANSWER, "ok")

    with patch("api.routes.onboarding.transcribe_answer", _counting), _stub_extractor():
        _post_turn(client, run_id, "intro_who", 0)
        response = _post_turn(client, run_id, "intro_who", 0)

    assert response.status_code == 200
    assert len(calls) == 1, "the replay must not reach Whisper"
    assert len(fake_store.turns[run_id]) == 1


def test_a_client_out_of_step_is_told_what_to_play(client):
    """409 with the real next prompt in the body, so it re-syncs instead of
    guessing."""
    run_id, _ = _start(client)
    response = _post_turn(client, run_id, "intro_who", 4)

    assert response.status_code == 409
    assert response.headers["X-Error-Code"] == "ONBOARDING_SEQUENCE_MISMATCH"
    detail = response.json()["detail"]
    assert detail["expected_sequence_num"] == 0
    assert detail["next_prompt"]["prompt_id"] == "intro_who"


def test_answering_the_wrong_prompt_is_refused_even_at_the_right_index(client):
    """The client is a beat behind on WHICH question, which is the same bug as
    being behind on the index and must not be stored as an answer to something
    the user was never asked."""
    run_id, _ = _start(client)
    response = _post_turn(client, run_id, "aspiration", 0)

    assert response.status_code == 409
    assert response.headers["X-Error-Code"] == "ONBOARDING_SEQUENCE_MISMATCH"


def test_a_turn_against_an_unknown_run_is_a_404(client):
    response = _post_turn(client, str(uuid.uuid4()), "intro_who", 0)
    assert response.status_code == 404
    assert response.headers["X-Error-Code"] == "ONBOARDING_RUN_NOT_FOUND"


def test_a_finished_run_takes_no_more_turns(client, fake_store):
    run_id, _ = _start(client)
    with _stub_transcription(), _stub_extractor(), patch("api.routes.onboarding.finalize_run", new_callable=AsyncMock):
        for seq, prompt in enumerate(PROMPT_SEQUENCE):
            _post_turn(client, run_id, prompt.prompt_id, seq)

    response = _post_turn(client, run_id, "intro_who", 7)
    assert response.status_code == 409
    assert response.headers["X-Error-Code"] == "ONBOARDING_RUN_COMPLETE"


def test_an_unsupported_audio_format_is_refused_before_anything_is_spent(client):
    run_id, _ = _start(client)
    response = client.post(
        "/onboarding/turn",
        data={"run_id": run_id, "prompt_id": "intro_who", "sequence_num": 0, "action": "answer"},
        files={"audio": ("answer.txt", b"not audio", "text/plain")},
    )
    assert response.status_code == 415
    assert response.headers["X-Error-Code"] == "AUDIO_UNSUPPORTED"


def test_an_oversized_upload_is_refused(client):
    from api.routes.onboarding import MAX_AUDIO_BYTES

    run_id, _ = _start(client)
    response = _post_turn(client, run_id, "intro_who", 0, audio=b"x" * (MAX_AUDIO_BYTES + 1))
    assert response.status_code == 413
    assert response.headers["X-Error-Code"] == "AUDIO_TOO_LARGE"


def test_an_answer_with_no_audio_at_all_is_a_400(client):
    run_id, _ = _start(client)
    response = client.post(
        "/onboarding/turn",
        data={"run_id": run_id, "prompt_id": "intro_who", "sequence_num": 0, "action": "answer"},
    )
    assert response.status_code == 400
    assert response.headers["X-Error-Code"] == "AUDIO_UNSUPPORTED"


def test_rate_limiting_is_reported_with_its_own_code(client):
    from api.routes import onboarding as route

    run_id, _ = _start(client)
    with patch.object(route.rate_limiter, "is_rate_limited", return_value=(True, 0, 60)):
        response = _post_turn(client, run_id, "intro_who", 0)
    assert response.status_code == 429
    assert response.headers["X-Error-Code"] == "RATE_LIMITED"


# --------------------------------------------------------------------------- #
# Typed answers — she always speaks, the user answers however they can
# --------------------------------------------------------------------------- #


def _post_text(client, run_id, prompt_id, seq, text=GOOD_ANSWER):
    return client.post(
        "/onboarding/turn",
        data={
            "run_id": run_id,
            "prompt_id": prompt_id,
            "sequence_num": seq,
            "action": "answer",
            "transcript_text": text,
        },
    )


def test_a_typed_answer_never_reaches_whisper(client):
    """The one thing a text turn skips. Everything after transcription is the same
    code, which is what makes a typed run a fair rehearsal of a spoken one."""
    run_id, _ = _start(client)
    calls = []

    async def _counting(*a, **kw):
        calls.append(1)
        return TranscriptionResult(GOOD_ANSWER, "ok")

    with patch("api.routes.onboarding.transcribe_answer", _counting), _stub_extractor():
        body = _post_text(client, run_id, "intro_who", 0).json()["data"]

    assert calls == []
    assert body["transcript"] == GOOD_ANSWER
    assert body["input_mode"] == "text"
    assert body["next_prompt"]["prompt_id"] == PROMPT_SEQUENCE[1].prompt_id


def test_how_the_answer_arrived_is_recorded(client, fake_store):
    """Without this, typed answers hide inside runs labelled `onboarding_voice` and
    the voice-vs-quiz comparison stops meaning anything — the same mistake as
    reusing the quiz taste source would have been."""
    run_id, _ = _start(client)
    with _stub_transcription(), _stub_extractor():
        _post_turn(client, run_id, "intro_who", 0)
    with _stub_extractor():
        _post_text(client, run_id, "style_now", 1)
    _post_turn(client, run_id, "best_outfit", 2, action="skip", audio=None)

    modes = [t.input_mode for t in fake_store.turns[run_id]]
    assert modes == ["voice", "text", None], "a skip is not a spoken answer"


def test_a_blank_text_field_alongside_audio_is_an_unused_field_not_an_answer(client):
    """A browser building one FormData per turn appends transcript_text="" on the
    SPOKEN turns too. Reading that as "they typed something" would 400 every voice
    turn with AMBIGUOUS_ANSWER — a client-integration failure that reads like a
    server bug."""
    run_id, _ = _start(client)
    with _stub_transcription(), _stub_extractor():
        response = client.post(
            "/onboarding/turn",
            data={
                "run_id": run_id,
                "prompt_id": "intro_who",
                "sequence_num": 0,
                "action": "answer",
                "transcript_text": "",
            },
            files={"audio": ("answer.m4a", b"fake-audio", "audio/m4a")},
        )

    assert response.status_code == 200
    body = response.json()["data"]
    assert body["input_mode"] == "voice"
    assert body["transcript"] == GOOD_ANSWER


def test_sending_both_audio_and_text_is_refused(client):
    """Ambiguous input is a client bug. Picking one for them hides it until
    somebody wonders why half their answers went missing."""
    run_id, _ = _start(client)
    response = client.post(
        "/onboarding/turn",
        data={
            "run_id": run_id,
            "prompt_id": "intro_who",
            "sequence_num": 0,
            "action": "answer",
            "transcript_text": GOOD_ANSWER,
        },
        files={"audio": ("answer.m4a", b"audio", "audio/m4a")},
    )
    assert response.status_code == 400
    assert response.headers["X-Error-Code"] == "AMBIGUOUS_ANSWER"


def test_an_empty_typed_answer_re_asks_like_silence_does(client):
    run_id, _ = _start(client)
    body = _post_text(client, run_id, "intro_who", 0, text="   ").json()["data"]

    assert body["transcript_status"] == "empty"
    assert body["next_prompt"]["prompt_id"] == "intro_who"
    assert body["next_prompt"]["is_reask"] is True


def test_someone_typing_thank_you_meant_it(client):
    """`classify_typed_answer` deliberately skips the hallucination catalogue —
    that list exists because Whisper INVENTS those phrases on silence. Refusing a
    typed answer for a speech model's quirk would be absurd."""
    run_id, _ = _start(client)
    with _stub_extractor():
        body = _post_text(client, run_id, "intro_who", 0, text="Thank you").json()["data"]

    assert body["transcript_status"] == "ok"
    assert body["transcript"] == "Thank you"


def test_an_essay_is_refused(client):
    from api.routes.onboarding import MAX_TRANSCRIPT_CHARS

    run_id, _ = _start(client)
    response = _post_text(client, run_id, "intro_who", 0, text="x" * (MAX_TRANSCRIPT_CHARS + 1))
    assert response.status_code == 413
    assert response.headers["X-Error-Code"] == "ANSWER_TOO_LONG"


def test_a_typed_run_reaches_the_end_like_a_spoken_one(client, fake_store):
    """The harness path: every guard, every extractor, every writer — minus Whisper."""
    run_id, _ = _start(client)
    with _stub_extractor(), patch("api.routes.onboarding.finalize_run", new_callable=AsyncMock):
        for seq, prompt in enumerate(PROMPT_SEQUENCE):
            body = _post_text(client, run_id, prompt.prompt_id, seq).json()["data"]

    assert body["done"] is True
    assert body["status"] == "awaiting_finalize"
    assert body["progress"] == {"settled": 7, "total": 7}


# --------------------------------------------------------------------------- #
# The clips ship with the code
# --------------------------------------------------------------------------- #


def test_every_clip_the_manifest_promises_is_actually_committed():
    """The manifest is generated from prompts.py, the files are generated from the
    same place, and nothing has checked that both happened. A manifest promising
    seven clips over a directory holding six is a user stuck at whichever question
    was never rendered."""
    from services.onboarding.voice.manifest import audio_path, build_manifest, reask_audio_key

    manifest = build_manifest()
    for clip in manifest["clips"]:
        assert audio_path(clip["audio_key"]) is not None, f"{clip['prompt_id']} has no committed audio"
    assert audio_path(reask_audio_key()) is not None, "the apology clip is played on every re-ask"


def test_a_clip_is_served_from_disk(client):
    from services.onboarding.voice.prompts import PROMPT_SEQUENCE

    response = client.get(f"/onboarding/audio/{PROMPT_SEQUENCE[0].audio_key}")

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert "immutable" in response.headers.get("cache-control", ""), "content-addressed bytes never change"
    assert len(response.content) > 10_000, "that's not an mp3"


def test_the_audio_route_will_not_serve_a_path_it_was_handed(client):
    """The key arrives in a URL, and `../../.env` is also a filename. Matched
    against the known set rather than joined onto a directory."""
    for hostile in ("..%2f..%2f.env", "nope.mp3"):
        assert client.get(f"/onboarding/audio/{hostile}").status_code == 404


def test_a_cdn_takes_over_when_one_is_configured(monkeypatch):
    """Serving from the repo is what ships; putting a CDN in front later is a
    config change, not a rewrite."""
    import importlib

    from services.onboarding.voice import manifest as m

    monkeypatch.setenv("ONBOARDING_AUDIO_BASE_URL", "https://cdn.example.com")
    reloaded = importlib.reload(m)
    try:
        assert reloaded.audio_url("intro_who.abc.mp3").startswith("https://cdn.example.com/")
    finally:
        monkeypatch.delenv("ONBOARDING_AUDIO_BASE_URL")
        importlib.reload(m)
