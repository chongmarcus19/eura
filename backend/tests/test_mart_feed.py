"""Unit tests for feed assembly — deterministic (fake search, taste off).

Exercises the new step-2 logic only: build_feed's dedup / per-category cap / size
cut / coverage flags, and the stubbed personas. The engine + grader axes are covered
in test_mart_harness.py.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import utils.config as config
from services.mart.harness.feed import build_feed
from services.mart.harness.personas import get_persona, list_personas
from services.mart.harness.specs import ProductSpec


@pytest.fixture(autouse=True)
def _no_local_index(monkeypatch):
    """Keep this module's candidate pool HERMETIC — `_keyed_search` is the only source.

    Every test here builds an exact `by_query` fixture and asserts exact feed sizes, so a second
    candidate source makes the assertions depend on whatever is in `local_products` today. The
    flag is ON in backend/.env, and until R3 Pass D the lane gate happened to discard every local
    row for these taste-less specs — so the pollution was real but invisible, and it surfaced the
    moment P-D1 made the gate fall through instead of zeroing. Tests that WANT the local index
    live in test_shopify_local_index.py.
    """
    monkeypatch.setattr(config, "SHOPIFY_LOCAL_INDEX_ENABLED", False)


def _raw(pid, title, source="brand.com", price="$80.00"):
    return {
        "product_id": pid,
        "title": title,
        "brand": title.split()[0],
        "price": price,
        "currency": "USD",
        "image_url": "https://img/x.jpg",
        "product_url": f"https://{source}/{pid}",
        "source": source,
    }


def _keyed_search(by_query):
    """A fake search that returns different items per query (so each Need differs)."""

    def _fn(query, brands, max_results, start, max_price=None):
        return by_query.get(query, [])[:max_results]

    return _fn


def _need(cat, query, budget=100):
    # No gender here: the gender prepend is tested in test_mart_harness; leaving it off
    # keeps the fake-search query keys exact so these tests isolate assembly logic.
    return ProductSpec(
        spec_id=f"n_{cat}_{query[:6]}",
        query=query,
        intent="open",
        category=cat,
        constraints={"budget_max": budget, "currency": "USD"},
        user_context={"taste_identity": "x"},
    )


def test_feed_dedups_across_needs_and_reports_coverage():
    dup = _raw("d1", "White Leather Sneaker")  # returned by two different Needs
    by_query = {
        "white sneakers": [dup, _raw("s2", "Court Sneaker")],
        "casual sneakers": [dup, _raw("s3", "Canvas Sneaker")],
        "a sweater": [_raw("k1", "Merino Crewneck")],
        "a belt": [_raw("b1", "Leather Belt")],
    }
    needs = [
        _need("sneakers", "white sneakers"),
        _need("sneakers", "casual sneakers"),
        _need("knitwear", "a sweater"),
        _need("accessories", "a belt"),
    ]
    res = asyncio.run(
        build_feed(needs, "raw_serpapi", search_fn=_keyed_search(by_query), with_taste=False, per_need=1, max_size=10)
    )
    titles = [f["title"] for f in res["feed"]]
    assert titles.count("White Leather Sneaker") == 1  # deduped across the two sneaker Needs
    assert res["needs_total"] == 4 and res["needs_covered"] == 4
    assert set(res["categories"]) == {"sneakers", "knitwear", "accessories"}
    assert res["size"] == 3  # dup(sneakers) + merino + belt


def test_feed_resolves_retailer_as_brand():
    """Re-audit board #330: the feed must show the real brand, not the retailer. A Zappos.com
    listing for a Red Wing boot resolves to 'Red Wing' (brand graph) in the assembled feed, while
    the retailer stays in `source`. Post-select decoration — selection is unaffected."""
    by_query = {"boots": [_raw("p1", "Red Wing Heritage Iron Ranger Boots", source="Zappos.com")]}
    needs = [_need("footwear", "boots")]
    res = asyncio.run(
        build_feed(needs, "raw_serpapi", search_fn=_keyed_search(by_query), with_taste=False, max_size=10)
    )
    assert res["size"] == 1
    item = res["feed"][0]
    assert item["brand"] == "Red Wing", "retailer-as-brand must resolve to the real brand on the feed"
    assert item["source"] == "Zappos.com", "the retailer is preserved in source"


def test_feed_caps_per_category_and_flags_thin():
    by_query = {
        "sneakers a": [_raw("a1", "A Sneaker"), _raw("a2", "B Sneaker")],
        "sneakers b": [_raw("c1", "C Sneaker"), _raw("c2", "D Sneaker")],
    }
    needs = [_need("sneakers", "sneakers a"), _need("sneakers", "sneakers b")]
    res = asyncio.run(
        build_feed(
            needs,
            "raw_serpapi",
            search_fn=_keyed_search(by_query),
            with_taste=False,
            per_need=2,
            max_per_category=2,
            max_size=10,
        )
    )
    # 2 Needs x 2 picks = 4 sneaker candidates, capped at 2 per category
    assert res["size"] == 2 and res["categories"] == ["sneakers"]
    assert res["coverage_thin"] is True  # below FEED_MIN (5) -> coverage-gap signal


def test_feed_drops_aggregate_junk_resale():
    # CD Pass A: a niche need whose pick is a P2P-resale listing (Depop) must NOT ride into the
    # feed. The per-need floor can backfill it (thin pool), but build_feed's AGGREGATE hard-drop
    # removes it when clean candidates exist elsewhere — a clean need fills the freed slot.
    by_query = {
        "supreme camp cap": [_raw("cap1", "Supreme Camp Cap", source="depop.com", price="$84.99")],
        "a sweater": [_raw("k1", "Merino Crewneck")],
        "a belt": [_raw("b1", "Leather Belt")],
        "chinos": [_raw("c1", "Slim Chino")],
        "oxford shirt": [_raw("o1", "Oxford Shirt")],
    }
    needs = [
        _need("accessories_hat", "supreme camp cap"),
        _need("knitwear", "a sweater"),
        _need("accessories_belt", "a belt"),
        _need("pants", "chinos"),
        _need("shirts", "oxford shirt"),
    ]
    res = asyncio.run(
        build_feed(needs, "raw_serpapi", search_fn=_keyed_search(by_query), with_taste=False, max_size=10)
    )
    sources = [f.get("source") for f in res["feed"]]
    titles = [f["title"] for f in res["feed"]]
    assert "depop.com" not in sources  # the P2P-resale cap was hard-dropped
    assert "Supreme Camp Cap" not in titles
    assert res["size"] == 4  # the 4 clean needs remain; the resale slot is dropped, not backfilled


def test_feed_keeps_resale_only_when_nothing_clean():
    # Floor: if EVERY candidate across all needs is P2P resale (no clean source anywhere), the feed
    # is never emptied — resale rides along only because it's literally all there is.
    by_query = {
        "a belt": [_raw("b1", "Leather Belt", source="poshmark.com")],
        "a sweater": [_raw("k1", "Merino Crewneck", source="depop.com")],
    }
    needs = [_need("accessories", "a belt"), _need("knitwear", "a sweater")]
    res = asyncio.run(build_feed(needs, "raw_serpapi", search_fn=_keyed_search(by_query), with_taste=False))
    assert res["size"] == 2  # never emptied by the aggregate drop


def test_feed_empty_need_is_uncovered_not_a_crash():
    by_query = {"has results": [_raw("x1", "A Jacket")]}  # the other Need returns nothing
    needs = [_need("outerwear", "has results"), _need("denim", "no results")]
    res = asyncio.run(
        build_feed(needs, "raw_serpapi", search_fn=_keyed_search(by_query), with_taste=False, max_size=10)
    )
    assert res["needs_total"] == 2 and res["needs_covered"] == 1
    assert res["size"] == 1 and res["categories"] == ["outerwear"]


def test_feed_captures_fired_queries_and_serp_count():
    """The feed records the actual searches Eura fired + the SerpAPI call-count (cost
    tracking + query-construction tuning) — one search per Need here."""
    by_query = {"waxed jacket": [_raw("a", "A Jacket")], "a belt": [_raw("b", "A Belt")]}
    needs = [_need("outerwear", "waxed jacket"), _need("accessories", "a belt")]
    res = asyncio.run(build_feed(needs, "raw_serpapi", search_fn=_keyed_search(by_query), with_taste=False))
    assert res["serp_calls"] == 2  # one SEARCH call per Need — any engine, not SerpAPI specifically
    assert [q["query"] for q in res["queries"]] == ["waxed jacket", "a belt"]  # no gender on _need -> no prepend
    assert all(r["serp_calls"] == 1 for r in res["per_need"])


def test_embed_images_adds_data_urls(monkeypatch):
    """Hotlink-protected thumbnails are base64'd into data URLs (board #69). Uses a
    data-URI image so fetch_image_bytes decodes it offline (no network)."""
    import base64

    from mart_mcp.server import _embed_images

    payload = base64.b64encode(b"\x89PNG\r\n fake bytes").decode("ascii")
    items = [{"image_url": f"data:image/png;base64,{payload}"}, {"image_url": ""}]
    _embed_images(items)
    assert items[0]["image_b64"].startswith("data:image/png;base64,")
    assert "image_b64" not in items[1]  # no fetchable image -> no field added


def test_feed_report_html_is_self_contained():
    """The HTML report inlines images as data URLs + carries profile/judge/items so it
    renders offline (board #71 — gstatic is unreachable from the artifact iframe)."""
    from mart_mcp.server import _feed_report_html

    result = {
        "who": {"name": "Marcus", "tier": "cold"},
        "profile": {"taste_identity": "rugged", "owns": ["boots"], "preferences": ["earthy"], "rejections": ["flashy"]},
        "judge": {"score_10": 8, "reasoning": "good", "issues": ["belt missing"]},
        "size": 1,
        "origins": {"gap": 1},
        "needs_covered": 1,
        "needs_total": 1,
        "feed": [
            {
                "origin": "gap",
                "title": "Waxed Jacket",
                "brand": "Filson",
                "price": "$200",
                "source": "filson.com",
                "url": "https://x/p",
                "score": 0.9,
                "image_b64": "data:image/png;base64,AAAA",
                "rationale": "why",
            }
        ],
    }
    html = _feed_report_html([result])
    assert "<!doctype html>" in html.lower()
    assert "Marcus" in html and "rugged" in html and "flashy" in html  # profile rendered
    assert "data:image/png;base64,AAAA" in html  # image inlined, not a gstatic URL
    assert "Waxed Jacket" in html and "https://x/p" in html  # item + product link
    assert "8/10" in html and "belt missing" in html  # judge score + issues


def _real_png_bytes(px: int = 600) -> bytes:
    """A genuinely-decodable PNG so the downscale path actually runs (not fake bytes)."""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (px, px), (120, 80, 40)).save(buf, format="PNG")
    return buf.getvalue()


def test_downscale_image_shrinks_to_jpeg_and_handles_garbage():
    """Report thumbnails get downscaled to a small JPEG so the base64 is artifact-emittable
    (board #80-82); undecodable bytes return None so the caller falls back to the original."""
    import io

    from PIL import Image

    from services.mart.harness.preview import downscale_image

    out = downscale_image(_real_png_bytes(600), max_px=200)
    assert out is not None and out[1] == "jpeg"
    assert len(out[0]) < len(_real_png_bytes(600))  # smaller payload
    assert max(Image.open(io.BytesIO(out[0])).size) == 200  # really 200px on its longest side
    assert downscale_image(b"not an image at all", max_px=200) is None


def test_embed_images_max_px_yields_smaller_b64_than_full(monkeypatch):
    """_embed_images(max_px=...) (the report path) produces a strictly smaller data URL than
    the full-res structured path, while still embedding a usable image."""
    import base64

    from mart_mcp.server import _embed_images

    url = "data:image/png;base64," + base64.b64encode(_real_png_bytes(600)).decode("ascii")
    full = [{"image_url": url}]
    compact = [{"image_url": url}]
    _embed_images(full)
    _embed_images(compact, max_px=200)
    assert full[0]["image_b64"].startswith("data:image/")
    assert compact[0]["image_b64"].startswith("data:image/jpeg;base64,")
    assert len(compact[0]["image_b64"]) < len(full[0]["image_b64"])


def test_compact_html_images_shrinks_report_and_is_defensive():
    """get_report's read-time compaction shrinks an existing report's baked-in images and
    leaves anything it can't decode untouched (so a stray token never corrupts the HTML)."""
    import base64

    from mart_mcp.server import _compact_html_images

    big = base64.b64encode(_real_png_bytes(600)).decode("ascii")
    html = f"<div class='card'><img src='data:image/png;base64,{big}'></div>"
    compact = _compact_html_images(html)
    assert "data:image/jpeg;base64," in compact
    assert len(compact) < len(html)  # the image got smaller
    garbage = "src='data:image/jpeg;base64,@@@notb64@@@'"
    assert _compact_html_images(garbage) == garbage  # undecodable left as-is


def test_open_report_invokes_browser_and_errors_on_missing(monkeypatch):
    """open_report resolves a saved report (slug or filename) and hands its file:// URI to
    the local browser — full quality, zero tokens (board #85); a missing name returns an
    error without touching the browser."""
    import webbrowser

    from mart_mcp.server import _BACKEND, open_report

    calls: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda uri: calls.append(uri) or True)

    assert "error" in open_report("definitely_no_such_report_xyz")  # missing -> error
    assert not calls  # browser untouched on the error path

    evals = _BACKEND.parent / "evals"
    evals.mkdir(parents=True, exist_ok=True)
    f = evals / "feed_report_zzpytest_20990101-000000.html"
    f.write_text("<html>ok</html>", encoding="utf-8")
    try:
        res = open_report("zzpytest")  # resolve by persona slug
        assert res.get("opened") is True and res["name"] == f.name
        assert calls and calls[-1].startswith("file://") and calls[-1].endswith(".html")
    finally:
        f.unlink(missing_ok=True)


def test_feed_show_mode_opens_browser_and_returns_board(monkeypatch):
    """feed(show=True) is the paired-review mode (board #85): it opens the report in the
    browser AND returns the inline Image board in one call. Heavy deps are stubbed so this
    stays offline — we assert the wiring (browser opened + board returned), not the search."""
    import webbrowser

    import mart_mcp.server as srv

    canned = {
        "who": {"source": "inline"},
        "profile": {"taste_identity": "rugged"},
        "judge": {"score_10": 8, "reasoning": "ok"},
        "size": 1,
        "thin": False,
        "origins": {"gap": 1},
        "needs_covered": 1,
        "needs_total": 1,
        "mean_item_score": 0.9,
        "feed": [
            {"origin": "gap", "title": "Jacket", "brand": "Filson", "price": "$200", "source": "f.com", "image_url": ""}
        ],
    }

    async def _fake_run_feed(*a, **k):
        return canned

    opened: list[str] = []
    monkeypatch.setattr(srv, "_run_feed", _fake_run_feed)
    monkeypatch.setattr(srv, "_embed_images", lambda *a, **k: None)
    monkeypatch.setattr(srv, "_write_report", lambda results, name: "evals/feed_report_test_x.html")
    monkeypatch.setattr(webbrowser, "open", lambda uri: opened.append(uri) or True)

    board = asyncio.run(srv.feed(profile={"taste_identity": "rugged"}, show=True, log=False))
    assert isinstance(board, list)
    assert "browser" in board[0].lower()  # the "opened in your browser" note leads the board
    assert opened and opened[-1].startswith("file://")  # the report was opened locally


def test_personas_are_the_buildloop_roster_with_cold_warm_tiers():
    ids = {p["persona_id"] for p in list_personas()}
    # the canonical build-loop roster is 4 mens personas; CD Pass C (C2) added `ava` (womens)
    # so the gender-filtered look path (all authored looks are mens -> zero looks for her) is
    # validatable end-to-end.
    # R3 Pass D (P-D1) added `jules` — the forward pin for tag resolution, and the only roster
    # taste string NOT authored by us (it is live extraction output, founder-authored per CD
    # board id 12). He exists because every other persona's taste was written in the brand
    # graph's own vocabulary, so the lane gate opened for them by construction and the harness
    # could not detect the failure class P-D1 fixes.
    assert ids == {"marcus", "dev", "theo", "cole", "ava", "jules"}
    assert get_persona("ava").gender == "women"  # the only womens persona
    assert {get_persona(p).gender for p in ("marcus", "dev", "theo", "cole", "jules")} == {"men"}
    # Only jules carries pre-resolved tags; the rest must stay on tier 2 so prior runs are unmoved.
    assert [p for p in ids if get_persona(p).resolved_taste_tags] == ["jules"]
    theo = get_persona("theo")
    cold = theo.profile("cold")
    warm = theo.profile("warm")
    # the real coaching-model struct (no hand-authored needs, no budget field)
    assert set(cold) == {"gender", "taste_identity", "preferences", "rejections", "owns"}
    assert cold["gender"] == "men"
    assert "logos" in cold["rejections"]  # rejections carried from the roster
    assert len(cold["owns"]) <= 3 < len(warm["owns"])  # cold is the stripped week-1 closet
    assert set(cold["owns"]).issubset(set(warm["owns"]))  # cold is a subset of warm


def test_build_feed_records_per_need_diagnostics():
    """build_feed surfaces the gate's budget trace per Need (board #107): the resolved
    ceiling + source, the brand OR-bias, the brands knocked out by the ceiling (ranked
    by taste fit), and the floors. A vouched tee on the revised $70 cold-start band
    (CD #118): the $50 rugged brands (flint_and_tinder/buck_mason) now CLEAR the
    ceiling; only genuinely premium tees ($70+) get eliminated."""
    tee = ProductSpec(
        spec_id="n_tees",
        query="mens long-sleeve tee",
        intent="vouched",  # vouched -> the gate steers + computes the budget trace
        category="tees",
        user_context={"taste_identity": "rugged-casual menswear, muted earthy tones", "gender": "men"},
    )
    search = _keyed_search({"mens long-sleeve tee": [_raw("t1", "Nautica Tee", price="$17.00")]})
    res = asyncio.run(build_feed([tee], "brand_gate_filtered", search_fn=search, with_taste=False))
    pn = res["per_need"][0]

    assert pn["ceiling"] == 70.0  # the revised cold-start tees band (CD #118)
    assert pn["ceiling_source"] == "cold_start_band"
    assert pn["selected_brands"]  # the OR-bias the gate applied
    elim = pn["eliminated_by_ceiling"]
    assert elim and all(e["price_min"] > 70 for e in elim)  # only over-ceiling brands
    # the band fix: $50 rugged tee brands are no longer cut by a few dollars
    assert "flint_and_tinder" not in {e["brand"] for e in elim}
    fits = [e.get("fit", 0.0) for e in elim]
    assert fits == sorted(fits, reverse=True)  # ranked by taste fit (most-wanted first)
    assert isinstance(pn["floors"], dict)


def test_report_diag_round_trips_through_view_report_parse():
    """The 'why these brands' block renders in the HTML and parses back out, scoped so it
    doesn't contaminate the queries list (and vice versa)."""
    from mart_mcp.server import _feed_report_html, _parse_report

    result = {
        "who": {"name": "Marcus", "tier": "cold"},
        "profile": {"taste_identity": "rugged", "owns": [], "preferences": [], "rejections": []},
        "judge": {"score_10": 7, "reasoning": "ok"},
        "size": 1,
        "queries": [{"category": "tees", "query": "mens tee", "brands": ["dickies", "nautica"]}],
        "per_need": [
            {
                "category": "tees",
                "ceiling": 70.0,
                "ceiling_source": "cold_start_band",
                "selected_brands": [{"brand": "dickies"}, {"brand": "nautica"}],
                "eliminated_by_ceiling": [{"brand": "ami_paris", "price_min": 150, "fit": 1.2}],
                "floors": {"legitimacy_filter": 2},
            }
        ],
        "feed": [{"origin": "gap", "title": "Tee", "brand": "Nautica", "price": "$17", "url": "#", "image_b64": ""}],
    }
    html = _feed_report_html([result])
    assert "Why these brands" in html
    parsed = _parse_report(html)[0]
    assert len(parsed["queries"]) == 1  # queries list is NOT polluted by the diag <li>
    assert len(parsed["diag"]) == 1
    assert "ceiling $70 (cold_start_band)" in parsed["diag"][0]
    assert "ami_paris $150" in parsed["diag"][0]  # the on-taste casualty is shown
    assert "legitimacy -2" in parsed["diag"][0]


def test_aspiration_inverse_reverses_value_to_premium_edges():
    """The stored edges point value->premium (uniqlo->cos); the inverse index gives, for
    a premium brand, its cheaper precursors (cos <- uniqlo) — the down-traversal the
    substitution uses (board #114)."""
    from services.fashion.brand_graph import get_brand_graph
    from services.mart.harness.brand_gate import _aspiration_inverse

    inv = _aspiration_inverse(get_brand_graph())
    assert "uniqlo" in inv.get("cos", set())  # uniqlo lists cos as an aspiration -> cos's value cousin is uniqlo
    assert "cos" not in inv.get("uniqlo", set())  # direction is reversed, not symmetric


def _sub_test_graph():
    """A tiny, fixed knitwear graph so the substitution MECHANICS are tested
    deterministically — independent of how the real brand graph's edges evolve (the
    earlier version read the live graph and broke as edges were added, board #118):
      - lux_knit  ($400, classic+prep)  the on-taste premium casualty over a tight ceiling
      - other_knit ($45,  classic)      an in-budget rival that out-ranks value_knit on its own
      - value_knit ($30,  casual)       lux_knit's value cousin (lists it as an aspiration)
    Promotion lifts value_knit to lux_knit's (higher) taste fit, vaulting it past other_knit."""
    import types

    return types.SimpleNamespace(
        brands={
            "lux_knit": {
                "brand": "lux_knit",
                "best_categories": ["knitwear"],
                "skip_categories": [],
                "taste_directions": ["classic", "prep"],
                "price_min": 400,
                "aspiration_alternatives": [],
            },
            "other_knit": {
                "brand": "other_knit",
                "best_categories": ["knitwear"],
                "skip_categories": [],
                "taste_directions": ["classic"],
                "price_min": 45,
                "aspiration_alternatives": [],
            },
            "value_knit": {
                "brand": "value_knit",
                "best_categories": ["knitwear"],
                "skip_categories": [],
                "taste_directions": ["casual-default"],
                "price_min": 30,
                "aspiration_alternatives": ["lux_knit"],
            },
        }
    )


def test_budget_substitution_promotes_affordable_cousin_only_when_over_budget():
    """Over a tight ceiling, an on-taste aspirational brand's affordable cousin is PROMOTED
    into selection (it inherits the casualty's taste fit). With an ample budget nothing is
    eliminated, so substitution is a strict no-op (board #114)."""
    from services.mart.harness.brand_gate import select_brands

    g = _sub_test_graph()

    def knit(budget):
        return ProductSpec(
            spec_id="k",
            query="mens crewneck sweater",
            category="knitwear",
            intent="vouched",
            constraints={"budget_max": budget, "currency": "USD"},
            user_context={"taste_identity": "old-money prep classic", "gender": "men"},
        )

    # ample budget: nothing over ceiling -> substitution changes nothing
    amp0, _ = select_brands(knit(500), g, substitute=False)
    amp1, ampd = select_brands(knit(500), g, substitute=True)
    assert amp0 == amp1
    assert ampd["substitutions"] == []

    # tight budget: lux_knit (on-taste, over $50) is cut -> its value cousin value_knit is
    # promoted to lux_knit's fit, overtaking other_knit -> the selection ORDER changes.
    tight0, _ = select_brands(knit(50), g, substitute=False)
    tight1, td = select_brands(knit(50), g, substitute=True)
    assert td["substitutions"] == [{"over_ceiling": "lux_knit", "substitute": "value_knit"}]
    assert tight0 == ["other_knit", "value_knit"]  # without promotion, fit ranks other_knit first
    assert tight1 == ["value_knit", "other_knit"]  # promotion vaults the cousin to the top
    elim = {e["brand"] for e in td["eliminated_by_ceiling"]}
    assert "lux_knit" in elim  # only over-ceiling brands are substituted from
    for s in td["substitutions"]:
        assert s["over_ceiling"] in elim


def test_diag_line_renders_substitutions():
    from mart_mcp.server import _diag_need_line

    line = _diag_need_line(
        {
            "category": "knitwear",
            "ceiling": 40.0,
            "ceiling_source": "explicit",
            "selected_brands": [{"brand": "everlane"}],
            "substitutions": [{"over_ceiling": "todd_snyder", "substitute": "jcrew"}],
        }
    )
    assert "substituted: todd_snyder→jcrew" in line


def test_substitution_only_fires_for_on_taste_casualties():
    """Contract: only an ON-TASTE over-budget brand (fit > 0) routes to a value cousin —
    a cheap-but-off-taste casualty must NOT trigger a promotion (board #114)."""
    from services.fashion.brand_graph import get_brand_graph
    from services.mart.harness.brand_gate import select_brands

    spec = ProductSpec(
        spec_id="k",
        query="mens crewneck sweater",
        category="knitwear",
        intent="vouched",
        constraints={"budget_max": 40, "currency": "USD"},
        user_context={"taste_identity": "old-money prep classic", "gender": "men"},
    )
    _, d = select_brands(spec, get_brand_graph(), substitute=True)
    elim_fit = {e["brand"]: (e.get("fit") or 0.0) for e in d["eliminated_by_ceiling"]}
    assert d["substitutions"]  # sanity: something fired
    for s in d["substitutions"]:
        assert elim_fit.get(s["over_ceiling"], 0.0) > 0  # every substitution came from an on-taste casualty


def test_resolve_ceiling_with_source_reports_each_rung():
    """resolve_budget_ceiling_with_source labels which rung set the ceiling — the new
    diagnostics field (board #107/#114). Covers explicit / learned / band / none."""
    from services.mart.harness.brand_gate import resolve_budget_ceiling_with_source

    def s(cat, **constraints):
        return ProductSpec(spec_id="s", query="x", category=cat, intent="vouched", constraints=constraints)

    assert resolve_budget_ceiling_with_source(s("tees", budget_max=75)) == (75.0, "explicit")
    assert resolve_budget_ceiling_with_source(s("tees")) == (70.0, "cold_start_band")
    assert resolve_budget_ceiling_with_source(s("tees"), 120.0) == (120.0, "learned_spend")
    assert resolve_budget_ceiling_with_source(s("not_a_real_category")) == (None, "none")
    # new casual categories (CD #118)
    assert resolve_budget_ceiling_with_source(s("shorts")) == (80.0, "cold_start_band")
    assert resolve_budget_ceiling_with_source(s("sweatpants")) == (100.0, "cold_start_band")


def test_build_feed_threads_budget_substitution_flag_end_to_end():
    """The flag wiring: config -> engine -> gate -> feed.per_need. The SHIP config
    brand_gate_filtered (substitution folded in, board #121) produces substitutions on a
    tight-budget aspirational Need; the brand_gate_filtered_nosub baseline does not
    (proves the config flag actually controls the new path, end to end)."""
    need = ProductSpec(
        spec_id="k",
        query="mens crewneck sweater",
        category="knitwear",
        intent="vouched",
        constraints={"budget_max": 40, "currency": "USD"},
        user_context={"taste_identity": "old-money prep classic", "gender": "men"},
    )
    items = [_raw("x1", "Everlane Cashmere Sweater", price="$30.00")]

    def fn(query, brands, max_results, start, max_price=None):
        return items  # query-agnostic: substitutions come from the gate, not the search results

    base = asyncio.run(build_feed([need], "brand_gate_filtered_nosub", search_fn=fn, with_taste=False))
    sub = asyncio.run(build_feed([need], "brand_gate_filtered", search_fn=fn, with_taste=False))
    assert base["per_need"][0]["substitutions"] == []  # baseline (flag off) -> no substitution
    assert sub["per_need"][0]["substitutions"]  # ship (flag on) -> substitutions recorded in per_need


# --- CD Pass C (P6): reserves + short-feed attribution -----------------------------


def test_reserves_are_empty_by_default():
    by_query = {"a belt": [_raw("b1", "Leather Belt"), _raw("b2", "Suede Belt")]}
    res = asyncio.run(
        build_feed([_need("accessories", "a belt")], "raw_serpapi", search_fn=_keyed_search(by_query), with_taste=False)
    )
    assert res["reserves"] == []  # every existing caller is byte-identical


def test_reserve_per_need_carries_the_runner_up_products():
    by_query = {
        "a belt": [_raw("b1", "Leather Belt"), _raw("b2", "Suede Belt"), _raw("b3", "Woven Belt")],
    }
    res = asyncio.run(
        build_feed(
            [_need("accessories", "a belt")],
            "raw_serpapi",
            search_fn=_keyed_search(by_query),
            with_taste=False,
            reserve_per_need=2,
        )
    )
    assert [f["title"] for f in res["feed"]] == ["Leather Belt"]  # the pick is unchanged
    assert [r["title"] for r in res["reserves"]] == ["Suede Belt", "Woven Belt"]
    assert [r["rank"] for r in res["reserves"]] == [1, 2]
    r0 = res["reserves"][0]
    assert r0["need"] == res["feed"][0]["need"] and r0["category"] == "accessories"
    assert r0["score"] == res["feed"][0]["score"]  # reserves inherit their need's score


def test_reserves_drop_junk_resale():
    junk = _raw("e1", "Vintage Belt", source="ebay.com")
    by_query = {"a belt": [_raw("b1", "Leather Belt"), junk, _raw("b3", "Woven Belt")]}
    res = asyncio.run(
        build_feed(
            [_need("accessories", "a belt")],
            "raw_serpapi",
            search_fn=_keyed_search(by_query),
            with_taste=False,
            reserve_per_need=2,
        )
    )
    titles = [r["title"] for r in res["reserves"]]
    assert "Vintage Belt" not in titles  # a P2P resale listing is never promotable
    assert titles == ["Woven Belt"]


def test_short_reasons_attributes_a_category_cap_loss():
    by_query = {
        "sneakers a": [_raw("a1", "A Sneaker"), _raw("a2", "B Sneaker")],
        "sneakers b": [_raw("c1", "C Sneaker"), _raw("c2", "D Sneaker")],
    }
    needs = [_need("sneakers", "sneakers a"), _need("sneakers", "sneakers b")]
    res = asyncio.run(
        build_feed(
            needs,
            "raw_serpapi",
            search_fn=_keyed_search(by_query),
            with_taste=False,
            per_need=2,
            max_per_category=2,
            max_size=10,
        )
    )
    assert res["size"] == 2
    assert res["short_reasons"] == {"category_cap": 2}  # 4 candidates, 2 capped


def test_short_reasons_attributes_a_zero_result_need_and_dedup():
    dup = _raw("d1", "White Leather Sneaker")
    by_query = {
        "white sneakers": [dup],
        "casual sneakers": [dup],  # same product -> deduped
        "a sweater": [],  # search returned nothing -> zero_need
    }
    needs = [
        _need("sneakers", "white sneakers"),
        _need("sneakers", "casual sneakers"),
        _need("knitwear", "a sweater"),
    ]
    res = asyncio.run(
        build_feed(needs, "raw_serpapi", search_fn=_keyed_search(by_query), with_taste=False, max_size=10)
    )
    assert res["size"] == 1
    # R3 Pass C (C1): `zero_need` is retained as the SUM and split by cause. This need's search
    # returned nothing, so it is a pool exhaustion — not M1 shipping short on a rejection.
    assert res["short_reasons"] == {"zero_need": 1, "pool_empty": 1, "dedup": 1}


def test_zero_need_splits_pool_empty_from_m1_ship_short():
    """The C1 distinction M1 has needed since Pass B: a need that yields nothing because a declared
    rejection matched every candidate (`floor_fired`) is a DIFFERENT event from a need whose pool
    was empty, and both used to land in `zero_need` alone — so M1 shipping short as designed was
    indistinguishable from a search that came back dry."""
    by_query = {"a sweater": [], "a belt": [_raw("b1", "Leather Belt")]}
    needs = [_need("knitwear", "a sweater"), _need("accessories", "a belt")]
    res = asyncio.run(
        build_feed(needs, "raw_serpapi", search_fn=_keyed_search(by_query), with_taste=False, max_size=10)
    )
    assert res["short_reasons"]["zero_need"] == 1
    assert res["short_reasons"]["pool_empty"] == 1
    assert "rejection_short" not in res["short_reasons"]  # sparse attribution: no rejection fired
    # ...but the DIAGNOSTIC block still carries it as an explicit measured zero, so a reader can
    # tell "M1 did not fire" from "M1 was never measured".
    # `age_dropped` joins the block for the same reason (R4 Pass A, 8d): this config does not run
    # the age gate, and a measured 0 says so where a missing key would not.
    # `rejections_declared` / `rejections_unresolved` join for the same reason again (R4 Pass C,
    # C0b): this config declares no rejections, and `declared: 0` is what says so — an empty
    # unresolved list on its own would read identically to "every rejection enforces".
    assert res["coverage"] == {
        "pool_empty": 1,
        "rejection_short": 0,
        "needs_at_pool_depth_le_1": 2,
        "age_dropped": 0,
        "rejections_declared": 0,
        "rejections_unresolved": [],
    }

    # The covered need had exactly one candidate — the pool-depth leading indicator.
    assert res["coverage"]["needs_at_pool_depth_le_1"] == 2
    rows = {r["category"]: r for r in res["per_need"]}
    assert rows["accessories"]["candidates_considered"] == 1
    assert rows["accessories"]["candidates_excluded"] == 0
    assert rows["knitwear"]["candidates_considered"] == 0


def test_reserve_per_need_does_not_perturb_the_picks():
    """The 'reserves are free' claim: asking for reserves must not change which product each need
    contributes, or the frozen A/B measurement moves the moment the blend turns them on."""
    by_query = {
        "a belt": [_raw("b1", "Leather Belt"), _raw("b2", "Suede Belt"), _raw("b3", "Woven Belt")],
        "a sweater": [_raw("k1", "Merino Crew"), _raw("k2", "Lambswool Crew")],
    }
    needs = [_need("accessories", "a belt"), _need("knitwear", "a sweater")]
    args = dict(search_fn=_keyed_search(by_query), with_taste=False, max_size=10)
    plain = asyncio.run(build_feed(needs, "raw_serpapi", **args))
    with_reserves = asyncio.run(build_feed(needs, "raw_serpapi", reserve_per_need=2, **args))
    assert with_reserves["feed"] == plain["feed"]
    assert with_reserves["size"] == plain["size"] and plain["reserves"] == []


def test_reserves_honor_the_no_repeat_window():
    """A reserve inherits _rotate_picks' exclusion, so a product shown in a prior drop can never be
    promoted back in by the blend's backfill."""
    by_query = {"a belt": [_raw("b1", "Leather Belt"), _raw("b2", "Suede Belt"), _raw("b3", "Woven Belt")]}
    windowed = {("suede belt", "brand.com")}
    res = asyncio.run(
        build_feed(
            [_need("accessories", "a belt")],
            "raw_serpapi",
            search_fn=_keyed_search(by_query),
            with_taste=False,
            reserve_per_need=2,
            exclude=windowed,
        )
    )
    assert [f["title"] for f in res["feed"]] == ["Leather Belt"]
    assert [r["title"] for r in res["reserves"]] == ["Woven Belt"]  # Suede Belt is windowed out


def test_feed_report_falls_back_to_taste_key_for_inline_profiles():
    """R2 Pass E: the feed report header renders an inline profile's plain ``taste`` field
    when ``taste_identity`` is absent, rather than an empty Taste: line."""
    from mart_mcp.server import _feed_report_html

    result = {
        "who": {"source": "inline"},
        "profile": {"taste": "quiet-luxury minimalist", "owns": ["loafers"]},
        "size": 0,
        "origins": {},
        "needs_covered": 0,
        "needs_total": 0,
        "feed": [],
    }
    html = _feed_report_html([result])
    assert "quiet-luxury minimalist" in html


def test_carhartt_mainline_gated_to_workwear_taste_only():
    """R2 Pass E behavioral guard: the mainline ``carhartt`` entry (workwear-only) must lose
    to streetwear ``carhartt_wip`` for a streetwear persona and surface only for genuine
    workwear taste. Runs against the REAL brand graph — this behavior is the whole reason the
    split exists, and it holds under both lane_purity settings."""
    from services.fashion.brand_graph import BrandGraph
    from services.mart.harness.brand_gate import select_brands

    g = BrandGraph()  # real services/fashion/data/brand_graph.jsonl

    def trousers(taste):
        return ProductSpec(
            spec_id="s",
            query="mens trousers",
            category="trousers",
            intent="vouched",
            constraints={"budget_max": 300, "currency": "USD"},
            user_context={"taste_identity": taste, "gender": "men"},
        )

    street, _ = select_brands(trousers("streetwear casual"), g)
    assert "carhartt_wip" in street and "carhartt" not in street  # WIP wins for streetwear

    work, _ = select_brands(trousers("workwear rugged utilitarian"), g)
    assert "carhartt" in work  # mainline surfaces only for genuine workwear taste


# ---------------------------------------------------------------------------
# B4 / S2 — the off-graph reserve slot and its POSITIVE admission bar
# ---------------------------------------------------------------------------


def _row(brand, source, price=120.0, title=None, reviews=None, rating=None, image=True, engine="catalog"):
    return {
        "product_id": f"{brand}-{source}",
        "title": title or f"{brand} Overshirt",
        "brand": brand,
        "source": source,
        "seller_domain": source,
        "product_url": f"https://{source}/x",
        "price_amount": price,
        "price_currency": "USD",
        "image_url": "https://img/x.jpg" if image else "",
        "reviews": reviews,
        "rating": rating,
        "engine": engine,
    }


def _good_offgraph():
    """A brand a stylist would surface: first-party (domain echoes the name) and reviewed.
    Modelled on Drew's Boots and Bareline from CD's labelling round."""
    return _row("Bareline", "bareline.com", price=68.0, title="Bareline Selvedge Denim", reviews=27, rating=4.9)


@pytest.fixture
def _dual_on(monkeypatch):
    monkeypatch.setattr("utils.config.EURA_CATALOG_DUAL_CALL", True, raising=False)


def test_offgraph_reserve_is_inert_without_the_dual_call_flag(monkeypatch):
    """The reservation ships WITH B3 and is a no-op alone — without the dual call there is
    nothing off-graph in the pool to reserve for."""
    from services.mart.harness.feed import _reserve_offgraph_slot

    monkeypatch.setattr("utils.config.EURA_CATALOG_DUAL_CALL", False, raising=False)
    pool = [_row("Filson", "filson.com"), _row("Filson", "filson.com"), _good_offgraph()]
    out, trace = _reserve_offgraph_slot(pool, pool[:3], 1, 2, category="denim")
    assert out == pool[:3] and trace is None


def test_offgraph_reserve_promotes_a_qualifying_candidate(_dual_on):
    """The pool's off-graph rows sort below every graph row (the engine sorts on `not in_graph`)
    and are then cut away. This puts a QUALIFYING one back into the last reserve slot."""
    from services.mart.harness.feed import _reserve_offgraph_slot

    off = _good_offgraph()
    pool = [_row("Filson", "filson.com"), _row("Filson", "filson.com"), _row("Buck Mason", "buckmason.com"), off]
    ranked = pool[:3]
    out, trace = _reserve_offgraph_slot(pool, ranked, 1, 2, category="denim")
    assert out[0] is ranked[0], "the primary pick must never be displaced"
    assert out[-1] is off
    assert trace["admitted"]["brand"] == "Bareline"
    assert "first_party" in trace["admitted"]["signals"]


def test_a_blocklist_bar_would_have_admitted_valmont_and_the_positive_bar_does_not(_dual_on):
    """THE CASE THAT CALIBRATED THE BAR. Valmont Wear cleared first-party, price band and the
    silhouette guard — three for three — and should not ship: EU-only, no reviews, and selling
    15 unrelated categories. Breadth is the discriminator the other three cannot supply."""
    from services.mart.harness.admission import admit_offgraph

    valmont = _row("Valmont Wear", "valmontwear.com", price=124.0, title="Penny Loafers", engine="serpapi")
    wide = {"valmontwearcom": {"suits", "watch", "socks", "bag", "sandals", "loafers"}}
    ok, trace = admit_offgraph(valmont, category="boots_dress_shoes", breadth=wide)
    assert ok is False and trace["rejected"] == "merchant_breadth"


def test_geography_is_a_hard_gate_on_the_serpapi_path_only(_dual_on):
    """Catalog already sends ships_to:{US} on every call, so re-checking a Catalog row would be a
    second reader for one question. SerpAPI carries no geography at all — and that is the path a
    loafer need takes, because dress_shoes has no taxonomy node."""
    from services.mart.harness.admission import admit_offgraph

    eu = _row(
        "Somebrand", "somebrand.nl", price=124.0, title="Somebrand Loafers", reviews=30, rating=4.8, engine="serpapi"
    )
    ok, trace = admit_offgraph(eu, category="boots_dress_shoes")
    assert ok is False and trace["rejected"] == "geography"

    same_row_via_catalog = {**eu, "engine": "catalog"}
    ok2, _ = admit_offgraph(same_row_via_catalog, category="boots_dress_shoes")
    assert ok2 is True, "a Catalog row is already geography-gated at the source"


def test_a_non_usd_price_is_also_a_geography_signal(_dual_on):
    from services.mart.harness.admission import admit_offgraph

    p = _row("Somebrand", "somebrand.com", title="Somebrand Loafers", reviews=30, rating=4.8, engine="serpapi")
    p["price_currency"] = "EUR"
    ok, trace = admit_offgraph(p, category="boots_dress_shoes")
    assert ok is False and trace["rejected"] == "geography"


def test_the_bar_is_positive_not_a_blocklist(_dual_on):
    """A storefront nobody has named yet, with nothing to show for itself, is REJECTED — under
    the old `_retailer_rank == 0` bar it was admitted, because that only asked whether anyone had
    got round to blocklisting it."""
    from services.mart.harness.admission import admit_offgraph
    from services.mart.harness.engine import _retailer_rank

    unknown = _row("Dressmezee", "dressmezee.com", price=90.0, title="Polished Presence Trousers", image=False)
    assert _retailer_rank(unknown) == 0, "the old bar admitted this"
    ok, trace = admit_offgraph(unknown, category="trousers")
    assert ok is False and trace["rejected"] == "score"


def test_an_implausible_price_is_a_hard_gate(_dual_on):
    from services.mart.harness.admission import admit_offgraph

    p = _good_offgraph()
    p["price_amount"] = 4.0  # a $4 "selvedge denim"
    ok, trace = admit_offgraph(p, category="denim")
    assert ok is False and trace["rejected"] == "price_band"


def test_offgraph_reserve_is_a_noop_when_a_reserve_already_has_one(_dual_on):
    from services.mart.harness.feed import _reserve_offgraph_slot

    already = _good_offgraph()
    pool = [_row("Filson", "filson.com"), already, _row("Buck Mason", "buckmason.com"), _good_offgraph()]
    ranked = [pool[0], already, pool[2]]
    out, trace = _reserve_offgraph_slot(pool, ranked, 1, 2, category="denim")
    assert out == ranked and trace is None


def test_offgraph_reserve_resolves_membership_through_the_engine_not_the_brand_field(_dual_on):
    """`resolve_brand` under-attributes graph brands ~31% of the time on the gated path (BAPE
    arriving as `us.bape.com`). Counting those as off-graph would credit widening for finding
    brands it already had."""
    from services.mart.harness.feed import _reserve_offgraph_slot

    bape = _row("us.bape.com", "us.bape.com", title="BAPE College Mesh Cap", reviews=40, rating=4.8)
    pool = [_row("Filson", "filson.com"), _row("Filson", "filson.com"), _row("Buck Mason", "buckmason.com"), bape]
    ranked = pool[:3]
    out, _ = _reserve_offgraph_slot(pool, ranked, 1, 2, category="tees")
    assert out == ranked, "promoted a graph brand as diversity"


def test_an_unfilled_slot_reports_why(_dual_on):
    """A reserved slot that silently stays empty is indistinguishable from one that had no
    candidate, and those mean opposite things about whether the bar is calibrated."""
    from services.mart.harness.feed import _reserve_offgraph_slot

    bad = _row("Dressmezee", "dressmezee.com", price=90.0, title="Dressmezee Tailored Trousers", image=False)
    pool = [_row("Filson", "filson.com"), _row("Filson", "filson.com"), _row("Buck Mason", "buckmason.com"), bad]
    out, trace = _reserve_offgraph_slot(pool, pool[:3], 1, 2, category="trousers")
    assert out == pool[:3]
    assert trace["admitted"] is None
    assert trace["rejected"][0]["rejected"] == "score"


def test_offgraph_reserve_is_actually_wired_into_build_feed(monkeypatch):
    """The rendered artefact, not the helper. The four cases above call
    `_reserve_offgraph_slot` directly and all still pass if the call site is deleted from
    `build_feed` — this one is the wiring, and it fails if the line goes.

    Setup mirrors the measured shape: a pool whose graph brands sort first (the engine ranks
    `not in_graph` above everything below taste), so the off-graph row lands outside the
    1 pick + 2 reserves cut and is only reachable via the reservation.
    """
    by_query = {
        "overshirt": [
            _raw("g1", "Filson Mackinaw Overshirt", source="filson.com"),
            _raw("g2", "Sunspel Jac Overshirt", source="sunspel.com"),
            _raw("g3", "Buck Mason Ranch Overshirt", source="buckmason.com"),
            _raw("g4", "Corridor Camp Overshirt", source="corridornyc.com"),
            _raw("o1", "Ostrya Alpine Overshirt", source="ostrya.com"),
        ]
    }
    needs = [_need("overshirt", "overshirt")]
    kw = dict(search_fn=_keyed_search(by_query), with_taste=False, per_need=1, reserve_per_need=2, max_size=10)

    monkeypatch.setattr("utils.config.EURA_CATALOG_DUAL_CALL", False, raising=False)
    off_res = asyncio.run(build_feed(needs, "raw_serpapi", **kw))
    monkeypatch.setattr("utils.config.EURA_CATALOG_DUAL_CALL", True, raising=False)
    on_res = asyncio.run(build_feed(needs, "raw_serpapi", **kw))

    def _reserve_brands(res):
        return [r.get("brand") for r in res.get("reserves") or []]

    def _has_ostrya(res):
        return any("Ostrya" in str(b or "") for b in _reserve_brands(res))

    assert not _has_ostrya(off_res), "off-graph row sat outside the cut and must not surface flag-off"
    assert _has_ostrya(on_res), "the reservation is not wired into build_feed"


# ---------------------------------------------------------------------------
# S3 / B7 — max_per_brand 2 -> 1 on the standalone mix
# ---------------------------------------------------------------------------


def _entries(brands):
    from services.mart.harness.feed_blend import _item_entry

    return [
        _item_entry({"title": f"{b} Overshirt {i}", "brand": b, "category": "overshirt", "source": f"{b}.com"})
        for i, b in enumerate(brands)
    ]


def _blend(monkeypatch, one):
    from services.mart.harness.feed_blend import assemble_blend

    monkeypatch.setattr("utils.config.EURA_MART_MAX_PER_BRAND_ONE", one, raising=False)
    res = assemble_blend([], _entries(["Filson", "Filson", "Filson", "Buck Mason", "Sunspel"]), standalone_count=4)
    return [i["brand"] for i in res["items"]]


def test_b7_off_permits_two_cards_from_one_brand(monkeypatch):
    """The default: 2 of 8 standalone slots is a licensed 25% share for one brand."""
    assert _blend(monkeypatch, False).count("Filson") == 2


def test_b7_on_caps_a_brand_at_one_standalone_card(monkeypatch):
    """The only lever aimed at head concentration. Taylor Stitch held 16.7% of standalone cards
    in every measured arm and the widening levers did not move it."""
    assert _blend(monkeypatch, True).count("Filson") == 1


def test_b7_reaches_only_the_standalone_mix():
    """Scoped honestly. The look/standalone cap boundary is already pinned by
    `test_mart_r5_pass_c.test_the_brand_cap_no_longer_sees_the_look`, so this asserts the half
    that is NEW: the flag changes the standalone cap and nothing else. A top-brand share computed
    over ALL cards would credit this lever for the third of a drop it cannot move."""
    import inspect

    from services.mart.harness import feed_blend

    src = inspect.getsource(feed_blend.assemble_blend)
    assert "EURA_MART_MAX_PER_BRAND_ONE" in src
    assert "max_per_brand is None" in src, "an explicit caller value must still win over the flag"


# ---------------------------------------------------------------------------
# G1 — the admission bar reaches the PRIMARY pick, not just the reserve
# ---------------------------------------------------------------------------


def test_hard_gate_failure_is_dropped_from_the_primary_pick(_dual_on):
    """The hole G1 closes: the bar that rejected Valmont had never looked at ranked[0], the card
    the user sees first. An unbuyable product must not win a primary slot."""
    from services.mart.harness.feed import _gate_offgraph_pool

    eu = _row("Somebrand", "somebrand.nl", price=124.0, title="Somebrand Loafers", engine="serpapi")
    good = _row("Filson", "filson.com", title="Filson Loafers")
    out, trace = _gate_offgraph_pool([eu, good], category="boots_dress_shoes")
    assert out == [good]
    assert trace["dropped"][0]["rejected"] == "geography"


def test_a_low_score_candidate_is_sunk_not_dropped(_dual_on):
    """The standalone floor convention: a filled slot beats an empty one. `_apply_source_quality`
    runs allow_backfill=True here for that reason, so the score must DEMOTE, never drop —
    otherwise a need whose only candidate is unproven ships nothing."""
    from services.mart.harness.feed import _gate_offgraph_pool

    weak = _row("Dressmezee", "dressmezee.com", price=90.0, title="Dressmezee Trousers", image=False)
    good = _good_offgraph()
    good["title"] = "Bareline Trousers"
    out, trace = _gate_offgraph_pool([weak, good], category="trousers")
    assert out == [good, weak], "the weak candidate must sink below, not vanish"
    assert trace["sunk"] == 1 and not trace["dropped"]


def test_a_sole_weak_candidate_still_ships(_dual_on):
    """The floor, stated as a case. Dropping on score would trade feed size for brand quality on
    the one surface that has already ruled the other way."""
    from services.mart.harness.feed import _gate_offgraph_pool

    weak = _row("Dressmezee", "dressmezee.com", price=90.0, title="Dressmezee Trousers", image=False)
    out, _ = _gate_offgraph_pool([weak], category="trousers")
    assert out == [weak]


def test_graph_brands_are_not_subjected_to_the_bar(_dual_on):
    """A human vouched for them. The bar exists to judge what nobody has vouched for."""
    from services.mart.harness.feed import _gate_offgraph_pool

    # no image, no reviews, no first-party domain — would fail the score if it were off-graph
    curated = _row("Filson", "somerandomretailer.com", title="Filson Trousers", image=False)
    out, trace = _gate_offgraph_pool([curated], category="trousers")
    assert out == [curated] and trace is None


def test_the_primary_gate_is_inert_without_the_dual_call_flag(monkeypatch):
    from services.mart.harness.feed import _gate_offgraph_pool

    monkeypatch.setattr("utils.config.EURA_CATALOG_DUAL_CALL", False, raising=False)
    eu = _row("Somebrand", "somebrand.nl", price=124.0, title="Somebrand Loafers", engine="serpapi")
    out, trace = _gate_offgraph_pool([eu], category="boots_dress_shoes")
    assert out == [eu] and trace is None


def test_the_primary_gate_is_wired_into_build_feed(monkeypatch):
    """The rendered artefact, not the helper. An unbuyable off-graph row leading the pool must not
    become the need's pick."""
    monkeypatch.setattr("utils.config.EURA_CATALOG_DUAL_CALL", True, raising=False)
    eu = _raw("o1", "Somebrand Alpine Overshirt", source="somebrand.nl")
    eu["engine"] = "serpapi"
    by_query = {"overshirt": [eu, _raw("g1", "Filson Mackinaw Overshirt", source="filson.com")]}
    res = asyncio.run(
        build_feed(
            [_need("overshirt", "overshirt")],
            "raw_serpapi",
            search_fn=_keyed_search(by_query),
            with_taste=False,
            per_need=1,
            max_size=10,
        )
    )
    assert res["feed"][0]["brand"] == "Filson"
    assert res["primary_gate"][0]["dropped"][0]["rejected"] == "geography"
