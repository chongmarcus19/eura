"""THE READ is provider-agnostic (board #545/#547) so models can be A/B'd on the same photo.

WHY THIS WAS NOT A ONE-LINE PARAMETER: call_verdict_llm was hand-wired to the Anthropic SDK and
hand-built the image as an Anthropic content block. Passing an OpenAI model string sent it to
Anthropic's API and failed. THE READ is 60-65% of pipeline wall clock, so it is the layer the whole
latency question turns on — and it was the only one that could not be swapped.

The test that matters most is the LAST one: the default must be byte-identical to before. This is a
knob for probes, not a behaviour change, and if the default drifts the probe is measuring drift.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.reasoner import phases
from services.reasoner.config import VERDICT_MODEL


@pytest.mark.parametrize(
    "model,expected",
    [
        ("claude-sonnet-4-6", "anthropic"),
        ("claude-opus-4-6", "anthropic"),
        ("claude-haiku-4-5", "anthropic"),
        ("gpt-5.6-terra", "openai"),
        ("gpt-5.6-sol", "openai"),
        ("gpt-4o", "openai"),
        ("o3-mini", "openai"),
        ("GPT-5.6-Terra", "openai"),  # case-insensitive: a model name copied from a docs page
    ],
)
def test_the_provider_follows_from_the_model_name(model, expected):
    assert phases.provider_for_model(model) == expected


@pytest.mark.parametrize("model", ["llama-3-70b", "mistral-large", "", "gemini-2.5-flash"])
def test_an_unknown_model_RAISES_rather_than_guessing(model):
    """Defaulting to a provider would send the model somewhere it does not exist and surface as an
    auth or 404 error several frames from the actual mistake. Fail at the decision point instead."""
    with pytest.raises(phases.ReasonerError) as e:
        phases.provider_for_model(model)
    assert "cannot infer a provider" in str(e.value)


def _fake_anthropic_response(text):
    ns = type("NS", (), {})
    block = ns()
    block.type = "text"
    block.text = text
    usage = ns()
    usage.input_tokens = 11
    usage.output_tokens = 22
    resp = ns()
    resp.content = [block]
    resp.usage = usage
    return resp


def _fake_openai_response(text):
    ns = type("NS", (), {})
    msg = ns()
    msg.content = text
    choice = ns()
    choice.message = msg
    usage = ns()
    usage.prompt_tokens = 33
    usage.completion_tokens = 44
    resp = ns()
    resp.choices = [choice]
    resp.usage = usage
    return resp


_GOOD = '{"verdict": {"judgment": "clean"}, "mechanics": {}, "breaks": []}'


@pytest.fixture
def _capture(monkeypatch):
    """Intercept BOTH SDKs and record which one was used with what model."""
    seen = {}

    async def fake_anthropic(system, user, image_bytes, model):
        seen.update(provider="anthropic", model=model)
        return _GOOD, 1234, 11, 22

    async def fake_openai(system, user, image_bytes, model):
        seen.update(provider="openai", model=model)
        return _GOOD, 4321, 33, 44

    monkeypatch.setattr(phases, "_verdict_via_anthropic", fake_anthropic)
    monkeypatch.setattr(phases, "_verdict_via_openai", fake_openai)
    return seen


@pytest.mark.parametrize(
    "model,provider,latency",
    [
        ("claude-opus-4-6", "anthropic", 1234),
        ("gpt-5.6-terra", "openai", 4321),
        ("claude-haiku-4-5", "anthropic", 1234),
    ],
)
def test_the_model_picks_the_sdk_and_lands_in_the_phase_run(_capture, model, provider, latency):
    """The PhaseRun must record the model ACTUALLY used — the probe compares latency per model, so a
    run that reports the default while calling something else makes the whole comparison a lie."""
    import asyncio

    block, run = asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model=model))
    assert _capture["provider"] == provider
    assert _capture["model"] == model
    assert run.model == model
    assert run.latency_ms == latency
    assert block["verdict"]["judgment"] == "clean"


def test_an_explicit_provider_overrides_the_heuristic(_capture):
    """The escape hatch: a self-hosted or oddly-named OpenAI-compatible endpoint should not need a
    code change to the prefix table."""
    import asyncio

    asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model="llama-3-70b", provider="openai"))
    assert _capture["provider"] == "openai"


@pytest.mark.parametrize("provider_model", ["claude-opus-4-6", "gpt-5.6-terra"])
def test_the_json_contract_is_enforced_IDENTICALLY_on_both_providers(monkeypatch, provider_model):
    """The point of the split. A model that cannot hold the emit contract must fail the same way
    whoever serves it — otherwise an A/B comparison measures the harness, not the model."""
    import asyncio

    async def bad(system, user, image_bytes, model):
        return '{"nothing": "useful"}', 10, 1, 1

    monkeypatch.setattr(phases, "_verdict_via_anthropic", bad)
    monkeypatch.setattr(phases, "_verdict_via_openai", bad)
    with pytest.raises(phases.ReasonerError) as e:
        asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model=provider_model))
    assert "missing keys" in str(e.value)
    assert provider_model in str(e.value), "the error must name the model under test"


def test_an_empty_response_says_it_ran_out_of_tokens(monkeypatch):
    """The Kimi probe hit exactly this: a reasoning model spends max_tokens on internal thinking and
    returns an EMPTY string, which reads as a JSON error rather than truncation. Terra may do the
    same, and an hour lost to a phantom malformed brace is an hour lost."""
    import asyncio

    async def empty(system, user, image_bytes, model):
        return "", 10, 1, 1

    monkeypatch.setattr(phases, "_verdict_via_openai", empty)
    with pytest.raises(phases.ReasonerError) as e:
        asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model="gpt-5.6-terra"))
    assert "spent max_tokens" in str(e.value)


def test_THE_DEFAULT_IS_UNCHANGED(_capture):
    """THE invariant. No model argument means Sonnet on the Anthropic path, exactly as before this
    change. Everything else here is a probe knob; this is the line that keeps it from being a
    behaviour change."""
    import asyncio

    _, run = asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg"))
    assert _capture["provider"] == "anthropic"
    assert _capture["model"] == VERDICT_MODEL == "claude-sonnet-4-6"
    assert run.model == VERDICT_MODEL


# --- parameter adaptation: found by running a REAL Terra call, not by reading docs ---


class _Rejects:
    """An OpenAI client that rejects parameters ONE AT A TIME, like the real API does."""

    def __init__(self, complaints):
        self.complaints = list(complaints)
        self.attempts = []

    async def __call__(self, _client, **kwargs):
        self.attempts.append(sorted(kwargs))
        if self.complaints:
            raise RuntimeError(self.complaints.pop(0))
        return _fake_openai_response(_GOOD)


@pytest.fixture
def _openai_stub(monkeypatch):
    def install(complaints):
        rej = _Rejects(complaints)
        monkeypatch.setattr(phases, "async_call_with_retry", rej)
        monkeypatch.setattr(phases, "get_openai_client", lambda model: type("C", (), {"async_client": None})())
        return rej

    return install


def test_it_adapts_to_max_completion_tokens(_openai_stub):
    """gpt-5.6-terra's FIRST real call here died on this. Not theoretical."""
    import asyncio

    rej = _openai_stub(
        ["Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens'"]
    )
    asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model="gpt-5.6-terra"))
    assert "max_tokens" in rej.attempts[0] and "max_completion_tokens" not in rej.attempts[0]
    assert "max_completion_tokens" in rej.attempts[1] and "max_tokens" not in rej.attempts[1]


def test_it_adapts_to_SEVERAL_rejections_in_a_row(_openai_stub):
    """THE bug my first version had. Terra rejected max_tokens, and then rejected temperature on the
    very next attempt — a single retry adapted once and died on the second complaint. Model families
    refuse parameters ONE AT A TIME, so the loop has to keep answering."""
    import asyncio

    rej = _openai_stub(
        [
            "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens'",
            "Unsupported value: 'temperature' does not support 0.2 with this model. Only the default (1) is supported.",
        ]
    )
    asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model="gpt-5.6-terra"))
    assert len(rej.attempts) == 3
    assert "temperature" not in rej.attempts[2]
    assert "max_completion_tokens" in rej.attempts[2]


def test_an_unrelated_error_is_NOT_swallowed_by_the_adapter(_openai_stub):
    """The loop must only answer parameter complaints. A rate limit or an auth failure retried as if
    it were a parameter problem would burn attempts and then report the wrong cause."""
    import asyncio

    _openai_stub(["rate limit exceeded"])
    with pytest.raises(RuntimeError, match="rate limit"):
        asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model="gpt-5.6-terra"))


def test_a_repeated_complaint_surfaces_the_REAL_error_rather_than_spinning(_openai_stub):
    """A model that keeps making the SAME complaint has told us the adaptation did not help. The loop
    detects that the kwargs stopped changing and re-raises the API's OWN message — which is more
    useful than a wrapper saying "it kept rejecting things", and it cannot spin on the coaching
    path. (I expected my wrapper error here and the code was right: surface the source.)"""
    import asyncio

    rej = _openai_stub(["Unsupported parameter: 'max_tokens' ... Use 'max_completion_tokens'"] * 10)
    with pytest.raises(RuntimeError, match="max_completion_tokens"):
        asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model="gpt-5.6-terra"))
    assert len(rej.attempts) == 2, "one adaptation, one confirmation that it did not help, then stop"
