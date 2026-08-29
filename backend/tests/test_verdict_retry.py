"""F3 — a 200 carrying malformed JSON was never retried.

THE FAILURE ON THREE INDEPENDENT SURFACES. `verdict_block from gpt-4o missing keys: [nine keys]`
appears in Phase C runs 5 and 11, in six A4 cells, and in the 27-photo audit's
product_screenshot family. `async_call_with_retry` retries RateLimitError, InternalServerError,
APITimeoutError and APIConnectionError — transport classes. A successful HTTP response whose body
is empty or missing its keys was never re-asked.

IT IS NONDETERMINISTIC, which is what makes a retry the right shape rather than a workaround:
Phase C runs 5 and 13 are the same photo and the same pack, one failing and one succeeding.

THE max_tokens HYPOTHESIS IS DEAD. Measured over the twelve Phase C photo turns: verdict
`tokens_out` median 258, p90 270, max 275 against a `max_tokens` of 2000; perception max 551.
Successful calls use a seventh of the budget, so an empty response is not truncation. Board #16
flagged it as worth testing; this is the test, and it is a kill.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.reasoner import phases  # noqa: E402
from services.reasoner.phases import ReasonerError, call_verdict_llm  # noqa: E402

_GOOD = '{"verdict": {"judgment": "Works."}, "mechanics": {"proportion": "fine"}}'
_MISSING_KEYS = '{"direction_read": "clean", "aesthetic": "quiet"}'


def _responses(*bodies):
    """Each call returns the next body. The tuple shape is `_verdict_via_openai`'s."""
    it = iter(bodies)

    async def _fake(system, user, image_bytes, model):
        return (next(it), 100, 10, 10, 0)

    return _fake


@pytest.mark.asyncio
async def test_a_transient_missing_key_response_is_retried_once(monkeypatch):
    monkeypatch.setattr(phases, "_verdict_via_openai", _responses(_MISSING_KEYS, _GOOD))
    block, run = await call_verdict_llm("sys", "user", b"", model="gpt-4o")
    assert block["verdict"]["judgment"] == "Works."


@pytest.mark.asyncio
async def test_an_empty_response_is_retried_once(monkeypatch):
    monkeypatch.setattr(phases, "_verdict_via_openai", _responses("", _GOOD))
    block, _ = await call_verdict_llm("sys", "user", b"", model="gpt-4o")
    assert "verdict" in block


@pytest.mark.asyncio
async def test_it_retries_exactly_once_not_in_a_loop(monkeypatch):
    """A persistent failure is a real signal. Burying it under three retries would cost latency
    on every genuine break to hide a defect worth seeing."""
    calls = {"n": 0}

    async def _always_bad(system, user, image_bytes, model):
        calls["n"] += 1
        return (_MISSING_KEYS, 100, 10, 10, 0)

    monkeypatch.setattr(phases, "_verdict_via_openai", _always_bad)
    with pytest.raises(ReasonerError):
        await call_verdict_llm("sys", "user", b"", model="gpt-4o")
    assert calls["n"] == 2, f"expected one retry, made {calls['n']} calls"


@pytest.mark.asyncio
async def test_a_clean_call_is_not_retried(monkeypatch):
    """The cost control. A retry that fired on success would double every verdict call."""
    calls = {"n": 0}

    async def _good(system, user, image_bytes, model):
        calls["n"] += 1
        return (_GOOD, 100, 10, 10, 0)

    monkeypatch.setattr(phases, "_verdict_via_openai", _good)
    await call_verdict_llm("sys", "user", b"", model="gpt-4o")
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_the_final_error_keeps_its_full_signature(monkeypatch):
    """Errors are reported verbatim and never counted — the audit and the crossed replay were
    only ever shown to share one failure because both carried the string."""
    monkeypatch.setattr(phases, "_verdict_via_openai", _responses(_MISSING_KEYS, _MISSING_KEYS))
    with pytest.raises(ReasonerError) as exc:
        await call_verdict_llm("sys", "user", b"", model="gpt-4o")
    assert "missing keys" in str(exc.value)
    assert "direction_read" in str(exc.value)


@pytest.mark.asyncio
async def test_the_first_failure_is_logged_even_when_the_retry_saves_it(monkeypatch, caplog):
    """A retry that silently rescues a call turns a measurable defect rate into an invisible
    one, and the pre-fix rate is exactly what F3 has to report against."""
    monkeypatch.setattr(phases, "_verdict_via_openai", _responses("", _GOOD))
    with caplog.at_level("WARNING"):
        await call_verdict_llm("sys", "user", b"", model="gpt-4o")
    assert any("REASONER_RETRY" in r.getMessage() for r in caplog.records), "the rescued failure left no trace"
