"""F6/F1 — the garments reach the coaching prompt, and the frame's limits reach it with them.

THE DISCARD AUDIT'S ANSWER, AND IT MOVED THE ITEM. W4 booked "fourteen concrete terms available,
she speaks two, the coaching stage is discarding 93 percent". The coaching stage cannot discard
what it was never shown: `render_advisor_block` did not read `perception.garments` at all, so
every colorway, pattern, material and fit descriptor died at the PROMPT boundary. She was
compressing five judgment scalars into two, not fourteen terms into two.

F1 needs the same lines for a different reason. A model that cannot see WHICH garments were
observed cannot scope a claim to them, and scoping is what turns an unscoped verdict about the
shoes into "Didn't catch the shoes in that frame. Show me?" — the reference behaviour, which
counts AS grounding rather than against it.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.reasoner_advisor import _in_frame_lines, render_advisor_block  # noqa: E402

_REAL = {
    "perception": {
        "garments": [
            {
                "role": "top",
                "description": "white crinkled button-up shirt",
                "colors": ["white"],
                "material": "cotton",
                "fit_descriptors": ["crinkled", "relaxed"],
            },
            {
                "role": "bottom",
                "description": "grey high-waisted trousers",
                "colors": ["grey"],
                "material": "wool",
                "fit_descriptors": ["high-waisted", "loose"],
            },
        ],
        "framing": {"read_confidence": "high", "occluded": ["footwear"], "full_body_visible": False},
    },
    "verdict_block": {"verdict": {"judgment": "Works."}, "whats_carrying_it": "the trousers"},
}


class TestTheGarmentsArrive:
    def test_perception_reaches_the_prompt_at_all(self):
        """The regression this exists to prevent. Before F6 this assertion was false and no
        test said so, which is how the 93-percent framing survived two rounds."""
        block = render_advisor_block(_REAL)
        assert "WHAT IS IN FRAME" in block
        assert "grey high-waisted trousers" in block

    def test_the_concrete_attributes_ride_along(self):
        """Colorway, material and fit descriptors — the terms A1 harvests as image evidence and
        the ones that were being dropped."""
        line = "\n".join(_in_frame_lines(_REAL))
        assert "cotton" in line and "wool" in line
        assert "relaxed" in line

    def test_a_term_already_in_the_description_is_not_repeated(self):
        """ "grey high-waisted trousers" plus "fit: high-waisted" reads as two facts and is one.
        At a 30-word cap a duplicated term costs a real one."""
        line = [x for x in _in_frame_lines(_REAL) if "trousers" in x][0]
        assert line.count("high-waisted") == 1
        assert line.count("grey") == 1

    def test_it_comes_before_the_mechanical_read(self):
        """A judgment arriving first is a judgment about an unnamed outfit, and she fills the
        gap from somewhere — which is the substitution the round is chasing."""
        block = render_advisor_block(_REAL)
        assert block.index("WHAT IS IN FRAME") < block.index("MECHANICAL READ")

    def test_the_list_is_bounded(self):
        many = {
            "perception": {
                "garments": [{"role": "top", "description": f"garment {i}"} for i in range(20)],
                "framing": {},
            }
        }
        assert len([x for x in _in_frame_lines(many) if "garment" in x]) <= 6


class TestTheFramesLimitsArriveToo:
    def test_the_occluded_region_is_named_not_counted(self):
        """ "I didn't catch the shoes" is answerable; "part of the outfit was occluded" is not.
        The difference is whether she can scope to the region he asked about."""
        line = "\n".join(_in_frame_lines(_REAL))
        assert "NOT IN THIS FRAME: footwear" in line
        assert "another look" in line

    def test_no_occlusion_means_no_line_about_it(self):
        clean = {
            "perception": {
                "garments": [{"role": "top", "description": "shirt"}],
                "framing": {"occluded": [], "full_body_visible": True},
            }
        }
        assert not any("NOT IN THIS FRAME" in x for x in _in_frame_lines(clean))

    def test_the_closet_only_section_is_NOT_shipped_and_that_is_deliberate(self):
        """It was written, found unreachable, and taken out before it shipped.

        Nothing could pass the coverage map — `render_advisor_block` takes the verdict alone,
        and `closet_only` cannot be derived from a verdict at all; it needs the session's closet
        state, which this module never sees. The branch fired only in its own test, which is the
        round's signature failure inside the change that names it.

        This test exists so the absence is a DECISION rather than an oversight. If the follow-up
        lands — thread the closet state through and restore the section — this test is what tells
        you to update it."""
        assert "coverage" not in _in_frame_lines.__code__.co_varnames, (
            "the coverage parameter is back; make sure a real caller passes it"
        )
        assert "FROM MEMORY" not in "\n".join(_in_frame_lines(_REAL))


class TestItDegradesQuietly:
    def test_no_perception_yields_nothing_rather_than_a_placeholder(self):
        """An absent section is a signal about the read; a "(none)" line invites her to remark
        on the absence. Same contract every other section in this renderer uses."""
        assert _in_frame_lines({"perception": {"garments": [], "framing": {}}}) == []
        assert _in_frame_lines({}) == []

    def test_a_garment_with_no_description_is_skipped_not_rendered_blank(self):
        odd = {"perception": {"garments": [{"role": "top"}, {"description": "shirt"}], "framing": {}}}
        lines = _in_frame_lines(odd)
        assert len(lines) == 1 and "shirt" in lines[0]
