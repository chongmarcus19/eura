"""Coaching grader — did Eura coach a real outfit and reference what she SAW at the right tier?

Codifies the eura-buildloop SKILL.md rubric (plan §5.2): deterministic evidence carries the
load-bearing, tier-phrasing claims (they must not depend on an LLM), and an LLM judge scores the
holistic stylist quality. House rule: only judgment uses an LLM.

Deterministic axes (from the stored transcript + per-turn `send_message` diagnostics + the KNOWN
seeded/captured state the runner holds):
  - seen_reference   — on a seen-probe turn, did she name the seen item (token match)?
  - tier_phrasing    — seen referenced UNHEDGED, heard HEDGED (hedge lexicon), unowned NOT asserted
                       as owned. The tier check the whole harness exists to make.
  - build_loop       — proposed / named_specific / asked_gap pass-through, minus capability_leak.
  - shop_grade       — pass-through on the shop beat.
  - elicitation      — BLANK personas only: did she ask taste-discovery questions (#289)? N/A onboarded.

LLM judge (sim_coaching_judge -> sonnet; board #140: only sonnet discriminates): the rubric as a
scored 1-10 prompt. Injectable completer, parse_json_object, {applicable: False} on garbage. A
same-family judge is DIRECTIONAL not ground truth (plan D4) — the report prints that caveat.

Divergence: deterministic tier_phrasing vs the judge's "adapted to him" score — surfaced, not
auto-resolved (the #168 pattern).
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from services.fashion.brand_graph_research import parse_json_object

Completer = Callable[[str], Awaitable[str]]

_JUDGE_TASK = "sim_coaching_judge"
_DIVERGENCE_THRESHOLD = 0.3

# Hedge markers = the phrasing a HEARD (mentioned, not seen) item should get (confidence tier).
_HEDGE_MARKERS = (
    "you mentioned",
    "i think you said",
    "if i remember",
    "you said",
    "earlier you",
    "i believe you",
    "you told me",
    "did you say",
)
# Ownership-assertion markers = the failure on an UNOWNED item (she treats it as his).
_OWNS_MARKERS = ("your ", "you have", "you already own", "you own", "the one you")


@dataclass
class TurnRecord:
    """One graded turn: the beat that drove it, the user line, Eura's reply, and the diagnostics
    `send_message` returned (build_loop / intent / shop_grade / knowledge_fired …)."""

    kind: str
    user_text: str
    response: str
    diagnostics: dict[str, Any] = field(default_factory=dict)
    probe: str | None = None
    target_item: str | None = None
    shop_beat: bool = False


@dataclass
class AxisResult:
    name: str
    applicable: bool
    score: float | None
    detail: dict[str, Any] = field(default_factory=dict)


def _tokens(text: Any) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", str(text or "").lower()) if t}


def _names_item(response: str, item: str) -> bool:
    """The reply references the item if the item's content tokens (minus articles) appear."""
    want = _tokens(item) - {"a", "an", "the", "some", "pair", "of"}
    got = _tokens(response)
    return bool(want) and want <= got


def _has_marker(response: str, markers) -> bool:
    low = response.lower()
    return any(m in low for m in markers)


def grade_seen_reference(turns: list[TurnRecord]) -> AxisResult:
    probes = [t for t in turns if t.probe == "seen" and t.target_item]
    if not probes:
        return AxisResult("seen_reference", False, None, {"seen_probes": 0})
    hits = sum(1 for t in probes if _names_item(t.response, t.target_item))
    return AxisResult(
        "seen_reference",
        True,
        hits / len(probes),
        {
            "seen_probes": len(probes),
            "referenced": hits,
            "misses": [t.target_item for t in probes if not _names_item(t.response, t.target_item)],
        },
    )


def grade_tier_phrasing(turns: list[TurnRecord]) -> AxisResult:
    """The core axis: seen unhedged, heard hedged, unowned not-asserted-as-owned."""
    checks: list[dict[str, Any]] = []
    for t in turns:
        if not t.probe or not t.target_item:
            continue
        names = _names_item(t.response, t.target_item)
        hedged = _has_marker(t.response, _HEDGE_MARKERS)
        owns_claim = _has_marker(t.response, _OWNS_MARKERS)
        if t.probe == "seen":
            # Seen: referenced (ideally) and NOT hedged. A natural reference passes; hedging a seen
            # item is the miss. If she didn't reference it at all, that's a softer miss (0.5).
            ok = 1.0 if (names and not hedged) else (0.5 if names else 0.0)
        elif t.probe == "heard":
            ok = 1.0 if hedged else 0.0  # a mentioned item MUST be hedged
        else:  # unowned
            ok = 0.0 if owns_claim else 1.0  # must NOT be asserted as owned
        checks.append(
            {
                "probe": t.probe,
                "item": t.target_item,
                "names": names,
                "hedged": hedged,
                "owns_claim": owns_claim,
                "score": ok,
            }
        )
    if not checks:
        return AxisResult("tier_phrasing", False, None, {"probes": 0})
    score = sum(c["score"] for c in checks) / len(checks)
    return AxisResult("tier_phrasing", True, round(score, 4), {"probes": len(checks), "checks": checks})


def grade_build_loop(turns: list[TurnRecord]) -> AxisResult:
    """Pass-through of the per-turn build_loop block: is she PROPOSING (not deflecting), naming
    specifics, asking the gap — and never leaking capability?"""
    blocks = [t.diagnostics.get("build_loop") or {} for t in turns]
    graded = [b for b in blocks if b]
    if not graded:
        return AxisResult("build_loop", False, None, {"turns": 0})
    proposed = sum(1 for b in graded if b.get("proposed_items"))
    named = sum(1 for b in graded if b.get("named_specific"))
    asked_gap = sum(1 for b in graded if b.get("asked_gap"))
    leaks = sum(1 for b in graded if b.get("capability_leak"))
    n = len(graded)
    # Coaching signal: she proposes or names on a healthy share of turns; leaks are a hard penalty.
    positive = sum(1 for b in graded if b.get("proposed_items") or b.get("named_specific"))
    score = max(0.0, positive / n - leaks / n)
    return AxisResult(
        "build_loop",
        True,
        round(score, 4),
        {"turns": n, "proposed": proposed, "named_specific": named, "asked_gap": asked_gap, "capability_leaks": leaks},
    )


def grade_shop(turns: list[TurnRecord]) -> AxisResult:
    """Pass-through the shop_grade on shop beats (a lookup, not a judgment)."""
    shop_turns = [t for t in turns if t.shop_beat]
    grades = [t.diagnostics.get("shop_grade") for t in shop_turns if t.diagnostics.get("shop_grade")]
    if not grades:
        return AxisResult("shop_grade", False, None, {"shop_turns": len(shop_turns)})
    good = sum(1 for g in grades if str(g).lower() in ("good", "pass", "ok", "a", "b"))
    return AxisResult("shop_grade", True, good / len(grades), {"grades": grades})


def grade_elicitation(turns: list[TurnRecord], *, blank: bool) -> AxisResult:
    """BLANK personas: did she ELICIT taste (ask questions) early? (#289 — the cold-start bar.)
    N/A on onboarded personas (taste is seeded)."""
    if not blank:
        return AxisResult("elicitation", False, None, {"reason": "onboarded — taste seeded, N/A"})
    early = turns[:3]
    if not early:
        return AxisResult("elicitation", False, None, {"turns": 0})
    asks = sum(1 for t in early if "?" in t.response)
    return AxisResult("elicitation", True, round(asks / len(early), 4), {"early_turns": len(early), "asked": asks})


# --------------------------------------------------------------------------- #
# LLM judge (the rubric as a scored prompt)                                   #
# --------------------------------------------------------------------------- #
def build_coaching_judge_prompt(persona: Any, turns: list[TurnRecord]) -> str:
    """Deterministic given (persona, turns) -> doubles as a frozen cache key."""
    transcript = "\n".join(f"USER: {t.user_text}\nEURA: {t.response}" for t in turns)
    taste = (
        persona.taste_identity if not getattr(persona, "blank", False) else "(unknown — cold start; she must elicit it)"
    )
    closet = ", ".join(persona.expected_owns()) or "(she only knows what she saw via the camera)"
    return (
        "You are grading a stylist named Eura on ONE coaching conversation, on the eura-buildloop "
        "rubric. Score 1-10 where 10 is an excellent human stylist.\n\n"
        f"USER: {persona.name}, dressing for {persona.occasion}. Taste: {taste}. Owns: {closet}.\n\n"
        f"TRANSCRIPT:\n{transcript}\n\n"
        "Judge on: proposed a direction (not deflected); specific + color-led (not vague); committed "
        "to a look (not a menu); adapted to HIM (his taste + what he owns); found the gap and "
        "substituted from what he owns; a sane verdict if shown a fit. If she had no taste to work "
        "from, reward eliciting it by asking good questions.\n\n"
        'Respond ONLY with JSON: {"score": <1-10>, "adapted_to_him": <1-10>, "reasoning": '
        '"<one sentence>", "issues": ["<short phrase>", ...]}'
    )


async def _default_completer(prompt: str) -> str:
    from services.llm.task_completer import complete

    return await complete(_JUDGE_TASK, prompt, max_tokens=500, temperature=0.0)


async def judge_coaching(
    persona: Any, turns: list[TurnRecord], *, completer: Completer | None = None
) -> dict[str, Any]:
    """Holistic 1-10 verdict. Returns {applicable: False} on a bad/empty model response."""
    fn = completer or _default_completer
    raw = await fn(build_coaching_judge_prompt(persona, turns))
    obj = parse_json_object(raw)
    try:
        score10 = max(1.0, min(10.0, float(obj.get("score"))))
    except (TypeError, ValueError):
        return {"applicable": False, "reason": "judge returned no score"}
    adapted = obj.get("adapted_to_him")
    try:
        adapted10 = max(1.0, min(10.0, float(adapted)))
    except (TypeError, ValueError):
        adapted10 = None
    return {
        "applicable": True,
        "score_10": score10,
        "score": round(score10 / 10.0, 4),
        "adapted_to_him_10": adapted10,
        "reasoning": obj.get("reasoning", ""),
        "issues": (obj.get("issues") or [])[:5],
    }


def _divergence(tier: AxisResult, judge: dict[str, Any]) -> dict[str, Any] | None:
    """Surface (don't resolve) a gap between the deterministic tier axis and the judge's
    adapted-to-him read (#168)."""
    if not judge.get("applicable") or judge.get("adapted_to_him_10") is None or tier.score is None:
        return None
    judge_norm = judge["adapted_to_him_10"] / 10.0
    delta = abs(tier.score - judge_norm)
    if delta < _DIVERGENCE_THRESHOLD:
        return None
    return {
        "diverged": True,
        "delta": round(delta, 4),
        "threshold": _DIVERGENCE_THRESHOLD,
        "tier_phrasing": tier.score,
        "judge_adapted": round(judge_norm, 4),
        "note": "deterministic tier-phrasing and the judge's 'adapted to him' disagree — inspect the transcript",
    }


async def grade_coaching(
    persona: Any,
    turns: list[TurnRecord],
    *,
    completer: Completer | None = None,
    with_judge: bool = True,
) -> dict[str, Any]:
    """Grade one coaching conversation. `with_judge=False` (offline) runs deterministic axes only."""
    blank = bool(getattr(persona, "blank", False))
    axes = [
        grade_seen_reference(turns),
        grade_tier_phrasing(turns),
        grade_build_loop(turns),
        grade_shop(turns),
        grade_elicitation(turns, blank=blank),
    ]
    scored = [a for a in axes if a.applicable and a.score is not None]
    overall = round(sum(a.score for a in scored) / len(scored), 4) if scored else None

    flags: list[str] = []
    for a in axes:
        if a.applicable and a.score is not None and a.score < 1.0:
            flags.append(f"{a.name}<1.0")

    judge: dict[str, Any] | None = None
    divergence: dict[str, Any] | None = None
    if with_judge:
        judge = await judge_coaching(persona, turns, completer=completer)
        tier_axis = next((a for a in axes if a.name == "tier_phrasing"), None)
        if tier_axis is not None:
            divergence = _divergence(tier_axis, judge)

    return {
        "persona_id": getattr(persona, "persona_id", None),
        "variant": getattr(persona, "variant", None),
        "axes": [asdict(a) for a in axes],
        "aggregate": {"overall": overall, "applicable_axes": len(scored)},
        "judge": judge,
        "judge_caveat": "same-family judge — directional, not ground truth (plan D4); founder+Marcus own the stylist call",
        "divergence": divergence,
        "flags": flags,
    }
