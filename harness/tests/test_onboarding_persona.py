"""Qwen playing a user through onboarding (harness side).

No vLLM — the client is faked. What's under test is the brief: does the persona
file reach the model as private truth, and is the model told to answer the way a
person actually speaks rather than the way a catalogue reads.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.onboarding_persona import build_answer_system_prompt, make_answer_source  # noqa: E402
from harness.scenario import load_persona  # noqa: E402


@pytest.fixture
def persona():
    return load_persona("smoke_jordan")


class _FakeVLLM:
    def __init__(self, *replies):
        self._replies = list(replies)
        self.calls: list[dict] = []

    async def generate(self, messages, max_tokens=200, temperature=0.8):
        self.calls.append({"messages": messages, "max_tokens": max_tokens, "temperature": temperature})
        return self._replies.pop(0) if self._replies else "sure, whatever"


def test_the_persona_file_becomes_private_truth(persona):
    """Onboarding inverts the coaching harness: nothing is seeded, so everything
    the persona knows has to reach the model instead of the database."""
    prompt = build_answer_system_prompt(persona)

    assert "product designer" in prompt
    assert "brooklyn" in prompt.lower()
    assert "streetwear" in prompt, "his rejections are what `never_wear` exists to discover"
    assert "shorter legs" in prompt, "fit notes are what `fit_body` exists to discover"
    assert "she does not know any of it yet" in prompt


def test_the_model_is_told_to_talk_not_to_write(persona):
    """The whole value of the fixture is register. A persona that answers in tidy
    written prose makes the extractors look better than they are, which is the
    opposite of what this harness is for."""
    prompt = build_answer_system_prompt(persona)

    assert "YOU ARE TALKING, NOT WRITING." in prompt
    assert "Hedge." in prompt
    assert "Correct yourself" in prompt
    assert "Trail off" in prompt


def test_the_list_failure_mode_is_called_out_by_name(persona):
    """A comma-separated answer is the clearest tell that a machine wrote it, and
    it's the shape an LLM defaults to — so it gets an explicit rule with a worked
    example rather than a general plea to sound natural."""
    prompt = build_answer_system_prompt(persona)

    assert "NEVER write a list" in prompt
    assert "you do NOT" in prompt


def test_it_is_allowed_to_have_no_answer(persona):
    """Real people don't have a take on everything, and inventing one to fill the
    silence would hide the case onboarding most needs to handle."""
    prompt = build_answer_system_prompt(persona)

    assert "Not really, no" in prompt
    assert "don't invent something to fill the silence" in prompt


def test_it_never_pre_empts_her_next_question(persona):
    prompt = build_answer_system_prompt(persona)

    assert "Answer ONLY the question she just asked" in prompt
    assert "Never write her side." in prompt


def test_it_answers_one_question_at_a_time(persona):
    """The seam is (prompt_id, question_text) -> one answer. The walker doesn't
    know the answer came from a model, and the model doesn't know the sequence."""
    fake = _FakeVLLM("honestly pretty boring, lots of navy")
    answer_for = make_answer_source(persona, fake)

    import asyncio

    answer = asyncio.run(answer_for("style_now", "How would you describe what you actually wear right now?"))

    assert answer == "honestly pretty boring, lots of navy"
    sent = fake.calls[0]["messages"]
    assert sent[0]["role"] == "system"
    assert "How would you describe" in sent[1]["content"]
    assert fake.calls[0]["max_tokens"] <= 200, "a spoken answer, not an essay"


def test_a_quoted_reply_is_unwrapped(persona):
    """Qwen sometimes wraps a spoken line in quotes despite being told not to. A
    stray quote mark would otherwise land in the transcript and reach the
    extractor as if the user had said it."""
    answer_for = make_answer_source(persona, _FakeVLLM('"lots of navy and grey"'))

    import asyncio

    assert asyncio.run(answer_for("style_now", "q")) == "lots of navy and grey"
