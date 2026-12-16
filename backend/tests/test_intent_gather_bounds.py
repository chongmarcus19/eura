"""The extraction leg of the intent gather must never be the reason a turn is silent.

Item extraction rides along with intent classification because it is normally the
FASTER of the two, so it costs the turn nothing. Nothing enforced that. On 2026-08-27
a retrying OpenAI call stretched it to 20,970ms on a two-word voice turn ("Ja.") whose
classification had already finished in 446ms — `asyncio.gather` waits for the slower
leg, so the user sat in silence for 21 seconds while Eura had nothing left to compute.

The gather sits ~200 lines into `process_user_request`, behind state that cannot be
faked without reimplementing the turn. These tests hold the guard in place at the two
points that actually decay: the ceiling's value, and the fact that the call is wrapped
at all. Offline: no controller, no DB, no network.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller import eura_controller

_SOURCE = Path(eura_controller.__file__).read_text()


def test_the_ceiling_clears_the_healthy_band_without_tolerating_a_stall():
    """Observed healthy extractions span ~0.55-2.95s, so a cap under 3s would start
    cutting real ones — and item state a turn late is how she endorses the cargos and
    corrects herself afterwards. Above ~10s it stops being a fuse at all."""
    assert 3.0 < eura_controller._EXTRACT_TIMEOUT_SEC <= 10.0


def _extract_call_is_wrapped() -> bool:
    """Walk to the `_extract_items(...)` call and ask what encloses it."""
    tree = ast.parse(_SOURCE)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if not (isinstance(fn, ast.Attribute) and fn.attr == "wait_for"):
            continue
        if not node.args:
            continue
        inner = node.args[0]
        if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name) and inner.func.id == "_extract_items":
            return True
    return False


def test_the_extraction_call_is_bounded():
    """Unwrapping this is a one-line edit with no local symptom — the leg looks fine
    right up until an upstream retry, and then it owns the turn."""
    assert _extract_call_is_wrapped(), "_extract_items() is no longer wrapped in asyncio.wait_for"


def test_a_failed_leg_is_read_as_no_extraction_rather_than_raised():
    """`return_exceptions=True` plus the None coercion is what turns a timeout into a
    degraded turn instead of a dead one: None sends item state down the deterministic
    `_observe_user_item_state` path and the response still ships."""
    assert "return_exceptions=True" in _SOURCE
    assert "None if isinstance(_extracted, BaseException) else _extracted" in _SOURCE
