"""Shop search planner — turn what the user ASKED into the searches a stylist would run.

WHY THIS EXISTS. The rules-based query is the garment noun the regexes can find, so everything
around it is dropped before retrieval: "Heading to Aspen for a ski trip, what jacket should I get"
searched `jacket`, and so did "I bike to work in Portland and it rains constantly". "Starting a tech
job in SF, find me a few work shirts" searched `work shirts` and shipped job-site workwear — while
the narrator, reading the cards afterwards, correctly said the answer was a clean OCBD. The judgment
existed; it ran after the search instead of before it (commerce probe 2026-09-15: 19 of 70 misses).

WHAT IT MAY AND MAY NOT DO. It writes 1-3 retail search phrases and a category for each. It never
owns the budget (the deterministic parser does), never names a brand the user did not say, and
never replaces what the user stated: every brand, colour, material, fit word and measurement in the
utterance must appear in a query or that query is never searched, and a plan left with none is
rejected so the caller keeps the rules-based query. That guard is deterministic on purpose — "Find me red pants" once came back as
"rugged workwear" because an inference outranked a fact (recommend.py, brand fidelity), and a
planner told to use the taste anchor is exactly the component that could do it again.

FAILURE IS SILENT AND SAFE. Timeout, bad JSON, no queries, or a dropped literal -> None, logged with
the reason. The caller's query is unchanged, so a planner outage is today's behaviour, never worse.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

logger = logging.getLogger(__name__)

TASK = "shop_query_planning"
_MAX_QUERIES = 3
_MAX_QUERY_WORDS = 8

# Cut and fit words a user states as a requirement. Not exhaustive — a word missing here is a
# literal the guard cannot protect, never one it wrongly enforces.
_FIT_WORDS = (
    "slim",
    "skinny",
    "relaxed",
    "straight",
    "wide",
    "baggy",
    "boxy",
    "oversized",
    "tapered",
    "cropped",
    "loose",
    "fitted",
    "athletic",
)
_PRICE_TOKENS = re.compile(
    r"(?:\b(?:under|below|less than|max|up to|around|about|no more than)\s+)?\$\s*\d[\d,]*"
    r"|\b(?:under|below|less than|max|up to|no more than)\s+\d[\d,]*"
    r"|\b\d[\d,]*\s*(?:dollars?|bucks?|usd)\b",
    re.IGNORECASE,
)
# Budget talk is not a literal and must not reach brand detection: "Budget's 300" once came back
# as a brand named "Budget" and was prepended to the query.
_BUDGET_CLAUSE = re.compile(
    r"\b(?:my\s+)?budget(?:'s|s|\s+is|\s+of|:)?(?:\s+(?:around|about|like))?\s*\$?\s*\d[\d,]*"
    r"|\b\d[\d,]*\s*(?:total|all[\s-]in|max|tops)\b",
    re.IGNORECASE,
)
# A word the user REJECTED is not a word the plan must carry: "slim jeans that aren't skinny".
_NEGATION = r"(?:not|no|never|isn'?t|aren'?t|don'?t|doesn'?t|without|nothing)"
Completer = Callable[[str, str, float], Awaitable[str]]


@dataclass(frozen=True)
class PlannedQuery:
    query: str
    category: str = ""


@dataclass(frozen=True)
class ShopPlan:
    action: str  # "search" | "clarify"
    queries: tuple[PlannedQuery, ...] = ()
    audience: str = "adult"  # "adult" | "kids"
    clarify_question: str = ""
    interpretation: str = ""
    category_changed: bool = False
    ms: int = 0


_SYSTEM = """You plan product searches for a menswear-first AI stylist. You do NOT talk to the user.
Return ONLY a JSON object:
{"action": "search" | "clarify",
 "queries": [{"query": "<2-6 words: the product a shopper types into Google Shopping>", "category": "<garment category, e.g. jacket, trousers, shirt, boots, belt>"}],
 "audience": "adult" | "kids",
 "clarify_question": "<one short question, only when action is clarify>",
 "interpretation": "<one short line: what you took the ask to mean>",
 "category_changed": true | false}

What a query is:
- A PRODUCT phrase: an item plus the attributes that decide it. Good: "insulated ski jacket", "linen camp collar shirt", "waterproof commuter rain jacket", "navy wool suit", "trail running shoes".
- Never conversational words ("something to wear", "stuff", "outfit", "for my trip", "that", "things").
- Never a season, month, city, event or occasion word ("fall", "october", "napa", "wedding", "coachella", "brunch"). Use those to CHOOSE the item and material, then leave them out.
- Never a price, budget or currency — the budget is filtered after the search. Never "mens"/"womens" — added downstream.

How to choose:
- Destination and season set the climate (Cancun is hot and humid; Aspen in winter is snow; Portland is rain; a desert festival is hot). An occasion sets the dress code (a bank interview is a navy or charcoal suit; a rehearsal dinner in Miami is a linen shirt or unstructured blazer; a tech office is oxford shirts, not workwear; an October vineyard wedding is a lightweight wool suit or sport coat).
- Every brand, colour, material, fit word and measurement the user SAID goes into every query, word for word. Never swap a stated word for a synonym.
- The taste anchor only fills what the user left open. It never replaces or adds to a stated colour, material, garment or fit.
- Never invent a brand. When the user switches brand ("try J.Crew instead"), use only the new one.
- One query per distinct item the user asked for ("a shirt and shorts" -> two). A broad ask ("hiking stuff", "basics", "summer stuff", "something to look more grown up") gets 2-3 queries for its core pieces. A single specific item gets exactly ONE query.
- A follow-up refines the prior query: "cheaper" / "more" / "in olive" keep its item and apply the change; "find me those" searches what the stylist just recommended in the recent turns.
- audience is "kids" only when the clothes are for a child ("boys rain jacket").
- action is "clarify" ONLY when the ask and the recent turns name no item, activity, place, occasion or style at all. Anything with an occasion, trip, activity or style is searchable — choose the pieces.
- category_changed is true when the item you search differs from the garment word the user used ("cover for the beach" -> "linen camp collar shirt")."""


# WHEN TO PLAN. The first live holdout run (3 runs x 29 cases) showed the planner adds nothing to a
# plain ask — "navy blazer", "rain jacket", "patagonia fleece" came back unchanged — while voice paid
# its ~0.8s on every one of them (+0.9s time to first word) and a couple of plain asks got worse
# ("cover for a beach" -> "lightweight beach shirt"). It earned its keep only where the ask carried
# context the rules drop: a trip, an occasion, a place, an activity, a life situation, a style, a
# vague noun, or a follow-up. So it runs only there.
_CONTEXT_CUES = re.compile(
    r"\b(?:wedding|interview|date|dinner|party|funeral|reunion|graduation|trip|vacation|holiday|honeymoon|"
    r"festival|concert|office|work|job|commute|commuting|brunch|gym|hike|hiking|camping|ski|skiing|beach|"
    r"pool|resort|travel|travell?ing|cruise|bachelor|bachelorette|rehearsal|ceremony|church|club|bar|"
    r"winter|summer|spring|fall|autumn|rain|rainy|snow|cold|hot|humid|weather|moved|moving|"
    r"dad|father|student|college|school|campus|grown|mature|older|younger|age|years? old|"
    r"vibe|style|aesthetic|similar|old money|streetwear|preppy|minimalist|workwear|gorpcore)\b",
    re.IGNORECASE,
)
_VAGUE_NOUNS = re.compile(
    r"\b(?:stuff|something|anything|things|thing|basics|clothes|clothing|outfit|outfits|gear|pieces|items|"
    r"options|wardrobe|fits)\b",
    re.IGNORECASE,
)
_FOLLOW_UP_CUES = re.compile(
    r"\b(?:cheaper|pricier|more|another|others|different|instead|those|these|similar|else|again|"
    r"that one|in (?:a|an)? ?\w+ colou?r)\b",
    re.IGNORECASE,
)
# A proper-noun place after a travel/location preposition: "heading to Aspen", "in Cancun", "for Napa".
_PLACE_CUE = re.compile(r"\b(?:to|in|at|for|from)\s+[A-Z][a-z]+", re.UNICODE)


def planning_reason(utterance: str, rules_query: str, *, has_prior: bool = False) -> str:
    """Why this ask needs the planner, or "" when the rules query already says it. Deterministic."""
    text = utterance or ""
    if not (rules_query or "").strip():
        return "no_rules_query"
    if _VAGUE_NOUNS.search(text):
        return "vague_noun"
    if _PLACE_CUE.search(text):
        return "place"
    if _CONTEXT_CUES.search(text):
        return "context"
    if has_prior and _FOLLOW_UP_CUES.search(text):
        return "follow_up"
    try:
        from services.mart.garment_vocab import split_shop_requests

        if len(split_shop_requests(text)) >= 2:
            return "multi_item"
    except Exception:  # noqa: BLE001
        pass
    return ""


def stated_literals(utterance: str) -> dict[str, list[str]]:
    """What the user SAID that a plan may not drop: brand, colour, material, fit, measurements."""
    text = _PRICE_TOKENS.sub(" ", _BUDGET_CLAUSE.sub(" ", utterance or ""))
    low = text.lower()
    out: dict[str, list[str]] = {"brand": [], "colour": [], "material": [], "fit": [], "measurement": []}
    try:
        from services.mart.recommend import _named_query_brands

        # Deduped case-insensitively: the detector returns both "Taylor Stitch" and "taylor stitch",
        # and a plain [:2] kept both spellings of ONE brand and dropped the second brand entirely.
        seen_norm: dict[str, str] = {}
        for b in _named_query_brands(text):
            seen_norm.setdefault(_norm(b), b)
        out["brand"] = list(seen_norm.values())[:2]
    except Exception:  # noqa: BLE001 — a guard that cannot read brands still guards the rest
        logger.debug("query_planner: brand detection unavailable", exc_info=True)
    try:
        from services.mart.garment_vocab import MATERIAL_MODIFIERS, WEIGHT_MODIFIERS, detected_colors

        out["colour"] = detected_colors(text)
        words = re.findall(r"[a-z][a-z\-]*", low)
        out["material"] = list(dict.fromkeys(w for w in words if w in MATERIAL_MODIFIERS or w in WEIGHT_MODIFIERS))
    except Exception:  # noqa: BLE001
        logger.debug("query_planner: vocab unavailable", exc_info=True)
    out["fit"] = [w for w in _FIT_WORDS if re.search(rf"\b{w}\b", low)]
    for kind in ("colour", "material", "fit"):
        out[kind] = [w for w in out[kind] if not _negated(low, w)]
    try:
        from services.mart.recommend import _query_measurements

        out["measurement"] = [f"{v:g}" for v in _query_measurements(text).values()]
    except Exception:  # noqa: BLE001
        pass
    return out


def _negated(low: str, word: str) -> bool:
    """True when every mention of `word` sits within three words after a negation."""
    mentions = list(re.finditer(rf"\b{re.escape(word)}\b", low))
    if not mentions:
        return False
    neg = re.compile(rf"\b{_NEGATION}\b(?:\W+\w+){{0,2}}\W+$")
    return all(neg.search(low[: m.start()]) for m in mentions)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _contains_brand(query: str, brand: str) -> bool:
    if _norm(brand) and _norm(brand) in _norm(query):
        return True
    # A multi-word span can carry a product line ("Zegna Oasi"); any 4+ letter word of it counts.
    return any(len(w) >= 4 and _norm(w) in _norm(query) for w in re.split(r"[\s&]+", brand or ""))


def _dropped_literal(query: str, literals: dict[str, list[str]]) -> str | None:
    low = (query or "").lower()
    brands = literals.get("brand") or []
    # With ONE named brand every query carries it. With two ("a Taylor Stitch shirt and Patagonia
    # shorts"), each item's query carries ITS brand, so a query must name at least one of them.
    if brands and not any(_contains_brand(query, b) for b in brands):
        return f"brand:{brands[0]}"
    for kind in ("colour", "material", "fit"):
        for word in literals.get(kind) or []:
            if not re.search(rf"\b{re.escape(word.lower())}", low):
                return f"{kind}:{word}"
    for num in literals.get("measurement") or []:
        if num not in low:
            return f"measurement:{num}"
    return None


def _clean(query: str) -> str:
    q = _PRICE_TOKENS.sub("", query or "")
    q = re.sub(r"\b(?:mens|men's|womens|women's)\b", "", q, flags=re.IGNORECASE)
    q = re.sub(r"\s+", " ", q).strip(" ,.;:-")
    return " ".join(q.split()[:_MAX_QUERY_WORDS])


def _multi_item(utterance: str, queries: list[PlannedQuery]) -> bool:
    """Extra queries are allowed only for a request that names or implies more than one item."""
    try:
        from services.mart.garment_vocab import split_shop_requests

        if len(split_shop_requests(utterance or "")) >= 2:
            return True
    except Exception:  # noqa: BLE001
        pass
    cats = {_norm(q.category) for q in queries if q.category}
    return len(cats) >= 2


def _invented_brand(query: str, allowed_text: str, seen_titles: list[str] | None = None) -> str | None:
    """A brand, or a product-line word copied off the cards, that neither the user nor a prior search named.

    Live holdout run: "show me more" after white sneakers became "Air Force 1 Triple White sneakers"
    — a model lifted from the cards, narrowing "more" to one shoe. The dropped-literal guard cannot
    see an ADDED word, so this is its mirror. Brands are read from the graph only (the lower-cased
    query carries no casing signal), because the loose position fallback reads a sentence-initial
    "Insulated" as a brand."""
    allowed = _norm(allowed_text)
    try:
        from services.mart.recommend import _named_query_brands

        for brand in _named_query_brands((query or "").lower()):
            if not any(len(w) >= 3 and _norm(w) in allowed for w in re.split(r"[\s&]+", brand)):
                return brand
    except Exception:  # noqa: BLE001
        pass
    if seen_titles:
        try:
            from services.mart.garment_vocab import COLOR_WORDS, GARMENT_NOUNS, MATERIAL_MODIFIERS, WEIGHT_MODIFIERS

            vocab = set(GARMENT_NOUNS) | set(COLOR_WORDS) | set(MATERIAL_MODIFIERS) | set(WEIGHT_MODIFIERS)
        except Exception:  # noqa: BLE001
            vocab = set()
        seen = " ".join(str(t) for t in seen_titles).lower()
        for tok in re.findall(r"[a-z0-9]+", (query or "").lower()):
            base = tok[:-1] if tok.endswith("s") else tok
            if len(tok) >= 3 and tok not in vocab and base not in vocab and _norm(tok) not in allowed:
                if re.search(rf"\b{re.escape(tok)}\b", seen):
                    return tok
    return None


def parse_plan(
    raw: str, utterance: str, *, ms: int = 0, allowed_brand_text: str = "", seen_titles: list[str] | None = None
) -> tuple[ShopPlan | None, str]:
    """(plan, reason). A None plan always carries the reason it was refused."""
    try:
        obj = json.loads(raw[raw.index("{") : raw.rindex("}") + 1])
    except Exception:  # noqa: BLE001
        return None, "bad_json"
    if not isinstance(obj, dict):
        return None, "bad_json"
    action = str(obj.get("action") or "search").strip().lower()
    audience = "kids" if str(obj.get("audience") or "").strip().lower() == "kids" else "adult"
    interpretation = str(obj.get("interpretation") or "").strip()[:160]
    category_changed = bool(obj.get("category_changed"))

    if action == "clarify":
        question = str(obj.get("clarify_question") or "").strip()
        if not question:
            return None, "clarify_without_question"
        return ShopPlan(action="clarify", clarify_question=question[:200], audience=audience, ms=ms), "clarify"

    queries: list[PlannedQuery] = []
    for item in obj.get("queries") or []:
        if isinstance(item, str):
            item = {"query": item}
        if not isinstance(item, dict):
            continue
        q = _clean(str(item.get("query") or ""))
        if q and q.lower() not in {p.query.lower() for p in queries}:
            queries.append(PlannedQuery(query=q, category=str(item.get("category") or "").strip()[:40]))
    if not queries:
        return None, "no_queries"

    literals = stated_literals(utterance)
    fixed: list[PlannedQuery] = []
    first_drop = ""
    for pq in queries:
        q = pq.query
        # A named brand the plan left out is PREPENDED rather than refused: it is the one literal
        # whose position in the phrase does not matter and whose absence is unambiguous.
        # Prepended only when exactly ONE brand was named: with two, which query belongs to which
        # brand is the model's call, and guessing put Taylor Stitch on the Patagonia shorts.
        _brands = literals.get("brand") or []
        if len(_brands) == 1 and not _contains_brand(q, _brands[0]):
            q = " ".join(f"{_brands[0]} {q}".split()[:_MAX_QUERY_WORDS])
        dropped = _dropped_literal(q, literals)
        invented = _invented_brand(q, f"{utterance} {allowed_brand_text}", seen_titles)
        if invented:
            dropped = dropped or f"invented_brand:{invented}"
        if dropped:
            # A query that lost a stated word is never searched. The others may still be good.
            first_drop = first_drop or dropped
            continue
        fixed.append(PlannedQuery(query=q, category=pq.category))
    if not fixed:
        return None, f"literal_dropped:{first_drop}"

    if not _multi_item(utterance, fixed):
        fixed = fixed[:1]
    return (
        ShopPlan(
            action="search",
            queries=tuple(fixed[:_MAX_QUERIES]),
            audience=audience,
            interpretation=interpretation,
            category_changed=category_changed,
            ms=ms,
        ),
        "none",
    )


def build_prompt(
    utterance: str,
    *,
    current_query: str = "",
    prior_queries: list[str] | None = None,
    seen_titles: list[str] | None = None,
    history: list[dict] | None = None,
    gender: str = "men",
    age: object = None,
    location: str = "",
    weather: str = "",
    season: str = "",
    occasion: str = "",
    taste_anchor: str = "",
) -> str:
    """The user message. Inputs are TEXT ONLY — never brand affinities or ledger brand scores, so a
    liked brand cannot leak into a query the user did not name."""
    turns = []
    for t in (history or [])[-4:]:
        if isinstance(t, dict):
            u, m = str(t.get("user") or "")[:200], str(t.get("mira") or "")[:200]
            turns.append(f"user: {u}\nstylist: {m}")
    # `current_query` (the rules-based extraction) is deliberately NOT shown. In the first live
    # holdout run gpt-4o-mini echoed it back on most turns ("nice sweater", "winter coat") — the
    # planner anchored on exactly the noun-only query it exists to improve on.
    del current_query
    lines = [
        f"User just said: {utterance!r}",
        f"Gender: {gender}",
    ]
    if age:
        lines.append(f"Age: {age}")
    if location:
        lines.append(f"Lives in: {location}")
    if season:
        lines.append(f"Season: {season}")
    if weather:
        lines.append(f"Weather: {weather}")
    if occasion:
        lines.append(f"Occasion in play: {occasion}")
    if taste_anchor:
        lines.append(f"Taste anchor (fills gaps only): {taste_anchor}")
    if prior_queries:
        lines.append(f"Prior search queries this session: {prior_queries[-3:]}")
    if seen_titles:
        lines.append(f"Items already shown: {[str(t)[:60] for t in seen_titles[:6]]}")
    if turns:
        lines.append("Recent conversation:\n" + "\n".join(turns))
    return "\n".join(lines)


# ONE CLIENT PER EVENT LOOP. `get_client` builds a new AsyncOpenAI (and a new connection pool) on
# every call, so each planning call paid a fresh TLS handshake. Measured on the EC2 box, 15 calls:
# fresh client p50 1.04s / p90 2.44s / max 3.69s; reused client p50 0.99s / p90 1.25s / max 1.33s.
# The fresh-client tail is what timed out 20 of 27 planner calls in the second holdout batch.
# Keyed by loop because an httpx async pool must not be shared across event loops.
_CLIENTS: dict[int, object] = {}


def _client():
    from services.llm.model_router import get_client

    loop_id = id(asyncio.get_running_loop())
    client = _CLIENTS.get(loop_id)
    if client is None:
        client = get_client(TASK, timeout=20.0)
        _CLIENTS[loop_id] = client
    return client


async def _default_completer(system: str, user: str, timeout: float) -> str:
    from services.llm.model_router import call_openai_adaptive, get_model_for_task

    client = _client()
    resp = await call_openai_adaptive(
        client.chat.completions.create,
        model=get_model_for_task(TASK),
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0.2,
        max_tokens=400,
        response_format={"type": "json_object"},
        timeout=timeout,
    )
    return resp.choices[0].message.content or ""


async def plan_shop_search(
    utterance: str,
    *,
    timeout: float,
    completer: Completer | None = None,
    **context,
) -> ShopPlan | None:
    """One planning call. None means "keep the rules-based query"; the reason is always logged."""
    t0 = time.monotonic()
    fn = completer or _default_completer
    try:
        raw = await asyncio.wait_for(fn(_SYSTEM, build_prompt(utterance, **context), timeout), timeout=timeout)
    except asyncio.TimeoutError:
        _log(t0, None, "timeout")
        return None
    except Exception as exc:  # noqa: BLE001 — a planner outage is today's behaviour, never worse
        _log(t0, None, f"error:{type(exc).__name__}")
        return None
    plan, reason = parse_plan(
        raw,
        utterance,
        ms=round((time.monotonic() - t0) * 1000),
        allowed_brand_text=" ".join(context.get("prior_queries") or []),
        seen_titles=context.get("seen_titles") or None,
    )
    _log(t0, plan, reason)
    return plan


def _log(t0: float, plan: ShopPlan | None, reason: str) -> None:
    try:
        from services.llm.model_router import get_model_for_task

        model = get_model_for_task(TASK)
    except Exception:  # noqa: BLE001
        model = "?"
    logger.info(
        "[PIPELINE] stage=shop_plan ms=%d model=%s action=%s queries=%s audience=%s fallback=%s",
        round((time.monotonic() - t0) * 1000),
        model,
        plan.action if plan else "-",
        [q.query for q in plan.queries] if plan else [],
        plan.audience if plan else "-",
        "none" if plan else reason,
    )
