#!/usr/bin/env python3
"""Eura Mart Harness MCP — local stdio server.

Five tools: run_spec, run_spec_set, compare_engines, inspect_result, list_specs.
Routes through the real Mart search engine (SearchService) and the deterministic
grader. Mirrors eura_mcp/server.py (the coaching profile-injection harness).

Run from backend/ (so backend modules import cleanly):
    cd backend && python -m mart_mcp.server
Requires the backend's own env (.env): SERPAPI_KEY for live search, and
OPENAI_API_KEY (or the routed provider key) for the taste axis. Without a
SerpAPI key, SearchService returns mock data — fine for wiring, useless for a
real baseline.
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP, Image

# Make backend importable AND load its .env by ABSOLUTE path, so the server works
# regardless of the launcher's cwd (Claude Desktop does not reliably honor `cwd`).
_BACKEND = Path(__file__).parent.parent
sys.path.insert(0, str(_BACKEND))
load_dotenv(_BACKEND / ".env")

with contextlib.redirect_stdout(sys.stderr):
    from services.mart.harness import runner
    from services.mart.harness.specs import (
        ProductSpec,
        count_by_category,
        get_spec_set,
        list_spec_sets,
    )

mcp = FastMCP("eura-mart-harness")


def _build_spec(spec: dict[str, Any]) -> ProductSpec:
    """Build a ProductSpec from an MCP-supplied dict. Tolerates an `expected`
    sub-dict (ProductSpec.__post_init__ coerces it)."""
    known = {"spec_id", "query", "intent", "constraints", "user_context", "expected", "note", "category"}
    unknown = set(spec) - known
    if unknown:
        raise ValueError(f"Unknown spec fields: {sorted(unknown)}")
    payload = dict(spec)
    payload.setdefault("spec_id", "adhoc")
    if "query" not in payload:
        raise ValueError("spec must include a 'query'")
    return ProductSpec(**payload)


@mcp.tool()
async def run_spec(
    spec: dict[str, Any] | None = None,
    spec_id: str | None = None,
    set_id: str = "starter_v1",
    config: str = "raw_serpapi",
    with_taste: bool = True,
    check_links: bool = False,
) -> dict[str, Any]:
    """Run ONE product spec through Mart's real search path and grade it.

    Provide EITHER `spec` (a full inline spec dict: query, intent, constraints,
    user_context, optional expected{brand,must_include,must_exclude}) OR
    `spec_id` to pull a spec from a named set (default set_id='starter_v1').

    config: engine config name ('raw_serpapi' baseline, or 'brand_gate' — the
    vouched-intent selection ranker; open intent bypasses it to identical results).
    with_taste: run the LLM taste judge (needs an LLM key). check_links: HTTP-HEAD
    each link to grade resolution (slower, network). Returns graded axes +
    aggregate + the raw products + a result_id for inspect_result().
    """
    try:
        if spec is not None:
            target = _build_spec(spec)
        elif spec_id is not None:
            matches = [s for s in get_spec_set(set_id) if s.spec_id == spec_id]
            if not matches:
                return {"error": f"spec_id {spec_id!r} not in set {set_id!r}"}
            target = matches[0]
        else:
            return {"error": "provide either `spec` (inline) or `spec_id`"}
    except (ValueError, TypeError) as e:
        return {"error": str(e)}

    with contextlib.redirect_stdout(sys.stderr):
        return await runner.run_spec(target, config, with_taste=with_taste, check_links=check_links)


@mcp.tool()
async def run_spec_set(
    set_id: str = "starter_v1",
    config: str = "raw_serpapi",
    with_taste: bool = True,
    check_links: bool = False,
) -> dict[str, Any]:
    """Run a whole spec set through one engine config; return aggregate scores
    (mean overall, per-axis means, by-intent breakdown) + per-spec rows +
    result_ids. This is the baseline-measurement tool."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            return await runner.run_spec_set(set_id, config, with_taste=with_taste, check_links=check_links)
        except ValueError as e:
            return {"error": str(e)}


@mcp.tool()
async def compare_engines(
    set_id: str = "starter_v1",
    config_a: str = "raw_serpapi",
    config_b: str = "raw_serpapi",
    with_taste: bool = True,
    check_links: bool = False,
) -> dict[str, Any]:
    """Run the same spec set through two engine configs and report per-axis deltas
    (b - a). The headline A/B tool — e.g. compare_engines(config_a='raw_serpapi',
    config_b='brand_gate') settles the selection ranker by a number per axis."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            return await runner.compare_engines(
                set_id, config_a, config_b, with_taste=with_taste, check_links=check_links
            )
        except (ValueError, NotImplementedError) as e:
            return {"error": str(e)}


def _fmt_score(v: Any) -> str:
    """Format an axis score defensively: a float -> 2dp, anything else (None) -> n/a."""
    return f"{v:.2f}" if isinstance(v, (int, float)) else "n/a"


@mcp.tool()
async def preview_mart(
    query: str,
    taste_identity: str = "",
    gender: str = "men",
    budget_max: float | None = None,
    intent: str = "open",
    top_n: int = 5,
    currency: str = "USD",
    with_taste: bool = True,
) -> list:
    """Simulate a seeded user's Mart: search for `query` (the thing they want, OR what
    Eura would recommend them) under their `taste_identity` + `gender` + `budget_max`,
    run it through the LOCKED shipping engine (brand_gate_filtered), and return a SCORED
    visual board — a header with the run's scores, then the top item IMAGES each with a
    caption (title | brand | price | source). Use this to eyeball "what's actually in
    this user's Mart" — seed a persona, pick a need, see the real pictures + how it scores.

    gender: per-account attribute, "men" or "women" (default "men" for the men-first
    launch). Drives the gendered search + the garment hard-gate audience; other values
    are ignored. intent: 'open' (any source) or 'vouched' (taste fit). with_taste runs
    the LLM taste judge (degrades gracefully — scores show n/a — with no LLM key).
    """
    from services.mart.harness.preview import fetch_image_bytes
    from services.mart.harness.specs import ProductSpec

    user_context: dict[str, Any] = {}
    if taste_identity:
        user_context["taste_identity"] = taste_identity
    if gender in ("men", "women"):
        user_context["gender"] = gender

    try:
        spec = ProductSpec(
            spec_id="preview",
            query=query,
            intent=intent if intent in ("open", "vouched") else "open",
            constraints={"budget_max": budget_max, "currency": currency} if budget_max else {},
            user_context=user_context,
        )
    except (ValueError, TypeError) as e:
        return [f"error: {e}"]

    with contextlib.redirect_stdout(sys.stderr):
        # brand_gate_filtered is the LOCKED shipping config, so the board reflects what
        # we actually ship. with_taste scores it (judge degrades to n/a without a key).
        res = await runner.run_spec(spec, "brand_gate_filtered", with_taste=with_taste, check_links=False)
        products = res["products"][: max(1, top_n)]
        axes = res.get("axes", {})
        on_graph = axes.get("allowlist_compliance", {}).get("detail", {})

        def _axis(name: str) -> Any:
            return axes.get(name, {}).get("score")

        overall = (res.get("aggregate") or {}).get("overall")
        garment_rate = (axes.get("taste_alignment", {}).get("detail") or {}).get("garment_correct_rate")

        budget_str = f", <= {currency} {budget_max:g}" if budget_max else ""
        matched = on_graph.get("matched_brands", [])
        matched_str = f" ({', '.join(matched)})" if matched else ""
        scores_line = (
            f"scores [brand_gate_filtered]: overall {_fmt_score(overall)} | "
            f"taste {_fmt_score(_axis('taste_alignment'))} | "
            f"constraint {_fmt_score(_axis('constraint_satisfaction'))} | "
            f"legitimacy {_fmt_score(_axis('legitimacy'))}"
        )
        if garment_rate is not None:
            scores_line += f" | garment_correct {_fmt_score(garment_rate)}"
        header = (
            f"Mart preview — {query!r} ({gender}, taste: {taste_identity or 'none'}{budget_str})\n"
            f"{scores_line}\n"
            f"{on_graph.get('on_allowlist', 0)}/{on_graph.get('total', 0)} are brands Eura vouches for{matched_str}."
        )
        board: list = [header]
        for i, p in enumerate(products, 1):
            caption = f"{i}. {p['title'][:70]} | {p['brand'] or '?'} | {p['price'] or '?'} | {p['source'] or '?'}"
            board.append(caption)
            fetched = fetch_image_bytes(p.get("image_url", ""))
            if fetched:
                board.append(Image(data=fetched[0], format=fetched[1]))
    return board


def _feed_board(result: dict[str, Any]) -> list:
    """Render an assembled feed as a VISUAL board (header w/ scores + captions + images)
    so a human can evaluate the look, not just titles."""
    from services.mart.harness.preview import fetch_image_bytes

    j = result.get("judge") or {}
    who = result.get("who") or {}
    label = who.get("name") or who.get("persona_id") or "inline profile"
    tier = f", {who['tier']}" if who.get("tier") else ""
    head = (
        f"FEED — {label}{tier} ({result.get('profile', {}).get('taste_identity', '')})\n"
        f"judge {_fmt_score(j.get('score_10'))}/10 | item-score {_fmt_score(result.get('mean_item_score'))} | "
        f"size {result.get('size')} thin={result.get('thin')} | origins {result.get('origins')} | "
        f"covered {result.get('needs_covered')}/{result.get('needs_total')}\n"
        f"judge: {(j.get('reasoning') or 'n/a')}"
    )
    board: list = [head]
    for it in result.get("feed", []):
        board.append(
            f"[{it.get('origin') or '?'}] {(it.get('title') or '')[:64]} | {it.get('brand') or '?'} | "
            f"{it.get('price') or '?'} | {it.get('source') or '?'}  — {(it.get('rationale') or '')[:70]}"
        )
        fetched = fetch_image_bytes(it.get("image_url") or "")
        if fetched:
            board.append(Image(data=fetched[0], format=fetched[1]))
    return board


def _embed_images(items: list[dict[str, Any]]) -> None:
    """Base64 the (hotlink-protected) Google thumbnails into data URLs so downstream
    consumers — calibration reports, artifacts, app product cards — can render them
    without a 403 from Google's CDN (board #69). Mutates each item, adding `image_b64`.
    The MCP server already downloads these for the visual board; this just encodes them
    for the structured response. (Prod will still need a real image proxy in the
    sidecar — this is the cheapest version of the same fix.)"""
    import base64

    from services.mart.harness.preview import fetch_image_bytes

    for it in items:
        fetched = fetch_image_bytes(it.get("image_url") or "")
        if fetched:
            data, fmt = fetched
            it["image_b64"] = f"data:image/{fmt};base64," + base64.b64encode(data).decode("ascii")


@mcp.tool()
async def feed(
    persona_id: str = "",
    profile: dict[str, Any] | None = None,
    tier: str = "cold",
    top_n: int = 8,
    config: str = "brand_gate_filtered",
    with_taste: bool = True,
    judge: bool = True,
    visual: bool = True,
    log: bool = True,
    embed_images: bool = True,
) -> Any:
    """Build a curated, scored FEED for a simulated user — the proactive mart surface.
    The need-generator derives a mixed-origin set of Needs (gap/affinity/enhancement)
    from the user model, each Need runs through the shipping engine, picks are deduped /
    capped per category / cut to `top_n`, then the holistic judge rates the set.

    Set the user EITHER by `profile` (an inline struct — the REAL coaching model:
    {gender, taste_identity, preferences[], rejections[], owns[]}) OR by `persona_id`
    (a build-loop roster persona: marcus, dev, theo, cole) with `tier` 'cold' (2-3 owns,
    the week-1 test) or 'warm' (full closet). Call with neither to LIST personas.

    Budget is NOT supplied — it's inferred per-category (owned-brand -> cold-start band).
    Rejections are avoided. visual=True returns a picture board (header w/ judge score +
    captions + images) for human evaluation; visual=False returns the structured dict —
    each feed item carries `url` (the full Google Shopping product link) and, when
    embed_images=True, `image_b64` (a data URL) so reports/artifacts/app cards render the
    thumbnail without a 403 from Google's hotlink-protected CDN (board #69).
    Every run appends to the calibration log (board #66) for the Wahab+CD judge-calibration
    loop.
    """
    with contextlib.redirect_stdout(sys.stderr):
        from services.mart.harness.feed import build_feed
        from services.mart.harness.feed_calibration import build_record, log_feed_eval
        from services.mart.harness.feed_judge import judge_feed
        from services.mart.harness.need_generator import generate_needs
        from services.mart.harness.personas import get_persona, list_personas

        if profile:
            prof = profile
            who = {"source": "inline"}
        elif persona_id:
            persona = get_persona(persona_id)
            if persona is None:
                return {
                    "error": f"unknown persona {persona_id!r}",
                    "personas": [p["persona_id"] for p in list_personas()],
                }
            prof = persona.profile(tier)
            who = {"persona_id": persona.persona_id, "name": persona.name, "tier": tier}
        else:
            return {"personas": list_personas()}

        needs = await generate_needs(prof, n=max(top_n, 7))
        result = await build_feed(needs, config, with_taste=with_taste, max_size=top_n)
        result["profile"] = prof
        result["who"] = who
        if judge:
            result["judge"] = await judge_feed(result, prof)
        if log:  # log BEFORE embedding images so the JSONL stays lean (no b64 blobs)
            result["calibration_log"] = log_feed_eval(build_record(prof, needs, result, result.get("judge")))
        if visual:
            return _feed_board(result)
        if embed_images:
            _embed_images(result["feed"])
        return result


@mcp.tool()
def inspect_result(result_id: str) -> dict[str, Any]:
    """Full stored breakdown of one run: raw products + per-axis scoring + why."""
    return runner.inspect_result(result_id)


@mcp.tool()
def list_specs(set_id: str | None = None) -> dict[str, Any]:
    """List available spec sets, or the spec ids + notes within one set."""
    if set_id is None:
        return {"spec_sets": list_spec_sets()}
    try:
        specs = get_spec_set(set_id)
    except ValueError as e:
        return {"error": str(e)}
    return {
        "set_id": set_id,
        "category_counts": count_by_category(specs),
        "specs": [
            {"spec_id": s.spec_id, "intent": s.intent, "category": s.category, "query": s.query, "note": s.note}
            for s in specs
        ],
    }


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
