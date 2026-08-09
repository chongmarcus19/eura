"""Set-coherence grader — piece 3 of the look-resolution prototype (board #149).

This grades the RESOLVED SET (the products the resolver picked), not each item — does
this specific outfit, at these specific price points, cohere as the look Eura intended?
It is ALSO the learning tool (CD #149/#153): run it on 20-30 resolved looks, read what
it FLAGS incoherent, and that diagnostic decides which v2 cross-role constraints are
worth building. So the deterministic sub-axes below are the point — they name *what's*
wrong (off-palette role, budget floor backfilled, missing role), not just a number.

Two layers:
  DETERMINISTIC sub-axes (cheap, run-everywhere, the learning signal):
    role_coverage   — are the required roles filled?
    palette_cohesion— did each color-targeted role resolve to an ON-palette product?
                      Uses the resolver's color_match (structured extensions + title +
                      color family), board #163 — not the fragile title-substring that
                      failed rounds 1-2.
    budget_fit      — is each role's product AT/UNDER its resolved per-category ceiling
                      (real price vs ceiling, board #163)?
  HOLISTIC judge (extends feed_judge, but graded vs the look's INTENT): one 1-10 LLM
    verdict on whether the resolved products read as the intended lane/palette/silhouette.
    Injectable completer (fake in tests), same pattern as feed_judge / the need-generator.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from services.fashion.brand_graph_research import parse_json_object
from services.mart.garment_vocab import has_usable_name
from services.mart.harness.looks_resolver import color_match

logger = logging.getLogger(__name__)

Completer = Callable[[str], Awaitable[str]]

# Reuse the feed_judge route (claude-sonnet-4-6) — a set-coherence verdict is the same
# kind of holistic SET judgment, and only sonnet discriminates (board #140).
_JUDGE_TASK = "feed_judge"


async def _default_completer(prompt: str) -> str:
    from services.llm.task_completer import complete

    return await complete(_JUDGE_TASK, prompt, max_tokens=600, temperature=0.0)


def _mean(values: list[float]) -> float | None:
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), 4) if vals else None


# --- Deterministic sub-axes -----------------------------------------------------


def grade_deterministic(resolved: dict[str, Any]) -> dict[str, Any]:
    """Score the resolved set on the three cheap, deterministic axes and collect the
    human-readable flags. None score = axis not applicable (e.g. no color constraints)."""
    roles = resolved.get("roles", []) or []
    s = resolved.get("set", {}) or {}
    flags: list[str] = []

    # role_coverage — required roles filled.
    req_total = s.get("required_total", 0)
    req_cov = s.get("required_covered", 0)
    coverage_score = (req_cov / req_total) if req_total else 1.0
    missing = [r["slot"] for r in roles if r.get("required") and not r.get("covered")]
    for slot in missing:
        flags.append(f"missing required role: {slot}")

    # R5 Pass A (Problem 15, CD board id 3 Q2): a look item that names nothing is FLAGGED, not
    # dropped. Standalone pieces are dropped at `_item_entry` and backfilled from reserves, but a
    # look is a UNIT with role coverage — removing an item moves `covered`/`role_total`, which moves
    # look SELECTION, which is scoring-path behaviour Pass A forbids. So the reviewer is told and
    # the look ships intact. The coverage consequence is Pass D's, which owns the look half.
    for r in roles:
        if r.get("covered") and not has_usable_name((r.get("product") or {}).get("title")):
            flags.append(
                f"unnamed product: {r['slot']} — title names nothing ({(r.get('product') or {}).get('title')!r})"
            )

    # palette_cohesion — did each color-targeted role resolve to an ON-palette product?
    # Same color_match the resolver re-ranks on (extensions + title + family), board #163.
    targeted = [r for r in roles if r.get("color_target") and r.get("product")]
    off_palette: list[dict[str, Any]] = []
    for r in targeted:
        color = r["color_target"]
        # Prefer the resolver's on_color (which may have been flipped True by the board
        # #166 vision deep-check), falling back to a text color_match recompute for older
        # role dicts that predate on_color. Keeps the score math identical.
        on = r.get("on_color")
        if on is None:
            on = color_match(r["product"], color)
        if not on:
            # R5 Pass A (Problem 15). Collapse whitespace runs BEFORE truncating. Merchant titles
            # arrive with them ("ALD  / New Balance  650R" is the measured case, in 4 reports), and
            # this flag is read by a human deciding whether the palette call was right — spending
            # 6 of the 48 characters on padding is the difference between naming the product and
            # cutting it off mid-word.
            #
            # Collapse only, deliberately NOT the renderer's `_display_title`: that lives in
            # `mart_mcp` and a harness service importing from the MCP layer inverts the dependency
            # for no gain. Whitespace is the whole observed defect here; spec tails are the card's
            # problem and the card already handles them.
            title = " ".join(((r["product"] or {}).get("title") or "").split())
            entry = {"slot": r["slot"], "color": color, "title": title[:60]}
            # Provenance (#166): show whether vision was even tried, so the learning flags
            # distinguish "text couldn't confirm + no key" from "vision looked and disagreed".
            if r.get("color_confirmed_by") is not None:
                entry["confirmed_by"] = r["color_confirmed_by"]
            off_palette.append(entry)
            flags.append(f'off-palette: {r["slot"]} wanted "{color}", got "{title[:48]}"')
    palette_score = ((len(targeted) - len(off_palette)) / len(targeted)) if targeted else None

    # budget_fit — is each covered role's product AT/UNDER the role's resolved ceiling?
    # (board #163: re-based on real price vs ceiling, not "did the floor fire" — the old
    # signal was dominated by the color cascade.) Roles with no price or no ceiling abstain.
    priced = [
        r
        for r in roles
        if r.get("covered")
        and (r.get("product") or {}).get("price_amount") is not None
        and r.get("ceiling") is not None
    ]
    over = [r for r in priced if r["product"]["price_amount"] > r["ceiling"]]
    budget_score = ((len(priced) - len(over)) / len(priced)) if priced else None
    for r in over:
        flags.append(
            f"over-ceiling: {r['slot']} ${r['product']['price_amount']:g} > ${r['ceiling']:g} {r['category']} ceiling"
        )

    return {
        "role_coverage": {
            "score": round(coverage_score, 4),
            "required_covered": req_cov,
            "required_total": req_total,
            "missing": missing,
        },
        "palette_cohesion": {
            "score": round(palette_score, 4) if palette_score is not None else None,
            "targeted": len(targeted),
            "off_palette": off_palette,
        },
        "budget_fit": {
            "score": round(budget_score, 4) if budget_score is not None else None,
            "priced": len(priced),
            "over_ceiling": [r["slot"] for r in over],
        },
        "set_coherence": _mean([coverage_score, palette_score, budget_score]),
        "flags": flags,
    }


# --- Holistic LLM judge (vs INTENT) ---------------------------------------------


def build_set_judge_prompt(resolved: dict[str, Any]) -> str:
    """Pure + deterministic given the resolved look — doubles as a cache key. Grades the
    products vs the look's INTENT (lane / palette / silhouette / Eura's POV), not just
    'would I send this'."""
    roles = resolved.get("roles", []) or []
    lines = []
    for r in roles:
        p = r.get("product") or {}
        got = (
            f"{p.get('title') or '— nothing resolved —'} ({p.get('brand') or '?'}, {p.get('price') or '?'})"
            if r.get("product")
            else "— nothing resolved —"
        )
        lines.append(f"- {r['slot']}/{r['category']} (wants: {r['descriptor']}): {got}")
    persona = resolved.get("persona", {}) or {}
    return (
        "You are a sharp personal stylist reviewing an outfit you assembled for a client. "
        "It was built from a LOOK — a vetted intent — and each role was filled from a shop. "
        "Judge how well the RESOLVED PRODUCTS realize that intended look as a SET.\n\n"
        f"INTENDED LOOK: {resolved.get('name')} — lane '{resolved.get('taste_lane')}'.\n"
        f"  palette: {resolved.get('palette')}\n"
        f"  silhouette: {resolved.get('silhouette')}\n"
        f"  the idea: {resolved.get('eura_pov')}\n"
        f"CLIENT: {persona.get('gender', 'men')}, taste {persona.get('taste_identity', '?')}, tier {persona.get('tier', '?')}.\n\n"
        "RESOLVED PRODUCTS (role: what was wanted -> what was found):\n" + "\n".join(lines) + "\n\n"
        "Rate 1-10 how well these specific products, at these prices, COHERE as the intended look. "
        "Judge the SET: do the colors sit in the intended palette together; is it a consistent tier "
        "(not one luxury piece among budget ones); does it read as the lane and silhouette; are any "
        "roles off-taste, wrong-garment, or missing. An on-intent, on-palette set scores high; a "
        "pile of individually-fine but incoherent pieces scores low.\n\n"
        'Respond ONLY with JSON: {"score": <1-10>, "reasoning": "2-3 sentences", "issues": ["short phrase", ...]}'
    )


async def judge_set(resolved: dict[str, Any], *, completer: Completer | None = None) -> dict[str, Any]:
    """Holistic 1-10 verdict on the resolved set vs intent. {applicable: False} on a
    bad/empty model response rather than raising."""
    fn = completer or _default_completer
    raw = await fn(build_set_judge_prompt(resolved))
    obj = parse_json_object(raw)
    try:
        score10 = max(1.0, min(10.0, float(obj.get("score"))))
    except (TypeError, ValueError):
        logger.warning("looks_grader: model returned no usable score")
        return {"applicable": False, "reason": "judge returned no score"}
    return {
        "applicable": True,
        "score_10": round(score10, 1),
        "score": round(score10 / 10.0, 3),
        "reasoning": (obj.get("reasoning") or "").strip(),
        "issues": [str(x) for x in (obj.get("issues") or [])][:5],
    }


# --- Deterministic-vs-judge divergence (board #168) -----------------------------

# Surface (don't auto-resolve) when the cheap token-palette axis and the holistic judge
# disagree by more than this on the 0-1 scale. The divergence is itself signal — it's what
# caught the bright-white-tee in round 3 (deterministic palette 0.80 vs judge 0.40): the
# token matcher counts white=white as on-palette but the judge kills the washed/tonal-intent
# violation the tokens can't see.
_DIVERGENCE_THRESHOLD = 0.3


def _vision_grounding(resolved: dict[str, Any]) -> list[dict[str, Any]]:
    """The wash/finish + logo-loudness reads vision captured per role (#166) — the grounded
    signals BOTH the deterministic palette axis AND the text-only judge are blind to. We
    surface them on a divergence to help a human see WHICH side is right (e.g. 'washed black'
    or a 'loud' logo explains a low judge against a high token-palette)."""
    out: list[dict[str, Any]] = []
    for r in resolved.get("roles", []) or []:
        v = r.get("vision")
        if not v:
            continue
        wash = str(v.get("wash") or "").strip().lower()
        logo = str(v.get("logo_loudness") or "").strip().lower()
        notable_wash = wash not in ("", "n/a", "none")
        notable_logo = logo in ("subtle", "loud")
        if notable_wash or notable_logo:
            out.append(
                {
                    "slot": r["slot"],
                    "vision_color": v.get("vision_color"),
                    "wash": wash if notable_wash else None,
                    "logo_loudness": logo if notable_logo else None,
                }
            )
    return out


def grade_divergence(
    resolved: dict[str, Any], det: dict[str, Any], judge: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Compare the deterministic PALETTE axis to the HOLISTIC judge (both 0-1). Returns a
    divergence block (or None when either side is unavailable) — and, when they diverge
    >threshold, the vision wash/logo grounding so the gap can be adjudicated, NOT auto-
    deferred to either side. The judge is holistic (lane/tier/silhouette too), so a low
    judge isn't necessarily a palette miss — that's exactly why we surface, not defer."""
    det_palette = (det.get("palette_cohesion") or {}).get("score")
    if det_palette is None or not judge or not judge.get("applicable") or judge.get("score") is None:
        return None
    judge_score = judge["score"]
    delta = round(abs(det_palette - judge_score), 3)
    diverged = delta > _DIVERGENCE_THRESHOLD
    block: dict[str, Any] = {
        "diverged": diverged,
        "delta": delta,
        "threshold": _DIVERGENCE_THRESHOLD,
        "palette_deterministic": det_palette,
        "judge": judge_score,
        "vision_grounding": _vision_grounding(resolved) if diverged else [],
    }
    if diverged:
        if det_palette > judge_score:
            block["note"] = (
                "tokens read on-palette but the judge is unhappy — likely wash/finish, logo-loudness, "
                "tier, or lane the palette axis can't see; check vision_grounding."
            )
        else:
            block["note"] = (
                "judge happier than the token palette — the off-palette flags may be false negatives "
                "(bare-title roles vision didn't reach); check vision_grounding."
            )
    return block


# --- Top-level -------------------------------------------------------------------


async def grade_look_set(
    resolved: dict[str, Any], *, completer: Completer | None = None, with_judge: bool = True
) -> dict[str, Any]:
    """Grade a resolved look: the deterministic sub-axes + flags (always) and, when
    with_judge, the holistic LLM verdict vs intent. Returns the full grade — the
    diagnostic the refine loop reads to decide v2 constraints. When both the deterministic
    palette axis and the judge are available, a `divergence` block (#168) reports the gap
    between them (surfaced, never auto-deferred), grounded by vision's wash/logo reads."""
    det = grade_deterministic(resolved)
    grade: dict[str, Any] = {
        "look_id": resolved.get("look_id"),
        "name": resolved.get("name"),
        "deterministic": {k: det[k] for k in ("role_coverage", "palette_cohesion", "budget_fit")},
        "set_coherence": det["set_coherence"],
        "flags": det["flags"],
        "judge": None,
        "divergence": None,
    }
    if with_judge:
        grade["judge"] = await judge_set(resolved, completer=completer)
        grade["divergence"] = grade_divergence(resolved, det, grade["judge"])
        if grade["divergence"] and grade["divergence"]["diverged"]:
            d = grade["divergence"]
            higher = "deterministic palette" if d["palette_deterministic"] > d["judge"] else "judge"
            grade["flags"].append(
                f"divergence: deterministic palette {d['palette_deterministic']:.2f} vs judge "
                f"{d['judge']:.2f} (Δ{d['delta']:.2f} > {d['threshold']}) — {higher} higher; surfaced, not auto-resolved"
            )
    return grade
