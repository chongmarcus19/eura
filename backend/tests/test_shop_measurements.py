"""She said "five inches in seam" and got Champion shorts with no inseam anywhere in the data.

Prod 2026-08-31:

    USER: "Can you find me shorts that are five inches in seam?"
    EURA: "Two Champion options worth looking at — the black woven short at $30 is the
           straightforward pick..."

The search ran as `shorts with five inches in seam`; retrieval reduced the need to `shorts`;
`_query_constraints` extracted slot, colour, material and subtype and NO NUMBERS AT ALL, so
nothing ever checked an inseam. She recommended with full confidence against a constraint the
system had never represented.

TWO THINGS ARE PINNED HERE.

1. Extraction, including the spoken form. "five inches in seam" is what ASR produces — the number
   spelled out and "inseam" split in half — so a digits-only regex would have missed the exact
   utterance that caused this.

2. That "I could not verify it" stays a different sentence from "there is none of it".
   `misses["colour"]` means nothing is red, a fact about the shelf. An unverified inseam is a fact
   about the LISTINGS: it may well be five inches, nobody wrote it down. Claiming otherwise is the
   opposite error to the one that shipped, and just as wrong.

Run:  cd backend && pytest tests/test_shop_measurements.py -q
"""

from __future__ import annotations

import pytest

import utils.config as cfg
from services.mart import recommend as rec


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query,expected",
    [
        # The verbatim prod utterance.
        ("Can you find me shorts that are five inches in seam?", {"inseam": 5}),
        ('5" inseam shorts', {"inseam": 5.0}),
        ("shorts with a 7 inch inseam", {"inseam": 7.0}),
        ("inseam of 5", {"inseam": 5.0}),
        ("trousers with a 32 inch waist", {"waist": 32.0}),
        # Nothing stated -> nothing extracted. Most shop turns take this path.
        ("shorts", {}),
        ("find me some oxford shirts", {}),
        ("", {}),
    ],
)
def test_query_measurements(query, expected):
    assert rec._query_measurements(query) == expected


def test_the_spoken_form_is_the_one_that_matters():
    """A digits-only regex would miss the exact utterance this file exists for."""
    assert rec._query_measurements("five inches in seam") == {"inseam": 5}


@pytest.mark.parametrize(
    "title,expected",
    [
        ('Baggies 5" Shorts', True),
        ("7-Inch Chino Short", False),
        # Silence is not a denial. This is the common case and it must never read as False.
        ("Champion Woven Short", None),
        ("Men's Cooling Pocket Workwear Short", None),
    ],
)
def test_title_states_measurement(title, expected):
    assert rec._title_states_measurement(title, "inseam", 5.0) is expected


# ---------------------------------------------------------------------------
# Enforcement — rank, report, and drop only toward something better
# ---------------------------------------------------------------------------


def _p(title):
    from services.mart.harness.engine import Product
    from services.mart.retrieval.base import blank_product

    row = blank_product("serpapi")
    row.update(title=title, brand="Brand", source="Store", price="$30.00", product_url="https://x/1")
    return Product.from_raw(row)


def test_a_verified_match_ranks_first():
    products = [_p("Champion Woven Short"), _p('Baggies 5" Shorts'), _p("Everyday Short")]
    ranked, unverified = rec._apply_measurements(products, {"inseam": 5.0})
    assert ranked[0].title == 'Baggies 5" Shorts'
    assert unverified == {}


def test_a_verified_mismatch_is_dropped_only_when_a_match_exists():
    products = [_p("7-Inch Chino Short"), _p('Baggies 5" Shorts')]
    ranked, _ = rec._apply_measurements(products, {"inseam": 5.0})
    assert [p.title for p in ranked] == ['Baggies 5" Shorts']


def test_a_mismatch_survives_when_it_is_the_only_thing_stated():
    """A 7" short is still the closest thing to a 5" ask that anyone is selling."""
    products = [_p("7-Inch Chino Short"), _p("Champion Woven Short")]
    ranked, unverified = rec._apply_measurements(products, {"inseam": 5.0})
    assert len(ranked) == 2
    assert unverified == {"inseam": 5.0}


def test_nothing_stated_changes_nothing_and_reports_it():
    """The prod case. Order untouched, and the narrator is told it could not be confirmed."""
    products = [_p("Champion Woven Short"), _p("Gunfighter Mesh Short")]
    ranked, unverified = rec._apply_measurements(products, {"inseam": 5.0})
    assert [p.title for p in ranked] == ["Champion Woven Short", "Gunfighter Mesh Short"]
    assert unverified == {"inseam": 5.0}


# ---------------------------------------------------------------------------
# The report, end to end
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_report_carries_unverified_separately_from_misses(monkeypatch):
    monkeypatch.setattr(
        "services.mart.harness.engine.run_spec_through_engine",
        lambda *a, **k: [_p("Champion Woven Short"), _p("Gunfighter Mesh Short")],
    )
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_MEASUREMENT_REPORT", True)

    report: dict = {}
    cards = await rec.recommend_products("shorts that are five inches in seam", resolve_links=False, report=report)

    assert len(cards) == 2, "an unverifiable constraint must never empty the result"
    assert report["unverified"] == {"inseam": 5.0}
    assert report["misses"] == {}, "unverified is NOT a miss — different sentence"


@pytest.mark.asyncio
async def test_a_query_with_no_measurement_is_byte_identical(monkeypatch):
    monkeypatch.setattr(
        "services.mart.harness.engine.run_spec_through_engine",
        lambda *a, **k: [_p("Champion Woven Short")],
    )
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)

    report: dict = {}
    await rec.recommend_products("shorts", resolve_links=False, report=report)
    assert report["unverified"] == {}


def test_a_turn_with_no_measurement_never_touches_the_constraint_reader(monkeypatch):
    """`_query_constraints` has NEVER run in production — EURA_SHOP_CONSTRAINT_ENFORCEMENT is
    default-OFF and unset there — so it must not be dragged onto the hot path to fetch
    measurements.

    An earlier cut of this change hoisted the whole call above the flag so both passes could
    share it, which quietly put slot_of / detected_color / _lossy_subtype on every shop turn. A
    raise in any of them would kill a working commerce turn to compute a constraint nobody was
    going to enforce. Pinned by making the function explode: if it is reached, this fails.
    """

    def _explode(_query):
        raise AssertionError("_query_constraints reached with enforcement off")

    monkeypatch.setattr(rec, "_query_constraints", _explode)
    monkeypatch.setattr(cfg, "EURA_SHOP_CONSTRAINT_ENFORCEMENT", False)

    # The measurement reader is a self-contained regex over the query and carries none of that.
    assert rec._query_measurements("find me some oxford shirts") == {}


@pytest.mark.asyncio
async def test_the_measurement_pass_is_skipped_when_nothing_was_stated(monkeypatch):
    """No number in the query -> no ranking pass at all, not a pass over an empty dict."""
    called: list = []
    monkeypatch.setattr(
        "services.mart.harness.engine.run_spec_through_engine",
        lambda *a, **k: [_p("Champion Woven Short")],
    )
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)
    monkeypatch.setattr(rec, "_apply_measurements", lambda p, w: called.append(w) or (p, {}))

    await rec.recommend_products("shorts", resolve_links=False)
    assert called == [], "no measurement in the query means no measurement pass"

    await rec.recommend_products("shorts with a 5 inch inseam", resolve_links=False)
    assert called == [{"inseam": 5.0}]
