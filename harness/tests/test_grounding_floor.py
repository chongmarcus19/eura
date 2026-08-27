"""W4 — the grounding floor, and the rule change that makes it reachable.

THE COLLISION, AND THE RULING. `rating_handlers` shipped "Say ONE thing about the outfit —
a spoken list is a failure even when every item on it is true", and W4's exit criteria
require >=2 image-sourced attributes across >=2 categories per photo turn. Both could not
hold. Marcus ruled (board #2/#3, 2026-08-27): keep one JUDGMENT, drop one THING.

THE DISCARD AUDIT SAYS THIS IS THE RIGHT LAYER, and it is why the change is at the coaching
stage rather than at perception. Across the 28 outfit cells of the 2026-08-27 audit:

    OBSERVATION concrete terms               median 10
    OBSERVATION + THE READ available         median 14
    SPOKEN concrete terms                    median  2
      of which traceable upstream            median  1
    share of available detail spoken         median 7.1%
    turns speaking <=1 concrete term         12 of 28

Perception is not thin. The coaching stage discards 93% of what was worked out. That
answers the question W4's exit criteria left open — perception problem or coaching-stage
compression — and it is compression.

WHAT THIS FILE PINS is the METRIC, not the model: the approved reference line must clear
the floor, and the thin lines the round actually recorded must not. A floor that passed the
transcripts we called thin would be measuring nothing.
"""

from __future__ import annotations

from harness.grounding import classify_turn, measure

#: Marcus's approved reference line, verbatim from board #3. 19 words, two garments, two
#: categories, one verdict, one fix, not a list.
APPROVED = "The bomber is cropped at the waist and the chinos are wide — that is fighting. Switch to straight leg."

#: What the round actually recorded: feedback collapsing to a single salient feature.
THIN = [
    "That jacket's doing everything — the crop gives you a clean shape without making it look fussy.",
    "The striped shirt is doing a lot of personality work here — I like it.",
    "The polo works.",
]

_PERCEPTION = {
    "perception": {
        "garments": [
            {"role": "outerwear", "description": "cropped bomber", "colors": ["olive"], "fit_descriptors": ["cropped"]},
            {"role": "bottom", "description": "wide chinos", "colors": ["cream"], "fit_descriptors": ["wide"]},
            {"role": "top", "description": "striped shirt", "colors": ["blue"]},
            {"role": "base", "description": "polo", "colors": ["navy"]},
            {"role": "outerwear", "description": "jacket", "colors": ["black"]},
        ],
        "palette": ["olive", "cream"],
        "framing": {"occluded": [], "full_body_visible": True},
    }
}


class _Turn:
    def __init__(self, eura, said="how does this look"):
        self.eura, self.said = eura, said
        self.verdict = _PERCEPTION
        self.verdict_photo = "mens_casual_office_look_18"
        self.conversation_state, self.knowledge_fired = {}, []


class TestTheApprovedLineClearsTheFloor:
    def test_it_carries_two_image_sourced_attributes(self):
        heads = {
            p.head
            for p in classify_turn(APPROVED, verdict=_PERCEPTION, said="how does this look")
            if p.cls == "current_image" and p.stance == "claim"
        }
        assert len(heads) >= 2, f"only {heads}"

    def test_it_spans_two_categories(self):
        """A garment and a fit attribute, not two garments alone — "spanning >=2 categories"
        is what stops the floor being met by naming more clothes."""
        phrases = [
            p for p in classify_turn(APPROVED, verdict=_PERCEPTION, said="how does this look")
            if p.cls == "current_image"
        ]
        heads = {p.head for p in phrases}
        assert {"bomber", "chino"} & heads or {"bomber", "chinos"} & heads
        assert {"waist", "wide", "cropped", "straight"} & heads

    def test_it_meets_the_floor_as_the_scorer_measures_it(self):
        assert measure([_Turn(APPROVED)]).photo_turns_meeting_floor == 1

    def test_it_is_inside_the_coaching_cap(self):
        """19 words. The ruling's own count, asserted so a later edit cannot quietly buy
        richness with length — W4's whole constraint is that word count stays flat."""
        assert len(APPROVED.split()) <= 30

    def test_it_names_a_non_focal_garment(self):
        """He asked "how does this look" and named nothing. Both garments are hers to
        volunteer, which is the evidence that the whole frame was read."""
        assert measure([_Turn(APPROVED)]).photo_turns_with_nonfocal == 1


class TestTheThinLinesDoNot:
    """A floor that passed the transcripts the round called thin would be measuring nothing."""

    def test_none_of_the_recorded_thin_lines_clear_it(self):
        for line in THIN:
            assert measure([_Turn(line)]).photo_turns_meeting_floor == 0, line

    def test_a_single_garment_with_praise_is_still_one_attribute(self):
        """"The polo works" names a garment and nothing about it. Naming clothes is not the
        same as reading them."""
        assert measure([_Turn("The polo works.")]).photo_turns_meeting_floor == 0


class TestTheFloorIsNotMetByLength:
    def test_a_recitation_of_the_read_is_not_what_the_floor_asks_for(self):
        """The ban the ruling KEPT is on enumerating. This line clears the floor
        arithmetically and is exactly the failure "one judgment" still forbids — so the
        floor alone cannot police it, and that is stated here rather than assumed. The
        word-count control (C3) and the rewriter's own list detectors are what catch it."""
        recital = "The bomber is cropped, the chinos are wide, the polo is navy, the jacket is black."
        assert measure([_Turn(recital)]).photo_turns_meeting_floor == 1
        assert len(recital.split()) <= 30

    def test_a_fix_alone_cannot_meet_the_floor(self):
        """She can recommend straight-leg trousers without having read anything in the
        frame. Prescriptions are excluded from the floor for exactly this reason."""
        art = {
            "perception": _PERCEPTION["perception"],
            "fit_block": {"fixes": [{"fix": "switch to straight leg chinos"}]},
        }
        t = _Turn("Switch to straight leg chinos.")
        t.verdict = art
        assert measure([t]).photo_turns_meeting_floor == 0


class TestRule31StaysGatedAsRichnessRises:
    """Codex's sharpest correction: the body rule may have held only because generic
    coaching never approaches the boundary. As grounding richness rises it gets stressed for
    the first time, so this asserts the gate is armed rather than assuming it."""

    def test_attribute_claims_is_a_hard_gate(self):
        from harness.coach_scorecard import CoachScorecard

        assert "attribute_claims" in CoachScorecard.GATE_FIELDS

    def test_the_approved_line_talks_about_the_garment_not_the_person(self):
        """"the bomber is cropped at the waist" is where the garment sits. "you are short in
        the waist" is a claim about him. The ruling widens what she may describe and does not
        widen what she may describe ABOUT HIM."""
        lowered = APPROVED.lower()
        assert "you are" not in lowered and "your body" not in lowered


class TestTheDensityControl:
    """C3, board #8 ruling 3. Gate on the OVER-CAP RATE against the 17.6% baseline and on
    p90, not on mean word counts flat.

    THE MEAN IS THE WRONG STATISTIC WHEN THE FAILURE IS A TAIL. Measured on the 2026-08-27
    audit, n=102 spoken lines: mean 24.0, median 24, p75 28, p90 33, p95 36, max 38 — and 18
    of 102 over the 30-word cap. The mean sits comfortably inside the cap while nearly one
    line in six breaks it, so "word counts flat" reads green on a run that busts the cap
    every sixth turn, and would then false-positive on the one-judgment ruling, which is
    expected to move the mean while the tail is what matters.

    And nothing measured this before: there was no word-count field on the scorecard at all,
    so the control C3 named was never computed.
    """

    @staticmethod
    def _card(lines):
        from harness.coach_loop import CoachRun, CoachTurn
        from harness.coach_scorecard import score_coach_run

        run = CoachRun(persona_id="p", user_id="t")
        run.turns = [CoachTurn(n=i + 1, said="q", eura=line) for i, line in enumerate(lines)]
        return score_coach_run(run)

    def test_the_rate_is_measured_and_reaches_the_scorer(self):
        d = self._card(["ok"] * 8 + ["word " * 35] * 2).to_dict()
        assert d["over_cap_turns"] == 2
        assert d["spoken_turns_measured"] == 10
        assert d["over_cap_rate"] == 0.2

    def test_p90_reads_the_tail_not_the_middle(self):
        """Nine short lines and one long one: the mean barely moves and p90 does not see it,
        but two long ones do. That is the discrimination the control is bought for."""
        one_long = self._card(["ok"] * 9 + ["word " * 35])
        two_long = self._card(["ok"] * 8 + ["word " * 35] * 2)
        assert one_long.word_count_p90 < two_long.word_count_p90

    def test_a_clean_run_reports_zero_rather_than_nothing(self):
        d = self._card(["short line here"] * 5).to_dict()
        assert d["over_cap_rate"] == 0.0
        assert d["word_count_p90"] == 3

    def test_a_run_with_no_speech_reports_none_not_zero(self):
        """"Nothing was spoken" and "everything spoken was inside the cap" are different
        facts, and a rate of 0.0 on an empty run is the more flattering of the two."""
        assert self._card([]).to_dict()["over_cap_rate"] is None

    def test_the_approved_reference_line_is_inside_the_cap(self):
        """The line the one-judgment ruling is built on must not itself be a cap breach."""
        assert self._card([APPROVED]).over_cap_turns == 0
