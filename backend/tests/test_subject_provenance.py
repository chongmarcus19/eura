"""A8 — whose photo is this, and why F11 could never have asked.

Five of five third-party photos were accepted as the user and none asked whose photo it was.
`_subject_lines` was the only thing that could have asked and it gated on `count >= 2`, so a
single-subject celebrity shot -- count 1 -- was structurally indistinguishable from his own
mirror selfie. The mechanism was never a threshold. There was no provenance concept at all.

MARCUS RULED THE GATE. Asking on `count == 1` is the literal reading of the exit criterion and
it fires on every ordinary rate-me photo, which is also count 1 -- so the fix would pass its own
criterion by making the product worse. The ask is gated on PROVENANCE, and `unknown` is treated
as the user, because a tripod shot of him and a candid of a stranger look identical to the model
and interrupting him in front of his own mirror is the worse error.

THREE THINGS SHE MUST NOT DO WITH A THIRD PARTY'S PHOTO, and the third is the one CD's review
found: never file their garments as HIS. Both wardrobe doors consult provenance -- the seen-item
ingest and the heard-item extractor -- because both were open.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest  # noqa: E402

from prompts.reasoner_advisor import _subject_lines  # noqa: E402
from services.reasoner.pipeline import _map_subjects  # noqa: E402


def _verdict(count=1, provenance="unknown"):
    return {
        "perception": {
            "subjects": {"count": count, "reading": "", "provenance": provenance},
            "garments": [{"role": "top", "description": "navy blazer"}],
        }
    }


class TestTheAskIsGatedOnProvenanceNotCount:
    def test_a_single_subject_third_party_photo_now_asks(self):
        """F11's whole class. count == 1, so nothing before this could reach it."""
        lines = _subject_lines(_verdict(1, "third_party"))
        assert lines, "a third-party photo still cannot trigger the ask"
        assert any("him or a reference" in l for l in lines)

    @pytest.mark.parametrize("provenance", ["unknown", "self"])
    def test_an_ordinary_rate_me_photo_never_asks(self, provenance):
        """THE CRITERION THAT STOPS THE FIX PASSING BY ASKING EVERYONE.

        Every ordinary rate-me photo is count 1. A count-based ask would fire on all of them,
        clear the >=80% bar on the third-party set, and put a clarifying question in front of
        the core coaching turn for every user.
        """
        assert _subject_lines(_verdict(1, provenance)) == []

    def test_the_multi_subject_line_is_unchanged(self):
        """P9's ruling still holds on its own case; A8 sits beside it, not on top of it."""
        lines = _subject_lines(_verdict(2, "unknown"))
        assert lines and "2 PEOPLE" in lines[0]

    def test_she_asks_rather_than_refuses(self):
        """The reference-photo use case is the point of the feature. Showing her a style he
        likes is a thing to encourage, so the line asks and keeps analysing."""
        joined = " ".join(_subject_lines(_verdict(1, "third_party"))).lower()
        assert "read the look as you normally would" in joined
        assert "do not refuse" in joined


class TestTheParserRefusesToGuess:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ({"count": 1}, "unknown"),
            ({"count": 1, "provenance": "self"}, "self"),
            ({"count": 1, "provenance": "third_party"}, "third_party"),
            ({"count": 1, "provenance": "SELF"}, "self"),
            ({"count": 1, "provenance": "maybe"}, "unknown"),
            ({"count": 1, "provenance": None}, "unknown"),
            (None, "unknown"),
        ],
    )
    def test_only_the_two_actionable_values_survive(self, raw, expected):
        assert _map_subjects(raw).provenance == expected

    def test_the_default_is_unknown_and_that_is_load_bearing(self):
        from services.reasoner.schema import Subjects

        assert Subjects().provenance == "unknown", "a default of third_party would ask every user whose photo it is"


class TestNeitherWardrobeDoorTakesAThirdPartysClothes:
    """CD's review found criterion 4 watching the wrong path, and the premise it rested on was
    wrong in the direction of under-fixing.

    The review said the image ingestion hook is a stub so the image path cannot write. It is
    LIVE -- `hume.py:handle_binary` at :310, invoked from the websocket loop at :1341,
    delegating to `closet_ingest`. And `conversational_entries` does not exist: added by
    migration 027 and DROPPED by 049, so a fixture asserting zero rows in it would have passed
    against a table that is not there while the open door leaked.

    A third correction, found here: the heard extractor reads `user_input` ONLY, never her
    reply. So the vector is not her describing a stranger's clothes -- it is HIM doing it. "I
    love this jacket" over a celebrity shot files a jacket he has never owned.
    """

    def _controller(self, provenance):
        from controller.eura_controller import EuraController

        probe = types.SimpleNamespace(state=types.SimpleNamespace(get_verdict=lambda: _verdict(1, provenance)))
        return EuraController._subject_is_third_party(probe)

    def test_a_third_party_turn_refuses_the_heard_extractor(self):
        assert self._controller("third_party") is True

    @pytest.mark.parametrize("provenance", ["unknown", "self"])
    def test_an_ordinary_turn_still_files_what_he_says(self, provenance):
        """Permissive on unknown, matching the ruling. Refusing here would quietly stop the
        wardrobe model learning from ordinary conversation."""
        assert self._controller(provenance) is False

    def test_a_broken_verdict_does_not_block_the_wardrobe(self):
        from controller.eura_controller import EuraController

        probe = types.SimpleNamespace(state=types.SimpleNamespace(get_verdict=lambda: "not-a-dict"))
        assert EuraController._subject_is_third_party(probe) is False

    def test_the_image_door_consults_provenance_too(self):
        """Source-level: the seen-item ingest is the OTHER open door, and a seen item outranks
        a heard one and decays more slowly, so it is the more expensive contamination."""
        src = (Path(__file__).parent.parent / "controller" / "closet_ingest.py").read_text()
        assert "third_party" in src, (
            "the closet ingest no longer checks provenance, so a celebrity shot becomes a garment she believes he owns"
        )
        assert "subject_is_not_the_user" in src

    def test_the_transcript_door_consults_provenance_too(self):
        src = (Path(__file__).parent.parent / "controller" / "eura_controller.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "_subject_is_third_party()" in code
        assert code.index("_subject_is_third_party()") < code.index("extract_and_save_entries("), (
            "the guard must be consulted before the extractor is scheduled, not after"
        )
