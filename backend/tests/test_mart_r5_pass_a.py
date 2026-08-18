"""R5 Pass A — the review instrument and what it displays (board id 1, amended at id 3).

Pass A changes no engine, no ranker, no resolver and no scoring path. Every test here is about
whether a mechanism that already works can be SEEN, which is the failure this round has now
corrected six times: a counter emitted from the day it shipped, rendered nowhere, and therefore
never once observed firing.

Two of the four problems were mis-scoped in the brief and the measurement is what caught it. Those
corrections are pinned here as much as the fixes are, because the next pass to touch these surfaces
will otherwise re-derive the wrong premise from the same prose.
"""

from __future__ import annotations

import asyncio
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from mart_mcp.server import _activity_panel_html, _display_title, _short_line, _signal_card_html
from services.mart.garment_vocab import has_usable_name
from services.mart.harness.feed import _catalog_delta, _catalog_snapshot
from services.mart.harness.feed_blend import _drop_unnamed, assemble_blend
from services.mart.harness.looks_grader import grade_deterministic
from services.mart.harness.mart import SCORE_FLOOR, W_BRAND_DISLIKE, Mart

# --------------------------------------------------------------------------- #
# Harness — a Mart with a fixed feed and no network (same shape as Pass D's)
# --------------------------------------------------------------------------- #


def _mart(feed_items=None, profile=None):
    m = Mart(profile=profile or {"name": "t", "preferences": [], "rejections": []})
    m.feed = {"feed": list(feed_items or [])}

    async def _ensure():
        return None

    async def _commit(turn, regen_now=False, dirties=True):
        m.history.append(turn)
        return turn

    m.ensure_feed = _ensure
    m._commit_turn = _commit
    return m


def _item(title, brand, source):
    return {"type": "item", "title": title, "brand": brand, "source": source}


def _entry(title, brand):
    """A blend ITEM entry, the shape `_item_entry` produces."""
    return {"type": "item", "title": title, "brand": brand, "source": "s.com", "score": 1.0, "garment": ""}


def _signal(m, kind, title, source):
    return asyncio.run(m.apply_signal(kind, {"title": title, "source": source}))


# --------------------------------------------------------------------------- #
# A3 / Problem 14 — away_scores is an incomplete view of demotion state
# --------------------------------------------------------------------------- #


def test_four_card_negatives_are_invisible_in_away_scores_and_visible_in_demotions():
    """THE OBSERVED DEFECT, end to end through the real gesture path.

    `mart_surface` returned `away_scores: {}` for a user carrying `brand:aime_leon_dore` at -4.0
    from four card negatives, and reading the state block alone produced a wrong verdict on whether
    the negative path fired at all. It had fired perfectly — four times, in exact lockstep.

    Both halves are asserted. Dropping the first would lose the reason the second exists:
    `away_scores` is not stale here and no amount of fixing it helps, because a card negative never
    writes an away TERM and that method iterates `self.away`.
    """
    # FOUR DISTINCT CARDS, ONE BRAND. This used to dislike the same card four times, which
    # production cannot reach — a dislike is a TERMINAL exclude (`_terminal_excludes` reads
    # `disliked_items`), so the card never returns to be disliked again. The only thing that ever
    # produced a repeat was the double-count bug the repeat guard now closes. The arithmetic is
    # unchanged: 4 x -2.7 = -10.8, clamped to SCORE_FLOOR.
    m = _mart([_item(t, "Aime Leon Dore", "nordstrom.com") for t in ("Blazer", "Chore Coat", "Cardigan", "Overshirt")])
    for title in ("Blazer", "Chore Coat", "Cardigan", "Overshirt"):
        _signal(m, "negative", title, "nordstrom.com")

    view = m.state_view()
    assert view["away_scores"] == {}, "the away channel cannot see a card negative — that is the defect"
    # R5 Pass E (36d): four card negatives now land on SCORE_FLOOR rather than -4.0, and that IS
    # the ruling — 4 x -2.7 is -10.8, clamped to -10, "matching the typed eliminate band".
    assert view["demotions"] == {"brand:aime_leon_dore": SCORE_FLOOR}


def test_demotions_is_a_strict_superset_of_away_scores_negatives():
    """THE INVARIANT CD REQUIRED BEFORE MERGE (board id 3, amendment 2).

    `demotions` is NOT a superset of `away_scores` outright — that method's zero-valued and
    unresolved entries are term-keyed facts about declared vocabulary, not demotions. What must
    hold, or the reader is back to unioning two partial views mentally, is that every NEGATIVE
    entry `away_scores` can show also appears in `demotions` at the same value.

    Pinned rather than documented because both sides read the same seam today by construction, and
    a documented invariant that nothing enforces is exactly what this round keeps finding.

    The ledger below carries all three channels at once on purpose: a spoken dial-down (away term
    -> tag), a card negative (no away term at all -> brand), and an away term that resolves to
    nothing. Only the first is reachable from `away_scores`.
    """

    async def completer(_prompt: str) -> str:
        return (
            '{"toward": [], "away": [{"term": "rugged workwear", "strength": "strong"},'
            ' {"term": "nothing flashy", "strength": "soft"}], "target_negative": []}'
        )

    m = _mart([_item("Blazer", "Aime Leon Dore", "nordstrom.com")])
    m.feedback_completer = completer

    async def _regen(**_kw):
        return m.feed

    m.regenerate = _regen  # type: ignore[method-assign]
    asyncio.run(m.apply_feedback("less rugged workwear, nothing flashy", regen_now=False))
    _signal(m, "negative", "Blazer", "nordstrom.com")

    view = m.state_view()
    negatives = {k: v for targets in view["away_scores"].values() for k, v in targets.items() if v < 0}
    assert negatives, "fixture must actually produce negative away_scores entries or it pins nothing"
    for key, score in negatives.items():
        assert key in view["demotions"], f"{key} is demoted and missing from the complete view"
        assert view["demotions"][key] == score

    # STRICT: the card negative is in demotions and unreachable from away_scores.
    assert set(view["demotions"]) - set(negatives) == {"brand:aime_leon_dore"}
    # ...and the unresolved term is in away_scores and correctly absent here: a term that resolves
    # to no target is not a demotion, it is a declared term enforcing nothing (the Pass C reading).
    assert view["away_scores"]["nothing flashy"] == {}


def test_demotions_is_strictly_negative_and_always_present():
    """An exact cancellation is not a demotion — the same reading `_withdrawn` takes, because
    net-zero evidence is not a "no". And the key is present-and-empty rather than absent: a missing
    key reads as "no data" on precisely the question this field exists to answer."""
    m = _mart([_item("Blazer", "Aime Leon Dore", "nordstrom.com")])
    assert m.state_view()["demotions"] == {}, "always present, even on a virgin ledger"

    _signal(m, "negative", "Blazer", "nordstrom.com")
    assert m.state_view()["demotions"] == {"brand:aime_leon_dore": -W_BRAND_DISLIKE}

    # R5 Pass E (36d): a like no longer cancels a dislike one-for-one — 2.7 down against 1.0 up, by
    # ruling. The property here is that an exact 0.0 is not a demotion, so the cancellation is
    # driven directly rather than by a gesture pair that no longer nets to zero.
    m._score("Aime Leon Dore", W_BRAND_DISLIKE)
    assert m.state_view()["demotions"] == {}, "an exact cancellation is not a demotion at 0.0"


def test_demotions_orders_hardest_first():
    """A reviewer reads the top of this dict, so the hardest demotion has to be there. Ordering is
    part of the contract, not incidental — the observed failure was a reader missing a demotion
    entirely, and burying the biggest one under a decayed -0.1 repeats it in miniature."""
    # Three DISTINCT Nautica cards, for the same reason as above: a repeat on one card is not a
    # state production can reach, and is no longer one the ledger will double-count.
    m = _mart([_item("A", "Aime Leon Dore", "s.com")] + [_item(t, "Nautica", "t.com") for t in ("B", "B2", "B3")])
    _signal(m, "negative", "A", "s.com")
    for title in ("B", "B2", "B3"):
        _signal(m, "negative", title, "t.com")

    assert list(m.state_view()["demotions"]) == ["brand:nautica", "brand:aime_leon_dore"]


# --------------------------------------------------------------------------- #
# A4a / Problem 15 — display names
#
# THE BRIEF WAS WRONG ABOUT WHERE THIS LIVES, and the correction is pinned below the fixes.
# `_display_title` has collapsed whitespace runs since R4 Pass A (its first line is
# `" ".join(str(raw).split())`), so the "one-line cosmetic fix" the pass was scoped around was
# already shipped. Measured across the 19 R4 validation reports: ZERO product-card titles carry a
# multi-space run. Every observed instance is in a path that bypassed the normaliser.
# --------------------------------------------------------------------------- #


def test_the_signal_card_no_longer_bypasses_the_normaliser():
    """THE OBSERVED WHITESPACE DEFECT. `_signal_card_html` read `card["title"]` raw, which is how
    "ALD / New     Balance       475" reached five signal cards across three personas while the
    product card of the same item rendered clean."""
    html = _signal_card_html({"title": "ALD  /  New     Balance    475", "brand": "New Balance"})
    assert "ALD / New Balance 475" in html
    assert "  " not in html.split("<b>")[1].split("</b>")[0]


def test_the_off_palette_flag_collapses_whitespace_before_truncating():
    """The second bypassing path — `flags: … got "ALD  / New Balance  650R"`, in 4 reports. The
    flag truncates at 48 characters, so padding is spent on the budget that decides whether the
    product can be named at all."""
    resolved = {
        "roles": [
            {
                "slot": "feet",
                "color_target": "white",
                "covered": True,
                "on_color": False,
                "product": {"title": "ALD  / New Balance  650R"},
            }
        ],
        "set": {"required_total": 1, "required_covered": 1},
    }
    flags = grade_deterministic(resolved)["flags"]
    assert flags == ['off-palette: feet wanted "white", got "ALD / New Balance 650R"']


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        # every one of these is a real row from the R4 validation reports
        ("UNIQLO Men's Wide Sweatpants, Black, 2XL", "UNIQLO Men's Wide Sweatpants, Black"),
        ("Merino Wool Quarter-Zip Sweater - FINAL SALE", "Merino Wool Quarter-Zip Sweater"),
        (
            "Alex Mill Men's Grey End On End School Cotton Button-Up Shirt NWT",
            "Alex Mill Men's Grey End On End School Cotton Button-Up Shirt",
        ),
        ("Wool Tailored Trouser (36W X 29.5L)", "Wool Tailored Trouser"),
        (
            "H+B FULL GRAIN LEATHER BELTS BUCK BROWN LEATHER 1 inch wide $65.00",
            "H+B FULL GRAIN LEATHER BELTS BUCK BROWN LEATHER 1 inch wide",
        ),
        # the delimiter-led SKU prefix — the only leading form that is safe to strip
        ("6042 - Arsenal Cargo Pants", "Arsenal Cargo Pants"),
        (
            "1227 - RockinLeather Men's Tan Suede Narrow Square Toe Western Boot",
            "RockinLeather Men's Tan Suede Narrow Square Toe Western Boot",
        ),
        # size arriving with no delimiter at all
        ("Bonobos Stretch Chino Brown XL", "Bonobos Stretch Chino Brown"),
    ],
)
def test_r5_spec_tails_are_peeled(raw, want):
    assert _display_title(raw) == want


@pytest.mark.parametrize(
    "clean",
    [
        # A LEADING MODEL NUMBER IS NOT A SKU PREFIX. The first draft of the leading rule allowed a
        # whitespace-led digit run, guarded by "a letter run must remain" — which protects nothing:
        # every line below survives that guard and would have been mutilated by it (measured:
        # '501 Original Fit' -> 'Original Fit', '1000 Mile Boot' -> 'Mile Boot').
        "501 Original Fit",  # Levi's
        "505 Regular Fit",
        "511 Slim Fit",
        "517 Bootcut",
        "875 Moc Toe",  # Red Wing
        "877 Moc Toe",
        "8875 Moc Toe",
        "405 Indy Boot",  # Alden
        "990v4 Made in USA",  # New Balance
        "996 Suede",
        "574 Core",
        "1000 Mile Boot",  # Wolverine
        "0705SP 15.7oz Denim",  # Momotaro
        "634S Indigo",  # Iron Heart
    ],
)
def test_a_leading_model_number_is_never_stripped(clean):
    """Whitespace-led digit runs are INDISTINGUISHABLE from heritage model numbers without brand
    knowledge, and the collateral lands precisely on the brands the graph vouches for. The
    delimiter is the entire guard (CD board id 3, amendment 1)."""
    assert _display_title(clean) == clean


@pytest.mark.parametrize(
    "known_unstripped",
    [
        # KNOWN-UNSTRIPPED, ON PURPOSE — logged here rather than in a commit message so a later
        # widening of these rules fails loudly and is told why, instead of quietly eating the
        # negative cases above. Same guard shape as `_UNRESOLVED_TASTE` in Pass C.
        #
        # A whitespace-led SKU. Stripping it needs brand knowledge; that is a graph-informed rule
        # and belongs with the tiering work, not here.
        "83605 Irish Setter Men's Ashby 6\" Soft Toe",
        # A size in the MIDDLE of a title. Every rule in this module strips a trailing segment;
        # rewriting the interior is what stops it being conservative.
        "EVERLANE Men's The Italian Wool Trouser Pants 28x30 Dark Grey Flat Front",
        # A size followed by a country marker. "Us" as a trailing token is not reliably a spec.
        "Men's Italian Leather Stitched Belt Black Xl Us",
    ],
)
def test_the_cases_pass_a_deliberately_does_not_strip(known_unstripped):
    assert _display_title(known_unstripped) == known_unstripped


def test_the_r4_conservatism_contract_still_holds():
    """The whole ruleset's premise: a title with no appended spec field comes back byte-identical.
    Measured over the 170 distinct titles in the R4 validation reports, 8 change and 162 do not."""
    for clean in (
        "Filson Mackinaw Cruiser",
        "Taylor Stitch The Democratic Jean in Organic Selvage",
        "Buck Mason Pima Cotton Curved Hem Tee",
        "Rogue Territory Waxed Canvas Supply Jacket",
        "Red Wing Iron Ranger Boot",
    ):
        assert _display_title(clean) == clean


# --------------------------------------------------------------------------- #
# A4b / Problem 15 — a product with no usable name is dropped, not served
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("title", "usable"),
    [
        ("8438", False),  # real card, schott n.y.c. — a bare SKU names nothing
        ("8533", False),
        ("", False),
        ("   ", False),
        (None, False),
        ("XL", False),  # a size token that survived alone
        ("1.75 Leather Belt", True),  # a spec used AS a name — kept, on purpose
        ("Filson Mackinaw Cruiser", True),
        ("Écharpe en Laine", True),  # a merchant string is not necessarily ASCII
    ],
)
def test_the_usable_name_bar_is_deliberately_low(title, usable):
    """Not a quality bar. "1.75 Leather Belt" is a strap width used as a product name and it
    PASSES, because "Leather Belt" is a real thing a reviewer can judge. Anything stricter starts
    deciding which real products are well enough named, which this pass has no mandate to do."""
    assert has_usable_name(title) is usable


def test_unnamed_entries_are_dropped_and_counted():
    """The count is returned rather than logged. An unnamed product that vanishes silently is the
    same unaccountable gap as the cards this fixes, one layer down."""
    entries = [{"title": "Filson Cruiser"}, {"title": "8438"}, {"title": "Stan Ray Painter Pant"}, {"title": "8533"}]
    kept, dropped = _drop_unnamed(entries)
    assert [e["title"] for e in kept] == ["Filson Cruiser", "Stan Ray Painter Pant"]
    assert dropped == 2


def test_a_dropped_card_is_backfilled_from_reserves_not_left_as_a_hole():
    """The slot cost question CD asked, answered through the door that already exists.

    `assemble_blend` backfills from reserves for brand-cap displacements, and reserves are filtered
    by the SAME rule — so a dropped unnamed card refills at no extra SerpAPI cost, and the feed
    ships full. It only ships short when the reserves are genuinely exhausted, which is the Problem
    7 surface Pass C owns.
    """
    items = [_entry("8438", "schott n.y.c."), _entry("Filson Mackinaw Cruiser", "filson")]
    reserves = [_entry("8533", "schott n.y.c."), _entry("Stan Ray OG Painter Pant", "stan ray")]
    item_entries, dropped = _drop_unnamed(items)
    reserve_entries, _ = _drop_unnamed(reserves)
    assert dropped == 1

    blend = assemble_blend(
        [],
        item_entries,
        looks_count=0,
        standalone_count=2,
        reserves=reserve_entries,
        backfill=True,
    )
    titles = [it["title"] for it in blend["items"]]
    assert "8438" not in titles, "an unnamed product must never reach the feed"
    assert len(titles) == 2, "the slot is refilled, not deleted"
    assert "Stan Ray OG Painter Pant" in titles


def test_a_look_item_with_no_name_is_flagged_and_the_look_still_ships():
    """CD board id 3, Q2. Dropping an item from a look moves `covered`/`role_total`, which moves
    look SELECTION — scoring-path behaviour Pass A forbids. So the reviewer is told instead, on the
    flags line that already exists, and the coverage consequence routes to Pass D."""
    resolved = {
        "roles": [
            {"slot": "outer", "covered": True, "product": {"title": "8438"}},
            {"slot": "base", "covered": True, "product": {"title": "Buck Mason Pima Tee"}},
        ],
        "set": {"required_total": 2, "required_covered": 2},
    }
    det = grade_deterministic(resolved)
    assert det["flags"] == ["unnamed product: outer — title names nothing ('8438')"]
    assert det["role_coverage"]["score"] == 1.0, "coverage is untouched — the look ships whole"


# --------------------------------------------------------------------------- #
# A2 / Problem 13 — the tier-split counters render nowhere
# --------------------------------------------------------------------------- #


class _FakeRetriever:
    """Stands in for the memoised CatalogRetriever. `stats` is the same Counter shape."""

    def __init__(self, **stats):
        self.stats = Counter(stats)


def _use_catalog(monkeypatch, retriever, engine="hybrid"):
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_RETRIEVAL_ENGINE", engine, raising=False)
    monkeypatch.setattr("services.mart.retrieval.factory.get_retriever", lambda **_kw: retriever)


def test_the_block_is_a_per_drop_delta_not_the_process_total(monkeypatch):
    """THE TRAP IN THIS PROBLEM. `factory` memoises the retriever process-wide, so its counters are
    cumulative across every drop. Rendering `stats_summary()` straight would have shipped Problem
    12 — cumulative numbers presented as this week's — inside the fix for Problem 13."""
    r = _FakeRetriever(needs=40, served_by_catalog=30, tier2_calls=9, tier2_served_branch_a=6)
    _use_catalog(monkeypatch, r)

    before = _catalog_snapshot()
    assert before["needs"] == 40, "the snapshot is the run-to-date total"

    # ...one drop happens: 4 needs, 3 served on tier 1, 1 on tier 2 branch a.
    r.stats.update({"needs": 4, "served_by_catalog": 3, "tier2_calls": 1, "tier2_served_branch_a": 1})

    d = _catalog_delta(before)
    assert d["needs"] == 4
    assert d["served_by_catalog_tier1"] == 3
    assert d["served_by_catalog_tier2"] == 1
    assert d["fallback_rate_pct"] == 0.0


def test_the_two_unanswerable_numbers_are_now_readable(monkeypatch):
    """The pass exists because a full validation run could not answer these two. Branch A against
    Branch B, and guard drops over tier-2 products."""
    r = _FakeRetriever()
    _use_catalog(monkeypatch, r)
    before = _catalog_snapshot()
    r.stats.update(
        {
            "needs": 10,
            "served_by_catalog": 4,
            "tier2_calls": 6,
            "tier2_products": 50,
            "tier2_guard_drops": 12,
            "tier2_served_branch_a": 2,
            "tier2_served_branch_b": 1,
        }
    )
    d = _catalog_delta(before)

    assert (d["tier2_served_branch_a"], d["tier2_served_branch_b"]) == (2, 1)
    assert (d["tier2_guard_drops"], d["tier2_products"]) == (12, 50)
    # 10 needs, 4 + 3 served -> 3 fell through to the open web.
    assert d["fallback_rate_pct"] == 30.0

    html = _short_line({"standalone_meta": {"catalog": d}})
    assert "served t1 4 · t2 3 of 10 needs" in html
    assert "branch a 2 · b 1" in html
    assert "guard drops 12 of 50 products" in html
    assert "fallback 30.0%" in html


def test_zeros_render_and_the_block_is_absent_when_catalog_did_not_run(monkeypatch):
    """Two halves of one contract. A clean drop must SAY "0" — a suppressed zero is
    indistinguishable from a counter that never ran, which is the state this pass corrects. But a
    run that never touched the retriever must render NOTHING, or a fabricated zero reads as
    "Catalog ran and found nothing"."""
    r = _FakeRetriever()
    _use_catalog(monkeypatch, r)
    before = _catalog_snapshot()

    # A harness run with an injected search_fn: the retriever is never called.
    assert _catalog_delta(before) is None
    assert "catalog {" not in _short_line({"standalone_meta": {"coverage": {}}})

    r.stats.update({"needs": 3, "served_by_catalog": 3})
    d = _catalog_delta(before)
    html = _short_line({"standalone_meta": {"catalog": d}})
    assert "tier2 calls 0" in html, "a clean drop says zero rather than going quiet"
    assert "guard drops 0 of 0 products" in html


def test_no_block_at_all_under_the_serpapi_engine(monkeypatch):
    """Presence is the signal. Under SerpAPI there is no such counter to report, and a zero would
    be a fabrication about an engine that was never asked to do anything."""
    _use_catalog(monkeypatch, _FakeRetriever(needs=5), engine="serpapi")
    assert _catalog_snapshot() is None
    assert _catalog_delta({"needs": 0}) is None


# --------------------------------------------------------------------------- #
# A1 / Problem 12 — the activity panel's own contract
#
# The week-level bookkeeping is exercised end to end in `test_mart_surface`, where the tool
# fixtures live. These pin the renderer's half.
# --------------------------------------------------------------------------- #


def test_the_panel_renders_exactly_the_slice_it_is_given():
    """The watermark lives on the run and the panel is a pure function of its slice. If it ever
    reaches for anything wider than its argument, Problem 12a is back."""
    history = [
        {"kind": "feedback", "message": "week one", "reply": "ok"},
        {"kind": "feedback", "message": "week two", "reply": "ok"},
        {"kind": "feedback", "message": "week three", "reply": "ok"},
    ]
    html = _activity_panel_html(history[1:2])
    assert "week two" in html
    assert "week one" not in html and "week three" not in html


def test_the_drop_turn_names_the_week_it_produced_only_when_told():
    """`-> wk N` is the label that stops the delta narrative (bottom of week N) and the change_rate
    number (header of week N+1) reading as unrelated facts. Absent when no week is named, so the
    plain `blended_feed` path is unchanged."""
    turn = [
        {
            "kind": "drop",
            "reply": "Here's your refreshed feed.",
            "delta": {"kept": 4, "new": 2, "dropped": 2, "moved": 1, "new_items": [], "dropped_items": []},
        }
    ]
    assert "feed regenerated &rarr; wk5" in _activity_panel_html(turn, produced_week=5)
    assert "&rarr;" not in _activity_panel_html(turn)

    # ...and ONLY the closing turn. A week's slice can hold the drop that created it as well as
    # the drop that closes it, and labelling both says a drop produced a week it did not.
    two = [dict(turn[0], reply="the drop that made this week"), dict(turn[0], reply="the drop that closed it")]
    html = _activity_panel_html(two, produced_week=5)
    assert html.count("&rarr; wk5") == 1
    # ...and it is the LAST one that carries it, not whichever came first.
    assert html.index("&rarr; wk5") > html.index("the drop that closed it")


def test_an_empty_slice_renders_no_panel_at_all():
    """A week whose reactions have not happened yet must render nothing, not an empty box — the
    first drop of every run is in that state until the user touches a card."""
    assert _activity_panel_html([]) == ""


# --------------------------------------------------------------------------- #
# WIRING — the block reaching the report, not just being computed
#
# Every counter this pass adds was already COMPUTED correctly somewhere before the pass started.
# What was missing was a consumer. So the tests that matter most are the ones that follow a value
# from where it is produced to where a reviewer reads it, and `standalone_meta` is an EXPLICIT KEY
# LIST — precisely how `signal_effect` was silently dropped at the blend layer for a full round
# while `build_feed` emitted it correctly.
# --------------------------------------------------------------------------- #


def test_the_catalog_block_travels_from_build_feed_to_the_rendered_judge_line(monkeypatch):
    """End to end through the real `build_feed`, not the helpers in isolation.

    The retriever is faked at the factory seam and its counters are bumped from inside the injected
    search_fn, which is what a real Catalog-served need does. This is the only test that would fail
    if the meta key were dropped between `build_feed` and the renderer.
    """
    import utils.config as config
    from services.mart.harness.feed import build_feed
    from services.mart.harness.specs import ProductSpec

    monkeypatch.setattr(config, "SHOPIFY_LOCAL_INDEX_ENABLED", False)
    r = _FakeRetriever(needs=100, served_by_catalog=90)  # a process that has already served 90
    _use_catalog(monkeypatch, r)

    def _search(query, brands, max_results, start, max_price=None, **_kw):
        r.stats.update({"needs": 1, "served_by_catalog": 1, "tier2_products": 5, "tier2_guard_drops": 2})
        return [
            {
                "product_id": "p1",
                "title": "Filson Mackinaw Cruiser",
                "brand": "Filson",
                "price": "$80.00",
                "currency": "USD",
                "image_url": "https://img/x.jpg",
                "product_url": "https://brand.com/p1",
                "source": "brand.com",
            }
        ]

    need = ProductSpec(
        spec_id="n1",
        query="a jacket",
        intent="open",
        category="outerwear",
        constraints={"budget_max": 200, "currency": "USD"},
        user_context={"taste_identity": "x"},
    )
    res = asyncio.run(build_feed([need], "raw_serpapi", search_fn=_search, with_taste=False, resolve_links=False))

    cat = res["catalog"]
    assert cat["needs"] == 1, "THIS drop's needs, not the process's 101"
    assert cat["served_by_catalog_tier1"] == 1
    assert (cat["tier2_guard_drops"], cat["tier2_products"]) == (2, 5)
    assert cat["fallback_rate_pct"] == 0.0

    # ...and it survives the trip to the line a reviewer actually reads.
    assert "served t1 1 · t2 0 of 1 needs" in _short_line({"standalone_meta": {"catalog": cat}})


def test_demotions_reads_the_same_decay_seam_as_every_other_score(monkeypatch):
    """`demotions` must go through `decay_score`, not around it — which means it also has to honour
    the determinism switch.

    Both halves are asserted, and the FIRST one is the one that matters for validation:
    `EURA_MART_DISABLE_SCORE_DECAY` exists because read-time decay makes output a function of the
    wall clock, and the protocol averages five runs. A new state-block field that quietly decayed
    while the switch was on would make the artifact irreproducible in exactly the metric the switch
    was added to stabilise. (Written as a failing test first: the local .env sets the switch, so
    the naive "an aged signal fades" assertion was wrong about this environment, not about the
    code.)"""
    import utils.config as config

    m = _mart([_item("Blazer", "Aime Leon Dore", "nordstrom.com")])
    _signal(m, "negative", "Blazer", "nordstrom.com")
    m.brand_scores["aime_leon_dore"]["ts"] = "2020-01-01T00:00:00+00:00"  # far past any horizon
    # R5 Pass E (36d): the DECAY half of this pin moved to the tag channel, because brand scores no
    # longer fade at all and a brand-only exemplar would assert "does not fade" against a constant
    # — passing whether or not `demotions` still went through the seam. The property under test,
    # that it goes THROUGH `decay_score` rather than around it, is unchanged and needs a channel
    # where the seam has a visible effect.
    m._score("workwear", -3.0)
    m.tag_scores["workwear"]["ts"] = "2020-01-01T00:00:00+00:00"

    monkeypatch.setattr(config, "EURA_MART_DISABLE_SCORE_DECAY", True)
    assert m.state_view()["demotions"] == {
        "brand:aime_leon_dore": -W_BRAND_DISLIKE,
        "tag:workwear": -3.0,
    }, "under the determinism switch a demotion must NOT fade, or a 5-run average stops being one"

    monkeypatch.setattr(config, "EURA_MART_DISABLE_SCORE_DECAY", False)
    # The tag demotion fades out of the view; the brand demotion is durable by ruling and stays.
    assert m.state_view()["demotions"] == {"brand:aime_leon_dore": -W_BRAND_DISLIKE}, (
        "with decay live, a faded TAG demotion is not an active one — and a brand one never fades"
    )
    assert m.state_view()["away_scores"] == {}, "and away_scores agrees — one seam, not two"


# --------------------------------------------------------------------------- #
# A4a follow-up — the two tail shapes CD's validation slice surfaced (board id 5)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        # Both shipped on LOOK cards, which briefly read as a third path bypassing the normaliser.
        # It is not one: looks and standalone pieces share `_card`, which already normalises. These
        # two tails simply had no rule.
        (
            "Calvin Klein Men's Slim-Fit Stretch Dress Shirt - White / M",
            "Calvin Klein Men's Slim-Fit Stretch Dress Shirt - White",
        ),
        (
            "Aime Leon Dore x New Balance Leather Athletic Sneakers in White, Men's 14",
            "Aime Leon Dore x New Balance Leather Athletic Sneakers in White",
        ),
    ],
)
def test_the_two_tails_from_cds_validation_slice(raw, want):
    """The colour is KEPT and only the size stripped, following the R4 belt case
    ("| Classic Brown"): a colour describes the garment, a size describes the listing."""
    assert _display_title(raw) == want


@pytest.mark.parametrize(
    "clean",
    [
        # A numeric branch on the slash rule was measured eating the model name outright — the same
        # over-reach as the whitespace-led SKU rule CD caught at board id 3, so the slash rule takes
        # LETTER sizes only.
        "Nike Air Force 1 / 07",
        "Comme des Garcons PLAY / Converse",
        # A gendered number with no delimiter in front of it is a model, not a size.
        "Red Wing Heritage Mens 875",
    ],
)
def test_the_new_tails_do_not_eat_a_model_name(clean):
    assert _display_title(clean) == clean


def test_the_turn_view_lists_no_longer_bypass_the_normaliser():
    """THE FOURTH BYPASS (CD board id 5). `feed_digest` and `saved` both read the raw title, so
    `ALD / New     Balance       475` came back with its space runs intact on every turn — and this
    is the surface CD reads on every call of an arc, more often than the report itself."""
    from mart_mcp.server import _turn_view

    class _M:
        feed = {"feed": [{"type": "item", "title": "ALD  /  New     Balance    475"}]}
        saved_collection = [{"title": "Filson  Mackinaw   Cruiser, Size L", "brand": "Filson", "price": "$350"}]

        def state_view(self):
            return {}

    view = _turn_view(_M(), None)
    assert view["feed_digest"]["items"] == ["[item] ALD / New Balance 475"]
    assert view["saved"][0].startswith("Filson Mackinaw Cruiser |"), view["saved"][0]


# --------------------------------------------------------------------------- #
# CD board id 7 — the four rulings
# --------------------------------------------------------------------------- #


def test_the_five_discriminating_counters_render_and_stay_sparse(monkeypatch):
    """CD ruling on item 3. Eight counters that show a zero without showing WHY the zero happened
    are the same instrument failure this pass exists to fix, one counter over: CD's slice read
    `tier2 calls 0` on every drop and the block could not say whether that was the taxonomy gate, a
    tier-2 transport failure, a tier-1 failure that skipped tier 2 entirely, or no routable brand.

    Sparse, not always-on: five permanent zeros beside the fixed counters would make a healthy drop
    read as though five things went wrong."""
    r = _FakeRetriever()
    _use_catalog(monkeypatch, r)
    before = _catalog_snapshot()

    r.stats.update({"needs": 4, "served_by_catalog": 1})  # 3 fell back, nothing explains it yet
    clean = _catalog_delta(before)
    assert clean["why"] == {}
    assert "why {" not in _short_line({"standalone_meta": {"catalog": clean}})

    r.stats.update({"needs": 4, "served_by_catalog": 1, "tier2_error": 2, "catalog_error": 1})
    d = _catalog_delta(before)
    assert d["why"] == {"tier2_error": 2, "catalog_error": 1}
    line = _short_line({"standalone_meta": {"catalog": d}})
    assert "why {catalog_error 1, tier2_error 2}" in line
    assert "tier2_skipped_unmapped" not in line, "a reason that did not happen is not a reason"


@pytest.mark.parametrize(
    "term",
    [
        "AIME LEON DORE",
        "  Nike  ",
        "J.Crew",
        "Rugged Workwear",
        "NOTHING FLASHY",
        "New Balance",
        "Chelsea Boots",
        "SNEAKERS",
    ],
)
def test_every_score_key_is_written_in_the_form_the_reader_looks_for(term):
    """CD ruling on item 4. The write path stores whatever `_score_targets` produced; `score_for`
    lowercases on read. Measured across the producers, the two have never disagreed — every key
    comes back a canonical slug or graph tag — so the asymmetry is LATENT, not live, and neither
    Pass C step 17 nor Pass E step 35 is investigating the wrong thing on its account.

    This guard is what keeps it latent. If a future `_score_targets` change emits mixed case, a
    demotion starts being written that the scorer can never read, and it fails here rather than
    surfacing as an unexplained scoring gap two passes later."""
    from services.mart.harness.mart import _cat_targets, _score_targets

    for _kind, key in [*_score_targets(term), *_cat_targets(term)]:
        assert key == str(key).strip().lower(), f"{term!r} wrote a key the reader cannot find: {key!r}"
