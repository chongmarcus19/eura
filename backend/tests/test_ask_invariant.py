"""D4 — the chain may not delete the ask, and it must be able to say which stage tried.

THREE AMPUTATIONS, THREE SENTENCE SHAPES, THREE ROUNDS:

    run 5    "Can't rate what I can't see. Show me. [LOOK]"              -> the ask gone
    CD       "Show me how they're sitting if you want a proper call."    -> the clause gone
    board 8  "Can't see it yet - show me again. [LOOK]"                  -> "Can't see it yet."

RULED (board #53): fix the INVARIANT, not the stage. A per-stage patch fixes one of three if
they are different stages, and still leaves the class unprotected the next time a stage is added
if they are the same one. So the constraint sits at chain level and is shape-independent.

NOT A DETECTOR REPAIRING. Detectors detect and never repair, and that rule is untouched — this
constrains an EDITOR, which is a different object, exactly as `_guard` already forbids it from
emitting a malformed string.

AND THE INSTRUMENT BEHIND IT. Nine stages run; two called `_guard`. Seven could edit and leave
no trace, so `stages` covered two ninths of a chain that alters 94% of lines. Five findings
bottom out there: D1's staleness, F5's gate-reads-shipped-text, and all three amputations above.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller import response_rewriter as _rw  # noqa: E402
from controller.response_rewriter import note_stage, protect_the_ask  # noqa: E402


class TestTheThreeAmputations:
    """Each is a fixture, verbatim, so a per-shape regression cannot pass by fixing one."""

    def test_run_5_the_marker_and_the_ask(self):
        before = "Can't rate what I can't see. Show me. [LOOK]"
        assert protect_the_ask(before, "Can't rate what I can't see.", "s") == before

    def test_cds_scoping_clause_on_an_ordinary_turn(self):
        """Not a repair line and not a marker — a scoping clause on a normal coaching turn.
        The invariant is shape-independent or it misses this one."""
        before = "Brown suede chukkas would work well. Show me how they're sitting if you want a proper call."
        assert protect_the_ask(before, "Brown suede chukkas would work well.", "s") == before

    def test_marcuss_board_8_repair_line(self):
        before = "Can't see it yet — show me again. [LOOK]"
        assert protect_the_ask(before, "Can't see it yet.", "s") == before


class TestItDoesNotBlockLegitimateEdits:
    """The half that matters more. An invariant that refused every edit near an ask would freeze
    the chain, and the chain exists because her raw output needs work."""

    def test_a_line_with_no_ask_passes_through(self):
        after = "The chinos are wide. Straight leg."
        assert protect_the_ask("The chinos are wide — straight leg.", after, "s") == after

    def test_an_edit_that_keeps_the_ask_passes_through(self):
        """`reduce_em_dash_density` legitimately rewrites the punctuation of the board #8 line.
        That edit is fine; only deleting the clause is not."""
        after = "Can't see it yet. Show me again. [LOOK]"
        assert protect_the_ask("Can't see it yet — show me again. [LOOK]", after, "s") == after

    def test_an_edit_elsewhere_in_the_sentence_passes_through(self):
        after = "Show me again. [LOOK]"
        assert protect_the_ask("Okay so, show me again. [LOOK]", after, "s") == after

    def test_the_marker_alone_counts_as_the_ask(self):
        """`_take_camera_marker` strips [LOOK] downstream by design — that is the marker doing
        its job, not a stage deleting it. Inside the chain the marker is protected."""
        before = "Here's the read. [LOOK]"
        assert protect_the_ask(before, "Here's the read.", "s") == before


class TestTheChainCanAttributeItsOwnEdits:
    def test_all_nine_stages_are_instrumented(self):
        """Two of nine called `_guard`. Counted at the CALL SITES, so a stage added later is
        instrumented by the line that calls it rather than by remembering to instrument itself
        — which is the failure that produced the two-of-nine."""
        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert code.count("_rw.note_stage(") == 9, code.count("_rw.note_stage(")

    def test_every_instrumented_stage_also_enforces_the_invariant(self):
        """Nine chain stages, plus ONE named site outside the chain.

        The tenth is J7's `cut_camera_invite` in `_take_camera_marker`, and it is where the
        board #8 repair line actually lost its second half — downstream of the chain, so the
        nine-stage guard could never have caught it. Counted as `9 + the named exception`
        rather than as a bare 10: a new call site has to be added to `_OUTSIDE_THE_CHAIN`
        deliberately, so a guard appearing somewhere nobody reasoned about still fails here.
        """
        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        _OUTSIDE_THE_CHAIN = ('_rw.protect_the_ask(cleaned, _cut, "cut_camera_invite")',)
        outside = sum(code.count(site) for site in _OUTSIDE_THE_CHAIN)
        assert outside == len(_OUTSIDE_THE_CHAIN), outside
        assert code.count("_rw.protect_the_ask(") == 9 + outside

    def test_a_changed_stage_is_recorded(self):
        _rw.LAST_REWRITE_CAPTURE = _rw._blank_capture()
        note_stage("scrub_phrase_tics", "before text", "after text")
        stages = _rw.rewrite_capture()["stages"]
        assert len(stages) == 1 and stages[0]["stage"] == "scrub_phrase_tics"

    def test_an_unchanged_stage_is_not_recorded(self):
        """A record of every no-op would bury the one edit that matters in nine lines of noise."""
        _rw.LAST_REWRITE_CAPTURE = _rw._blank_capture()
        note_stage("scrub_phrase_tics", "same", "same")
        assert _rw.rewrite_capture()["stages"] == []

    def test_a_refusal_is_recorded_as_measured_and_zero(self):
        """`ask_protected` is declared blank, so a turn where nothing was refused reads as
        measured rather than as an absent key."""
        _rw.LAST_REWRITE_CAPTURE = _rw._blank_capture()
        assert _rw.rewrite_capture()["ask_protected"] == []
        protect_the_ask("Can't see it yet — show me again. [LOOK]", "Can't see it yet.", "guilty")
        refused = _rw.rewrite_capture()["ask_protected"]
        assert len(refused) == 1 and refused[0]["stage"] == "guilty"


class TestTheJ7CollisionIsResolvedBothWays:
    """WHERE THE BOARD #8 LINE ACTUALLY LOST ITS SECOND HALF, and it is not a stage — it is the
    seam between two correct mechanisms.

    J7 cuts an imperative camera invite because an invite that ships has to be one he can
    decline. `reduce_em_dash_density` normalises punctuation. Neither is wrong. But the em dash
    was what protected the clause — J7 only matches a STANDALONE sentence, and the punctuation
    pass turns "yet — show me again" into "yet. Show me again.", handing J7 a target it could
    not otherwise reach.

    A BLANKET GUARD HERE KILLS J7, and I shipped that version first before catching it: every
    invite J7 targets is an ask by construction, so protecting all of them retires the rule. The
    distinction is what the remainder is left SAYING — on a repair turn the ask is the only way
    forward; on an ordinary turn she has already given a read and the invite is an order
    appended to it.
    """

    def _shipped(self, line: str, is_repair: bool) -> str:
        from controller.coaching_keywords import cut_camera_invite, strip_camera_invocation

        cleaned, _ = strip_camera_invocation(line)
        cut = cut_camera_invite(cleaned)
        return protect_the_ask(cleaned, cut, "cut_camera_invite") if is_repair else cut

    def test_the_repair_keeps_its_ask(self):
        out = self._shipped("Can't see it yet. Show me again. [LOOK]", is_repair=True)
        assert "show me again" in out.lower(), out

    def test_j7_still_cuts_an_appended_order(self):
        """The half that would have been retired. She gave a read; the invite is an extra
        imperative on the end, which is exactly what J7 exists to remove."""
        out = self._shipped(
            "The bomber is cropped. Switch to straight leg. Show me how it's sitting. [LOOK]",
            is_repair=False,
        )
        assert "show me how" not in out.lower(), out
        assert "Switch to straight leg." in out

    def test_the_em_dash_form_was_never_reachable_by_j7(self):
        """Why this survived every previous look: with the em dash intact J7 does not match at
        all, so the defect only appears downstream of the punctuation pass."""
        from controller.coaching_keywords import cut_camera_invite, strip_camera_invocation

        cleaned, _ = strip_camera_invocation("Can't see it yet — show me again. [LOOK]")
        assert cut_camera_invite(cleaned) == cleaned

    def test_the_gate_is_keyed_on_w1s_state_not_a_second_reading(self):
        """A second private notion of "is this a repair" is how two spellings of one answer
        drift apart. It reads `may_claim_outfit`, which is already the answer."""
        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "may_claim_outfit as _may_claim" in code
        assert "_is_repair" in code
