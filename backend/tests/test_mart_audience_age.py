"""R4 Pass A, Problem 8 (8c/8d) — the age gate inside the mart-feed engine.

`_apply_gender_filter` was the engine's only audience removal and it has no age dimension, so a
Timberland Pre-School Field Boot served into an adult men's feed (CD board #31, Dev wk4). These
tests hold three things: the drop fires on the mart-feed config, it does NOT fire on the frozen
A/B configs, and the counter that proves it reaches the report.

Offline — a fake search_fn, no network, no LLM.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.engine import ENGINE_CONFIGS, run_spec_through_engine
from services.mart.harness.specs import ProductSpec

MARCUS = "rugged-casual menswear, muted earthy tones"


def _spec(category, query, **constraints):
    return ProductSpec(
        spec_id="s",
        query=query,
        intent="vouched",
        category=category,
        constraints={"currency": "USD", **constraints},
        user_context={"gender": "men", "taste_identity": MARCUS, "owned_brands": []},
    )


def _search_returning(rows):
    def fn(query, brands, max_results, start, max_price=None):
        return rows

    return fn


# The observed leak, plus enough clean adult product that the floor (2) cannot suppress the drop.
_ROWS = [
    {
        "product_id": "1",
        "title": "Timberland Pre-School Field Boot - Black",
        "brand": "Timberland",
        "price": "$65.00",
        "source": "Kith",
        "product_url": "https://kith.com/a",
    },
    {
        "product_id": "2",
        "title": "Timberland Men's Britton Road Waterproof Chukka Boot",
        "brand": "Timberland",
        "price": "$130.00",
        "source": "Timberland",
        "product_url": "https://timberland.com/b",
    },
    {
        "product_id": "3",
        "title": "Red Wing Iron Ranger Boot",
        "brand": "Red Wing",
        "price": "$220.00",
        "source": "Red Wing",
        "product_url": "https://redwingshoes.com/c",
    },
    {
        "product_id": "4",
        "title": "Filson Mackinaw Cruiser",
        "brand": "Filson",
        "price": "$250.00",
        "source": "Filson",
        "product_url": "https://filson.com/d",
    },
]


def _titles(products):
    return [p.title for p in products]


def test_mart_feed_config_drops_the_preschool_boot():
    counters = {}
    out = run_spec_through_engine(
        _spec("boots", "rugged leather boots"),
        "brand_gate_filtered_sourced",
        _search_returning(_ROWS),
        counters=counters,
    )
    titles = _titles(out)
    assert "Timberland Pre-School Field Boot - Black" not in titles
    # the adult Timberland must survive — the brand is legitimately on-graph and in lane
    assert "Timberland Men's Britton Road Waterproof Chukka Boot" in titles
    assert counters["audience_age"]["dropped"] == 1


def test_the_drop_is_attributed_by_title_not_just_counted():
    """A count says an item was lost; the title says which. Same reasoning as CD Pass D (D0)."""
    counters = {}
    run_spec_through_engine(
        _spec("boots", "rugged leather boots"),
        "brand_gate_filtered_sourced",
        _search_returning(_ROWS),
        counters=counters,
    )
    assert counters["audience_age"]["dropped_titles"] == ["Timberland Pre-School Field Boot - Black"]


def test_frozen_ab_configs_are_untouched():
    """brand_gate_filtered is a locked measurement baseline AND the coaching shop config, which
    applies this drop itself one layer up. Enabling it here would double-apply and would move
    every frozen fixture."""
    for name in ("raw_serpapi", "brand_gate", "brand_gate_filtered", "brand_gate_filtered_budget"):
        assert ENGINE_CONFIGS[name].audience_age is False
    counters = {}
    out = run_spec_through_engine(
        _spec("boots", "rugged leather boots"), "brand_gate_filtered", _search_returning(_ROWS), counters=counters
    )
    assert "Timberland Pre-School Field Boot - Black" in _titles(out)
    assert "audience_age" not in counters


def test_purity_arm_tracks_the_ship_config():
    """The A/B arm must differ from the ship config in ONE axis (lane_purity), or the comparison
    measures two things at once."""
    ship, arm = ENGINE_CONFIGS["brand_gate_filtered_sourced"], ENGINE_CONFIGS["brand_gate_filtered_sourced_purity"]
    assert ship.audience_age is True and arm.audience_age is True


def test_floor_prevents_the_drop_from_starving_a_thin_need():
    """Two age items and one adult: dropping both leaves 1 < floor, so the set is kept intact and
    the counter reports nothing dropped rather than lying about a suppression."""
    thin = [
        dict(_ROWS[0]),
        {
            "product_id": "9",
            "title": "Nike Grade School Blazer Mid",
            "brand": "Nike",
            "price": "$70.00",
            "source": "Foot Locker",
            "product_url": "https://footlocker.com/e",
        },
        dict(_ROWS[3]),
    ]
    counters = {}
    out = run_spec_through_engine(
        _spec("boots", "rugged leather boots"),
        "brand_gate_filtered_sourced",
        _search_returning(thin),
        counters=counters,
    )
    assert "Timberland Pre-School Field Boot - Black" in _titles(out)
    assert counters["audience_age"]["dropped"] == 0
