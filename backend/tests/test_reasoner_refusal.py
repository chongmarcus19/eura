"""A refusal is not a schema failure, and the API told us so in a field we were discarding.

Round-close telemetry, 2026-08-30: 8 real reasoner failures over 105 photo calls. Seven of the
eight were photos with no garment in them — a dog, a landscape, a black frame — and every one
arrived as `content = ""`, `finish_reason = "stop"`, `completion_tokens = 10`, and
`message.refusal = "I'm sorry, I can't help with that."`.

`resp.choices[0].message.content or ""` never read `.refusal`, so each one was reported as
non-JSON and blamed on max_tokens by a hint that contradicted a kill recorded one screen down in
the same file (median 258 tokens out of 2000). The failure was named wrong for the life of the
instrument, on the one metric whose whole job is naming failures.

Probed three trials per frame before any of this was written: the dog refused 3/3, the landscape
refused 1/2 — same photo, one call apart. So the retry is warranted and `always retry` alone would
not have been the finding either.

Pure. No network, no DB.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from services.reasoner import phases
from services.reasoner.phases import ReasonerError, ReasonerRefusal, _refusal_of


def _resp(content=None, refusal=None, prompt=10, completion=10):
    """The shape OpenAI returns. `refusal` is the field this whole file exists about."""
    msg = SimpleNamespace(content=content, refusal=refusal)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=msg, finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion),
    )


# ---------------------------------------------------------------------------------------------
# The field we were throwing away
# ---------------------------------------------------------------------------------------------
def test_refusal_is_read_off_the_response():
    assert _refusal_of(_resp(refusal="I'm sorry, I can't help with that.")) == ("I'm sorry, I can't help with that.")


def test_a_normal_response_is_not_a_refusal():
    assert _refusal_of(_resp(content='{"garments": []}')) is None


@pytest.mark.parametrize(
    "resp",
    [
        _resp(refusal=""),  # present but blank carries no information
        _resp(refusal="   "),
        SimpleNamespace(choices=[]),  # a shape we do not model is not a refusal
        SimpleNamespace(),
        None,
    ],
)
def test_absent_or_blank_never_reads_as_a_refusal(resp):
    """The guard has to fail CLOSED in the safe direction: an SDK without `.refusal`, or a fake in
    another test, must not start raising ReasonerRefusal on every healthy call."""
    assert _refusal_of(resp) is None


def test_refusal_is_a_reasoner_error_so_no_caller_changes_posture():
    """Subclass, not sibling. Every `except ReasonerError` site upstream keeps catching it — only
    the name moves, and the name is the whole finding."""
    assert issubclass(ReasonerRefusal, ReasonerError)


# ---------------------------------------------------------------------------------------------
# observation+room: the stage that actually fails, and had no retry
# ---------------------------------------------------------------------------------------------
_GOOD = json.dumps(
    {
        "observation": {"garments": [{"slot": "top", "name": "navy crewneck"}]},
        "room": {"occasion_fit": "on"},
    }
)


def _subject(occasion="dinner"):
    from services.reasoner.schema import SubjectBlock

    return SubjectBlock(subject_type="worn_outfit", provenance="camera", occasion=occasion)


def _calls(*outcomes):
    """Each call yields the next outcome: a str returns as text, an Exception is raised."""
    seq = list(outcomes)

    async def fake(system, user, image_bytes, model):
        out = seq.pop(0)
        if isinstance(out, Exception):
            raise out
        return (out, 12, 10, 20, 0)

    fake.remaining = seq
    return fake


@pytest.mark.asyncio
async def test_observation_room_retries_once_past_a_transient_refusal(monkeypatch):
    """The landscape case, which is F3's own stated rationale arriving at the stage F3 did not
    cover: same photo, one call apart, one fail one pass."""
    monkeypatch.setattr(
        phases, "_verdict_via_openai", _calls(ReasonerRefusal("gpt-4o declined the frame: 'no'"), _GOOD)
    )
    obs, room, _floor, _run = await phases.run_observation_room(b"x", _subject())
    assert obs["garments"][0]["name"] == "navy crewneck"
    assert room is not None


@pytest.mark.asyncio
async def test_a_deterministic_refusal_surfaces_with_the_honest_message(monkeypatch):
    """The dog case. Two refusals means the frame is genuinely declined — and the message must say
    DECLINED, never non-JSON and never max_tokens."""
    monkeypatch.setattr(
        phases,
        "_verdict_via_openai",
        _calls(
            ReasonerRefusal("gpt-4o declined the frame: 'sorry'"), ReasonerRefusal("gpt-4o declined the frame: 'sorry'")
        ),
    )
    with pytest.raises(ReasonerError) as exc:
        await phases.run_observation_room(b"x", _subject())
    msg = str(exc.value)
    assert "declined the frame" in msg
    assert "max_tokens" not in msg and "non-JSON" not in msg


@pytest.mark.asyncio
async def test_the_retry_is_bounded_at_two_and_does_not_loop(monkeypatch):
    fake = _calls(*[ReasonerRefusal("declined the frame: x")] * 5)
    monkeypatch.setattr(phases, "_verdict_via_openai", fake)
    with pytest.raises(ReasonerError):
        await phases.run_observation_room(b"x", _subject())
    assert len(fake.remaining) == 3, "exactly two attempts, matching F3"


@pytest.mark.asyncio
async def test_malformed_json_still_retries_and_still_reports_itself(monkeypatch):
    """The retry is for CONTENT failures generally, not only refusals — but a genuine schema break
    must keep reporting as one, or the split this round added is decorative."""
    monkeypatch.setattr(phases, "_verdict_via_openai", _calls("not json at all", "also not json"))
    with pytest.raises(ReasonerError) as exc:
        await phases.run_observation_room(b"x", _subject())
    assert "non-JSON" in str(exc.value)
    assert "declined the frame" not in str(exc.value)


@pytest.mark.asyncio
async def test_the_dead_max_tokens_hypothesis_is_not_resurrected(monkeypatch):
    """It was killed by measurement in `call_verdict_llm` (median 258 of 2000) and it was still
    being asserted here as the explanation for every empty response. A refusal spends TEN tokens.
    Pinned as a test because stale prose sitting on the thing it misexplains is how the last three
    of these lasted a round each."""
    import inspect

    src = inspect.getsource(phases.run_observation_room)
    assert "may have spent max_tokens" not in src


# ---------------------------------------------------------------------------------------------
# call_verdict_llm — F3's loop must SURVIVE the new exception, not be bypassed by it
# ---------------------------------------------------------------------------------------------
_VERDICT_OK = json.dumps({"verdict": {"disposition": "yes"}, "mechanics": {}})


@pytest.mark.asyncio
async def test_a_refusal_does_not_bypass_f3s_retry(monkeypatch):
    """Raising from the transport helper is only safe because the caller catches it. If it escaped
    the loop, F3's one bounded retry would be silently retired for refusals — the failure family
    where a guard that cannot decline retires the rule beside it."""
    monkeypatch.setattr(phases, "_verdict_via_openai", _calls(ReasonerRefusal("declined the frame: 'no'"), _VERDICT_OK))
    monkeypatch.setattr(phases, "provider_for_model", lambda m: "openai")
    block, _run = await phases.call_verdict_llm("sys", "usr", b"x", model="gpt-4o")
    assert block["verdict"]["disposition"] == "yes"


@pytest.mark.asyncio
async def test_two_refusals_on_the_verdict_path_report_as_a_refusal(monkeypatch):
    monkeypatch.setattr(
        phases,
        "_verdict_via_openai",
        _calls(ReasonerRefusal("declined the frame: 'no'"), ReasonerRefusal("declined the frame: 'no'")),
    )
    monkeypatch.setattr(phases, "provider_for_model", lambda m: "openai")
    with pytest.raises(ReasonerError) as exc:
        await phases.call_verdict_llm("sys", "usr", b"x", model="gpt-4o")
    assert "declined the frame" in str(exc.value)


# ---------------------------------------------------------------------------------------------
# The Anthropic twin — added for symmetry and, until now, never exercised
# ---------------------------------------------------------------------------------------------
class TestTheAnthropicRefusalPath:
    """The OpenAI side was found by measurement; the Anthropic side was written to match it and
    had no test.

    That asymmetry is the bug's own shape repeating. If `stop_reason` is read wrong — wrong
    attribute, wrong casing, wrong value — a refusal on the Anthropic route reports as
    `returned non-JSON` and gets blamed on max_tokens, which is precisely the defect this file
    exists to close, surviving on the provider nobody checked.

    Thread B's model is overridable per call (#545/#549), so this route is one config change from
    being the live one.
    """

    def _resp(self, stop_reason, text='{"observation": {"garments": []}}'):
        from types import SimpleNamespace

        return SimpleNamespace(
            stop_reason=stop_reason,
            content=[SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=10, output_tokens=20),
        )

    def _run(self, resp, monkeypatch):
        """Drive `_verdict_via_anthropic` against a fake client, returning ("ok", text) or
        ("refused", message)."""
        import asyncio

        from services.reasoner import phases
        from services.reasoner.phases import ReasonerRefusal

        class _Client:
            def __init__(self, **kw):
                self.messages = SimpleNamespaceMessages(resp)

            async def close(self):
                return None

        class SimpleNamespaceMessages:
            def __init__(self, r):
                self._r = r

            async def create(self, **kw):
                return self._r

        import anthropic

        monkeypatch.setattr(anthropic, "AsyncAnthropic", _Client, raising=False)
        try:
            out = asyncio.run(phases._verdict_via_anthropic("sys", "usr", b"", "claude-sonnet-4-6"))
            return "ok", out[0]
        except ReasonerRefusal as exc:
            return "refused", str(exc)

    def test_a_refusal_stop_reason_raises_reasoner_refusal(self, monkeypatch):
        kind, msg = self._run(self._resp("refusal", text=""), monkeypatch)
        assert kind == "refused"
        assert "declined the frame" in msg
        assert "non-JSON" not in msg and "max_tokens" not in msg

    def test_it_is_case_insensitive(self, monkeypatch):
        """Providers have changed the casing of enum-ish strings before. The guard lowercases; if
        that is dropped, the refusal goes back to arriving as empty text."""
        kind, _ = self._run(self._resp("REFUSAL", text=""), monkeypatch)
        assert kind == "refused"

    def test_an_ordinary_stop_reason_is_untouched(self, monkeypatch):
        kind, text = self._run(self._resp("end_turn"), monkeypatch)
        assert kind == "ok" and "garments" in text

    def test_an_unknown_or_missing_stop_reason_is_not_a_refusal(self, monkeypatch):
        """Fails in the SAFE direction. An SDK that predates the value, or a shim that omits it,
        must not start raising on every healthy call — that would take the whole Anthropic route
        down rather than reporting one frame honestly."""
        for sr in ("max_tokens", None, ""):
            kind, _ = self._run(self._resp(sr), monkeypatch)
            assert kind == "ok", f"stop_reason={sr!r} was treated as a refusal"
