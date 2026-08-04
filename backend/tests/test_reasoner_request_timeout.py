"""The reasoner's OpenAI calls need a longer ceiling than chat does.

services.llm defaults to 20.0s with _MAX_RETRIES=3 on top — tuned for chat-sized calls. THE READ on
gpt-5.6-terra MEASURES 11.7-18.8s, so its tail sat within ~1.2s of that ceiling. A slow run did not
fail fast: it timed out and RETRIED (20 +1s +20 +2s +20 = ~63s minimum, before the SDK's own retries
multiplied it), which reads as a hang rather than an error. CD hit exactly that — inspect_room timing
out twice at a 4-minute MCP ceiling.

Shipped as a regression with Terra (#505/#506): THE READ used to be Sonnet through
AsyncAnthropic(timeout=60.0); making it provider-agnostic moved it to the OpenAI path and cut its
ceiling to a third, under a model whose measured tail does not fit.
"""

from __future__ import annotations

import os

import pytest

from services.reasoner.phases import REASONER_REQUEST_TIMEOUT_S

# The slowest THE READ observed on Terra while measuring the #508 latency work (n=6, kango_fit).
MEASURED_READ_TAIL_S = 18.8


def test_ceiling_clears_the_measured_tail_with_real_headroom():
    """Not 'is it bigger' — is it bigger by enough that a bad run still fits.

    20.0s technically cleared 18.8s too, and that is precisely how this shipped: a ceiling that
    passes on the median and hangs on the tail. 2x the measured worst case is the bar.
    """
    assert REASONER_REQUEST_TIMEOUT_S >= MEASURED_READ_TAIL_S * 2, (
        f"{REASONER_REQUEST_TIMEOUT_S}s leaves too little headroom over a {MEASURED_READ_TAIL_S}s "
        "measured tail — a slow read will time out and retry, which presents as a hang"
    )


def test_the_reasoner_asks_for_it_explicitly():
    """The constant is worthless if the call sites do not pass it. Both reasoner OpenAI callers —
    OBSERVATION and THE READ — must, or the layer silently falls back to the 20s chat default."""
    from pathlib import Path

    src = (Path(__file__).parent.parent / "services" / "reasoner" / "phases.py").read_text(encoding="utf-8")
    assert src.count("timeout=REASONER_REQUEST_TIMEOUT_S") >= 2, (
        "OBSERVATION and THE READ must both pass the reasoner timeout to get_openai_client"
    )


@pytest.mark.skipif(not os.getenv("OPENAI_API_KEY"), reason="client construction needs a key")
def test_timeout_is_in_the_client_cache_key():
    """The blast radius guard. The cache was keyed on model alone, so whichever caller built the
    client FIRST would set the ceiling for every later one — the reasoner could hand its 90s to the
    voice path, or the voice path could hand its 20s back to the reasoner, depending on call order.
    """
    from services.llm import get_openai_client

    chat = get_openai_client(model="gpt-4o")
    reasoner = get_openai_client(model="gpt-4o", timeout=REASONER_REQUEST_TIMEOUT_S)
    assert chat is not reasoner
    assert chat._timeout == 20.0, "the voice/chat default must not move"
    assert reasoner._timeout == REASONER_REQUEST_TIMEOUT_S
