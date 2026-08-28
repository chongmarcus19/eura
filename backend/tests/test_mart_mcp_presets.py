"""Retrieval presets on the mart harness MCP — apply, restore, and actually reach the readers.

CD drives the brand-diversity labelling round from the harness and needs both arms without
touching Railway. These pin the three properties that make that safe: the preset reaches the
code that reads the flags, it restores exactly what it found, and an empty preset changes
nothing.

Run:  cd backend && pytest tests/test_mart_mcp_presets.py -q
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

import mart_mcp.server as server
import utils.config as cfg

# Derived from the presets rather than restated, so a flag added to the workstream cannot be
# silently missing from an arm while this list still looks complete. Two were added after the
# presets were first written (B7's brand cap, H2's register axis) and both were absent until
# 2026-08-28 — the `diversity` preset was handing back an arm that was not the arm its name
# promised.
FLAGS = tuple(sorted(server.RETRIEVAL_PRESETS["diversity"]))


def _snapshot():
    return {k: getattr(cfg, k, "<missing>") for k in FLAGS}


@pytest.fixture(autouse=True)
def _restore_config():
    yield
    importlib.reload(cfg)


def test_presets_cover_every_diversity_flag():
    for name, overrides in server.RETRIEVAL_PRESETS.items():
        assert set(overrides) == set(FLAGS), f"preset {name!r} does not name every flag"


def test_production_preset_matches_what_railway_has_set():
    """Confirmed by Wahab 2026-08-27: every retrieval flag true, the diversity flags absent
    (so off). `production` is NOT 'no flags' — tier 2 ungated is ON in prod."""
    prod = server.RETRIEVAL_PRESETS["production"]
    assert prod["EURA_CATALOG_TIER2_UNGATED"] is True
    assert not any(prod[k] for k in FLAGS if k != "EURA_CATALOG_TIER2_UNGATED")


def test_diversity_preset_turns_every_flag_on():
    assert all(server.RETRIEVAL_PRESETS["diversity"][k] for k in FLAGS)


def test_preset_applies_and_restores():
    before = _snapshot()
    with server._retrieval_preset("diversity"):
        assert all(getattr(cfg, k) is True for k in FLAGS)
    assert _snapshot() == before


def test_empty_preset_is_a_noop():
    """Every existing caller and every tool that does not pass the parameter must be
    byte-identical to before this existed."""
    before = _snapshot()
    with server._retrieval_preset(""):
        assert _snapshot() == before
    assert _snapshot() == before


def test_restore_deletes_an_attribute_that_did_not_exist():
    """Restore by sentinel, not by value. Writing `False` back for a flag the module never
    defined would permanently create it and quietly break the no-op contract above."""
    delattr(cfg, "EURA_CATALOG_DUAL_CALL")
    with server._retrieval_preset("diversity"):
        assert cfg.EURA_CATALOG_DUAL_CALL is True
    assert not hasattr(cfg, "EURA_CATALOG_DUAL_CALL")


def test_unknown_preset_raises_rather_than_silently_doing_nothing():
    with pytest.raises(ValueError, match="unknown retrieval preset"), server._retrieval_preset("nope"):
        pass


def test_the_preset_reaches_the_code_that_reads_the_flag():
    """The property that actually matters. These flags are read late off `utils.config` at the
    moment the decision is made, so a preset that set an unread copy would look correct and
    change nothing. Exercised through `_retailer_rank`, a real reader."""
    from services.mart.harness.engine import _retailer_rank

    thin = {"source": "827 Outpost", "product_url": "https://x.com/y", "brand": "Bonanza", "title": "Boots"}
    with server._retrieval_preset("production"):
        assert _retailer_rank(thin) == 0
    with server._retrieval_preset("diversity"):
        assert _retailer_rank(thin) == 1


def test_both_feed_tools_expose_the_parameter():
    """Wired into `feed` AND `blended_feed`. The 2026-08-27 run put 11 of 16 off-graph cards
    inside looks, so blended_feed is where the diversity arm's output actually shows up."""
    import inspect

    for tool in (server.feed, server.blended_feed):
        fn = getattr(tool, "fn", tool)
        assert "retrieval_preset" in inspect.signature(fn).parameters, f"{fn.__name__} missing it"


def test_every_config_flag_named_by_the_workstream_is_in_both_presets():
    """The gap this closes: a preset that omits a flag hands back an arm nobody described, and a
    labelling round run against it would be measuring an unknown config."""
    import utils.config as cfg

    for name in FLAGS:
        assert hasattr(cfg, name), f"{name} is in a preset but not defined in utils.config"
    for preset, overrides in server.RETRIEVAL_PRESETS.items():
        assert set(overrides) == set(FLAGS), f"preset {preset!r} does not name every flag"
    assert len(FLAGS) >= 6, "B7 and H2 flags must be present"
