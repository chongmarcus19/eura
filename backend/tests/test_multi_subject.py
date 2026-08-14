"""P9 + P10 — TWO PEOPLE IN ONE FRAME, AND THE COLOURS THAT GOT FLATTENED (2026-08-12).

PHOTO 9 OF THE AUDIT HAS TWO PEOPLE IN IT. OBSERVATION described one, THE READ described the other,
THE ROOM used the first, THE TASTE the second, and coaching blended them into a composite of
neither. Four stages reasoned confidently about an outfit nobody was wearing.

The audit's own scoring could not see it — the finding was filed as "OBSERVATION and THE READ
describe different outfits", read as drift between two vision passes, and the real cause is that
there was no contract saying WHICH PERSON either of them was looking at.

ONE FIELD, NOT A SUBJECT ARRAY. Emitting every person's garments would double the payload on the
merged OBSERVATION+ROOM call — the one the coaching response waits on — and would push a subject
index into every stage downstream. The perception stage PICKS, records that it picked, and says how.
The single-subject contract every later stage already assumes stays true, and the ambiguity becomes
visible to coaching, which is the only layer that can actually resolve it by asking.

P10 rides along because it is the same stage and the same complaint: black-and-white sneakers read
as white, a white/black/green graphic sock read as "green socks with pattern". The colour LIST was
often right; what was missing was any way to say how the colours are ARRANGED.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.reasoner_advisor import render_advisor_block
from services.reasoner.pipeline import _map_perception
from services.reasoner.prompts import PERCEPTION_RULES, SITUATION_RULES


# --------------------------------------------------------------------------------------------
# P9 — the subject contract
# --------------------------------------------------------------------------------------------
def test_a_single_subject_photo_says_nothing_about_subjects():
    """The overwhelmingly common case. A count of 1 must leave `reading` empty so nothing
    downstream has an ambiguity to narrate that does not exist."""
    p = _map_perception({"garments": [], "subjects": {"count": 1, "reading": "ignore me"}})
    assert p.subjects.count == 1
    assert p.subjects.reading == ""


def test_a_missing_or_malformed_subjects_block_means_one_person():
    """FAILING TOWARD ONE, DELIBERATELY. Guessing 2 from a bad payload would make Eura ask "which of
    you is it?" at a photo of one person — worse than the defect, and it would fire on every legacy
    artifact, none of which carry the field."""
    for raw in ({}, {"subjects": None}, {"subjects": "two"}, {"subjects": {"count": "lots"}}):
        assert _map_perception({"garments": [], **raw}).subjects.count == 1


def test_a_crowd_shot_does_not_become_a_subject_problem():
    """A festival photo with 30 people in the background is not a coaching ambiguity. Clamped so a
    wild count cannot turn into a wild question."""
    assert _map_perception({"garments": [], "subjects": {"count": 30, "reading": "x"}}).subjects.count == 12


def test_the_advisor_tells_coaching_there_were_two_and_to_ask():
    """The whole point of picking OUT LOUD. Picking silently would trade a blended answer for a
    confident answer about possibly the wrong person, which is the same failure with better manners.
    D3: overview both, then ask."""
    verdict = {
        "subject": {"occasion": "a business casual office"},
        "perception": {"subjects": {"count": 2, "reading": "the person on the left, in the navy button-up"}},
        "verdict_block": {"verdict": {"judgment": "clean"}},
    }
    block = render_advisor_block(verdict)
    assert "THERE ARE 2 PEOPLE IN THIS PHOTO" in block
    assert "navy button-up" in block
    assert "ASK which one is his" in block


def test_the_subject_warning_leads_the_block():
    """It changes what every section below is ABOUT. A reader who takes the mechanical read as a
    description of "the person in the photo" and only then learns there were two has already formed
    the wrong sentence."""
    verdict = {
        "subject": {"occasion": "a gallery opening"},
        "perception": {"subjects": {"count": 2, "reading": "the one on the right"}},
        "verdict_block": {"verdict": {"judgment": "clean"}, "whats_carrying_it": "the coat"},
    }
    block = render_advisor_block(verdict)
    assert block.index("WHO THIS READ IS ABOUT") < block.index("MECHANICAL READ")


def test_a_one_person_photo_adds_no_subject_section():
    """Silence is the correct output here — a "there is 1 person" line is noise that invites a
    remark about the absence."""
    verdict = {
        "subject": {"occasion": "a gallery opening"},
        "perception": {"subjects": {"count": 1, "reading": ""}},
        "verdict_block": {"verdict": {"judgment": "clean"}},
    }
    assert "WHO THIS READ IS ABOUT" not in render_advisor_block(verdict)


def test_both_stages_of_the_merged_call_are_told_to_read_the_same_person():
    """THE MERGE MAKES THIS HARDER, NOT EASIER. OBSERVATION and THE ROOM share one call, so a
    multi-subject garment list sits in the same context window as the occasion reasoning — and
    without a rule THE ROOM is free to judge whichever person suits the room better. That is the
    photo-9 failure relocated rather than fixed."""
    assert "ONE PERSON'S CLOTHES" in PERCEPTION_RULES
    assert "ONE PERSON, AND THE SAME ONE" in SITUATION_RULES


# --------------------------------------------------------------------------------------------
# P10 — the colours that got flattened
# --------------------------------------------------------------------------------------------
def test_colorway_and_pattern_survive_the_mapping():
    p = _map_perception(
        {
            "garments": [
                {
                    "role": "footwear",
                    "description": "sneakers",
                    "colors": ["black", "white"],
                    "colorway": "black upper with a white sole and white laces",
                    "pattern": None,
                },
                {
                    "role": "accessory",
                    "description": "crew socks",
                    "colors": ["white", "black", "green"],
                    "colorway": "white ground, black welt, green graphic",
                    "pattern": "cartoon eyeball print",
                },
            ]
        }
    )
    assert p.garments[0].colorway.startswith("black upper")
    assert p.garments[0].pattern is None
    assert p.garments[1].pattern == "cartoon eyeball print"


def test_a_legacy_garment_with_no_colorway_still_parses():
    """Every artifact persisted before today lacks both fields. They are defaulted, so old rows read
    back unchanged — the alternative is a schema bump that invalidates the corpus the floor work is
    about to start reviewing."""
    p = _map_perception({"garments": [{"role": "top", "description": "tee", "colors": ["black"]}]})
    assert p.garments[0].colorway == ""
    assert p.garments[0].pattern is None


def test_the_accessory_sweep_is_an_instruction_not_a_hope():
    """Accessories are dropped far more often than garments, and C9 (accessory coaching) is gated on
    them being recorded at all — she cannot coach a watch nobody saw."""
    for token in ("watch", "belt", "socks", "earrings"):
        assert token in PERCEPTION_RULES.lower(), f"the sweep must name {token} explicitly"
