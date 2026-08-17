"""Speech to text for one onboarding answer, and the judgement about what came back.

Two jobs, and the second is the harder one:

  1. Call Whisper. One retry on a transient failure, then give up — this sits on
     the turn's critical path (board #137 §5 Q2: transcription is inline because
     it's the only signal that decides whether to re-ask; extraction isn't).

  2. Decide whether what came back is an ANSWER. Whisper does not return an error
     for silence — it returns a confident, well-punctuated sentence that the user
     never said. "Thank you." is the classic; so are "you", "Bye.", and a handful
     of others it emits on near-silence, artefacts of its training data. Stored
     unchecked, those become someone's taste profile.

WHAT WE DO NOT DO: judge whether an answer is on-topic. We can't do it cheaply or
reliably, and re-asking someone who answered honestly — just not the way we
expected — is insulting in a way that silence-detection isn't. An off-topic answer
goes to the extractor, which returns nothing, and the field is simply not written.
Silence is recoverable; a judgement about content is not ours to make mid-flow.
"""

from __future__ import annotations

import asyncio
import io
import logging

from services.onboarding.voice.prompts import MIN_ANSWER_MS
from services.onboarding.voice.store import (
    TRANSCRIPT_EMPTY,
    TRANSCRIPT_FAILED,
    TRANSCRIPT_OK,
)

logger = logging.getLogger(__name__)

# gpt-4o-transcribe would also work; whisper-1 is chosen for cost and because its
# failure modes are the ones catalogued below. Overridable for A/B without a deploy.
TRANSCRIPTION_MODEL = "whisper-1"

# One retry, not three. A user is sitting in silence waiting for the next question;
# three backoffs is most of a minute of nothing. Better to re-ask than to stall.
_MAX_ATTEMPTS = 2
_RETRY_BACKOFF_SECONDS = 0.75

# Hard bound on how long we'll wait for a transcription before calling it failed.
_TIMEOUT_SECONDS = 20.0

# Whisper's near-silence hallucinations. It emits these with full confidence on an
# empty or almost-empty clip — they're artefacts of its training corpus (YouTube
# outros, mostly), not anything the microphone heard. Matched on the WHOLE
# normalized transcript only: "thank you" inside a real sentence is real speech,
# and this list must never eat a genuine answer that happens to contain one.
_HALLUCINATION_TRANSCRIPTS = frozenset(
    {
        "you",
        "thank you",
        "thanks for watching",
        "thank you for watching",
        "thank you very much",
        "bye",
        "bye bye",
        "okay",
        "ok",
        ".",
        "...",
        "hmm",
        "uh",
        "um",
        "silence",
        "[silence]",
        "[blank_audio]",
        "[music]",
        "subs by www.zeoranger.co.uk",
    }
)

# Below this there isn't an answer, whatever the words say. Two syllables of real
# speech ("a suit") still clears it; a lone artefact token doesn't.
_MIN_TRANSCRIPT_CHARS = 4


def _normalize(text: str) -> str:
    """Lowercase, strip, and drop trailing punctuation — the form the
    hallucination list is written in."""
    return text.strip().strip(".!?,;: ").lower()


def classify_transcript(text: str | None) -> str:
    """`ok` if this is speech worth keeping, `empty` if it isn't.

    Pure. The only reason it isn't inlined into `transcribe_answer` is that every
    interesting case here is a string, so it can be tested exhaustively without a
    network call or a fixture audio file.
    """
    if not text:
        return TRANSCRIPT_EMPTY
    normalized = _normalize(text)
    if not normalized:
        return TRANSCRIPT_EMPTY
    if normalized in _HALLUCINATION_TRANSCRIPTS:
        return TRANSCRIPT_EMPTY
    if len(normalized) < _MIN_TRANSCRIPT_CHARS:
        return TRANSCRIPT_EMPTY
    return TRANSCRIPT_OK


def classify_typed_answer(text: str | None) -> str:
    """`ok` if someone actually typed an answer, `empty` if they didn't.

    Deliberately NOT `classify_transcript`. The hallucination catalogue exists
    because Whisper INVENTS those phrases on silence — but a user who types
    "thank you" meant it, and refusing their answer because a speech model has a
    quirk would be absurd. Typed input only has to clear "is there anything here",
    which is the same emptiness floor, minus the part about a microphone.
    """
    if not text:
        return TRANSCRIPT_EMPTY
    stripped = _normalize(text)
    if not stripped:
        return TRANSCRIPT_EMPTY
    # No length floor. The floor on the SPOKEN path exists to catch lone artefact
    # tokens Whisper invents; someone who typed "no" chose those two characters,
    # and re-asking them would contradict the `aspiration` extractor's own rule
    # that naming nobody is a real answer.
    return TRANSCRIPT_OK


class TranscriptionResult:
    """What one attempt produced. Not a dataclass because `status` is derived and
    should never be settable independently of the text it describes."""

    __slots__ = ("attempts", "error", "status", "text")

    def __init__(self, text: str | None, status: str, attempts: int = 1, error: str | None = None):
        self.text = text
        self.status = status
        self.attempts = attempts
        self.error = error

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        preview = (self.text or "")[:40]
        return f"TranscriptionResult(status={self.status!r}, attempts={self.attempts}, text={preview!r})"


async def transcribe_answer(
    audio_bytes: bytes,
    filename: str = "answer.m4a",
    duration_ms: int | None = None,
    client=None,
) -> TranscriptionResult:
    """Transcribe one recorded answer. Never raises.

    A failure here costs one field, never the run — the caller stores the status
    and `sequencing` decides whether that means "ask again" or "move on".

    `duration_ms` is the client's own measurement and is used only to SHORT-CIRCUIT:
    a clip too short to contain an answer is rejected before we pay for a
    transcription that would come back as a hallucination anyway. It's advisory
    (a client could lie or omit it), so the same case is caught again afterwards by
    `classify_transcript`. Two cheap checks around one expensive call.
    """
    if duration_ms is not None and duration_ms < MIN_ANSWER_MS:
        logger.info(f"[ONB_STT] clip too short ({duration_ms}ms < {MIN_ANSWER_MS}ms) — not transcribed")
        return TranscriptionResult(None, TRANSCRIPT_EMPTY, attempts=0)

    if not audio_bytes:
        return TranscriptionResult(None, TRANSCRIPT_EMPTY, attempts=0)

    if client is None:
        from services.llm import OpenAIClient

        client = OpenAIClient().async_client

    last_error: Exception | None = None
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            # The SDK wants a file-like with a name — the extension is how the API
            # infers the container, so it has to survive from the upload.
            buffer = io.BytesIO(audio_bytes)
            buffer.name = filename
            response = await asyncio.wait_for(
                client.audio.transcriptions.create(
                    model=TRANSCRIPTION_MODEL,
                    file=buffer,
                    # English-pinned: the launch is men-first US/UK, and leaving
                    # language auto-detect on is how a noisy clip becomes a
                    # confident sentence of Welsh.
                    language="en",
                    response_format="text",
                ),
                timeout=_TIMEOUT_SECONDS,
            )
            text = response if isinstance(response, str) else getattr(response, "text", "")
            status = classify_transcript(text)
            if status == TRANSCRIPT_EMPTY:
                logger.info(f"[ONB_STT] transcript classified empty (attempt {attempt}): {str(text)[:60]!r}")
            return TranscriptionResult(text if status == TRANSCRIPT_OK else None, status, attempts=attempt)

        except TimeoutError as e:
            last_error = e
            logger.warning(f"[ONB_STT] timed out after {_TIMEOUT_SECONDS}s (attempt {attempt})")
        except Exception as e:
            last_error = e
            logger.warning(f"[ONB_STT] transcription failed (attempt {attempt}): {type(e).__name__}: {e}")

        if attempt < _MAX_ATTEMPTS:
            await asyncio.sleep(_RETRY_BACKOFF_SECONDS)

    return TranscriptionResult(
        None,
        TRANSCRIPT_FAILED,
        attempts=_MAX_ATTEMPTS,
        error=f"{type(last_error).__name__}: {last_error}" if last_error else None,
    )
