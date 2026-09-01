from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes.hume import generate_stream_probe_response


@pytest.mark.asyncio
async def test_stream_probe_places_a_real_pause_between_chunks():
    generator = generate_stream_probe_response(0.25)
    started = time.monotonic()
    first = await anext(generator)
    second = await anext(generator)
    elapsed = time.monotonic() - started

    assert "Navy arrives first" in first
    assert "Charcoal arrives second" in second
    assert elapsed >= 0.24
    remainder = [chunk async for chunk in generator]
    assert any("[DONE]" in chunk for chunk in remainder)
