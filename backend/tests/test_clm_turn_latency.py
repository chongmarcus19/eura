"""Every CLM turn accounts for the time Hume spent waiting on us.

Latency is the one property of the voice path that no other test can see. The controller can be
correct, the cards can render, and the product still feels slow — so the split has to be measured
rather than reasoned about, and it has to be measured on the real generator, because the pieces that
cost time (controller await, the per-word drip) live inside it.

The line these tests pin splits the server's share three ways:

  controller_ms   ours — model, prompt, tools, DB
  first_chunk_ms  request in -> first token out
  drip_ms         first token -> [DONE]; the `asyncio.sleep(0.02)` per word in the stream loop

That last one is the interesting number. `generate_live_response`'s own docstring says Hume
concatenates the entire SSE stream into ONE utterance — if that holds, drip_ms is latency bought for
nothing, and pinning it here is what will let us prove or kill it with real numbers instead of a
reading of the docs.
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes import hume


class SlowController:
    """A controller that takes a known, non-trivial amount of time to answer."""

    def __init__(self, response: str, delay_s: float):
        self._response = response
        self._delay_s = delay_s
        self.state = SimpleNamespace(
            session_id="sess-latency",
            get_fresh_cv_context=lambda: None,
        )

    async def process_user_request(self, user_input, **kwargs):
        await asyncio.sleep(self._delay_s)
        return {"response": self._response, "data": None}


@pytest.fixture
def wired(monkeypatch):
    """A connected user whose turn runs the real generator, with the network stubbed out.

    Yields (install_controller, monkeypatch) so a test can additionally slow down one of the
    stubbed-out network calls.
    """
    user_id = "test-latency-user"
    session = hume.Session(session_id="sidecar-lat", websocket=None, user_id=user_id)
    monkeypatch.setitem(hume.sessions._sessions, "sidecar-lat", session)

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _noop)
    monkeypatch.setattr(hume, "settle_camera_invoke", _noop)

    def install(controller):
        hume._controllers[user_id] = controller

    yield install
    hume._controllers.pop(user_id, None)


async def _drain(gen) -> list[str]:
    return [chunk async for chunk in gen]


def _latency_line(caplog) -> dict[str, float | str]:
    """The one [LATENCY] stage=clm_turn record, parsed into its fields."""
    lines = [r.getMessage() for r in caplog.records if "[LATENCY]" in r.getMessage()]
    assert len(lines) == 1, f"expected exactly one [LATENCY] line, got {lines}"
    fields: dict[str, float | str] = {}
    for key, value in re.findall(r"(\w+)=(\S+)", lines[0]):
        try:
            fields[key] = float(value)
        except ValueError:
            fields[key] = value
    return fields


@pytest.mark.asyncio
async def test_turn_reports_the_controllers_share_of_the_wait(wired, caplog):
    """controller_ms reflects real time spent in the controller, not a constant."""
    wired(SlowController("Navy works here.", delay_s=0.25))

    with caplog.at_level("INFO", logger=hume.logger.name):
        await _drain(hume.generate_live_response([{"role": "user", "content": "what colour?"}], "sidecar-lat"))

    f = _latency_line(caplog)
    assert f["stage"] == "clm_turn"
    assert f["path"] == "live"
    # 250ms of controller has to show up as ~250ms. Generous upper bound so a loaded CI box can't
    # flake it; the lower bound is what actually pins the wiring.
    assert 240 <= f["controller_ms"] < 2000, f
    # The first token cannot precede the controller that produced it.
    assert f["first_chunk_ms"] >= f["controller_ms"], f


@pytest.mark.asyncio
async def test_a_long_answer_is_handed_over_at_once(wired, caplog):
    """No per-word delay in the stream loop. This is a regression guard, and it has teeth.

    A `sleep` between words reached production once already: copied out of the dev echo bot in
    52970f8, where its comment said "simulate streaming", into the real path in 02ae5c2, where the
    comment was dropped and the delay stayed. It cost 872ms on this exact input — a 40-word answer
    that was ALREADY COMPLETE before the loop began. Nothing here streams as it is produced, and
    Hume concatenates the whole stream into one utterance before synthesising, so any delay between
    words is silence the user sits in for nothing.

    The threshold is deliberately far below the old cost and far above real loop overhead: it fails
    on a re-added sleep of even 2ms/word, and cannot flake on a loaded CI box.
    """
    long_answer = " ".join(["word"] * 40)
    wired(SlowController(long_answer, delay_s=0.0))

    with caplog.at_level("INFO", logger=hume.logger.name):
        await _drain(hume.generate_live_response([{"role": "user", "content": "tell me more"}], "sidecar-lat"))

    f = _latency_line(caplog)
    assert f["words"] == 40
    assert f["drip_ms"] < 80, f"40 words should stream at once; a per-word delay is back: {f}"
    assert f["total_ms"] >= f["drip_ms"], f


@pytest.mark.asyncio
async def test_a_slow_weather_lookup_cannot_hold_the_turn(wired, monkeypatch, caplog):
    """The pre-turn ambient resolve is budgeted, so a stalled upstream costs the budget, not the turn.

    It sits AHEAD of the controller and wraps a live HTTP call whose own timeout is 10s. Unbudgeted,
    a slow weather API was ten seconds of silence on the first turn of a session. Safe to cut short
    because ambient_context's contract is explicit: it "never raises — ambient context is a silent
    enhancement, not a gate", so a timeout lands in the same state a failure already lands in.
    """

    async def _stalls_forever(*args, **kwargs):
        await asyncio.sleep(30)

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _stalls_forever)
    monkeypatch.setattr(hume, "AMBIENT_BUDGET_SEC", 0.2)
    wired(SlowController("Navy.", delay_s=0.0))

    with caplog.at_level("INFO", logger=hume.logger.name):
        chunks = await _drain(hume.generate_live_response([{"role": "user", "content": "what colour?"}], "sidecar-lat"))

    # The turn completed rather than hanging for the upstream's 30s.
    assert any("[DONE]" in c for c in chunks)
    f = _latency_line(caplog)
    assert f["total_ms"] < 3000, f"the ambient budget did not cut the wait short: {f}"
    assert any("Ambient context exceeded" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_greeting_path_is_measured_too(wired, caplog):
    """Session-start latency is the first thing a user ever waits on, and it skips the controller.

    It is also the cleanest read on the drip: nothing else is in it.
    """
    wired(SlowController("unused", delay_s=0.0))

    with caplog.at_level("INFO", logger=hume.logger.name):
        await _drain(
            hume.generate_live_response([{"role": "user", "content": "Speak your greeting to the user"}], "sidecar-lat")
        )

    f = _latency_line(caplog)
    # The greeting is always suppressed now (board first-session-coaching #3/#8) —
    # "greeting_suppressed_no_hint" is this same fast path with no client_owns_opener hint.
    assert f["path"] == "greeting_suppressed_no_hint"
    assert f["controller_ms"] == "None", f  # the fast path never calls it — that is the point
    # This path exists to skip a ~1.5s pipeline, so it is the one place a stray delay is most
    # absurd — it used to pay 165ms back out of the very saving it was built for.
    assert f["total_ms"] < 50, f
