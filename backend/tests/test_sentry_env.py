"""A local run must not report into production Sentry as production.

The default used to be "production", so any laptop run with backend/.env loaded (which
carries SENTRY_DSN) reported into the production project wearing the production label.
On 2026-08-21 that paged a founder about "4 of 4 production env vars missing" from a
local test of a new startup check, while prod was fine — two of those four are
fatal-if-absent, so the server could not have booted without them.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.sentry_env import DEFAULT_ENVIRONMENT, resolve_sentry_environment


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("SENTRY_ENVIRONMENT", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)


def test_a_laptop_with_nothing_set_is_development():
    """THE regression. Silence must not read as production."""
    assert resolve_sentry_environment() == "development"
    assert DEFAULT_ENVIRONMENT == "development"


def test_railway_keeps_reporting_as_production(monkeypatch):
    """Railway already sets ENVIRONMENT=production — the same var verify_clm_auth's
    fail-closed branch reads — so prod needs no deploy change to stay correct."""
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert resolve_sentry_environment() == "production"


def test_an_explicit_sentry_environment_wins(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "staging")
    assert resolve_sentry_environment() == "staging"


@pytest.mark.parametrize("blank", ["", "   ", "\t"])
def test_blank_counts_as_unset(monkeypatch, blank):
    """An env var set to empty string is the shape a bad paste takes, and
    os.getenv(name, default) alone would hand back the empty string."""
    monkeypatch.setenv("SENTRY_ENVIRONMENT", blank)
    monkeypatch.setenv("ENVIRONMENT", blank)
    assert resolve_sentry_environment() == "development"


def test_a_blank_sentry_environment_falls_through_to_environment(monkeypatch):
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "  ")
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert resolve_sentry_environment() == "production"


@pytest.mark.parametrize("value", ["Production", "PRODUCTION", "  production  "])
def test_casing_and_padding_normalise(monkeypatch, value):
    """Sentry groups by exact string — "Production" and "production" would split the
    project in two."""
    monkeypatch.setenv("ENVIRONMENT", value)
    assert resolve_sentry_environment() == "production"
