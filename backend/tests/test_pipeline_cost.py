"""What a pipeline run cost, from numbers that were already being measured.

Every phase returns tokens_in/tokens_out on its PhaseRun and nothing has ever
read them. So "what does a run cost" could only be answered by counting call
sites and multiplying — which is how it got answered wrong twice, once by a
factor of about two.

The merge case is the one worth pinning. Two phases can share one physical call
(board #571) and the pair's cost is recorded ONCE, on the phase that owns it,
with the passenger carrying zeros and a `merged_into`. Summing every row would
double-count; dropping the passenger silently would look like a lost stage.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from board_mcp.pipeline_inspect import phase_cost  # noqa: E402


@dataclass
class _Run:
    phase: str
    model: str = "gpt-4o"
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    merged_into: str | None = None


class _Art:
    def __init__(self, *runs):
        self.phase_runs = list(runs)


def test_totals_are_the_sum_of_the_unmerged_phases():
    art = _Art(
        _Run("perception", tokens_in=1200, tokens_out=300, latency_ms=2100),
        _Run("verdict", model="gpt-5.6-terra", tokens_in=900, tokens_out=800, latency_ms=5400),
    )
    cost = phase_cost(art)
    assert cost["total_tokens_in"] == 2100
    assert cost["total_tokens_out"] == 1100
    assert cost["total_tokens"] == 3200


def test_a_merged_passenger_is_not_double_counted():
    """Its tokens are already inside the owner's numbers."""
    art = _Art(
        _Run("perception", tokens_in=1500, tokens_out=400),
        _Run("situation", tokens_in=0, tokens_out=0, merged_into="perception"),
    )
    cost = phase_cost(art)
    assert cost["total_tokens"] == 1900, "the passenger must not add to the total"


def test_a_merged_passenger_is_still_listed_so_it_is_not_lost():
    art = _Art(
        _Run("perception", tokens_in=1500, tokens_out=400),
        _Run("situation", merged_into="perception"),
    )
    cost = phase_cost(art)
    assert "situation" in cost["by_phase"]
    assert cost["by_phase"]["situation"]["merged_into"] == "perception"


def test_each_phase_reports_its_model():
    """Cost is meaningless without knowing which model spent it — the pipeline
    mixes gpt-4o, terra and sonnet, at very different prices."""
    art = _Art(
        _Run("perception", model="gpt-4o", tokens_in=10),
        _Run("verdict", model="gpt-5.6-terra", tokens_in=20),
        _Run("situation", model="claude-sonnet-4-6", tokens_in=30),
    )
    models = {k: v["model"] for k, v in phase_cost(art)["by_phase"].items()}
    assert models == {"perception": "gpt-4o", "verdict": "gpt-5.6-terra", "situation": "claude-sonnet-4-6"}


def test_no_runs_is_zero_not_an_error():
    cost = phase_cost(_Art())
    assert cost["total_tokens"] == 0
    assert cost["by_phase"] == {}


def test_an_artifact_without_phase_runs_degrades():
    """Cost reporting must never be able to break an inspect call."""

    class _Bare:
        pass

    assert phase_cost(_Bare())["total_tokens"] == 0


def test_missing_token_fields_count_as_zero_rather_than_raising():
    @dataclass
    class _Partial:
        phase: str

    assert phase_cost(_Art(_Partial("perception")))["total_tokens"] == 0


def test_the_note_explains_the_merge_accounting():
    """A total that silently excludes rows needs to say so on the artifact
    itself, not only in a test."""
    note = phase_cost(_Art(_Run("perception", tokens_in=1)))["note"]
    assert "merged" in note.lower() and "double counting" in note.lower()
