"""The four things that must be true before `persona_response` can route off Anthropic.

Each one is a defect that produces PERFECTLY FLUENT OUTPUT when it fires, which is why they
need tests rather than a careful reading:

1. `reasoning_effort` uncapped -> the model spends a 150-token budget thinking and returns "".
2. `_reroll_if_leaked` inside `if provider == "anthropic"` -> every truth arm silently off.
3. `create_outfit`'s except arm -> a hardcoded outfit shipped as advice.
4. No token telemetry on the OpenAI branch -> cost decisions rest on interpolation.

Two of these (3 and 4) are live on the Sonnet path today and are not terra-specific.
"""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.llm.model_router import call_openai_adaptive  # noqa: E402
from services.llm.persona_client import PersonaClient  # noqa: E402


# ---------------------------------------------------------------------------
# Fakes. Deliberately minimal — these assert on the kwargs that go on the wire.
# ---------------------------------------------------------------------------


class _Msg:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content, finish_reason="stop"):
        self.message = _Msg(content)
        self.finish_reason = finish_reason


class _Details:
    def __init__(self, cached):
        self.cached_tokens = cached


class _Usage:
    def __init__(self, cached=None):
        self.prompt_tokens = 28000
        self.completion_tokens = 40
        self.prompt_tokens_details = _Details(cached) if cached is not None else None


class _Resp:
    def __init__(self, content, finish_reason="stop", cached=None):
        self.choices = [_Choice(content, finish_reason)]
        self.usage = _Usage(cached)


def _openai_client(captured, resp):
    class _Completions:
        @staticmethod
        async def create(**kwargs):
            captured.append(kwargs)
            return resp

    return type("C", (), {"chat": type("Ch", (), {"completions": _Completions()})()})()


def _client(task="persona_response", provider="openai", captured=None, resp=None):
    c = PersonaClient.__new__(PersonaClient)
    c.task = task
    c.provider = provider
    c.model = "gpt-5.6-terra"
    c.last_call_ms = 0.0
    c._client = _openai_client(captured if captured is not None else [], resp or _Resp("Navy blazer."))
    return c


# ---------------------------------------------------------------------------
# 1. reasoning_effort, scoped to persona_response
# ---------------------------------------------------------------------------


def test_persona_response_caps_reasoning_on_the_openai_path():
    """Without this, 5/24 real captured prompts returned an EMPTY STRING at max_tokens=150.

    150 is a visible-output budget on Anthropic and a reasoning-plus-output budget here, so the
    whole allowance goes to thinking. Raising the ceiling is not a substitute: the clamp is
    min(caller, ceiling) and create_outfit passes 250.
    """
    cap = []
    asyncio.run(_client(captured=cap).analyze_with_text_async(prompt="hi", system_message="sys"))
    assert cap[0].get("reasoning_effort") == "none"


def test_coaching_read_does_NOT_cap_reasoning():
    """SCOPE IS THE POINT. `coaching_read` is shared with two reasoner stages and FIT_MODEL is
    already terra, so a route-level setting lands in the verdict pipeline — which contaminated a
    whole camera wave before it was caught."""
    cap = []
    asyncio.run(_client(task="coaching_read", captured=cap).analyze_with_text_async(prompt="hi", system_message="s"))
    assert "reasoning_effort" not in cap[0]


def test_a_model_that_rejects_reasoning_effort_still_works():
    """The adaptive caller drops it, the same way it drops temperature for a reasoning model.
    Otherwise routing persona_response at gpt-4o would now be a hard failure."""
    seen = []

    async def _create(**kwargs):
        seen.append(dict(kwargs))
        if "reasoning_effort" in kwargs:
            raise RuntimeError("Unsupported parameter: 'reasoning_effort' is not supported")
        return _Resp("ok")

    asyncio.run(call_openai_adaptive(_create, model="gpt-4o", reasoning_effort="none", messages=[]))
    assert len(seen) == 2 and "reasoning_effort" not in seen[1]


# ---------------------------------------------------------------------------
# 2. the leak gate is no longer Anthropic-only
# ---------------------------------------------------------------------------


def test_the_leak_gate_runs_on_the_openai_branch(monkeypatch):
    """It was called once, inside `if self.provider == "anthropic"`. Switching provider turned
    off A1 leaked-reasoning, A2, false-sensory, false-affirmation, false-ownership, G2 invention,
    O2 contradiction, C1 basket, C2 buy-verdict, O1 floor, sentence-budget and second-probe —
    with no error and nothing in the logs.

    The cost was measured exactly once and it is the right defect: asked "what fabric is that
    jacket" about a jacket NOT in frame, Sonnet declined and terra answered "Looks like a
    wool-blend overcoat." `false_affirmation` is the arm that catches that, and it was off.
    """
    called = {}

    async def _fake_gate(self, content, kwargs):
        called["content"] = content
        return "REGENERATED"

    monkeypatch.setattr(PersonaClient, "_reroll_if_leaked", _fake_gate)
    out = asyncio.run(_client().analyze_with_text_async(prompt="hi", system_message="sys"))
    assert called["content"] == "Navy blazer."
    assert out["response"] == "REGENERATED"


def test_regenerate_dispatches_on_provider():
    """The gate re-issues the call itself. It used to hardcode `messages.create` and parse
    Anthropic typed blocks, which is the reason the whole thing had to live in that branch."""
    cap = []
    c = _client(captured=cap, resp=_Resp("second attempt"))
    assert asyncio.run(c._regenerate({"model": "gpt-5.6-terra", "messages": []})) == "second attempt"
    assert cap and cap[0]["model"] == "gpt-5.6-terra"


def test_regenerate_defaults_to_anthropic_for_a_client_without_a_provider():
    """The gate's own tests build a client with a stubbed `messages.create` and no provider.
    Defaulting keeps them meaningful instead of forcing every double to declare one."""

    class _Block:
        text = "anthropic text"

    class _Messages:
        @staticmethod
        async def create(**kwargs):
            return type("R", (), {"content": [_Block()]})()

    c = PersonaClient.__new__(PersonaClient)
    c.task = "persona_response"
    c._client = type("C", (), {"messages": _Messages()})()
    assert asyncio.run(c._regenerate({})) == "anthropic text"


# ---------------------------------------------------------------------------
# 3. the create_outfit fallback no longer fabricates an outfit
# ---------------------------------------------------------------------------

_GARMENTS = ("overshirt", "crewneck", "trousers", "sneakers", "blazer", "oxford", "chinos", "denim")


def _fallback_value() -> str:
    """The string the except arm actually assigns, read from the AST.

    The arm needs a live controller plus a forced exception to reach, so this reads the literal
    instead — but via the parse tree, so comments and docstrings explaining the OLD behaviour
    cannot satisfy or break the assertion.
    """
    import ast  # noqa: PLC0415

    src = (Path(__file__).parent.parent / "controller/handlers/outfit_creation_handlers.py").read_text()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "fallback" for t in node.targets):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                return node.value.value
    raise AssertionError("no `fallback = <str>` assignment found in outfit_creation_handlers")


#: Garment nouns surviving in the assigned fallback — empty is the requirement.
_FALLBACK_LITERALS = [g for g in _GARMENTS if g in _fallback_value().lower()]


def test_create_outfit_fallback_does_not_ship_a_hardcoded_outfit():
    """It answered ANY exception with navy overshirt / white crewneck / charcoal trousers / dark
    leather sneakers, presented as advice with nothing marking it as canned.

    Measured: ten times across ten unrelated packs and four personas, including DARK LEATHER
    SNEAKERS FOR A FUNERAL SERVICE, which tripped the rewriter's own T3_BELOW_FLOOR_PROPOSAL.
    It also made a token-budget bug read as model collapse for a whole analysis pass.

    Read via `ast`, not by scanning text: a first version grepped the file and matched the
    COMMENT explaining the old behaviour. `test_token_telemetry.py` already records that trap
    verbatim — "a test that reads prose cannot tell an implementation from an explanation of
    it" — and I walked straight into it one file over.
    """
    assert not _FALLBACK_LITERALS, (
        f"the create_outfit except arm still proposes garments as advice: {_FALLBACK_LITERALS}"
    )


def test_create_outfit_fallback_is_recognised_as_an_infra_fallback():
    """A degraded turn that scores as coaching is worse than a degraded turn.

    The harness recognises canned lines BY TEXT (`_INFRA_FALLBACKS` in coach_scorecard). The old
    fallback was plausible prose, so it was invisible to that instrument and got graded as real
    advice. This pins it to the string the formatter already owns for api_error, so the two
    cannot drift into two different "something broke" voices.
    """
    assert _fallback_value().startswith("I'm having a temporary hiccup")
    fmt = (Path(__file__).parent.parent / "controller/response_formatter.py").read_text()
    assert f'"api_error": "{_fallback_value()}"' in fmt


# ---------------------------------------------------------------------------
# 4. token + cache telemetry on the OpenAI branch
# ---------------------------------------------------------------------------


def test_openai_branch_records_tokens_for_the_harness():
    """The harness reads LAST_CALL_CAPTURE. Without these keys every OpenAI run recorded
    `usage: {model, provider}` and nothing else — which is why the terra arms of the prompt-tail
    round could not be costed from their own artifacts and $/turn had to be interpolated."""
    import services.llm.persona_client as pc

    asyncio.run(_client(resp=_Resp("ok", cached=20024)).analyze_with_text_async(prompt="hi", system_message="s"))
    cap = pc.LAST_CALL_CAPTURE
    assert cap["input_tok"] == 28000
    assert cap["output_tok"] == 40
    assert cap["cache_read"] == 20024


def test_cache_read_is_absent_when_the_provider_reports_nothing():
    """The absent-key rule, preserved. A zero reads as "the cache missed" when the truth is
    "nobody measured" — the wrong-default mistake #588 named. A real 0 from OpenAI IS reported,
    because the details object existing is the signal, not its value."""
    c = _client(resp=_Resp("ok", cached=None))
    out = asyncio.run(c.analyze_with_text_async(prompt="hi", system_message="s"))
    assert "cache_read" not in (out.get("_cache") or {})

    c2 = _client(resp=_Resp("ok", cached=0))
    out2 = asyncio.run(c2.analyze_with_text_async(prompt="hi", system_message="s"))
    assert (out2.get("_cache") or {}).get("cache_read") == 0


def test_openai_branch_trims_a_truncated_persona_response():
    """Fix 21b, carried across. The 150-token cap is binding, so an overshoot is cut mid-thought;
    this branch shipped the fragment. `length` is OpenAI's spelling of Anthropic's `max_tokens`."""
    c = _client(resp=_Resp("Navy blazer, white oxford. Then the boo", finish_reason="length"))
    out = asyncio.run(c.analyze_with_text_async(prompt="hi", system_message="s"))
    assert out["response"] == "Navy blazer, white oxford."


def test_the_trim_leaves_other_tasks_alone():
    """Other tasks have higher caps and may legitimately end without terminal punctuation."""
    c = _client(task="coaching_read", resp=_Resp("a fragment with no stop", finish_reason="length"))
    out = asyncio.run(c.analyze_with_text_async(prompt="hi", system_message="s"))
    assert out["response"] == "a fragment with no stop"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
