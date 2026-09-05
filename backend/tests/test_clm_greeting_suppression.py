"""The beats own the speaker until their overlay unmounts.

Beat 5 pre-connects Hume, so Hume fires its greeting instruction while the phone
is still mid-onboarding and about to play `session_opener.mp3` — a real opener,
in Eura's voice, with words of its own. Two openers, different words, same job.

`useHumeEVI` marks that one connect with `first_session=1` (off BEATS_PENDING) and
the CLM stays quiet for it. What these tests pin down is the shape of "quiet": a
stream that still terminates, that never reaches the controller, and that is scoped
to the greeting turn alone — the moment the user actually speaks, the pipeline runs
normally even though the same flag is still on the URL.

Offline: no controller, no DB, no network.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes import hume

GREETING_INSTRUCTION = "Speak your greeting to the user"


async def _drain(gen) -> str:
    return "".join([chunk async for chunk in gen])


def _spoken(raw: str) -> str:
    """The words that reach TTS, reassembled from the SSE frames."""
    out = []
    for line in raw.splitlines():
        if not line.startswith("data: ") or line == "data: [DONE]":
            continue
        delta = json.loads(line[len("data: ") :])["choices"][0].get("delta", {})
        out.append(delta.get("content", ""))
    return "".join(out)


@pytest.fixture(autouse=True)
def stub_identity(monkeypatch):
    # The two-value form is what `generate_live_response` calls — see test_clm_hardening.
    monkeypatch.setattr(
        hume, "_resolve_turn_user_id_with_source", lambda token, sid, voice_ticket=None: ("user-under-test", "token")
    )


@pytest.mark.asyncio
async def test_the_hinted_greeting_turn_says_nothing():
    raw = await _drain(
        hume.generate_live_response(
            [{"role": "user", "content": GREETING_INSTRUCTION}],
            "sess-onboarding",
            client_owns_opener=True,
        )
    )
    assert _spoken(raw) == "", "the phone is already speaking an opener — this turn must be silent"


@pytest.mark.asyncio
async def test_a_silent_turn_still_terminates():
    """An SSE stream that ends without [DONE] hangs Hume. Silence is a finished
    response, not an abandoned one — which is why it rides the same terminator
    (`make_chunk("")` -> `delta: {}`) every response on this path already uses."""
    raw = await _drain(
        hume.generate_live_response(
            [{"role": "user", "content": GREETING_INSTRUCTION}],
            "sess-onboarding",
            client_owns_opener=True,
        )
    )
    assert raw.rstrip().endswith("data: [DONE]")
    assert '"finish_reason": "stop"' in raw


@pytest.mark.asyncio
async def test_without_the_hint_the_greeting_is_also_silent():
    """Board first-session-coaching #3/#8: the manufactured "Hey! What are we
    working on today?" line is gone everywhere, not just mid-onboarding. A plain
    return to Live — no client_owns_opener hint at all — now gets the same
    silence as the onboarding case; the mic just opens ready."""
    raw = await _drain(hume.generate_live_response([{"role": "user", "content": GREETING_INSTRUCTION}], "sess-normal"))
    assert _spoken(raw) == ""


@pytest.mark.asyncio
async def test_first_session_opener_marker_voices_exact_copy_without_controller(monkeypatch):
    async def _no_controller(*a, **k):
        raise AssertionError("opener must bypass controller")

    monkeypatch.setattr(hume, "_acquire_live_controller", _no_controller)

    raw = await _drain(
        hume.generate_live_response(
            [{"role": "user", "content": hume._FIRST_SESSION_OPENER_MARKER}],
            "sess-first-opener",
        )
    )

    assert _spoken(raw) == hume._FIRST_SESSION_OPENER_TEXT


@pytest.mark.parametrize(
    "content",
    [
        f"{GREETING_INSTRUCTION}. Hello.",
        f"{GREETING_INSTRUCTION}. Jeans and a hoodie mostly.",
        f"{GREETING_INSTRUCTION}. Hello. {{slightly interested}}",
    ],
)
@pytest.mark.asyncio
async def test_greeting_prefix_does_not_swallow_real_user_speech(monkeypatch, content):
    """A prepended chat-start instruction must not erase later device speech."""
    monkeypatch.setattr(hume, "_controllers", {})
    built = []

    async def _explode_on_acquire(*a, **k):
        built.append(a)
        raise RuntimeError("controller reached")

    monkeypatch.setattr(hume, "_acquire_live_controller", _explode_on_acquire)

    with pytest.raises(RuntimeError, match="controller reached"):
        await _drain(hume.generate_live_response([{"role": "user", "content": content}], "sess-device"))

    assert built


@pytest.mark.asyncio
async def test_suppression_is_scoped_to_the_greeting_turn(monkeypatch):
    """The flag stays on the socket URL for the whole connection, so a first-turn-only
    reading of it would mute the user's first real exchange — the one the beats spent
    45 seconds setting up."""
    monkeypatch.setattr(hume, "_controllers", {})
    built = []
    assert hasattr(hume, "_acquire_live_controller")

    async def _explode_on_acquire(*a, **k):
        built.append(a)
        raise RuntimeError("stop here")

    monkeypatch.setattr(hume, "_acquire_live_controller", _explode_on_acquire)

    with pytest.raises(RuntimeError):
        await _drain(
            hume.generate_live_response(
                [{"role": "user", "content": "jeans and a hoodie mostly"}],
                "sess-onboarding",
                client_owns_opener=True,
            )
        )

    assert built, "a real utterance must run the full pipeline even while the hint is set"


@pytest.mark.asyncio
async def test_the_suppressed_turn_is_logged_as_its_own_path(caplog):
    """`path=greeting` is the session-start latency number. A suppressed turn logged
    under the same name would quietly drag that average toward zero and make the
    opener look faster than any user ever experienced it."""
    with caplog.at_level("INFO"):
        await _drain(
            hume.generate_live_response(
                [{"role": "user", "content": GREETING_INSTRUCTION}],
                "sess-onboarding",
                client_owns_opener=True,
            )
        )
    paths = [r.message for r in caplog.records if "greeting_suppressed" in r.message]
    assert paths, "the suppressed turn left no latency line to distinguish it from a spoken one"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1", True),
        ("true", True),
        ("TRUE", True),
        ("0", False),
        ("false", False),
        ("", False),
        (None, False),
    ],
)
def test_only_an_affirmative_param_suppresses(raw, expected):
    """`first_session=0` is the phone saying NO. Truthiness on a query-param string
    reads every non-empty value as yes, which would silence a greeting the user was
    supposed to hear — and the only symptom is a session that opens with nothing."""
    params = {} if raw is None else {"first_session": raw}
    assert hume._client_owns_opener(params) is expected


@pytest.mark.parametrize(
    "content, expected",
    [
        (f"{GREETING_INSTRUCTION}. Hello.", "Hello."),
        (f"{GREETING_INSTRUCTION}. Oh no hello Hello hello.", "Oh no hello Hello hello."),
        ("Speak your greeting. Jeans and a hoodie mostly.", "Jeans and a hoodie mostly."),
        # No sentence boundary after the pattern — a human sentence, left completely alone.
        ("Introduce yourself to my friends", "Introduce yourself to my friends"),
        ("jeans and a hoodie mostly", "jeans and a hoodie mostly"),
    ],
)
def test_the_instruction_is_peeled_off_real_speech(content, expected):
    """Suppressing the greeting turn means no assistant message enters Hume's history,
    so Hume keeps the user message OPEN and grows it — every later utterance arrives
    still wearing the instruction. Prod trace 2026-08-27 (session 453000ef) burned 32
    seconds and four turns answering Hume instead of the user. Only what the person
    said may reach the controller."""
    assert hume._strip_greeting_instruction(content) == expected


def test_the_bare_instruction_is_still_a_whole_match():
    """Peeling must not become a second suppression route: the bare instruction is
    caught by the whole-message check that runs first, and stays silent."""
    assert hume._is_hume_greeting_instruction(GREETING_INSTRUCTION)
    assert hume._is_hume_greeting_instruction(f"{GREETING_INSTRUCTION}.")


@pytest.mark.asyncio
async def test_only_the_user_half_reaches_the_controller(monkeypatch):
    """The end-to-end shape of the fix: glued turn in, de-glued text out."""
    monkeypatch.setattr(hume, "_controllers", {})
    seen = []

    class _Boom(RuntimeError):
        pass

    async def _explode(*a, **k):
        raise _Boom("controller reached")

    monkeypatch.setattr(hume, "_acquire_live_controller", _explode)
    monkeypatch.setattr(
        hume.turn_record,
        "note",
        lambda **kw: seen.append(kw.get("user_text")) if "user_text" in kw else None,
    )

    with pytest.raises(_Boom):
        await _drain(
            hume.generate_live_response(
                [{"role": "user", "content": f"{GREETING_INSTRUCTION}. Oh no."}],
                "sess-glued",
            )
        )

    assert seen == ["Oh no."], f"the instruction rode along into the pipeline: {seen}"
