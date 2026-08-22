"""Does a deploy say what config it is missing, before a user finds out?

The failure this exists for: on 2026-08-20 the CLM endpoint was made to fail closed
without CLM_API_KEY, the key had never been set in Railway, and every voice turn
503'd. The server booted fine. Nothing said the key was absent until a person tried
to talk to her.

It only WARNS by default, and that is the whole design — the same round taught us
that a config rule written from the source and never reconciled with the deployment
breaks the deployment. Reporting is safe to ship blind; enforcing is not, so
enforcing is opt-in via EURA_STRICT_ENV.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from api import main as api_main


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name, _why in api_main._PRODUCTION_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("EURA_STRICT_ENV", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")


def test_missing_config_is_named_one_line_per_var(caplog):
    """A count is not actionable at 2am. Each missing var says what it breaks."""
    with caplog.at_level(logging.ERROR):
        api_main._report_missing_env()

    text = caplog.text
    for name, _why in api_main._PRODUCTION_ENV:
        assert name in text, f"{name} missing from the report"
    assert "voice path refuses every turn" in text, "the consequence must be named, not just the key"


def test_it_does_not_take_the_deploy_down_by_default(caplog):
    """The precise mistake this file is a reaction to. A boot that fails on a list
    nobody has reconciled with Railway is the same outage in a different costume."""
    with caplog.at_level(logging.ERROR):
        api_main._report_missing_env()  # must not raise


def test_strict_mode_turns_it_into_a_failed_deploy(monkeypatch):
    """Once the list IS reconciled, a missing var should fail the deploy rather than
    produce a server that starts and cannot serve."""
    monkeypatch.setenv("EURA_STRICT_ENV", "1")

    with pytest.raises(RuntimeError) as e:
        api_main._report_missing_env()
    assert "CLM_API_KEY" in str(e.value)


def test_a_complete_deploy_says_so_rather_than_staying_silent(monkeypatch, caplog):
    """Silence is ambiguous between 'all present' and 'the check never ran'."""
    for name, _why in api_main._PRODUCTION_ENV:
        monkeypatch.setenv(name, "set")

    with caplog.at_level(logging.INFO):
        api_main._report_missing_env()
    assert "all" in caplog.text and "present" in caplog.text


def test_outside_production_it_says_nothing(monkeypatch, caplog):
    """Local dev runs without most of these on purpose; a red wall of ERROR every
    boot is how a warning stops being read."""
    monkeypatch.setenv("ENVIRONMENT", "development")

    with caplog.at_level(logging.ERROR):
        api_main._report_missing_env()
    assert not caplog.text.strip()


def test_a_blank_value_counts_as_missing(monkeypatch, caplog):
    """An env var set to empty string is the shape a bad Railway paste takes, and
    `os.getenv(name)` alone would call it present."""
    for name, _why in api_main._PRODUCTION_ENV:
        monkeypatch.setenv(name, "   ")

    with caplog.at_level(logging.ERROR):
        api_main._report_missing_env()
    assert "CLM_API_KEY" in caplog.text
