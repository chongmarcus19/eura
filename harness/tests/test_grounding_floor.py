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
