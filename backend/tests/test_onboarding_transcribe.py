"""Transcription for one onboarding answer (board #137 §5 Q3).

No network — the OpenAI client is injected. The interesting half of this module
is not the API call, it's the judgement about what came back: Whisper does not
return an error for silence, it returns a confident sentence nobody said. Most of
these tests are about that.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.onboarding.voice.transcribe import (
    classify_transcript,
    transcribe_answer,
)

REAL_ANSWER = "I'm a software engineer, I live in Brooklyn, and my weeks are mostly office days."


class _FakeTranscriptions:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        nxt = self._responses.pop(0) if self._responses else ""
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


class _FakeClient:
    def __init__(self, *responses):
        self.audio = type("_Audio", (), {})()
        self.audio.transcriptions = _FakeTranscriptions(responses)


# --------------------------------------------------------------------------- #
# The classifier — pure, and where the real risk lives
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "hallucination",
    ["Thank you.", "thank you", "you", "Bye.", "Thanks for watching!", "[BLANK_AUDIO]", "...", "Okay."],
)
def test_whispers_silence_hallucinations_are_not_answers(hallucination):
    """Whisper emits these with full confidence on an empty clip — artefacts of
    its training data, not anything the microphone heard. Stored unchecked, they
    become someone's taste profile."""
    assert classify_transcript(hallucination) == "empty"


def test_a_hallucination_phrase_inside_a_real_sentence_is_still_a_real_answer():
    """The list matches the WHOLE transcript only. Eating a genuine answer because
    it happens to contain 'thank you' would be a far worse failure than keeping
    one bad row."""
    assert classify_transcript("Thank you, mostly I wear workwear and old band tees.") == "ok"
    assert classify_transcript("You know, I'd say I dress pretty simply.") == "ok"


@pytest.mark.parametrize("blank", [None, "", "   ", "\n\t ", ".", "?"])
def test_nothing_at_all_is_empty(blank):
    assert classify_transcript(blank) == "empty"


def test_a_short_but_real_answer_survives():
    """Someone answering 'a navy suit' has answered. The length floor exists to
    catch lone artefact tokens, not terse people."""
    assert classify_transcript("A navy suit.") == "ok"
    assert classify_transcript("Mostly jeans.") == "ok"


def test_a_normal_answer_is_ok():
    assert classify_transcript(REAL_ANSWER) == "ok"


# --------------------------------------------------------------------------- #
# The call
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_a_good_clip_comes_back_transcribed():
    client = _FakeClient(REAL_ANSWER)
    result = await transcribe_answer(b"audio-bytes", duration_ms=9000, client=client)

    assert result.status == "ok"
    assert result.text == REAL_ANSWER
    assert result.attempts == 1


@pytest.mark.asyncio
async def test_a_clip_too_short_to_contain_an_answer_is_never_sent():
    """The short-circuit is about money and honesty: transcribing 400ms of room
    noise costs a call and returns a hallucination we'd then have to catch."""
    client = _FakeClient(REAL_ANSWER)
    result = await transcribe_answer(b"tiny", duration_ms=400, client=client)

    assert result.status == "empty"
    assert result.attempts == 0
    assert client.audio.transcriptions.calls == [], "must not call the API for a clip that can't hold an answer"


@pytest.mark.asyncio
async def test_a_lying_or_missing_duration_is_still_caught_after_the_call():
    """`duration_ms` is the client's own measurement, so it's advisory. The same
    case is caught again by the classifier — two cheap checks around one
    expensive call."""
    client = _FakeClient("Thank you.")
    result = await transcribe_answer(b"audio", duration_ms=None, client=client)

    assert result.status == "empty"
    assert len(client.audio.transcriptions.calls) == 1


@pytest.mark.asyncio
async def test_a_transient_failure_is_retried_once_and_can_succeed():
    client = _FakeClient(RuntimeError("502 upstream"), REAL_ANSWER)
    result = await transcribe_answer(b"audio", duration_ms=9000, client=client)

    assert result.status == "ok"
    assert result.attempts == 2


@pytest.mark.asyncio
async def test_it_gives_up_after_the_second_failure_rather_than_stalling_the_turn():
    """A user is sitting in silence waiting for the next question. Three backoffs
    is most of a minute of nothing — better to re-ask than to stall."""
    client = _FakeClient(RuntimeError("boom"), RuntimeError("boom again"), REAL_ANSWER)
    result = await transcribe_answer(b"audio", duration_ms=9000, client=client)

    assert result.status == "failed"
    assert result.attempts == 2
    assert len(client.audio.transcriptions.calls) == 2, "must not keep trying past the cap"
    assert "boom again" in (result.error or "")


@pytest.mark.asyncio
async def test_a_failure_never_raises_into_the_turn():
    """`failed` is a value the caller stores and sequencing acts on. An exception
    here would take out the whole turn for what should cost one field."""
    client = _FakeClient(RuntimeError("x"), RuntimeError("x"))
    result = await transcribe_answer(b"audio", duration_ms=5000, client=client)
    assert result.status == "failed"


@pytest.mark.asyncio
async def test_the_upload_keeps_its_extension_and_pins_english():
    """The API infers the container from the filename, so the extension has to
    survive from the upload. Language is pinned because auto-detect is how a noisy
    clip becomes a confident sentence in the wrong language."""
    client = _FakeClient(REAL_ANSWER)
    await transcribe_answer(b"audio", filename="answer.wav", duration_ms=9000, client=client)

    call = client.audio.transcriptions.calls[0]
    assert call["file"].name == "answer.wav"
    assert call["language"] == "en"


@pytest.mark.asyncio
async def test_empty_bytes_short_circuit():
    client = _FakeClient(REAL_ANSWER)
    result = await transcribe_answer(b"", duration_ms=9000, client=client)
    assert result.status == "empty"
    assert client.audio.transcriptions.calls == []


def test_a_short_typed_answer_is_taken_at_face_value():
    """The length floor on the SPOKEN path catches lone tokens Whisper invents on
    silence. Someone who TYPED "no" chose those two characters — re-asking them
    would contradict the aspiration extractor's own rule that naming nobody is a
    real answer."""
    from services.onboarding.voice.transcribe import classify_typed_answer

    for typed in ("no", "No.", "n/a", "nope", "not really"):
        assert classify_typed_answer(typed) == "ok", f"{typed!r} is a deliberate answer"


def test_a_blank_typed_answer_is_still_empty():
    from services.onboarding.voice.transcribe import classify_typed_answer

    for blank in ("", "   ", "\n", "..."):
        assert classify_typed_answer(blank) == "empty"
