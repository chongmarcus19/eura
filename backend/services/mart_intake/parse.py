"""Read the lines someone typed on eura.style/make and work out what to ask.

ONE CALL PER SET OF LINES. The page sends every line together (so the model can see that
"A trip" and "Italy in June" might be one thing) and fires it while the person is still
typing, so it must be fast: gpt-4o-mini, JSON mode, a short ceiling. Identical line sets
are answered from an in-process cache — the page re-asks on every pause.

THE OUTPUT IS UNTRUSTED UNTIL sanitize() HAS SEEN IT. The model can return the wrong
number of lines, invented keys, a question with no text, group indexes out of range.
sanitize() forces the shape the page and the review tool rely on, and drops anything
it can't make sense of rather than guessing.

WHAT IT IS FOR, BEYOND THE QUESTIONS. The result is saved with the submission as
`parsed`: the structured brief the founders curate from in the 48h window, and later
the input to automated sourcing. So `facts` matter as much as `question`.
"""

from __future__ import annotations

import json
import logging
from collections import OrderedDict
from typing import Any

logger = logging.getLogger(__name__)

TASK = "mart_brief_parse"
MAX_LINES = 6
MAX_LINE_CHARS = 300
_TIMEOUT_S = 8.0
_CACHE_MAX = 512

KINDS = ("trip", "work", "gym", "shoes", "item", "event", "everyday", "general")
FACT_KEYS = ("destination", "dates", "activity", "dress_code", "training", "item", "colors", "style", "occasion")

SYSTEM_PROMPT = """You help a personal shopping service understand what someone is shopping for.
They wrote one line per thing they want. Each line will become its own small store of
clothing finds, curated by people within 48 hours.

For EACH line, return:
- kind: one of trip, work, gym, shoes, item, event, everyday, general
- facts: only what the line actually states, as short strings. Keys you may use:
  destination, dates, activity, dress_code, training, item, colors, style, occasion.
  Never guess a fact the line does not state.
- question: at most ONE short follow-up question, or null. Ask only when the answer would
  change what we shop for, and never ask for something the line already says.
  Never ask about budget or sizes (we ask those separately). Plain words, under 12 words.
- placeholder: an example answer to your question that fits THIS line, starting "e.g. ".
  null when question is null.

Then GROUPS: lines that clearly describe the same trip, event or occasion, so the person
might want them as one store. Only group lines that cannot conflict (e.g. different
destinations or dates are different trips). Give a confidence from 0 to 1.

Return JSON exactly like:
{"lines": [{"kind": "...", "facts": {...}, "question": "...", "placeholder": "e.g. ..."}],
 "groups": [{"lines": [0, 2], "confidence": 0.7}]}
The "lines" array must have exactly one entry per input line, in the same order."""


def _user_message(lines: list[str]) -> str:
    return "\n".join(f"{i}. {line}" for i, line in enumerate(lines))


def _clean_str(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    return value[:limit] if value else None


def sanitize(data: Any, n_lines: int) -> dict[str, Any] | None:
    """Force the model's answer into the shape the page relies on. None if unusable."""
    if not isinstance(data, dict) or not isinstance(data.get("lines"), list):
        return None
    raw_lines = data["lines"]
    if len(raw_lines) != n_lines:
        # Misaligned answers would attach questions to the wrong line — worse than none.
        return None

    lines: list[dict[str, Any]] = []
    for raw in raw_lines:
        raw = raw if isinstance(raw, dict) else {}
        kind = raw.get("kind")
        kind = kind if kind in KINDS else "general"
        facts_in = raw.get("facts") if isinstance(raw.get("facts"), dict) else {}
        facts = {}
        for key in FACT_KEYS:
            val = _clean_str(facts_in.get(key), 80)
            if val:
                facts[key] = val
        text = _clean_str(raw.get("question"), 140)
        question = None
        if text:
            placeholder = _clean_str(raw.get("placeholder"), 100) or ""
            question = {"text": text, "placeholder": placeholder}
        lines.append({"kind": kind, "facts": facts, "question": question})

    groups: list[dict[str, Any]] = []
    for raw in data.get("groups") or []:
        if not isinstance(raw, dict) or not isinstance(raw.get("lines"), list):
            continue
        members = sorted({i for i in raw["lines"] if isinstance(i, int) and 0 <= i < n_lines})
        if len(members) < 2:
            continue
        try:
            confidence = float(raw.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        groups.append({"lines": members, "confidence": max(0.0, min(1.0, confidence))})
    # A line may only be in one group; first claim wins.
    seen: set[int] = set()
    unique_groups = []
    for g in groups:
        if seen.isdisjoint(g["lines"]):
            unique_groups.append(g)
            seen.update(g["lines"])

    return {"lines": lines, "groups": unique_groups}


_cache: OrderedDict[tuple[str, ...], dict[str, Any]] = OrderedDict()


def _cache_get(key: tuple[str, ...]) -> dict[str, Any] | None:
    hit = _cache.get(key)
    if hit is not None:
        _cache.move_to_end(key)
    return hit


def _cache_put(key: tuple[str, ...], value: dict[str, Any]) -> None:
    _cache[key] = value
    _cache.move_to_end(key)
    while len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)


async def _call_model(lines: list[str]) -> Any:
    """The one network call. Separate so tests replace exactly this and nothing else."""
    from services.llm.model_router import call_openai_adaptive, get_client, get_model_for_task

    client = get_client(TASK, timeout=_TIMEOUT_S)
    response = await call_openai_adaptive(
        client.chat.completions.create,
        model=get_model_for_task(TASK),
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _user_message(lines)},
        ],
        response_format={"type": "json_object"},
        temperature=0.2,
        max_tokens=900,
    )
    return json.loads(response.choices[0].message.content or "{}")


async def parse_lines(lines: list[str]) -> dict[str, Any] | None:
    """Parse a person's lines. None means "carry on without questions" — never raises."""
    key = tuple(lines)
    cached = _cache_get(key)
    if cached is not None:
        return cached
    try:
        data = await _call_model(lines)
    except Exception:
        logger.warning("[MART_INTAKE] parse call failed", exc_info=True)
        return None
    result = sanitize(data, len(lines))
    if result is None:
        logger.warning(f"[MART_INTAKE] parse output unusable for {len(lines)} lines")
        return None
    _cache_put(key, result)
    return result
