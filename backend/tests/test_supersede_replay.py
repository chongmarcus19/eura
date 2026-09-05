"""An answer Hume threw away is answered again, not with silence.

THE PROD FAILURE, 2026-09-05 (Railway, user 26f45699, "make me an old money outfit"). Two voice
turns, both answered, neither heard:

    07:44:54.260  [LATENCY] path=live words=10 total_ms=11639
    07:44:54.370  CLM request #2, same sentence
    07:44:54.372  [SUPERSEDE] action=silence kind=exact
    07:44:54.431  app: hume_assistant_end audioChunks=0 audioBytes=0   (no assistant_message)

Hume asks for a response while the user is still finishing their sentence. Answer fast and it gets
spoken; answer slowly and the final transcript lands first, Hume discards the response in flight
and asks again with the corrected text. The exact-supersede branch answers that second ask with an
empty stream, on the reasoning that "she has already said her answer out loud" — true of a
repunctuated resend mid-utterance, and exactly inverted here, where the duplicate exists BECAUSE
nothing was said.

Both duplicates arrived ~110ms after our stream closed. No TTS round-trip fits in a tenth of a
second, so inside a short window the honest reading is that nobody heard anything, and the answer
we already computed can simply be said again.

Run:  cd backend && pytest tests/test_supersede_replay.py -q
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes import hume

ASK = "Make me an old money outfit."
ANSWER = "Cream trousers, a soft knit polo, brown loafers."


class _Controller:
    def __init__(self, response=ANSWER, delay_s=0.0):
        self._response = response
        self._delay_s = delay_s
        self.calls = 0
        self.state = SimpleNamespace(session_id="sess-replay", get_fresh_cv_context=lambda: None)

    async def process_user_request(self, user_input, **kwargs):
        self.calls += 1
        if self._delay_s:
            await asyncio.sleep(self._delay_s)
        return {"response": self._response, "data": None}


@pytest.fixture
def wired(monkeypatch):
    """A connected user whose turns run the real generator, with the network stubbed out."""
    user_id = "test-replay-user"
    session = hume.Session(session_id="sidecar-replay", websocket=None, user_id=user_id)
    monkeypatch.setitem(hume.sessions._sessions, "sidecar-replay", session)

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _noop)
    monkeypatch.setattr(hume, "settle_camera_invoke", _noop)

    controller = _Controller()

    def install(c):
        hume._controllers[user_id] = c
        return c

    install(controller)
    try:
        yield SimpleNamespace(install=install, controller=controller, user_id=user_id)
    finally:
        hume._controllers.pop(user_id, None)
        hume._last_utterance.pop(user_id, None)
        hume._last_response.pop(user_id, None)


async def _turn(text=ASK, messages=None):
    """Drive one CLM turn and return (spoken_text, path)."""
    msgs = messages or [{"role": "user", "content": text}]
    chunks = [c async for c in hume.generate_live_response(msgs, "sidecar-replay")]
    spoken = ""
    for chunk in chunks:
        if not chunk.startswith("data: ") or "[DONE]" in chunk:
            continue
        payload = json.loads(chunk[len("data: ") :])
        spoken += payload["choices"][0]["delta"].get("content") or ""
    return spoken


def _paths(caplog) -> list[str]:
    return re.findall(r"path=(\S+)", " ".join(r.getMessage() for r in caplog.records if "[LATENCY]" in r.getMessage()))


# ---------------------------------------------------------------------------
# The replay.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_duplicate_right_after_the_stream_closes_is_answered_again(wired, caplog):
    """The prod shape: Hume dropped the answer and asked again 110ms later."""
    with caplog.at_level("INFO", logger=hume.logger.name):
        first = await _turn()
        second = await _turn()

    assert first == ANSWER
    assert second == ANSWER, "the duplicate got silence; the user hears nothing at all"
    assert _paths(caplog) == ["live", "superseded_exact_replay"]
    assert wired.controller.calls == 1, "a replay must not re-run the controller"


@pytest.mark.asyncio
async def test_a_duplicate_after_she_has_spoken_is_still_silenced(wired, monkeypatch, caplog):
    """The case the silence was written for. A resend that lands while she is talking must not
    make her say the whole answer twice."""
    monkeypatch.setattr(hume, "_REPLAY_WINDOW_SEC", 0.0)

    with caplog.at_level("INFO", logger=hume.logger.name):
        await _turn()
        second = await _turn()

    assert second == ""
    assert _paths(caplog) == ["live", "superseded_exact"]


@pytest.mark.asyncio
async def test_the_replay_is_capped(wired, caplog):
    """A duplicate loop becomes an echo without a ceiling."""
    with caplog.at_level("INFO", logger=hume.logger.name):
        await _turn()
        spoken = [await _turn() for _ in range(hume._MAX_REPLAYS + 2)]

    assert spoken[: hume._MAX_REPLAYS] == [ANSWER] * hume._MAX_REPLAYS
    assert spoken[hume._MAX_REPLAYS :] == [""] * 2


@pytest.mark.asyncio
async def test_a_different_question_is_never_answered_with_the_last_answer(wired):
    """The record is keyed on the utterance it answered. Replaying across questions would be a
    far worse bug than the silence it replaces."""
    await _turn()
    hume._last_response[wired.user_id]["user_text"] = "something else entirely"
    assert hume._replayable_response(wired.user_id, ASK) == ""


@pytest.mark.asyncio
async def test_an_empty_answer_is_never_recorded(wired):
    """A superseded turn streams nothing. Recording it would let a later duplicate 'replay' air."""
    wired.install(_Controller(response=""))
    await _turn()
    assert wired.user_id not in hume._last_response


@pytest.mark.asyncio
async def test_one_users_answer_never_reaches_another(wired):
    assert hume._replayable_response("somebody-else", ASK) == ""


@pytest.mark.asyncio
async def test_a_genuinely_new_turn_runs_the_controller(wired, caplog):
    """The detector's structural gate — a new turn grows the messages array — still governs."""
    with caplog.at_level("INFO", logger=hume.logger.name):
        await _turn()
        await _turn(
            text="What about shoes?",
            messages=[
                {"role": "user", "content": ASK},
                {"role": "assistant", "content": ANSWER},
                {"role": "user", "content": "What about shoes?"},
            ],
        )

    assert wired.controller.calls == 2
    assert _paths(caplog) == ["live", "live"]
