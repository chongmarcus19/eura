"""K12 — the focused fit call: the contract, the flag, and the rungs that were measured.

The rubric here is not a design choice, it is a measurement. Every rung was validated before it was
shipped, and the numbers are in the config comment. These tests exist so a later edit to the rubric
cannot quietly change the question that produced them.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import services.reasoner.config as cfg  # noqa: E402
from services.reasoner.prompts import (  # noqa: E402
    FIT_READ_DIMENSIONS,
    FIT_READ_ROLES,
    FIT_READ_SYSTEM,
    build_fit_read_prompt,
)


@pytest.fixture(autouse=True)
def _restore():
    yield
    os.environ.pop("EURA_K1_FOCUSED_FIT", None)
    importlib.reload(cfg)


def test_the_flag_defaults_off():
    """RETIRED 2026-09-03, Marcus's call: the fit stage is no longer relevant to the reasoning
    layer. Nothing on the shipping path consumed its output, so default-off costs no coaching
    quality and drops a gpt-4o-mini vision call from every photo turn."""
    os.environ.pop("EURA_K1_FOCUSED_FIT", None)
    importlib.reload(cfg)
    assert cfg.EURA_K1_FOCUSED_FIT is False


def test_the_flag_can_still_be_turned_back_on():
    """The stage is retired by default, not deleted — a probe or a repro run can still get the old
    topology back with one env var."""
    os.environ["EURA_K1_FOCUSED_FIT"] = "1"
    importlib.reload(cfg)
    assert cfg.EURA_K1_FOCUSED_FIT is True


def test_every_dimension_ends_in_an_unseen_rung():
    """K1 showed the model takes an explicit not-visible option when offered and guesses when it is
    not. A dimension without one forces a claim about a region the frame may not contain."""
    for dim, rungs in FIT_READ_DIMENSIONS.items():
        assert rungs[-1][0].endswith("unseen"), dim


def test_every_rung_carries_a_physical_criterion():
    """A closed list with unlabelled rungs is the asymmetry J0.5 diagnosed: names against a vague
    definition land on whatever costs nothing."""
    for dim, rungs in FIT_READ_DIMENSIONS.items():
        for name, gloss in rungs:
            assert len(gloss) > 15, (dim, name)


def test_the_hem_rungs_are_the_ones_that_were_measured():
    """Carried verbatim from the probe that measured 0.90 standalone and 0.96 in the focused call.
    Changing a spelling here silently invalidates both numbers."""
    assert [n for n, _ in FIT_READ_DIMENSIONS["hem"]] == [
        "hem clear",
        "hem touches",
        "hem breaks",
        "hem stacks",
        "hem unseen",
    ]


def test_footwear_has_no_fit_dimensions():
    """Fit is not assessable on a shoe from a full-body frame, and inventing a rung for it would be
    exactly the guess this design removes."""
    assert "footwear" not in FIT_READ_ROLES


def test_the_prompt_asks_for_nothing_but_fit():
    """The whole finding is that everything else in the call is what took the same question from
    0.96 to 0.80. A style, occasion or colour question here would undo it."""
    p = build_fit_read_prompt().lower()
    for forbidden in ("occasion", "taste", "aesthetic", "colour", "color", "style", "brand"):
        assert forbidden not in p, forbidden
    assert "not judging" in FIT_READ_SYSTEM.lower()


def test_the_prompt_names_every_role_and_dimension():
    p = build_fit_read_prompt()
    for role, dims in FIT_READ_ROLES.items():
        assert role in p
        for d in dims:
            for name, _ in FIT_READ_DIMENSIONS[d]:
                assert name in p, name


def test_the_prompt_declares_its_json_shape():
    p = build_fit_read_prompt()
    shape = json.dumps({r: {d: "<one rung>" for d in ds} for r, ds in FIT_READ_ROLES.items()})
    assert shape in p


def test_the_phase_is_registered_and_pinned_to_the_shipped_model():
    """gpt-4o-mini matched gpt-4o on agreement (0.97 vs 0.96) at half the latency. The cost is NOT
    the reason: mini bills 30,429 prompt tokens against 4o's 2,028 for the same image, so it is 24%
    cheaper rather than the 16x its per-token price suggests."""
    from services.reasoner import phases
    from services.reasoner.schema import PhaseName

    assert phases.FIT_READ_MODEL == "gpt-4o-mini"
    assert "fit_read" in PhaseName.__args__


def test_the_phase_never_raises_on_an_unparseable_response(monkeypatch):
    """Additive channel: a failure here degrades the read to what it was before this existed."""
    import asyncio

    from services.reasoner import phases

    async def _junk(system, user, image, model):
        return "not json at all", 1, 1, 0, 0

    monkeypatch.setattr(phases, "_verdict_via_openai", _junk)
    parsed, run = asyncio.run(phases.run_fit_read(b"x"))
    assert parsed == {}
    assert run.phase == "fit_read"


# ------------------------------------------------- failure tolerance, found by default-ON


def test_the_phase_never_raises_on_a_transport_failure(monkeypatch):
    """THE HALF THAT WAS MISSING, and it was latent until the flag defaulted on. The first version
    wrapped only the JSON parse, so a 400, a timeout or a rate limit on this call would take down
    the whole turn -- an additive channel failing the thing it was added beside. Thirteen existing
    reasoner tests caught it by feeding run_ab a fake image and getting a real 400 back."""
    import asyncio

    from services.reasoner import phases

    async def _boom(system, user, image, model):
        raise RuntimeError("429 rate limited")

    monkeypatch.setattr(phases, "_verdict_via_openai", _boom)
    parsed, run = asyncio.run(phases.run_fit_read(b"\xff\xd8\xff" + b"0" * 200))
    assert parsed == {}
    assert run.phase == "fit_read"


def test_a_non_image_is_not_sent_at_all():
    """The provider rejects it either way; this only decides whether the round trip is paid for."""
    import asyncio

    from services.reasoner import phases

    parsed, run = asyncio.run(phases.run_fit_read(b"fake"))
    assert parsed == {}
    assert run.latency_ms == 0, "a non-image cost a network round trip"


@pytest.mark.parametrize(
    "blob,expected",
    [
        (b"\xff\xd8\xff" + b"0" * 100, True),
        (b"\x89PNG\r\n\x1a\n" + b"0" * 100, True),
        (b"RIFF" + b"0000" + b"WEBP" + b"0" * 100, True),
        (b"fake", False),
        (b"", False),
        (b"\xff\xd8\xff", False),  # right magic, too short to be a photo
    ],
)
def test_the_image_guard_is_not_media_type(blob, expected):
    """_media_type DEFAULTS to jpeg for anything unrecognised, which is right for a caller that
    already knows it holds an image and wrong for one deciding whether to send it."""
    from services.reasoner.phases import _looks_like_an_image

    assert _looks_like_an_image(blob) is expected


# ------------------------------------------------- render_fit_read_block (board #187 wiring)


def test_the_block_is_empty_when_there_is_no_fit_data():
    """An absent or failed fit call must render NOTHING, not a placeholder. A "(none)" line invites
    the coaching model to remark on the absence, which is the same reasoning render_advisor_block
    already applies to its own empty sections."""
    from services.reasoner.prompts import render_fit_read_block

    for empty in (None, {}, {"top": {}}, "not a dict"):
        assert render_fit_read_block(empty) == ""


def test_unseen_rungs_are_filtered_out_of_the_block():
    """`sleeve unseen` is a correct answer and it is NOT an observation about how the garment sits.
    Handing it to THE READ as one would invite a judgement about a region nobody saw -- the exact
    defect the visibility contract exists to prevent."""
    from services.reasoner.prompts import render_fit_read_block

    block = render_fit_read_block(
        {"top": {"shoulder": "shoulder seam on", "sleeve": "sleeve unseen", "chest": "chest unseen"}}
    )
    assert "shoulder seam on" in block
    assert "unseen" not in block


def test_a_role_with_only_unseen_rungs_is_dropped_entirely():
    from services.reasoner.prompts import render_fit_read_block

    block = render_fit_read_block(
        {
            "bottom": {"hem": "hem stacks"},
            "outerwear": {"shoulder": "shoulder unseen", "chest": "chest unseen"},
        }
    )
    assert "bottom" in block
    assert "outerwear" not in block


def test_the_block_tells_the_read_these_are_observations_not_verdicts():
    """The whole point of handing rungs downstream is that a rung is a FACT. A block that reads as a
    verdict would be a second opinion competing with THE READ's own."""
    from services.reasoner.prompts import render_fit_read_block

    block = render_fit_read_block({"bottom": {"hem": "hem stacks"}})
    assert "OBSERVATIONS, not verdicts" in block
    assert "Do not contradict them" in block
