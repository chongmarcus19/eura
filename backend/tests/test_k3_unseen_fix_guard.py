"""K3 — the visibility contract's missing half, and the ask that replaces it.

WHAT WAS ACTUALLY WRONG. `drop_unseen_breaks` guards `verdict.breaks` and
`sanitise_unseen_situation` guards the situation, and between them the visibility contract was
taken to be closed. It was not: `fit_block.fixes` was never guarded, and THE FIX IS THE THING THAT
GETS VOICED -- `render_advisor_block` renders "fixes, RANKED by the brain (voice ONE)" and
CHOOSE_RULE says "Voice ONE fix". The block could say, six lines apart, "NOT IN THIS FRAME:
footwear. Do not judge it" and "voice ONE: switch to dress shoes".

WHAT THE MEASUREMENT SAID, and it is why the guard is defence-in-depth rather than a behaviour fix:
on a cell carrying that exact contradiction, the model did NOT voice the shoe fix on either arm
(0 of 8 both ways) -- the prompt-level NOT IN THIS FRAME line held. What DID move is the ask:
1 of 8 flag-off, 8 of 8 flag-on. So the honest claim is that the guard closes a structural hole the
prompt happened to be covering, and the flag's attributable effect is the ask.
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.reasoner.pipeline import _unseen_pattern, drop_unseen_fixes  # noqa: E402
from services.reasoner.schema import DirectionAlignment, FitBlock, Fix, Framing  # noqa: E402


class _Perc:
    def __init__(self, occluded, full_body_visible):
        self.framing = Framing(read_confidence="high", occluded=occluded, full_body_visible=full_body_visible)


def _fit():
    return FitBlock(
        direction_alignment=DirectionAlignment(aligned="on_lane", note=""),
        fixes=[
            Fix(
                rank=1,
                addresses_break_id="footwear-register",
                fix="Switch to dress shoes — the one thing between this and a leadership room.",
                taste_direction="",
                source="gap",
            ),
            Fix(
                rank=2,
                addresses_break_id="shirt-volume",
                fix="Re-tuck so the shirt sits flat at the waistband.",
                taste_direction="",
                source="gap",
            ),
        ],
    )


def test_a_fix_about_an_occluded_region_is_dropped():
    """The founders' recorded complaint, as a unit."""
    out = drop_unseen_fixes(_fit(), _Perc(["footwear"], False))
    assert len(out.fixes) == 1
    assert "dress shoes" not in out.fixes[0].fix


def test_the_surviving_fix_is_re_ranked():
    """A rank-2 fix left alone at rank 2 reads as though rank 1 was withheld, and
    render_advisor_block voices the top-ranked one."""
    out = drop_unseen_fixes(_fit(), _Perc(["footwear"], False))
    assert out.fixes[0].rank == 1


def test_nothing_occluded_changes_nothing():
    out = drop_unseen_fixes(_fit(), _Perc([], True))
    assert [f.fix for f in out.fixes] == [f.fix for f in _fit().fixes]
    assert [f.rank for f in out.fixes] == [1, 2]


def test_an_unrelated_occlusion_does_not_drop_the_shoe_fix():
    """The guard is scoped to the region, not to any occlusion at all."""
    out = drop_unseen_fixes(_fit(), _Perc(["headwear"], True))
    assert len(out.fixes) == 2


def test_the_two_guards_share_one_definition_of_unseen():
    """Two copies of this pattern would drift, and the fix guard would let through exactly what the
    break guard caught."""
    assert _unseen_pattern(Framing(read_confidence="high", occluded=[], full_body_visible=True)) is None
    p = _unseen_pattern(Framing(read_confidence="high", occluded=["footwear"], full_body_visible=False))
    assert p is not None and p.search("switch to dress shoes")


def test_an_empty_fit_block_is_returned_untouched():
    fit = FitBlock(direction_alignment=DirectionAlignment(aligned="on_lane", note=""), fixes=[])
    assert drop_unseen_fixes(fit, _Perc(["footwear"], False)) is fit


# ------------------------------------------------------------------ the flag


def _reload(flag: str):
    os.environ["EURA_K3_UNSEEN_FIX_GUARD"] = flag
    import services.reasoner.config as cfg

    importlib.reload(cfg)
    return cfg


@pytest.fixture(autouse=True)
def _restore():
    yield
    _reload("0")


def test_the_flag_defaults_off():
    os.environ.pop("EURA_K3_UNSEEN_FIX_GUARD", None)
    import services.reasoner.config as cfg

    importlib.reload(cfg)
    assert cfg.EURA_K3_UNSEEN_FIX_GUARD is False


def test_the_ask_renders_only_under_the_flag_and_only_when_it_is_load_bearing():
    """Narrowed in advance rather than after a rate came back too high: a fix-relevant role only,
    and only with an occasion in play, because a role is load-bearing when there is a room to be
    right for."""
    import prompts.reasoner_advisor as advisor

    base = {
        "perception": {
            "framing": {"occluded": ["footwear"], "full_body_visible": False},
            "garments": [{"role": "top", "description": "navy overshirt"}],
        },
        "verdict_block": {
            "verdict": {"judgment": "Clean."},
            "whats_carrying_it": "the overshirt",
            "mechanics": {"proportion": {"status": "working", "assessment": "ok"}},
            "breaks": [],
        },
        "fit_block": {"fixes": [], "recognition": "nice"},
        "derived": {"disposition": "yes"},
    }
    with_occasion = {**base, "situation_block": {"for_occasion": "presenting to the leadership team"}}
    headwear = {
        **with_occasion,
        "perception": {**base["perception"], "framing": {"occluded": ["headwear"], "full_body_visible": False}},
    }

    _reload("0")
    assert "ASK ABOUT" not in advisor.render_advisor_block(with_occasion)

    _reload("1")
    assert "ASK ABOUT SHOES" in advisor.render_advisor_block(with_occasion)
    assert "ASK ABOUT" not in advisor.render_advisor_block(base), "no occasion: nothing to depend on it"
    assert "ASK ABOUT" not in advisor.render_advisor_block(headwear), "headwear is not fix-relevant"


def test_the_ask_says_shoes_not_footwear():
    """Reading the schema slot name out loud is the pipeline-vocabulary leak the persona tail bans."""
    import prompts.reasoner_advisor as advisor

    _reload("1")
    block = advisor.render_advisor_block(
        {
            "perception": {
                "framing": {"occluded": ["footwear"], "full_body_visible": False},
                "garments": [{"role": "top", "description": "navy overshirt"}],
            },
            "verdict_block": {
                "verdict": {"judgment": "Clean."},
                "mechanics": {"proportion": {"status": "working", "assessment": "ok"}},
                "breaks": [],
            },
            "situation_block": {"for_occasion": "a funeral service"},
            "fit_block": {"fixes": []},
            "derived": {"disposition": "yes"},
        }
    )
    ask = [ln for ln in block.split("\n") if "ASK ABOUT" in ln][0]
    assert "SHOES" in ask and "FOOTWEAR" not in ask
