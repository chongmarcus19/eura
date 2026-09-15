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

# Aliased: this module defines its own local `_item_entry` fixture helper below.
from services.mart.harness.feed_blend import (
    ITEM_ENTRY,
    LOOK_ENTRY,
    WIDEN_MAX_K,
    _garment_key,
    assemble_blend,
    build_blended_feed,
    look_to_feed_entry,
)
from services.mart.harness.feed_blend import _identity as _prod_identity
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


# R3 Pass F (item 6): the look's lane in brand-graph vocabulary — what the taste sort reads.
_LOOK_TAGS = {
    "rugged_casual_fall": ["outdoor", "workwear"],
    "old_money_weekend": ["classic", "prep"],
    "streetwear_everyday": ["streetwear"],
    "minimalist_smart_casual": ["minimalist"],
}


def _look_entry(look_id, coherence, item_titles, *, complete=True, palette=""):
    return {
        "type": LOOK_ENTRY,
        "look_id": look_id,
        "name": look_id,
        "taste_tags": _LOOK_TAGS.get(look_id, []),
        "palette": palette,
        "set_coherence": coherence,
        "set_score": coherence,
        "covered": len(item_titles),
        "role_total": len(item_titles),
        "complete": complete,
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


def test_thin_is_the_grid_and_looks_short_is_the_strip():
    """RENAMED from test_assemble_blend_thin_when_short_of_target, because that is no longer what
    `thin` measures and the old name would have kept passing while describing the wrong thing.

    `thin` was `size < target_size` over the SUMMED blend. With the halves independent that
    conflates two unrelated outcomes: a grid that failed to fill (a defect) and a look strip the
    floor deliberately withheld (the mechanism working). `thin` is now the GRID alone and
    `looks_short` carries the strip, so neither can mask the other."""
    blend = assemble_blend([_look_entry("a", 0.9, ["A1"])], [_item_entry("i1", 0.7)], looks_count=2, standalone_count=3)
    assert blend["target_size"] == 5, "the summed target is still reported, it just stopped driving `thin`"
    assert blend["size"] == 2
    assert blend["thin"] is True, "1 of 3 grid slots filled"
    assert blend["looks_short"] == 1, "1 of 2 look slots unfilled, counted separately"


def test_a_withheld_look_strip_does_not_make_the_grid_read_thin():
    """The conflation the split exists to remove, and the reason it had to land with the floor:
    turning `_serve_nothing` on would otherwise have made every correct withhold log a grid
    warning. Full grid + no strip must read as `thin=False`."""
    looks = [_look_entry("old_money_weekend", 0.9, ["B1"]), _look_entry("streetwear_everyday", 0.8, ["A1"])]
    items = [_item_entry(f"i{i}", 0.9 - i / 100) for i in range(3)]
    out = assemble_blend(looks, items, looks_count=2, standalone_count=3, cold_tags=["technical"], max_per_garment=0)
    assert out["looks"] == []
    assert out["thin"] is False, "the grid is full; the withheld strip is not the grid's problem"
    assert out["looks_short"] == 2
    assert out["looks_short_reasons"] == {"floor": 2}, "the floor is the cause, and it says so"


def test_looks_short_names_an_incomplete_look_apart_from_an_empty_pool():
    """A bare count cannot tell the mechanism working from a retrieval failure from a data gap.
    Three causes reach `looks_short` and they need different fixes."""
    whole = _look_entry("old_money_weekend", 0.9, ["B1"])
    broken = _look_entry("streetwear_everyday", 0.8, ["A1"], complete=False)
    items = [_item_entry("i0", 0.9)]

    # One candidate resolved incomplete -> named as such, NOT as an empty pool.
    inc = assemble_blend([whole, broken], items, looks_count=2, standalone_count=1, cold_tags=["classic"])
    assert inc["looks_short"] == 1
    assert inc["looks_short_reasons"] == {"incomplete": 1}

    # Only one look authored for this user at all -> a data gap, named separately.
    empty = assemble_blend([whole], items, looks_count=2, standalone_count=1, cold_tags=["classic"])
    assert empty["looks_short"] == 1
    assert empty["looks_short_reasons"] == {"pool_empty": 1}

    # A full strip reports no reason at all — sparse, same contract as `short_reasons`.
    full = assemble_blend(
        [whole, _look_entry("minimalist_smart_casual", 0.7, ["C1"])],
        items,
        looks_count=2,
        standalone_count=1,
        cold_tags=["classic"],
    )
    assert full["looks_short"] == 0
    assert "looks_short_reasons" not in full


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
    engine prepends 'mens ' to every query, which would otherwise make every brand 'mens').

    The distinct brand has to come from a distinct SOURCE, not from the `brand` key. build_feed
    runs with resolve_brands=True (R2 Pass D2), so `resolve_brand` overwrites whatever `brand`
    says: the title carries no graph brand, so it falls through to the source, and a shared
    source domain collapsed all three products onto one brand and tripped max_per_brand. The
    fixture was expressing its intent in the one field the pipeline is designed to replace."""
    slug = "".join(ch for ch in query.split()[-1] if ch.isalnum()) or "house"
    r = _raw(f"{query} item", source=f"{slug}.com")
    r["brand"] = query
    return [r][:max_results]


def _fake_completer(content):
    async def _fn(prompt):
        return content

    return _fn


def _look(look_id, lane="rugged-casual", tags=("outdoor", "workwear"), gender="men"):
    return Look.from_dict(
        {
            "look_id": look_id,
            "name": look_id,
            "taste_lane": lane,
            "taste_tags": list(tags),
            "gender": gender,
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
    # AMENDED: RESOLVE EXACTLY WHAT SHIPS. This used to hand 3 candidates to the resolver and trim
    # to 2 at the blend, paying a full look resolution (a per-role SerpAPI sweep plus a judge call
    # per role) for a candidate that was always going to lose. The spare existed because ranking
    # read a POST-resolution quality score; selection is a pre-resolution ranking now, so
    # `looks_available` is `looks_count`.
    assert blend["looks_included"] == 2
    assert blend["looks_available"] == 2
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


def test_build_blended_feed_ranks_the_look_pool_to_taste(monkeypatch):
    """AMENDED, and this was the single most direct pin against the change.

    It asserted `looks_available == 1` and `looks_included == 1` — "ceiling, not padded back to 2"
    — because selection FILTERED to the looks that matched. Measured on the four authored looks,
    that is why a slot went unfilled: a rugged-casual profile scored 3 of 4 at exactly 0.0, the
    membership rule cut them, and `looks_count=2` shipped one look. The slot was empty because
    nothing was ELIGIBLE for it, not because nothing was good enough.

    The ruling is that the look strip only has to fit the user's aesthetic or sit ADJACENT to it,
    so both slots fill and the ON-LANE look LEADS — which is the claim this test was really written
    to protect (CD Pass C C1: a streetwear user must not lead with an old-money look). That claim
    is asserted here unchanged, and now it is a claim about ORDER rather than about membership.

    The quality bar did not vanish, it moved: `_serve_nothing` withholds the whole strip when every
    candidate scores <= 0.0. It stays pinned OFF here for the same reason it always was — this
    test's subject is selection, and the floor has its own pair above.
    """
    import utils.config as _config

    monkeypatch.setattr(_config, "EURA_MART_LOOK_SERVE_NOTHING", False, raising=False)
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
    assert blend["looks_available"] == 2, "exactly what ships is what resolves"
    assert blend["looks_included"] == 2, "both slots fill; an adjacent look beats an empty slot"
    assert blend["feed"][0]["type"] == LOOK_ENTRY
    # THE CLAIM THIS TEST EXISTS FOR, unchanged: the streetwear user LEADS with the streetwear look.
    assert blend["looks"][0]["look_id"] == "lk_street"
    assert blend["look_selection"]["candidates"][0] == "lk_street"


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


def test_the_selection_trace_reaches_the_rendered_html():
    """R3 Pass F (item 1) + F4.3: ASSERT ON THE RENDERED HTML, NOT THE RETURNED DICT.

    A counter that reaches the result dict and dies at the render is indistinguishable from a
    mechanism that never fired, and this project has now shipped that five times — most recently
    inside the fix for the fourth, when `standalone_meta`'s explicit key list silently dropped the
    rollup. The dict is not the deliverable; the line a reviewer reads is."""
    from mart_mcp.server import _blend_report_html, _parse_report

    r = _report_result()
    r["look_selection"] = {
        "pool_size": 4,
        "tier1_tags": [],
        "tier1_matched": [],
        "tokens": ["techwear"],
        "lexical_matched": [],
        "fell_back": True,
        "truncated": [],
        "candidates": ["rugged_casual_fall", "old_money_weekend"],
    }
    r["look_buckets"] = {"rugged_casual_fall": -1.0, "old_money_weekend": 0.0}
    html = _blend_report_html([r])
    assert "pool 4" in html
    assert "FELL BACK" in html, "the state a reviewer cannot otherwise distinguish from a lane read"
    assert "rugged_casual_fall=-1.00" in html, "the taste term that decided the order must be legible"

    # ...and the new markup must not break the parser every report on disk goes through.
    parsed = _parse_report(html)
    assert len(parsed[0]["items"]) == 2


def test_a_selection_produced_zero_look_drop_is_not_silent():
    """R3 Pass F (defect N6): `looks_note` fires only when the look FILE is empty, so a drop that
    selected candidates and then served none read exactly like a standalone-only configuration."""
    from mart_mcp.server import _blend_report_html

    r = _report_result()
    r["looks"], r["looks_included"] = [], 0
    r["look_selection"] = {"pool_size": 4, "candidates": ["streetwear_everyday"], "fell_back": False}
    assert "SERVED NO LOOK" in _blend_report_html([r])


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
    # R3 Pass F (item 5): a POSITIVE lane score boosts a look over a higher-coherence one.
    looks = [_look_entry("rugged_casual_fall", 0.9, ["A1"]), _look_entry("old_money_weekend", 0.5, ["B1"])]
    base = assemble_blend(looks, [], looks_count=1, standalone_count=0)
    assert base["looks"][0]["look_id"] == "rugged_casual_fall"  # neutral -> coherence wins
    out = assemble_blend(looks, [], looks_count=1, standalone_count=0, tag_scores={"prep": 5.0})
    assert out["looks"][0]["look_id"] == "old_money_weekend"


def test_assemble_blend_sinks_away_looks():
    # R3 Pass F (item 5): a NEGATIVE lane score sinks a look even at higher coherence.
    looks = [_look_entry("streetwear_everyday", 0.9, ["A1"]), _look_entry("old_money_weekend", 0.5, ["B1"])]
    out = assemble_blend(looks, [], looks_count=1, standalone_count=0, tag_scores={"streetwear": -5.0})
    assert out["looks"][0]["look_id"] == "old_money_weekend"


# ---------------------------------------------------------------------------
# R3 Pass F — the look taste key. Magnitude, colour, the quality floor, and G9.
# ---------------------------------------------------------------------------


def test_the_look_key_reads_magnitude_not_the_presence_of_a_key():
    """The Pass F Step 0 finding: the legacy `away` list stored PRESENCE, so a -3, a -5 and a -10
    on the same tag were indistinguishable to look selection — a dial-down could not be told from
    an elimination. The score channel carries the magnitude, so the ordering must respond to it."""
    looks = [_look_entry("streetwear_everyday", 0.90, ["A1"]), _look_entry("old_money_weekend", 0.55, ["B1"])]

    def lead(score):
        out = assemble_blend(looks, [], looks_count=1, standalone_count=0, tag_scores={"streetwear": score})
        return out["looks"][0]["look_id"]

    # -1 (one card tap) is worth 0.2 — it must NOT overturn a 0.35 coherence gap.
    assert lead(-1.0) == "streetwear_everyday"
    # -5 (a spoken hard direction) is worth 1.0 — the whole coherence range. It sinks.
    assert lead(-5.0) == "old_money_weekend"


def test_a_colour_term_cannot_sink_a_look():
    """R3 Pass F (item 8, defect N2). The old bucket matched free text INCLUDING the look's
    `palette`, so `away=['navy']` sank Old-Money Weekend and Minimalist Smart-Casual — a colour
    word deciding a taste question, on a path where the prompt side deliberately keeps the two
    axes separate (#173).

    Both halves in one test, per CD: colour moves nothing, taste still moves everything."""
    looks = [
        _look_entry("old_money_weekend", 0.9, ["A1"], palette="muted neutrals — oatmeal, cream, navy anchor"),
        _look_entry("streetwear_everyday", 0.5, ["B1"], palette="washed tonal neutrals — faded black, grey"),
    ]
    base = [le["look_id"] for le in assemble_blend(looks, [], looks_count=2, standalone_count=0)["looks"]]

    # 'navy' is not a brand-graph taste direction, so it cannot key a tag score at all — the order
    # is byte-identical to the no-signal case.
    navy = assemble_blend(looks, [], looks_count=2, standalone_count=0, tag_scores={"navy": -10.0})
    assert [le["look_id"] for le in navy["looks"]] == base
    assert all(v == 0.0 for v in navy["look_buckets"].values()), "a colour term must carry no taste weight"

    # ...while a real taste direction still moves the feed.
    away = assemble_blend(looks, [], looks_count=2, standalone_count=0, tag_scores={"streetwear": -5.0})
    assert away["look_buckets"]["streetwear_everyday"] < 0
    assert away["looks"][-1]["look_id"] == "streetwear_everyday"


def test_lane_contribution_is_max_magnitude_never_a_sum():
    """G8, ratified and carried in: a look carrying two tags must not sink twice as hard as a
    one-tag look on the same signal. Summing ranks on BREADTH."""
    looks = [_look_entry("rugged_casual_fall", 0.5, ["A1"])]  # tags: outdoor + workwear
    out = assemble_blend(looks, [], looks_count=1, standalone_count=0, tag_scores={"outdoor": -5.0, "workwear": -5.0})
    assert out["look_buckets"]["rugged_casual_fall"] == -1.0  # not -2.0


def test_an_incomplete_look_is_withheld_rather_than_sunk():
    """AMENDED — the floor this pinned got STRONGER, not weaker.

    R3 Pass F (item 5) made an incomplete look un-liftable: `_look_taste_score` clamps
    `complete is False` to `min(taste, 0.0)`, so a lane match could not raise it above a whole
    look. That is a SINK, and a sink only works when there is somewhere to sink to. Production used
    to resolve a spare candidate, so the broken look had a runner-up to lose its slot to; selection
    now resolves exactly what it ships, and with two candidates for two slots a sunk look still
    ships — just last.

    So the check is explicit: a look whose required roles did not all resolve is withheld. A
    half-empty look is a visibly broken artifact, and one fewer card beats one broken card — the
    same M1 ship-short reasoning `_serve_nothing` applies to the whole strip."""
    broken = _look_entry("streetwear_everyday", 0.62, ["A1"], complete=False)
    whole = _look_entry("old_money_weekend", 0.80, ["B1", "B2"])

    # Even at looks_count=2, with a +10 lane match on exactly the broken look, it does not ship.
    out = assemble_blend([broken, whole], [], looks_count=2, standalone_count=0, tag_scores={"streetwear": 10.0})
    assert [le["look_id"] for le in out["looks"]] == ["old_money_weekend"]
    assert "streetwear_everyday" not in out["look_buckets"], "withheld before scoring, not scored and sunk"

    # A look that never declares completeness (a direct caller building entries by hand) is NOT
    # treated as incomplete — only an explicit False withholds.
    unknown = _look_entry("minimalist_smart_casual", 0.5, ["C1"])
    unknown.pop("complete", None)
    kept = assemble_blend([unknown], [], looks_count=1, standalone_count=0)
    assert [le["look_id"] for le in kept["looks"]] == ["minimalist_smart_casual"]


def test_the_positive_contribution_is_capped():
    """An unbounded positive is what let one scored brand take 4 of 7 standalone slots in Pass E.
    A +10 must not buy more than half the quality range."""
    out = assemble_blend(
        [_look_entry("old_money_weekend", 0.5, ["A1"])],
        [],
        looks_count=1,
        standalone_count=0,
        tag_scores={"classic": 10.0},
    )
    assert out["look_buckets"]["old_money_weekend"] == 0.5


def test_an_eliminated_lane_still_ships_when_it_is_the_only_candidate(monkeypatch):
    """G9 and R1, ratified: tags DEMOTE and never drop, and looks_count is a ceiling — the sort
    reorders, it never filters. A user with one candidate still gets it, by default.

    "By default" is now PINNED rather than assumed. This asserted the flag-OFF behaviour while
    relying on the flag happening to be off, so it broke the moment a developer legitimately set
    EURA_MART_LOOK_SERVE_NOTHING in their .env — which is what the flag exists to let them do. Its
    partner directly below pins the flag ON; the pair is only meaningful if both ends are explicit."""
    import utils.config as _config

    monkeypatch.setattr(_config, "EURA_MART_LOOK_SERVE_NOTHING", False, raising=False)
    looks = [_look_entry("streetwear_everyday", 0.9, ["A1"])]
    out = assemble_blend(looks, [], looks_count=1, standalone_count=0, tag_scores={"streetwear": -10.0})
    assert [le["look_id"] for le in out["looks"]] == ["streetwear_everyday"]


def test_serve_nothing_honours_an_elimination_when_the_flag_is_on(monkeypatch):
    """R3 Pass F (item 5b), the other side of the test above. Under G9 the sort alone can never
    honour "stop showing me workwear" for a user whose only candidate IS workwear. Flag-gated and
    default OFF because a look-less drop is a product call, not an engineering one."""
    import utils.config as _config

    looks = [_look_entry("streetwear_everyday", 0.9, ["A1"]), _look_entry("old_money_weekend", 0.8, ["B1"])]

    monkeypatch.setattr(_config, "EURA_MART_LOOK_SERVE_NOTHING", True, raising=False)
    both_gone = assemble_blend(
        looks, [], looks_count=2, standalone_count=0, tag_scores={"streetwear": -10.0, "classic": -10.0, "prep": -10.0}
    )
    assert both_gone["looks"] == [], "every candidate eliminated -> lead with no look (M1 ship-short)"

    # ONE acceptable look is enough to keep leading with a look.
    one_ok = assemble_blend(looks, [], looks_count=2, standalone_count=0, tag_scores={"streetwear": -10.0})
    assert [le["look_id"] for le in one_ok["looks"]] == ["old_money_weekend", "streetwear_everyday"]

    # ...and with the flag explicitly OFF the eliminated look still ships. The DEFAULT is now ON —
    # see the floor test below for why — so this arm pins the override, not the default.
    monkeypatch.setattr(_config, "EURA_MART_LOOK_SERVE_NOTHING", False, raising=False)
    assert assemble_blend(
        looks, [], looks_count=2, standalone_count=0, tag_scores={"streetwear": -10.0, "classic": -10.0, "prep": -10.0}
    )["looks"], "the env override must still be able to turn the floor back off"


def test_the_floor_withholds_the_strip_when_no_look_fits_and_the_grid_is_untouched():
    """THE BAR THAT REPLACES THE MEMBERSHIP GATE, and the reason the floor's default flipped on.

    Selection used to filter to looks that MATCHED, which meant an off-lane look could not be
    served because it was never a candidate. Selection is a pool-wide ranking now — that is the fix
    for a slot going unfilled because nothing was eligible for it — so with only four authored
    looks a user outside all four lanes would be handed a wrong one every drop unless something
    else stops it. `_serve_nothing` is that something: every candidate at or below 0.0 -> no strip.

    The second half is what makes withholding cheap, and it is the whole point of decoupling the
    halves: the GRID IS UNAFFECTED. Withholding a look now costs one editorial card, not a thin
    drop, which was the stated reason this flag sat off pending sign-off."""
    looks = [_look_entry("old_money_weekend", 0.9, ["B1"]), _look_entry("streetwear_everyday", 0.8, ["A1"])]
    items = [_item_entry(f"i{i}", 0.9 - i / 100) for i in range(8)]

    # A resolved lane (`cold_tags`) that no authored look carries: every candidate scores 0.0.
    out = assemble_blend(looks, items, looks_count=2, standalone_count=8, cold_tags=["technical"], max_per_garment=0)
    assert out["looks"] == [], "no look fits the lane -> no strip, rather than a wrong strip"
    assert out["standalone_included"] == 8, "the grid fills regardless — the halves are independent"

    # A lane ONE of them carries: the strip comes back, and the grid is identical either way.
    fits = assemble_blend(looks, items, looks_count=2, standalone_count=8, cold_tags=["classic"], max_per_garment=0)
    assert fits["looks"][0]["look_id"] == "old_money_weekend"
    assert fits["standalone_included"] == 8


def test_cold_start_ordering_is_user_dependent():
    """PROBLEM 15(a). At cold start the score ledger is EMPTY by construction, so no amount of
    ledger work reaches a first drop: ordering collapsed to `set_coherence`, which is the mean of
    a look's own coverage, palette and budget fit and takes the user as no input at all. Every
    persona got the same order, and Rugged-Casual Fall led because it grades well and sits first
    in the file.

    The cold term scores the user's resolved tags against the look's own tags — available at first
    drop, because it needs no history."""
    looks = [_look_entry("rugged_casual_fall", 0.90, ["A1"]), _look_entry("minimalist_smart_casual", 0.80, ["B1"])]
    cold = assemble_blend(looks, [], looks_count=2, standalone_count=0)
    assert [le["look_id"] for le in cold["looks"]] == ["rugged_casual_fall", "minimalist_smart_casual"]

    minimal = assemble_blend(looks, [], looks_count=2, standalone_count=0, cold_tags=["minimalist"])
    assert minimal["looks"][0]["look_id"] == "minimalist_smart_casual", "a first drop must read the user's lane"

    # A partial overlap is worth less than a whole one: rugged_casual_fall carries TWO tags, so
    # matching one of them is half a lane, and it must not beat an exact single-tag match.
    partial = assemble_blend(looks, [], looks_count=2, standalone_count=0, cold_tags=["workwear", "minimalist"])
    assert partial["look_buckets"]["minimalist_smart_casual"] > partial["look_buckets"]["rugged_casual_fall"]


def test_the_taste_score_reaches_the_sort_even_when_look_ids_collide():
    """The score must be carried POSITIONALLY, not looked up by look_id.

    Keying the sort on a {look_id: score} dict collapses two entries that share an id — or two that
    carry none — so both sort on whichever was computed last. Measured before the fix: an
    eliminated look at -10 read as 0.0 and led the feed. Reachable from
    `blended_feed(look_ids=[x, x])`, from a hand-edited set file (look_id uniqueness is enforced
    nowhere), and from any caller building entries without an id.

    A silent zero in the mechanism this pass exists to make trustworthy is the whole failure class
    the pass was opened on."""
    for lid in ("dup", None):
        sunk = _look_entry(lid, 0.9, ["A1"])
        sunk["taste_tags"] = ["streetwear"]
        other = _look_entry(lid, 0.2, ["B1"])
        other["taste_tags"] = ["minimalist"]
        out = assemble_blend([sunk, other], [], looks_count=2, standalone_count=0, tag_scores={"streetwear": -10.0})
        order = [le["set_coherence"] for le in out["looks"]]
        assert order == [0.2, 0.9], f"look_id={lid!r}: the eliminated look must still sink, id or no id"


def test_an_untagged_look_carries_no_lane_signal_rather_than_a_wrong_one():
    """Every look entry written before Pass F, and every ad-hoc Look built without tags, arrives
    here with `taste_tags` absent. It must score exactly 0.0 — neither lifted nor sunk — so a
    persisted pre-Pass-F feed and a mock entry both order on quality alone, as they did before."""
    bare = _look_entry("rugged_casual_fall", 0.5, ["A1"])
    bare["taste_tags"] = []
    out = assemble_blend(
        [bare], [], looks_count=1, standalone_count=0, tag_scores={"workwear": -10.0}, cold_tags=["workwear"]
    )
    assert out["look_buckets"]["rugged_casual_fall"] == 0.0


def test_quality_falls_back_to_set_score_when_the_grader_did_not_run():
    """grade_looks=False is a live configuration — the offline factory path uses it — so
    `set_coherence` is None and `set_score` (mean role score) is the quality term. If that fallback
    broke, ungraded runs would order on taste alone and every offline measurement would move."""
    hi = _look_entry("old_money_weekend", 0.9, ["A1"])
    lo = _look_entry("streetwear_everyday", 0.2, ["B1"])
    for le in (hi, lo):
        le["set_coherence"] = None  # grader off; set_score survives
    out = assemble_blend([lo, hi], [], looks_count=2, standalone_count=0)
    assert [le["look_id"] for le in out["looks"]] == ["old_money_weekend", "streetwear_everyday"]

    # ...and taste still moves it, which proves quality is being READ, not defaulted to 0.
    sunk = assemble_blend([lo, hi], [], looks_count=2, standalone_count=0, tag_scores={"classic": -5.0})
    assert sunk["looks"][0]["look_id"] == "streetwear_everyday"


def test_an_ungraded_look_sorts_by_taste_not_behind_every_graded_look():
    """R3 Pass F (item 5): the old key led with `set_coherence is None`, so grade-PRESENCE
    outranked taste entirely. Under a summed key an absent score reads as 0.0. Mixed-None does not
    occur in production (grade_looks is on or off for a whole build, and set_score is always
    emitted) — pinned rather than argued."""
    graded = _look_entry("old_money_weekend", 0.30, ["A1"])
    ungraded = _look_entry("streetwear_everyday", 0.30, ["B1"])
    ungraded["set_coherence"] = ungraded["set_score"] = None
    out = assemble_blend([graded, ungraded], [], looks_count=2, standalone_count=0, tag_scores={"streetwear": 5.0})
    assert out["looks"][0]["look_id"] == "streetwear_everyday"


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
    Every OTHER category names one family, which is what makes the fallback safe there.

    UPDATED (Phase I, C4): the titles below are chosen so the CATEGORY fallback is what is being
    tested. `ring`, `chain`, `necklace` and `bracelet` were absent from `garment_vocab` entirely
    -- `has_garment_noun("a chain")` returned False -- which is how a jumper named Watch carded
    for `watch` and why I1 could not see the jewellery Marcus's labels ask for on three of four
    frames. Now that they resolve, "Signet Ring" gets its key FROM THE TITLE, before the
    category fallback is reached, and that is strictly better than this test's own argument
    asks for: `ring` names one family, so it caps rings against rings.
    "Gold Pendant" and "Cufflinks" keep the original assertion honest -- jewellery titles with
    no resolvable garment noun, where the multi-family `jewelry` category is genuinely all the
    fallback would have to go on."""
    assert _prod_item_entry({"title": "Leather Wallet", "category": "accessories"})["garment"] == ""
    assert _prod_item_entry({"title": "Gold Pendant", "category": "jewelry"})["garment"] == ""
    assert _prod_item_entry({"title": "Cufflinks", "category": "jewelry"})["garment"] == ""
    # ...while a title that DOES name one family carries the cap, from the title.
    assert _prod_item_entry({"title": "Signet Ring", "category": "jewelry"})["garment"] == "ring"
    # ...and the single-family categories still carry it from the category.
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
    # role_composition=False ISOLATES THE GARMENT CAP, which is what this test is about.
    # Since board id 15 the bottom cap ships default-on and `chinos` and `trousers` are both
    # bottoms, so without this the drop would be capped by composition and the garment cap
    # under test would never be reached. Two rules, one assertion, is not a test.
    uncapped = assemble_blend([], items, looks_count=0, standalone_count=3, role_composition=False)
    assert len(uncapped["items"]) == 2  # today's behavior — the bug

    capped = assemble_blend([], items, looks_count=0, standalone_count=3, max_per_garment=1, role_composition=False)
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


# ---------------------------------------------------------------------------
# R3 Pass F — the seams, exercised through build_blended_feed rather than the
# pure blend. These are the paths where a wiring mistake reads as a clean zero.
# ---------------------------------------------------------------------------


def _pass_f_feed(profile, looks, **kw):
    return asyncio.run(
        build_blended_feed(
            profile,
            looks,
            looks_count=kw.pop("looks_count", 2),
            standalone_count=1,
            config="raw_serpapi",
            look_config="raw_serpapi",
            with_taste=False,
            grade_looks=False,
            resolve_links=False,
            use_vision=False,
            search_fn=_query_search,
            need_completer=_fake_completer(_NEEDS_PAYLOAD),
            **kw,
        )
    )


def test_gender_filters_before_the_candidate_cap():
    """R3 Pass F (item 4, defect N5). The gender filter used to run AFTER taste selection, so the
    candidate cap could consume looks of the wrong gender before the filter ever saw them.

    Inert on the four shipped all-mens looks, which is why it survived — so this pins it on a
    MIXED pool, where it is not inert. Five womens looks lead the list; under the old ordering the
    fallback cap (4) would fill entirely from them and the mens user would end up with ZERO looks
    from a pool that contains two he can wear."""
    pool = [_look(f"w_{i}", lane="womens lane", tags=["classic"], gender="women") for i in range(5)]
    pool += [_look("m_a", tags=["outdoor"]), _look("m_b", tags=["workwear"])]

    blend = _pass_f_feed({"gender": "men", "taste_identity": "nothing that matches"}, pool)
    assert blend["look_selection"]["pool_size"] == 2, "the selector must see the MENS pool, post-filter"
    assert [le["look_id"] for le in blend["looks"]] == ["m_a", "m_b"]
    assert blend["looks_included"] == 2, "a mens user must not be starved by womens looks eating the cap"


def test_the_selection_trace_and_the_taste_term_survive_a_real_build():
    """The carry path end to end. Both quantities are computed deep inside the blend and have to
    reach the result dict the report renders from — a counter that dies on the way is
    indistinguishable from a mechanism that never fired, which is the trap this pass was opened on
    and has now hit six times."""
    looks = [_look("rugged_casual_fall", tags=["outdoor", "workwear"]), _look("mini", tags=["minimalist"])]
    # Tags that touch BOTH looks, so both survive selection and the ORDERING is what is on trial.
    profile = {
        "gender": "men",
        "taste_identity": "unmatchable phrasing",
        "resolved_taste_tags": ["minimalist", "workwear"],
    }
    blend = _pass_f_feed(profile, looks)
    trace = blend["look_selection"]
    assert trace["pool_size"] == 2
    assert trace["tier1_matched"] == ["rugged_casual_fall", "mini"], "resolved tags must reach selection"
    assert trace["fell_back"] is False
    # The cold-start term, as a fraction of each look's OWN lane: `mini` is a 1-of-1 match and
    # `rugged_casual_fall` a 1-of-2, so being the user's lane outranks merely touching it — and it
    # does so on a FIRST drop, with an empty ledger, which is the whole of Problem 15(a).
    assert blend["look_buckets"]["mini"] == 0.5
    assert blend["look_buckets"]["rugged_casual_fall"] == 0.25
    assert blend["looks"][0]["look_id"] == "mini"


def test_a_warm_ledger_sinks_a_look_through_the_full_build():
    """The Marcus wk4 case, end to end: "less rugged workwear" resolves to {outdoor, workwear} at
    -5, and the rugged look must sink. Before Pass F this exact signal moved NO look — the away
    term never matched the lane text and the tags reached nothing."""
    looks = [_look("rugged_casual_fall", tags=["outdoor", "workwear"]), _look("mini", tags=["minimalist"])]
    profile = {
        "gender": "men",
        "taste_identity": "unmatchable phrasing",
        "mart_scores": {"brand": {}, "tag": {"outdoor": -5.0, "workwear": -5.0}},
    }
    blend = _pass_f_feed(profile, looks)
    assert blend["look_buckets"]["rugged_casual_fall"] == -1.0  # max-magnitude, not summed to -2.0
    assert blend["looks"][0]["look_id"] == "mini", "the demoted lane must not lead"


# --- board 42: widening the need set when the caps empty a slot ---------------------
#
# Both branches of the k rule are exercised here rather than in a fixture, because both are
# reachable on the two personas we already run: Richard is short by 1 (widens), Marcus by 4
# (ceiling). The counting completer is the point of the ceiling test — "did not widen" has to
# mean "spent no need-gen call", not just "reported ceiling_hit".


def _counting_completer(content):
    calls = []

    async def _fn(prompt):
        calls.append(prompt)
        return content

    _fn.calls = calls
    return _fn


def _widen_blend(standalone_count, **kw):
    completer = _counting_completer(_NEEDS_PAYLOAD)
    blend = asyncio.run(
        build_blended_feed(
            _PROFILE,
            [],
            looks_count=0,
            standalone_count=standalone_count,
            config="raw_serpapi",
            with_taste=False,
            grade_looks=False,
            resolve_links=False,
            use_vision=False,
            search_fn=_query_search,
            need_completer=completer,
            **kw,
        )
    )
    return blend, completer


def _widening(blend):
    return (blend.get("standalone_meta") or {}).get("need_widening") or {}


def _hold_aware_completer():
    """A completer that HONOURS hold_categories, the way the real generator does.

    The plain fixture completer returns the same three needs for every prompt, so a widened call
    came back in categories the drop had already used and the garment cap correctly refused them —
    which is how `assert admitted >= 0` passed while the feed never actually grew. Reading the
    HOLD THE SHAPE instruction back out of the prompt is what makes the admitted assertion mean
    anything."""
    calls = []

    async def _fn(prompt):
        calls.append(prompt)
        marker = "one object each: "
        if marker in prompt:
            tail = prompt.split(marker, 1)[1].split(".", 1)[0]
            cats = [c.strip() for c in tail.split(",") if c.strip()]
            return json.dumps(
                [
                    {
                        "category": c,
                        "query": f"{c} piece",
                        "intent": "open",
                        "origin": "gap",
                        "rationale": "widened",
                    }
                    for c in cats
                ]
            )
        return _NEEDS_PAYLOAD

    _fn.calls = calls
    return _fn


def test_widen_fires_within_the_cap_and_fills_from_a_different_need():
    """Short by 1 or 2 -> a second need-gen + retrieval, and the candidates arrive as RESERVES
    so they fill the empty slot rather than displacing a primary pick."""
    blend, completer = _widen_blend(4)
    w = _widening(blend)
    assert w, "a short feed must report what it did about it"
    assert w["shortfall"] <= WIDEN_MAX_K and not w.get("ceiling_hit")
    assert len(completer.calls) == 2, "widening spends exactly one extra need-gen call"
    assert w["categories"], "widening must name the categories it asked for"
    # It asks for categories this drop did NOT already use — asking again for a saturated garment
    # returns the thing the cap just refused.
    used = {str(it.get("category") or "").lower() for it in blend["items"]}
    assert not (set(w["categories"]) & used)
    assert "still_short" in w


def test_widen_clamps_above_the_ceiling_instead_of_refusing():
    """Short by 3+ -> widen by `k_max` anyway. AMENDED: this used to assert the opposite.

    The ceiling used to VETO — `shortfall > WIDEN_MAX_K` skipped widening entirely — which
    inverted the mechanism: the further short a drop was, the less the system tried. On the prod
    config every short drop sat at shortfall=5 and reported `ceiling_hit` having widened by
    nothing, so the repair path was dark in exactly the population it exists for.

    `k_max` bounds the COST of one widening pass, and a bound on cost is a clamp, not a veto. So
    the pass runs, asks for `min(shortfall, k_max)` categories, and says it was bounded via
    `capped_at`. Shipping short is still the honest terminal state — `still_short` reports it."""
    blend, completer = _widen_blend(9)
    w = _widening(blend)
    assert "ceiling_hit" not in w, "the ceiling clamps; it no longer refuses"
    assert w["shortfall"] > WIDEN_MAX_K and w["k_max"] == WIDEN_MAX_K
    assert w["capped_at"] == WIDEN_MAX_K, "bounded to k_max, and it says so"
    assert len(w["categories"]) <= WIDEN_MAX_K, "the clamp bounds the cost of the pass"
    assert len(completer.calls) == 2, "the pass runs, so it spends exactly one extra need-gen call"
    assert "candidates" in w, "the widening actually ran"
    # A shortfall bigger than the ceiling cannot be closed in one pass — that is the point of the
    # bound — so the drop still ships short and `still_short` is what carries that.
    assert w["still_short"] > 0
    assert blend["thin"] is True


def test_widen_off_is_the_old_behaviour():
    """`widen=False` keeps the ship-short semantics direct callers pin — no key, no extra call."""
    blend, completer = _widen_blend(4, widen=False)
    assert not _widening(blend)
    assert len(completer.calls) == 1


def test_no_shortfall_reports_no_widening_block():
    """The block is sparse: its presence means the feed came up short. A full feed says nothing."""
    blend, _ = _widen_blend(1)
    assert blend["size"] == blend["target_size"]
    assert not _widening(blend)


def test_widen_actually_admits_and_the_feed_grows():
    """The assertion the first version of this suite was missing. `admitted >= 0` passes whether
    the widening fills a slot or achieves nothing at all — it is a shape check wearing a test's
    clothes, and it is why "candidates 1, admitted 0" never surfaced. This pins the outcome: a
    widened candidate is ADMITTED and the feed is bigger than it was without widening."""
    completer = _hold_aware_completer()
    kw = dict(
        looks_count=0,
        standalone_count=4,
        config="raw_serpapi",
        with_taste=False,
        grade_looks=False,
        resolve_links=False,
        use_vision=False,
        search_fn=_query_search,
        need_completer=completer,
    )
    widened = asyncio.run(build_blended_feed(_PROFILE, [], **kw))
    plain = asyncio.run(build_blended_feed(_PROFILE, [], widen=False, **kw))

    w = _widening(widened)
    assert w["candidates"] >= 1
    assert w["admitted"] >= 1, f"widening produced candidates but admitted none: {w}"
    assert widened["size"] > plain["size"], "widening must actually grow the feed"
    assert w["still_short"] < w["shortfall"]


def test_the_widening_block_reaches_the_rendered_report():
    """Board 47. The defect this suite MISSED: all four original tests asserted the dict, the
    report renders from an explicit key list, and the feature shipped invisible in the only
    artifact anyone reads. Emitting is not the same as printing, so assert on the render.

    Named `need_widening` and not `widening` on purpose — standalone_meta["catalog"]["widening"]
    already renders on this same line and counts the retriever's per-need QUERY widening. The
    substring check below would pass against the wrong mechanism if these shared a name."""
    from mart_mcp.server import _short_line

    blend, _ = _widen_blend(9)  # over-ceiling case — the cheapest shortfall to construct
    assert _widening(blend)["capped_at"] == WIDEN_MAX_K
    line = _short_line(blend)
    assert "need_widening {" in line
    # AMENDED with the ceiling's veto->clamp change: `capped_at` is the key that now carries
    # "this pass was bounded", where `ceiling_hit` used to carry "this pass did not run".
    assert "capped_at" in line
    # A full feed emits nothing, so it must print nothing.
    full, _ = _widen_blend(1)
    assert "need_widening" not in _short_line(full)


def test_saturated_sees_look_garments_so_the_chooser_picks_a_free_category():
    """Board 51. The bug the shared helper closes, pinned end to end on the OUTCOME.

    Richard's drop widened into knitwear while BOTH his looks carried a sweater: the chooser read
    `garment`, which is stamped on the standalone side only, so it walked the look items and
    extracted nothing from them. Every stage worked and the feed did not grow.

    The look here carries garment-bearing titles and no `garment` key — exactly the role-dict shape
    that made the raw-field read look correct. Revert `_saturated_garments` to `it.get("garment")`
    and this fails: the look's sweater leaves `saturated`, the chooser asks for knitwear, the cap
    refuses it, and `admitted` drops to 0."""
    completer = _hold_aware_completer()
    kw = dict(
        looks_count=1,
        standalone_count=4,  # tuned so the caps leave exactly one slot for the widening to fill
        config="raw_serpapi",
        with_taste=False,
        grade_looks=False,
        resolve_links=False,
        use_vision=False,
        search_fn=_query_search,
        need_completer=completer,
    )
    blend = asyncio.run(build_blended_feed(_PROFILE, [_look("lk_knit")], **kw))
    plain = asyncio.run(build_blended_feed(_PROFILE, [_look("lk_knit")], widen=False, **kw))

    w = _widening(blend)
    assert w, "the fixture must actually produce a shortfall, or this test proves nothing"

    # 1. The look's garments reach the saturation set — the thing that was broken.
    look_garments = {_garment_key(it) for le in blend["looks"] for it in le.get("items", [])}
    look_garments.discard("")
    assert look_garments, "fixture look must carry at least one keyable garment"
    missing = look_garments - set(w["saturated_garments"])
    assert not missing, f"look garments missing from saturated_garments: {missing}"
    # Board 57 ruling 3: the key names the vocabulary it reports in. `categories` beside it reports
    # category nouns; these are garment keys, and the bare `saturated` said which was which nowhere.
    assert "saturated" not in w

    # 2. So the chooser asks for something the LOOK has not already placed.
    assert not (set(w["categories"]) & look_garments)

    # 3. And the outcome, which is the only assertion that really matters: it fills.
    assert w["admitted"] >= 1, f"widening produced candidates but admitted none: {w}"
    assert blend["size"] > plain["size"], "widening must actually grow the feed"
    assert w["still_short"] == 0


# --- board 57: the chooser sees the look half of the feed ---------------------------
#
# Ruling 1, option A. Deliberately PARTIAL — it closes the 12 category tokens the chooser's
# vocabulary shares with the brand-graph vocabulary looks are validated against. See the comment
# at the union site in `_widen_categories` for the 11+6 it does not close and why that was ruled.


def _tee_look(look_id="lk_tee"):
    """A look whose top role is `tees` — a token in the SHARED 12, and the one the chooser picks
    first when it cannot see the looks.

    That is what makes the test below non-vacuous. `_widen_categories` walks `_CATEGORY_TERMS` in
    order and takes the first free category; the fixture's needs use outerwear / accessories /
    knitwear, so `tees` leads the free list. Put a tee in the LOOK and the two behaviours separate
    cleanly: reading `blend["items"]` alone still picks tees (the look is invisible), the generator
    returns a tee, and the garment cap refuses it on arrival."""
    return Look.from_dict(
        {
            "look_id": look_id,
            "name": look_id,
            "taste_lane": "rugged-casual",
            "taste_tags": ["outdoor", "workwear"],
            "gender": "men",
            "palette": "earthy warm",
            "roles": [
                {"slot": "base", "canonical_category": "tees", "descriptor": "heavyweight tee", "required": True},
                {"slot": "feet", "canonical_category": "boots", "descriptor": "moc-toe boots", "required": True},
            ],
        }
    )


def _tee_look_kw(completer):
    return dict(
        looks_count=1,
        standalone_count=4,  # tuned so the caps leave a slot for the widening to fill
        config="raw_serpapi",
        with_taste=False,
        grade_looks=False,
        resolve_links=False,
        use_vision=False,
        search_fn=_query_search,
        need_completer=completer,
    )


def test_widen_may_ask_for_a_category_the_looks_placed():
    """AMENDED — the reverse of board 57 ruling 1, for the reason that ruling rested on.

    Board 57 unioned the looks' categories into `used` because the look SEEDED the garment cap, so
    a widened need in a category the look had covered was refused on arrival (Richard's
    `candidates 1, admitted 0`). The look no longer seeds any family cap, so that refusal cannot
    happen — and keeping the union would cost the opposite mistake: the chooser would skip a
    genuinely free category because a look happened to carry it, and spend the pass on a worse one.

    The outcome assertions are unchanged and are the ones that matter: the widened candidate is
    admitted and the feed grows."""
    completer = _hold_aware_completer()
    kw = _tee_look_kw(completer)
    blend = asyncio.run(build_blended_feed(_PROFILE, [_tee_look()], **kw))
    plain = asyncio.run(build_blended_feed(_PROFILE, [_tee_look()], widen=False, **kw))

    w = _widening(blend)
    assert w, "the fixture must actually produce a shortfall, or this test proves nothing"

    look_cats = {(it.get("category") or "").strip().lower() for le in blend["looks"] for it in le.get("items", [])}
    assert "tees" in look_cats, "fixture look must place a tee, or the reversal is not exercised"

    # The outcome, which is the assertion that matters: the widened candidate is admitted and the
    # feed is strictly larger than the same drop with widening off. A category the look carries is
    # now allowed in the ask, and it is admitted rather than refused — which is the whole reversal.
    assert w["admitted"] >= 1, f"widening produced candidates but admitted none: {w}"
    assert blend["size"] > plain["size"], "widening must actually grow the feed"
    assert w["refused_by"] == {}, "the look no longer refuses anything the widening brings back"


def test_a_reserve_refused_by_the_garment_cap_is_counted():
    """Board 57 ruling 2. The main pass counts its garment-cap losses as `garment_cap`; a RESERVE
    refused by the same cap was counted nowhere, which is why `admitted 0` shipped with no reason
    beside it. Same fixture as `test_backfill_will_not_promote_a_same_garment_reserve` — that one
    pins the refusal, this one pins that the refusal is now VISIBLE.

    Widened candidates tally under their own key: "did the refill pool lose a slot" and "did the
    extra need-gen call buy anything" are two questions, and one name over two questions is the
    seam this thread has opened four times already."""
    items = [
        _g_item("A&F Merino Crew Sweater", 0.95, "A&F", "n1", "knitwear"),
        _g_item("Banana Republic Merino Crew Sweater", 0.93, "Banana Republic", "n2", "knitwear"),
    ]
    same = [_g_item("Uniqlo Lambswool Sweater", 0.90, "Uniqlo", "n2", "knitwear", rank=1)]
    out = assemble_blend([], items, looks_count=0, standalone_count=3, reserves=same, backfill=True, max_per_garment=1)
    assert out["backfilled"] == {}, "the reserve must still be refused — the cap is not relaxed"
    assert out["short_reasons"]["reserve_garment_cap"] == 1

    # A widened reserve is the same refusal under a different name, and the counter must not merge
    # them. `_widened` is the marker `build_blended_feed` stamps on its widened candidates.
    widened = [dict(same[0], _widened=True)]
    out = assemble_blend(
        [], items, looks_count=0, standalone_count=3, reserves=widened, backfill=True, max_per_garment=1
    )
    assert out["short_reasons"]["widened_garment_cap"] == 1
    assert "reserve_garment_cap" not in out["short_reasons"]

    # Sparse, like every other reason on that line: an admitted reserve reports no refusal at all.
    other = [_g_item("Taylor Stitch Chore Jacket", 0.90, "Taylor Stitch", "n2", "outerwear", rank=1)]
    out = assemble_blend([], items, looks_count=0, standalone_count=3, reserves=other, backfill=True, max_per_garment=1)
    assert out["backfilled"] == {"reserve": 1}
    assert not {"reserve_garment_cap", "widened_garment_cap"} & set(out["short_reasons"])


def test_the_reserve_refusal_counter_reaches_the_rendered_report():
    """Board 57 ruling 2 is about a REPORT LINE, so assert on the render, not the dict — the same
    lesson as `test_the_widening_block_reaches_the_rendered_report` (the widening shipped invisible
    for four tests' worth of dict assertions).

    The widened count prints on the `need_widening` line and NOT under `short {...}`: it is popped
    out of `short_reasons` rather than copied, so one number never appears under two names."""
    from mart_mcp.server import _short_line

    blend = asyncio.run(build_blended_feed(_PROFILE, [_tee_look()], **_tee_look_kw(_hold_aware_completer())))
    line = _short_line(blend)
    assert "refused_by" in line
    assert "widened_garment_cap" not in line
    assert "saturated_garments" in line and "saturated {" not in line


# --- board 61 ruling 2: the six-door instrument ---------------------------------------------
#
# `_admit` has six ways to refuse and board 57 instrumented one. Two consecutive drops then asked
# questions the report could not answer — what refused Richard's widened chino (the garment cap was
# ruled out and the real cause was never found), and which door admitted two near-identical belts.


def _door_item(title, brand, need, category, *, rank=0, **extra):
    return {**_g_item(title, 0.9, brand, need, category, rank=rank), **extra}


def test_every_refusal_door_names_itself():
    """One reserve per door, each refused for a different reason, each counted under its own name.

    Built as a table rather than six tests because the POINT is coverage of the whole surface: a
    door added later without a counter is exactly the defect this instrument exists to close, and a
    table makes the omission visible as a missing row."""
    chosen_seed = [_door_item("Taken Sweater", "A&F", "n1", "knitwear")]

    cases = [
        # (label, reserves, assemble kwargs, expected key)
        (
            "no_repeat",
            [_door_item("Windowed Tee", "Kotn", "n2", "tees")],
            {"exclude": {_prod_identity(_door_item("Windowed Tee", "Kotn", "n2", "tees"))}},
            "reserve_no_repeat",
        ),
        (
            "category_cap",
            [_door_item("Third Knit", "Uniqlo", "n2", "knitwear")],
            {"max_per_category": 1},
            "reserve_category_cap",
        ),
        (
            "brand_cap",
            [_door_item("Second A&F Tee", "A&F", "n2", "tees")],
            {"max_per_brand": 1},
            "reserve_brand_cap",
        ),
    ]
    for label, reserves, kw, expected in cases:
        out = assemble_blend(
            [],
            list(chosen_seed),
            looks_count=0,
            standalone_count=3,
            reserves=reserves,
            backfill=True,
            **kw,
        )
        got = {k: v for k, v in out["short_reasons"].items() if k.startswith("reserve_")}
        assert got == {expected: 1}, f"{label}: expected {{{expected}: 1}}, got {got}"


def test_the_brand_cap_door_is_counted_because_it_was_the_open_question():
    """Board 60's leading suspect for Richard's widened chino, unprovable at the time because this
    door counted nothing. Four brands sat at `max_per_brand` when that candidate was judged and the
    report could only say `admitted 0`.

    Asserted through the WIDENED pool specifically, since that is the question the drop asks."""
    items = [_door_item("Taylor Stitch Jean", "Taylor Stitch", "n1", "denim")]
    widened = [_door_item("Taylor Stitch Chino", "Taylor Stitch", "n2", "chinos", _widened=True)]
    # role_composition=False for the same reason as the chino cap test: denim and chinos are
    # both bottoms, so composition would refuse the widened candidate before the BRAND door
    # under test ever saw it, and the door would report zero for the wrong reason.
    out = assemble_blend(
        [],
        items,
        looks_count=0,
        standalone_count=3,
        reserves=widened,
        backfill=True,
        max_per_brand=1,
        role_composition=False,
    )
    assert out["backfilled"] == {}
    assert out["short_reasons"]["widened_brand_cap"] == 1
    assert not any(k.startswith("reserve_") for k in out["short_reasons"])


def test_the_first_door_that_refuses_is_the_one_reported():
    """A candidate over TWO caps is attributed once, to the door that ran first — not counted
    twice. Otherwise the totals would exceed the number of candidates and the instrument would
    overstate every cause it measured."""
    items = [_door_item("A&F Sweater", "A&F", "n1", "knitwear")]
    both = [_door_item("A&F Cardigan", "A&F", "n2", "knitwear", rank=1)]  # over brand AND category
    out = assemble_blend(
        [], items, looks_count=0, standalone_count=3, reserves=both, backfill=True, max_per_brand=1, max_per_category=1
    )
    doors = {k: v for k, v in out["short_reasons"].items() if k.startswith("reserve_")}
    assert sum(doors.values()) == 1, f"one candidate must produce one refusal, got {doors}"
    assert doors == {"reserve_category_cap": 1}, "the category cap runs before the brand cap"


def test_the_widening_line_names_the_door_instead_of_assuming_the_garment_cap():
    """SUPERSEDES `garment_cap_refused` (board 57), which named one door because only one was
    instrumented — so a candidate refused by anything else read as `garment_cap_refused 0` and the
    trace had to start from scratch. `refused_by` carries whichever door actually fired.

    Asserted on the RENDERED line: this is a report contract, and this file's history is three
    instances of a value computed, persisted and printed nowhere."""
    from mart_mcp.server import _short_line

    blend, _ = _widen_blend(4)
    w = _widening(blend)
    assert "refused_by" in w, "the widening block must always say what refused its candidates"
    assert "garment_cap_refused" not in w, "the fixed-door name is gone, not carried alongside"
    assert isinstance(w["refused_by"], dict)
    line = _short_line(blend)
    assert "refused_by" in line


# --------------------------------------------------------------------------- #
# 2026-09-15 — empty needs get one more try; widening asks for what can land   #
# --------------------------------------------------------------------------- #
# Prod drops shipped short because a need came back EMPTY (SerpAPI false "no results" or a timeout
# during its Google-side incident) and because widening asked for a second bottom the drop refuses.


def _flaky_search(fail_first_for):
    """Empty the first time a query containing `fail_first_for` is searched, real after that."""
    seen: dict[str, int] = {}

    def _search(query, brands, max_results, start, max_price=None):
        if fail_first_for in query:
            seen[query] = seen.get(query, 0) + 1
            if seen[query] == 1:
                return []
        return _query_search(query, brands, max_results, start, max_price)

    return _search


def _two_needs():
    from services.mart.harness.specs import ProductSpec

    ctx = {"gender": "men", "taste_identity": "rugged-casual menswear"}
    return [
        ProductSpec(spec_id="n1", query="field jacket", category="outerwear", user_context=ctx),
        ProductSpec(spec_id="n2", query="field watch", category="watches", user_context=ctx),
    ]


def _build(delay, search):
    from services.mart.harness.feed import build_feed

    return asyncio.run(
        build_feed(
            _two_needs(),
            "raw_serpapi",
            search_fn=search,
            with_taste=False,
            resolve_links=False,
            max_size=2,
            empty_need_retry_delay_s=delay,
        )
    )


def test_an_empty_need_is_retried_once_and_recovers_its_slot(monkeypatch):
    import services.mart.harness.feed as feed_mod

    slept = []

    async def _no_wait(s):
        slept.append(s)

    monkeypatch.setattr(feed_mod.asyncio, "sleep", _no_wait)
    out = _build(15.0, _flaky_search("watch"))
    assert slept == [15.0], "one pause, then the empty needs re-run together"
    assert out["empty_need_retry"] == {"retried": ["watches"], "recovered": ["watches"]}
    assert {c["category"] for c in out["feed"]} == {"outerwear", "watches"}
    assert out["serp_calls"] == 3, "the failed first attempt stays on the meter"


def test_retry_off_by_default_keeps_the_build_unchanged():
    out = _build(0.0, _flaky_search("watch"))
    assert "empty_need_retry" not in out
    assert {c["category"] for c in out["feed"]} == {"outerwear"}


def test_a_need_still_empty_after_the_retry_is_reported_not_recovered(monkeypatch):
    import services.mart.harness.feed as feed_mod

    async def _no_wait(s):
        return None

    monkeypatch.setattr(feed_mod.asyncio, "sleep", _no_wait)

    def _never_watches(query, brands, max_results, start, max_price=None):
        return [] if "watch" in query else _query_search(query, brands, max_results, start, max_price)

    out = _build(15.0, _never_watches)
    assert out["empty_need_retry"] == {"retried": ["watches"], "recovered": []}


def test_only_real_engine_builds_turn_the_retry_on(monkeypatch):
    """Production passes no search_fn (the real engine); every injected search_fn — the frozen harness,
    fixtures, tests — must keep a sleep-free build."""
    import services.mart.harness.feed as feed_mod
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_MART_EMPTY_NEED_RETRY_DELAY_S", 15.0, raising=False)
    seen = []
    real_build_feed = feed_mod.build_feed

    async def _spy(needs, config, **kw):
        seen.append(kw.get("empty_need_retry_delay_s", 0.0))
        kw["search_fn"] = _query_search  # never reach the network from a test
        kw["empty_need_retry_delay_s"] = 0.0
        return await real_build_feed(needs, config, **kw)

    monkeypatch.setattr(feed_mod, "build_feed", _spy)
    base = dict(
        looks_count=0,
        standalone_count=3,
        config="raw_serpapi",
        with_taste=False,
        grade_looks=False,
        resolve_links=False,
        use_vision=False,
        need_completer=_fake_completer(_NEEDS_PAYLOAD),
        widen=False,
    )
    asyncio.run(build_blended_feed(_PROFILE, [], search_fn=_query_search, **base))
    asyncio.run(build_blended_feed(_PROFILE, [], search_fn=None, **base))
    assert seen == [0.0, 15.0]


def test_widening_does_not_ask_for_a_second_bottom_or_a_full_family():
    from services.mart.harness.feed_blend import _widen_categories

    with_bottom = {"items": [{"category": "trousers", "title": "wool trousers"}], "feed": []}
    cats = _widen_categories(with_bottom, [], 4)
    assert not set(cats) & {"denim", "trousers", "chinos", "sweatpants", "shorts"}, cats

    no_bottom = {"items": [{"category": "tees", "title": "white tee"}], "feed": []}
    assert "denim" in _widen_categories(no_bottom, [], 5), "without a bottom placed, bottoms stay available"


def test_a_full_grid_with_no_looks_does_not_widen():
    """`target_size - size` counted empty LOOK slots, so an 8/8 grid with no looks paid for a widening
    pass that could place nothing. Widening is for the grid."""
    blend, completer = _widen_blend(1)
    assert blend["standalone_included"] == blend["standalone_count"]
    assert not _widening(blend)
    assert len(completer.calls) == 1
