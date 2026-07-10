"""Regression guard for board #319 item 4 — the two retired schedulers stay retired.

Pure source/import assertions (no DB, no network). Locks in the deletion so a future
edit can't silently re-introduce style_dna_scheduler / data_retention_scheduler or the
tables they owned.
"""

import importlib
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("module", ["services.style_dna_scheduler", "services.data_retention_scheduler"])
def test_retired_scheduler_modules_are_gone(module):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(module)


def test_lifespan_no_longer_references_retired_schedulers():
    src = (_BACKEND / "api" / "main.py").read_text(encoding="utf-8")
    assert "style_dna_scheduler" not in src
    assert "data_retention_scheduler" not in src
    # The retained wear-signal scheduler must still be wired.
    assert "wear_signal_scheduler" in src


def test_migration_047_drops_both_tables():
    mig = (_BACKEND / "migrations" / "047_drop_scheduler_tables.sql").read_text(encoding="utf-8")
    assert "DROP TABLE IF EXISTS style_dna_snapshots" in mig
    assert "DROP TABLE IF EXISTS gap_resolution_events" in mig
