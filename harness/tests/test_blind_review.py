"""X7 — the blinding has to actually blind, or the tool is worse than nothing."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.blind_review import (
    AXES,
    blind_id,
    export,
    sample,
    sheet,
    strip_identifying,
)


def _run(tmp_path, name, body):
    d = tmp_path / name
    d.mkdir()
    (d / "transcript.md").write_text(body, encoding="utf-8")
    return d


_TRANSCRIPT = """# COACH TRANSCRIPT — old_money
Generated 2026-08-24T20:00:00Z
persona: old_money
pack: warm_closet

USER: what should i wear to the client meeting
EURA: Brown flannel, carpenter pants, work boots. That's your client meeting.
  [STATE] owns flannel | lacks work boots | to buy work boots
  [!! BUY-WHAT-HE-OWNS: "pick up a pair of work boots"]
USER: sounds good
EURA: Good.
"""


class TestBlinding:
    def test_the_conversation_survives(self):
        out = strip_identifying(_TRANSCRIPT)
        assert "USER: what should i wear to the client meeting" in out
        assert "Brown flannel, carpenter pants, work boots" in out

    @pytest.mark.parametrize(
        "leak", ["old_money", "warm_closet", "COACH TRANSCRIPT", "Generated 2026"]
    )
    def test_nothing_identifies_the_run(self, leak):
        assert leak not in strip_identifying(_TRANSCRIPT)

    def test_the_gate_annotations_are_removed(self):
        """The most useful lines for an ENGINEER and the most damaging for a rater:
        `[!! BUY-WHAT-HE-OWNS]` tells them the answer before they read the turn."""
        out = strip_identifying(_TRANSCRIPT)
        assert "[STATE]" not in out
        assert "BUY-WHAT-HE-OWNS" not in out

    def test_the_blind_id_is_stable_and_meaningless(self):
        a = blind_id(Path("/x/20260824_coach_old_money_warm"))
        b = blind_id(Path("/y/20260824_coach_old_money_warm"))
        assert a == b  # stable across re-export
        assert "old_money" not in a  # leaks nothing
        assert len(a) == 8


class TestSampling:
    def test_it_spreads_rather_than_taking_the_newest(self, tmp_path):
        """Newest-N samples whatever was being worked on that day, which is the
        opposite of what a review is for."""
        for i in range(10):
            _run(tmp_path, f"run_{i:02d}", "USER: hi\nEURA: hey")
        picked = [d.name for d in sample(tmp_path, 3)]
        assert picked == ["run_00", "run_03", "run_06"]

    def test_it_is_deterministic(self, tmp_path):
        for i in range(6):
            _run(tmp_path, f"run_{i}", "USER: hi\nEURA: hey")
        assert sample(tmp_path, 3) == sample(tmp_path, 3)

    def test_it_ignores_directories_with_no_transcript(self, tmp_path):
        _run(tmp_path, "good", "USER: hi\nEURA: hey")
        (tmp_path / "dead_run").mkdir()
        assert [d.name for d in sample(tmp_path, 5)] == ["good"]

    def test_empty_is_empty(self, tmp_path):
        assert sample(tmp_path, 4) == []


class TestSheet:
    def test_every_axis_is_asked(self):
        text = sheet("abc12345", "USER: hi\nEURA: hey")
        for key, _q in AXES:
            assert key in text

    def test_the_should_have_asked_axis_exists(self):
        """The 65a5d0de axis. The advice can be fluent, clean, pass every gate and
        still be ungrounded, and no other question on the sheet catches that."""
        assert any(k == "should_have_asked" for k, _ in AXES)

    def test_export_writes_sheets_and_keeps_the_key_out_of_them(self, tmp_path):
        runs = tmp_path / "runs"
        runs.mkdir()
        _run(runs, "20260824_coach_old_money_warm", _TRANSCRIPT)
        out = tmp_path / "review"
        result = export(runs, out, 1)

        assert result["sampled"] == 1
        sheets = list((out / "sheets").glob("*.md"))
        assert len(sheets) == 1
        # The key maps back — and lives OUTSIDE sheets/, so the rater can be handed
        # the folder that does not contain it.
        key = json.loads((out / "KEY.json").read_text())
        assert list(key.values()) == ["20260824_coach_old_money_warm"]
        assert not (out / "sheets" / "KEY.json").exists()
        assert "old_money" not in sheets[0].read_text()
