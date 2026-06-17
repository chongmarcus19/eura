"""Need-generator — turn a user PROFILE into a set of feed Needs (step 3).

The mart-owned LLM step (board #62/#63): consumes the user model coaching produces
(gender, taste, owned items, budget posture) and emits the Needs a curated feed is
built from. Each Need carries an ORIGIN (board clarification 2026-06-17):

  gap         — a missing essential they should own.
  affinity    — "you'll like this," aligned to their aesthetic, fills no gap (the
                stylist's "this is so you" — the piece they didn't know they wanted).
  enhancement — levels up or completes what they ALREADY own.

Design principle (CD's "is unmentioned a gap?" worry): be CONSERVATIVE on gaps —
do not invent a gap from silence; lean on affinity/enhancement, which reason from
what's KNOWN (taste + owned items) and are both safer and higher-value.

The completer is injectable (default routes through model_router's research model),
so tests run offline with a fake — same pattern as brand_graph_research.py.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from services.fashion.brand_graph_research import parse_json_array
from services.mart.harness.specs import ProductSpec

logger = logging.getLogger(__name__)

Completer = Callable[[str], Awaitable[str]]

_GEN_TASK = "research_extraction"  # gpt-4o-mini via model_router (same as brand research)
_ORIGINS = ("gap", "affinity", "enhancement")
# Per-posture budget CEILING (deterministic backstop): the model honors posture only
# loosely, so clamp any returned budget_max above the posture's cap. taste != budget —
# a student gets "the look at his price", not a $200 ceiling. premium is effectively
# uncapped. A cap, not a target: a well-priced item below it is still the right pick.
_POSTURE_CAP = {"value": 150, "student": 130, "mid": 300, "premium": 900}


async def _default_completer(prompt: str) -> str:
    from services.llm.model_router import get_client, get_model_for_task

    client = get_client(_GEN_TASK)
    model = get_model_for_task(_GEN_TASK)
    resp = await client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.5,
        max_tokens=2000,
    )
    return resp.choices[0].message.content or ""


def build_generation_prompt(profile: dict[str, Any], *, n: int = 7) -> str:
    """Pure + deterministic given (profile, n) — so it doubles as a cache key."""
    gender = profile.get("gender", "men")
    taste = profile.get("taste_identity", "")
    owns = profile.get("owns", []) or []
    posture = profile.get("budget_posture", "mid")
    owns_str = "; ".join(owns) if owns else "nothing mentioned yet"
    return (
        f"You are Eura, a sharp personal stylist building a CURATED SHOPPING FEED for a {gender}'s "
        f"account. You know this about him:\n"
        f"- Taste / aesthetic: {taste}\n"
        f"- Already owns: {owns_str}\n"
        f"- Budget posture: {posture}. Each budget_max is a CEILING that must fit it — "
        f"value: ~$30-90, a key piece up to $150; mid: ~$50-150, a key piece up to $250; "
        f"premium: invests, $150-500+; student: wants THE LOOK cheaply, ~$20-80, a rare "
        f"splurge up to $120.\n\n"
        f"Propose {n} items for his feed. Each item has an ORIGIN — and you MUST include a MIX, "
        f"not only gaps:\n"
        f"- gap: a missing ESSENTIAL he should own. Be CONSERVATIVE — only an obvious hole, never "
        f"invented from silence (not-mentioned != missing).\n"
        f"- affinity: 'this is so you' — aligned to his aesthetic, fills no gap, the piece he didn't "
        f"know he wanted. Reason from his TASTE.\n"
        f"- enhancement: levels up or completes something he ALREADY owns. Reason from his OWNS list.\n\n"
        f"Rules: taste tier != budget tier — give 'the look at his price', never over-budget brands "
        f"(budget is a CEILING). Each `query` is an EFFECTIVE search string (specific garment + "
        f"material/style, e.g. 'waxed cotton field jacket' not 'a jacket'). Men's items only.\n\n"
        f"Respond ONLY with a JSON array of {n} objects:\n"
        f'[{{"category": "outerwear", "query": "waxed cotton field jacket", "intent": "vouched", '
        f'"budget_max": 200, "origin": "gap", "rationale": "one sentence in your voice on why him, why now"}}]\n'
        f"category: one of outerwear/knitwear/shirts/denim/trousers/chinos/sneakers/boots/tees/"
        f'sweatshirts/accessories. intent: "vouched" (you recommend the kind of thing) or "open" '
        f"(a specific named product). budget_max: a USD integer ceiling fit to the category + posture."
    )


def _coerce_need(d: dict[str, Any], profile: dict[str, Any], idx: int) -> ProductSpec | None:
    """Turn one model object into a ProductSpec Need, or None if unusable."""
    query = (d.get("query") or "").strip()
    if not query:
        return None
    category = (d.get("category") or "").strip() or "uncategorized"
    intent = d.get("intent") if d.get("intent") in ("open", "vouched") else "vouched"
    origin = d.get("origin") if d.get("origin") in _ORIGINS else "affinity"
    try:
        budget = int(float(d.get("budget_max"))) if d.get("budget_max") is not None else None
    except (TypeError, ValueError):
        budget = None
    # Backstop the loosely-honored posture: clamp an over-posture ceiling down.
    cap = _POSTURE_CAP.get(profile.get("budget_posture", "mid"))
    if budget and cap:
        budget = min(budget, cap)
    constraints: dict[str, Any] = {"currency": "USD"}
    if budget:
        constraints["budget_max"] = budget
    return ProductSpec(
        spec_id=f"gen_{category}_{idx}",
        query=query,
        intent=intent,
        category=category,
        constraints=constraints,
        user_context={"gender": profile.get("gender", "men"), "taste_identity": profile.get("taste_identity", "")},
        origin=origin,
        rationale=(d.get("rationale") or "").strip(),
    )


async def generate_needs(
    profile: dict[str, Any], *, completer: Completer | None = None, n: int = 7
) -> list[ProductSpec]:
    """Profile -> a mixed-origin set of feed Needs. Returns [] on a bad/empty model
    response (the caller can fall back to stubbed needs) rather than raising."""
    fn = completer or _default_completer
    raw = await fn(build_generation_prompt(profile, n=n))
    objs = parse_json_array(raw)
    needs = [s for i, d in enumerate(objs) if (s := _coerce_need(d, profile, i))]
    if not needs:
        logger.warning("need_generator: model returned no usable needs")
    return needs
