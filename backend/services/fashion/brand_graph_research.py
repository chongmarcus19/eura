"""Brand-graph research — Eura's model generating + enriching brand candidates,
then handing them to the deterministic vetter.

This is the LLM half of the intake pipeline (the validate/dedup half lives in
brand_graph_intake). It's what makes "Eura's vetting process" real: Eura's routed
model proposes brands for an aesthetic, or turns a bare brand NAME into a full
schema candidate, and the deterministic vetter then says NEW / DUP / INVALID. It's
also the front door to the dynamic-research path — "vet this brand I don't know"
is exactly enrich -> validate -> hedge.

The LLM call is injectable (`completer`) so every caller can be unit-tested
offline; the default routes through model_router's `research_extraction` task
(gpt-4o-mini), the same way the taste judge routes its call. LLM knowledge only
for now — web grounding (Tavily/Kimi) is the dynamic-research build.

READ-ONLY over the live graph. Nothing here writes brand_graph.jsonl; the optional
vetting log is a SEPARATE training-data file (candidate -> human decision).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from services.fashion.brand_graph_intake import (
    _slugify,
    build_generation_prompt,
    review_batch,
)
from services.mart.harness.domains import is_known_dropship, is_low_credibility_brand, is_value_brand

logger = logging.getLogger(__name__)

# An async completer: prompt -> raw model text. Default uses Eura's routed model.
Completer = Callable[[str], Awaitable[str]]
# A sync searcher: brand name -> Tavily-shaped result dict. Default uses Tavily.
Searcher = Callable[[str], dict]

_RESEARCH_TASK = "brand_intake_research"  # claude-sonnet-4-6 via model_router (frontier; #103.4)

# Honest preface for value / fast-fashion brands — "advise once, then concede".
# Surfaced by the judgment; the coaching/Mart layer decides WHEN to show it (only
# on a budget / fast-fashion-preference / low-stakes-function signal).
VALUE_CAVEAT = (
    "Cheap and convenient, but quality and longevity will be lower — fine if budget's "
    "tight or you specifically want fast fashion. Check the listing reviews first."
)

_ENRICH_PROMPT = (
    "You are cataloguing a menswear brand for a curated style graph.\n"
    "Brand: {name}\n\n"
    "Return ONLY a single JSON object with these fields (no prose, no markdown):\n"
    '  "brand": lowercase_snake_case slug\n'
    '  "full_name": display name\n'
    '  "aliases": [] alternate names users might say\n'
    '  "tier": one of entry | entry_plus | accessible | premium | luxury (or X_to_Y)\n'
    '  "price_range": "$min-max" for the brand\'s core pieces\n'
    '  "taste_directions": the DISTINCTIVE style tags from [{tastes}] (avoid casual-default unless apt)\n'
    '  "best_categories": what they\'re genuinely good at, from [{cats}]\n'
    '  "skip_categories": what NOT to buy from them\n'
    '  "adjacencies": [] sibling brands at a similar position\n'
    '  "url": the real brand homepage\n'
    '  "source_why": ONE line on what this brand is / who it\'s for\n'
    '  "confidence": high | medium | low (your certainty on tier/price/fit)\n\n'
    "Use ONLY the vocab given. Do NOT invent eura_take or quality_note. If you don't "
    "recognize the brand, set confidence='low' and say so in source_why."
)


async def _default_completer(prompt: str) -> str:
    """Route the prompt through Eura's brand-intake model (frontier, via the shared
    provider-agnostic completer — Anthropic SDK under the new route)."""
    from services.llm.task_completer import complete

    return await complete(_RESEARCH_TASK, prompt, max_tokens=3000, temperature=0.4)


def _strip_fence(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t.split("\n", 1)[-1] if "\n" in t else t
        if t.lstrip().lower().startswith("json"):
            t = t.lstrip()[4:]
    return t.strip()


def parse_json_array(content: str) -> list[dict[str, Any]]:
    """Parse a JSON array of candidate objects out of model text (tolerates fences
    and leading prose). Returns [] on failure rather than raising."""
    t = _strip_fence(content)
    try:
        data = json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\[.*\]", t, re.DOTALL)
        if not m:
            logger.warning("brand research: no JSON array found in model output")
            return []
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return []
    if isinstance(data, dict):
        data = data.get("brands") or data.get("candidates") or [data]
    return [d for d in data if isinstance(d, dict)]


def parse_json_object(content: str, *, fallback_name: str = "") -> dict[str, Any]:
    """Parse a single candidate object from model text. On failure, returns a
    minimal stub so the vetter still reports it (as INVALID) rather than dropping it."""
    t = _strip_fence(content)
    try:
        obj = json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.DOTALL)
        obj = json.loads(m.group(0)) if m else {}
    if not isinstance(obj, dict):
        obj = {}
    if not obj.get("brand") and (obj.get("full_name") or fallback_name):
        obj["brand"] = _slugify(obj.get("full_name") or fallback_name)
    if fallback_name and not obj.get("full_name"):
        obj["full_name"] = fallback_name
    return obj


async def generate_candidates(
    aesthetic: str, count: int = 20, *, completer: Completer | None = None, graph: Any = None
) -> list[dict[str, Any]]:
    """Eura proposes `count` brand candidates for an aesthetic (exact schema)."""
    prompt = build_generation_prompt(aesthetic, count, graph)
    raw = await (completer or _default_completer)(prompt)
    return parse_json_array(raw)


# --- Web grounding (Tavily) — confidence-gated, reuses the coaching search layer --
# When Eura's model is unsure about a brand, ground the facts in real editorial
# instead of trusting model memory (which guesses price/tier and can't see new
# brands). search_brand is editorial-allowlisted, so a real brand returns sources
# and an obscure/scam one returns 0 — that footprint is REPORTED, not punitive
# (per policy: 0 sources == "obscure", not "fake"; it escalates to a Kimi deep
# check, it doesn't auto-lower is_real).

_GROUND_REFINE_PROMPT = (
    "Correct this brand record using the editorial sources below — fix price_range, "
    "tier, url, categories to match what the sources say; keep the JSON shape.\n\n"
    "Current record: {candidate}\n\n"
    "Editorial sources:\n{content}\n\n"
    "STRICT constraints (the record is rejected otherwise):\n"
    "- tier MUST be exactly one of [{tiers}] (or X_to_Y). Do NOT invent tiers like "
    "'heritage' or 'mid-range' — map to the nearest allowed value.\n"
    "- price_range MUST be USD in the form '$min-max' (convert if a source quotes "
    "another currency).\n"
    "- best_categories MUST come from [{cats}].\n"
    "Return ONLY the corrected JSON object. Do NOT write eura_take or quality_note."
)


def _default_searcher(name: str) -> dict:
    """Tavily brand search via the existing coaching search layer. On failure
    (no TAVILY_API_KEY, network, import) returns `unavailable` — distinct from a
    successful search that found nothing, so the caller doesn't mistake "couldn't
    check" for "no footprint"."""
    try:
        from services.fashion.tavily_search import TavilyFashionSearch

        return TavilyFashionSearch(api_key=os.getenv("TAVILY_API_KEY")).search_brand(name)
    except Exception as e:  # missing key / network / import
        logger.warning(f"brand grounding: Tavily unavailable for {name!r}: {e}")
        return {"success": False, "results": [], "unavailable": True}


def _ground_unavailable(res: dict) -> bool:
    """True if the search did not actually run (no key / error) — as opposed to
    running and returning zero results."""
    return bool(res.get("unavailable")) or res.get("success") is False


def _should_ground(candidate: dict[str, Any], force_ground: bool) -> bool:
    """Gate: ground only when Eura is unsure (low/blank confidence) or forced. Known
    high-confidence brands skip it to save Tavily credits."""
    if force_ground:
        return True
    return str(candidate.get("confidence", "")).strip().lower() in ("", "low")


async def _ground(name: str, searcher: Searcher | None) -> dict[str, Any]:
    """Run the Tavily brand search (off the event loop) and summarize the footprint.

    Returns `available=False` when the search couldn't run (no key / error) — that
    is NOT a footprint signal, so it must not set needs_deep_check. Only a search
    that ran and returned zero results means "obscure" -> escalate."""
    fn = searcher or _default_searcher
    try:
        res = await asyncio.to_thread(fn, name)
    except Exception as e:
        res = {"success": False, "results": [], "unavailable": True, "error": str(e)}
    if not isinstance(res, dict) or _ground_unavailable(res):
        return {"available": False, "editorial_sources": None, "sources": [], "content": "", "needs_deep_check": False}
    results = res.get("results", [])
    urls = [r.get("url", "") for r in results if isinstance(r, dict) and r.get("url")]
    content = "\n\n".join(
        ((r.get("content") or r.get("raw_content") or "")[:1500]) for r in results[:3] if isinstance(r, dict)
    )
    return {
        "available": True,
        "editorial_sources": len(results),
        "sources": urls,
        "content": content,
        # Tavily editorial is allowlisted -> 0 sources means "obscure" (escalate to
        # a Kimi deep-check), NOT proof of "fake". Reported, never auto-penalized.
        "needs_deep_check": len(results) == 0,
    }


async def enrich_brand(
    name: str,
    *,
    completer: Completer | None = None,
    searcher: Searcher | None = None,
    force_ground: bool = False,
) -> dict[str, Any]:
    """Turn a bare brand NAME into a full schema candidate via Eura's model.

    Confidence-gated grounding: if the first-pass enrichment is low/blank confidence
    (or force_ground), run a Tavily brand search and refine price/tier/url/categories
    against real editorial, attaching footprint metadata (editorial_sources, sources,
    needs_deep_check). High-confidence known brands skip grounding."""
    from services.fashion.brand_graph_schema import BASE_TIERS, CANONICAL_CATEGORIES, TASTE_DIRECTIONS

    cats_str = ", ".join(sorted(CANONICAL_CATEGORIES))
    prompt = _ENRICH_PROMPT.format(
        name=name,
        cats=cats_str,
        tastes=", ".join(sorted(TASTE_DIRECTIONS)),
    )
    raw = await (completer or _default_completer)(prompt)
    candidate = parse_json_object(raw, fallback_name=name)

    if not _should_ground(candidate, force_ground):
        return candidate

    grounding = await _ground(name, searcher)
    if not grounding.get("available"):
        # Grounding couldn't run (no TAVILY_API_KEY / error). Leave the candidate as
        # the model's best guess; do NOT claim a 0 footprint or a deep-check.
        candidate["grounded"] = False
        return candidate
    candidate["editorial_sources"] = grounding["editorial_sources"]
    candidate["sources"] = grounding["sources"]
    candidate["grounded"] = True
    if grounding.get("needs_deep_check"):
        candidate["needs_deep_check"] = True  # Tavily ran, found nothing -> Kimi escalation

    if grounding.get("content"):
        refine_prompt = _GROUND_REFINE_PROMPT.format(
            candidate=json.dumps(candidate),
            content=grounding["content"][:4000],
            tiers=", ".join(sorted(BASE_TIERS)),
            cats=cats_str,
        )
        refined = parse_json_object(await (completer or _default_completer)(refine_prompt), fallback_name=name)
        for k, v in refined.items():
            if v not in (None, "", []):  # let sourced fields overwrite guesses
                candidate[k] = v
    return candidate


# --- Judgment stage — the genuinely "Eura" part of vetting ----------------------
# Structural review (validate + dedup) only tells you a candidate is well-formed
# and new. This stage answers the two questions that actually decide a vouch:
#   is_real      — an established brand with its own products + returns, NOT a
#                  dropshipper / white-label reseller (the Pomuyoo/Cicinia trap).
#   worth_adding — distinctive and good enough to enter Eura's curated graph,
#                  not merely real.
# Mirrors the mart legitimacy design: a DETERMINISTIC dropship guard (the authored
# blocklist) the LLM can't override, plus Eura's model judgment + a hedged take.
# Still not a vouch — the human authors eura_take and merges.

_RECOMMENDATIONS = ("add", "watch", "reject")

_JUDGE_PROMPT = (
    "You are Eura, a taste-first menswear stylist deciding whether a brand belongs in your "
    "CURATED brand graph — the small set of labels you personally vouch for.\n\n"
    "Brand: {name}\n"
    "What's known so far: {summary}\n\n"
    "Judge it honestly and skeptically. Return ONLY a JSON object:\n"
    '  "is_real": true|false  (an established real brand with its own products and returns, '
    "NOT a dropshipper / white-label / marketplace reseller)\n"
    '  "legitimacy_note": one line on why it is or isn\'t real\n'
    '  "worth_adding": true|false  (distinctive and good enough to VOUCH for, not just real)\n'
    f'  "recommendation": one of {list(_RECOMMENDATIONS)}\n'
    '  "eura_take": YOUR genuine opinion on this brand, in your own stylist voice — what you\'d '
    "actually tell a user about it (who it's for, what's good, what to skip). 1-2 sentences.\n"
    '  "confidence": "high"|"medium"|"low"\n'
    '  "reason": one line justifying the recommendation\n\n'
    "RECOMMENDATION RULE: 'add' = a distinctive brand worth vouching for; 'watch' = a real, "
    "recognizable brand Eura should KNOW even if it's generic / not a style statement (Vans, "
    "Tommy Hilfiger, etc. — known, not vouched); 'reject' = ONLY for not-real / scam. A real "
    "brand is NEVER rejected for merely being common or un-cool — Eura still needs to know it.\n"
    "If you don't recognize the brand, give your best guess and set confidence low."
)


def _candidate_summary(c: dict[str, Any]) -> str:
    bits = [
        f"tier={c.get('tier', '?')}",
        f"price={c.get('price_range', '?')}",
        f"categories={c.get('best_categories', [])}",
        f"taste={c.get('taste_directions', [])}",
    ]
    if c.get("url"):
        bits.append(f"url={c['url']}")
    if c.get("source_why"):
        bits.append(f"why={c['source_why']}")
    return " | ".join(bits)


def _normalize_judgment(j: dict[str, Any]) -> dict[str, Any]:
    rec = str(j.get("recommendation", "")).strip().lower()
    return {
        "is_real": bool(j.get("is_real", False)),
        "legitimacy_note": str(j.get("legitimacy_note", "")),
        "worth_adding": bool(j.get("worth_adding", False)),
        "recommendation": rec if rec in _RECOMMENDATIONS else "watch",
        "eura_take": str(j.get("eura_take", "")),  # Eura's own genuine opinion (she vets it herself)
        "confidence": str(j.get("confidence", "")).strip().lower() or "low",
        "reason": str(j.get("reason", "")),
    }


async def judge_brand(candidate: dict[str, Any], *, completer: Completer | None = None) -> dict[str, Any]:
    """Eura's quality judgment on one candidate: is_real, worth_adding, her OWN take
    (eura_take — her genuine opinion in her voice), recommendation (add/watch/reject),
    plus value-tier + caveat and the grounding footprint. Two deterministic overrides
    beat the LLM: a known-SCAM hit -> reject; a known value/fast-fashion brand ->
    real-but-caveated (never a vouch). Editorial footprint is REPORTED, not punitive."""
    name = candidate.get("full_name") or candidate.get("brand") or ""
    brand = candidate.get("brand", "")
    url = candidate.get("url", "")
    prompt = _JUDGE_PROMPT.format(name=name, summary=_candidate_summary(candidate))
    raw = await (completer or _default_completer)(prompt)
    judgment = _normalize_judgment(parse_json_object(raw))

    # A REAL brand is never excluded for being common/un-cool — reject is for
    # not-real / scam only. A recognizable staple Eura should KNOW becomes 'watch'
    # (known, not vouched), so mainstream brands aren't dropped from the graph.
    if judgment["is_real"] and judgment["recommendation"] == "reject":
        judgment["recommendation"] = "watch"

    # Footprint passthrough — reported, never auto-penalizing is_real.
    if "editorial_sources" in candidate:
        judgment["editorial_sources"] = candidate["editorial_sources"]
    if candidate.get("needs_deep_check"):
        judgment["needs_deep_check"] = True  # Tavily=0 -> escalate to a Kimi deep check

    # Override 1 — authored known-SCAM blocklist beats the model (hard).
    if is_known_dropship(name, brand, url, candidate.get("source_why", "")):
        judgment.update(
            {
                "is_real": False,
                "worth_adding": False,
                "recommendation": "reject",
                "legitimacy_note": "on the authored known-scam blocklist (deterministic, overrides the model)",
                "dropship_flag": True,
                "value_tier": False,
                "caveat": "",
            }
        )
        return judgment
    judgment["dropship_flag"] = False

    # Override 2 — low-credibility retailer (SHEIN, Fashion Nova, Temu...): real goods,
    # but a stylist wouldn't vouch. domains.py ALREADY draws this line — SHEIN was moved
    # value -> LOW_CREDIBILITY there (8966acb) with the note "a stylist wouldn't vouch" —
    # but judge_brand wasn't honoring it, so SHEIN fell through to the model and came back
    # worth_adding=True. This closes that gap: same not-a-vouch posture as the value tier,
    # for the classification the feed already uses. Placed before the value check because
    # the two name-sets are disjoint; order only fixes precedence if that ever changes.
    if is_low_credibility_brand(name, brand, url):
        judgment.update(
            {
                "is_real": True,
                "worth_adding": False,
                "recommendation": "watch",
                "legitimacy_note": "real-but-untrusted low-credibility retailer — a stylist wouldn't vouch",
                "value_tier": False,
                "low_credibility_flag": True,
                "caveat": VALUE_CAVEAT,
            }
        )
        return judgment
    judgment["low_credibility_flag"] = False

    # Override 3 — cheap-but-real value / fast-fashion: real, but never a taste vouch.
    # Eura should KNOW it (is_real True) and may recommend it WITH a caveat, only on a
    # budget/preference/function signal — so worth_adding stays False, rec -> watch.
    if is_value_brand(name, brand, url):
        judgment.update(
            {
                "is_real": True,
                "worth_adding": False,
                "recommendation": "watch",
                "legitimacy_note": "cheap-but-real fast-fashion (value tier) — real goods, not a scam",
                "value_tier": True,
                "caveat": VALUE_CAVEAT,
            }
        )
    else:
        judgment["value_tier"] = False
        judgment["caveat"] = ""
    return judgment


# Bound concurrent LLM calls so a list of brands finishes fast (under the MCP/Desktop
# tool timeout) without hammering the model's rate limits. ~2 calls/brand (enrich +
# judge) serially blows past the timeout and drops the stdio server; parallelism fixes it.
_MAX_CONCURRENCY = 5


async def _attach_judgment(report: dict[str, Any], completer: Completer | None) -> dict[str, Any]:
    """Judge the NEW rows (Eura forms her take) — in parallel, bounded. A single
    brand erroring is logged and skipped, never crashes the batch."""
    sem = asyncio.Semaphore(_MAX_CONCURRENCY)
    new_rows = [r for r in report.get("rows", []) if r.get("status") == "NEW"]

    async def _judge_one(r: dict[str, Any]) -> None:
        async with sem:
            try:
                r["judgment"] = await judge_brand(r["candidate"], completer=completer)
            except Exception as e:  # one bad brand must not sink the whole call
                logger.warning(f"judge_brand failed for {r.get('brand')!r}: {e}")
                r["judgment"] = {}

    await asyncio.gather(*(_judge_one(r) for r in new_rows))
    return report


async def propose_and_vet(
    aesthetic: str,
    count: int = 20,
    *,
    completer: Completer | None = None,
    graph: Any = None,
    with_judgment: bool = True,
) -> dict[str, Any]:
    """Generate a batch for an aesthetic, vet it structurally, then judge the NEW
    ones (is_real / worth_adding / recommendation). with_judgment adds one LLM call
    per NEW candidate; set False for a structure-only pass."""
    candidates = await generate_candidates(aesthetic, count, completer=completer, graph=graph)
    report = review_batch(candidates, graph)
    report["aesthetic"] = aesthetic
    if with_judgment:
        await _attach_judgment(report, completer)
    return report


async def vet_brands(
    brands: list[Any],
    *,
    completer: Completer | None = None,
    searcher: Searcher | None = None,
    graph: Any = None,
    with_judgment: bool = True,
    force_ground: bool = False,
    stage: bool = False,
    staging_path: Any = None,
) -> dict[str, Any]:
    """Vet a list of brand NAMES (Eura enriches each, confidence-gated grounding) and/
    or full candidate dicts, then judge the NEW ones for legitimacy + vouch-worthiness.

    stage=True writes the real keepers to the staging buffer (each with Eura's own
    take) — this is the 'feed a curated list of household names -> stage as coverage'
    path, the explicit-list analogue of propose_brands. Report gains a 'staged' key.

    Names are enriched in PARALLEL (bounded) so a 10-15 list finishes in seconds."""
    sem = asyncio.Semaphore(_MAX_CONCURRENCY)

    async def _enrich_one(b: Any) -> dict[str, Any] | None:
        if isinstance(b, dict):
            return b
        if not isinstance(b, str):
            return None
        async with sem:
            try:
                return await enrich_brand(b, completer=completer, searcher=searcher, force_ground=force_ground)
            except Exception as e:  # a bad name shouldn't drop the whole list
                logger.warning(f"enrich_brand failed for {b!r}: {e}")
                return None

    results = await asyncio.gather(*(_enrich_one(b) for b in brands))
    candidates: list[dict[str, Any]] = [c for c in results if isinstance(c, dict)]
    report = review_batch(candidates, graph)
    if with_judgment:
        await _attach_judgment(report, completer)
    if stage:
        from services.fashion.brand_graph_merge import _STAGING, stage_report

        report["staged"] = stage_report(report, staging_path=staging_path or _STAGING)
    return report


async def vouch_brand(
    name: str,
    user_take: str,
    *,
    completer: Completer | None = None,
    searcher: Searcher | None = None,
    force: bool = False,
    overrides: dict[str, Any] | None = None,
    staging_path: Any = None,
    graph_path: Any = None,
) -> dict[str, Any]:
    """Add YOUR (developer) take to a brand you wear. user_take is your personal POV
    — "I wear this and why" — kept SEPARATE from eura_take (Eura's own opinion, which
    she generates when she vets the brand). Vouching is yours to choose; Eura never
    nominates it. Three cases:
      (A) already in the graph -> add your user_take in place (no-clobber unless force),
      (B) sitting in staging    -> add your user_take + merge it,
      (C) brand new             -> Eura sources it (generates her eura_take + grounds),
                                   then merges it carrying both takes.
    A real brand only — if Eura flags a brand-new name as not-real/scam, it's refused."""
    from services.fashion.brand_graph_intake import to_staging_record
    from services.fashion.brand_graph_merge import (
        _GRAPH,
        _STAGING,
        add_user_take,
        find_in_graph,
        merge_record,
        vouch_staged,
    )

    if not user_take.strip():
        return {"ok": False, "reason": "a vouch needs a user_take — your POV on the brand"}
    gpath = graph_path if graph_path is not None else _GRAPH
    spath = staging_path if staging_path is not None else _STAGING
    slug = _slugify(name)

    # Case A — already in the graph: add your take in place (Eura's take is untouched).
    if find_in_graph(slug, gpath) is not None:
        return add_user_take(slug, user_take, force=force, graph_path=gpath)

    # Case B — sitting in staging. vouch_staged returns 'error' only when it's not in
    # staging -> fall through to the brand-new path.
    staged = vouch_staged(slug, user_take, staging_path=spath, graph_path=gpath)
    if "error" not in staged:
        return staged

    # Case C — brand new: Eura sources it (enrich + ground), forms HER take (judge),
    # then merges with your user_take. Refuse if she can't vouch it's real.
    candidate = await enrich_brand(name, completer=completer, searcher=searcher, force_ground=True)
    if overrides:
        candidate.update(overrides)
    judgment = await judge_brand(candidate, completer=completer)
    if not judgment.get("is_real"):
        return {"ok": False, "reason": f"Eura flags {name!r} as not-real ({judgment.get('legitimacy_note', '')})"}
    rec = to_staging_record(candidate)
    rec["eura_take"] = judgment.get("eura_take", "")  # Eura's own opinion
    rec["user_take"] = user_take  # yours
    return merge_record(rec, graph_path=gpath)


# Shared docs so the definitions + order live in the summary doc itself (and in
# the standalone intake_guide()), not just in someone's head.
_LEGEND = (
    "**Legend** — two separate opinions per brand:\n"
    "- **eura_take** — Eura's OWN genuine opinion, which she generates when she vets the brand. "
    "Every brand she sources carries one. This is hers, not yours.\n"
    "- **user_take** — YOUR developer POV: 'I wear this and why', in your own voice. Optional; you "
    "add it via `vouch_brand` for brands you actually own. Separate from Eura's take.\n"
    "- **add/watch** — Eura's hint on whether a brand is distinctive (add) or just a known staple "
    "(watch). A hint only — it does NOT decide what you vouch.\n"
    "- **Skipped** — duplicate (already in the graph) or invalid (didn't pass schema).\n"
    "- **needs deep check** — Eura couldn't confirm the brand is real (0 editorial sources). Verify."
)
_WORKFLOW = (
    "**How to use these tools, in order**\n"
    '1. `propose_brands("<aesthetic>")` — Eura sources + vets + forms HER take + stages; read the summary.\n'
    "2. `merge_staging(dry_run=True)` — preview what would merge.\n"
    "3. `merge_staging()` — adds it all to the graph (each carries Eura's own take).\n"
    "4. `list_brands()` — the names, flagged by whether they have YOUR user_take yet.\n"
    '5. `vouch_brand("<brand you wear>", user_take="I wear this because...")` — add YOUR POV (works '
    "whether the brand is already in the graph, in staging, or brand-new)."
)


def intake_guide() -> str:
    """The standalone how-to: what vouch/known/skipped mean + the tool order."""
    return f"# Brand intake — guide\n\n{_LEGEND}\n\n{_WORKFLOW}"


def summarize_report(report: dict[str, Any]) -> str:
    """Human-readable markdown summary of a vet report — grouped into vouch (add,
    needs your take) / known (watch, merge as-is) / skipped, with price, footprint,
    and Eura's hedged view, plus the legend + tool order. The 'summary doc'."""
    s = report.get("summary", {})
    title = report.get("aesthetic", "batch")
    lines = [
        f"# Brand intake — {title}",
        "",
        f"{s.get('total', 0)} candidates · {s.get('new', 0)} new · {s.get('dup', 0)} dup · {s.get('invalid', 0)} invalid",
        "",
        _LEGEND,
    ]
    adds, watches, skipped = [], [], []
    for r in report.get("rows", []):
        c = r.get("candidate", {})
        j = r.get("judgment") or {}
        name = r.get("full_name") or r.get("brand")
        if r.get("status") != "NEW":
            tag = r["status"] + (f" ({r['dedup_detail']})" if r.get("dedup") not in (None, "new") else "")
            skipped.append(f"- {name} — {tag}")
            continue
        line = f"- **{name}** — {c.get('tier', '?')} {c.get('price_range', '?')} · {j.get('recommendation', '?')}"
        src = c.get("editorial_sources")
        if src is not None:
            line += f" · {src} sources"
        if j.get("needs_deep_check"):
            line += " · needs deep check"
        if j.get("eura_take"):
            line += f"\n  - _{j['eura_take']}_"  # Eura's own take
        (adds if j.get("recommendation") == "add" else watches).append(line)
    if adds:
        lines += ["", f"## Eura's picks — {len(adds)} (distinctive — vouch if you wear them)", *adds]
    if watches:
        lines += ["", f"## Known staples — {len(watches)} (merge as coverage)", *watches]
    if skipped:
        lines += ["", f"## Skipped — {len(skipped)}", *skipped]
    lines += ["", "---", "", _WORKFLOW]
    return "\n".join(lines)


# --- Training-data tap ----------------------------------------------------------
# Every proposal/vet row and every human decision can be appended to a JSONL, so
# the accumulated (candidate -> accept/reject) pairs become a labeled set to train
# an Eura vetting model later. SEPARATE from the curated graph.

_DEFAULT_LOG = "brand_vetting_log.jsonl"


def log_rows(report: dict[str, Any], *, source: str, path: str | Path | None = None) -> int:
    """Append each reviewed candidate (with its NEW/DUP/INVALID verdict) to the
    vetting log, decision left null for a later human label. Returns rows written."""
    path = Path(path or _DEFAULT_LOG)
    rows = report.get("rows", [])
    with path.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(
                json.dumps(
                    {
                        "source": source,
                        "brand": r.get("brand"),
                        "status": r.get("status"),
                        "errors": r.get("errors"),
                        "judgment": r.get("judgment"),  # is_real / worth_adding / recommendation
                        "candidate": r.get("candidate"),
                        "decision": None,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    return len(rows)


def record_decision(brand: str, decision: str, *, note: str = "", path: str | Path | None = None) -> dict[str, Any]:
    """Append a human accept/reject label for a brand to the vetting log."""
    decision = decision.strip().lower()
    if decision not in ("accept", "reject"):
        return {"error": "decision must be 'accept' or 'reject'"}
    path = Path(path or _DEFAULT_LOG)
    entry = {"source": "human_decision", "brand": brand, "decision": decision, "note": note}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return {"ok": True, **entry}
