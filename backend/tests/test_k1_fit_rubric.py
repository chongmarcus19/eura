"""K1 — the closed hem list, and the flag-off byte identity that makes the arm attributable.

WHY THE FLAG EXISTS AT ALL, given the measurement is so one-sided. It changes what OBSERVATION emits
on EVERY photo turn, and J0.5 shipped default-off for exactly that reason: the downstream cost on
turns that were already fine is unmeasured until a wave measures it.

THE RELOAD IS MANDATORY, not stylistic. Every reasoner flag is read from os.getenv at IMPORT time,
so a test that only sets the env var tests the value the module already had. `test_j05_minor_rung`
established this pattern and these follow it.
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import services.reasoner.config as cfg  # noqa: E402
import services.reasoner.prompts as pr  # noqa: E402

#: The five rungs, spelled as the prompt requires them. Measured at 0.90 modal agreement across five
#: frames against 0.49 for the free-prose form of the same question.
RUNGS = ("hem clear", "hem touches", "hem breaks", "hem stacks", "hem unseen")


def _reload(rubric: str, minor: str = "1"):
    os.environ["EURA_K1_FIT_RUBRIC"] = rubric
    os.environ["EURA_J05_MINOR_RUNG"] = minor
    importlib.reload(cfg)
    importlib.reload(pr)


@pytest.fixture(autouse=True)
def _restore():
    yield
    _reload("0", "0")


def test_the_flag_defaults_off():
    os.environ.pop("EURA_K1_FIT_RUBRIC", None)
    importlib.reload(cfg)
    assert cfg.EURA_K1_FIT_RUBRIC is False


def test_flag_off_leaves_the_observation_contract_byte_identical():
    """The whole point of a paired arm: anything else that moved would be attributed to this."""
    _reload("0")
    off = pr._OBSERVATION_FIELDS
    _reload("1")
    on = pr._OBSERVATION_FIELDS
    assert off != on
    assert on.startswith(off[: off.index('"palette"')]) or off[: off.index('"palette"')] in on
    _reload("0")
    assert pr._OBSERVATION_FIELDS == off, "flag-off is not byte-identical after a round trip"


@pytest.mark.parametrize("rung", RUNGS)
def test_every_rung_is_in_the_contract_under_the_flag(rung):
    _reload("1")
    assert rung in pr._OBSERVATION_FIELDS


def test_no_rung_leaks_when_the_flag_is_off():
    _reload("0")
    for rung in RUNGS:
        assert rung not in pr._OBSERVATION_FIELDS


def test_each_rung_carries_its_physical_criterion():
    """A closed list with unlabelled rungs is the asymmetry J0.5 diagnosed: a wall of names against
    a vague definition lands on whatever costs nothing."""
    _reload("1")
    body = pr._OBSERVATION_FIELDS
    for phrase in ("no contact", "ONE horizontal fold", "TWO OR MORE folds", "not visible in this frame"):
        assert phrase in body, phrase


def test_the_rubric_builds_on_j05_rather_than_replacing_it():
    """J05 made fit_descriptors ask HOW IT SITS; K1 makes one claim answer from a list. Both halves,
    or the closed list grades a field that is still being filled with cut names."""
    _reload("1", minor="1")
    with_j05 = pr._OBSERVATION_FIELDS
    assert "HOW THIS GARMENT SITS ON THIS BODY" in with_j05
    assert "hem stacks" in with_j05
    _reload("1", minor="0")
    assert "hem stacks" in pr._OBSERVATION_FIELDS
    assert "HOW THIS GARMENT SITS ON THIS BODY" not in pr._OBSERVATION_FIELDS


def test_the_prompt_version_records_the_arm():
    """An on-arm row must be distinguishable from an off-arm row in every persisted artifact, or the
    wave cannot tell two populations apart."""
    _reload("0")
    assert "+rubric" not in cfg.OBSERVATION_ROOM_PROMPT_VERSION
    _reload("1")
    assert "+rubric" in cfg.OBSERVATION_ROOM_PROMPT_VERSION


def test_only_the_hem_is_closed():
    """Widening to waist, sleeve and shoulder would be inventing four more closed lists on the
    strength of one measurement. Those stay free prose until each is measured."""
    _reload("1")
    body = pr._OBSERVATION_FIELDS
    assert "hem stacks" in body
    for absent in ("waist clear", "sleeve touches", "shoulder breaks"):
        assert absent not in body
