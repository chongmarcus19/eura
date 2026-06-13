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


@mcp.tool()
async def preview_mart(
    query: str,
    taste_identity: str = "",
    budget_max: float | None = None,
    intent: str = "open",
    top_n: int = 5,
    currency: str = "USD",
) -> list:
    """Simulate a seeded user's Mart: search for `query` (the thing they want, OR what
    Eura would recommend them) under their `taste_identity` + `budget_max`, and return
    the top item IMAGES as a visual board, each with a caption (title | brand | price |
    source). Use this to eyeball "what's in this user's Mart" — seed a persona, pick a
    need, see the actual pictures. `intent`: 'open' (any source) or 'vouched' (taste fit).
    """
    from services.mart.harness.preview import fetch_image_bytes
    from services.mart.harness.specs import ProductSpec

    try:
        spec = ProductSpec(
            spec_id="preview",
            query=query,
            intent=intent if intent in ("open", "vouched") else "open",
            constraints={"budget_max": budget_max, "currency": currency} if budget_max else {},
            user_context={"taste_identity": taste_identity} if taste_identity else {},
        )
    except (ValueError, TypeError) as e:
        return [f"error: {e}"]

    with contextlib.redirect_stdout(sys.stderr):
        # with_taste=False keeps the board fast; this surface is for eyeballing, not scoring.
        res = await runner.run_spec(spec, "raw_serpapi", with_taste=False, check_links=False)
        products = res["products"][: max(1, top_n)]
        on_graph = res["axes"]["allowlist_compliance"]["detail"]

        budget_str = f", <= {currency} {budget_max:g}" if budget_max else ""
        matched = on_graph.get("matched_brands", [])
        matched_str = f" ({', '.join(matched)})" if matched else ""
        header = (
            f"Mart preview — {query!r} (taste: {taste_identity or 'none'}{budget_str})\n"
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
