"""R6 C4 — an unreadable card is not a product listing, and a model number is not a SKU.

TWO DEFECTS, TWO MECHANISMS, deliberately kept apart (CD board id 1):
  * a NON-LATIN title is unreadable and no stripping fixes it -> DROP, at the blend layer
  * a Latin title with SKU/size residue is readable but ugly  -> STRIP, at the display layer

THE FIXTURE SET BELOW IS THE GATE ON THIS COMMIT. Per spec: "MODEL NUMBERS SURVIVE INTACT... THIS
FIXTURE SET IS THE GATE ON THE DISPLAY COMMIT — no merge without it green." In menswear the model
number IS the product identity (996, 501, 8111, UB301), and strip-and-keep have the same shape. A
naive trailing-alphanumeric rule mangles sneaker and denim titles across the whole feed — a broader
regression than the defect it fixes, landing on exactly the good pulls.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.mart.app_feed import serialize_item, serialize_look_item
from services.mart.display_title import display_title
from services.mart.garment_vocab import has_usable_name, is_readable_script

# ---------------------------------------------------------------------------
# THE GATE — model numbers survive
# ---------------------------------------------------------------------------

MODEL_NUMBERS = [
    "New Balance Made in USA 996",
    "Levi's 501",
    "Levi's 517",
    "UB301 Straight Fit",
    "UB321 Straight Fit",
    "UB801 Relaxed Straight Fit",
    "Red Wing 8111 Iron Ranger",
    "Red Wing 875",
    "Richardson 111",
    "ALD New Balance 650R",
    "New Balance RC56",
    "New Balance 475",
    # Not in CD's list, added from the corpus: both are real product names that a whitespace-led
    # SKU rule would have eaten, and `catalog_mapper`'s docstring names them as the reason
    # `need_category` is stamped rather than parsed.
    "3sixteen RS-203x ~ Relaxed Straight",
    "Schott 370",
]


@pytest.mark.parametrize("title", MODEL_NUMBERS)
def test_model_numbers_render_unchanged(title):
    """THE MERGE GATE. If this parametrisation goes red, the commit does not ship."""
    assert display_title(title) == title


# ---------------------------------------------------------------------------
# The strips
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        # rule 3 — trailing SKU, delimiter-led
        ("MENS CLASSIC CREW NECK TEE - B6U014CRPC", "MENS CLASSIC CREW NECK TEE"),
        ("Timberland Felpe Uomo | TB0A6VG6", "Timberland Felpe Uomo"),
        # rule 2 — bracketed SKU prefix
        ("[26174046] Mens CLARKS DESERT COAL - BRITISH TAN", "Mens CLARKS DESERT COAL - BRITISH TAN"),
        # the pre-existing leading "NNNN - " field separator, unregressed by the move
        ("6042 - Arsenal Cargo Pants", "Arsenal Cargo Pants"),
        # rule 4 — variant counts / merchandising
        ("Merino Crew +3 colors", "Merino Crew"),
        ("Fisherman Beanie plus 2 more colours", "Fisherman Beanie"),
        # rule 5 — whitespace-led size tokens
        ("Vibram Mens Leather Lace Up Work Boots Brown Size 10.5", "Vibram Mens Leather Lace Up Work Boots Brown"),
        ("Men's Leather Casual Belt Dark Brown Regular Size 32", "Men's Leather Casual Belt Dark Brown Regular"),
        ("Slim Fit Jean 28x30", "Slim Fit Jean"),
    ],
)
def test_metadata_residue_is_stripped(raw, want):
    assert display_title(raw) == want


def test_a_whitespace_led_trailing_sku_ships_unstripped_MARCUS_CALL():
    """SURFACED, NOT GUESSED — the spec's own instruction for an ambiguous case.

    CD's spec lists `Dubinik Regular Fit03-51` as MUST-STRIP. `Fit03-51` is structurally identical
    to `RS-203x`, a real 3sixteen product name, and nothing at display time can separate them: the
    delimiter is the only guard, and this one has none. So the trailing-SKU rule is delimiter-led
    (the third time this rule set has been narrowed for exactly this reason) and the residue here is
    only what the pre-existing R4 size-tail rule already removed.

    Pinned as CURRENT BEHAVIOUR. Changing it needs brand-graph knowledge, not a bigger regex.
    """
    assert display_title("Dubinik Regular Fit03-51") == "Dubinik Regular Fit03"


@pytest.mark.parametrize("title", ["83605 Irish Setter Men's Ashby", "83907 Irish Setter"])
def test_irish_setter_ships_unstripped_RULING_4(title):
    """Board id 6 ruling 4 REMOVED these from the MUST-STRIP list, reversing board id 1.

    Irish Setter 83907 and Red Wing 8111 are the same shape and opposite calls — the two are the
    same parent selling by model number — so leading digits alone cannot decide it without brand
    knowledge. Do not "fix" this without a ruling; the conflict is the point of the test name.
    """
    assert display_title(title) == title


# ---------------------------------------------------------------------------
# Unregressed — R4 / R5 Pass A behaviour survived the move
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("Nomad Chino - Final Sale", "Nomad Chino"),
        ("Heavyweight Tee NWT", "Heavyweight Tee"),
        ("Merino  Crew   Sweater", "Merino Crew Sweater"),
        (
            "Vegetable Tanned Leather Belt | Classic Brown - XXXL",
            "Vegetable Tanned Leather Belt | Classic Brown",
        ),
        ("Oxford Shirt - White / M", "Oxford Shirt - White"),
        ("Wool Tailored Trouser (36W X 29.5L)", "Wool Tailored Trouser"),
    ],
)
def test_existing_rules_unregressed_by_the_move(raw, want):
    assert display_title(raw) == want


def test_an_entirely_spec_title_returns_the_raw_string_not_nothing():
    """The never-render-nothing floor. Dropping is `_drop_unnamed`'s job, not the renderer's."""
    assert display_title("- XXXL") == "- XXXL"
    assert display_title("") == ""
    assert display_title(None) == ""


def test_the_mcp_alias_is_the_same_function():
    """~20 tests and both card renderers import the private name. One rule set, one object."""
    from mart_mcp.server import _display_title

    assert _display_title is display_title


# ---------------------------------------------------------------------------
# The DROP half — non-Latin script
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "title",
    [
        "パタゴニア コーデュロイ チノパン XL 55920",  # the observed Patagonia case
        "Пальто шерстяное",
        "남성 재킷",
    ],
)
def test_non_latin_titles_are_dropped_not_rendered(title):
    assert not is_readable_script(title)
    assert not has_usable_name(title)


@pytest.mark.parametrize("title", ["Café Racer Jacket", "Piñata Knit Sweater", "Timberland Felpe Uomo"])
def test_accented_latin_is_readable(title):
    """The bar is the SCRIPT, not the character set — and the Italian case is Latin, which is why
    it needs the trailing-SKU rule instead. Two defects, two mechanisms."""
    assert is_readable_script(title) and has_usable_name(title)


# ---------------------------------------------------------------------------
# The app surface — the whole reason this commit exists
# ---------------------------------------------------------------------------


def test_the_app_response_carries_the_cleaned_title():
    """Before R6 C4 this was the raw string, so every rule above was report-only."""
    out = serialize_item({"title": "Timberland Felpe Uomo | TB0A6VG6", "source": "S", "product_id": "p1"})
    assert out["title"] == "Timberland Felpe Uomo"


def test_a_look_piece_is_cleaned_too():
    out = serialize_look_item({"title": "Merino Crew +3 colors", "source": "S", "product_id": "p2"})
    assert out["title"] == "Merino Crew"


def test_identity_is_computed_off_the_raw_title():
    """The bookmark hazard. `_product_id_of` falls back to a hash of (title, source), so cleaning
    before hashing would re-key every synthetic bookmark and orphan the saves behind them."""
    entry = {"title": "Timberland Felpe Uomo | TB0A6VG6", "source": "S"}  # no product_id -> synthetic
    cleaned = serialize_item(entry)
    same_raw = serialize_item(dict(entry))
    already_clean = serialize_item({"title": "Timberland Felpe Uomo", "source": "S"})

    assert cleaned["product_id"] == same_raw["product_id"]
    assert cleaned["title"] == already_clean["title"]
    # ...but they are DIFFERENT products by identity, and must stay so.
    assert cleaned["product_id"] != already_clean["product_id"]


def test_a_real_serpapi_id_still_wins_over_the_hash():
    out = serialize_item({"title": "Merino Crew +3 colors", "source": "S", "product_id": "serp123"})
    assert out["product_id"] == "serp123"


# ---------------------------------------------------------------------------
# The DROP, through the blend rather than through the predicate
# ---------------------------------------------------------------------------


def test_a_non_latin_item_is_actually_dropped_from_the_blend():
    """`has_usable_name` returning False is the predicate; this is the CONSEQUENCE. The drop
    happens at `_drop_unnamed`, and the count has to reach `short_reasons` — an item that vanishes
    silently is the same unaccountable gap as the card the rule exists to stop."""
    from services.mart.harness.feed_blend import _drop_unnamed

    entries = [
        {"title": "Merino Crew Sweater", "source": "S"},
        {"title": "パタゴニア コーデュロイ チノパン XL 55920", "source": "kon nichiwa mart"},
        {"title": "Oxford Shirt", "source": "S"},
    ]
    kept, dropped = _drop_unnamed(entries)
    assert dropped == 1
    assert [e["title"] for e in kept] == ["Merino Crew Sweater", "Oxford Shirt"]


def test_a_bare_sku_is_still_dropped_after_the_script_check_was_added():
    """R5 Pass A's original reason for this rule. Widening the predicate must not narrow it."""
    from services.mart.harness.feed_blend import _drop_unnamed

    kept, dropped = _drop_unnamed([{"title": "8438", "source": "schott n.y.c."}])
    assert (kept, dropped) == ([], 1)


def test_a_look_piece_keeps_identity_off_the_raw_title_too():
    """`serialize_item` has this assertion; the look path is a SECOND call site with its own
    `_product_id_of`, and a cleaned title reaching the hash there would orphan look-piece
    bookmarks exactly the same way."""
    raw = {"title": "Merino Crew +3 colors", "source": "S"}  # no product_id -> synthetic
    cleaned = serialize_look_item(raw)
    already_clean = serialize_look_item({"title": "Merino Crew", "source": "S"})
    assert cleaned["title"] == already_clean["title"] == "Merino Crew"
    assert cleaned["product_id"] != already_clean["product_id"]


def test_the_response_title_is_always_a_string_never_null():
    """A contract shift worth pinning: `serialize_item` used to pass `entry.get("title")` through,
    so a title-less entry produced `None` in the API response. `display_title` normalises to "".
    Safer (the iOS app never sees a null), but it IS a change, and the never-remove-fields rule in
    api/CLAUDE.md makes response shape load-bearing."""
    for entry in ({"source": "S"}, {"title": None, "source": "S"}, {"title": "   ", "source": "S"}):
        out = serialize_item(entry)
        assert out["title"] == "" and isinstance(out["title"], str)
