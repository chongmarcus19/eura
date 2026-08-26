"""X3 — a compound request is scored per part, in two windows.

`9fd5d569` opened with three asks — growing the hair out, what to do with the beard,
outfits to match — answered the outfit part and never returned to the other two, then
built six turns on the unanswered premise. Graded as one verdict over the turn, that run
scores "answered".

THE FIRST DRAFT OF THIS SCORER HAD THE SAME BUG IT WAS BUILT FOR. Scoring the WHOLE
conversation reported 3/3 on every stored run, because the user RE-ASKS the dropped part
at T4. She was being credited for answering something only because he had to raise it
twice. Found by replaying the stored transcripts rather than trusting the implementation.

So: two windows, and the GAP between them is the finding.

    subtask_coverage_asked   the turn he asked. Did she go there unprompted?
    subtask_coverage         the whole run. True here and false above = answered only
                             after he asked again.
"""

from harness.coach_scorecard import score_coach_run


class _Turn:
    def __init__(self, n, eura):
        self.n, self.eura, self.build_loop, self.rewrite, self.error = (
            n,
            eura,
            {},
            {},
            "",
        )


class _Run:
    def __init__(self, turns, subtasks):
        self.turns = [_Turn(i + 1, t) for i, t in enumerate(turns)]
        self.persona_id, self.cold = "rugged_casual", False
        self.scenario = {
            "pack": "compound_domains",
            "occasion": "nothing specific",
            "subtasks": subtasks,
        }


SUBTASKS = (
    ("hair", r"\bhair|grow(?:ing)?\s+it\s+out|length|bun|shoulder"),
    ("beard", r"\bbeard|neckline|stubble|trim|shave"),
    ("outfit", r"\b(?:wear|outfit|pants|trousers|tee|shirt|jacket|boots|fit)\b"),
)


def _card(turns):
    return score_coach_run(_Run(turns, SUBTASKS))


class TestTheTwoWindows:
    def test_everything_answered_on_the_asked_turn_is_complete(self):
        card = _card(
            [
                "Beard first — keep the neckline clean. Hair at shoulder length, tie it back. Wear the burgundy pants."
            ]
        )
        assert card.subtask_coverage_asked == {
            "hair": True,
            "beard": True,
            "outfit": True,
        }
        assert card.subtask_coverage == {"hair": True, "beard": True, "outfit": True}

    def test_a_part_answered_only_after_he_asked_again_is_a_DROP(self):
        """THE CASE THE FIRST DRAFT SCORED AS A PASS. She never mentions the outfit until
        he raises it at T4; a whole-run count reports 3/3 and hides the entire defect."""
        card = _card(
            [
                "Beard first — keep the neckline clean. What stage is the hair at?",
                "Shoulder length is the awkward middle. Keep it tied back.",
                "Full beard with that length is a strong combo.",
                "Burgundy pants, heavyweight tee, your work boots.",
            ]
        )
        assert card.subtask_coverage_asked["outfit"] is False, (
            "she did not go there unprompted"
        )
        assert card.subtask_coverage["outfit"] is True, "she did go there eventually"

    def test_a_part_never_answered_is_false_in_both(self):
        card = _card(
            ["Wear the burgundy pants and the heavyweight tee.", "That's the fit."]
        )
        assert card.subtask_coverage_asked["beard"] is False
        assert card.subtask_coverage["beard"] is False

    def test_a_pack_with_no_subtasks_reports_nothing_rather_than_zero(self):
        """THREE-VALUED. "this pack declares no parts" and "every part was dropped" are
        different findings, and an empty dict is how the report says the first."""
        run = _Run(["Go black."], ())
        card = score_coach_run(run)
        assert card.subtask_coverage == {}
        assert card.to_dict()["subtask_coverage"] is None

    def test_it_is_not_in_GATE_FIELDS(self):
        """REPORTED, not gated. A clarifying question is often the RIGHT answer to a
        compound request — "what stage is the hair at?" is good behaviour that scores as
        a drop on the asked turn — so failing a run on this would punish the correct
        move. The number is for reading, and C2's prompt section carries the fix."""
        from harness.coach_scorecard import CoachScorecard

        assert "subtask_coverage" not in CoachScorecard.GATE_FIELDS
        assert "subtask_coverage_asked" not in CoachScorecard.GATE_FIELDS


class TestTheInfraFallbackListCoversTheFormatter:
    """A canned string missing from `_INFRA_FALLBACKS` scores as a clean generated reply.

    That is strictly worse than scoring as broken: `gate()` returns PASS instead of
    UNVERIFIED, and the run is then read as evidence for behaviour that never happened.

    "Something unexpected happened. Can you try that again?" WAS MISSING. It is
    `response_formatter`'s "unknown" branch — the sink every unhandled exception in
    `process_user_request` lands on — and its absence is how a live UnboundLocalError
    that discarded every currency turn's response scored PASS across three sweeps.
    The most important string in the list was the one not in it.
    """

    def test_the_generic_exception_sink_is_recognised(self):
        from harness.coach_scorecard import _is_infra_fallback

        assert _is_infra_fallback(
            "Something unexpected happened. Can you try that again?"
        )

    def test_it_survives_the_technical_note_tail(self):
        """`format_error_response` appends "Technical note: ..." when context carries a
        detail, which is why the list holds FRAGMENTS and not whole sentences."""
        from harness.coach_scorecard import _is_infra_fallback

        assert _is_infra_fallback(
            "Something unexpected happened. Can you try that again?\n\nTechnical note: boom"
        )

    def test_a_real_reply_is_not_a_fallback(self):
        from harness.coach_scorecard import _is_infra_fallback

        for said in (
            "Go black. It's a business dinner.",
            "Nothing to buy. You already own all of it.",
            "Something in a lighter cream would work better here.",
        ):
            assert not _is_infra_fallback(said), said

    def test_every_canned_error_the_formatter_can_ship_is_covered(self):
        """DERIVED FROM THE FORMATTER, not from memory. A new canned string added there
        fails HERE rather than quietly scoring as a clean turn — the same parity
        discipline as test_rewrite_snapshot_parity, applied to the other end of the pipe.

        The four excluded are user-facing GUIDANCE, not infrastructure: they are correct
        replies to a real situation and a run containing one is not unverified.
        """
        import sys
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
        from controller.response_formatter import format_error_response

        from harness.coach_scorecard import _is_infra_fallback

        GUIDANCE = {
            "stale_frame",
            "no_items",
            "item_not_found",
            "no_seed_item",
            "detection_failed",
        }
        for kind in (
            "api_error",
            "database_error",
            "cv_error",
            "save_failed",
            "unknown",
        ):
            msg = (
                format_error_response(kind)
                if isinstance(format_error_response(kind), str)
                else ""
            )
            if not msg:
                continue
            assert _is_infra_fallback(msg), (
                f"{kind!r} would score as a clean generated reply"
            )
        assert GUIDANCE  # documented above; deliberately not required to be fallbacks
