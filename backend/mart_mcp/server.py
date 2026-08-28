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

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP, Image

# Make backend importable AND load its .env by ABSOLUTE path, so the server works
# regardless of the launcher's cwd (Claude Desktop does not reliably honor `cwd`).
_BACKEND = Path(__file__).parent.parent
logger = logging.getLogger(__name__)
sys.path.insert(0, str(_BACKEND))
load_dotenv(_BACKEND / ".env")

with contextlib.redirect_stdout(sys.stderr):
    # R6 C4 — the shared title rules. Same "one rule, both doors" discipline as MART_CONFIG
    # above, and for the same reason: this renderer and `app_feed` must not drift on what a
    # card is called.
    from services.mart.display_title import display_title
    from services.mart.harness import runner, shop_report
    from services.mart.harness.specs import (
        ProductSpec,
        count_by_category,
        get_spec_set,
        list_spec_sets,
    )

    # The shared Mart factory (§6) — the ONE canonical config both doors use, so the MCP
    # tools and the app REST feed can't drift on config/ratio/look-set.
    from services.mart.mart_factory import MART_CONFIG

# --- retrieval PRESETS: toggle the brand-diversity flags per call ------------------------
#
# CD drives the labelling round from the harness and needs both arms without touching Railway
# or restarting the box. The four flags are already independent and default off, so this is a
# parameter wired through to the config assembly, not a design.
#
# WHY A PATCH RATHER THAN AN ARGUMENT. Every one of these is read late, off `utils.config`, at
# the moment the decision is made — `catalog_retriever` for the two Catalog flags,
# `engine._retailer_rank` for the storefront tier, `feed._reserve_offgraph_slot` for the reserve.
# Threading a config object through all four call sites would mean changing production
# signatures to serve a harness toggle. Patching the module attributes for the duration of one
# call reaches all four and leaves the shipped code untouched.
#
# PROCESS-WIDE FOR THE DURATION OF THE CALL, and that is the one real limitation. The harness
# builds needs concurrently INSIDE a call, which is fine — they all want the same preset — but
# two DIFFERENT presets running concurrently in one process would see each other. The tools are
# fired one at a time from Claude Desktop, so this holds; it is stated because a future parallel
# sweep would silently violate it.
#
# `production` is not "no flags" — it is what Railway actually has set, confirmed by Wahab
# 2026-08-27: every retrieval flag true, EURA_CATALOG_MIN_SURVIVING unset (so the code default
# of 3 applies, and the count-based thinness fallback HAS been silently active in prod all
# along — it was never absent).
RETRIEVAL_PRESETS: dict[str, dict[str, Any]] = {
    "production": {
        "EURA_CATALOG_TIER2_UNGATED": True,
        "EURA_CATALOG_BRAND_THINNESS": False,
        "EURA_CATALOG_DUAL_CALL": False,
        "EURA_MART_STOREFRONT_DEPTH": False,
        "EURA_MART_MAX_PER_BRAND_ONE": False,
        "EURA_MART_REGISTER_TOWARD": False,
    },
    "diversity": {
        "EURA_CATALOG_TIER2_UNGATED": True,
        "EURA_CATALOG_BRAND_THINNESS": True,
        "EURA_CATALOG_DUAL_CALL": True,
        "EURA_MART_STOREFRONT_DEPTH": True,
        "EURA_MART_MAX_PER_BRAND_ONE": True,
        "EURA_MART_REGISTER_TOWARD": True,
    },
}

# EVERY diversity flag must appear in EVERY preset. Two flags (B7's brand cap and H2's register
# axis) were added AFTER the presets were written, and a preset that silently omits a flag hands
# back an arm that is not the arm its name promises — the labelling round would be run against a
# config nobody described. Pinned by `test_presets_cover_every_diversity_flag`, which derives this
# list from the presets themselves rather than restating it.
DIVERSITY_FLAGS: tuple[str, ...] = tuple(sorted(RETRIEVAL_PRESETS["diversity"]))


@contextlib.contextmanager
def _retrieval_preset(name: str):
    """Apply a named flag preset for the duration of one tool call, then restore.

    Empty name is a NO-OP — the ambient environment wins, so every existing caller and every
    tool that does not pass the parameter is byte-identical to before this existed.
    """
    if not name:
        yield {}
        return
    if name not in RETRIEVAL_PRESETS:
        raise ValueError(f"unknown retrieval preset {name!r}; expected one of {sorted(RETRIEVAL_PRESETS)}")
    import utils.config as cfg

    overrides = RETRIEVAL_PRESETS[name]
    # Restore by SENTINEL, not by value: a flag that was never defined on the module must be
    # deleted again rather than written back as False, or the preset would permanently create
    # attributes and the "no-op" contract above would quietly stop being true.
    _MISSING = object()
    previous = {k: getattr(cfg, k, _MISSING) for k in overrides}
    for k, v in overrides.items():
        setattr(cfg, k, v)
    logger.info("retrieval_preset applied name=%s flags=%s", name, overrides)
    try:
        yield dict(overrides)
    finally:
        for k, old in previous.items():
            if old is _MISSING:
                delattr(cfg, k)
            else:
                setattr(cfg, k, old)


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
    launch). Drives the gendered search, the `_apply_gender_filter` title-token filter (the only
    thing that REMOVES a wrong-gender item), and the audience the grader's garment_ok flag scores
    against — a score multiplier, not a filter, so an item it marks wrong still ships. Other values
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


def _fmt_money(v: Any) -> str:
    """'$45' for whole dollars, '$45.5' otherwise; '?' when missing."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "?"
    return f"${int(f)}" if f.is_integer() else f"${f}"


def _diag_need_line(pn: dict[str, Any]) -> str:
    """One human-readable 'why these brands' line for a Need: the resolved budget
    ceiling + its source, the brand OR-bias, the brands knocked out by the ceiling, and
    how many items each post-fetch floor dropped (board #107). Pure diagnostics."""
    parts = [str(pn.get("category") or "?")]
    if pn.get("ceiling") is not None:
        src = pn.get("ceiling_source")
        parts.append(f"ceiling {_fmt_money(pn.get('ceiling'))}" + (f" ({src})" if src else ""))
    sel = [str(b.get("brand")) for b in (pn.get("selected_brands") or []) if b.get("brand")]
    if sel:
        parts.append("bias: " + ", ".join(sel))
    # Board 67. Present-only, so a men's-only run prints nothing extra — but when the filter DOES
    # act, the count and a sample of who it cut land on the same line as the bias it produced.
    # `gender_filter` prints even when nothing was cut, because "filtered to men, cut 0" and "not
    # filtered at all" are the two states the gender verification check has to tell apart, and the
    # artifact could not distinguish them at all before this.
    if gender_filter := pn.get("gender_filter"):
        cut = pn.get("eliminated_by_gender") or []
        bit = f"gender {gender_filter}"
        if cut:
            bit += f" (cut {len(cut)}: " + ", ".join(str(x.get("brand")) for x in cut[:4]) + ")"
        parts.append(bit)
    elim = pn.get("eliminated_by_ceiling") or []
    if elim:
        parts.append(
            "over-ceiling: " + ", ".join(f"{x.get('brand')} {_fmt_money(x.get('price_min'))}" for x in elim[:6])
        )
    subs = pn.get("substitutions") or []
    if subs:
        parts.append("substituted: " + ", ".join(f"{s.get('over_ceiling')}→{s.get('substitute')}" for s in subs[:6]))
    floors = pn.get("floors") or {}
    if floors:
        parts.append("floors dropped: " + ", ".join(f"{k.replace('_filter', '')} -{v}" for k, v in floors.items()))
    funnel = _need_funnel(pn)
    if funnel:
        parts.append(funnel)
    return " · ".join(parts)


# The post-fetch stages, in the order engine.run_spec applies them. Order is the whole point: a
# per-stage drop count read out of sequence cannot say WHERE a pool died, only that it did.
_FUNNEL_STAGES: tuple[tuple[str, str], ...] = (
    ("gender_filter", "gender"),
    ("audience_age", "age"),
    ("constraint_filter", "constraint"),
    ("legitimacy_filter", "legit"),
    ("knowledge_filter", "knowledge"),
    ("fit_guard", "fit"),
    ("source_quality", "source"),
)


def _need_funnel(pn: dict[str, Any]) -> str:
    """WHERE this need's candidates went, as one ORDERED chain. R4 Pass B (B0).

    Every number here has been computed and persisted since Pass C phase 1 and reaches the report as
    four sibling keys (`floors`, `taste_sourcing`, `candidates_considered`, `gate_open_fallback`)
    scattered across the per-need row. Answering "where were the candidates lost" therefore meant
    joining them by hand off a JSON blob, which is why Problem 9 arrived at Pass B with a hypothesis
    (exclusion accumulation) that the existing instrument had already disproved. Nothing new is
    measured; the stages are simply printed in the order they run.

    THE REQUERY IS RENDERED AS A RESET, NOT A STAGE, because that is what it is: the open-web
    fallback REPLACES the product set wholesale (engine.py, `products = ...raw2...`), so every drop
    count to its left describes a pool that no longer exists. Printing it inline as another `-n`
    would make a silently-reverted need look like a healthy one. This is the failure mode acceptance
    criterion 8 exists for — a steer that gets bypassed fills the slot, so it never shows up as a
    short feed and criterion 5 passes while the feed is worse.

    Ends at `picked`, so a need that shipped nothing is legible as a zero at the end of a real chain
    rather than as an absence."""
    bits: list[str] = []
    # R4 Pass B (rebase): the ENGINE that served this need, FIRST in the chain — it is upstream of
    # every stage that follows, and under Branch B the pool is mixed, so a funnel that opened with a
    # drop count was describing candidates without saying where they came from. `catalog N/M` is how
    # many of the gate's steered brands Catalog could reach at all, which separates "nothing
    # routable" from "routable but Catalog came back thin".
    rt = pn.get("retrieval") or {}
    if rt.get("engines"):
        eng = ", ".join(f"{k} {v}" for k, v in sorted(rt["engines"].items()))
        reach = f" catalog {rt['catalog_brands']}/{rt['gate_brands']}" if "gate_brands" in rt else ""
        bits.append(f"via {{{eng}}}{reach}")
    fb = pn.get("gate_open_fallback") or {}
    if fb:
        bits.append(f"REQUERY({fb.get('reason') or 'unknown'}, gated {fb.get('vouched_count', '?')})→open")
    floors = pn.get("floors") or {}
    bits += [f"{label} -{floors[key]}" for key, label in _FUNNEL_STAGES if floors.get(key)]
    ts = pn.get("taste_sourcing") or {}
    if ts.get("dropped"):
        bits.append(f"reject -{ts['dropped']}")
    if ts.get("eliminated_dropped"):
        bits.append(f"eliminated -{ts['eliminated_dropped']}")
    pool = pn.get("candidates_considered")
    if pool is None:
        return ""
    bits.append(f"pool {pool}")
    if pn.get("candidates_excluded"):
        bits.append(f"window -{pn['candidates_excluded']}")
    if ts.get("floor_fired"):
        # M1 ship-short: the need yielded nothing BY DESIGN. Named, because `picked 0` at the end of
        # a chain is otherwise indistinguishable from a pool that merely ran dry.
        bits.append("M1 short")
    bits.append(f"picked {1 if pn.get('covered') else 0}")
    return "funnel: " + " → ".join(bits)


# Card rendering lives in services/mart/harness/shop_report.py — ONE implementation, because
# the coaching harness now renders the same product card for its per-run commerce report and
# the alternative was a second copy that could disagree with this one about what a resolved
# retailer link looks like. These names stay as module-local aliases so the ~20 existing call
# sites in this file are untouched.
_host_of = shop_report.host_of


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
        f"size {result.get('size')} coverage_thin={result.get('coverage_thin')} | origins {result.get('origins')} | "
        f"covered {result.get('needs_covered')}/{result.get('needs_total')}\n"
        f"judge: {(j.get('reasoning') or 'n/a')}"
    )
    board: list = [head]
    diag = [_diag_need_line(pn) for pn in (result.get("per_need") or [])]
    if diag:
        board.append(
            "WHY THESE BRANDS (ceiling · bias · over-ceiling · floors):\n" + "\n".join(f"  - {d}" for d in diag)
        )
    for it in result.get("feed", []):
        board.append(
            f"[{it.get('origin') or '?'}] {(it.get('title') or '')[:64]} | {it.get('brand') or '?'} | "
            f"{it.get('price') or '?'} | {it.get('source') or '?'}  — {(it.get('rationale') or '')[:70]}"
        )
        fetched = fetch_image_bytes(it.get("image_url") or "")
        if fetched:
            board.append(Image(data=fetched[0], format=fetched[1]))
    return board


def _blend_board(result: dict[str, Any]) -> list:
    """Render a BLENDED feed (CD #188/#189) as a visual board: each look as a CONTAINER
    (header + its role pieces), then the standalone pieces — so a human sees the blend
    the way the feed surfaces it (outfits first, loose pieces after)."""
    from services.mart.harness.preview import fetch_image_bytes

    who = result.get("who") or {}
    label = who.get("name") or who.get("persona_id") or "inline profile"
    head = (
        f"BLENDED FEED — {label} ({result.get('profile', {}).get('taste_identity', '')})\n"
        f"ratio {result.get('ratio')} (looks {result.get('looks_included')}/{result.get('looks_requested')} · "
        f"items {result.get('standalone_included')}/{result.get('standalone_count')}) | "
        f"size {result.get('size')} thin={result.get('thin')}"
        + (f" looks_short={result.get('looks_short')}" if result.get("looks_short") else "")
        + " | "
        f"origins {result.get('origins')}"
    )
    board: list = [head]
    if result.get("looks_note"):
        board.append(f"⚠ FOR MARCUS / HARNESS: {result['looks_note']}")
    for le in result.get("looks", []):
        sc = (le.get("grade") or {}).get("set_coherence")
        board.append(
            f"\n=== LOOK: {le.get('name')} [{le.get('taste_lane')}] — palette {le.get('palette')} | "
            f"set-coherence {_fmt_score(sc)} | {le.get('covered')}/{le.get('role_total')} roles ==="
        )
        for it in le.get("items", []):
            board.append(
                f"  · {it.get('slot')}/{it.get('category')}: {(it.get('title') or '')[:56]} | "
                f"{it.get('brand') or '?'} | {it.get('price') or '?'}"
            )
            fetched = fetch_image_bytes(it.get("image_url") or "")
            if fetched:
                board.append(Image(data=fetched[0], format=fetched[1]))
    # NOTE on the Catalog image constraint: this board is a TRANSIENT MCP response for founder
    # review, not a persisted artifact — closest to the guideline's "rendered in real-time".
    # `_embed_images` is different: it bakes base64 into a SAVED report that persists
    # indefinitely, so that path skips Catalog rows. The distinction is deliberate rather than
    # an oversight, and it is part of the open legal read, not settled by it.
    if result.get("items"):
        board.append("\n=== STANDALONE PIECES ===")
    for it in result.get("items", []):
        board.append(
            f"[{it.get('origin') or '?'}] {(it.get('title') or '')[:60]} | {it.get('brand') or '?'} | "
            f"{it.get('price') or '?'}  — {(it.get('rationale') or '')[:64]}"
        )
        fetched = fetch_image_bytes(it.get("image_url") or "")
        if fetched:
            board.append(Image(data=fetched[0], format=fetched[1]))
    return board


REPORT_IMG_PX = 200  # compact thumbnail size for report base64 (emittable as an artifact)


_card_img_src = shop_report.card_img_src


def _embed_images(items: list[dict[str, Any]], *, max_px: int | None = None, quality: int = 55) -> None:
    """Base64 the (hotlink-protected) Google thumbnails into data URLs so downstream
    consumers — calibration reports, artifacts, app product cards — can render them
    without a 403 from Google's CDN (board #69). Mutates each item, adding `image_b64`.
    The MCP server already downloads these for the visual board; this just encodes them
    for the structured response. (Prod will still need a real image proxy in the
    sidecar — this is the cheapest version of the same fix.)

    `max_px` downscales each thumbnail to a small JPEG first (board #80-82): a report's
    base64 has to be emittable into a sandboxed artifact, and full-size images blow past
    the model's regurgitation wall — so the report paths pass a compact size while the
    structured (app-card) path keeps full resolution."""
    import base64

    from services.mart.harness.preview import downscale_image, fetch_image_bytes

    for it in items:
        # Shopify Catalog usage guidelines, quoted: "Images may only be used in connection
        # with the related merchant's product listing and must be rendered in real-time (not
        # downloaded to servers)." Baking base64 IS downloading to a server, and a saved
        # report persists it indefinitely. So Catalog-sourced rows keep their URL and are
        # never fetched. Marcus's legal read is still open; until it lands the safe direction
        # is not to fetch, and confining the behaviour to this one check keeps it a one-line
        # reversal if the read comes back permissive.
        if (it.get("engine") or "") == "catalog":
            continue
        fetched = fetch_image_bytes(it.get("image_url") or "")
        if not fetched:
            continue
        data, fmt = fetched
        if max_px:
            smaller = downscale_image(data, max_px=max_px)
            if smaller:
                data, fmt = smaller
        it["image_b64"] = f"data:image/{fmt};base64," + base64.b64encode(data).decode("ascii")


async def _run_feed(
    prof: dict[str, Any], who: dict[str, Any], *, top_n, config, with_taste, judge, log
) -> dict[str, Any]:
    """One feed end to end: profile -> needs -> assemble -> judge -> log. (Images are
    embedded by the caller only where needed, so the JSONL log stays lean.)"""
    from services.mart.harness.engine import resolve_config
    from services.mart.harness.feed import build_feed
    from services.mart.harness.feed_calibration import build_record, log_feed_eval
    from services.mart.harness.feed_judge import judge_feed
    from services.mart.harness.need_generator import generate_needs

    # Tie generation rule-awareness to the engine config so the whole knowledge-rules
    # pipeline (generation + search) is one switch — keeps the A/B clean (board #101).
    knowledge_rules = resolve_config(config).knowledge_rules
    # R3 Pass G: the SECOND `generate_needs` door. Threaded here too rather than only in
    # `feed_blend`, because the design log's paired-implementation rule is that a call site must fail
    # a test rather than silently opt out — a fix that reaches one of two doors is the exact shape
    # P-D9 already cost us a round on.
    needgen_trace: dict[str, Any] = {}
    needs = await generate_needs(prof, n=max(top_n, 7), knowledge_rules=knowledge_rules, trace=needgen_trace)
    result = await build_feed(needs, config, with_taste=with_taste, max_size=top_n)
    result["profile"] = prof
    result["who"] = who
    if needgen_trace.get("taste_resolution"):  # present-only, mirroring the blend path
        result["taste_resolution"] = needgen_trace["taste_resolution"]
    if needgen_trace.get("adjacency_resolution"):  # R5 Pass F (F5), same treatment
        result["adjacency_resolution"] = needgen_trace["adjacency_resolution"]
    if judge:
        result["judge"] = await judge_feed(result, prof)
    if log:
        result["calibration_log"] = log_feed_eval(build_record(prof, needs, result, result.get("judge")))
    return result


def _feed_report_html(results: list[dict[str, Any]]) -> str:
    """Render feed result(s) into ONE self-contained HTML doc with the b64 images baked
    in — a downloadable calibration report (board #71). gstatic is unreachable from the
    artifact iframe / container, so the images must be inlined as data URLs here."""
    import html as _html

    css = (
        "body{font-family:system-ui,-apple-system,sans-serif;margin:24px;background:#faf9f7;color:#222}"
        "h2{margin:0 0 2px}.persona{margin-bottom:44px;border-bottom:2px solid #eee;padding-bottom:28px}"
        ".prof{font-size:13px;color:#555;margin:4px 0}.judge{background:#f0ede8;padding:10px 14px;"
        "border-radius:8px;margin:12px 0;font-size:14px}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:16px;margin-top:12px}"
        ".card{border:1px solid #e3e0da;border-radius:10px;overflow:hidden;background:#fff}"
        ".card img{width:100%;height:230px;object-fit:contain;background:#f4f2ef}.card .body{padding:10px}"
        ".origin{display:inline-block;font-size:11px;padding:2px 8px;border-radius:10px;color:#fff;margin-bottom:6px}"
        ".gap{background:#c0683f}.affinity{background:#5b8a72}.enhancement{background:#6a7fa6}"
        ".title{font-weight:600;font-size:13px;margin:4px 0;line-height:1.3}"
        ".meta{font-size:12px;color:#666}.rat{font-size:12px;color:#444;margin-top:6px;font-style:italic}"
        "a{color:#3a6ea5;text-decoration:none}"
        ".queries{margin:8px 0 4px;font-size:12px;color:#555}.queries summary{cursor:pointer;color:#7a5}"
        ".queries code{background:#efece7;padding:1px 5px;border-radius:4px}.queries .br{color:#999}"
        ".diag{margin:6px 0 4px;font-size:12px;color:#555}.diag summary{cursor:pointer;color:#a86}"
        ".diag .cat{font-weight:600}.diag .elim{color:#c0683f}.diag .fl{color:#8a5b8a}.diag li{margin:3px 0}"
    )
    parts = ["<!doctype html><meta charset='utf-8'><title>Eura Feed Report</title><style>", css, "</style>"]
    for r in results:
        who, prof, j = r.get("who", {}), r.get("profile", {}), (r.get("judge") or {})
        label = who.get("name") or who.get("persona_id") or "inline profile"
        parts.append(
            f"<div class='persona'><h2>{_html.escape(str(label))} <small>{_html.escape(str(who.get('tier', '')))}</small></h2>"
        )
        parts.append(
            f"<div class='prof'><b>Taste:</b> {_html.escape(prof.get('taste_identity') or prof.get('taste') or '')}</div>"
        )
        parts.append(f"<div class='prof'><b>Owns:</b> {_html.escape(', '.join(prof.get('owns', []) or []))}</div>")
        parts.append(
            f"<div class='prof'><b>Prefers:</b> {_html.escape(', '.join(prof.get('preferences', []) or []))} "
            f"&nbsp;·&nbsp; <b>Avoids:</b> {_html.escape(', '.join(prof.get('rejections', []) or []))}</div>"
        )
        issues = j.get("issues") or []
        parts.append(
            f"<div class='judge'><b>Judge {j.get('score_10', 'n/a')}/10</b> — {_html.escape(j.get('reasoning', '') or '')}"
            + (f"<br><b>Issues:</b> {_html.escape('; '.join(str(x) for x in issues))}" if issues else "")
            + f"<br><small>size {r.get('size')} · origins {r.get('origins')} · "
            f"covered {r.get('needs_covered')}/{r.get('needs_total')}</small></div>"
        )
        qs = r.get("queries") or []
        if qs:
            q_items = "".join(
                f"<li>{_html.escape(str(q.get('category') or ''))}: <code>{_html.escape(str(q.get('query') or ''))}</code>"
                + (
                    f" <span class='br'>+ {_html.escape(', '.join(q.get('brands') or []))}</span>"
                    if q.get("brands")
                    else ""
                )
                + (f" <em>[{_html.escape(str(q.get('fallback')))} fallback]</em>" if q.get("fallback") else "")
                + "</li>"
                for q in qs
            )
            parts.append(
                f"<details class='queries'><summary><b>Queries Eura fired — {r.get('serp_calls', len(qs))} "
                f"search calls</b></summary><ul>{q_items}</ul></details>"
            )
        pns = r.get("per_need") or []
        if pns:
            d_items = "".join(f"<li>{_html.escape(_diag_need_line(pn))}</li>" for pn in pns)
            parts.append(
                "<details class='diag'><summary><b>Why these brands — budget ceiling · OR-bias · "
                f"over-ceiling eliminations · floor drops</b></summary><ul>{d_items}</ul></details>"
            )
        parts.append("<div class='grid'>")
        for it in r.get("feed", []):
            origin = it.get("origin") or "affinity"
            img = _card_img_src(it)
            url = _html.escape(str(it.get("url") or "#"))
            # Board #133 verification: show whether the link resolved to a real retailer.
            link_badge = (
                f" · 🔗 {_html.escape(_host_of(it.get('retailer_url')))}"
                if it.get("retailer_url")
                else " · 🔗 google (unresolved)"
            )
            parts.append(
                "<div class='card'>"
                + (f"<img src='{img}' alt=''>" if img else "<div style='height:230px;background:#f4f2ef'></div>")
                + "<div class='body'>"
                + f"<span class='origin {origin}'>{origin}</span>"
                + f"<div class='title'><a href='{url}' target='_blank'>{_html.escape(str(it.get('title') or ''))}</a></div>"
                + f"<div class='meta'>{_html.escape(str(it.get('brand') or '?'))} · {_html.escape(str(it.get('price') or '?'))} "
                f"· {_html.escape(str(it.get('source') or '?'))} · score {it.get('score')}{link_badge}</div>"
                + (
                    f"<div class='rat'>{_html.escape(str(it.get('rationale') or ''))}</div>"
                    if it.get("rationale")
                    else ""
                )
                + "</div></div>"
            )
        parts.append("</div></div>")
    return "".join(parts)


def _write_report(results: list[dict[str, Any]], name: str) -> str:
    """Write the HTML report to evals/ and return the path."""
    import datetime

    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = _BACKEND.parent / "evals" / f"feed_report_{name}_{ts}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_feed_report_html(results), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------------------
# Blended-feed report (CD #188/#189): looks as FOLDER-like containers + the
# standalone pieces. Reuses the persona/grid/card template the report-viewing
# tools (list/get/open/view_report) already parse, so a blended report is viewable
# through the same family — written as `feed_report_blend_<slug>_*.html`.
# ---------------------------------------------------------------------------


# THE FLAG FOR MARCUS (founder ask): the looks DATA file (data/eura_mart_looks.json) is
# owned by the UNMERGED looks PR #270 — on main / a fresh harness checkout it reads as []
# so the blend is standalone-only. This note is surfaced in the report + the board so when
# Marcus runs the harness he knows exactly what to merge to light up the looks half.
def _looks_note(result: dict[str, Any], profile: dict[str, Any]) -> str:
    """Why this drop has no looks — the FILE, or this user's GENDER (board 102, fixed at 106).

    Two states that both render zero looks and need completely different responses: one is "go merge
    PR #270", the other is "nobody has authored a women's look yet". Reading the file itself rather
    than inferring, because inferring is what produced the wrong message in the first place.

    TAKES THE PROFILE, NOT `who`. The board-102 version took `who` — the display dict, which is
    `{"source": "inline"}` or `{"persona_id", "name", "tier"}` and has NEVER carried a gender. So it
    read "" on every call, fell straight through to the file note, and shipped INERT while I reported
    it as landed. CD then read the same wrong message on the next drop. The gender lives on the
    PROFILE; that is what this now takes, at both call sites."""
    from services.mart.harness.looks import get_look_set

    try:
        on_disk = list(get_look_set("eura_mart_looks") or [])
    except Exception:
        on_disk = []
    gender = str((profile or {}).get("gender") or "").strip().lower()
    if on_disk and gender:
        genders = sorted({str(getattr(lk, "gender", "") or "").lower() for lk in on_disk})
        if gender not in genders:
            return (
                f"No looks are authored for {gender}. The looks file holds {len(on_disk)} look(s), "
                f"all of them {'/'.join(genders)} — the gender filter correctly empties the pool, so "
                f"this is a STANDALONE-ONLY blend by construction rather than a missing file. "
                f"Authoring {gender}'s looks is founder work; nothing in the harness is broken."
            )
    return _LOOKS_EMPTY_NOTE


_LOOKS_EMPTY_NOTE = (
    "No looks are loaded in this checkout — data/eura_mart_looks.json is empty/absent (the "
    "looks data lands via the UNMERGED looks PR #270). This is a STANDALONE-ONLY blend. To "
    "exercise the LOOKS half in the harness, merge PR #270 (or check out its branch) so the "
    "looks file is present, then RESTART the MCP server — the look containers will render above "
    "the standalone pieces."
)


# The blended-report FORMAT lives in a template (templates/blend_report.html), NOT in code —
# same pattern as shop_report.html (board #129). Generating the report is server-side Python
# (writes a FILE) so this costs ~zero MODEL tokens regardless; the template is for SEPARATION
# of data vs presentation + APP-UX EXTENSIBILITY: the structured blend dict (look containers +
# item entries) is the contract the app would consume too, and a card/folder restyle is an HTML
# edit, not a Python change. Sub-templates are delimited by <!--NAME-->...<!--/NAME--> markers.
_BLEND_TEMPLATE_PATH = Path(__file__).parent / "templates" / "blend_report.html"
_blend_template_cache: dict[str, Any] | None = None


def _load_blend_template() -> dict[str, Any]:
    """Load + cache the blend report template as named string.Templates: DOC (the page, with a
    $personas slot) + PERSONA / LOOK / STANDALONE / CARD sub-templates. string.Template
    ($-substitution) leaves the CSS braces untouched; read ONCE (cached) — only the data slots
    are filled per run, the format isn't rebuilt."""
    global _blend_template_cache
    if _blend_template_cache is None:
        import re
        import string

        raw = _BLEND_TEMPLATE_PATH.read_text(encoding="utf-8")
        parts: dict[str, Any] = {}
        for name in ("PERSONA", "LOOK", "STANDALONE", "CARD", "CHAT", "CHATTURN"):
            m = re.search(rf"<!--{name}-->(.*?)<!--/{name}-->", raw, re.DOTALL)
            parts[name] = string.Template(m.group(1).strip() if m else "")
            if m:
                raw = raw.replace(m.group(0), "")
        parts["DOC"] = string.Template(raw.strip())
        _blend_template_cache = parts
    return _blend_template_cache


def _rejection_rollup(r: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], int]:
    """Aggregate the Problem 7 acceptance counters across a drop's Needs.

    R3 Pass B closes a gap CD hit certifying the pass: the adopted PRIMARY criterion is mechanism-
    firing (`rejection_resolution`, `drop_resolution`, `floor_fired`, `demoted_terms`), all four
    reached the per-need row and the persisted ledger — and NONE of them rendered anywhere in the
    report. The instrument built to certify the pass was invisible to the person certifying it.

    Aggregated per TERM rather than per Need because a rejection is a property of the user, not of
    a slot: the same term is evaluated by all seven Needs and a reviewer wants one row per thing
    the user rejected. Returns (per-term rollup, count of needs whose pool a rejection emptied).
    """
    per_need = ((r.get("standalone_diag") or {}).get("per_need")) or r.get("per_need") or []

    def _row(term: str) -> dict[str, Any]:
        return terms.setdefault(
            term,
            {
                "resolved": False,
                "excluded": set(),
                "matched": 0,
                "demoted": False,
                "expanded": [],
                "enforced_by": "",
                "score": 0.0,
            },
        )

    terms: dict[str, dict[str, Any]] = {}
    emptied = 0
    # R5 PASS C §24 — THE TWO CHANNELS DISAGREED, AND BOTH WERE RIGHT ABOUT THEIR OWN.
    #
    # This rollup reads `rejection_resolution` and `drop_resolution` only, so a term with no lexicon
    # row, no graph brand and no taste tag renders "✗ NOT ENFORCEABLE" — while the SAME drop's
    # signal block renders `scores brand:uniqlo -10`, because the elimination path writes somewhere
    # else entirely (`taste_sourcing.eliminated_brands`, engine.py). Neither channel knew the other
    # existed, and a reviewer read the first line as a failure on a working system.
    #
    # Render-only. Nothing about enforcement changes; the report just stops describing an enforced
    # term as unenforceable.
    eliminated: set[str] = set()
    for pn in per_need:
        eliminated.update((pn.get("taste_sourcing") or {}).get("eliminated_brands") or [])
    for pn in per_need:
        for term, res in (pn.get("rejection_resolution") or {}).items():
            row = _row(term)
            row["resolved"] = row["resolved"] or bool(res.get("resolved"))
            row["excluded"].update(res.get("brands_excluded") or [])
        ts = pn.get("taste_sourcing") or {}
        for term, d in (ts.get("drop_resolution") or {}).items():
            row = _row(term)
            row["resolved"] = row["resolved"] or bool(d.get("resolved"))
            row["matched"] += int(d.get("matched") or 0)
            row["expanded"] = row["expanded"] or list(d.get("expanded_to") or [])
        for term in ts.get("demoted_terms") or []:
            _row(term)["demoted"] = True
        if ts.get("floor_fired"):
            emptied += 1
    # Second pass, after every term is known: a term whose SLUG was eliminated is enforced, through
    # the score channel rather than the lexicon one. Matched on the slug because that is the key the
    # engine eliminates on, while this rollup is keyed on the user's own words.
    # R5 Pass E (E4 finding 4) — PASS C §24 TAUGHT THIS ONLY THE ELIMINATE BAND, and the same
    # disagreement came back one band lower. `eliminated_brands` is written only when a score
    # crosses SCORE_DROP_AT, so a brand carrying an ACTIVE ACCUMULATED demotion — Filson at -7,
    # measured on the E4 arc — matched nothing here and rendered "NOT ENFORCEABLE, resolves to
    # nothing" while the same drop's signals block rendered `scores {brand:filson -7}`. A founder
    # reading the panel would conclude the demote never fired.
    #
    # AND IT IS NOT "ENFORCED" EITHER, WHICH IS THE WHOLE POINT. The E4 arc measured Filson SERVING
    # at -3, -6 and -7; only the eliminate assignment removed it. Marking an accumulated demotion
    # `resolved` would trade this under-claim for the over-claim Pass B exists to prevent, one band
    # lower. So there are THREE states, not two, and the middle one is new:
    #
    #   eliminated   crossed the drop threshold, removed        -> "eliminated via score"
    #   demoted      score is live and the brand still serves    -> "demoted via score"   (NEW)
    #   unresolved   reaches no channel at all                   -> "NOT ENFORCEABLE"
    #
    # Read from `signal_effect.scores`, the same source the signals block prints, so the two
    # channels cannot disagree again — they now read one value.
    scored: dict[str, float] = {}
    for k, v in ((r.get("standalone_meta") or r).get("signal_effect") or {}).get("scores", {}).items():
        kind, _, key = str(k).partition(":")
        if kind == "brand" and key:
            try:
                scored[key] = float(v)
            except (TypeError, ValueError):
                continue
    if eliminated or scored:
        from services.fashion.brand_graph import brand_slug

        for term, row in terms.items():
            if row["resolved"]:
                continue
            try:
                slug = brand_slug(term)
            except Exception:  # a report renderer must never be the thing that raises
                slug = ""
            if not slug:
                continue
            if slug in eliminated:
                row["resolved"] = True
                row["enforced_by"] = "score"
            elif scored.get(slug):
                # Deliberately NOT `resolved`. The term reached a real channel and moved a real
                # number, and the brand is still in the feed. Both halves are true and the line has
                # to carry both.
                row["enforced_by"] = "demoted"
                row["score"] = scored[slug]
    return terms, emptied


def _rejection_line(r: dict[str, Any]) -> str:
    """One-line verdict per rejection term, for the summary a reviewer reads without expanding.
    `✗ NOT ENFORCEABLE` is the Problem 7 failure and is the whole reason this is on the face of
    the report rather than only inside the panel."""
    terms, emptied = _rejection_rollup(r)
    if not terms:
        return ""
    bits = []
    for term, row in terms.items():
        if not row["resolved"]:
            # R5 Pass E (E4 finding 4). A live accumulated demotion is neither enforced nor
            # unenforceable, and saying either would be a measured lie in one direction or the
            # other. It says what happened: the score moved, the brand is still here.
            if row.get("enforced_by") == "demoted":
                bits.append(f"{term} ~ demoted via score ({row['score']:+g}), still serving")
            else:
                bits.append(f"{term} ✗ NOT ENFORCEABLE")
            continue
        # R5 Pass C §24: a term enforced through the SCORE channel has no lexicon expansion and no
        # name hits, so every other branch here would describe it as "no offender" — technically
        # true of the channel it reads and wrong about the drop.
        if row.get("enforced_by") == "score":
            how = "eliminated via score"
        else:
            how = "demoted" if row["demoted"] else (f"dropped {row['matched']}" if row["matched"] else "no offender")
        if row["excluded"]:
            how += f", pool -{len(row['excluded'])}"
        bits.append(f"{term} ✓ {how}")
    tail = f" · {emptied} need(s) emptied" if emptied else ""
    return " · rejections {" + " | ".join(bits) + "}" + tail


def _rejection_panel(r: dict[str, Any]) -> str:
    """The expandable detail behind `_rejection_line` — per term, what it resolved to and what it
    actually did on both halves of the ledger (gate pool exclusion + post-fetch drop/demote)."""
    import html as _html  # module-local elsewhere in this file; keep the convention

    terms, emptied = _rejection_rollup(r)
    if not terms:
        return ""
    rows = []
    for term, row in terms.items():
        if row.get("enforced_by") == "score":
            verdict = "enforced via the score channel (no lexicon row needed)"
        elif row.get("enforced_by") == "demoted":
            # R5 Pass E (E4 finding 4). Measured on the E4 arc: Filson served at -3, -6 and -7.
            # The demote is real and it does not suppress, and the panel now says exactly that.
            verdict = (
                f"demoted via the score channel ({row['score']:+g}) — the brand is still eligible; "
                f"only an eliminate removes it"
            )
        else:
            verdict = "resolved" if row["resolved"] else "NOT ENFORCEABLE — resolves to nothing"
        detail = [f"<b>{_html.escape(term)}</b> — {verdict}"]
        if row["demoted"]:
            detail.append("posture → demoted (not dropped)")
        if row["matched"]:
            detail.append(f"post-fetch name hits: {row['matched']}")
        if row["excluded"]:
            detail.append("pool excluded: " + _html.escape(", ".join(sorted(row["excluded"]))))
        if row["expanded"]:
            # R3 Pass D (§7 ride-along). This join was capped at ten and the cap cost three rounds
            # of misreading: `fast fashion` expands to SIXTEEN names and the panel stopped at
            # index 10, hiding hm / zara / forever 21 / boohoo / primark / fashion nova. Those
            # six ARE expanded and ARE enforced word-bounded in _apply_taste_sourcing — the
            # render was short, not the expansion. A panel whose job is "what did this term
            # actually resolve to" must not answer with a truncated prefix; the whole point is
            # to tell an unenforceable term from an enforced one, and a cap makes those two
            # look the same from item eleven onward.
            detail.append("expands to: " + _html.escape(", ".join(row["expanded"])))
        cls = "" if row["resolved"] else " class='elim'"
        rows.append(f"<li{cls}>{' · '.join(detail)}</li>")
    if emptied:
        rows.append(f"<li class='elim'>{emptied} need(s) shipped short — a rejection emptied the pool</li>")
    return (
        "<details class='rej'><summary><b>Rejections — did they actually fire?</b></summary>"
        f"<ul>{''.join(rows)}</ul></details>"
    )


def _capped_scores(scores: dict[str, float], cap: int = 6) -> tuple[list[tuple[str, float]], int]:
    """The score entries a summary line shows, and how many it left out.

    R4 Pass D. The cap RESERVES A SLOT FOR EVERY CHANNEL PRESENT, and that is not a nicety. The
    input arrives ordered by descending magnitude and the channels have structurally different
    magnitudes — a category affinity is half a card like, against a typed elimination at -10 — so
    `cat` is always last in line and a plain top-six silently truncates exactly the channel a
    reviewer is checking for. That reproduces the failure this line was widened to fix: an
    instrument showing nothing, indistinguishable from a mechanism that did nothing.

    MODULE-LEVEL RATHER THAN INLINE, and that is the actual lesson. Written inline inside
    `_short_line`, this loop bound a local named `_kv` — the name of a NESTED HELPER defined
    ninety lines above it and called sixty lines below — and every drop that shipped short died on
    `'tuple' object is not callable`. A function has its own namespace and cannot reach into that
    one, so the class of bug is gone rather than merely fixed. Board id 28.
    """
    items = list(scores.items())
    lead: list[tuple[str, float]] = []
    channels: set[str] = set()
    for entry in items:
        channel = entry[0].split(":", 1)[0]
        if channel not in channels:
            channels.add(channel)
            lead.append(entry)
    top = lead + [e for e in items if e not in lead][: max(0, cap - len(lead))]
    top.sort(key=lambda e: -abs(e[1]))
    return top, len(items) - len(top)


def _short_line(r: dict[str, Any]) -> str:
    """R3 Pass C (C1) — WHY the mix shipped short, ON THE FACE of the report.

    `short_reasons` and `backfilled` have been computed by build_feed/assemble_blend, merged into
    `standalone_meta` and PERSISTED since Pass C phase 1 — and rendered nowhere. Zero of the 158+
    reports on disk contain either string, and `server.py` referenced neither key. That is the exact
    Pass B failure mode CD flagged: an instrument the reviewer cannot see in the artifact they
    actually read does not certify a pass.

    Own CSS class on the summary line, following `_rejection_line` — deliberately NOT `diag`, and
    deliberately not an attribute on the card or meta opening tags (`_parse_report` splits on the
    literal card div and regexes the meta div; an attribute there silently breaks every report
    already on disk).

    Returns MARKUP, which is why it is appended in `_blend_report_html` OUTSIDE the `_html.escape`
    that wraps `_blend_stat_line` — that line is plain text by construction (it carries user-derived
    rejection terms and must stay escaped). Every value interpolated here is escaped individually.

    `pool_empty` and `rejection_short` are printed even though they sum to `zero_need`, because the
    whole point of the split is that a deliberate M1 ship-short and a pool exhaustion are different
    events that looked identical."""
    import html as _html  # module-local elsewhere in this file; keep the convention

    meta = r.get("standalone_meta") or r
    reasons = meta.get("short_reasons") or {}
    backfilled = meta.get("backfilled") or {}
    coverage = meta.get("coverage")

    def _kv(d: dict[str, Any]) -> str:
        return ", ".join(f"{_html.escape(str(k))} {_html.escape(str(v))}" for k, v in d.items())

    bits: list[str] = []
    # DIAGNOSTIC COUNTERS — rendered whenever they were COMPUTED, zeros included. A counter
    # suppressed at zero is indistinguishable from a counter that never ran, and RUN 2 exists to
    # read exactly these rates across five drops: a clean arm must say "0", not go quiet. Presence
    # of the `coverage` key is the computed/not-computed signal, so a report written before this
    # block still renders nothing rather than a fabricated zero.
    if coverage is not None:
        labels = (
            ("pool_empty", "pool empty"),
            ("rejection_short", "rejection short"),
            ("needs_at_pool_depth_le_1", "needs at pool depth ≤1"),
            ("garment_key_empty", "no garment key"),
            ("garment_key_from_category", "garment key from category"),
            ("age_dropped", "age-class dropped"),  # R4 Pass A (8d)
        )
        shown = [f"{label} {int(coverage.get(key) or 0)}" for key, label in labels if key in coverage]
        if shown:
            bits.append("coverage {" + ", ".join(shown) + "}")
    # R3 Pass D (P-D2) — the local-index read. Same contract as `coverage`: rendered whenever the
    # block is PRESENT (the feature ran), zeros included. `injected 0` is not an absence of news,
    # it is the entire Pass D finding, and it reached the persisted ledger for a full round while
    # rendering nowhere. `lane-zeroed` is the number that separates "the index had nothing" from
    # "the gate discarded rows that existed" — the two causes P-D1 was invisible between.
    local = meta.get("shopify_local")
    if local is not None:
        shown = [
            f"injected {int(local.get('injected') or 0)}",
            f"survived {int(local.get('survived') or 0)}",
            f"matched {int(local.get('matched') or 0)}",
            f"lane-gated {int(local.get('lane_gated') or 0)}",
        ]
        if local.get("lane_unresolved"):
            # Only when non-zero: this is stage ATTRIBUTION, not a measurement — a permanent
            # "lane-unresolved 0" next to four real counters would read as a fifth thing that went
            # wrong on a perfectly healthy drop. Same split `short_reasons` keeps from `coverage`.
            # Post-P-D1 this counts needs that fell through to the Constraint 3 fallback, not
            # needs that were zeroed — the gate can no longer zero anything.
            shown.append(f"lane-unresolved {int(local['lane_unresolved'])} of {int(local.get('needs') or 0)}")
        if local.get("no_garment_key"):
            # Computed since P-D2 and rendered nowhere until now — one of the three causes of
            # `injected: 0`, and the one that produces a `not_run` tier. Attribution, so non-zero
            # only.
            shown.append(f"no-garment-key {int(local['no_garment_key'])}")
        tiers = local.get("tiers") or {}
        if tiers:
            shown.append("tier {" + ", ".join(f"{k} {v}" for k, v in sorted(tiers.items())) + "}")
        # WHICH tags the resolver picked. `tier {tags 7}` says the resolver RAN; picking the right
        # tags is the entire fix, so a report that cannot name them cannot certify it (CD id 14).
        # Rendered only when tier 1 produced something — absent on a tier-2/3 drop, so presence
        # stays the computed signal rather than an empty list read as "resolved to nothing".
        if local.get("tags"):
            conf = local.get("tag_confidence")
            conf_str = f" @ {float(conf):.2f}" if isinstance(conf, (int, float)) else ""
            # Tags are recorded whenever the resolver produced any, INCLUDING below the confidence
            # floor — that near-miss is worth seeing. But then no need actually used them, and
            # `tags {...}` sitting beside `tier {none}` reads as though they steered. Say which.
            used = " (below floor — not used)" if not tiers.get("tags") else ""
            shown.append("tags {" + ", ".join(str(t) for t in local["tags"]) + "}" + conf_str + used)
        if local.get("errors"):
            # Attribution, so non-zero only — and loud, because a swallowed injection error is
            # otherwise indistinguishable from an index that legitimately held nothing.
            shown.append("ERRORS " + ", ".join(local["errors"]))
        bits.append("local {" + ", ".join(_html.escape(s) for s in shown) + "}")
    # R3 Pass E (C1) — the signal-effect read. Same contract as `coverage` and `local`: rendered
    # whenever the block is PRESENT, zeros included, because `requeried 0 of 7` is the falsifying
    # result for the Problem 4 diagnosis and a suppressed zero would be indistinguishable from an
    # instrument that never ran. That distinction is the entire reason this block exists — the
    # counters behind it were emitted from the day the fallback was written and rendered NOWHERE,
    # so the mechanism Pass E Step 0 identified had never once been observed firing.
    sig = meta.get("signal_effect")
    if sig is not None:
        shown = [f"requeried {int(sig.get('requeried') or 0)} of {int(sig.get('needs') or 0)}"]
        # WHY it re-queried, not just how often. `empty_gated_result` is the prune-triggered case —
        # the gate emptied the pool and the open web refilled it with no lane filter. `thin_result`
        # is an ordinary sparse pull. Reading them as one number would attribute routine backfill
        # to the away prune, which is precisely the misreading this pass is trying to avoid.
        if sig.get("requery_reasons"):
            shown.append("why {" + ", ".join(f"{k} {v}" for k, v in sorted(sig["requery_reasons"].items())) + "}")
        # Needs-reordered over needs-reranked. `graph_prefer` records a BOOL, so this is the
        # ceiling of what can honestly be said: whether the taste sort moved anything, never by how
        # much. Printed as a ratio so 0/7 reads as "ran, moved nothing" not "did not run".
        shown.append(f"reordered {int(sig.get('reordered') or 0)} of {int(sig.get('reranked') or 0)} reranked")
        if sig.get("scores"):
            # R3 Pass E Step 6 — the scores the sort actually ran on, strongest first. This is the
            # WHY behind `reordered`, which is a bool and can only ever say THAT something moved.
            # Truncated at six because the line is a summary; the full set is on the per-need rows.
            top, more = _capped_scores(sig["scores"])
            body = ", ".join(f"{k} {v:+g}" for k, v in top) + (f", +{more} more" if more > 0 else "")
            shown.append("scores {" + body + "}")
        # R5 Pass E (board id 72) — WHAT THE BRAND LEDGER DID AT THE GATE, which is the line CD's
        # accumulation arc needed and could not get. `scores {...}` above says what the ledger HELD;
        # these two say what it DID, and the gap between them is the finding. A brand carrying -5.4
        # and appearing in neither line is a brand the gate deliberately left alone — which is a
        # third state, and the one the threshold ruling turns on.
        #
        # Separate from `pool_excluded` (the lane's exclusions) on purpose: "the user dialled down a
        # direction this brand sits in" and "the user rejected this brand three times" are different
        # facts, and rolling them together is what would make the curve unreadable again.
        for _key, _label in (("brand_eliminated", "brand-eliminated"), ("brand_below_gate", "brand-below-gate")):
            if sig.get(_key):
                _top, _more = _capped_scores(sig[_key])
                _body = ", ".join(f"{k} {v:+g}" for k, v in _top) + (f", +{_more} more" if _more > 0 else "")
                shown.append(f"{_label} {{" + _body + "}")
        if sig.get("eliminated"):
            # R3 Pass E. The one signal outcome a reviewer cannot infer from anything else on the
            # page: a brand that scored past the drop threshold and was removed post-fetch. Named,
            # because "which brand stopped shipping" is the reviewable fact — and paired with the
            # candidate count so an elimination that matched nothing is distinguishable from one
            # that emptied a need.
            shown.append(
                "eliminated {" + ", ".join(sig["eliminated"]) + "} -" + str(int(sig.get("eliminated_dropped") or 0))
            )
        if sig.get("pool_excluded"):
            # Brand-level and permanently so: the excluded brands' products were never fetched, so
            # the candidates this removed cannot be counted at any layer. Named rather than counted
            # because which brand left the pool is the reviewable fact.
            shown.append("pool -" + str(len(sig["pool_excluded"])) + " {" + ", ".join(sig["pool_excluded"]) + "}")
        bits.append("signals {" + ", ".join(_html.escape(s) for s in shown) + "}")
    # R5 Pass A (Problem 13) — the tier-split read for the PRIMARY retrieval engine. Same contract
    # as `coverage` / `local` / `signals`: rendered whenever the block is present, zeros included.
    # `tier2_calls 0` is a result — it says the waterfall never reached tier 2 — and suppressing it
    # would be indistinguishable from the state this whole block exists to correct, which is that
    # the counters were computed from day one and read by nothing on the feed path.
    #
    # The two numbers a validation run was asked for and could not answer are both here: branch_a
    # against branch_b, and guard drops over tier-2 products.
    cat = meta.get("catalog")
    if cat is not None:
        needs = int(cat.get("needs") or 0)
        t1, t2 = int(cat.get("served_by_catalog_tier1") or 0), int(cat.get("served_by_catalog_tier2") or 0)
        shown = [
            f"served t1 {t1} · t2 {t2} of {needs} needs",
            f"branch a {int(cat.get('tier2_served_branch_a') or 0)} · b {int(cat.get('tier2_served_branch_b') or 0)}",
            f"tier2 calls {int(cat.get('tier2_calls') or 0)}",
            # Printed as a RATIO, not two numbers a reader has to divide: the guarded rate is the
            # question ("what share of what tier 2 returned did the guard reject"), and a bare pair
            # invites reading the drop count as an absolute.
            f"guard drops {int(cat.get('tier2_guard_drops') or 0)} of {int(cat.get('tier2_products') or 0)} products",
            f"fallback {cat.get('fallback_rate_pct')}%",
        ]
        # BGX — the open requery's own read, rendered BEFORE `why` so the footnote stays last.
        # Sparse by construction (see `_catalog_delta`): present only when widening actually
        # fired, because a permanent zero here is indistinguishable from a mechanism that was
        # never triggered — the same rule the `why` block below is built on.
        if cat.get("widening"):
            shown.append("widening {" + ", ".join(f"{k} {v}" for k, v in sorted(cat["widening"].items())) + "}")
        # R5 Pass A (CD board id 7). WHY the numbers above are what they are. Sparse by
        # construction — see `_catalog_delta`. Rendered last so the always-on counters keep their
        # fixed reading order and this reads as the footnote it is.
        if cat.get("why"):
            shown.append("why {" + ", ".join(f"{k} {v}" for k, v in sorted(cat["why"].items())) + "}")
        bits.append("catalog {" + ", ".join(_html.escape(s) for s in shown) + "}")
    # STAGE ATTRIBUTION — stays sparse. A reason that did not happen is not a reason, and
    # permanent zeros here would make a full feed read as though four things went wrong.
    if reasons:
        bits.append("short {" + _kv(reasons) + "}")
    if backfilled:
        bits.append("backfilled {" + _kv(backfilled) + "}")
    # Board 47. Sparse like the two above: present only when the feed came up short, so it reads as
    # the answer to the `short {...}` beside it — did we widen, or did the k ceiling refuse to.
    #
    # The WHOLE dict is rendered rather than a named list of keys. That is deliberate and it is the
    # lesson of this block's own bug: `short_reasons` and `backfilled` were computed and rendered
    # nowhere for 158+ reports, `signal_effect` was dropped by an explicit key list one layer up,
    # and this feature shipped invisible for the same reason. A field added to the dict later shows
    # up here on its own; nobody has to remember to come back.
    if widening := (meta.get("need_widening") or {}):
        bits.append("need_widening {" + _kv(widening) + "}")
    if not bits:
        return ""
    return " · <span class='short'>" + " · ".join(bits) + "</span>"


def _blend_stat_line(r: dict[str, Any]) -> str:
    """CD Pass A observability: link-resolution + source-tier line for the report summary, so
    'all google (unresolved)' is never again ambiguous between resolution-OFF and resolution-
    FAILING. `resolved` = cards carrying a real retailer_url; `link_calls` = Immersive lookups
    the enrichment actually fired (from standalone_meta). The source-tier histogram (via the
    shared classify_source) surfaces how many low_credibility / unclassified sources
    rode in — the instrument-first baseline for a future unknown-source demote.

    R3 Pass B (Step 17): this docstring's promise was not kept — `link_calls=0` could mean
    resolution was off, that there was no API key, or that nothing carried a token, and 36 drops of
    it were misread as a dead subsystem. The gating states are now printed alongside the count."""
    from services.mart.harness.domains import classify_source

    cards = list(r.get("items", []) or [])
    for le in r.get("looks", []) or []:
        cards.extend(le.get("items", []) or [])
    total = len(cards)
    resolved = sum(1 for it in cards if it.get("retailer_url"))
    meta = r.get("standalone_meta") or {}
    link_calls = meta.get("link_calls")
    if link_calls == 0 and "links_enabled" in meta:
        why = (
            "resolution OFF"
            if not meta.get("links_enabled")
            else ("no resolver / API key" if not meta.get("link_resolver") else "no tokened items")
        )
        link_calls = f"0 — {why}, {meta.get('tokened_items', 0)} tokened"
    tiers: dict[str, int] = {}
    for it in cards:
        tier = classify_source(
            it.get("source") or "",
            it.get("url") or it.get("product_url") or "",
            it.get("brand") or "",
            it.get("title") or "",
        )
        tiers[tier] = tiers.get(tier, 0) + 1
    tier_str = ", ".join(f"{k} {v}" for k, v in sorted(tiers.items()))
    return f"links {resolved}/{total} resolved (link_calls={link_calls}) · sources {{{tier_str}}}" + _rejection_line(r)


def _look_selection_line(r: dict[str, Any]) -> str:
    """R3 Pass F (item 1): how look SELECTION resolved, in the persona summary.

    Before this the report showed the winners and nothing else — "Rugged-Casual Fall ·
    set-coherence 0.83" — so a lane read and a fallback rendered identically, and every look
    number in the Pass F Step 0 report had to be traced off control flow instead of read.

    Plain text appended INSIDE the existing `$summary` slot. No new `string.Template` slot: a
    missing key makes `substitute` raise, and an explicit key list is what silently dropped the
    `standalone_meta` rollup in Pass E."""
    import html as _html

    t = r.get("look_selection") or {}
    if not t:
        return ""
    # R5 Pass D (30b). THE LABEL USED TO BE WRONG ON EVERY DROP EVER RECORDED. It was chosen off
    # `tier1_matched` alone, so anything that was not a tier-1 read printed as "tier2 lexical" —
    # and `tier1_matched` is EMPTY in all 13 run_state ledgers on disk, because no roster or inline
    # profile carries `resolved_taste_tags`. Measured: 12 of those 13 runs actually matched at tier
    # 1.5 (the taste STRING resolved through `_parse_taste`), which has existed since R4 Pass B and
    # was rendered nowhere. The cost of that was not cosmetic — `old_money_weekend` was a candidate
    # on all six of Richard's Pass B drops via tier 1.5, and the report showed only `token-matched`,
    # so a look that WAS selected read as a look that was never matched.
    how = (
        "FELL BACK (no lane match)"
        if t.get("fell_back")
        else (
            "tier1 tags"
            if t.get("tier1_matched")
            else ("tier1.5 taste-string tags" if t.get("tier15_matched") else "tier2 lexical")
        )
    )
    bits = [f"pool {t.get('pool_size', '?')}", f"via {how}"]
    if t.get("tier1_matched"):
        bits.append(f"tag-matched {', '.join(t['tier1_matched'])}")
    # Board 76: name the TOKENS, not just the looks they matched. `tier15_tags` and `tokens` have
    # been in this trace since R4 Pass B and R5 Pass D respectively and neither was ever printed, so
    # the line said a look matched without saying what it matched ON — unreadable the moment two
    # looks match on different tokens, which is the state the board-73 expansion makes common.
    if t.get("tier15_matched"):
        _on = f" on {', '.join(t['tier15_tags'])}" if t.get("tier15_tags") else ""
        bits.append(f"string-matched {', '.join(t['tier15_matched'])}{_on}")
    if t.get("lexical_matched"):
        _on = f" on {', '.join(t['tokens'])}" if t.get("tokens") else ""
        bits.append(f"token-matched {', '.join(t['lexical_matched'])}{_on}")
    # The score the SELECTOR ordered on, for the WHOLE pool. `taste` below (look_buckets) covers
    # only looks that were RESOLVED, so before this a look the selector dropped had no number
    # anywhere on the report — which is how seven empty drops went out with two +0.50 looks
    # unresolved in the pool and nothing to show it.
    if t.get("selection_scores"):
        bits.append("selection " + ", ".join(f"{k}={v:+.2f}" for k, v in sorted(t["selection_scores"].items())))
    if t.get("truncated"):
        bits.append(f"CUT BY CAP {', '.join(t['truncated'])}")
    buckets = r.get("look_buckets") or {}
    if buckets:
        bits.append("taste " + ", ".join(f"{k}={v:+.2f}" for k, v in sorted(buckets.items())))
    # R3 Pass F (defect N6): a drop that served ZERO looks because SELECTION produced none was
    # silent — `looks_note` only fires when the look FILE is empty, so an empty looks half read
    # exactly like a standalone-only config. Say it.
    if t.get("candidates") and not r.get("looks_included"):
        bits.append("SERVED NO LOOK (every candidate eliminated, or gender-filtered out)")
    return f" · <span class='looksel'>looks: {_html.escape(' | '.join(bits))}</span>"


def _register_line(r: dict[str, Any]) -> str:
    """R5 Pass C, board id 16 Ruling 1: what the REGISTER axis resolved and what it moved.

    THE GAP THIS CLOSES. Every register counter reached the per-need row and the persisted ledger
    from the day 22a shipped, and nothing read them — `grep -c "register_" server.py` returned 0.
    Measured consequence, Marcus validation arc: `register_resolution` carried
    `rugged workwear -> tactical, western, workwear_safety` on four of four post-pivot drops, and
    the report showed the away term resolving through the OLD rejection path with no offender. A
    passing outcome and a no-op were indistinguishable on the face of the report.

    That is the same failure R3 Pass B fixed for the rejection rollup — "the instrument built to
    certify the pass was invisible to the person certifying it" — reproduced while shipping a fix
    for its sibling.

    SPARSE, and the sparseness is the reading. `dropped` / `wipe` only fire on an `eliminate` or a
    whole-pool escalation; on a `strong` away neither happens and their absence means the ratified
    "less must not become none" rule held. `demoted` is the number that moves on a strong away, and
    it is why an outcome is now attributable to a mechanism.

    Same markup discipline as `_toward_resolution_line`: appended inside the existing `$summary`
    slot, no new `string.Template` key, values escaped."""
    import html as _html  # module-local elsewhere in this file; keep the convention

    per_need = ((r.get("standalone_diag") or {}).get("per_need")) or r.get("per_need") or []
    resolution: dict[str, list[str]] = {}
    # PRESENT vs ZERO. A run recorded before the `register_demoted` counter existed has no key at
    # all, and printing "demoted 0" for it would state that the axis moved nothing — which is a
    # measurement it never took. feed.py's own coverage block states the rule: a counter suppressed
    # at zero cannot be told apart from a counter that was never computed, so key PRESENCE is what
    # separates them.
    has_demoted = False
    demoted = pool = dropped = near = 0
    wiped = requery = None
    for pn in per_need:
        ts = pn.get("taste_sourcing") or {}
        resolution.update(ts.get("register_resolution") or {})
        if "register_demoted" in ts:
            has_demoted = True
            demoted += int(ts.get("register_demoted") or 0)
        pool += int(ts.get("register_pool") or 0)
        dropped += int(ts.get("register_dropped") or 0)
        if ts.get("register_pool_wipe"):
            wiped = (wiped or 0) + 1
        if ts.get("register_near_miss"):
            near += 1
        if ts.get("register_requery"):
            requery = ts["register_requery"]
    if not resolution:
        return ""
    terms = " | ".join(f"{term} → {','.join(regs)}" for term, regs in resolution.items())
    bits = []
    if has_demoted:
        bits.append(f"demoted {demoted}/{pool}" if pool else f"demoted {demoted}")
    else:
        bits.append("demoted not measured (pre-counter run)")
    if dropped:
        bits.append(f"dropped {dropped}")
    if wiped:
        bits.append(f"pool wiped x{wiped}")
    if near:
        bits.append(f"near-miss x{near}")
    if requery:
        bits.append(f"requery fired, rescued {requery.get('rescued')} of {requery.get('fetched')}")
    return " · <span class='registerres'>registers: " + _html.escape(terms + " · " + " · ".join(bits)) + "</span>"


# Mirrors `need_generator.ROUTE_*` for the report copy only — same treatment and the same reason as
# `_NARROW_AT_FOR_REPORT` below: importing would drag the whole harness into the renderer's import
# path for three string constants. Held together by a pin test, not by an import.
_ROUTE_SLOT_FOR_REPORT = "slot"
_ROUTE_MODIFIER_FOR_REPORT = "modifier"
_ROUTE_NONE_FOR_REPORT = "none"


def _unresolved_how(res: dict[str, Any]) -> str:
    """R5 Pass F (F0). An unresolved term -> where it steered, or that it steered nowhere.

    THE DEFECT THIS CLOSES. `UNRESOLVED` used to be printed over three different outcomes: a term
    routed to a garment SLOT, a term routed as a query MODIFIER on a bounded category set, and a
    term that reached nothing at all. OBSERVED in Pass C — `scarves` rendered UNRESOLVED (in lane)
    across three drops that each served a scarf. A routed term and a missed term were the same line.

    THE SUFFIX WAS NOT THE INDICATOR, though it read like one. `in_lane` is
    `counted AND t in toward[:_LANE_MAX_TERMS]` (cap 4), and `test_lane_max_terms_is_what_in_lane_
    reports` pins that truncation deliberately — so `(not in lane)` ALSO covered "routed, counted,
    and truncated out of the lane string by the cap". A routed fifth term printed exactly what an
    unroutable term printed. The suffix survives here only on the routed outcomes, where it recovers
    its documented meaning: reached the prompt's lane string, or did not.

    PRESENT-ONLY, and this half is load-bearing rather than defensive. A trace recorded before F0
    carries no `route` key, and rendering it as a routing outcome would make an archived report
    claim a measurement that never ran — the same rule `_register_resolution_line` states in its own
    PRESENT vs ZERO comment. A pre-F0 trace renders byte-identically to what it rendered before.
    """
    if "route" not in res:
        return "✗ UNRESOLVED" + (" (in lane)" if res.get("in_lane") else " (not in lane)")
    route = res.get("route")
    if route == _ROUTE_NONE_FOR_REPORT:
        # No lane suffix: an unrouted term cannot be counted (need_generator §22b), so the suffix
        # could only ever read "(not in lane)" and would restate the ✗ it sits beside.
        return "✗ UNRESOLVED"
    cats = ",".join(res.get("route_categories") or []) or "?"
    lane = " (in lane)" if res.get("in_lane") else " (not in lane)"
    if route == _ROUTE_SLOT_FOR_REPORT:
        return f"→ {'slot' if len(res.get('route_categories') or []) == 1 else 'slots'} {cats}{lane}"
    if route == _ROUTE_MODIFIER_FOR_REPORT:
        return f"→ modifier on {cats}{lane}"
    # An unrecognised route value — a newer harness against an older renderer. Say the term routed
    # somewhere rather than inventing a name for it, and never silently print UNRESOLVED over it.
    return f"→ {route}{lane}"


def _adjacency_resolution_line(r: dict[str, Any]) -> str:
    """R5 Pass F (F5): what a brand ADJACENCY ask actually reached — board id 36.

    THE READING THIS EXISTS TO MAKE POSSIBLE. The first live F1 probe asked "who else makes stuff
    like Filson" and the next drop served Taylor Stitch and Red Wing. Both are in Filson's authored
    lateral set, so the mechanism looks like it worked. Both are ALSO in the persona's existing
    rugged lane, whose baseline drop had already served a Taylor Stitch crew — so the lane pool
    producing them unaided looks identical. Criterion 2 could not be filed either way.

    That is R4's Sunspel error: Sunspel served on 8 of 10 drops FROM THE LANE POOL rather than the
    toward channel, and was recorded as a win before anyone opened the ledger. A drop that agrees
    with a mechanism is not evidence the mechanism ran.

    So the line names the SEED, the EDGE, and the resolved NEIGHBOUR SET, which is what turns
    "these brands are consistent with the ask" into "these brands came from the ask".

    Reads: `adjacency: Filson (lateral) [graph] → Patagonia,Taylor Stitch,Red Wing,Timberland · allowlist 4`
    Or:    `adjacency: Samuel Zelig (lateral) 412ms ✗ NO NEIGHBOURS (no_products)`

    `source`, `latency_ms` and `reason` all render PRESENT-ONLY. A pre-F4 row carries none of them
    and must not be made to look as though it measured graph-vs-Catalog provenance, a network round
    trip, or a failure path — the same absent-key rule `_toward_resolution_line` follows. Same markup
    discipline too: inside the existing `$summary` slot, no new template key, no attribute on the
    card or meta opening tags."""
    import html as _html

    a = r.get("adjacency_resolution") or {}
    asks = a.get("asks") or []
    if not asks:
        return ""
    bits = []
    for ask in asks:
        seed = str(ask.get("brand") or "?")
        edge = str(ask.get("edge") or "?")
        src = f" [{ask['source']}]" if ask.get("source") else ""
        # R5 Pass F (F4, board id 66) — the Catalog round trip, PRESENT-ONLY. A graph-resolved row
        # carries no timing, so this renders exactly where a network call happened and nowhere else.
        # It is what answers board id 34's inline-versus-deferred question off a real arc.
        lat = f" {ask['latency_ms']:.0f}ms" if ask.get("latency_ms") is not None else ""
        neighbours = ask.get("neighbours") or []
        if neighbours:
            bits.append(f"{seed} ({edge}){src}{lat} → {','.join(str(n) for n in neighbours)}")
        else:
            # THE HONEST MISS, and it must be visible rather than absent. An off-graph seed and a
            # seed with no authored edges of that type both reach here, and either way the drop that
            # follows owes nothing to the ask — which is precisely what a reader would otherwise
            # attribute to it.
            #
            # R5 Pass F (F4, board id 66) — NAMED, not merely marked. This rendered one string for
            # nine failure paths and CD's F4 probe could not be filed against it: "F4 never ran",
            # "Shopify has no such brand", "our lexicons could not read its products" and "the graph
            # had nothing on that lane" are four different findings with four different fixes, and
            # they looked identical. The reason has been computed since F4 shipped; it reached the
            # log and not the page, which is the one-layer-short shape this round keeps finding.
            why = f" ({ask['reason']})" if ask.get("reason") else ""
            bits.append(f"{seed} ({edge}){src}{lat} ✗ NO NEIGHBOURS{why}")
    allowlist = a.get("allowlist") or []
    tail = f" · allowlist {len(allowlist)}"
    # The GAP between what the graph returned and what the prompt received is itself a finding: a
    # seed that survived exclusion, or a neighbour lost to dedup, shows up here and nowhere else.
    total = sum(len(ask.get("neighbours") or []) for ask in asks)
    if total != len(allowlist):
        tail += f" (of {total} resolved)"
    return " · <span class='adjres'>adjacency: " + _html.escape(" | ".join(bits) + tail) + "</span>"


def _catalog_tier_line(r: dict[str, Any]) -> str:
    """BGX: which tier served each NEED, by category.

    THE GAP THIS CLOSES. `CatalogRetriever.stats` is a flat process-level Counter and
    `_catalog_delta` reduces it to drop-level scalars, so the catalog block can say "t2 2 of 7
    needs" and nothing on the page can say WHICH two. Three board posts asked for the
    per-category read and every one of them had to be answered by inferring the category from a
    shipped product's brand — which only works when that product survived the caps, and could name
    one of Marcus's two broadened needs and not the other.

    Reads: `tiers: boots t2 (pool 1:1 2:4) | outerwear t1 | watches serpapi`

    POOL SPLIT ONLY WHEN IT IS MIXED. Under Branch B one need's pool holds Catalog survivors plus
    a tier-2 or SerpAPI extension, and that is the state worth seeing — it is the difference
    between "tier 1 could not serve this" and "tier 1 served it thinly and something topped it
    up". A single-tier pool adds nothing over `served_tier`, so it is suppressed.

    Render-only. Same markup discipline as `_toward_resolution_line`: appended inside the existing
    `$summary` slot, no new `string.Template` key, values escaped."""
    import html as _html  # module-local elsewhere in this file; keep the convention

    per_need = ((r.get("standalone_diag") or {}).get("per_need")) or r.get("per_need") or []
    bits = []
    for pn in per_need:
        # PRESENCE, not truthiness. A run recorded before this field existed has no key at all,
        # and rendering those needs as "serpapi" would state a measurement never taken.
        if "served_tier" not in pn and not pn.get("pool_tiers"):
            continue
        cat = str(pn.get("category") or pn.get("need") or "?")
        served = pn.get("served_tier")
        label = f"{cat} {'t' + served if served in ('1', '2') else (served or 'unserved')}"
        pool = pn.get("pool_tiers") or {}
        if sum(1 for v in pool.values() if v) > 1:
            label += " (pool " + " ".join(f"{k}:{v}" for k, v in pool.items() if v) + ")"
        bits.append(label)
    if not bits:
        return ""
    # Board 76: labelled STANDALONE. `served_tier` is `_tier_label(picks[0])` on the build_feed
    # path, and `looks_resolver` contributes no per-need row — so no look-role item can appear here.
    # CD read `belts t1` beside a SerpAPI belt and reasonably asked whether the stamp lied; it did
    # not, the belt was a LOOK ACCENT on a different path and the standalone belt was eaten by the
    # caps. Two objects, one word, and the line said nothing to separate them.
    return " · <span class='short'>tiers (standalone): " + " | ".join(_html.escape(b) for b in bits) + "</span>"


def _lane_line(r: dict[str, Any]) -> str:
    """The RESOLVED LANE, once per drop, plus the size of the vocabulary it resolved against.

    TWO JOBS, and they are not the same job (board 76).

    1. THE LANE IS THE THING THAT BRANCHES. It is what `select_brands` ranks on, and since the
       board-73 expansion it also drives signal counting, feed narrowing and the FEED FOCUS prompt.
       `debug["taste_tags"]` has carried it since R4 Pass B and no report has ever printed it —
       computed, persisted, rendered nowhere, which is the class `short_reasons` and `backfilled`
       spent 158 reports in.

    2. `vocab N` IS THE STALE DETECTOR, and it exists because the lane alone is NOT one. Both
       standard-pair personas resolve identically before and after the board-73 commit — Richard
       reads `classic, minimalist` either way — so a lane line would have told CD nothing about
       which commit a drop was running. The vocabulary COUNT moves whenever the vocabulary does,
       for every persona, whether or not their lane moves. That is the difference between an
       instrument that answers the question and one that merely looks like it does.

    ONCE PER DROP, not per need: the lane is identical across every need of a drop, so a per-need
    render would print it seven times and bury the one thing it is for.

    `lane none` when nothing resolved — ABSENT and EMPTY are different findings. A profile whose
    taste string reaches no token is the exact state that made `techwear` invisible for a whole
    round, and it must not look like a drop that never ran the gate."""
    import html as _html

    from services.fashion.brand_graph_schema import TASTE_DIRECTIONS

    per_need = ((r.get("standalone_diag") or {}).get("per_need")) or r.get("per_need") or []
    # PRESENCE, not truthiness, and read from the first need that carries the key: a run recorded
    # before this field existed has no key at all, and printing `lane none` for those would state a
    # measurement never taken.
    lane = next((pn["taste_tags"] for pn in per_need if "taste_tags" in pn), None)
    if lane is None:
        # The gate ran and resolved NOTHING (present-only means the key is dropped when empty), so
        # say so — but only if a gated need actually ran, which `gender_filter`/`ceiling` presence
        # cannot tell us. `brand_gate` in the counters is the honest signal that the gate was asked.
        if not any(("ceiling" in pn) or ("gender_filter" in pn) for pn in per_need):
            return ""
        lane = []
    shown = ", ".join(str(t) for t in lane) if lane else "none"
    return f" · <span class='short'>lane {_html.escape(shown)} · vocab {len(TASTE_DIRECTIONS)}</span>"


def _fit_floor_line(r: dict[str, Any]) -> str:
    """WHERE THE FIT FLOOR FIRED, per need (board 106).

    It landed at 58db40aa and rendered NOWHERE. CD read a drop the floor had visibly rewritten — the
    Cotopaxi scarf gone, six of seven needs routed ungated — and could not find a single number
    saying where it acted, so the only way to locate it was to infer from outcomes. That is the
    ninth instance of the class this round keeps punishing, and it is the one my own rule names: an
    instrument is not done when it is emitted, only when it is printed.

    TWO STATES, NAMED SEPARATELY, because they are different findings:
      `no-steer`  the lane had tokens and NOTHING matched -> [] -> open-web requery
      `padded`    something matched but not enough to fill the seats -> positives + filler

    Rendered on the BLEND summary rather than a per-need row on purpose: `_diag_need_line` is only
    reached by `_feed_board` and `_feed_report_html`, and a blended drop renders neither. Emitting
    into a function this report never calls is how it went missing in the first place."""
    import html as _html

    per_need = ((r.get("standalone_diag") or {}).get("per_need")) or r.get("per_need") or []
    no_steer, padded = [], []
    for pn in per_need:
        ff = pn.get("fit_floor") or {}
        if not ff:
            continue
        cat = str(pn.get("category") or pn.get("need") or "?")
        if ff.get("on_lane") == 0 and not pn.get("selected_brands"):
            no_steer.append(cat)
        elif ff.get("applied"):
            padded.append(f"{cat} {ff.get('on_lane', 0)}+{ff.get('padded', 0)}")
    if not no_steer and not padded:
        return ""
    bits = []
    if no_steer:
        bits.append("no-steer " + ", ".join(no_steer))
    if padded:
        bits.append("padded " + ", ".join(padded))
    return " · <span class='short'>fit floor: " + _html.escape(" | ".join(bits)) + "</span>"


def _toward_resolution_line(r: dict[str, Any]) -> str:
    """R3 Pass G: how each POSITIVE direction resolved, in the persona summary.

    The counterpart to `_rejection_line`. That one has said "✗ NOT ENFORCEABLE" for a rejection since
    Pass B; the positive side said nothing at all, so a term that reached no channel looked exactly
    like a term that steered the whole feed. `tailored` and `refined` sat in Marcus's ledger for five
    weeks and appear in no report on disk.

    Reads: `toward: scarves → slot scarves (in lane) | old-money ✓ classic,prep | Danner ✗ UNRESOLVED`

    R5 Pass F (F0) moved the unresolved branch into `_unresolved_how`, which separates a term that
    routed to a slot from one that reached nothing. See that docstring for what the old rendering
    collapsed.

    Plain markup appended INSIDE the existing `$summary` slot, following `_look_selection_line`. No new
    `string.Template` slot (a missing key makes `substitute` raise) and no attribute on the card or meta
    opening tags (`_parse_report` splits on the literal card div and regexes the meta div)."""
    import html as _html  # module-local elsewhere in this file; keep the convention

    t = r.get("taste_resolution") or {}
    terms = t.get("terms") or {}
    if not terms:
        return ""
    bits = []
    for term, res in terms.items():
        cls = res.get("class")
        if cls == "tag":
            how = "✓ " + ",".join(res.get("tags") or [])
        elif cls == "color":
            how = "→ colour"
        elif cls == "brand":
            how = f"→ brand {res.get('brand_slug') or '?'}"
        else:
            how = _unresolved_how(res)
        bits.append(f"{term} {how}")
    tail = f" · {t.get('counted_signals')} counted"
    if t.get("narrowed"):
        tail += f", narrowed {t.get('intensity')}"
    else:
        # The failure this pass exists to make visible: signals present, threshold not reached, so the
        # generator got no FEED FOCUS line at all.
        tail += f", NOT narrowed (needs {_NARROW_AT_FOR_REPORT})"
    return " · <span class='tasteres'>toward: " + _html.escape(" | ".join(bits) + tail) + "</span>"


# Mirrors need_generator._NARROW_AT for the report copy only — imported lazily would drag the whole
# harness into the renderer's import path for one integer.
_NARROW_AT_FOR_REPORT = 2


# R4 Pass A (Problem 11) / R6 C4. The title rules MOVED to `services/mart/display_title.py` so the
# app response and this report render the same string — `app_feed` passed the raw title straight
# through, which made every rule here report-only. See that module for the reasoning and the guard.
#
# Re-exported under the original private name because ~20 test imports and both card renderers in
# this file already speak it. The alias is the whole compatibility story; there is no second rule set.
_display_title = display_title


def _blend_report_html(results: list[dict[str, Any]]) -> str:
    """Fill the blend report template with the structured blend data: each LOOK as a folder-
    container (header + its product cards), then the standalone pieces. Card markup matches the
    persona/grid/card/origin classes _parse_report expects, so the saved report stays viewable
    through open_report/view_report/get_report. Format/CSS live in templates/blend_report.html —
    this only injects values into the slots."""
    import html as _html

    t = _load_blend_template()

    def _card(it: dict[str, Any], origin: str, label: str = "") -> str:
        img = _card_img_src(it)
        img_tag = f"<img src='{img}' alt=''>" if img else "<div style='height:200px;background:#f4f2ef'></div>"
        badge = (
            f" · 🔗 {_html.escape(_host_of(it.get('retailer_url')))}"
            if it.get("retailer_url")
            else " · 🔗 google (unresolved)"
        )
        meta = (f"{_html.escape(label)} · " if label else "") + (
            f"{_html.escape(str(it.get('brand') or '?'))} · {_html.escape(str(it.get('price') or '?'))}{badge}"
        )
        # R3 Pass B (I2) — persist the merchant SOURCE per item. The card carried brand, price and
        # the resolved retailer host, but never `source` — the field the source-tier gate actually
        # acts on. So "which merchant leaked into which drop" was unanswerable off disk, and the
        # Pass B tiering scan could only report per-drop tier COUNTS. Same class of gap as #18.
        #
        # Rendered as a span INSIDE the meta div, deliberately. `_parse_report` splits on the
        # literal "<div class='card'>" and regexes "<div class='meta'>(.*?)</div>" — an attribute
        # on either opening tag silently breaks parsing of EVERY report already on disk. A span is
        # invisible to both (`</span>` is not `</div>`), and `data-source` makes it greppable.
        src = str(it.get("source") or "").strip()
        source_tag = f" · <span class='src' data-source='{_html.escape(src)}'>{_html.escape(src)}</span>" if src else ""
        return t["CARD"].substitute(
            img=img_tag,
            origin=_html.escape(origin),
            url=_html.escape(str(it.get("url") or "#")),
            # R4 Pass A (Problem 11) — DISPLAY only. `it["title"]` is untouched, and stays the
            # identity key every exclusion, dedup and change_rate computation reads.
            title=_html.escape(_display_title(it.get("title"))),
            meta=meta,
            source=source_tag,
        )

    personas: list[str] = []
    for r in results:
        who, prof = r.get("who", {}) or {}, r.get("profile", {}) or {}
        looks_html: list[str] = []
        for le in r.get("looks", []) or []:
            g = le.get("grade") or {}
            j = g.get("judge") or {}
            flags = g.get("flags") or []
            cards = "".join(
                _card(it, "look", label=f"{le.get('name') or ''} · {it.get('slot') or ''}")
                for it in (le.get("items", []) or [])
            )
            # R3 Pass F (item 1): the taste bucket rides here, in the EXISTING $sub slot. It is the
            # first element of the sort key — the thing that decided this look led — and until now
            # it was computed inside a lambda and thrown away.
            bkt = (r.get("look_buckets") or {}).get(str(le.get("look_id") or ""))
            sub = (
                f"{_html.escape(str(le.get('taste_lane') or ''))} · palette "
                f"{_html.escape(str(le.get('palette') or ''))} · set-coherence {g.get('set_coherence')} · "
                f"judge {j.get('score_10', 'n/a')} · {le.get('covered')}/{le.get('role_total')} roles"
                + (f" · taste {bkt}" if bkt is not None else "")
            )
            # R5 Pass D (31a): why a role went uncovered, next to the grader's own
            # "missing required role: feet". The grader can say a role is missing; only this can say
            # what took it. `pool.arrived` is post-ENGINE, so a ceiling drop (31d, which runs inside
            # `run_spec`) shows up as a small `arrived`, and an exclusion shows up as the
            # after_taste -> after_rotation step. Both are visible when both fired.
            flags = list(flags) + [
                f"role {d.get('slot')} uncovered: pool "
                + " -> ".join(f"{k} {v}" for k, v in (d.get("pool") or {}).items())
                + (f" (rotation excluded {d['rotation'].get('excluded')})" if d.get("rotation") else "")
                for d in (le.get("role_diag") or [])
            ]
            flags_html = (
                f"<div class='flags'>flags: {_html.escape('; '.join(str(x) for x in flags))}</div>" if flags else ""
            )
            looks_html.append(
                t["LOOK"].substitute(
                    name=_html.escape(str(le.get("name") or le.get("look_id") or "")),
                    sub=sub,
                    flags=flags_html,
                    cards=cards,
                )
            )
        items = r.get("items", []) or []
        standalone = (
            t["STANDALONE"].substitute(cards="".join(_card(it, it.get("origin") or "affinity") for it in items))
            if items
            else ""
        )
        flag = (
            f"<div class='flag'>⚠ <b>FOR MARCUS / HARNESS:</b> {_html.escape(str(r['looks_note']))}</div>"
            if r.get("looks_note")
            else ""
        )
        summary = (
            f"ratio {r.get('ratio')} (looks {r.get('looks_included')}/{r.get('looks_requested')} · "
            f"pieces {r.get('standalone_included')}) · size {r.get('size')} thin={r.get('thin')} · "
            f"origins {_html.escape(str(r.get('origins')))} · {_html.escape(_blend_stat_line(r))}"
            # R3 Pass C (C1): markup, appended OUTSIDE the escape above. `_blend_stat_line` stays
            # plain text because it carries user-derived rejection terms; `_short_line` escapes its
            # own values and returns a `.short` span.
            f"{_short_line(r)}{_lane_line(r)}{_fit_floor_line(r)}{_catalog_tier_line(r)}{_look_selection_line(r)}"
            f"{_toward_resolution_line(r)}"
            f"{_adjacency_resolution_line(r)}{_register_line(r)}"
        )
        personas.append(
            t["PERSONA"].substitute(
                name=_html.escape(str(who.get("name") or who.get("persona_id") or "inline profile")),
                tier=_html.escape(str(who.get("tier") or "")),
                taste=_html.escape(prof.get("taste_identity") or prof.get("taste") or ""),
                # R2 Problem 8, folded in here per board #8: _feed_report_html has rendered
                # prefers/avoids all along, but the BLEND report — the one the 10-week persona
                # runs use — showed taste_identity only. Judging a feed against a taste you can't
                # see is the same class of gap as judging a signal against a card you can't see.
                prefers=_html.escape(", ".join(prof.get("preferences", []) or []) or "—"),
                avoids=_html.escape(", ".join(prof.get("rejections", []) or []) or "—"),
                owns=_html.escape(", ".join(prof.get("owns", []) or [])),
                # Phase 2: the chat panel (the MART surface = chat + feed). Empty for the plain
                # blended_feed tool, filled by mart_surface.
                #
                # R5 Pass A (Problem 12b): this now renders BELOW the grids. It sat above them,
                # which implied the signals produced the feed beneath. They did not — the user sees
                # the feed, reacts to cards in it, and the NEXT drop reflects those reactions. The
                # template order is the causal claim, and it was making the wrong one.
                chat=r.get("chat_html", ""),
                # R5 Pass A (Problem 12b): the seam banner gets its OWN slot rather than riding
                # `chat_html`. It rode there because that slot already existed and no new template
                # key could go missing — but a banner reading "this run crosses a state reset" has
                # to be at the TOP of the week, and moving the chat panel down would have carried
                # it along. `.substitute` (not `safe_substitute`) raises KeyError on a missing key,
                # and this is the only PERSONA call site, so the risk it was hedging against does
                # not apply to an explicit slot.
                seam=r.get("seam_html", ""),
                summary=summary,
                rejections=_rejection_panel(r),
                flag=flag,
                looks="".join(looks_html),
                standalone=standalone,
            )
        )
    return t["DOC"].substitute(personas="".join(personas))


# Board #6 P18(d), size budget. Measured over the 158 existing reports: mean 656 KB, max 6.4 MB,
# and 28 SINGLE-week documents already exceed 1 MB. A 10-week document repeats that per week, so
# signal cards are THUMBNAILS — capped in CSS, and never a second full-size data-URL image. The
# combined document is open_report-only by construction; it is not expected to survive view_report
# or any inline path, and saying so here is cheaper than discovering it at validation.
_SIGNAL_THUMB_PX = 64


def _signal_card_html(card: dict[str, Any] | None) -> str:
    """The product card a signal was APPLIED TO, rendered inline with the gesture (board #6 P18).

    Before this, a turn carried only `ref` — and `ref` is the item's BRAND, so the panel read
    "👎 not my style: Nautica" for a gesture on a specific Nautica tee. Every same-brand
    mis-target (P2) was therefore invisible in the report, which is how P2 and P18 hid each
    other. Judging whether a signal was sensible now needs no cross-reference to a data log.
    """
    import html as _html

    if not card:
        return ""
    # R5 Pass A (Problem 15). This read the raw title, which is how the whitespace corruption the
    # founder reported reached the artifact: `_display_title` has collapsed whitespace runs since
    # R4 Pass A, and NOT ONE product card carries a multi-space run — every observed instance
    # ("ALD / New     Balance       475", 5 of them) is here, in a path that bypassed it. The
    # signal card is the same product judged in a different place; it gets the same treatment.
    title = _display_title(card.get("title") or card.get("name"))
    img = str(card.get("image_url") or "")
    # Thumbnail only, and lazy — see _SIGNAL_THUMB_PX. Remote src by design: this markup is for
    # the combined multi-week document, where inlining a data URL per signal is what blows it up.
    thumb = (
        f"<img src='{_html.escape(img)}' alt='' loading='lazy' "
        f"style='width:{_SIGNAL_THUMB_PX}px;height:{_SIGNAL_THUMB_PX}px;object-fit:cover;"
        f"border-radius:4px;flex:0 0 auto'>"
        if img
        else f"<div style='width:{_SIGNAL_THUMB_PX}px;height:{_SIGNAL_THUMB_PX}px;background:#f4f2ef;"
        f"border-radius:4px;flex:0 0 auto'></div>"
    )
    meta = " · ".join(
        _html.escape(str(x))
        for x in (card.get("brand"), card.get("price"), card.get("source"))
        if x  # a missing price/source is common on locally-injected items; don't render "None"
    )
    url = str(card.get("retailer_url") or card.get("product_url") or "")
    link = f" · <a href='{_html.escape(url)}'>open</a>" if url else ""
    return (
        "<div class='extra signal-card' style='display:flex;gap:10px;align-items:center;margin-top:6px'>"
        f"{thumb}"
        f"<div><div><b>{_html.escape(title)}</b></div>"
        f"<div style='font-size:11px;color:#666'>{meta}{link}</div></div>"
        "</div>"
    )


def _activity_panel_html(history: list[dict[str, Any]], *, produced_week: int | None = None) -> str:
    """Render the Mart interaction history into the activity panel (CD #200): each entry =
    the user action (typed feedback, or a +/-/tap signal on a card) + Eura's utility reply,
    signal-badged, with a regen's delta inlined. Reuses the CHAT/CHATTURN sub-templates so
    the format stays in the template, and uses classes the report parser ignores (it only
    reads .card), so the saved report still round-trips through open_report/view_report.

    R5 Pass A (Problem 12a): `history` is now ONE WEEK's slice, not the whole run. The caller
    owns the watermark — see `mart_surface`.

    `produced_week` names the week this regen PRODUCED, and the caller computes it AT DROP TIME.
    It was derived from the run's week count during a later render, so every drop named whatever
    week the run had reached by then and two drops both read `-> wk2` (CD board id 5). A label
    computed from live state, inside the fix for live state leaking across weeks.

    THE LABEL GOES ON THE LAST DELTA-BEARING TURN ONLY. A week's slice can hold two of them —
    week 1 holds the drop that CREATED it as well as the drop that closes it — and labelling both
    `-> wk2` states, in the artifact, that a drop produced a week it did not. Writing a false
    causal claim into the report is the exact defect this pass exists to remove, so it must not be
    introduced by the fix for it."""
    import html as _html

    if not history:
        return ""
    t = _load_blend_template()
    # what the user "said"/did, per signal kind.
    glyph = {"positive": "👍 liked", "negative": "👎 not my style", "interest": "👁 opened"}
    # The index of the turn that CLOSES this week — see the `produced_week` note above. Only that one
    # is labelled; an earlier delta in the same slice produced this week, not the next.
    closer = max((i for i, h in enumerate(history) if h.get("delta")), default=-1)
    turns: list[str] = []
    for i, h in enumerate(history):
        kind = str(h.get("kind") or "feedback")
        action = str(h.get("message") or "") if kind == "feedback" else f"{glyph.get(kind, kind)}: {h.get('ref') or ''}"
        extra = _signal_card_html(h.get("card"))
        # R3 Pass C (C4) — WHAT THE REF RESOLVED TO, and whether the tap changed anything. The
        # 19.5 mis-target read (four "Nautica" taps -> one tee exclusion, one sport-coat
        # mis-target) could only be reconstructed by replaying refs by hand against the resolver.
        # A gesture that resolved shows its card above; one that did not now says which kind of
        # nothing it was, instead of leaving a turn that reads like a suppression.
        if h.get("unresolved"):
            why = (
                "ref named more than one card — no state changed"
                if h.get("ambiguous")
                else "ref matched no card — no state changed"
            )
            extra += f"<div class='extra noop'>⊘ {_html.escape(why)}</div>"
        # R3 validation item 3 — a duplicate has to be VISIBLE. Board id 21's arm 3 carried two
        # identical feedback turns and the only way to see it was to read the raw panel text; the
        # numbers it produced (a promotion, a doubled magnitude, a burned drop) all read as a
        # classifier result instead. Same noop treatment as an unresolved ref, one door over.
        if h.get("duplicate"):
            why = (
                "identical to the previous message — ledger unchanged, rebuild resumed"
                if h.get("resumed")
                else "identical to the previous message — ledger unchanged, nothing rebuilt"
            )
            extra += f"<div class='extra noop'>⊘ {_html.escape(why)}</div>"
        if h.get("delta"):
            d = h["delta"]
            # entry key = (type, title|look_id, [source]); k[1] is the human-readable name.
            new = ", ".join(k[1] for k in d.get("new_items", []) if len(k) > 1) or "—"
            drop = ", ".join(k[1] for k in d.get("dropped_items", []) if len(k) > 1) or "—"
            produced = f" &rarr; wk{produced_week}" if produced_week is not None and i == closer else ""
            extra += (
                f"<div class='extra delta'>feed regenerated{produced} · kept {d.get('kept')} · "
                f"<span class='new'>new {d.get('new')}: {_html.escape(new)}</span> · "
                f"<span class='drop'>dropped {d.get('dropped')}: {_html.escape(drop)}</span> · "
                f"moved {d.get('moved')}</div>"
            )
        turns.append(
            t["CHATTURN"].substitute(
                message=_html.escape(action),
                intent=_html.escape(kind),
                reply=_html.escape(str(h.get("reply") or "")),
                extra=extra,
            )
        )
    return t["CHAT"].substitute(turns="".join(turns))


def _unique_path(directory: Path, stem: str, suffix: str = ".html") -> Path:
    """A path that does not already exist — board #12, B2.

    Report filenames are stamped at SECOND resolution with no uniqueness guard, so two writes
    inside one second silently destroyed the first. Three consecutive offline drops produced
    three writes to ONE filename; a live run only escaped it because SerpAPI made the drops
    slower than a second apart. Same evidence-loss failure as Problem 18 in different clothes,
    and worse on the fast path the simulator actually runs on."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{stem}{suffix}"
    n = 2
    while path.exists():
        path = directory / f"{stem}-{n}{suffix}"
        n += 1
    return path


_RUN_STAMP_GUARD = threading.Lock()
_LAST_RUN_STAMP: dict[str, Any] = {"stamp": "", "n": 1}


def _run_stamp() -> str:
    """A stable id for one run's document, fixed when the run starts, and UNIQUE.

    Second resolution alone is not unique. Two runs started inside the same second got
    the same id, and since a run document overwrites in place by design (see the write
    below — that is deliberate, week 2 rewrites week 1's file), the second run silently
    took over the first run's document and the two merged into one unreadable report.
    That is Problem 18's evidence loss wearing different clothes, and the same collision
    made test_reset_starts_a_new_run_document flaky in CI with the surreal

        assert '…run_dev_20260820-201057.html' != '…run_dev_20260820-201057.html'

    NOT routed through _unique_path: that checks the filesystem, and a run document is
    SUPPOSED to already exist on week 2. Uniqueness has to come from the id, not the path.

    The suffix only appears on an actual collision, so the readable single-run case is
    unchanged.
    """
    import datetime

    base = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    with _RUN_STAMP_GUARD:
        if base == _LAST_RUN_STAMP["stamp"]:
            _LAST_RUN_STAMP["n"] += 1
            return f"{base}-{_LAST_RUN_STAMP['n']}"
        _LAST_RUN_STAMP["stamp"] = base
        _LAST_RUN_STAMP["n"] = 1
    return base


def _write_blend_report(results: list[dict[str, Any]], name: str) -> str:
    """Write a blended-feed report to evals/ (matches the feed_report_* glob the viewing
    tools use) and return the path."""
    import datetime

    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = _unique_path(_BACKEND.parent / "evals", f"feed_report_blend_{name}_{ts}")
    path.write_text(_blend_report_html(results), encoding="utf-8")
    return str(path)


def _state_digest(state: dict[str, Any] | None) -> str:
    """The one-line ledger read a seam banner needs on each side: how much steering existed."""
    import html as _html

    if not state:
        return "no ledger recorded"
    bits = []
    # R5 Pass A (Problem 14): `demotions` joins the list. A seam banner reporting "ledger empty"
    # on a side carrying four card negatives is the same wrong read the state block produced —
    # every other bucket here is term- or item-keyed, so an accumulated brand demotion counted
    # toward none of them.
    for key in ("toward", "away", "demotions", "rejected", "disliked", "saved", "interest"):
        val = state.get(key)
        if isinstance(val, dict | list) and len(val):
            bits.append(f"{key} {len(val)}")
    return _html.escape(", ".join(bits) or "ledger empty")


def _seam_banner_html(seam: dict[str, Any]) -> str:
    """Draw the break. Rendered into the week's `chat_html` slot — an arbitrary-HTML slot the
    template already carries — so no new template key can go missing the way `standalone_meta`
    silently did in Pass E."""
    return (
        "<div class='flag' style='margin:0 0 12px'>⚠ <b>RUN CONTINUES ACROSS A STATE RESET.</b> "
        "The MCP process restarted here. The report resumed; the mart ledger did NOT — "
        "sessions are in-process and nothing hydrates them from disk. "
        f"Before: {_state_digest(seam.get('before_state'))}. "
        f"After: {_state_digest(seam.get('after_state'))}. "
        "Weeks either side of this line are not one continuous arc.</div>"
    )


def write_run_report(
    weeks: list[dict[str, Any]], persona: str, *, run_id: str = "", seams: list[dict[str, Any]] | None = None
) -> str:
    """ONE scrollable document for a WHOLE multi-week run — board #6 P18.

    A 10-week run used to produce 11 standalone files with timestamp-only names, and inline
    profile runs ALL saved as `feed_report_blend_inline_<ts>.html`, so personas were
    indistinguishable. That is not only a reviewing cost: it is why Richard's Phase 1 run could
    not be re-read off disk when the P9 baseline needed rebuilding — 33 inline files, no way to
    tell which were his.

    `_blend_report_html` already accepted a LIST, so this is a caller change, not a rewrite.
    Each entry is one week, labelled with its week number and change_rate via the `who` block the
    renderer already prints.

    OPEN_REPORT ONLY (P18(d)). Ten weeks of feed grids is far past what any inline path carries —
    28 SINGLE-week reports on disk already exceed 1 MB and the largest is 6.4 MB. Signal cards
    are thumbnails for the same reason. Do not route this through view_report.

    `persona` names the file, so a run is findable by WHO it was rather than only when it ran.
    """
    import datetime

    slug = "".join(c if c.isalnum() or c in "-_" else "-" for c in (persona or "inline")).strip("-") or "inline"
    # R4 Pass A (6a-bis): seams are keyed by the number of weeks that preceded them, so the banner
    # lands at the TOP of the first week on the far side of the break.
    by_index: dict[int, list[dict[str, Any]]] = {}
    for s in seams or []:
        by_index.setdefault(int(s.get("after_week") or 0), []).append(s)
    stamped: list[dict[str, Any]] = []
    for i, wk in enumerate(weeks):
        w = dict(wk)
        who = dict(w.get("who") or {})
        cr = w.get("change_rate")
        who["tier"] = f"week {w.get('week', i)}" + (f" · change_rate {cr}" if cr is not None else "")
        w["who"] = who
        if i in by_index:
            # R5 Pass A: into `seam_html`, not `chat_html`. The chat panel now renders below the
            # grids (Problem 12b) and this banner must stay at the top of the week.
            w["seam_html"] = "".join(_seam_banner_html(s) for s in by_index[i]) + (w.get("seam_html") or "")
        stamped.append(w)

    ts = run_id or datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = _BACKEND.parent / "evals" / f"feed_report_run_{slug}_{ts}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    # OVERWRITES ON PURPOSE — do NOT route this through _unique_path. A run's document is
    # rewritten in place on every drop so it is always current: week 1 lands a file, week 2
    # rewrites the same file with two sections, and so on. Uniquifying here would put each week
    # in its own file and reinstate exactly the Problem 18 sprawl this exists to remove. The
    # stable `run_id` is what makes the overwrite addressable.
    path.write_text(_blend_report_html(stamped), encoding="utf-8")
    return str(path)


@mcp.tool()
async def feed(
    persona_id: str = "",
    profile: dict[str, Any] | None = None,
    tier: str = "cold",
    top_n: int = 10,
    config: str = "brand_gate_filtered",
    with_taste: bool = True,
    judge: bool = True,
    visual: bool = True,
    log: bool = True,
    embed_images: bool = True,
    report: bool = False,
    report_all: bool = False,
    show: bool = False,
    retrieval_preset: str = "",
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
    report=True writes a self-contained downloadable HTML report (images baked in) to
    evals/ and returns its path — for visual evaluation OUTSIDE inline chat, where the
    artifact iframe / container can't reach Google's CDN (board #71). report_all=True
    runs all four roster personas at `tier` into ONE combined report (the calibration
    workflow: one command -> a scrollable report). show=True is the paired-review mode
    (board #85): build the feed, write a full-quality report, OPEN it in Wahab's browser
    (the card grid) AND return the inline Image board for CD — both see the same feed at
    once, in one call, no separate open_report step. Every run appends to the calibration
    log (board #66) for the Wahab+CD judge-calibration loop.

    `retrieval_preset` toggles the brand-diversity flags for THIS CALL only, without touching
    Railway or restarting the box — `production` (what Railway actually has set) or `diversity`
    (all four diversity flags on). Empty (the default) is a no-op: the ambient environment wins
    and the call is byte-identical to before the parameter existed. See RETRIEVAL_PRESETS.
    """
    with contextlib.redirect_stdout(sys.stderr), _retrieval_preset(retrieval_preset):
        from services.mart.harness.personas import get_persona, list_personas

        _kw = dict(top_n=top_n, config=config, with_taste=with_taste, judge=judge, log=log)

        if report_all:
            # Run the 4 personas CONCURRENTLY (gather) instead of sequentially — 4x
            # SerpAPI/LLM/searches in series blew past the MCP's ~4-min window (board #72).
            # Image downloads are blocking, so offload them to threads too.
            async def _one(pid: str) -> dict[str, Any]:
                p = get_persona(pid)
                r = await _run_feed(p.profile(tier), {"persona_id": pid, "name": p.name, "tier": tier}, **_kw)
                await asyncio.to_thread(_embed_images, r["feed"])  # full-res in the file (get_report shrinks on read)
                return r

            results = list(await asyncio.gather(*[_one(pid) for pid in ("marcus", "dev", "theo", "cole")]))
            path = _write_report(results, f"all_{tier}")
            return {
                "report_path": path,
                "personas": [
                    {
                        "persona_id": r["who"]["persona_id"],
                        "judge": (r.get("judge") or {}).get("score_10"),
                        "size": r["size"],
                    }
                    for r in results
                ],
            }

        if profile:
            prof, who = profile, {"source": "inline"}
        elif persona_id:
            persona = get_persona(persona_id)
            if persona is None:
                return {
                    "error": f"unknown persona {persona_id!r}",
                    "personas": [p["persona_id"] for p in list_personas()],
                }
            prof, who = persona.profile(tier), {"persona_id": persona.persona_id, "name": persona.name, "tier": tier}
        else:
            return {"personas": list_personas()}

        result = await _run_feed(prof, who, **_kw)
        if report:
            _embed_images(result["feed"])  # full-res in the file; get_report shrinks on read
            path = _write_report([result], who.get("persona_id") or "inline")
            return {
                "report_path": path,
                "judge": result.get("judge"),
                "size": result["size"],
                "origins": result.get("origins"),
            }
        if show:
            # ONE call -> Wahab sees the full-quality card grid in a browser tab AND CD sees
            # the same items inline as Image objects (board #85): build + open + return-board,
            # so every calibration run pairs the two views with no manual open_report step.
            import webbrowser

            _embed_images(result["feed"])  # full-res for the saved report + browser
            path = _write_report([result], who.get("persona_id") or "inline")
            webbrowser.open(Path(path).resolve().as_uri())
            board = _feed_board(result)
            board.insert(0, f"Opened the full card-grid report in your browser: {Path(path).name}")
            return board
        if visual:
            return _feed_board(result)
        if embed_images:  # structured: embed AFTER the (lean) log was written
            _embed_images(result["feed"])
        return result


@mcp.tool()
async def blended_feed(
    persona_id: str = "",
    profile: dict[str, Any] | None = None,
    tier: str = "cold",
    look_ids: list[str] | None = None,
    looks_count: int = 2,
    standalone_count: int = 7,
    budget_tier: str = "accessible",
    config: str = MART_CONFIG,  # the app factory's config — was "brand_gate_filtered", a drift from the app (§6)
    with_taste: bool = True,
    grade_looks: bool = True,
    set_id: str = "eura_mart_looks",
    visual: bool = True,
    embed_images: bool = True,
    report: bool = False,
    show: bool = False,
    retrieval_preset: str = "",
) -> Any:
    """Build a BLENDED feed — the proactive feed as a BLEND of origins (founder #182,
    CD #188/#189), NEVER all-looks. Default ~2 look CONTAINERS + ~7 standalone pieces =
    8-10 cards:
      - LOOKS (origin 3): each chosen Look is resolved across tiers + graded and kept
        WHOLE as a container (one entity wrapping its role products; CD #188 = container,
        not flattened). `look_ids` chooses which to consider (default: all in `set_id`);
        the ratio trims to `looks_count` (best set-coherence first). The official looks
        file is empty on main (lands via the review PR) -> a standalone-only blend is the
        honest v1 default until looks merge.
      - STANDALONE PIECES (origin 2): need_generator -> build_feed gap/affinity/
        enhancement, capped at `standalone_count` (best score first), deduped against
        products already inside a look. (Origin 1, explicit user-stated needs, is
        Marcus's lane and joins as more pieces once that read lands.)

    The blend RATIO (`looks_count`/`standalone_count`) is configurable so the cadence
    simulator can sweep it — defaults are CD #189's locked 2/7. Set the user by
    `profile` (inline coaching struct) or `persona_id` (+ closet `tier` cold/warm);
    `budget_tier` is the per-category ceiling tier for look resolution. `visual`=True
    returns a picture board (looks as containers, then loose pieces); visual=False
    returns the structured blend. `report`=True writes a self-contained HTML report
    (looks rendered as folder-containers, then the pieces) to evals/ and returns its
    path — viewable via the SAME open_report/view_report/get_report tools (saved as
    feed_report_blend_*). `show`=True writes the report, opens it in the local browser,
    AND returns the inline board (the paired-review path). When no looks are loaded
    (eura_mart_looks.json empty/absent — it lands via the unmerged looks PR #270), the
    report + board carry a FLAG telling Marcus what to merge to light up the looks half.
    Needs SERPAPI_KEY for real products.

    `retrieval_preset` toggles the brand-diversity flags for THIS CALL only, without touching
    Railway or restarting the box — `production` (what Railway actually has set) or `diversity`
    (all four diversity flags on). Empty (the default) is a no-op: the ambient environment wins
    and the call is byte-identical to before the parameter existed. See RETRIEVAL_PRESETS.

    NOTE FOR THE LABELLING ROUND: the off-graph cards that surfaced in the 2026-08-27 flags-on
    run landed 11-of-16 inside LOOKS, which carry no brand cap of any kind, so this tool — not
    `feed` — is where the diversity arm's real output shows up."""
    with contextlib.redirect_stdout(sys.stderr), _retrieval_preset(retrieval_preset):
        from services.mart.harness.feed_blend import build_blended_feed
        from services.mart.harness.looks import get_look, get_look_set
        from services.mart.harness.personas import get_persona, list_personas

        if profile:
            prof, who = profile, {"source": "inline"}
        elif persona_id:
            persona = get_persona(persona_id)
            if persona is None:
                return {
                    "error": f"unknown persona {persona_id!r}",
                    "personas": [p["persona_id"] for p in list_personas()],
                }
            prof, who = persona.profile(tier), {"persona_id": persona.persona_id, "name": persona.name, "tier": tier}
        else:
            return {"personas": list_personas(), "hint": "pass persona_id or profile; look_ids picks looks"}

        if look_ids:
            looks = [lk for lid in look_ids if (lk := get_look(lid, set_id=set_id))]
        else:
            looks = get_look_set(set_id)

        result = await build_blended_feed(
            prof,
            looks,
            looks_count=looks_count,
            standalone_count=standalone_count,
            budget_tier=budget_tier,
            config=config,
            with_taste=with_taste,
            grade_looks=grade_looks,
            # CD Pass D (D0): this is the eval/report path — it wants each need's full ranked
            # candidate list + per-stage dropped titles. Production (Mart.build) leaves it off,
            # since that blend is persisted to users.mart_state.
            diagnostics=True,
        )
        result["who"] = who
        # THE FLAG FOR MARCUS: standalone-only, and WHY. Set once here so the report, the browser
        # view and the inline board all carry it.
        #
        # BOARD 102 — IT USED TO ASSERT A CAUSE IT NEVER CHECKED. Any zero-look drop printed "the
        # looks file is empty/absent, merge PR #270", and on a WOMEN'S drop that is false: the file
        # holds four looks and every one of them is `gender: men`, so `filter_looks_by_gender`
        # empties her pool by design. CD spent a real investigation on a missing checkout that was
        # not missing. A diagnostic that names the wrong cause is worse than none — it is the
        # render-nowhere class inverted, asserting instead of omitting.
        result["looks_note"] = _looks_note(result, prof) if result.get("looks_available", 0) == 0 else None

        if report or show:
            _embed_images([it for le in result["looks"] for it in le.get("items", [])])
            _embed_images(result["items"])
            path = _write_blend_report([result], who.get("persona_id") or "inline")
            if show:
                import webbrowser

                webbrowser.open(Path(path).resolve().as_uri())
                board = _blend_board(result)
                board.insert(0, f"Opened the blended-feed report in your browser: {Path(path).name}")
                return board
            return {
                "report_path": path,
                "looks_included": result["looks_included"],
                "standalone_included": result["standalone_included"],
                "looks_note": result["looks_note"],
            }
        if visual:
            return _blend_board(result)
        if embed_images:
            _embed_images([it for le in result["looks"] for it in le.get("items", [])])
            _embed_images(result["items"])
        return result


# ---------------------------------------------------------------------------
# Mart SURFACE — the feedback-only mart (CD #200, supersedes #195). ONE stateful
# Mart per persona kept in-process so signals compound: typed feedback + explicit
# positive/negative reshape state and regen the feed; implicit interest accumulates.
# NO ask (that lives in the coaching session). The Mart object IS the app contract.
# ---------------------------------------------------------------------------

_MART_SESSIONS: dict[str, Any] = {}
# Board #12 B3: accumulated week payloads per mart session, so `report=True` can write ONE run
# document instead of a fresh single-week file per drop. Keyed like _MART_SESSIONS and cleared
# by the same `reset`, so a run's lifetime is exactly its session's.
_MART_RUNS: dict[str, dict[str, Any]] = {}

# R4 Pass A (6a). The accumulator above is process-local, and that is the whole of Problem 18's
# survival. Measured on disk before the fix: 96 feed_report_run_*.html files, of which exactly TWO
# held more than one week. The mechanism was correct — three sequential drops in one process do
# accumulate into one document — and its LIFETIME was wrong. A review arc spans a restart, so every
# drop after one started a new run_id and a new file.
#
# The manifest persists the week PAYLOADS rather than rendered HTML on purpose: old weeks then
# re-render under the current template, so a run that spans a template change stays internally
# consistent instead of becoming a scrapbook of two formats.
# Identifies THIS process. A manifest found on disk carrying a different boot id is the signal that
# the run outlived the process — see `_seam_for_restart` for why that has to be rendered, not just
# recovered from.
_BOOT_ID = uuid.uuid4().hex[:12]


def _run_state_dir() -> Path:
    """Derived per call, not captured at import, so monkeypatching `_BACKEND` redirects manifests
    the same way it already redirects report writes. A module-level constant here silently wrote
    test manifests into the real evals/ directory AND leaked run state between tests."""
    return _BACKEND.parent / "evals" / "run_state"


def _manifest_path(session_key: str) -> Path:
    return _run_state_dir() / f"run_{hashlib.sha1(session_key.encode()).hexdigest()[:16]}.json"


def _load_run(session_key: str) -> dict[str, Any] | None:
    """Rehydrate a run manifest from disk. Returns None when there is none, or when the file is
    unreadable — a corrupt manifest must start a fresh run, never crash a drop."""
    p = _manifest_path(session_key)
    if not p.exists():
        return None
    try:
        run = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        logger.warning("[RUN] unreadable manifest %s — starting a fresh run", p.name)
        return None
    return run if isinstance(run, dict) and isinstance(run.get("weeks"), list) else None


def _save_run(session_key: str, run: dict[str, Any]) -> None:
    """Best-effort persist. A failure here must not fail the drop — the HTML is already written and
    the in-process accumulator still holds the run."""
    try:
        _run_state_dir().mkdir(parents=True, exist_ok=True)
        _manifest_path(session_key).write_text(json.dumps(run, default=str), encoding="utf-8")
    except Exception as exc:  # pragma: no cover — disk-full / permissions
        logger.warning("[RUN] could not persist manifest: %s", exc)


def _drop_run_manifest(session_key: str) -> None:
    """`reset=True` starts a fresh session, so it must also start a fresh run — otherwise the
    manifest resurrects the run the reset was asked to end."""
    with contextlib.suppress(Exception):
        _manifest_path(session_key).unlink(missing_ok=True)


def _seam_for_restart(run: dict[str, Any], after_state: dict[str, Any] | None) -> dict[str, Any]:
    """A SEAM: the run document continues across a point where the LEDGER did not.

    This is the half of 6a that matters. `_MART_SESSIONS` holds live Mart objects and nothing
    hydrates them from disk (`build_mart` accepts a `state=` argument; `mart_surface` never passes
    one), so a restart wipes toward / away / disliked / saved. Persisting the report across that
    boundary without saying so produces a document that reads as one continuous evolution and is in
    fact two arcs stitched at a state reset — and the founder would be making editorial judgements
    about steering across a seam that is not on the page. That is a render-nowhere instrument inside
    the fix for the render-nowhere problem.

    So the manifest records it and the document draws it, with the ledger on BOTH sides.
    """
    return {
        "after_week": len(run.get("weeks") or []),
        "kind": "process_restart",
        "before_state": run.get("last_state"),
        "after_state": after_state,
    }


def _session_key(persona_id: str, profile: dict[str, Any] | None, tier: str, set_id: str) -> str:
    if profile:
        import hashlib
        import json as _json

        h = hashlib.sha1(_json.dumps(profile, sort_keys=True).encode()).hexdigest()[:12]
        return f"inline:{h}:{set_id}"
    return f"{persona_id}:{tier}:{set_id}"


def _card_row(entry: dict[str, Any]) -> dict[str, Any]:
    """One feed entry as STRUCTURED data — the machine-readable twin of `feed_digest`.

    `feed_digest` is display strings truncated to 48 chars. That is right for a human
    reading a turn and useless to anything that has to GRADE the drop: the mart harness
    was handed `[item] ALD / New Balance 475` and could not say what it cost, who made it
    or where to buy it, so every turn scored zero readable cards (F-018). The products
    were never missing — they live on the Mart object, which sits in THIS process while
    the harness sits on the far end of a stdio pipe and cannot reach them.

    `extract_cards` looks for a `cards` key FIRST, so emitting the rows here closes the
    seam with no change on the harness side and no loosening of its card test.

    Deliberately a SLIM projection rather than the raw entry: the report path embeds
    images as data URIs, and returning those on every call would inflate a response whose
    caller wanted a title and a price. Same fields `scripts/validate_catalog_hybrid.py`
    already reads off the live feed.
    """
    # Lazy, matching every other `services.mart.harness` import in this module — the
    # package is heavy and module-level import would pay for it on every server start.
    from services.mart.harness.feed_blend import ITEM_ENTRY, LOOK_ENTRY

    product = entry.get("product") or entry
    row: dict[str, Any] = {
        "type": entry.get("type"),
        "title": _display_title(product.get("title") or product.get("name")),
    }
    # SPARSE, not null-filled, and that is load-bearing rather than tidiness. The harness's
    # `_looks_like_card` tests KEY PRESENCE for the commerce fields (`"brand" in row`), not
    # truthiness — so emitting `"brand": None` on a look would make an outfit read as a
    # purchasable product carrying no price, no brand and no url, which is precisely the
    # false card F-018 exists to prevent. An absent key is an honest "we do not have this".
    for key, value in (
        ("brand", product.get("brand")),
        ("price", product.get("price")),
        ("url", product.get("retailer_url") or product.get("url") or product.get("product_url")),
        ("image_url", product.get("image_url")),
        ("engine", product.get("engine")),
        ("seller_domain", product.get("seller_domain")),
        ("origin", entry.get("origin") if entry.get("origin") is not None else product.get("origin")),
    ):
        if value is not None and value != "":
            row[key] = value
    if entry.get("type") == LOOK_ENTRY:
        # A look is an outfit, not a purchasable thing: no price, no brand, no url, so it
        # does NOT pass the harness's card test — which is correct, and is why that test
        # must not be loosened to accept it. Its ITEMS are real products and WERE on
        # screen, so they are carried nested and grading gets to see them.
        row["look_id"] = entry.get("look_id")
        row["item_count"] = entry.get("item_count")
        row["items"] = [_card_row({"type": ITEM_ENTRY, **it}) for it in (entry.get("items") or [])]
    return row


def _turn_view(mart: Any, turn: dict[str, Any] | None) -> dict[str, Any]:
    """A signal turn as a compact, text-forward response (CD #200 = utility voice).
    Carries Eura's reply, what changed, the saved collection, and — on a regen — the
    delta + a short new-feed digest."""
    out: dict[str, Any] = {
        "reply": (turn or {}).get("reply"),
        "signal": (turn or {}).get("kind"),
        "regenerated": (turn or {}).get("regenerated", False),
        "state": mart.state_view(),
        # R5 Pass A (CD board id 5) — THE FOURTH BYPASS. Both of these lists read the raw title, so
        # `ALD / New     Balance       475` came back with its space runs intact on every turn. This
        # is the surface CD reads on every call of an arc — more often than the report — and it was
        # the one title path still going around the normaliser after F1 fixed the other two.
        #
        # `saved` is included even though the board only named `feed_digest`: it is the same read of
        # the same field two lines apart, and fixing one of a matched pair is how the next reviewer
        # ends up filing the other as a new defect.
        "saved": [
            f"{_display_title(s.get('title') or s.get('name'))[:54]} | {s.get('brand') or '?'} | {s.get('price') or '?'}"
            for s in mart.saved_collection
        ],
    }
    if turn and turn.get("delta"):
        out["delta"] = turn["delta"]
    feed = mart.feed or {}
    out["feed_digest"] = {
        "ratio": feed.get("ratio"),
        "size": feed.get("size"),
        "looks": feed.get("looks_included"),
        "standalone": feed.get("standalone_included"),
        "items": [
            f"[{e.get('type')}] {_display_title(e.get('name') or e.get('title'))[:48]}"
            for e in (feed.get("feed") or [])
        ],
    }
    # The same feed, unabbreviated. `feed_digest` stays exactly as it was — this is
    # additive, so nothing reading the strings today changes.
    out["cards"] = [_card_row(e) for e in (feed.get("feed") or [])]
    return out


@mcp.tool()
async def mart_surface(
    feedback: str = "",
    signal: str = "",
    card: str = "",
    persona_id: str = "",
    profile: dict[str, Any] | None = None,
    tier: str = "cold",
    look_ids: list[str] | None = None,
    set_id: str = "eura_mart_looks",
    looks_count: int = 2,
    standalone_count: int = 7,
    budget_tier: str = "accessible",
    config: str = MART_CONFIG,  # the app factory's config — one source of truth (§6)
    with_taste: bool = True,
    grade_looks: bool = True,
    regen_now: bool = True,
    regen: bool = False,
    reset: bool = False,
    report: bool = False,
    show: bool = False,
    run_label: str = "",  # R4 Pass A (6b): name the run document by WHO, not just when
    resolve_links: bool = False,  # CD Pass A: OFF by default (~17 SerpAPI lookups/drop); ON to review link quality
) -> Any:
    """Drive the MART SURFACE — the feedback-only mart (CD #200, Marcus-directed,
    supersedes #195). The mart is where Eura BRINGS you a curated feed and you SHAPE it;
    it is NOT a search surface (asks live in the coaching session). The Mart is ONE
    stateful object — the same contract the app will render. Four signals:

      - feedback="less streetwear, more old-money" -> TYPED FEEDBACK (the only text input):
        a CONSERVATIVE taste nudge (one soft signal, repeated = a hard avoid); a SPECIFIC
        typed dislike ("I don't like that jacket") is an immediate avoid. Feed REGENS + a
        DELTA (kept/new/dropped/moved) is returned.
      - signal="positive" + card=<ref> -> EXPLICIT POSITIVE: strengthen affinity + add the
        card to the SAVED COLLECTION. ACCUMULATES (CD #207 P0-B) — does NOT regen per-tap.
      - signal="negative" + card=<ref> -> EXPLICIT NEGATIVE: taste rejection. ACCUMULATES,
        does NOT regen per-tap.
      - signal="interest" + card=<ref> -> IMPLICIT INTEREST (a tap): weak aggregate
        positive; accumulates, does NOT regen.
      - regen=True (no feedback/signal) -> the DROP: ONE rebuild that folds in every card
        signal accumulated since the last drop, returning the delta. This is the weekly-drop
        / finished-shaping trigger (CD #207 P0-B replaced the per-tap regen with this).

    Cadence (CD #207 P0-B): card signals ACCUMULATE (state lands immediately — saved /
    affinity / rejection — but the feed is not rebuilt on every tap, which wasted good
    picks). Only TYPED FEEDBACK (the deliberate nudge) regens on the spot; gestures shape
    the NEXT drop. Fire `regen=True` to commit the accumulated signals into a fresh feed.

    `card` is a look_id / item title / brand visible in the current feed (a LOOK reacts as
    a UNIT). R3 Pass C (C4): a ref that describes SEVERAL cards equally well — a bare brand
    against two cards of that brand — now resolves to NOTHING and records a visible no-op,
    instead of silently pinning whichever card sat first in the feed. Pass an exact identity
    (`{"title": ..., "source": ...}`) when you know which card was tapped; that path skips
    matching entirely. The session is STATEFUL across calls (keyed by persona/profile + set_id) so
    signals compound — call repeatedly to simulate a user shaping their feed. Build params
    apply only at session CREATION; `reset=True` rebuilds. `regen_now` controls the FEEDBACK
    path cadence (#182): True = immediate harness regen; False = only mark dirty (prod
    next-cycle). Set
    the user by `profile` or `persona_id` (+ closet `tier`). With NO feedback/signal,
    builds/returns the current feed + state. `report=True` writes the MART SURFACE report
    (the activity panel ABOVE the feed, same template family as open_report/view_report)
    and returns its path; `show=True` also opens it in the browser. LOCAL sim state only —
    Marcus owns the durable write-through (coaching ask -> user_needs; feedback -> taste
    ledger), a seam, not built here. This HARNESS tool is the TEST surface and runs
    regardless of EURA_MART_SURFACE_ENABLED (CD #202); that flag gates only the future
    prod-facing mart route. Needs SERPAPI_KEY for live products; offline it mirrors the
    rest of the harness."""
    with contextlib.redirect_stdout(sys.stderr):
        from services.mart.harness.looks import get_look, get_look_set
        from services.mart.harness.mart import SIGNALS
        from services.mart.harness.personas import get_persona, list_personas
        from services.mart.mart_factory import build_mart

        if profile:
            prof, who = profile, {"source": "inline"}
        elif persona_id:
            persona = get_persona(persona_id)
            if persona is None:
                return {
                    "error": f"unknown persona {persona_id!r}",
                    "personas": [p["persona_id"] for p in list_personas()],
                }
            prof, who = persona.profile(tier), {"persona_id": persona.persona_id, "name": persona.name, "tier": tier}
        else:
            return {
                "personas": list_personas(),
                "hint": "pass persona_id (or profile) + feedback=<text> OR signal=positive|negative|interest + card=<ref>",
            }
        if signal and signal not in SIGNALS:
            return {"error": f"signal must be one of {SIGNALS}, got {signal!r}"}

        key = _session_key(persona_id, profile, tier, set_id)
        if reset:
            _MART_SESSIONS.pop(key, None)
            _MART_RUNS.pop(key, None)  # a fresh session starts a fresh run document
            _drop_run_manifest(key)  # ...and the manifest, or 6a would resurrect the run reset ended
        mart = _MART_SESSIONS.get(key)
        if mart is None:
            if look_ids:
                looks = [lk for lid in look_ids if (lk := get_look(lid, set_id=set_id))]
            else:
                looks = get_look_set(set_id)
            # Construct via the shared factory — same door the app REST route uses (§6), so
            # a sim and the app build byte-identical Marts. resolve_links defaults OFF for the
            # sim (the Immersive retailer-link cost isn't needed to review a feed); pass the
            # tool's resolve_links flag through to flip it ON when reviewing link quality (CD Pass A).
            mart = build_mart(
                prof,
                looks=looks,
                config=config,
                looks_count=looks_count,
                standalone_count=standalone_count,
                budget_tier=budget_tier,
                with_taste=with_taste,
                grade_looks=grade_looks,
                resolve_links=resolve_links,  # CD Pass A: flip ON to review retailer-link quality
                # R5 Pass E (E0). THE ARC HAD NO INSTRUMENT AND NOBODY COULD SEE THAT IT DIDN'T.
                #
                # `Mart.__init__` defaults `diagnostics=False` and its own comment says the flag is
                # "opt-in for the validation harness" — this is that harness, and it never opted in.
                # So `build_blended_feed` ran with diagnostics off, `standalone_diag.per_need` was
                # never populated, and every per-need counter starved on the way to the report.
                #
                # MEASURED on the Pass D Marcus arc report: `per_need`, `taste_sourcing` and
                # `register_resolution` appear ZERO times in the whole 4.5 MB document, while the
                # toward line renders on all four drops — because that one travels a different
                # route (needgen_trace -> blend -> result) which is not behind this flag. Two
                # diagnostic channels, one wired unconditionally and one default-off.
                #
                # The cost of the gap was two wrong readings, both since retracted: that the
                # register counter and its renderer were separately gated (they read the same
                # value), and that the fresh-away hypothesis was disproved (it was never measured).
                #
                # HERE AND NOT IN `build_mart`, which is shared with `build_mart_for_user` — the
                # production door. The blend is persisted to `users.mart_state` and `per_need` is
                # the only unbounded part of that row, which is exactly why the default stays off.
                diagnostics=True,
            )
            _MART_SESSIONS[key] = mart

        turn = None
        if feedback:
            turn = await mart.apply_feedback(feedback, regen_now=regen_now)
        elif signal:
            # CD #207 P0-B: gestures ACCUMULATE (no per-tap regen). State lands now; the
            # rebuild waits for the drop (regen=True). Pass regen_now off regardless.
            turn = await mart.apply_signal(signal, card, regen_now=False)
        elif regen:
            turn = await mart.commit_drop()  # the DROP — fold accumulated signals into one regen
        else:
            await mart.ensure_feed()

        view = _turn_view(mart, turn)
        view["who"] = who
        view["session"] = key
        # Board 106: the SECOND site. The fix at `blended_feed` did not reach here, so a women's
        # drop through this path still read "merge PR #270" — the same wrong-cause message, from the
        # other of two call sites. Fixing one of two is how this round's defects keep surviving.
        view["looks_note"] = (
            _looks_note(mart.feed or {}, prof) if (mart.feed or {}).get("looks_available", 0) == 0 else None
        )

        if (show or report) and mart.feed:
            # Render the MART SURFACE = the activity panel ABOVE the feed (CD #194/#200), in
            # the same template family so open_report/view_report read it unchanged.
            feed = dict(mart.feed)
            feed["who"] = who
            feed["looks_note"] = view["looks_note"]
            # `chat_html` is set AFTER the week bookkeeping below — it needs this week's history
            # watermark, which only the run knows (R5 Pass A, Problem 12a).
            feed["saved"] = mart.saved_collection
            _embed_images([it for le in feed.get("looks", []) for it in le.get("items", [])])
            _embed_images(feed.get("items", []))

            # Board #12 B3: accumulate weeks and write ONE run document, instead of a fresh
            # single-week file per drop. write_run_report existed and was tested but was NOT
            # reachable from here — so the primary tool path still produced the indistinguishable
            # feed_report_blend_inline_<ts>.html sprawl that made Richard's Phase 1 run
            # unrecoverable.
            #
            # Rewritten on EVERY drop, not on a "final" one: the tool cannot know which drop is
            # last (a session just stops), so a final-drop trigger would leave an abandoned run
            # with nothing written at all. This way the document is always current.
            # R4 Pass A (6a): the in-process accumulator is the FAST path; the manifest is what
            # makes a run survive the process. Rehydrating is only half the job — see 6a-bis
            # directly below, and `_seam_for_restart` for why the other half is not optional.
            run = _MART_RUNS.get(key)
            if run is None:
                run = _load_run(key)
                if run is not None:
                    # A manifest on disk with no live session means the run outlived the process,
                    # and the LEDGER did not come with it. Record the break so the document can
                    # draw it; a silently-resumed document is worse than the eleven files, because
                    # it looks continuous.
                    if run.get("boot_id") != _BOOT_ID:
                        run.setdefault("seams", []).append(_seam_for_restart(run, mart.state_view()))
                        run["boot_id"] = _BOOT_ID
                        # R5 Pass A: the watermark indexes THIS process's `mart.history`, and the
                        # new Mart's is empty. Carrying the old index forward would slice past the
                        # end and render the resumed week's panel blank — a silent second loss on
                        # top of the ledger the seam banner already reports.
                        run["week_base"] = 0
                else:
                    run = {
                        "run_id": _run_stamp(),
                        # KEYED BY THE SESSION KEY, which is the sha1 of the profile. Deliberately
                        # NOT persona+set_id: that would merge two different users' ledgers into one
                        # document the moment a rejection was edited mid-arc. A profile change is a
                        # different session, so it gets a different run — which is the visible break.
                        "session_key": key,
                        "boot_id": _BOOT_ID,
                        "weeks": [],
                        "seams": [],
                    }
                _MART_RUNS[key] = run
            feed["change_rate"] = ((turn or {}).get("delta") or {}).get("change_rate")
            feed["profile"] = prof  # so the run doc shows the taste it was generated under
            # A WEEK IS A DROP. Gestures accumulate INTO the current week (CD #207 P0-B) rather
            # than starting one, or a session with 4 gestures and 3 drops would render as 7
            # "weeks" — and a 3-drop slice has to read as 3 weeks.
            #
            # Reporting before the first drop still has to put something on disk (a session can
            # be abandoned), so the pre-drop state is held as a PROVISIONAL week that the first
            # drop replaces rather than appends after. Net: entries == drops, once any drop has
            # happened.
            # R4 Pass B (B6 validation, M2). This asked `if regen:` — the TOOL ARGUMENT — when the
            # question is whether the feed actually rebuilt on this call. A typed feedback rebuilds
            # on its own (`apply_feedback(regen_now=True)`, the tool default) and does NOT set
            # `regen`, so the pivot fell into the `elif` below and OVERWROTE the previous week
            # instead of appending one.
            #
            # OBSERVED on Marcus's validation arc: run_weeks was 3 before the typed pivot and 3
            # after it, and the final document carried 9 weeks against 10 committed drops. The
            # single most important drop in the arc — the one the whole pass exists to fix — was
            # absent from the artifact the founder reviews, and the surviving week numbers silently
            # stopped corresponding to arc weeks.
            #
            # `turn["regenerated"]` is set by `Mart._commit_turn` from the rebuild it actually
            # performed, so it cannot disagree with what happened. Gestures pass `regen_now=False`
            # and report False, so they still accumulate into the current week (CD #207 P0-B)
            # rather than each starting one.
            # R5 Pass A (Problem 12a, placement ruled at CD board id 7) — A WEEK'S PANEL IS THE
            # REACTIONS TO THAT WEEK'S FEED, ENDING WITH THE DROP THAT CONSUMED THEM.
            #
            # Order within a week: items, then the gestures made on those items, then the drop that
            # consumed them, labelled with the week it PRODUCED. A negative on a card in week 1's
            # feed is a reaction to week 1 and belongs in week 1's panel; the drop that commits it
            # closes week 1 and opens week 2. That is what the panel heading claims, so it is what
            # the placement now does.
            #
            # This is the third arrangement in this pass and the reason is worth recording, because
            # the first two were not arbitrary. Cut 1 rendered the whole run in every week. Cut 2
            # closed a week at the NEXT drop's history length, which reopened a closed week and
            # relocated the cumulative defect from the last week to the first (CD id 5). Cut 3 froze
            # each week at its own creating drop, which moved gestures one week forward of the feed
            # they reacted to and contradicted the heading (CD id 7). The invariant that survives
            # all three: only `weeks[-1]` is ever written, so an earlier week cannot be recomputed.
            #
            # THE ONE THING THIS CANNOT PLACE is a turn made before the FIRST drop of a run. It
            # reacted to the pre-drop seed feed, and the provisional entry holding that feed is
            # replaced by the first drop rather than kept (entries == drops, R4 Pass B). Those turns
            # therefore ride in week 1 — the entry that absorbed the seed week — rather than being
            # dropped from the document. Reported to the board at id 8; it is a one-line change if
            # the seed week should instead keep its own entry.
            base = run.get("week_base", 0)
            if regen or (turn or {}).get("regenerated"):
                end = len(mart.history)
                if run.get("provisional"):
                    # The seed week is absorbed. Its turns have no other home, so they are kept as
                    # a PROLOGUE on the week that replaced it — carried forward explicitly rather
                    # than left in `chat_html`, which the next gesture recomputes from the new
                    # watermark and would silently overwrite. Measured: without this, the first
                    # drop's delta disappears from the document entirely, which is the same loss
                    # `test_no_drop_turn_falls_between_two_weeks` exists to prevent.
                    run["weeks"][-1] = feed
                    run["provisional"] = False
                    feed["chat_prologue"] = _activity_panel_html(mart.history[base:end], produced_week=1)
                    feed["chat_html"] = feed["chat_prologue"]
                elif run["weeks"]:
                    # CLOSE THE OUTGOING WEEK with its own reactions plus the drop that consumed
                    # them, then open the new one empty. The suffix names the week this drop
                    # PRODUCED and is computed here, at drop time — it was derived from the run's
                    # live week count during a later render, so a drop named whatever week the run
                    # had since reached (CD id 5).
                    run["weeks"][-1]["chat_html"] = run["weeks"][-1].get("chat_prologue", "") + _activity_panel_html(
                        mart.history[base:end], produced_week=len(run["weeks"]) + 1
                    )
                    feed["chat_html"] = ""
                    run["weeks"].append(feed)
                else:
                    # THE VERY FIRST DROP OF A RUN, with no report call before it: there is no
                    # outgoing week to close, and the turns behind this drop belong to the week it
                    # is about to create — the same absorbed-seed case as the provisional branch,
                    # reached by the door that never rendered a pre-drop report.
                    feed["chat_prologue"] = _activity_panel_html(mart.history[base:end], produced_week=1)
                    feed["chat_html"] = feed["chat_prologue"]
                    run["weeks"].append(feed)
                run["week_base"] = end
            elif run["weeks"]:
                # Refresh the CURRENT week's panel in place — but CARRY THE DROP'S change_rate.
                # A gesture turn has no delta, so overwriting blindly set change_rate back to
                # None and erased it from the document. That matters more than it looks: the
                # ratified protocol (board #12) gates signal-persistence fixes on this report
                # PLUS coherence and change_rate, and drop-then-gesture is the ordinary usage
                # pattern — so the acceptance instrument was silently losing one of its two
                # gating metrics in normal use.
                #
                # The current week is OPEN until its drop closes it, so its panel accumulates from
                # the watermark. Earlier weeks are never touched — this branch only ever writes
                # `weeks[-1]`.
                feed["change_rate"] = run["weeks"][-1].get("change_rate")
                feed["chat_prologue"] = run["weeks"][-1].get("chat_prologue", "")
                feed["chat_html"] = feed["chat_prologue"] + _activity_panel_html(mart.history[base:])
                run["weeks"][-1] = feed
            else:
                run["weeks"].append(feed)
                run["provisional"] = True
                run["week_base"] = 0
                feed["chat_html"] = _activity_panel_html(mart.history)
            for i, w in enumerate(run["weeks"], start=1):
                w["week"] = i
            # R4 Pass A (6a-bis): the ledger as of this week, so the NEXT restart's seam banner can
            # show what the run had accumulated before the break as well as what it woke up with.
            run["last_state"] = mart.state_view()
            # Persist on DROPS, not on every report call. A manifest carries the week payloads with
            # their baked base64 — measured at ~0.95 MB for one image-heavy week, so ~10 MB by week
            # 11 — and rewriting that on every gesture refresh makes the cost quadratic in a run
            # that is mostly gestures. A week only changes structurally on a regen.
            #
            # The FIRST report call still writes, even pre-drop, so the run_id is claimed on disk:
            # without that, a build-then-restart-then-drop sequence would start a second run and
            # orphan week one, which is the sprawl 6a exists to remove.
            if regen or not _manifest_path(key).exists():
                _save_run(key, run)
            # R4 Pass A (6b): name the run by WHO. `who` is {"source": "inline"} on the profile path,
            # so every inline-profile run was called `inline` — which is why Richard's arc was
            # indistinguishable from every other one on disk, the same failure that made his Phase 1
            # run unrecoverable. An explicit label is the only thing that can name a non-roster persona.
            label = run_label or who.get("persona_id") or who.get("name") or "inline"
            path = write_run_report(run["weeks"], label, run_id=run["run_id"], seams=run.get("seams"))
            view["report_path"] = path
            view["run_weeks"] = len(run["weeks"])
            if run.get("seams"):
                # Surface it in the TOOL RESULT too, not only in the HTML: the caller deciding
                # whether this arc is reviewable should not have to open the file to find out that
                # it spans a state reset.
                view["run_seams"] = len(run["seams"])
            if show:
                import webbrowser

                webbrowser.open(Path(path).resolve().as_uri())
        return view


# ---------------------------------------------------------------------------
# Mart DELTA SIMULATOR — the mart's build-loop (board #151, CD #210/#211). Drives one
# Mart through a scripted week-by-week sequence -> v0->v1->v2 deltas + convergence
# metrics, written to a JSONL log. COST: live=True records a fixture (search + LLM seams
# wrapped so repeats across weeks are free); live=False REPLAYS that fixture offline for
# ~0 cost (the ratio sweep, deferred, reuses this). The tool returns a TEXT digest — no
# images — so it stays cheap in CD's context.
# ---------------------------------------------------------------------------

# In-process recorded fixture (CD #212 cost model): a live run records distinct
# search/need/feedback calls here; a replay run (live=False) serves them offline for free.
_SIM_FIXTURE: dict[str, dict] = {"search": {}, "need": {}, "feedback": {}}
# Persist the recorded fixture to disk so a live-recorded run survives a server RESTART — the
# free replay + N-run averaging then stay free across sessions, not just within one process.
_SIM_FIXTURE_PATH = _BACKEND.parent / "evals" / "sim_fixtures" / "sim_fixture.json"


def _persist_sim_fixture() -> None:
    from services.mart.harness import frozen

    if _SIM_FIXTURE["search"]:
        frozen.save_fixture(_SIM_FIXTURE, _SIM_FIXTURE_PATH)


def _load_sim_fixture() -> None:
    """Hydrate the in-process fixture from disk when it's empty (fresh process) — so a replay
    after a restart doesn't force a re-record."""
    from services.mart.harness import frozen

    if not _SIM_FIXTURE["search"] and _SIM_FIXTURE_PATH.exists():
        loaded = frozen.load_fixture(_SIM_FIXTURE_PATH)
        for k in ("search", "need", "feedback"):
            _SIM_FIXTURE[k] = loaded.get(k, {}) or {}


# In-process sim SESSIONS (CD #214): a live multi-week run is CHUNKED across calls — one
# week per call stays under the MCP's ~4-minute tool-call ceiling, where the old one-shot
# 4-week call timed out and cascaded into a server wedge. Each call advances the next
# week(s) of the SAME stateful run (the Mart + recorded fixture persist).
_SIM_SESSIONS: dict[str, Any] = {}


def _fmt_new_item(k: list[Any]) -> str:
    """A delta `new_items` key -> a compact 'title|source' (or 'LOOK:name'), so the text
    digest carries enough to eyeball retailer demotion + no-repeat WITHOUT images/JSONL."""
    if k and k[0] == "look":
        return f"LOOK:{str(k[1])[:24]}"
    title = str(k[1])[:26] if len(k) > 1 else "?"
    source = str(k[2]) if len(k) > 2 else "?"
    return f"{title}|{source}"


def _sim_digest(res: dict[str, Any]) -> dict[str, Any]:
    """The cheap CD view: one text line per week (metrics + the new items' title|source so
    retailer demotion + no-repeat are eyeball-able) + a convergence summary. No images."""
    weeks = []
    for w in res["weeks"]:
        m = w["metrics"]
        new = (w.get("delta") or {}).get("new_items") or []
        new_str = "; ".join(_fmt_new_item(k) for k in new[:4]) if new else "-"
        # Taste-alignment (#2): lane=style-lane share of NEW, leak=away-leak, cov=tag coverage,
        # sig=style-resolving directions so far (the narrowing-threshold counter, CD #223).
        weeks.append(
            f"wk{w['week']}: change={m['change_rate']} kept{m['kept']}/new{m['new']}/drop{m['dropped']} "
            f"carry={m['carry_over_pct']} coh={m['feed_coherence']} "
            f"lane={m.get('lane_alignment')} leak={m.get('away_leak')} cov={m.get('tag_coverage')} "
            f"sig={m.get('style_signal_count')} drift={m['taste_drift']} :: new[{new_str}]"
        )
    s = res["summary"]
    return {
        "weeks": weeks,
        "summary": f"converged={s['converged']} mean_change={s['mean_change_rate']} total_drift={s['total_taste_drift']}",
        "change_rate_trend": s["change_rate_trend"],
        "carry_over_trend": s["carry_over_trend"],
        "coherence_trend": s["coherence_trend"],
        # the reframed convergence read (CD #217/#220): healthy = lane_alignment RISES while
        # away_leak FALLS, even if change_rate stays moderate. tag_coverage = the confidence.
        "lane_alignment_trend": s.get("lane_alignment_trend"),
        "away_leak_trend": s.get("away_leak_trend"),
        "tag_coverage_trend": s.get("tag_coverage_trend"),
    }


@mcp.tool()
async def mart_sim(
    persona_id: str = "",
    profile: dict[str, Any] | None = None,
    script: list[list[dict[str, Any]]] | None = None,
    tier: str = "cold",
    set_id: str = "eura_mart_looks",
    looks_count: int = 2,
    standalone_count: int = 7,
    budget_tier: str = "accessible",
    config: str = "brand_gate_filtered_sourced",
    no_repeat: bool = True,
    live: bool = False,
    weeks_per_call: int = 0,
    sim_id: str = "default",
    reset: bool = False,
    script_id: str = "",
    average_last: int = 0,
) -> Any:
    """Run the MART DELTA SIMULATOR — feed evolution over weeks (board #151). Drives ONE
    Mart through a scripted week-by-week interaction sequence (default a taste-pivot script)
    -> per-week deltas + convergence metrics + a JSONL log. The mart's build-loop: does the
    feed CONVERGE on the user's taste as they shape it, or THRASH?

    `script` is a list of WEEKS; each week is a list of interactions, dropped at week-end:
      {"feedback": "less streetwear"}                  typed feedback (accumulates)
      {"signal": "negative"|"positive"|"interest", "card_index": 2}   gesture on a feed slot
      {"signal": "negative", "card": "Filson"}         gesture on a literal brand/title
    Omit `script` for the built-in DEFAULT_SCRIPT.

    CHUNKED EXECUTION (CD #214): the run is STATEFUL across calls. A live 4-week run in one
    call blew the MCP's ~4-minute ceiling and wedged the server, so each call advances
    `weeks_per_call` weeks of the SAME run (default: 1 when live, all-remaining on replay) and
    returns progress with `done`/`week_idx`. CALL REPEATEDLY (same persona_id + sim_id) until
    `done=true`. `reset=true` starts a fresh run. The session is keyed by persona/profile +
    set_id + sim_id.

    COST (CD #212): `live=False` (default) REPLAYS a previously-recorded fixture offline —
    ~0 SerpAPI/LLM (and fast, so a full replay runs in ONE call). `live=True` runs the real
    engine and RECORDS the fixture (search + need + feedback cached so repeats are free).
    Record once live (chunked), then replay/sweep offline for free. The recorded fixture now
    PERSISTS to disk, so replay stays free even after a server restart. Returns a TEXT digest (no
    images) so it stays cheap in CD's context; the human browser timeline is a follow-up.

    `script_id="8week"` runs the longer convergence script (pivot wk1-2, steady wk3-4, pure drops
    wk5-8 — does the tail settle?); omit for the 4-week default; `script=` still overrides both.
    `average_last=N` averages the last N JSONL logs for this persona into mean+spread per week —
    the DURABLE read that smooths single-run SerpAPI variance (use N independent LIVE runs)."""
    with contextlib.redirect_stdout(sys.stderr):
        import datetime
        import hashlib
        import json as _json

        from services.mart.harness import frozen
        from services.mart.harness.engine import default_search_fn
        from services.mart.harness.looks import get_look_set
        from services.mart.harness.mart import _default_completer as _fb_default
        from services.mart.harness.mart_sim import SCRIPTS, average_logs, init_sim, sim_result, step_week, write_sim_log
        from services.mart.harness.need_generator import _default_completer as _need_default
        from services.mart.harness.personas import get_persona, list_personas

        if profile:
            prof, who_name = profile, "inline"
        elif persona_id:
            persona = get_persona(persona_id)
            if persona is None:
                return {
                    "error": f"unknown persona {persona_id!r}",
                    "personas": [p["persona_id"] for p in list_personas()],
                }
            prof, who_name = persona.profile(tier), persona.persona_id
        else:
            return {"personas": list_personas(), "hint": "pass persona_id (or profile); omit script for the default"}

        # N-run averaging (durable convergence read): average the last N JSONL logs for this
        # persona -> mean + spread per week, smoothing the SerpAPI week-level variance a single
        # run wobbles with. Independent LIVE runs only (replay is deterministic — see average_logs).
        if average_last and average_last > 0:
            logs = sorted((_BACKEND.parent / "evals").glob(f"mart_sim_{who_name}_*.jsonl"))[-average_last:]
            if not logs:
                return {"note": f"no sim logs for {who_name!r} to average — run live sims first (they each log)."}
            return {"averaged_over": [p.name for p in logs], **average_logs(logs)}

        who_key = (
            who_name
            if not profile
            else "inline:" + hashlib.sha1(_json.dumps(profile, sort_keys=True).encode()).hexdigest()[:8]
        )
        key = f"{who_key}:{set_id}:{sim_id}"
        if reset:
            _SIM_SESSIONS.pop(key, None)

        sess = _SIM_SESSIONS.get(key)
        if sess is None:  # NEW run — build seams (record live / replay frozen) + the v0 drop
            if live:  # real engine, recording the fixture so repeats (and later replays) are free
                search_fn = frozen.recording_search(default_search_fn(), _SIM_FIXTURE["search"])
                need_completer = frozen.recording_judge(_need_default, _SIM_FIXTURE["need"])
                feedback_completer = frozen.recording_judge(_fb_default, _SIM_FIXTURE["feedback"])
            else:  # offline replay from the recorded fixture (hydrate from disk if this is a fresh process)
                _load_sim_fixture()
                if not _SIM_FIXTURE["search"]:
                    return {
                        "note": "no recorded fixture yet — run mart_sim(..., live=True) (chunked, call until "
                        "done=true) to record, then replay offline (live=False) for ~0 cost.",
                        "personas": [p["persona_id"] for p in list_personas()],
                    }
                search_fn = frozen.frozen_search(_SIM_FIXTURE["search"])
                need_completer = frozen.frozen_judge(_SIM_FIXTURE["need"])
                feedback_completer = frozen.frozen_judge(_SIM_FIXTURE["feedback"])

            state = await init_sim(
                prof,
                looks=get_look_set(set_id),
                looks_count=looks_count,
                standalone_count=standalone_count,
                budget_tier=budget_tier,
                config=config,
                no_repeat=no_repeat,
                search_fn=search_fn,
                need_completer=need_completer,
                feedback_completer=feedback_completer,
            )
            chosen = script if script is not None else SCRIPTS.get(script_id or "default", SCRIPTS["default"])
            sess = {"state": state, "script": chosen, "idx": 0, "live": live}
            _SIM_SESSIONS[key] = sess

        # advance the next chunk of weeks (default: 1 live / all-remaining on replay)
        wpc = weeks_per_call if weeks_per_call > 0 else (1 if sess["live"] else len(sess["script"]))
        ran = 0
        while ran < wpc and sess["idx"] < len(sess["script"]):
            await step_week(sess["state"], sess["idx"] + 1, sess["script"][sess["idx"]])
            sess["idx"] += 1
            ran += 1

        res = sim_result(sess["state"])
        done = sess["idx"] >= len(sess["script"])
        digest = _sim_digest(res)
        digest.update(
            {
                "who": who_name,
                "live": sess["live"],
                "week_idx": sess["idx"],
                "total_weeks": len(sess["script"]),
                "done": done,
            }
        )
        if done:
            ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            digest["log_path"] = write_sim_log(
                res["records"], _BACKEND.parent / "evals" / f"mart_sim_{who_name}_{ts}.jsonl"
            )
            digest["final_state"] = res["final_state"]
            digest["saved_count"] = len(res["saved"])
            if sess["live"]:
                _persist_sim_fixture()  # keep the recorded fixture across restarts (free replay/averaging)
            _SIM_SESSIONS.pop(key, None)  # run complete — next call starts fresh
        else:
            digest["next"] = (
                f"week {sess['idx']}/{len(sess['script'])} done — call mart_sim again "
                f"(same persona_id + sim_id) to run the next week"
            )
        return digest


@mcp.tool()
def list_reports() -> dict[str, Any]:
    """List the feed reports already saved in evals/ (newest first). FREE — reads the
    folder, no SerpAPI / no LLM / no re-fetch. Pair with get_report to view an EXISTING
    report without regenerating it."""
    d = _BACKEND.parent / "evals"
    files = sorted(d.glob("feed_report_*.html"), key=lambda p: p.stat().st_mtime, reverse=True) if d.exists() else []
    return {"reports": [{"name": p.name, "kb": p.stat().st_size // 1024} for p in files]}


def _compact_html_images(html_text: str, *, max_px: int = REPORT_IMG_PX, quality: int = 55) -> str:
    """Downscale every base64 thumbnail in a saved report's HTML, in place — so EXISTING
    full-size reports (written before write-time compaction) still come back small enough
    to emit as a sandboxed artifact (board #80-82). Idempotent: already-compact images
    barely change. Best-effort per image — a decode failure leaves that one untouched."""
    import base64
    import re

    from services.mart.harness.preview import downscale_image

    def _sub(m: re.Match[str]) -> str:
        try:
            raw = base64.b64decode(m.group(1))
        except Exception:
            return m.group(0)
        smaller = downscale_image(raw, max_px=max_px, quality=quality)
        if not smaller:
            return m.group(0)
        return "src='data:image/jpeg;base64," + base64.b64encode(smaller[0]).decode("ascii") + "'"

    return re.sub(r"src='data:image/[a-zA-Z0-9.+-]+;base64,([A-Za-z0-9+/=]+)'", _sub, html_text)


def _strip_report_images(html_text: str) -> str:
    """Drop every baked data-URL image, leaving the card structure intact — R4 Pass A (6c).

    Measured on the real 3-week document on disk, per week: raw 82,356 tok; today's get_report
    (200px q55) 15,466; a 96px q40 downscale 7,428; stripped 3,172. Extrapolated to an 11-week arc
    that is 906k / 170k / 82k / 35k. The current read is what made a full-arc review impossible.
    Marcus ruled the strip over the further downscale: the founder reviews product in the browser
    via open_report at full quality, and the programmatic read wants the structured data, not
    thumbnails a model cannot see anyway. Do NOT build the 96px option.
    """
    import re

    return re.sub(r"src='data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=]+'", "src='' data-img='stripped'", html_text)


@mcp.tool()
def get_report(name: str, images: bool = True) -> dict[str, Any]:
    """Return a SAVED feed report's self-contained HTML (images baked in) so you can render
    it as an inline ARTIFACT and review it together — WITHOUT re-running any search. FREE:
    reads the file, no SerpAPI / no LLM. `name` is a filename from list_reports, or a
    persona slug (newest matching report). Thumbnails are downscaled on the way out
    (~200px JPEG) so even older full-size reports stay small enough to emit as an artifact
    without hitting the regurgitation wall (board #80-82): a single persona is ~20-30KB,
    report_all ~4x. `kb` is the (compacted) payload returned; `kb_file` is the file on
    disk.

    `images=False` is the DIGEST READ (R4 Pass A, 6c) — strips every baked thumbnail and returns
    the structured document only, ~5x cheaper again (a whole 11-week arc lands at ~35k tokens
    instead of ~170k). This is the mode for reading a multi-week run programmatically; use
    open_report when a human wants to look at the clothes."""
    d = _BACKEND.parent / "evals"
    safe = Path(name).name  # strip any path components
    p = d / safe
    if not p.exists():
        matches = sorted(d.glob(f"feed_report_{safe}_*.html"), key=lambda x: x.stat().st_mtime, reverse=True)
        if not matches:
            return {"error": f"no report {name!r}", "available": [x.name for x in d.glob("feed_report_*.html")]}
        p = matches[0]
    raw = p.read_text(encoding="utf-8")
    compact = _compact_html_images(raw) if images else _strip_report_images(raw)
    return {
        "name": p.name,
        "kb": len(compact.encode("utf-8")) // 1024,
        "kb_file": p.stat().st_size // 1024,
        "images": images,
        "html": compact,
    }


@mcp.tool()
def open_report(name: str) -> dict[str, Any]:
    """Open a SAVED feed report in the LOCAL browser — full-quality card grid, instant,
    ZERO token cost (no HTML re-emission, no compression, no artifact). The companion to
    view_report: call BOTH in the same turn so Wahab sees the full report in a browser tab
    while CD sees the same items inline as Image objects — both looking at the same feed at
    once, without the artifact/regurgitation cost (board #85). FREE: opens a local file,
    no SerpAPI / no LLM. `name` = a filename from list_reports or a persona slug (newest
    matching report). Runs on the local machine (the MCP server is local), so it opens on
    Wahab's desktop."""
    import webbrowser

    d = _BACKEND.parent / "evals"
    safe = Path(name).name  # strip any path components
    p = d / safe
    if not p.exists():
        matches = sorted(d.glob(f"feed_report_{safe}_*.html"), key=lambda x: x.stat().st_mtime, reverse=True)
        if not matches:
            return {"error": f"no report {name!r}", "available": [x.name for x in d.glob("feed_report_*.html")]}
        p = matches[0]
    opened = webbrowser.open(p.resolve().as_uri())
    return {"opened": opened, "name": p.name, "path": str(p)}


def _parse_report(html_text: str) -> list[dict[str, Any]]:
    """Pull the structured pieces back out of a saved report (our own template): per
    persona, the profile + judge + each item's image data-URL + caption. Lets view_report
    hand the images back as Image objects (which CD can SEE) without re-running anything."""
    import html as _html
    import re

    def _strip(s: str) -> str:
        return _html.unescape(re.sub(r"<.*?>", " ", s)).replace("\xa0", " ").strip()

    personas: list[dict[str, Any]] = []
    for sec in html_text.split("<div class='persona'>")[1:]:
        head = sec.split("<div class='grid'>")[0]
        name_m = re.search(r"<h2>(.*?)</h2>", head, re.DOTALL)
        judge_m = re.search(r"<div class='judge'>(.*?)</div>", head, re.DOTALL)
        items = []
        for c in sec.split("<div class='card'>")[1:]:
            img = re.search(r"src='(data:image/[^']+)'", c)
            origin = re.search(r"<span class='origin (\w+)'>", c)
            title = re.search(r"<div class='title'><a href='([^']*)'[^>]*>(.*?)</a>", c, re.DOTALL)
            meta = re.search(r"<div class='meta'>(.*?)</div>", c, re.DOTALL)
            # R3 Pass B (I2). Additive: reports written before this ship no data-source and simply
            # read back as "" — old artifacts stay parseable, which is the whole point of putting
            # the span inside meta rather than attributing the card div.
            src = re.search(r"data-source='([^']*)'", c)
            items.append(
                {
                    "img": img.group(1) if img else None,
                    "origin": origin.group(1) if origin else "?",
                    "url": title.group(1) if title else "",
                    "title": _strip(title.group(2)) if title else "",
                    "meta": _strip(meta.group(1)) if meta else "",
                    "source": _html.unescape(src.group(1)) if src else "",
                }
            )
        serp_m = re.search(r"Queries Eura fired — (\d+) SerpAPI", head)
        # Scope each <li> harvest to its own <details> block so the queries list and the
        # 'why these brands' diag list (board #107) don't bleed into each other.
        q_block = re.search(r"<details class='queries'>(.*?)</details>", head, re.DOTALL)
        d_block = re.search(r"<details class='diag'>(.*?)</details>", head, re.DOTALL)
        # R3 Pass B: the rejection panel is its OWN class, not 'diag' — the comment above warns
        # that co-scoped <details> harvests bleed into each other, and the acceptance counters
        # must not end up mixed into the 'why these brands' list.
        rej_block = re.search(r"<details class='rej'>(.*?)</details>", head, re.DOTALL)
        personas.append(
            {
                "name": _strip(name_m.group(1)) if name_m else "?",
                "profile": [_strip(p) for p in re.findall(r"<div class='prof'>(.*?)</div>", head, re.DOTALL)],
                "judge": _strip(judge_m.group(1)) if judge_m else "",
                "serp_calls": int(serp_m.group(1)) if serp_m else None,
                "queries": [_strip(li) for li in re.findall(r"<li>(.*?)</li>", q_block.group(1), re.DOTALL)]
                if q_block
                else [],
                "diag": [_strip(li) for li in re.findall(r"<li>(.*?)</li>", d_block.group(1), re.DOTALL)]
                if d_block
                else [],
                # `<li>` OR `<li class='elim'>` — the unenforceable rows carry a class, and they
                # are precisely the ones a reviewer must not miss.
                "rejections": [_strip(li) for li in re.findall(r"<li[^>]*>(.*?)</li>", rej_block.group(1), re.DOTALL)]
                if rej_block
                else [],
                "items": items,
            }
        )
    return personas


@mcp.tool()
def view_report(name: str) -> list:
    """Return a SAVED feed report as an inline board CD can SEE — the persona PROFILE
    (closet, likes, dislikes) + judge, then each item's caption and IMAGE (as an Image
    object, i.e. real vision input, so CD reasons over the actual pictures). FREE: reads
    the saved HTML, no SerpAPI / no LLM / no re-fetch. This is the 'CD sees the pictures'
    tool (get_report only returns raw HTML the model can't see). `name` = a filename from
    list_reports or a persona slug (newest match). A single-persona report (~8 images) is
    the sweet spot; the combined report_all is ~32 images (heavy but works)."""
    from services.mart.harness.preview import fetch_image_bytes

    d = _BACKEND.parent / "evals"
    safe = Path(name).name
    p = d / safe
    if not p.exists():
        matches = sorted(d.glob(f"feed_report_{safe}_*.html"), key=lambda x: x.stat().st_mtime, reverse=True)
        if not matches:
            return [f"no report {name!r} — call list_reports() to see what's saved."]
        p = matches[0]

    personas = _parse_report(p.read_text(encoding="utf-8"))
    board: list = [f"REPORT {p.name} — grade against the profile; the item images are below for CD to see."]
    for per in personas:
        head = (
            "\n=== "
            + per["name"]
            + " ===\n"
            + "\n".join(per["profile"])
            + ("\n" + per["judge"] if per["judge"] else "")
        )
        if per.get("queries"):
            head += (
                # "search calls", not "SerpAPI calls": under hybrid retrieval most of these are
                # Shopify Catalog. The engine split is on the `catalog` line, not this one.
                f"\nQueries Eura fired ({per.get('serp_calls') or len(per['queries'])} search calls):\n"
                + "\n".join(f"  - {q}" for q in per["queries"])
            )
        if per.get("diag"):
            head += "\nWhy these brands (ceiling · bias · over-ceiling · floors):\n" + "\n".join(
                f"  - {d}" for d in per["diag"]
            )
        # R3 Pass B — the Problem 7 PRIMARY acceptance criterion. Rendered here because the
        # criterion is certified by a reviewer reading a report, and until now none of the four
        # counters that certify it appeared in one.
        if per.get("rejections"):
            head += "\nRejections — did they actually fire?\n" + "\n".join(f"  - {x}" for x in per["rejections"])
        board.append(head)
        for i, it in enumerate(per["items"], 1):
            board.append(f"{i}. [{it['origin']}] {it['title']} | {it['meta']} | {it['url']}")
            fetched = fetch_image_bytes(it["img"] or "")
            if fetched:
                board.append(Image(data=fetched[0], format=fetched[1]))
    return board


# ---------------------------------------------------------------------------
# Shop results — render the eura-profile-injection MCP's shop_for_item stashes
# (written to evals/shop/ with images baked in at capture). Mirrors the feed
# report tools (list_/view_/get_/open_report) so a shop turn's cards render with
# images that survive the transient Google URLs + the artifact sandbox (board #126).
# ---------------------------------------------------------------------------

_SHOP_DIR = _BACKEND.parent / "evals" / "shop"

# The report FORMAT lives in a template, not in code: a run just fills the slots. The template
# and the loader moved to services/mart/harness/templates/ when the coach harness needed the
# same card renderer — edit the template there to restyle the grid without touching Python.
_load_shop_template = shop_report.load_shop_template


def _resolve_shop(name: str | None) -> Path | None:
    """Resolve a shop stash file: an explicit/partial name, else the NEWEST."""
    if not _SHOP_DIR.exists():
        return None
    if name:
        p = _SHOP_DIR / Path(name).name
        if p.exists():
            return p
        matches = sorted(_SHOP_DIR.glob(f"*{Path(name).name}*.json"), key=lambda x: x.stat().st_mtime, reverse=True)
        return matches[0] if matches else None
    files = sorted(_SHOP_DIR.glob("shop_*.json"), key=lambda x: x.stat().st_mtime, reverse=True)
    return files[0] if files else None


_shop_html = shop_report.shop_html


@mcp.tool()
def list_shop_results() -> dict[str, Any]:
    """List saved shop-result stashes (newest first). FREE — reads evals/shop/, no search.
    Each shop_for_item turn on the eura-profile-injection MCP writes one (images baked in
    at capture, so old entries still render). The longitudinal shop log — diff same/similar
    queries over time."""
    import json as _json

    out: list[dict[str, Any]] = []
    if _SHOP_DIR.exists():
        for p in sorted(_SHOP_DIR.glob("shop_*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                s = _json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            out.append(
                {
                    "name": p.name,
                    "query": s.get("query"),
                    "budget_max": s.get("budget_max"),
                    "n": len(s.get("products") or []),
                    "user_id": s.get("user_id"),
                    "ts": s.get("ts"),
                }
            )
    return {"shop_results": out}


@mcp.tool()
def view_shop_results(name: str | None = None) -> list:
    """Return a saved shop stash as an inline board CD can SEE — header + grade, then each
    pick's caption (brand · price · source · product URL) + the item IMAGE (baked-in base64,
    so it renders even after the original Google URL expires). `name` = a filename from
    list_shop_results, or omit for the NEWEST. FREE: reads the stash, no search/LLM/refetch."""
    import json as _json

    from services.mart.harness.preview import fetch_image_bytes

    p = _resolve_shop(name)
    if p is None:
        return [
            f"no shop results{(' for ' + name) if name else ''} — run a shop_for_item turn, or call list_shop_results()."
        ]
    from eura_mcp.build_loop import render_in_budget as _render_in_budget

    s = _json.loads(p.read_text(encoding="utf-8"))
    g = s.get("shop_grade") or {}
    board: list = [
        f"SHOP {p.name} — query {s.get('query')!r} · budget {s.get('budget_max')}\n"
        f"grade: count {g.get('count')} · all_image {g.get('all_have_image')} · all_url {g.get('all_have_url')} · "
        f"budget {_render_in_budget(g)} · brands {', '.join(g.get('brands') or [])}\n"
        f"{s.get('response') or ''}"
    ]
    for i, it in enumerate(s.get("products", []), 1):
        board.append(
            f"{i}. {(it.get('title') or '')[:70]} | {it.get('brand') or '?'} | "
            f"{it.get('price') or '?'} | {it.get('source') or '?'}\n   {it.get('product_url') or '?'}"
        )
        fetched = fetch_image_bytes(it.get("image_b64") or it.get("image_url") or "")
        if fetched:
            board.append(Image(data=fetched[0], format=fetched[1]))
    return board


@mcp.tool()
def get_shop_results(name: str | None = None) -> dict[str, Any]:
    """Return a saved shop stash as self-contained HTML (images baked in, downscaled on the
    way out) to render as an inline ARTIFACT / Visualizer card grid — no re-running search.
    FREE. `name` = a filename from list_shop_results, or omit for the NEWEST."""
    import json as _json

    p = _resolve_shop(name)
    if p is None:
        avail = [x.name for x in _SHOP_DIR.glob("shop_*.json")] if _SHOP_DIR.exists() else []
        return {"error": f"no shop results{(' for ' + name) if name else ''}", "available": avail}
    s = _json.loads(p.read_text(encoding="utf-8"))
    html = _compact_html_images(_shop_html(s))  # shrink baked thumbnails to clear the artifact wall
    return {"name": p.name, "kb": len(html.encode("utf-8")) // 1024, "html": html}


@mcp.tool()
def open_shop_results(name: str | None = None) -> dict[str, Any]:
    """Open a saved shop stash in the LOCAL browser — FULL-SIZE card grid (no downscale),
    zero token cost. The highest-fidelity look. FREE. `name` = a filename from
    list_shop_results, or omit for the NEWEST. Opens on the local machine (the MCP is local)."""
    import json as _json
    import webbrowser

    p = _resolve_shop(name)
    if p is None:
        return {"error": f"no shop results{(' for ' + name) if name else ''}"}
    s = _json.loads(p.read_text(encoding="utf-8"))
    htmlpath = p.with_suffix(".html")
    htmlpath.write_text(_shop_html(s), encoding="utf-8")
    opened = webbrowser.open(htmlpath.resolve().as_uri())
    return {"opened": opened, "name": htmlpath.name, "path": str(htmlpath)}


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


# ---------------------------------------------------------------------------
# Looks — the SET-level layer (board #149). Piece 1: author + dispose looks the
# same propose/dispose way as the brand graph. Eura drafts via look_authoring_prompt,
# review_looks grades the batch, accept_looks lands the NEW ones in eura_mart_looks.json,
# open_look_pr gates them behind a human-merged PR. (resolve_look = piece 4, later.)
# ---------------------------------------------------------------------------


@mcp.tool()
def look_authoring_prompt(taste_lane: str, count: int = 1, set_id: str = "eura_mart_looks") -> dict[str, Any]:
    """Build the prompt that makes EURA draft exact-schema LOOK candidate(s) for a
    taste lane (e.g. 'rugged-casual fall'): a complete role set (slot + canonical
    category + descriptor + palette/silhouette hints), HER OWN POV per piece and for
    the look, with the slot + category vocab inline and existing look_ids to avoid.
    Hand the returned prompt to a model (Eura), get back a JSON array of looks, then
    review_looks -> accept_looks -> open_look_pr. FREE: builds a string, no LLM/search."""
    from services.mart.harness.looks_intake import build_look_generation_prompt

    return {"taste_lane": taste_lane, "prompt": build_look_generation_prompt(taste_lane, count=count, set_id=set_id)}


@mcp.tool()
def review_looks(candidates: list[dict[str, Any]], set_id: str = "eura_mart_looks") -> dict[str, Any]:
    """Validate + dedup a batch of Eura-drafted look candidates against the named set.
    Returns a summary (NEW/DUP/INVALID counts) + per-candidate rows with errors,
    warnings (e.g. a role missing its eura_pov), and any unmapped categories. The
    disposal sheet — nothing is written. FREE: schema check only, no LLM/search."""
    from services.mart.harness.looks_intake import review_batch

    return review_batch(candidates, set_id=set_id)


@mcp.tool()
def accept_looks(candidates: list[dict[str, Any]], set_id: str = "eura_mart_looks") -> dict[str, Any]:
    """Review a batch and APPEND the NEW, valid looks to the set's data/eura_mart_looks.json
    (each round-trips through the Look schema before landing, so a bad record can't
    reach disk). Returns the review summary + what was written. This writes to the
    LOCAL working tree only — call open_look_pr() to gate it behind founder + Marcus
    review before it reaches main."""
    from services.mart.harness.looks_intake import accept_batch

    return accept_batch(candidates, set_id=set_id)


@mcp.tool()
def list_looks(set_id: str | None = None) -> dict[str, Any]:
    """List available look sets, or the looks (id, name, taste lane, roles) in one set."""
    from services.mart.harness.looks import get_look_set, list_look_sets

    if set_id is None:
        return {"look_sets": list_look_sets()}
    try:
        looks = get_look_set(set_id)
    except ValueError as e:
        return {"error": str(e)}
    return {
        "set_id": set_id,
        "count": len(looks),
        "looks": [
            {
                "look_id": lk.look_id,
                "name": lk.name,
                "taste_lane": lk.taste_lane,
                "palette": lk.palette,
                "status": lk.status,
                "roles": [
                    {"slot": r.slot, "category": r.canonical_category, "descriptor": r.descriptor} for r in lk.roles
                ],
            }
            for lk in looks
        ],
    }


@mcp.tool()
def open_look_pr() -> dict[str, Any]:
    """Open (or update) the review PR for the looks set — the same human-merged gate
    the brand graph uses. Commits the current data/eura_mart_looks.json onto a
    `looks-update-*` branch and opens ONE PR; if such a PR is already open, it pushes
    onto the same branch so the one PR just updates. Nothing reaches main until
    founder + Marcus merge it. Working-tree-safe (throwaway worktree). HUMAN-TRIGGERED."""
    from services.mart.harness.looks_pr import open_look_pr as _open

    with contextlib.redirect_stdout(sys.stderr):
        try:
            return _open()
        except (RuntimeError, OSError) as e:
            return {"error": str(e)}


def _look_board(res: dict[str, Any], grade: dict[str, Any] | None = None) -> list:
    """Render a resolved look as a visual board (header + per-role caption + image) so a
    human can eyeball the SET, not just titles. When a grade is passed, the set-coherence
    score, the holistic judge verdict, and the flags lead the header — so the founder sees
    GRADED boards (CD #155). Reuses preview.fetch_image_bytes + Image, like preview_mart."""
    from services.mart.harness.preview import fetch_image_bytes

    s = res["set"]
    who = res["persona"]
    head = (
        f"RESOLVED LOOK — {res['name']} ({res['look_id']}) · {res['taste_lane']}\n"
        f"persona: {who.get('taste_identity') or 'none'} · tier {who.get('tier')} · {who.get('gender')} · "
        f"engine {res['engine_config']}\n"
        f"palette: {res['palette']}\n"
        f"set: {s['required_covered']}/{s['required_total']} required roles filled"
        f"{' (COMPLETE)' if s['complete'] else ' (INCOMPLETE)'} · {s['covered']}/{s['role_total']} total · "
        f"mean role score {_fmt_score(s['mean_role_score'])}\n"
        f"eura: {res['eura_pov']}"
    )
    if grade:
        j = grade.get("judge") or {}
        det = grade.get("deterministic", {})
        head += (
            f"\n\nGRADE — set-coherence {_fmt_score(grade.get('set_coherence'))}"
            + (f" · judge {_fmt_score(j.get('score_10'))}/10" if j.get("applicable") else "")
            + f"\n  coverage {_fmt_score(det.get('role_coverage', {}).get('score'))}"
            f" · palette {_fmt_score(det.get('palette_cohesion', {}).get('score'))}"
            f" · budget_fit {_fmt_score(det.get('budget_fit', {}).get('score'))}"
            + (f"\n  judge: {j.get('reasoning')}" if j.get("applicable") and j.get("reasoning") else "")
        )
        flags = grade.get("flags") or []
        head += "\n  FLAGS: " + ("; ".join(flags) if flags else "none — coherent set")
    board: list = [head]
    for r in res["roles"]:
        p = r["product"]
        cap = (
            f"[{r['slot']}/{r['category']}] {r['descriptor']}"
            + (f" — color:{r['color_target']}{'✓' if r.get('on_color') else '✗'}" if r.get("color_target") else "")
            + (f"  score {_fmt_score(r['score'])}" if r["score"] is not None else "")
            + "\n   "
            + (
                f"{(p['title'] or '')[:64]} | {p['brand'] or '?'} | {p['price'] or '?'} | {p['source'] or '?'}"
                if p
                else "— no product resolved —"
            )
            + (f"\n   why: {r['eura_pov']}" if r.get("eura_pov") else "")
        )
        board.append(cap)
        if p:
            fetched = fetch_image_bytes(p.get("image_url") or "")
            if fetched:
                board.append(Image(data=fetched[0], format=fetched[1]))
    return board


@mcp.tool()
async def resolve_look(
    look_id: str,
    taste_identity: str = "",
    tier: str = "accessible",
    gender: str = "men",
    set_id: str = "eura_mart_looks",
    config: str = "brand_gate_filtered_budget",
    with_taste: bool = True,
    grade: bool = True,
    visual: bool = True,
) -> Any:
    """Resolve a stored LOOK to a real product per role across tiers and GRADE the set
    (board #149 pieces 2+3). Each role becomes a need — its garment category + a per-role
    color from the look's palette + the persona's taste + the tier ceiling — resolved IN
    PARALLEL through the shipping engine (`config`, default brand_gate_filtered_budget =
    the ship engine + source-side budget cap), assembled as a SET, then scored for
    set-coherence (deterministic coverage/palette/budget sub-axes + flags, plus a holistic
    LLM judge vs the look's intent). A/B with config='raw_serpapi', 'brand_gate_filtered'
    (no cap), or 'brand_gate_filtered_budget' (cap on).

    Set the persona by `taste_identity` (+ `tier` value/accessible/elevated, + `gender`).
    `grade`=True attaches the set-coherence grade (the judge needs an LLM key; the
    deterministic axes + flags run regardless). `visual`=True returns a GRADED picture board
    (grade + flags in the header, per-role caption + image); visual=False returns the
    structured {resolved, grade}. Needs SERPAPI_KEY for real products (mock data without it)."""
    from services.mart.harness.looks_grader import grade_look_set
    from services.mart.harness.looks_resolver import resolve_look_by_id

    with contextlib.redirect_stdout(sys.stderr):
        try:
            res = await resolve_look_by_id(
                look_id,
                taste_identity=taste_identity or "",
                tier=tier,
                gender=gender,
                set_id=set_id,
                config=config,
                with_taste=with_taste,
            )
        except ValueError as e:
            return {"error": str(e)}
        grade_result = await grade_look_set(res, with_judge=with_taste) if grade else None
        if visual:
            return _look_board(res, grade_result)
        return {"resolved": res, "grade": grade_result} if grade_result else res


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
