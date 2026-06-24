"""Holistic feed judge (step 4) — "would a stylist send this?"

CD #63 Q3: the feed is a curated SET, not a search result, so don't reuse the
per-spec product grader (it scores items, not set composition). Start with a SINGLE
holistic 1-10 LLM judge — does a stylist actually send these 5-10 items to THIS
person — and only decompose into axes (diversity / coherence / gap-coverage / budget
/ stylist-would-send) later IF the holistic score proves inconsistent or opaque.

Injectable completer (fake in tests), same pattern as the need-generator.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from services.fashion.brand_graph_research import parse_json_object

logger = logging.getLogger(__name__)

Completer = Callable[[str], Awaitable[str]]

_JUDGE_TASK = "feed_judge"  # claude-sonnet-4-6 via model_router (board #138/#140 — mini/haiku
# rate every feed an 8; only sonnet discriminates, the calibration bar). Own route, NOT
# need_generator's, so the two steps are tuned/reverted independently.


async def _default_completer(prompt: str) -> str:
    # temperature 0 — the judge is an evaluation, deterministic is better than creative.
    from services.llm.task_completer import complete

    return await complete(_JUDGE_TASK, prompt, max_tokens=600, temperature=0.0)


def build_judge_prompt(feed_result: dict[str, Any], profile: dict[str, Any]) -> str:
    """Pure + deterministic given (feed, profile) — doubles as a cache key."""
    items = feed_result.get("feed", []) or []
    lines = [
        f"{i + 1}. [{it.get('category')}/{it.get('origin') or 'n/a'}] {it.get('title')} — "
        f"{it.get('brand') or '?'}, {it.get('price') or '?'} ({it.get('source') or '?'})"
        for i, it in enumerate(items)
    ]
    owns = ", ".join(profile.get("owns", []) or []) or "unknown"
    return (
        "You are a sharp personal stylist about to send a curated shopping feed to a client. "
        "Decide, in ONE holistic judgment, whether you'd actually send it.\n\n"
        f"CLIENT: {profile.get('gender', 'men')}, taste = {profile.get('taste_identity', '?')}, "
        f"owns = {owns}, budget posture = {profile.get('budget_posture', '?')}.\n\n"
        f"THE FEED ({len(items)} items):\n" + "\n".join(lines) + "\n\n"
        "Rate 1-10 how confidently you'd send THIS feed to THIS person. Judge it as a SET, not "
        "item-by-item: does it feel like one coherent wardrobe in his taste; a good category spread "
        "(not three of the same thing); a sensible mix of filling gaps AND discovery/elevation; "
        "everything in his budget; nothing off-taste, wrong-garment, or junk. A strong 'this is so "
        "you' pick counts in its FAVOR, not only gap coverage.\n\n"
        'Respond ONLY with JSON: {"score": <1-10>, "reasoning": "2-3 sentences", '
        '"issues": ["short phrase", ...]}'
    )


async def judge_feed(
    feed_result: dict[str, Any], profile: dict[str, Any], *, completer: Completer | None = None
) -> dict[str, Any]:
    """Holistic 1-10 verdict on an assembled feed. Returns {applicable: False} on a
    bad/empty model response rather than raising."""
    fn = completer or _default_completer
    raw = await fn(build_judge_prompt(feed_result, profile))
    obj = parse_json_object(raw)
    try:
        score10 = max(1.0, min(10.0, float(obj.get("score"))))
    except (TypeError, ValueError):
        logger.warning("feed_judge: model returned no usable score")
        return {"applicable": False, "reason": "judge returned no score"}
    return {
        "applicable": True,
        "score_10": round(score10, 1),
        "score": round(score10 / 10.0, 3),  # normalized, for parity with the other axes
        "reasoning": (obj.get("reasoning") or "").strip(),
        "issues": [str(x) for x in (obj.get("issues") or [])][:5],
    }
