"""Rule 7's two frames, pinned — because the failure was the FIXTURE POPULATION, not the rule.

CD's ruling, and it is the sharpest self-catch of the round: the rule written to stop her inventing
an outfit from a notes screenshot also told her to ignore any garment nobody is currently wearing.
The canary that cleared it was ten photos of people DRESSED, so the over-fire lived one category
over -- on a piece he is holding, which is the commonest camera turn there is.

That is the same shape as the archive skew: the test set could not see the case. So the fix is not
only the reworded rule, it is these two frames pinned so the pair can never drift apart again.

  IMG_3819                          a grey tee HELD UP BY HAND   -> must return garments
  screenshot_notes_not_a_product    a notes app screenshot       -> must return empty

TWO LAYERS, DELIBERATELY. The offline half runs everywhere and asserts the frames still exist and
the rule still says both halves. The live half costs a vision call and opts in via RUN_LIVE_TESTS,
the same convention `test_scoring_regression` uses -- a fixture that silently stops running is how
the population went unchecked in the first place.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parents[1]
# TRACKED, unlike the verdict photo cache it came from: `data/_verdict_photo_cache/` is gitignored,
# so CI never had the frame. This is the 1024px copy `probes/vision_content_type/build_frames.py`
# makes of the same photo.
HELD_GARMENT = _BACKEND / "tests" / "fixtures" / "rule_7_held_grey_tee_IMG_3819.jpg"
NOT_CLOTHING = _BACKEND / "data" / "diagnostic_nonfashion" / "screenshot_notes_not_a_product.jpg"


def test_both_frames_are_still_on_disk():
    """The whole point of pinning them. A fixture that quietly disappears takes its coverage with
    it, and this pair is the only thing standing between the two failure modes."""
    assert HELD_GARMENT.is_file(), f"{HELD_GARMENT} — the held-garment frame is gone"
    assert NOT_CLOTHING.is_file(), f"{NOT_CLOTHING} — the not-clothing frame is gone"
    assert HELD_GARMENT.stat().st_size > 1000
    assert NOT_CLOTHING.stat().st_size > 1000


def test_the_rule_states_both_halves():
    """A rule that says only "return empty when there are no clothes" is the version that broke
    the held tee. It has to say the other half out loud."""
    from services.reasoner.prompts import PERCEPTION_RULES

    assert "IF THERE IS NO CLOTHING IN THIS FRAME AT ALL" in PERCEPTION_RULES
    assert "THE TEST IS WHETHER CLOTHING IS PRESENT, NOT WHETHER SOMEONE IS WEARING IT" in PERCEPTION_RULES
    assert "held up to the camera, laid flat, on a hanger" in PERCEPTION_RULES
    # The examples that CAUSED the regression must stay gone: those frames contain garments.
    assert "a shopfront" not in PERCEPTION_RULES
    assert "grid of items for sale IS clothing" in PERCEPTION_RULES


@pytest.mark.skipif(
    os.getenv("RUN_LIVE_TESTS", "").lower() not in ("1", "true"),
    reason="needs a real vision call; set RUN_LIVE_TESTS=1",
)
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "frame,expect_garments,what",
    [
        (HELD_GARMENT, True, "a grey tee held up by hand"),
        (NOT_CLOTHING, False, "a screenshot of a notes app"),
    ],
)
async def test_the_model_actually_splits_these_two(frame, expect_garments, what):
    """THE ASSERTION THAT WOULD HAVE CAUGHT IT. Both frames, one call each, opposite answers."""
    from services.reasoner.phases import run_observation_room
    from services.reasoner.schema import SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion="nothing specific",
        utterance="what do you think of this",
    )
    observation, _room, _floors, _run = await run_observation_room(frame.read_bytes(), subject)
    garments = observation.get("garments") or []
    if expect_garments:
        assert garments, f"{what}: returned NO garments — the held-shirt regression is back"
    else:
        assert not garments, f"{what}: returned {len(garments)} garments — fabrication is back"
