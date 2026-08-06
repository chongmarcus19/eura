"""THE COST GRAPH HAS TO BE TRUE — board #621, ruled at #623.

phase_runs is described in its own module docstring as "the cost graph for free (REDLINE 3)". Two
things were wrong with it, both found while measuring THE READ for the #610 output-trimming
investigation, and both measured rather than reasoned about:

  1. tokens_out IS NOT ALL EMITTED TEXT. gpt-5.6-terra spends a MEDIAN 21% of THE READ's completion
     on REASONING tokens — 46% on one of five photos — and nothing recorded that. So the standing
     claim "THE READ is generation-bound at ~1000 tokens" was true and only half legible, and the
     invisible half is exactly the half no emit-contract change can reach. That is what turned the
     trimming answer from "trim the contract" into "14.6s is this architecture's floor".

  2. THE TASTE RECORDED ZERO TOKENS ON EVERY RUN since the #553 terra flip. PersonaClient's
     OpenAI-compatible branch returned no usage at all, _call_fit reads its counts out of that, and
     a zero in a cost graph reads as FREE rather than as UNMEASURED. Verified live before the fix:
     PhaseRun(phase='fit', model='gpt-5.6-terra', tokens_in=0, tokens_out=0).

The rule underneath both is #588's, third instance: A WRONG DEFAULT IS WORSE THAN A MISSING VALUE
BECAUSE IT WILL BE BELIEVED. A zero is a measurement claim. These tests are what stop it from
quietly becoming one again.
"""

from __future__ import annotations

import asyncio
import json

import pytest

import services.reasoner.phases as phases_mod
from services.llm.model_router import reasoning_tokens_from
from services.reasoner.schema import PhaseRun


class _Details:
    def __init__(self, reasoning):
        self.reasoning_tokens = reasoning


class _Usage:
    def __init__(self, prompt=0, completion=0, reasoning=None):
        self.prompt_tokens = prompt
        self.completion_tokens = completion
        self.completion_tokens_details = _Details(reasoning) if reasoning is not None else None


# --------------------------------------------------------------------------------------------
# 1. The extractor, and the shapes providers actually send
# --------------------------------------------------------------------------------------------
def test_reasoning_tokens_are_read_when_present():
    assert reasoning_tokens_from(_Usage(prompt=100, completion=628, reasoning=134)) == 134


@pytest.mark.parametrize(
    "usage",
    [
        None,  # no usage object at all
        _Usage(prompt=10, completion=20),  # no details block (gpt-4o)
        _Usage(prompt=10, completion=20, reasoning=0),  # details present, model did not reason
    ],
)
def test_a_model_that_does_not_reason_reports_zero_not_a_crash(usage):
    """Three different providers send three different shapes, and one missing attribute in this
    path would take down a live coaching turn for a telemetry field."""
    assert reasoning_tokens_from(usage) == 0


# --------------------------------------------------------------------------------------------
# 2. It reaches the PhaseRun — the thing that is persisted and read back
# --------------------------------------------------------------------------------------------
def test_the_phase_run_carries_it_and_defaults_to_zero():
    """Defaulted so every existing construction, offline harness and persisted row still works —
    the field is additive, and 0 is honest on every non-reasoning path."""
    assert PhaseRun("fit", "m", "v", 1, 2, 3).reasoning_tokens == 0
    assert (
        PhaseRun("verdict", "gpt-5.6-terra", "verdict-4", 9000, 900, 628, reasoning_tokens=134).reasoning_tokens == 134
    )


def test_the_read_records_what_it_spent_thinking(monkeypatch):
    """THE READ is the layer the finding came from, so it is the one pinned end to end."""

    async def fake(system, user, image_bytes, model):
        return json.dumps({"verdict": {"judgment": "j"}, "mechanics": {}}), 9000, 900, 628, 134

    monkeypatch.setattr(phases_mod, "_verdict_via_anthropic", fake)
    monkeypatch.setattr(phases_mod, "_verdict_via_openai", fake)

    _block, run = asyncio.run(phases_mod.call_verdict_llm("s", "u", b"jpg", model="gpt-5.6-terra"))
    assert run.tokens_out == 628
    assert run.reasoning_tokens == 134
    # The two are SEPARATE numbers, not one derived from the other: tokens_out stays the provider's
    # completion count so nothing downstream that already reads it changes meaning.
    assert run.tokens_out > run.reasoning_tokens


# --------------------------------------------------------------------------------------------
# 3. THE TASTE stops recording zero — the second, quieter half
# --------------------------------------------------------------------------------------------
def test_the_taste_records_real_tokens_on_an_openai_compatible_model(monkeypatch):
    """The regression this closes: THE TASTE has run on terra since #553, reads its counts out of
    PersonaClient's telemetry dict, and that dict was EMPTY on the OpenAI-compatible path — so every
    fit PhaseRun since the flip recorded tokens_in=0, tokens_out=0. Measured live, not inferred."""

    class _FakeClient:
        def __init__(self, task, model=None, provider=None):
            self.task, self.model, self.last_call_ms = task, model or "gpt-5.6-terra", 5843

        async def analyze_with_text_async(self, prompt, system_message=None, **kw):
            return {
                "direction_alignment": {"aligned": "on_lane"},
                "fixes": [],
                "taste_why": "nothing here fights his lane",
                "register": "agree",
                # what the fixed persona_client now returns on this path
                "_cache": {"input": 1200, "output": 300, "reasoning": 90},
            }

        async def close(self):
            pass

    monkeypatch.setattr(phases_mod, "PersonaClient", _FakeClient)
    _fit, run = asyncio.run(phases_mod.run_fit({"breaks": []}, "old money", []))

    assert (run.tokens_in, run.tokens_out) == (1200, 300), "a zero here reads as FREE, not as unmeasured"
    assert run.reasoning_tokens == 90


def test_the_anthropic_telemetry_shape_still_works(monkeypatch):
    """The Anthropic branch reports cache_read/cache_write and no reasoning key. It must keep
    working unchanged, and report 0 rather than raising on the absent key."""

    class _FakeClient:
        def __init__(self, task, model=None, provider=None):
            self.task, self.model, self.last_call_ms = task, model or "claude-sonnet-4-6", 2500

        async def analyze_with_text_async(self, prompt, system_message=None, **kw):
            return {
                "direction_alignment": {"aligned": "adjacent"},
                "fixes": [],
                "taste_why": "x",
                "register": "agree",
                "_cache": {"cache_read": 15000, "cache_write": 0, "input": 900, "output": 250},
            }

        async def close(self):
            pass

    monkeypatch.setattr(phases_mod, "PersonaClient", _FakeClient)
    _fit, run = asyncio.run(phases_mod.run_fit({"breaks": []}, "old money", []))
    assert (run.tokens_in, run.tokens_out) == (900, 250)
    assert run.reasoning_tokens == 0


def test_the_openai_branch_reports_tokens_and_invents_no_cache_stat(monkeypatch):
    """THE FIX ITSELF, exercised rather than described.

    The original note on that branch was right and is preserved: prompt caching is the Anthropic
    branch's mechanism, and ABSENT cache keys let a reader tell "no cache on this provider" from
    "cache missed". Reporting cache_read=0 would be the wrong-default mistake (#588) one layer over.
    So the fix adds the token counts we DO have and invents nothing.

    Asserted on the RETURNED DICT, not on the source text — a first version of this test scanned the
    method's source for "cache_read" and failed on the COMMENT explaining why it is absent. A test
    that reads prose cannot tell an implementation from an explanation of it.
    """
    from services.llm.persona_client import PersonaClient

    class _Msg:
        content = '{"ok": true}'

    class _Choice:
        message = _Msg()
        finish_reason = "stop"

    class _Resp:
        choices = [_Choice()]
        usage = _Usage(prompt=1200, completion=300, reasoning=90)

    async def fake_create(**kwargs):
        return _Resp()

    client = PersonaClient("batch_scoring")  # an openai-routed task
    assert client.provider == "openai", "this test is about the OpenAI-compatible branch"
    monkeypatch.setattr(client._client.chat.completions, "create", fake_create)

    out = asyncio.run(client.analyze_with_text_async("prompt", system_message="sys"))
    cache = out["_cache"]

    assert (cache["input"], cache["output"], cache["reasoning"]) == (1200, 300, 90)
    assert "cache_read" not in cache and "cache_write" not in cache, (
        "absent, not zero — a reader must still be able to tell 'no caching here' from 'cache missed'"
    )
