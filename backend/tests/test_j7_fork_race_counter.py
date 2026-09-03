"""J7 — the production-side counter, and it ships before the fix.

WHY A COUNTER IS THE DELIVERABLE AND NOT THE FIX. Board #163 diagnosed the fork race from ONE
Railway session. The harness cannot reproduce it -- the harness PREWARMS and production races --
and `EURA_PHASE_I_BOARD163_CHECK.md` confirmed the fork was taken and the verdict fresh on 15 of
15 photo turns. So a 629-run archive contains no instance, there is no offline number to fix
against, and a behaviour change shipped now could not be shown to have worked.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from controller.handlers import rating_handlers as rh


@pytest.fixture(autouse=True)
def _zero():
    for k in rh.FORK_RACE_STATS:
        rh.FORK_RACE_STATS[k] = 0
    yield


class TestTheCounter:
    def test_it_counts_the_four_decline_reasons_separately(self):
        """Collapsing them would hide which defect a later fix moved: `not_ready` is board #163's
        race; the other three are separate defects sharing one branch."""
        for reason in ("not_ready", "malformed", "frame_mismatch", "occasion_mismatch"):
            assert reason in rh.FORK_RACE_STATS

    def test_a_rate_has_its_denominator(self):
        assert "evaluated" in rh.FORK_RACE_STATS
        assert "ready" in rh.FORK_RACE_STATS

    def test_a_typo_reads_as_a_flat_zero_not_a_new_key(self):
        """A counter nobody is watching is worse than one that stays zero -- the shape that hid
        the accessory register for three rounds."""
        before = dict(rh.FORK_RACE_STATS)
        rh.note_fork_race("nto_ready")
        assert before == rh.FORK_RACE_STATS

    def test_it_never_raises(self):
        for bad in (None, 123, object(), ""):
            rh.note_fork_race(bad)  # must not raise

    def test_it_moves(self):
        rh.note_fork_race("not_ready")
        rh.note_fork_race("not_ready")
        assert rh.FORK_RACE_STATS["not_ready"] == 2


class TestItIsWiredWhereTheDefectHappens:
    """A counter that is never called is the C3 failure again: correct, tested, and dark."""

    def test_fork_ready_moves_the_counter(self):
        src = rh.__file__ or ""
        text = Path(src).read_text()
        assert 'note_fork_race("evaluated")' in text
        assert 'note_fork_race("ready" if ready else reason)' in text

    def test_fork_off_is_not_counted(self):
        """`fork_off` is the steady state when the fork is off, not an event -- the same reason
        `_fork_ready` does not log it. Counting it would put the denominator on every turn."""
        text = Path(rh.__file__).read_text()
        i = text.index("def _fork_ready(")
        body = text[i : i + 2200]
        assert 'if reason != "fork_off":' in body

    def test_the_clarification_hijack_is_counted_at_its_site(self):
        from controller import mira_controller

        text = Path(mira_controller.__file__).read_text()
        assert 'note_fork_race("clarification_hijack")' in text
        assert "clarification_response severed" in text

    def test_the_unvoiced_read_skip_is_counted_at_its_site(self):
        from controller.handlers import chat_handlers

        text = Path(chat_handlers.__file__).read_text()
        assert 'note_fork_race("read_never_voiced_skip")' in text
        assert "read_was_never_voiced_for_this_frame" in text


class TestNoBehaviourChanged:
    """THE POINT OF THIS COMMIT. Instrument first; the three fixes on board #163 come after there
    is a before number to compare them to."""

    def test_the_terminal_not_ready_branch_is_still_terminal(self):
        text = Path(rh.__file__).read_text()
        i = text.index("def _has_fresh_fork_read(")
        body = text[i : i + 3000]
        assert "not_ready" in body
        # No await was added to the gate: the fix is a later commit.
        assert "await self._await_text_verdict" not in body

    def test_the_sever_is_still_unconditional(self):
        """Board #163 fix 2 is to scope this sever to the generation fields. Not done here --
        the counter says how often it fires first. Checked on CODE, not on prose: the comment
        this commit adds names the two rating fields, so a substring search over the region
        would fail on my own explanation of the defect."""
        from controller import mira_controller

        text = Path(mira_controller.__file__).read_text()
        i = text.index("clarification_response severed")
        region = text[i : i + 1200]
        code = "\n".join(ln for ln in region.splitlines() if not ln.strip().startswith("#"))
        assert "field not in" not in code
        assert "params" not in code.split("self.state.pending_clarification = None")[0]
