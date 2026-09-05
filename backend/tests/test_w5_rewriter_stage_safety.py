"""W5 — no rewriter stage may ship an output worse than its input.

TWO CHANGES, ONE WORKSTREAM, AND THEY SHIP IN OPPOSITE FLAG STATES ON PURPOSE.

`suppress_restatement` -> DETECT-ONLY (EURA_SUPPRESS_RESTATEMENT unset). It already carried three
whole-turn escapes, one in-loop spare, and a backstop that restores the original when everything
was cut. Every one of those was added after a deletion removed the answer, and it still lost
content twice in the last wave:
    photo_third_party_3 T2   lost its only substantive sentence (the blues talking to each other)
    life_transition_solo T4  shipped a dangling clause
The second is this stage cutting a sentence that `reduce_em_dash_density` had just created by
splitting one in half. Detection is preserved either way, so the scorecard sees what it saw.

`scrub_self_interruption` -> DEFAULT ON (EURA_SELF_INTERRUPTION_SCRUB=0 kills it). The one flag in
this round that ships armed. "That polo is doing a lot, wait, no." and "...black Chelseas. Wait,
those are yours" both PASS every gate; in text they read as thinking aloud, spoken by TTS they read
as a malfunction, because there is no prosody to mark the correction and the listener cannot tell
which half survived. A default-off fix for a TTS defect on the night TestFlight ships is a fix
nobody gets.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.response_rewriter import scrub_self_interruption, suppress_restatement  # noqa: E402

_PRIOR = ["Navy blazer, white oxford, dark denim. That's your Saturday."]
_AGAIN = "Navy blazer, white oxford, dark denim. Fair enough."


class TestRestatementIsDetectOnlyByDefault:
    def test_the_default_ships_the_text_unchanged(self, monkeypatch):
        monkeypatch.delenv("EURA_SUPPRESS_RESTATEMENT", raising=False)
        assert suppress_restatement(_AGAIN, _PRIOR) == _AGAIN

    def test_the_detection_still_lands_in_the_capture(self, monkeypatch):
        """Detect-only means the SCORECARD is unchanged. If detection stopped too, the wave would
        read as an improvement that never happened."""
        monkeypatch.delenv("EURA_SUPPRESS_RESTATEMENT", raising=False)
        from controller import response_rewriter as rw

        rw.begin_rewrite_capture(_AGAIN)
        suppress_restatement(_AGAIN, _PRIOR)
        assert rw.LAST_REWRITE_CAPTURE.get("restatements"), "detection must survive the flag"

    def test_the_flag_restores_the_cut(self, monkeypatch):
        monkeypatch.setenv("EURA_SUPPRESS_RESTATEMENT", "1")
        out = suppress_restatement(_AGAIN, _PRIOR)
        assert out != _AGAIN and "Fair enough." in out

    def test_the_flag_is_read_at_call_time(self, monkeypatch):
        """The MCP harness flips it per run for the A/B; an import-time read would need a restart
        and would silently report the wrong arm."""
        monkeypatch.setenv("EURA_SUPPRESS_RESTATEMENT", "1")
        assert suppress_restatement(_AGAIN, _PRIOR) != _AGAIN
        monkeypatch.setenv("EURA_SUPPRESS_RESTATEMENT", "0")
        assert suppress_restatement(_AGAIN, _PRIOR) == _AGAIN


class TestSelfInterruptionIsStripped:
    @pytest.mark.parametrize(
        "given,expected",
        [
            # base__photo_after_context T3, verbatim shape
            (
                "That polo is doing a lot, wait, no. The jacket is what's carrying it.",
                "That polo is doing a lot. The jacket is what's carrying it.",
            ),
            # base__budget_constraint T1, verbatim shape — the correction is the content and stays
            (
                "Go with the black Chelseas. Wait, those are yours already.",
                "Go with the black Chelseas. Those are yours already.",
            ),
            # the em-dash variant, which is why this stage runs BEFORE reduce_em_dash_density
            (
                "Navy blazer, white oxford, dark denim. Hang on, no — the denim is too casual.",
                "Navy blazer, white oxford, dark denim. The denim is too casual.",
            ),
        ],
    )
    def test_the_live_shapes(self, given, expected):
        assert scrub_self_interruption(given) == expected

    @pytest.mark.parametrize(
        "given",
        [
            'He said "wait, no" and then changed his mind.',  # his words, not hers
            "Wait for the sale before you buy it.",  # an instruction, not a correction
            "I'd wait on that jacket.",  # ditto
            "Solid eight. Slim watch would clean it up a touch.",  # nothing to do
            "Wait, no.",  # scrubbing it empties the turn, which is worse than the stumble
        ],
    )
    def test_what_it_must_not_touch(self, given):
        assert scrub_self_interruption(given) == given

    def test_the_kill_switch(self, monkeypatch):
        monkeypatch.setenv("EURA_SELF_INTERRUPTION_SCRUB", "0")
        given = "That polo is doing a lot, wait, no. The jacket is what's carrying it."
        assert scrub_self_interruption(given) == given

    def test_no_output_is_a_fragment_or_welded(self):
        """The two artifacts the first implementation shipped: a lost terminator welding two
        sentences ("a lot.The jacket") and a lowercase sentence opening ("Chelseas. those")."""
        for given in (
            "That polo is doing a lot, wait, no. The jacket is what's carrying it.",
            "Go with the black Chelseas. Wait, those are yours already.",
        ):
            out = scrub_self_interruption(given)
            import re

            assert not re.search(r"[.!?][A-Za-z]", out), f"welded sentences: {out!r}"
            assert not re.search(r"[.!?]\s+[a-z]", out), f"lowercase sentence open: {out!r}"
