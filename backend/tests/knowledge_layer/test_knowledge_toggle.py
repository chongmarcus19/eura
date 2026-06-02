"""Deterministic regression tests for the B1 knowledge on/off toggle context
managers (eura_mcp/diagnostics.knowledge_disabled / knowledge_capture).

No LLM/DB: patches eura_coaching_system.select_knowledge with a fake and exercises
the per-turn cms directly. Guards the integrity-critical composition — a silent
break here corrupts the on/off A/B diff without any error (the failure mode the
toggle was designed to prevent). Fast + dependency-free, so it runs in normal CI.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

import prompts.eura_coaching_system as ecs  # noqa: E402
from eura_mcp import diagnostics  # noqa: E402

_FAKE_ENTRY = {"type": "rule", "domain": "cultural_reference", "rule": "fake"}


@pytest.fixture(autouse=True)
def _isolate_ecs():
    """Snapshot + restore the patched module attrs and the single-flight flag so
    each test is hermetic regardless of what it monkeypatches or leaves behind."""
    saved = (
        ecs.select_knowledge,
        ecs.apply_celebrity_framework_floor,
        ecs.get_brand_graph,
    )
    diagnostics._toggle_active = False
    try:
        yield
    finally:
        (
            ecs.select_knowledge,
            ecs.apply_celebrity_framework_floor,
            ecs.get_brand_graph,
        ) = saved
        diagnostics._toggle_active = False


def _install_fake_selector():
    """Make select_knowledge return one entry, so an ON turn is distinguishable
    from a disabled one (which must return [])."""
    ecs.select_knowledge = lambda *args, **kwargs: [_FAKE_ENTRY]


def test_selector_off_zeroes_selector_and_folds_in_celebrity_floor():
    _install_fake_selector()
    real_floor = ecs.apply_celebrity_framework_floor
    with diagnostics.knowledge_disabled("selector"):
        # Celebrity-framework floor is folded into selector-off so a "dress like X"
        # turn can't re-inject the generic framework and contaminate the off-arm.
        assert ecs.apply_celebrity_framework_floor is not real_floor
        with diagnostics.knowledge_capture() as cap:
            result = ecs.select_knowledge({"transcript": "x"})
        assert result == []
        assert cap.fired == []


def test_on_turn_after_disabled_reports_entries():
    """The clobber guard: a knowledge-ON turn immediately after a disabled turn
    must report its entries — NOT [] from a capture instrument left cleared by
    the prior turn. This is the exact corruption the nested-cm design prevents."""
    _install_fake_selector()

    with diagnostics.knowledge_disabled("selector"):
        with diagnostics.knowledge_capture() as cap:
            ecs.select_knowledge({"transcript": "x"})
        assert cap.fired == []

    with diagnostics.knowledge_disabled("off"):
        with diagnostics.knowledge_capture() as cap:
            result = ecs.select_knowledge({"transcript": "x"})
        assert result == [_FAKE_ENTRY]
        assert cap.fired == [{"type": "rule", "domain": "cultural_reference", "rule": "fake"}]


def test_selector_plus_brand_zeroes_and_restores_brand_detection():
    _install_fake_selector()
    real_get_brand_graph = ecs.get_brand_graph
    with diagnostics.knowledge_disabled("selector+brand"):
        assert ecs.get_brand_graph().detect_brands_in_text("I love Uniqlo") == []
    # The module ref is restored and the live singleton was never touched.
    assert ecs.get_brand_graph is real_get_brand_graph


def test_off_and_unknown_modes_take_no_patching_path():
    _install_fake_selector()
    fake = ecs.select_knowledge
    for mode in ("off", "totally-unknown-mode"):
        with diagnostics.knowledge_disabled(mode):
            assert ecs.select_knowledge is fake  # coerced to no-op, nothing patched


def test_single_flight_raises_on_reentry_and_clears_flag():
    with diagnostics.knowledge_disabled("selector"):
        assert diagnostics._toggle_active is True
        with pytest.raises(RuntimeError), diagnostics.knowledge_disabled("selector"):
            pass
    assert diagnostics._toggle_active is False  # outer cm cleaned up after the inner raise


def test_capture_leaves_no_residue():
    _install_fake_selector()
    fake = ecs.select_knowledge
    with diagnostics.knowledge_capture():
        assert ecs.select_knowledge is not fake  # wrapped during the turn
    assert ecs.select_knowledge is fake  # restored on exit — re-arms next turn


def test_real_selector_forced_empty_inside_selector_off():
    # With the REAL selector in place, selector-off forces [] regardless of corpus
    # content — proving the stub patches the attribute build_coaching_prompt uses.
    with diagnostics.knowledge_disabled("selector"):
        assert ecs.select_knowledge({"transcript": "dress like asap rocky"}) == []
