"""R4 Pass A — Problems 11, 12 and 13.

11: raw merchant metadata reaching the card title.
12: the interest signal returning an empty reply.
13: one brand held two ledger buckets because two merchants spelled it differently.

Offline — pure functions, no network.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from mart_mcp.server import _display_title
from services.mart.harness.mart import _clean_bucket, _fold_key, _merge_spelling

# --- Problem 11: display titles -----------------------------------------------------------------


def test_the_observed_belt():
    """Richard wk3/wk9 — colour, size, waist in two unit systems, and a trailing bare token."""
    raw = 'Vegetable Tanned Leather Belt | Classic Brown - XXXL - Waist 126-136 cm / 50"-54" / No'
    assert _display_title(raw) == "Vegetable Tanned Leather Belt | Classic Brown"


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        # every one of these is a real row from the reports on disk
        (
            "Flint and Tinder Men's American Heavyweight Pocket T-Shirt in Almond, Size L",
            "Flint and Tinder Men's American Heavyweight Pocket T-Shirt in Almond",
        ),
        (
            "COS Men's Raw Denim Regular-Fit Straight-Leg Pants in Indigo | Cotton | Size: 38R",
            "COS Men's Raw Denim Regular-Fit Straight-Leg Pants in Indigo",
        ),
        (
            "BEAMS JAPAN 2 Way Canvas Tote Bag in Indigo | END Clothing",
            "BEAMS JAPAN 2 Way Canvas Tote Bag in Indigo",
        ),
        (
            "Charles Tyrwhitt Men's Slim-Fit Non-Iron Solid Dress Shirt - White - Size 17.5 34",
            "Charles Tyrwhitt Men's Slim-Fit Non-Iron Solid Dress Shirt - White",
        ),
        ("Cotton Bucket Hat Green - One size", "Cotton Bucket Hat Green"),
        ('Aime Leon Dore X 996 "Black" - 10.5', 'Aime Leon Dore X 996 "Black"'),
        (
            "Flint and Tinder Men's Fine Merino Crewneck Sweater in Olive, Size XL, Merino Wool",
            "Flint and Tinder Men's Fine Merino Crewneck Sweater in Olive",
        ),
    ],
)
def test_spec_tails_are_peeled(raw, want):
    assert _display_title(raw) == want


@pytest.mark.parametrize(
    "clean",
    [
        "Filson Mackinaw Cruiser",
        "Taylor Stitch The Democratic Jean in Organic Selvage",
        "Red Wing Iron Ranger Boot",
        "Stan Ray OG Painter Pant",
        # a colour and a fabric that are part of the product NAME, not an appended spec field
        "Buck Mason Pima Cotton Curved Hem Tee",
        "Rogue Territory Waxed Canvas Supply Jacket",
    ],
)
def test_a_clean_title_is_returned_byte_identical(clean):
    """The normalizer only ever strips a TRAILING delimited spec segment. If it starts rewriting
    ordinary titles it has stopped being conservative."""
    assert _display_title(clean) == clean


def test_truncation_is_the_last_resort_not_the_mechanism():
    long_but_descriptive = "Taylor Stitch The Ojai Jacket in Aged Penny Chipped Canvas with Blanket Lining"
    assert _display_title(long_but_descriptive) == long_but_descriptive  # 78 chars, kept whole
    assert _display_title(long_but_descriptive + " and More Words Besides").endswith("…")


def test_empty_and_blank_are_safe():
    assert _display_title("") == ""
    assert _display_title(None) == ""
    assert _display_title("   ") == ""


def test_display_only_the_raw_title_is_never_mutated():
    """The identity key reads `it['title']`; change_rate 1.75 depends on it. The normalizer takes a
    value and returns a value — it must not be wired anywhere that writes back."""
    item = {"title": "Filson Cruiser, Size L"}
    _display_title(item["title"])
    assert item["title"] == "Filson Cruiser, Size L"


# --- Problem 13: one brand, one bucket ------------------------------------------------------------


def test_the_observed_spellings_fold_together():
    """Anonymousism logged as `anonymousism` at wk4/7/9 and `anonymous ism` at wk5/10."""
    assert _fold_key("anonymousism") == _fold_key("Anonymous Ism") == "anonymousism"


@pytest.mark.parametrize(
    ("a", "b"),
    [("Red Wing", "redwing"), ("A.P.C.", "APC"), ("The North Face", "thenorthface")],
)
def test_real_spelling_variants_merge(a, b):
    assert _fold_key(a) == _fold_key(b)


@pytest.mark.parametrize(
    ("a", "b"),
    [("muted earthy tones", "rugged casual"), ("workwear", "streetwear"), ("Noah", "Nautica")],
)
def test_distinct_terms_stay_distinct(a, b):
    assert _fold_key(a) != _fold_key(b)


def test_the_second_spelling_counts_into_the_first_bucket():
    bucket: dict[str, int] = {}
    for spelling in ("Anonymousism", "Anonymous Ism", "anonymousism"):
        key = _merge_spelling(bucket, spelling)
        bucket[key] = bucket.get(key, 0) + 1
    assert bucket == {"Anonymousism": 3}  # one bucket, and the FIRST spelling keeps the label


def test_first_spelling_wins_the_label_so_the_panel_stays_readable():
    """The ledger term is read back to the user. Unifying the count must not rewrite the display
    into a mangled fold — "Aimé Leon Dore" must never render as `aimleondore`."""
    bucket = {"Aimé Leon Dore": 2}
    assert _merge_spelling(bucket, "Aime Leon Dore") == "Aimé Leon Dore"


def test_a_state_persisted_with_both_spellings_collapses_on_hydration():
    """Without this, a ledger split before the fix stays split forever."""
    out = _clean_bucket({"anonymousism": 2, "anonymous ism": 3})
    assert len(out) == 1
    assert sum(out.values()) == 5


def test_terms_with_no_alphanumerics_never_merge_with_each_other():
    """Every all-punctuation term folds to "", so merging on that key would collapse unrelated
    entries. The function only ever merges two spellings of ONE thing."""
    bucket = {"!!!": 1}
    assert _merge_spelling(bucket, "???") == "???"
    assert _fold_key("!!!") == _fold_key("???") == ""
