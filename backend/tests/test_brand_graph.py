"""
Tests for services/fashion/brand_graph.py.

Covers lookup (case-insensitive), adjacencies (with missing target tolerance),
tier and taste filtering, price parsing, and the lazy singleton.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.fashion.brand_graph as bg_mod
from services.fashion.brand_graph import BrandGraph


def _write_graph(path: Path, brands: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(b) for b in brands) + "\n", encoding="utf-8")


def test_load_and_get_brand_case_insensitive(tmp_path):
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(f, [{"brand": "Corridor", "tier": "accessible", "price_range": "$80-200"}])
    g = BrandGraph(path=f)
    assert g.get_brand("corridor") is not None
    assert g.get_brand("CORRIDOR") is not None
    assert g.get_brand("Corridor")["tier"] == "accessible"


def test_missing_slug_returns_none(tmp_path):
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(f, [{"brand": "corridor"}])
    g = BrandGraph(path=f)
    assert g.get_brand("unknown_brand") is None
    assert g.get_brand("") is None


def test_price_range_parsed_into_min_max(tmp_path):
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(f, [{"brand": "x", "price_range": "$80-200"}])
    g = BrandGraph(path=f)
    record = g.get_brand("x")
    assert record["price_min"] == 80
    assert record["price_max"] == 200


def test_price_range_parsed_with_en_dash_separator(tmp_path):
    """The regex explicitly accepts U+2013 en-dash because Phase 3 sourcing came
    from mixed-source content. If en-dash parsing breaks, brands sourced from
    those feeds silently lose price_min/price_max and budget filters miss them."""
    f = tmp_path / "brand_graph.jsonl"
    # Use the en-dash (U+2013) escape — NOT ASCII hyphen.
    # Literal en-dash would trip ruff's RUF001 (ambiguous unicode in string).
    price_range = "$80\u2013200"
    _write_graph(f, [{"brand": "x", "price_range": price_range}])
    g = BrandGraph(path=f)
    record = g.get_brand("x")
    assert record["price_min"] == 80, f"en-dash price_range failed to parse min; got {record!r}"
    assert record["price_max"] == 200, f"en-dash price_range failed to parse max; got {record!r}"


def test_price_range_explicit_min_max_not_overwritten(tmp_path):
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(
        f,
        [{"brand": "x", "price_range": "$80-200", "price_min": 50, "price_max": 250}],
    )
    g = BrandGraph(path=f)
    record = g.get_brand("x")
    assert record["price_min"] == 50  # not overwritten by parser
    assert record["price_max"] == 250


def test_get_adjacencies_depth_1(tmp_path):
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(
        f,
        [
            {"brand": "corridor", "adjacencies": ["percival", "alex_mill"]},
            {"brand": "percival", "adjacencies": ["corridor", "asket"]},
            {"brand": "alex_mill", "adjacencies": ["corridor"]},
            {"brand": "asket", "adjacencies": ["percival"]},
        ],
    )
    g = BrandGraph(path=f)
    direct = [b["brand"] for b in g.get_adjacencies("corridor", depth=1)]
    assert set(direct) == {"percival", "alex_mill"}


def test_get_adjacencies_depth_2_transitive(tmp_path):
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(
        f,
        [
            {"brand": "corridor", "adjacencies": ["percival"]},
            {"brand": "percival", "adjacencies": ["asket"]},
            {"brand": "asket", "adjacencies": []},
        ],
    )
    g = BrandGraph(path=f)
    transitive = [b["brand"] for b in g.get_adjacencies("corridor", depth=2)]
    assert set(transitive) == {"percival", "asket"}


def test_get_adjacencies_works_when_called_via_alias(tmp_path):
    """Regression: get_adjacencies() resolves the start record through the
    alias index but used to key the BFS off the raw input string. Calling
    with a full_name or alias must return the real adjacencies, not [].

    This catches the failure mode where get_brand('Alex Mill') succeeds but
    get_adjacencies('Alex Mill') silently returns [] because 'alex mill'
    isn't a key in self.brands."""
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(
        f,
        [
            {"brand": "alex_mill", "full_name": "Alex Mill", "adjacencies": ["corridor"]},
            {"brand": "corridor", "full_name": "Corridor"},
        ],
    )
    g = BrandGraph(path=f)
    # Sanity: canonical slug works
    assert [b["brand"] for b in g.get_adjacencies("alex_mill")] == ["corridor"]
    # Alias / full_name must also work
    assert [b["brand"] for b in g.get_adjacencies("Alex Mill")] == ["corridor"]
    assert [b["brand"] for b in g.get_adjacencies("alex-mill")] == ["corridor"]


def test_get_adjacencies_missing_target_dropped(tmp_path, caplog):
    """corridor lists 'gone' as adjacent but 'gone' isn't in the graph — should
    be skipped silently with a debug log, returning whatever real adjacencies exist."""
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(
        f,
        [
            {"brand": "corridor", "adjacencies": ["gone", "percival"]},
            {"brand": "percival", "adjacencies": []},
        ],
    )
    g = BrandGraph(path=f)
    with caplog.at_level("DEBUG"):
        adj = [b["brand"] for b in g.get_adjacencies("corridor")]
    assert adj == ["percival"]


def test_get_by_tier(tmp_path):
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(
        f,
        [
            {"brand": "uniqlo", "tier": "entry"},
            {"brand": "corridor", "tier": "accessible"},
            {"brand": "alex_mill", "tier": "Accessible"},  # case mismatch
        ],
    )
    g = BrandGraph(path=f)
    accessible = [b["brand"] for b in g.get_by_tier("accessible")]
    assert set(accessible) == {"corridor", "alex_mill"}


def test_filter_for_user_combines_taste_and_budget(tmp_path):
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(
        f,
        [
            {"brand": "uniqlo", "taste_directions": ["minimalist", "casual-default"], "price_range": "$10-50"},
            {"brand": "corridor", "taste_directions": ["creative-casual"], "price_range": "$80-200"},
            {"brand": "the_row", "taste_directions": ["minimalist", "quiet-luxury"], "price_range": "$1000-5000"},
        ],
    )
    g = BrandGraph(path=f)

    out = g.filter_for_user(taste_directions=["minimalist"])
    assert {b["brand"] for b in out} == {"uniqlo", "the_row"}

    out = g.filter_for_user(taste_directions=["minimalist"], budget_max=100)
    assert {b["brand"] for b in out} == {"uniqlo"}

    out = g.filter_for_user(budget_max=300)
    assert {b["brand"] for b in out} == {"uniqlo", "corridor"}


def test_empty_file_yields_empty_graph(tmp_path):
    f = tmp_path / "brand_graph.jsonl"
    f.write_text("", encoding="utf-8")
    g = BrandGraph(path=f)
    assert g.brands == {}
    assert g.get_brand("anything") is None
    assert g.get_adjacencies("anything") == []


def test_missing_file_yields_empty_graph_with_warning(tmp_path, caplog):
    f = tmp_path / "does-not-exist.jsonl"
    with caplog.at_level("WARNING"):
        g = BrandGraph(path=f)
    assert g.brands == {}
    assert any("does not exist" in r.message for r in caplog.records)


def test_get_brand_resolves_separator_variants_to_canonical_slug(tmp_path):
    """User phrasing rarely matches the underscore slug exactly. 'Alex Mill',
    'alex-mill', 'ALEX  MILL' must all resolve to the canonical 'alex_mill'
    record without requiring an explicit alias entry."""
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(f, [{"brand": "alex_mill", "full_name": "Alex Mill", "tier": "accessible"}])
    g = BrandGraph(path=f)
    # Direct slug still works
    assert g.get_brand("alex_mill") is not None
    # Whitespace, hyphen, mixed case, multi-space
    assert g.get_brand("Alex Mill") is not None
    assert g.get_brand("alex-mill") is not None
    assert g.get_brand("ALEX  MILL") is not None
    # full_name auto-aliased
    assert g.get_brand("Alex Mill")["brand"] == "alex_mill"


def test_get_brand_resolves_explicit_aliases(tmp_path):
    """Brands carry an `aliases: list[str]` field for known alternate names
    (legal name, regional suffix, common misspellings). Lookup by any alias
    returns the canonical record. Also exercises that aliases survive the
    same normalization as the primary slug lookup."""
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(
        f,
        [
            {
                "brand": "the_row",
                "full_name": "The Row",
                "aliases": ["The Row NYC", "Row"],
                "tier": "luxury",
            }
        ],
    )
    g = BrandGraph(path=f)
    # full_name
    assert g.get_brand("The Row")["brand"] == "the_row"
    # alias entries
    assert g.get_brand("the row nyc")["brand"] == "the_row"
    assert g.get_brand("ROW")["brand"] == "the_row"
    # unrelated name still misses
    assert g.get_brand("the_row_unknown_suffix") is None


def test_alias_conflict_keeps_first_wins_and_warns(tmp_path, caplog):
    """When two brands try to claim the same alias (likely real once Phase 3
    populates the graph — overlapping legal names, similar full_names),
    first-loaded wins so behavior is deterministic by file order, and the
    conflict is logged so it can be debugged."""
    f = tmp_path / "brand_graph.jsonl"
    _write_graph(
        f,
        [
            {"brand": "brand_a", "full_name": "First", "aliases": ["shared"]},
            {"brand": "brand_b", "full_name": "Second", "aliases": ["shared"]},
        ],
    )
    with caplog.at_level("WARNING"):
        g = BrandGraph(path=f)
    # First brand wins the alias
    assert g.get_brand("shared")["brand"] == "brand_a"
    # Warning was emitted naming the loser
    assert any("brand_b" in r.message and "shared" in r.message for r in caplog.records)


def test_singleton_returns_same_instance(monkeypatch):
    """Two calls to get_brand_graph() return the same instance — lazy module-level cache."""
    monkeypatch.setattr(bg_mod, "_singleton", None)
    g1 = bg_mod.get_brand_graph()
    g2 = bg_mod.get_brand_graph()
    assert g1 is g2


def test_carhartt_split_resolves_wip_and_mainline_distinctly():
    """R2 Pass E regression guard: the mainline ``carhartt`` entry must not steal
    ``Carhartt WIP`` titles. Longest-alias-first, word-boundary matching routes a WIP
    title to ``carhartt_wip`` and a bare Carhartt title to mainline ``carhartt``. This
    breaks silently if someone adds ``"carhartt"`` to WIP's aliases or the longest-first
    sort regresses — hence the guard runs against the real data file."""
    g = BrandGraph()  # the real services/fashion/data/brand_graph.jsonl
    wip = g.detect_brands_in_text("Carhartt WIP Detroit Jacket")
    assert wip and wip[0]["brand"] == "carhartt_wip"
    mainline = g.detect_brands_in_text("Carhartt Duck Bib Overall")
    assert mainline and mainline[0]["brand"] == "carhartt"
    # Mainline is workwear-only, so it loses to WIP for streetwear/fashion personas.
    assert g.get_brand("carhartt")["taste_directions"] == ["workwear"]
