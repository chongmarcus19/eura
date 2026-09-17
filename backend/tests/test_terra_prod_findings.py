"""Three things the first hour of terra in production surfaced.

None was a model defect. All three were ours, and all three were invisible in the way that
matters: the turns looked fine, the logs looked fine, and the cost of each was paid silently.

  1. `call_openai_adaptive` re-discovered the same parameter rejection on EVERY call — 1.37s of
     a 3.0s coaching turn, on the voice path.
  2. `warm_coaching_cache` asked for `max_tokens=1`, which an OpenAI reasoning model refuses
     outright, so the coaching pre-warm stopped happening and said `outcome=error` about it.
  3. The OpenAI branch's [PIPELINE] line never printed `cache_read`, so the number the whole
     prompt-tail round turns on was absent from the first place anyone looks.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.llm import model_router as mr  # noqa: E402
from services.llm.persona_client import _openai_cache_suffix  # noqa: E402


@pytest.fixture(autouse=True)
def _clear_memo():
    """The memo is process-local; a leaked entry would make a later test pass for free."""
    mr._MODEL_QUIRKS.clear()
    yield
    mr._MODEL_QUIRKS.clear()


def _rejecting(param: str, message: str):
    """A create() that refuses `param` the way the real API does, and records every attempt."""
    calls: list[dict] = []

    async def create(**kw):
        calls.append(dict(kw))
        if param in kw:
            raise RuntimeError(message)
        return "ok"

    return create, calls


# ---------------------------------------------------------------------------
# 1. The adaptive caller remembers
# ---------------------------------------------------------------------------

_MAXTOK = "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead."


def test_the_rejection_is_discovered_once_not_every_call():
    """Measured in production the day terra went live:

        17:37:44.677  POST -> 400   (max_tokens rejected)
        17:37:46.119  [MODEL_ADAPT] retrying with max_completion_tokens
        17:37:47.682  POST -> 200

    1.37s of a 3.0s turn, on every turn, spent on a request that was always going to fail.
    """
    create, calls = _rejecting("max_tokens", _MAXTOK)

    async def go():
        for _ in range(3):
            await mr.call_openai_adaptive(create, model="gpt-5.6-terra", max_tokens=150, messages=[])

    asyncio.run(go())
    # 2 attempts to learn, then 1 apiece — not 6.
    assert len(calls) == 4, f"expected 2 + 1 + 1 attempts, got {len(calls)}"
    assert all("max_completion_tokens" in c for c in calls[1:])


def test_a_different_model_still_discovers_for_itself():
    """The memo must not become a hardcoded list by the back door. The whole argument for this
    function is that it reads the API's own error, so a family shipping tomorrow works without a
    code change — a memo keyed on the model preserves that."""
    create, calls = _rejecting("max_tokens", _MAXTOK)

    async def go():
        await mr.call_openai_adaptive(create, model="gpt-5.6-terra", max_tokens=150, messages=[])
        calls.clear()
        await mr.call_openai_adaptive(create, model="some-model-shipped-tomorrow", max_tokens=150, messages=[])

    asyncio.run(go())
    assert len(calls) == 2, "an unseen model must learn by being told, not inherit another's quirks"


def test_a_dropped_parameter_is_remembered_as_a_drop_not_a_rename():
    """`temperature` and `reasoning_effort` are removed outright; only max_tokens is renamed.
    Getting that backwards would silently send `max_completion_temperature`-shaped nonsense."""
    create, calls = _rejecting("temperature", "temperature does not support 0.7 with this model")

    async def go():
        for _ in range(2):
            await mr.call_openai_adaptive(create, model="o3-mini", temperature=0.7, messages=[])

    asyncio.run(go())
    q = mr._MODEL_QUIRKS["o3-mini"]
    assert "temperature" in q["drop"] and not q["rename"]
    assert len(calls) == 3


def test_a_stale_memo_is_discarded_rather_than_being_permanently_fatal():
    """A memo written once and never re-checked turns ONE wrong entry into a dead model.

    CI found this from the other end: `test_verdict_model_override` went red because an earlier
    test in the same file had taught `gpt-5.6-terra` the rename, so the next test's first attempt
    arrived pre-adapted, the adapter had nothing left to change, and it re-raised. Leaked test
    state — but it is the same mechanism a model that changes what it accepts would hit in
    production, where the re-raise would repeat on every call until a redeploy.

    So: pre-answering a complaint the model makes anyway means the memo is wrong. Drop it and
    rediscover from the caller's own kwargs. Set up here with a memo that is simply untrue — the
    model wants `max_tokens` and we have remembered the opposite.
    """
    calls: list[dict] = []

    async def create(**kw):
        calls.append(dict(kw))
        if "max_completion_tokens" in kw:
            raise RuntimeError(_MAXTOK)
        return "ok"

    mr._MODEL_QUIRKS["gpt-4o"] = {"drop": set(), "rename": {"max_tokens": "max_completion_tokens"}}
    asyncio.run(mr.call_openai_adaptive(create, model="gpt-4o", max_tokens=150, messages=[]))

    assert "max_completion_tokens" in calls[0], "the (wrong) memo should still be replayed first"
    assert "max_tokens" in calls[-1], "after discarding it, the caller's own kwargs must come back"
    assert "gpt-4o" not in mr._MODEL_QUIRKS, "the entry that did not hold must not survive"


def test_an_unadaptable_rejection_still_raises():
    """The bound matters more than the memo: a rejection this function cannot name must surface
    the API's own message rather than being retried into a timeout."""

    async def create(**kw):
        raise RuntimeError("your account is over its quota")

    with pytest.raises(RuntimeError, match="quota"):
        asyncio.run(mr.call_openai_adaptive(create, model="gpt-5.6-terra", messages=[]))


# ---------------------------------------------------------------------------
# 2. The warmkeeper asks for a budget a reasoning model will accept
# ---------------------------------------------------------------------------


def test_the_warmkeeper_does_not_ask_for_a_single_token():
    """`max_tokens=1` is free on Anthropic — the point is to prime the connection, not read the
    reply — and an OpenAI reasoning model refuses it:

        400 — "Could not finish the message because max_tokens or model output limit was
               reached. Please try again with higher max_tokens."
        [VOICE_WARM] stage=coaching outcome=error error=BadRequestError

    Measured in production on the day persona_response moved to terra: the warm failed on every
    cycle and the arm catches it, so the pre-warm simply stopped happening while still appearing
    to run. Read from the source because reaching this line needs a live client and a real key.
    """
    import ast

    src = (Path(__file__).parent.parent / "services/voice/warmkeeper.py").read_text()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "warm_coaching_cache")
    from services.llm.persona_client import WARMUP_MAX_TOKENS

    literals = [
        kw.value.value
        for call in ast.walk(fn)
        if isinstance(call, ast.Call)
        for kw in call.keywords
        if kw.arg == "max_tokens" and isinstance(kw.value, ast.Constant)
    ]
    names = [
        kw.value.id
        for call in ast.walk(fn)
        if isinstance(call, ast.Call)
        for kw in call.keywords
        if kw.arg == "max_tokens" and isinstance(kw.value, ast.Name)
    ]
    assert literals or names, "warm_coaching_cache no longer passes max_tokens — does this test still apply?"
    assert not literals, f"warm hardcodes {literals}; the budget has one owner, persona_client.WARMUP_MAX_TOKENS"
    assert names == ["WARMUP_MAX_TOKENS"]
    assert WARMUP_MAX_TOKENS > 1, "a reasoning model 400s on a one-token ceiling"


def test_the_warm_budget_stays_under_the_expected_truncation_ceiling():
    """Below `_EXPECTED_TRUNCATION_MAX_TOKENS` a truncated warm reply logs at DEBUG. Above it,
    every warm cycle would emit a WARNING telling us to raise a ceiling we set on purpose —
    steady noise in the warning stream is how a real truncation stops being noticed."""
    from services.llm.persona_client import _EXPECTED_TRUNCATION_MAX_TOKENS

    from services.llm.persona_client import WARMUP_MAX_TOKENS

    assert WARMUP_MAX_TOKENS <= _EXPECTED_TRUNCATION_MAX_TOKENS, (
        "the warm budget now exceeds the expected-truncation ceiling, so every warm cycle will "
        "emit a WARNING telling us to raise a ceiling we set deliberately"
    )


# ---------------------------------------------------------------------------
# 3. cache_read reaches the log line, which is where it is actually read
# ---------------------------------------------------------------------------


class _Details:
    def __init__(self, cached):
        self.cached_tokens = cached


class _Usage:
    def __init__(self, cached=None):
        self.prompt_tokens = 28887
        self.completion_tokens = 54
        self.prompt_tokens_details = _Details(cached) if cached is not None else None


class _Resp:
    def __init__(self, cached=None):
        self.usage = _Usage(cached)


def test_the_pipeline_line_carries_the_number_the_whole_round_turns_on():
    """#764 put token telemetry on LAST_CALL_CAPTURE and the turn record but NOT here, so the
    Anthropic branch printed `cache_read=` and the OpenAI branch printed nothing — and Railway's
    log is the first place anyone looks. 0% on the old prompt shape vs 69.1% on the new is the
    entire cost case; it has to be visible."""
    s = _openai_cache_suffix(_Resp(cached=20024))
    assert "cache_read=20024" in s
    assert "input_tok=28887" in s
    assert "output_tok=54" in s


def test_cache_read_is_absent_not_zero_when_the_provider_reports_nothing():
    """Same rule the turn record follows: a 0 reads as "the cache missed" when the truth is
    "nobody measured". A real 0 from OpenAI IS printed — the details object existing is the
    signal, not its value."""
    assert "cache_read" not in _openai_cache_suffix(_Resp(cached=None))
    assert "cache_read=0" in _openai_cache_suffix(_Resp(cached=0))


def test_no_usage_at_all_adds_nothing():
    """A provider that reports no usage must not produce a malformed log line."""
    assert _openai_cache_suffix(object()) == ""


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
