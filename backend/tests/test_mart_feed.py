"""Unit tests for feed assembly — deterministic (fake search, taste off).

Exercises the new step-2 logic only: build_feed's dedup / per-category cap / size
cut / coverage flags, and the stubbed personas. The engine + grader axes are covered
in test_mart_harness.py.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.feed import build_feed
from services.mart.harness.personas import get_persona, list_personas
from services.mart.harness.specs import ProductSpec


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
    assert res["thin"] is True  # below FEED_MIN (5) -> coverage-gap signal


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
    assert res["serp_calls"] == 2  # one SerpAPI call per Need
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


def test_personas_are_the_buildloop_roster_with_cold_warm_tiers():
    ids = {p["persona_id"] for p in list_personas()}
    assert ids == {"marcus", "dev", "theo", "cole"}  # the canonical build-loop roster
    theo = get_persona("theo")
    cold = theo.profile("cold")
    warm = theo.profile("warm")
    # the real coaching-model struct (no hand-authored needs, no budget field)
    assert set(cold) == {"gender", "taste_identity", "preferences", "rejections", "owns"}
    assert cold["gender"] == "men"
    assert "logos" in cold["rejections"]  # rejections carried from the roster
    assert len(cold["owns"]) <= 3 < len(warm["owns"])  # cold is the stripped week-1 closet
    assert set(cold["owns"]).issubset(set(warm["owns"]))  # cold is a subset of warm
