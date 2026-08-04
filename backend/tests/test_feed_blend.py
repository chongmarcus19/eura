"""Unit tests for the feed-from-Looks blend assembler (CD #188/#189).

Two layers, both offline + deterministic:
  - the PURE blend (`look_to_feed_entry` transform + `assemble_blend` ratio/dedup/order),
    tested with hand-built entries — no engine, no LLM, no SerpAPI.
  - the ORCHESTRATOR (`build_blended_feed`) end to end with a fake search_fn + fake need
    completer + with_taste off, through `raw_serpapi` (no brand gate / graph judge).

Run:  cd backend && pytest tests/test_feed_blend.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.feed_blend import (
    ITEM_ENTRY,
    LOOK_ENTRY,
    assemble_blend,
    build_blended_feed,
    look_to_feed_entry,
)

# Aliased: this module defines its own local `_item_entry` fixture helper below.
from services.mart.harness.feed_blend import _item_entry as _prod_item_entry
from services.mart.harness.looks import Look

# --- transform: resolver output -> a look CONTAINER entry ------------------------


def _resolved(covered=2, uncovered=0):
    roles = []
    for i in range(covered):
        roles.append(
            {
                "slot": ["outer", "base", "feet"][i % 3],
                "category": "outerwear",
                "descriptor": f"piece {i}",
                "eura_pov": "because",
                "score": 0.8,
                "on_color": True,
                "required": True,
                "covered": True,
                "product": {
                    "title": f"Product {i}",
                    "brand": "Acme",
                    "price": "$80",
                    "source": "acme.com",
                    "url": "https://acme.com/p",
                    "retailer_url": "https://retailer.com/p",
                    "image_url": "https://img/p.jpg",
                },
            }
        )
    for j in range(uncovered):
        roles.append(
            {
                "slot": "accent",
                "category": "accessories",
                "descriptor": f"missing {j}",
                "required": True,
                "covered": False,
                "product": None,
            }
        )
    return {
        "look_id": "lk1",
        "name": "Rugged Fall",
        "taste_lane": "rugged-casual",
        "palette": "earthy",
        "silhouette": "relaxed",
        "eura_pov": "the idea",
        "roles": roles,
        "set": {
            "role_total": covered + uncovered,
            "covered": covered,
            "complete": uncovered == 0,
            "mean_role_score": 0.8,
        },
    }


def test_look_to_feed_entry_builds_container():
    entry = look_to_feed_entry(_resolved(covered=2), grade={"set_coherence": 0.9, "judge": None, "flags": []})
    assert entry["type"] == LOOK_ENTRY
    assert entry["look_id"] == "lk1"
    assert entry["item_count"] == 2
    assert len(entry["items"]) == 2
    # retailer_url wins over url when present (#167 enrichment).
    assert entry["items"][0]["url"] == "https://retailer.com/p"
    assert entry["set_coherence"] == 0.9
    assert entry["grade"]["set_coherence"] == 0.9


def test_look_to_feed_entry_omits_uncovered_but_counts_them():
    entry = look_to_feed_entry(_resolved(covered=2, uncovered=1))
    assert entry["item_count"] == 2  # only resolved products become cards
    assert entry["role_total"] == 3  # but coverage stays honest
    assert entry["covered"] == 2
    assert entry["complete"] is False
    assert entry["set_coherence"] is None  # no grade passed


# --- assemble: the pure blend ---------------------------------------------------


def _look_entry(look_id, coherence, item_titles):
    return {
        "type": LOOK_ENTRY,
        "look_id": look_id,
        "name": look_id,
        "set_coherence": coherence,
        "set_score": coherence,
        "covered": len(item_titles),
        "role_total": len(item_titles),
        "items": [{"title": t, "source": "x.com"} for t in item_titles],
    }


def _item_entry(title, score, origin="gap", source="y.com"):
    return {"type": ITEM_ENTRY, "title": title, "source": source, "score": score, "origin": origin}


def test_assemble_blend_trims_to_ratio_and_orders():
    looks = [_look_entry("a", 0.5, ["A1"]), _look_entry("b", 0.9, ["B1"]), _look_entry("c", 0.7, ["C1"])]
    items = [_item_entry("i1", 0.7), _item_entry("i2", 0.9), _item_entry("i3", 0.5)]
    blend = assemble_blend(looks, items, looks_count=2, standalone_count=2)

    assert blend["looks_included"] == 2
    assert blend["standalone_included"] == 2
    assert blend["ratio"] == "2:2"
    assert blend["size"] == 4
    # looks LEAD, best set-coherence first; then items, best score first.
    assert [e["look_id"] for e in blend["looks"]] == ["b", "c"]
    assert [e["title"] for e in blend["items"]] == ["i2", "i1"]
    # feed = looks then items.
    assert blend["feed"][0]["type"] == LOOK_ENTRY
    assert blend["feed"][-1]["type"] == ITEM_ENTRY


def test_assemble_blend_dedups_standalone_against_looks():
    looks = [_look_entry("a", 0.9, ["Shared Jacket"])]
    # "Shared Jacket"/x.com is inside the look -> must NOT also appear as a loose piece,
    # even though its score is highest.
    items = [
        _item_entry("Shared Jacket", 0.99, source="x.com"),
        _item_entry("Belt", 0.8),
        _item_entry("Tee", 0.7),
    ]
    blend = assemble_blend(looks, items, looks_count=1, standalone_count=2)
    titles = [e["title"] for e in blend["items"]]
    assert "Shared Jacket" not in titles
    assert titles == ["Belt", "Tee"]


def test_assemble_blend_dedup_can_be_disabled():
    looks = [_look_entry("a", 0.9, ["Shared Jacket"])]
    items = [_item_entry("Shared Jacket", 0.99, source="x.com"), _item_entry("Belt", 0.8)]
    blend = assemble_blend(looks, items, looks_count=1, standalone_count=2, dedup=False)
    assert "Shared Jacket" in [e["title"] for e in blend["items"]]


def test_assemble_blend_standalone_only():
    items = [_item_entry("i1", 0.7), _item_entry("i2", 0.9)]
    blend = assemble_blend([], items, looks_count=2, standalone_count=5)
    assert blend["looks_included"] == 0
    assert blend["standalone_included"] == 2
    assert blend["ratio"] == "0:2"


def test_assemble_blend_ratio_sweep_endpoints():
    # The cadence sim sweeps the ratio; 0 of either side is a valid endpoint — it must
    # not crash, must include none of that side, and (for 0 looks) must NOT dedup a
    # standalone against an UNSELECTED look (dedup is scoped to the chosen looks only).
    looks = [_look_entry("a", 0.9, ["Shared Jacket"])]
    items = [_item_entry("Shared Jacket", 0.99, source="x.com"), _item_entry("Belt", 0.8)]

    no_looks = assemble_blend(looks, items, looks_count=0, standalone_count=2)
    assert no_looks["looks_included"] == 0
    assert all(e["type"] == ITEM_ENTRY for e in no_looks["feed"])
    assert "Shared Jacket" in [e["title"] for e in no_looks["items"]]

    no_items = assemble_blend(looks, items, looks_count=1, standalone_count=0)
    assert no_items["standalone_included"] == 0
    assert [e["type"] for e in no_items["feed"]] == [LOOK_ENTRY]


def test_assemble_blend_thin_when_short_of_target():
    blend = assemble_blend([_look_entry("a", 0.9, ["A1"])], [_item_entry("i1", 0.7)], looks_count=2, standalone_count=3)
    assert blend["target_size"] == 5
    assert blend["size"] == 2
    assert blend["thin"] is True


# --- orchestrator: end to end offline -------------------------------------------


def _raw(title, source="brand.com", price="$80.00"):
    return {
        "product_id": title,
        "title": title,
        "brand": title.split()[0],
        "price": price,
        "currency": "USD",
        "image_url": "",
        "product_url": f"https://{source}/{title}",
        "source": source,
        "extensions": [],
    }


def _query_search(query, brands, max_results, start, max_price=None):
    """A product per query — distinct titles so dedup/assembly are exercised. A distinct
    BRAND per query too, so the CD #207 P2-A per-brand cap doesn't collapse the fixture (the
    engine prepends 'mens ' to every query, which would otherwise make every brand 'mens')."""
    r = _raw(f"{query} item")
    r["brand"] = query
    return [r][:max_results]


def _fake_completer(content):
    async def _fn(prompt):
        return content

    return _fn


def _look(look_id, lane="rugged-casual"):
    return Look.from_dict(
        {
            "look_id": look_id,
            "name": look_id,
            "taste_lane": lane,
            "palette": "earthy warm",
            "roles": [
                {
                    "slot": "outer",
                    "canonical_category": "outerwear",
                    "descriptor": "flannel overshirt",
                    "required": True,
                },
                {"slot": "feet", "canonical_category": "boots", "descriptor": "moc-toe boots", "required": True},
            ],
        }
    )


_PROFILE = {
    "gender": "men",
    "taste_identity": "rugged-casual menswear",
    "preferences": ["earthy tones"],
    "rejections": ["flashy"],
    "owns": ["denim jacket"],
}

_NEEDS_PAYLOAD = json.dumps(
    [
        {"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "gap", "rationale": "no jacket"},
        {
            "category": "accessories",
            "query": "leather belt",
            "intent": "open",
            "origin": "affinity",
            "rationale": "ties it",
        },
        {
            "category": "knitwear",
            "query": "wool sweater",
            "intent": "open",
            "origin": "enhancement",
            "rationale": "warmth",
        },
    ]
)


def test_build_blended_feed_offline_end_to_end():
    blend = asyncio.run(
        build_blended_feed(
            _PROFILE,
            [_look("lk_a"), _look("lk_b"), _look("lk_c")],
            looks_count=2,
            standalone_count=2,
            config="raw_serpapi",
            look_config="raw_serpapi",
            with_taste=False,  # no taste LLM and (tied) no look judge
            grade_looks=True,  # deterministic axes only when with_taste=False
            resolve_links=False,
            use_vision=False,
            search_fn=_query_search,
            need_completer=_fake_completer(_NEEDS_PAYLOAD),
        )
    )
    # 2 of 3 candidate looks (ratio), each a container with its resolved roles.
    assert blend["looks_included"] == 2
    assert blend["looks_available"] == 3
    assert all(e["type"] == LOOK_ENTRY for e in blend["looks"])
    assert all(e["item_count"] >= 1 for e in blend["looks"])
    assert blend["looks"][0]["grade"]["set_coherence"] is not None  # graded deterministically
    # standalone pieces, capped, tagged with origin.
    assert blend["standalone_included"] == 2
    assert all(e["type"] == ITEM_ENTRY for e in blend["items"])
    assert blend["size"] == 4
    # feed = looks then loose pieces.
    assert blend["feed"][0]["type"] == LOOK_ENTRY
    assert blend["feed"][-1]["type"] == ITEM_ENTRY
    # origins metadata (what the report/calibration reads): looks count + a per-origin
    # standalone breakdown that sums to the standalone count — robust to which origins survive.
    assert blend["origins"]["looks"] == blend["looks_included"]
    assert sum(v for k, v in blend["origins"].items() if k != "looks") == blend["standalone_included"]


def test_build_blended_feed_empty_looks_is_standalone_only():
    blend = asyncio.run(
        build_blended_feed(
            _PROFILE,
            [],  # no looks on disk (main reads eura_mart_looks.json as [])
            looks_count=2,
            standalone_count=3,
            config="raw_serpapi",
            with_taste=False,
            grade_looks=True,
            resolve_links=False,
            use_vision=False,
            search_fn=_query_search,
            need_completer=_fake_completer(_NEEDS_PAYLOAD),
        )
    )
    assert blend["looks_included"] == 0
    assert blend["standalone_included"] == 3
    assert blend["origins"]["looks"] == 0
    assert blend["feed"][0]["type"] == ITEM_ENTRY


_STREETWEAR_PROFILE = {
    "gender": "men",
    "taste_identity": "streetwear, baggy fits, bold but intentional",
    "preferences": ["baggy fits"],
    "rejections": ["slim fits"],
    "owns": ["chunky sneakers"],
}


def test_build_blended_feed_filters_look_pool_to_taste():
    # CD Pass C (C1): a streetwear user must NOT lead with an old-money look. The pool is taste-
    # filtered BEFORE resolve, so only the streetwear-lane look survives. looks_count is a CEILING:
    # 1 surviving candidate -> a 1-look feed (not backfilled to 2 with an off-taste look).
    blend = asyncio.run(
        build_blended_feed(
            _STREETWEAR_PROFILE,
            [
                _look("lk_street", lane="streetwear"),
                _look("lk_om", lane="old-money / heritage"),
                _look("lk_min", lane="minimalist / clean"),
            ],
            looks_count=2,
            standalone_count=2,
            config="raw_serpapi",
            look_config="raw_serpapi",
            with_taste=False,
            grade_looks=True,
            resolve_links=False,
            use_vision=False,
            search_fn=_query_search,
            need_completer=_fake_completer(_NEEDS_PAYLOAD),
        )
    )
    assert blend["looks_available"] == 1  # only the streetwear look survived the taste filter
    assert blend["looks_included"] == 1  # ceiling, not padded back to 2
    assert blend["feed"][0]["type"] == LOOK_ENTRY


def test_build_blended_feed_womens_persona_gets_no_looks():
    # CD Pass C (C2): all authored looks are mens, so a womens user gets ZERO look candidates ->
    # a standalone-only feed. A wrong-gender look is worse than no look (no fall-back).
    womens = {**_STREETWEAR_PROFILE, "gender": "women"}
    blend = asyncio.run(
        build_blended_feed(
            womens,
            [_look("lk_street", lane="streetwear")],  # mens by default (gender defaults to "men")
            looks_count=2,
            standalone_count=3,
            config="raw_serpapi",
            look_config="raw_serpapi",
            with_taste=False,
            grade_looks=True,
            resolve_links=False,
            use_vision=False,
            search_fn=_query_search,
            need_completer=_fake_completer(_NEEDS_PAYLOAD),
        )
    )
    assert blend["looks_available"] == 0
    assert blend["looks_included"] == 0
    assert blend["standalone_included"] == 3
    assert blend["feed"][0]["type"] == ITEM_ENTRY


_DUP_GARMENT_NEEDS = json.dumps(
    [
        {"category": "knitwear", "query": "merino crew sweater", "intent": "open", "origin": "gap", "rationale": "a"},
        {
            "category": "knitwear",
            "query": "lambswool sweater",
            "intent": "open",
            "origin": "affinity",
            "rationale": "b",
        },
        {"category": "accessories", "query": "leather belt", "intent": "open", "origin": "affinity", "rationale": "c"},
    ]
)


def test_build_blended_feed_opts_into_the_garment_cap():
    """R2 Pass A: guards the production opt-in (`max_per_garment=1`) in build_blended_feed.

    assemble_blend defaults the cap OFF, so every unit test that passes it explicitly still
    passes if the orchestrator's opt-in is deleted. This is the only test that fails if the one
    line wiring the feature into production goes away.
    """
    blend = asyncio.run(
        build_blended_feed(
            _PROFILE,
            [],
            looks_count=0,
            standalone_count=3,
            config="raw_serpapi",
            with_taste=False,
            grade_looks=False,
            resolve_links=False,
            use_vision=False,
            search_fn=_query_search,
            need_completer=_fake_completer(_DUP_GARMENT_NEEDS),
        )
    )
    keys = [it["garment"] for it in blend["items"] if it["garment"]]
    assert sorted(keys) == ["belt", "sweater"]  # the second sweater was capped
    assert blend["standalone_meta"]["short_reasons"]["garment_cap"] == 1


_UNKEYED_NEEDS = json.dumps(
    [
        # a title with no garment noun -> C2's fallback; `sneakers` is single-family so it fires
        {"category": "sneakers", "query": "ALD / NB Made in USA 996", "intent": "open", "origin": "gap", "r": "a"},
        # `accessories` is MULTI-family -> the fallback must NOT fire, leaving a residual empty key
        {"category": "accessories", "query": "Leather Wallet", "intent": "open", "origin": "gap", "r": "b"},
    ]
)


def test_c1_c2_counters_are_computed_by_the_orchestrator_not_just_the_helper():
    """R3 Pass C. The C1/C2 counters were only ever asserted against hand-built dicts, so nothing
    pinned the WIRING from `_item_entry` through `build_blended_feed` into `standalone_meta` —
    which is the path the report actually reads. Deleting either line would have gone unnoticed.

    Also pins C2's split read: `garment_key_from_category` counts where the fallback carried the
    cap, `garment_key_empty` counts the residual bypass. The gate for C2 is the second number
    falling, and it is only legible next to the first."""
    blend = asyncio.run(
        build_blended_feed(
            _PROFILE,
            [],
            looks_count=0,
            standalone_count=3,
            config="raw_serpapi",
            with_taste=False,
            grade_looks=False,
            resolve_links=False,
            use_vision=False,
            search_fn=_query_search,
            need_completer=_fake_completer(_UNKEYED_NEEDS),
        )
    )
    cov = blend["standalone_meta"]["coverage"]
    garments = sorted(it["garment"] for it in blend["items"])
    # single-family category carried the cap; multi-family one deliberately did not
    assert garments == ["", "cat:sneakers"]
    assert cov["garment_key_from_category"] == 1
    assert cov["garment_key_empty"] == 1
    # build_feed's half of the diagnostic block is carried up too, not replaced
    assert "needs_at_pool_depth_le_1" in cov and "pool_empty" in cov


# --- blended-feed HTML report (harness view) ------------------------------------


def _report_result(looks_note=None):
    return {
        "who": {"name": "Marcus", "tier": "cold"},
        "profile": {"taste_identity": "rugged-casual", "owns": ["denim jacket"]},
        "ratio": "1:1",
        "looks_included": 1,
        "looks_requested": 2,
        "standalone_included": 1,
        "size": 2,
        "thin": True,
        "origins": {"looks": 1, "gap": 1},
        "looks_note": looks_note,
        "looks": [
            {
                "name": "Rugged Fall",
                "look_id": "lk1",
                "taste_lane": "rugged-casual",
                "palette": "earthy",
                "covered": 1,
                "role_total": 2,
                "grade": {"set_coherence": 0.9, "judge": {"score_10": 8}, "flags": ["off-palette: feet"]},
                "items": [
                    {
                        "slot": "outer",
                        "title": "Flannel Overshirt",
                        "brand": "Acme",
                        "price": "$80",
                        "url": "https://a.com/p",
                        "source": "a.com",
                        "retailer_url": "https://a.com/p",
                    }
                ],
            }
        ],
        "items": [
            {
                "origin": "gap",
                "title": "Leather Belt",
                "brand": "Tan",
                "price": "$40",
                "url": "https://b.com/p",
                "source": "b.com",
            }
        ],
    }


def test_blend_report_round_trips_through_the_view_parser():
    # The blended report must be readable by the SAME parser view_report/open_report use,
    # so a look item AND a standalone piece both come back as parseable cards.
    from mart_mcp.server import _blend_report_html, _parse_report

    parsed = _parse_report(_blend_report_html([_report_result()]))
    assert len(parsed) == 1
    titles = [c["title"] for c in parsed[0]["items"]]
    assert "Flannel Overshirt" in titles  # look-container item
    assert "Leather Belt" in titles  # standalone piece
    origins = {c["origin"] for c in parsed[0]["items"]}
    assert origins == {"look", "gap"}


def test_blend_report_carries_the_marcus_looks_flag():
    from mart_mcp.server import _LOOKS_EMPTY_NOTE, _blend_report_html

    html = _blend_report_html([_report_result(looks_note=_LOOKS_EMPTY_NOTE)])
    assert "PR #270" in html
    assert "FOR MARCUS" in html
    # absent when looks ARE loaded.
    assert "FOR MARCUS" not in _blend_report_html([_report_result(looks_note=None)])


def test_blend_report_standalone_only_renders_with_flag():
    # The on-main default until the looks PR #270 merges: no looks loaded -> standalone-only
    # blend with the Marcus flag. The report must render (no look folders), carry the flag,
    # and still parse the standalone cards.
    from mart_mcp.server import _LOOKS_EMPTY_NOTE, _blend_report_html, _parse_report

    r = _report_result(looks_note=_LOOKS_EMPTY_NOTE)
    r["looks"] = []
    r["looks_included"] = 0
    r["origins"] = {"looks": 0, "gap": 1}
    html = _blend_report_html([r])
    assert "<div class='lookgroup'>" not in html  # no rendered look folders (the CSS rule still exists)
    assert "FOR MARCUS" in html  # the flag
    parsed = _parse_report(html)
    assert [c["title"] for c in parsed[0]["items"]] == ["Leather Belt"]


# --- CD #207 P1-A (look rotation on taste) + P2-A (per-brand cap) ---


def _branded_item(title, score, brand):
    return {
        "type": ITEM_ENTRY,
        "title": title,
        "source": f"{brand}.com",
        "score": score,
        "origin": "affinity",
        "brand": brand,
    }


def test_assemble_blend_rotates_looks_toward_signal():
    # CD #207 P1-A: 'more old-money' boosts old_money_weekend over a higher-coherence look.
    looks = [_look_entry("rugged_casual_fall", 0.9, ["A1"]), _look_entry("old_money_weekend", 0.5, ["B1"])]
    base = assemble_blend(looks, [], looks_count=1, standalone_count=0)
    assert base["looks"][0]["look_id"] == "rugged_casual_fall"  # neutral -> coherence wins
    out = assemble_blend(looks, [], looks_count=1, standalone_count=0, toward=["old-money"])
    assert out["looks"][0]["look_id"] == "old_money_weekend"  # toward boosts it in


def test_assemble_blend_sinks_away_looks():
    # CD #207 P1-A: an `away` direction sinks a matching look even at higher coherence.
    looks = [_look_entry("streetwear_everyday", 0.9, ["A1"]), _look_entry("old_money_weekend", 0.5, ["B1"])]
    out = assemble_blend(looks, [], looks_count=1, standalone_count=0, away=["streetwear"])
    assert out["looks"][0]["look_id"] == "old_money_weekend"


def test_assemble_blend_caps_per_brand():
    # CD #207 P2-A: affinity is a nudge, not a floodgate — max 2 of one brand per feed.
    items = [
        _branded_item("CS Crew", 0.95, "Colorful Standard"),
        _branded_item("CS Polo", 0.93, "Colorful Standard"),
        _branded_item("CS Tee", 0.91, "Colorful Standard"),
        _branded_item("Filson Jacket", 0.50, "Filson"),
    ]
    out = assemble_blend([], items, looks_count=0, standalone_count=4)
    brands = [it["brand"] for it in out["items"]]
    assert brands.count("Colorful Standard") == 2  # capped
    assert "Filson" in brands  # a different brand fills the freed slot


def test_assemble_blend_brand_cap_configurable():
    items = [_branded_item(f"CS {i}", 0.9 - i * 0.01, "Colorful Standard") for i in range(4)]
    out = assemble_blend([], items, looks_count=0, standalone_count=4, max_per_brand=1)
    assert len(out["items"]) == 1  # only one per brand allowed


# --- CD Pass C (P6): reserve backfill — the brand cap displaces, it never deletes -----


def _pc_item(title, score, brand, need, category, rank=None):
    """A standalone item entry carrying the fields the Pass C backfill reasons over."""
    e = {
        "type": ITEM_ENTRY,
        "title": title,
        "source": f"{brand}.com",
        "score": score,
        "origin": "affinity",
        "brand": brand,
        "need": need,
        "category": category,
    }
    if rank is not None:
        e["rank"] = rank
    return e


def _theo():
    """The measured Theo case: the brand gate hands three of his needs the same brand, so the
    3rd is capped and his OUTERWEAR slot vanishes. Reserves hold that need's runner-up."""
    primaries = [
        _pc_item("AF Sweater", 0.95, "A&F", "n_knit", "knitwear"),
        _pc_item("AF Trouser", 0.93, "A&F", "n_trou", "trousers"),
        _pc_item("AF Mac Coat", 0.91, "A&F", "n_outer", "outerwear"),  # 3rd A&F -> capped
    ]
    reserves = [
        # a COVERED need's runner-up, scored higher than the lost need's — tier 2 must lose to
        # tier 1 anyway, or Theo hits 3/3 while still shipping no jacket.
        _pc_item("Todd Snyder Sweater", 0.95, "Todd Snyder", "n_knit", "knitwear", rank=1),
        _pc_item("Suit Depot Overcoat", 0.91, "The Suit Depot", "n_outer", "outerwear", rank=2),
    ]
    return primaries, reserves


def test_backfill_off_by_default_even_when_reserves_are_passed():
    primaries, reserves = _theo()
    out = assemble_blend([], primaries, looks_count=0, standalone_count=3, reserves=reserves)
    assert len(out["items"]) == 2  # delete-the-slot semantics preserved for direct callers
    assert out["backfilled"] == {}
    assert out["short_reasons"] == {"brand_cap": 1}


def test_backfill_tier1_restores_the_lost_needs_own_category():
    primaries, reserves = _theo()
    out = assemble_blend([], primaries, looks_count=0, standalone_count=3, reserves=reserves, backfill=True)
    titles = [it["title"] for it in out["items"]]
    assert len(titles) == 3 and not out["thin"]
    assert "Suit Depot Overcoat" in titles  # tier 1: the LOST need's runner-up
    assert "Todd Snyder Sweater" not in titles  # tier 2, despite the higher score
    assert "outerwear" in {it["category"] for it in out["items"]}
    assert out["backfilled"] == {"reserve": 1}
    assert [it["brand"] for it in out["items"]].count("A&F") == 2  # cap still honored


def test_backfill_tier2_uses_a_covered_needs_runner_up_when_no_tier1_exists():
    primaries, reserves = _theo()
    reserves = [r for r in reserves if r["need"] != "n_outer"]  # lost need has no reserve
    out = assemble_blend([], primaries, looks_count=0, standalone_count=3, reserves=reserves, backfill=True)
    titles = [it["title"] for it in out["items"]]
    assert "Todd Snyder Sweater" in titles
    assert out["backfilled"] == {"reserve": 1}


def test_backfill_tier3_ships_short_rather_than_exceeding_the_brand_cap():
    """R3 Pass E (Marcus, board id 10, option A). This test previously asserted the OPPOSITE — that
    a 3rd same-brand item beats shipping short — and that rule inverted under the continuous score
    model: a positively scored brand wins every need's top slot, so the reserves are that brand too,
    the main pass defers the overflow on the brand cap, and tier 3 re-admitted exactly what the cap
    had excluded. Measured, 6 of 9 drops went over the cap and tier 3 had fired in 6 of those 6 —
    peak 4 of 7 slots off three card taps.

    The cap is now hard in every tier and the feed ships short instead, which is the M1 semantics
    this system already ratified."""
    primaries, _ = _theo()
    out = assemble_blend([], primaries, looks_count=0, standalone_count=3, reserves=[], backfill=True)
    titles = [it["title"] for it in out["items"]]
    assert "AF Mac Coat" not in titles
    assert [it["brand"] for it in out["items"]].count("A&F") == 2
    assert out["backfilled"] == {}
    assert out["thin"] is True


def test_backfill_prefers_a_reserve_over_relaxing_the_brand_cap():
    primaries, reserves = _theo()
    out = assemble_blend([], primaries, looks_count=0, standalone_count=3, reserves=reserves, backfill=True)
    assert "AF Mac Coat" not in [it["title"] for it in out["items"]]
    assert "deferred" not in out["backfilled"]


def test_backfill_honors_the_per_category_cap():
    primaries = [
        _pc_item("AF Knit A", 0.95, "A&F", "n_k1", "knitwear"),
        _pc_item("AF Knit B", 0.93, "A&F", "n_k2", "knitwear"),
        _pc_item("AF Knit C", 0.91, "A&F", "n_k3", "knitwear"),  # capped by brand
    ]
    reserves = [_pc_item("Other Knit", 0.90, "Other", "n_k3", "knitwear", rank=1)]
    out = assemble_blend([], primaries, looks_count=0, standalone_count=3, reserves=reserves, backfill=True)
    # knitwear already holds 2 — neither the reserve nor the deferred item may enter.
    assert len(out["items"]) == 2
    assert out["backfilled"] == {}


def test_backfill_skips_windowed_and_duplicate_reserves():
    primaries, reserves = _theo()
    windowed = {("suit depot overcoat", "the suit depot.com")}
    out = assemble_blend(
        [], primaries, looks_count=0, standalone_count=3, reserves=reserves, backfill=True, exclude=windowed
    )
    titles = [it["title"] for it in out["items"]]
    assert "Suit Depot Overcoat" not in titles  # in the no-repeat window
    assert "Todd Snyder Sweater" in titles  # falls through to tier 2


# --- R2 Pass A: the per-garment cap ---------------------------------------------#
# The two R1 bugs: Theo got two merino crew sweaters from two brands; Marcus got two J.Crew
# chinos. Neither the brand cap (2 is literally "allow two") nor build_feed's per-category cap
# (keyed on the coarse NEED label) can see them. Items are built through _item_entry so the
# real `garment` stamping is exercised, not a hand-set key.


def _g_item(title, score, brand, need, category, rank=None):
    """A standalone item entry, stamped with its garment family exactly as production does."""
    e = _prod_item_entry(
        {
            "title": title,
            "source": f"{brand}.com",
            "score": score,
            "origin": "affinity",
            "brand": brand,
            "need": need,
            "category": category,
        }
    )
    if rank is not None:
        e["rank"] = rank
    return e


def test_item_entry_stamps_the_garment_family():
    assert _prod_item_entry({"title": "A&F Merino Crew Sweater"})["garment"] == "sweater"
    assert _prod_item_entry({"title": "Leather Wallet"})["garment"] == ""
    assert _prod_item_entry({})["garment"] == ""


# --- R3 Pass C (C2): the empty-key fallback --------------------------------------#


def test_item_entry_falls_back_to_the_need_category_when_no_garment_noun():
    # The measured population: sneakers and watches whose titles are model names. Nothing in
    # "ALD / NB Made in USA 996" is a garment noun, so the cap had no key to hold.
    e = _prod_item_entry({"title": "ALD / NB Made in USA 996", "category": "sneakers"})
    assert e["garment"] == "cat:sneakers"


def test_category_fallback_is_namespaced_so_it_cannot_collide_with_a_real_garment():
    # Un-namespaced, a `boots` category would fold onto the real `boot` key via the plural rule —
    # a merge that is right by accident. `cat:` keeps every merge a designed one.
    keyed = _prod_item_entry({"title": "Red Wing Blacksmith Boots for Men", "category": "boots"})
    unkeyed = _prod_item_entry({"title": "Red Wing Blacksmith", "category": "boots"})
    assert keyed["garment"] == "boot"
    assert unkeyed["garment"] == "cat:boots"
    assert keyed["garment"] != unkeyed["garment"]  # Problem 13 is NOT closed by this commit


def test_category_fallback_does_not_touch_a_title_that_already_keys():
    assert _prod_item_entry({"title": "Merino Crew Sweater", "category": "sneakers"})["garment"] == "sweater"


def test_no_category_leaves_the_key_empty_rather_than_inventing_one():
    assert _prod_item_entry({"title": "ALD / NB Made in USA 996"})["garment"] == ""
    assert _prod_item_entry({"title": "ALD / NB Made in USA 996", "category": "  "})["garment"] == ""


def test_fallback_closes_the_cap_bypass_for_two_unkeyed_items_of_one_category():
    # The 8.4% case: two model-name sneakers from one need used to BOTH ship because '' == ''
    # bypasses the cap. Now the second is capped and a different garment takes the slot.
    items = [
        _g_item("ALD / NB Made in USA 996", 0.95, "ALD", "n1", "sneakers"),
        _g_item("ALD / New Balance 475", 0.93, "ALD2", "n1", "sneakers"),
        _g_item("Taylor Stitch Chore Jacket", 0.91, "Taylor Stitch", "n2", "outerwear"),
    ]
    out = assemble_blend([], items, looks_count=0, standalone_count=3, max_per_garment=1)
    assert [it["title"] for it in out["items"]] == ["ALD / NB Made in USA 996", "Taylor Stitch Chore Jacket"]
    assert out["short_reasons"]["garment_cap"] == 1


def test_fallback_keeps_different_categories_apart():
    # The false-merge boundary. A pocket square and a sneaker are both unkeyed, and both shipped in
    # one real drop on disk — they must NOT collapse into each other.
    items = [
        _g_item("Suitshop Men's Linen Pocket Square", 0.95, "Suitshop", "n1", "accessories"),
        _g_item("New Balance Gator", 0.93, "New Balance", "n2", "sneakers"),
    ]
    out = assemble_blend([], items, looks_count=0, standalone_count=3, max_per_garment=1)
    assert len(out["items"]) == 2
    assert "garment_cap" not in out["short_reasons"]


def test_multi_family_categories_never_become_a_garment_key():
    """The measured cost of the fallback, and why `accessories`/`jewelry` are excluded from it.

    need_generator._CATEGORY_TERMS defines `accessories` across ten unrelated families (belt, bag,
    hat, cap, beanie, scarf, sunglasses, glove, tie, sock) and `jewelry` across six. Keying on
    either would cap a wallet against a tote — a genuine over-merge, caught by
    `test_garment_cap_never_caps_an_empty_key` when the fallback was first written unconditionally.
    Every OTHER category names one family, which is what makes the fallback safe there."""
    assert _prod_item_entry({"title": "Leather Wallet", "category": "accessories"})["garment"] == ""
    assert _prod_item_entry({"title": "Signet Ring", "category": "jewelry"})["garment"] == ""
    # ...while the single-family categories still carry the cap.
    assert _prod_item_entry({"title": "New Balance Gator", "category": "sneakers"})["garment"] == "cat:sneakers"


def test_assemble_blend_caps_per_garment_across_brands():
    # Theo's bug. Two sweaters, two brands -> only one ships; the jacket takes the freed slot.
    items = [
        _g_item("A&F Merino Crew Sweater", 0.95, "A&F", "n1", "knitwear"),
        _g_item("Banana Republic Merino Crew Sweater", 0.93, "Banana Republic", "n2", "knitwear"),
        _g_item("Taylor Stitch Chore Jacket", 0.91, "Taylor Stitch", "n3", "outerwear"),
    ]
    out = assemble_blend([], items, looks_count=0, standalone_count=3, max_per_garment=1)
    titles = [it["title"] for it in out["items"]]
    assert titles == ["A&F Merino Crew Sweater", "Taylor Stitch Chore Jacket"]
    assert out["short_reasons"]["garment_cap"] == 1
    assert "brand_cap" not in out["short_reasons"]  # not a brand problem


def test_assemble_blend_caps_two_chinos_from_one_brand():
    # Marcus's bug: both survive max_per_brand=2 (the cap permits exactly two).
    items = [
        _g_item("J.Crew Broken-in Straight Chino", 0.95, "J.Crew", "n1", "chinos"),
        _g_item("J.Crew 770 Straight-fit Chino", 0.93, "J.Crew", "n2", "trousers"),
    ]
    uncapped = assemble_blend([], items, looks_count=0, standalone_count=3)
    assert len(uncapped["items"]) == 2  # today's behavior — the bug

    capped = assemble_blend([], items, looks_count=0, standalone_count=3, max_per_garment=1)
    assert len(capped["items"]) == 1
    assert capped["short_reasons"]["garment_cap"] == 1


def test_garment_cap_is_off_by_default():
    # Byte-identical guard: every direct assemble_blend caller keeps the uncapped semantics.
    items = [
        _g_item("A&F Merino Crew Sweater", 0.95, "A&F", "n1", "knitwear"),
        _g_item("Banana Republic Merino Crew Sweater", 0.93, "Banana Republic", "n2", "knitwear"),
    ]
    out = assemble_blend([], items, looks_count=0, standalone_count=3)
    assert len(out["items"]) == 2
    assert "garment_cap" not in out["short_reasons"]


def test_garment_cap_never_caps_an_empty_key():
    # No garment noun in the title -> no key -> the item competes on score alone.
    items = [
        _g_item("Leather Wallet", 0.95, "Bellroy", "n1", "accessories"),
        _g_item("Canvas Tote", 0.93, "Baggu", "n2", "accessories"),
    ]
    out = assemble_blend([], items, looks_count=0, standalone_count=3, max_per_garment=1)
    assert len(out["items"]) == 2
    assert "garment_cap" not in out["short_reasons"]


def test_backfill_will_not_promote_a_same_garment_reserve():
    # The garment cap is never relaxed — not by tier 1/2, not by tier 3's enforce_brand=False.
    items = [
        _g_item("A&F Merino Crew Sweater", 0.95, "A&F", "n1", "knitwear"),
        _g_item("Banana Republic Merino Crew Sweater", 0.93, "Banana Republic", "n2", "knitwear"),
    ]
    same = [_g_item("Uniqlo Lambswool Sweater", 0.90, "Uniqlo", "n2", "knitwear", rank=1)]
    out = assemble_blend([], items, looks_count=0, standalone_count=3, reserves=same, backfill=True, max_per_garment=1)
    assert [it["title"] for it in out["items"]] == ["A&F Merino Crew Sweater"]
    assert out["backfilled"] == {}

    # ...but a DIFFERENT-garment reserve refills the freed slot (tier 1: n2 lost its pick).
    other = [_g_item("Taylor Stitch Chore Jacket", 0.90, "Taylor Stitch", "n2", "outerwear", rank=1)]
    out = assemble_blend([], items, looks_count=0, standalone_count=3, reserves=other, backfill=True, max_per_garment=1)
    assert "Taylor Stitch Chore Jacket" in [it["title"] for it in out["items"]]
    assert out["backfilled"] == {"reserve": 1}


def test_tier3_backfill_honors_the_brand_and_garment_caps_together():
    """Both caps now hold in tier 3. The brand half changed in R3 Pass E (Marcus, board id 10) —
    tier 3 used to relax it — and the garment half never did.

    The third item here is over BOTH caps, so it stays out either way; what this pins is that
    neither cap is the one letting it through."""
    items = [
        _g_item("A&F Merino Sweater", 0.95, "A&F", "n1", "knitwear"),
        _g_item("A&F Leather Belt", 0.93, "A&F", "n2", "accessories"),
        _g_item("A&F Lambswool Sweater", 0.91, "A&F", "n3", "knitwear"),  # over the brand cap
    ]
    off = assemble_blend([], items, looks_count=0, standalone_count=3, backfill=True)
    assert [it["title"] for it in off["items"]] == ["A&F Merino Sweater", "A&F Leather Belt"]
    assert off["backfilled"] == {}  # the brand cap is hard — no last-resort re-admit
    assert off["thin"] is True

    on = assemble_blend([], items, looks_count=0, standalone_count=3, backfill=True, max_per_garment=1)
    assert [it["title"] for it in on["items"]] == ["A&F Merino Sweater", "A&F Leather Belt"]
    assert on["backfilled"] == {}
    assert on["thin"] is True

    # A DIFFERENT brand at the same garment is admitted, so the garment cap is what excludes it —
    # not the brand cap standing in for it. Without this the two are indistinguishable above.
    mixed = [*items[:2], _g_item("Todd Snyder Lambswool Sweater", 0.91, "Todd Snyder", "n3", "knitwear")]
    out = assemble_blend([], mixed, looks_count=0, standalone_count=3, backfill=True)
    assert "Todd Snyder Lambswool Sweater" in [it["title"] for it in out["items"]]
    capped = assemble_blend([], mixed, looks_count=0, standalone_count=3, backfill=True, max_per_garment=1)
    assert "Todd Snyder Lambswool Sweater" not in [it["title"] for it in capped["items"]]


def test_no_repeat_skip_does_not_consume_a_garment_slot():
    # An item skipped by the no-repeat window never entered `chosen`, so it must not count
    # toward its garment family — the next-best sweater still ships.
    items = [
        _g_item("A&F Merino Sweater", 0.95, "A&F", "n1", "knitwear"),
        _g_item("BR Lambswool Sweater", 0.93, "Banana Republic", "n2", "knitwear"),
    ]
    windowed = {("a&f merino sweater", "a&f.com")}
    out = assemble_blend([], items, looks_count=0, standalone_count=2, exclude=windowed, max_per_garment=1)
    assert [it["title"] for it in out["items"]] == ["BR Lambswool Sweater"]
    assert out["short_reasons"] == {"exclude": 1}  # attributed to the window, not the garment cap


def test_singular_and_plural_jeans_cap_each_other_end_to_end():
    # Board id=7 in the assembler: the two real Theo titles (one plural "Jeans", one singular
    # "Jean") must now share the key `jeans`, so the cap drops the second.
    items = [
        _g_item("Taylor Stitch Mens Rigid Organic Selvedge Jeans", 0.95, "Taylor Stitch", "n1", "denim"),
        _g_item("Tommy Hilfiger Mens Selvedge Regular Straight Jean", 0.93, "Tommy Hilfiger", "n2", "denim"),
    ]
    assert [it["garment"] for it in items] == ["jeans", "jeans"]
    out = assemble_blend([], items, looks_count=0, standalone_count=3, max_per_garment=1)
    assert len(out["items"]) == 1
    assert out["short_reasons"]["garment_cap"] == 1


def test_item_entry_logs_a_debug_line_only_for_a_titled_but_unkeyed_item(caplog):
    # Observability for the silent-bypass class (board id=7): a non-empty title that keys ''
    # is greppable at DEBUG, without spamming the legitimate no-garment accessory... actually
    # the accessory IS the case we log; the point is we do NOT log keyed items or blank titles.
    import logging

    with caplog.at_level(logging.DEBUG, logger="services.mart.harness.feed_blend"):
        _prod_item_entry({"title": "Leather Wallet"})  # titled, no garment noun -> logs
        _prod_item_entry({"title": "Tommy Hilfiger Straight Jean"})  # now keys 'jeans' -> no log
        _prod_item_entry({"title": "A&F Merino Sweater"})  # keyed -> no log
        _prod_item_entry({"title": ""})  # blank -> no log
    empties = [r for r in caplog.records if "garment_key_empty" in r.getMessage()]
    assert len(empties) == 1
    assert "Leather Wallet" in empties[0].getMessage()


def test_garment_cap_ships_short_when_every_candidate_shares_a_garment():
    # The accepted regression: reserves are a need's OWN runner-ups, so they share its garment
    # and cannot refill the slot it lost. A homogeneous need set ships short — attributed, not silent.
    items = [
        _g_item("A&F Merino Crew Sweater", 0.95, "A&F", "n1", "knitwear"),
        _g_item("Banana Republic Merino Crew Sweater", 0.93, "Banana Republic", "n2", "knitwear"),
    ]
    reserves = [_g_item("Uniqlo Lambswool Sweater", 0.90, "Uniqlo", "n2", "knitwear", rank=1)]
    out = assemble_blend(
        [], items, looks_count=0, standalone_count=3, reserves=reserves, backfill=True, max_per_garment=1
    )
    assert len(out["items"]) == 1
    assert out["thin"] is True
    assert out["short_reasons"]["garment_cap"] == 1


def test_backfill_is_a_noop_when_nothing_was_lost():
    items = [_pc_item(f"Brand{i} Thing", 0.9 - i * 0.01, f"Brand{i}", f"n{i}", f"cat{i}") for i in range(3)]
    reserves = [_pc_item("Reserve", 0.99, "Zed", "n0", "cat0", rank=1)]
    out = assemble_blend([], items, looks_count=0, standalone_count=3, reserves=reserves, backfill=True)
    assert [it["title"] for it in out["items"]] == [i["title"] for i in items]
    assert out["backfilled"] == {} and out["short_reasons"] == {}


def test_promoted_reserve_gets_its_retailer_link_resolved_and_token_stripped():
    """build_feed's link pass runs on the assembled items BEFORE the blend, so a reserve promoted
    afterwards would ship the raw Google intermediate URL. Three needs all pick brand X (the 3rd
    is brand-capped); the lost need's reserve is a brand-Y product carrying an immersive token."""
    needs = json.dumps(
        [
            {"category": "outerwear", "query": "q1", "intent": "open", "origin": "affinity", "rationale": "r"},
            {"category": "knitwear", "query": "q2", "intent": "open", "origin": "affinity", "rationale": "r"},
            {"category": "denim", "query": "q3", "intent": "open", "origin": "affinity", "rationale": "r"},
        ]
    )

    def _p(title, brand, token=None):
        # source=brand so build_feed's brand resolution (CD R2 Pass D2, resolve_brands=True)
        # keeps these synthetic brands: an off-graph, non-retailer, non-domain source resolves
        # back to itself, so BrandX/BrandY survive to drive the max_per_brand cap this test needs.
        r = _raw(title, source=brand)
        r["brand"] = brand
        if token:
            r["immersive_token"] = token
        return r

    def _search(query, brands, max_results, start, max_price=None):
        # the engine prepends "mens " to each query
        if "q3" in query:
            return [_p("X Jean", "BrandX"), _p("Y Jean", "BrandY", token="tok-y")][:max_results]
        return [_p(f"X {query}", "BrandX")][:max_results]

    calls = []

    def _resolver(token):
        calls.append(token)
        return {"link": "https://retailer.example/p", "thumbnails": []}

    blend = asyncio.run(
        build_blended_feed(
            _PROFILE,
            [],
            looks_count=0,
            standalone_count=3,
            config="raw_serpapi",
            with_taste=False,
            grade_looks=False,
            resolve_links=True,
            use_vision=False,
            search_fn=_search,
            need_completer=_fake_completer(needs),
            link_resolver=_resolver,
        )
    )
    titles = [it["title"] for it in blend["items"]]
    assert len(titles) == 3 and not blend["thin"]  # the brand cap displaced rather than deleted
    assert "Y Jean" in titles  # the lost need's reserve was promoted
    assert calls == ["tok-y"]  # exactly one added Immersive call, for the promoted reserve only

    promoted = next(it for it in blend["items"] if it["title"] == "Y Jean")
    assert promoted["retailer_url"] == "https://retailer.example/p"  # would be None without the pass
    assert promoted["url"] == "https://retailer.example/p"
    assert "immersive_token" not in promoted  # never ships to the client
    assert blend["standalone_meta"]["link_calls"] == 1  # the added cost is counted, not dropped
    assert blend["standalone_meta"]["backfilled"] == {"reserve": 1}


def test_backfill_is_a_noop_at_standalone_count_zero():
    reserves = [_pc_item("R", 0.9, "Zed", "n0", "cat0", rank=1)]
    out = assemble_blend([], [], looks_count=0, standalone_count=0, reserves=reserves, backfill=True)
    assert out["items"] == [] and out["backfilled"] == {}


def test_backfill_never_promotes_a_reserve_already_in_the_feed():
    """A reserve can be the same product another need already contributed. Identity dedup must win
    before tier 3, or the feed ships a duplicate instead of relaxing the brand cap."""
    primaries = [
        _pc_item("X One", 0.95, "BrandX", "n1", "cat1"),
        _pc_item("X Two", 0.93, "BrandX", "n2", "cat2"),
        _pc_item("X Three", 0.91, "BrandX", "n3", "cat3"),  # 3rd BrandX -> capped
    ]
    dup_of_chosen = _pc_item("X One", 0.91, "BrandX", "n3", "cat1", rank=1)  # same title+source as a pick
    out = assemble_blend([], primaries, looks_count=0, standalone_count=3, reserves=[dup_of_chosen], backfill=True)
    titles = [it["title"] for it in out["items"]]
    assert titles.count("X One") == 1  # never duplicated — the invariant this test exists for
    # R3 Pass E: the tail of this test used to assert the slot was then filled by the tier-3
    # brand-cap re-admit. The cap is hard now, and every candidate here is BrandX, so the feed
    # ships short instead. The dedup guarantee above is unchanged and is what matters.
    assert "X Three" not in titles
    assert out["backfilled"] == {}
    assert out["thin"] is True


def test_backfill_treats_a_blank_brand_the_same_as_the_main_pass():
    """The main pass never caps an item with no brand string; the backfill's brand guard must
    match, or a brandless reserve is silently unpromotable."""
    primaries = [
        _pc_item("X One", 0.95, "BrandX", "n1", "cat1"),
        _pc_item("X Two", 0.93, "BrandX", "n2", "cat2"),
        _pc_item("X Three", 0.91, "BrandX", "n3", "cat3"),  # capped
    ]
    brandless = _pc_item("No Brand Coat", 0.91, "", "n3", "cat3", rank=1)
    brandless["source"] = "nobrand.com"
    out = assemble_blend([], primaries, looks_count=0, standalone_count=3, reserves=[brandless], backfill=True)
    assert "No Brand Coat" in [it["title"] for it in out["items"]]
    assert out["backfilled"] == {"reserve": 1}


def test_blended_feed_survives_a_degraded_need_generator():
    """The LLM returns nothing usable -> zero needs. The blend must yield a valid EMPTY drop, not
    raise: app_feed's route contract is 'never 500 on a feed that didn't build'."""
    blend = asyncio.run(
        build_blended_feed(
            _PROFILE,
            [],
            looks_count=0,
            standalone_count=3,
            config="raw_serpapi",
            with_taste=False,
            grade_looks=False,
            resolve_links=False,
            use_vision=False,
            search_fn=_query_search,
            need_completer=_fake_completer("[]"),
        )
    )
    assert blend["size"] == 0 and blend["items"] == [] and blend["thin"] is True
    assert blend["standalone_meta"]["backfilled"] == {}


def test_blend_report_falls_back_to_taste_key_for_inline_profiles():
    """R2 Pass E: inline profiles carry a plain ``taste`` field (not ``taste_identity``).
    The blend report header must show it instead of an empty Taste: line."""
    from mart_mcp.server import _blend_report_html

    r = _report_result()
    r["who"] = {"source": "inline"}
    r["profile"] = {"taste": "quiet-luxury minimalist", "owns": ["loafers"]}
    html = _blend_report_html([r])
    assert "quiet-luxury minimalist" in html
