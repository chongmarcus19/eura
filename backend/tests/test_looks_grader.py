"""Unit tests for the set-coherence grader (piece 3, board #149).

Offline: the deterministic sub-axes are pure functions over a resolved-look dict, and
the holistic judge takes an injectable completer (faked here — no LLM). We build resolved
dicts directly rather than running the resolver, so the grader is tested in isolation.

Run:  cd backend && pytest tests/test_looks_grader.py -q
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.looks_grader import (
    build_set_judge_prompt,
    grade_deterministic,
    grade_look_set,
    judge_set,
)
from services.mart.harness.looks_resolver import color_match


def _role(
    slot,
    category="tees",
    color=None,
    title="black tee",
    covered=True,
    required=True,
    price=40.0,
    ceiling=100,
    extensions=None,
):
    # on_color mirrors what the resolver would record from TEXT — i.e. the same color_match
    # the grader uses — so the deterministic fixtures stay self-consistent. Board #166 vision
    # tests override on_color directly to simulate a vision flip.
    product = (
        {
            "title": title,
            "brand": "Acme",
            "price": f"${price:g}",
            "price_amount": price,
            "source": "nordstrom.com",
            "extensions": extensions or [],
        }
        if covered
        else None
    )
    on_color = color_match(product, color) if (product and color) else (color is None)
    return {
        "slot": slot,
        "category": category,
        "descriptor": f"{slot} item",
        "required": required,
        "palette_hint": color or "",
        "color_target": color,
        "on_color": on_color,
        "color_confirmed_by": ("text" if on_color else "unconfirmed") if color else "unconfirmed",
        "vision": None,
        "eura_pov": "pov",
        "covered": covered,
        "score": 0.8,
        "n_results": 5,
        "product": product,
        "alternatives": [],
        "ceiling": ceiling,
        "ceiling_source": "band",
        "result_id": "r",
    }


def _resolved(roles):
    required = [r for r in roles if r["required"]]
    req_cov = [r for r in required if r["covered"]]
    scores = [r["score"] for r in roles if r["score"] is not None]
    return {
        "look_id": "L",
        "name": "Look",
        "taste_lane": "rugged-casual fall",
        "palette": "earthy warm",
        "silhouette": "boxy top",
        "eura_pov": "the whole idea",
        "persona": {"taste_identity": "rugged", "tier": "accessible", "gender": "men"},
        "engine_config": "brand_gate_filtered",
        "roles": roles,
        "set": {
            "role_total": len(roles),
            "covered": sum(1 for r in roles if r["covered"]),
            "required_total": len(required),
            "required_covered": len(req_cov),
            "complete": len(req_cov) == len(required),
            "mean_role_score": (sum(scores) / len(scores)) if scores else None,
        },
    }


def _completer(text):
    async def fn(prompt):
        return text

    return fn


# === deterministic axes =========================================================


def test_clean_set_scores_one_no_flags():
    roles = [
        _role("base", color="black", title="black tee"),
        _role("bottom", category="denim", color="navy", title="navy jeans"),
    ]
    g = grade_deterministic(_resolved(roles))
    assert g["role_coverage"]["score"] == 1.0
    assert g["palette_cohesion"]["score"] == 1.0
    assert g["budget_fit"]["score"] == 1.0
    assert g["set_coherence"] == 1.0
    assert g["flags"] == []


def test_missing_required_role_flagged():
    roles = [_role("base", color="black", title="black tee"), _role("feet", category="boots", covered=False)]
    g = grade_deterministic(_resolved(roles))
    assert g["role_coverage"]["score"] == 0.5
    assert "missing required role: feet" in g["flags"]


def test_off_palette_role_flagged():
    # target "brown" (family: brown/tan/rust/...), title is "black ... boots" -> no match
    roles = [_role("feet", category="boots", color="brown", title="black leather boots")]
    g = grade_deterministic(_resolved(roles))
    assert g["palette_cohesion"]["score"] == 0.0
    assert g["palette_cohesion"]["off_palette"][0]["slot"] == "feet"
    assert any("off-palette" in f and "feet" in f for f in g["flags"])


def test_palette_matches_via_extensions_when_title_lacks_color():
    # the #163 unlock: title has NO color word, but the structured extensions chip does
    roles = [
        _role("mid", category="knitwear", color="brown", title="AE Laidback Luxe Sweater", extensions=["Tan", "Cotton"])
    ]
    g = grade_deterministic(_resolved(roles))
    assert g["palette_cohesion"]["score"] == 1.0  # "tan" is in the brown family, matched off extensions


def test_palette_uses_vision_on_color_over_text_recompute():
    # board #166: the role is on_color=True (vision-confirmed) but its TEXT color_match
    # would FAIL (target brown, bare title "leather boots", no extensions). The grader must
    # trust the resolver's on_color, NOT recompute from text -> counted ON-palette.
    r = _role("feet", category="boots", color="brown", title="leather boots")
    r["on_color"] = True
    r["color_confirmed_by"] = "vision"
    g = grade_deterministic(_resolved([r]))
    assert g["palette_cohesion"]["score"] == 1.0  # vision confirmation honored
    assert g["palette_cohesion"]["off_palette"] == []


def test_palette_off_flag_carries_provenance():
    # an off-palette role surfaces its provenance so the learning flags show whether
    # vision was even tried.
    r = _role("feet", category="boots", color="brown", title="black leather boots")
    r["on_color"] = False
    r["color_confirmed_by"] = "unconfirmed"
    g = grade_deterministic(_resolved([r]))
    assert g["palette_cohesion"]["off_palette"][0]["confirmed_by"] == "unconfirmed"


def test_palette_falls_back_to_color_match_when_on_color_absent():
    # backward compat: a role dict predating on_color (key removed) -> grader recomputes
    # from text color_match. title is on-family ("navy") so it passes.
    r = _role("base", color="navy", title="navy merino crew")
    del r["on_color"]
    g = grade_deterministic(_resolved([r]))
    assert g["palette_cohesion"]["score"] == 1.0


def test_palette_fallback_color_match_can_fail_without_on_color():
    r = _role("feet", category="boots", color="brown", title="black combat boots")
    del r["on_color"]
    g = grade_deterministic(_resolved([r]))
    assert g["palette_cohesion"]["score"] == 0.0  # text recompute fails -> off-palette


def test_on_palette_role_passes():
    roles = [_role("base", color="navy", title="navy merino crew")]
    g = grade_deterministic(_resolved(roles))
    assert g["palette_cohesion"]["score"] == 1.0
    assert g["palette_cohesion"]["off_palette"] == []


def test_over_ceiling_flagged():
    # price above the role's ceiling -> budget_fit penalized + flagged (board #163: real price vs ceiling)
    roles = [_role("feet", category="boots", color="brown", title="brown boots", price=350.0, ceiling=280)]
    g = grade_deterministic(_resolved(roles))
    assert g["budget_fit"]["score"] == 0.0
    assert "feet" in g["budget_fit"]["over_ceiling"]
    assert any("over-ceiling" in f for f in g["flags"])


def test_in_budget_passes():
    roles = [_role("feet", category="boots", color="brown", title="brown boots", price=200.0, ceiling=280)]
    g = grade_deterministic(_resolved(roles))
    assert g["budget_fit"]["score"] == 1.0


def test_budget_abstains_without_ceiling():
    roles = [_role("base", color="navy", title="navy tee", price=40.0, ceiling=None)]
    g = grade_deterministic(_resolved(roles))
    assert g["budget_fit"]["score"] is None  # no ceiling -> can't grade budget


def test_palette_axis_none_when_no_color_target():
    g = grade_deterministic(_resolved([_role("base", color=None, title="a plain tee")]))
    assert g["palette_cohesion"]["score"] is None
    # set_coherence still computes from the axes that DO apply
    assert g["set_coherence"] is not None


# === holistic judge =============================================================


def test_judge_parses_score():
    res = _resolved([_role("base", color="black", title="black tee")])
    out = asyncio.run(
        judge_set(res, completer=_completer('{"score": 8, "reasoning": "coheres well", "issues": ["minor"]}'))
    )
    assert out["applicable"] is True
    assert out["score_10"] == 8.0 and out["score"] == 0.8
    assert out["issues"] == ["minor"]


def test_judge_bad_output_not_applicable():
    res = _resolved([_role("base")])
    out = asyncio.run(judge_set(res, completer=_completer("the model rambled, no json")))
    assert out["applicable"] is False


def test_judge_prompt_carries_intent():
    res = _resolved([_role("base", color="black", title="black tee")])
    p = build_set_judge_prompt(res)
    assert "rugged-casual fall" in p and "earthy warm" in p and "the whole idea" in p
    assert "black tee" in p  # the resolved product is in the prompt


# === top-level grade_look_set ===================================================


def test_grade_look_set_with_judge():
    res = _resolved([_role("base", color="black", title="black tee")])
    g = asyncio.run(grade_look_set(res, completer=_completer('{"score": 7, "reasoning": "ok", "issues": []}')))
    assert g["set_coherence"] is not None
    assert g["judge"]["score_10"] == 7.0
    assert "role_coverage" in g["deterministic"] and "flags" in g


def test_grade_look_set_without_judge():
    res = _resolved([_role("base", color="black", title="black tee")])
    g = asyncio.run(grade_look_set(res, with_judge=False))
    assert g["judge"] is None
    assert g["set_coherence"] is not None
    assert g["divergence"] is None  # #168: no judge -> no divergence


# === deterministic-vs-judge divergence (board #168) =============================


def test_divergence_flagged_when_palette_high_but_judge_low():
    # palette 1.0 (on-color), judge 4/10 -> 0.4; |1.0-0.4|=0.6 > 0.3 -> diverged.
    res = _resolved([_role("base", color="black", title="black tee")])
    g = asyncio.run(grade_look_set(res, completer=_completer('{"score": 4, "reasoning": "off", "issues": []}')))
    d = g["divergence"]
    assert d is not None and d["diverged"] is True
    assert d["delta"] == 0.6 and d["palette_deterministic"] == 1.0 and d["judge"] == 0.4
    assert "tokens read on-palette" in d["note"]  # det-higher-than-judge note
    assert any("divergence:" in f and "deterministic palette" in f for f in g["flags"])


def test_no_divergence_when_palette_and_judge_aligned():
    # palette 1.0, judge 9/10 -> 0.9; |1.0-0.9|=0.1 < 0.3 -> not diverged, no flag.
    res = _resolved([_role("base", color="black", title="black tee")])
    g = asyncio.run(grade_look_set(res, completer=_completer('{"score": 9, "reasoning": "great", "issues": []}')))
    d = g["divergence"]
    assert d is not None and d["diverged"] is False
    assert d["delta"] == 0.1 and d["vision_grounding"] == []
    assert not any("divergence:" in f for f in g["flags"])


def test_divergence_surfaces_vision_wash_and_logo_grounding():
    # on-palette by tokens (palette 1.0) but vision saw a washed finish + loud logo; judge low.
    r = _role("base", color="black", title="black tee")
    r["vision"] = {"vision_color": "black", "wash": "washed/faded", "logo_loudness": "loud", "confidence": 0.9}
    res = _resolved([r])
    g = asyncio.run(grade_look_set(res, completer=_completer('{"score": 3, "reasoning": "clashes", "issues": []}')))
    d = g["divergence"]
    assert d["diverged"] is True
    ground = d["vision_grounding"]
    assert len(ground) == 1 and ground[0]["slot"] == "base"
    assert ground[0]["wash"] == "washed/faded" and ground[0]["logo_loudness"] == "loud"


def test_divergence_ignores_unremarkable_vision_reads():
    # vision ran but wash=n/a + logo=none -> nothing notable to surface as grounding.
    r = _role("base", color="black", title="black tee")
    r["vision"] = {"vision_color": "black", "wash": "n/a", "logo_loudness": "none", "confidence": 0.9}
    res = _resolved([r])
    g = asyncio.run(grade_look_set(res, completer=_completer('{"score": 4, "reasoning": "off", "issues": []}')))
    assert g["divergence"]["diverged"] is True
    assert g["divergence"]["vision_grounding"] == []


def test_divergence_none_when_no_palette_axis():
    # no color targets -> palette axis None -> divergence not computable even with a judge.
    res = _resolved([_role("base", color=None, title="a plain tee")])
    g = asyncio.run(grade_look_set(res, completer=_completer('{"score": 4, "reasoning": "x", "issues": []}')))
    assert g["divergence"] is None


def test_divergence_none_when_judge_not_applicable():
    res = _resolved([_role("base", color="black", title="black tee")])
    g = asyncio.run(grade_look_set(res, completer=_completer("no json here")))
    assert g["judge"]["applicable"] is False
    assert g["divergence"] is None


def test_divergence_note_when_judge_higher_than_palette():
    # The OTHER direction: token palette LOW (off-color role -> 0.0) but judge HIGH (0.9).
    # delta 0.9 -> diverged, and the note/flag must read "judge higher", not "deterministic".
    res = _resolved([_role("base", color="black", title="bright red shirt")])  # text color_match fails
    g = asyncio.run(grade_look_set(res, completer=_completer('{"score": 9, "reasoning": "reads great", "issues": []}')))
    d = g["divergence"]
    assert d["diverged"] is True and d["palette_deterministic"] == 0.0 and d["judge"] == 0.9
    assert "judge happier" in d["note"]  # judge-higher-than-tokens branch
    assert any("divergence:" in f and "judge higher" in f for f in g["flags"])


def test_divergence_boundary_exactly_threshold_not_flagged():
    # delta == 0.3 must NOT trip (threshold is strict ">"). palette 1.0, judge 7/10 -> 0.7.
    res = _resolved([_role("base", color="black", title="black tee")])
    g = asyncio.run(grade_look_set(res, completer=_completer('{"score": 7, "reasoning": "fine", "issues": []}')))
    d = g["divergence"]
    assert d["delta"] == 0.3 and d["diverged"] is False
    assert not any("divergence:" in f for f in g["flags"])
