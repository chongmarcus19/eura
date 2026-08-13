"""R6 parity D1 — the title rules reach the SHOP card too, and identity still reads the raw one.

C4 put `display_title` on the two renderers anyone had counted: the app's `app_feed` and the
harness report. The parity check found a THIRD — the voice shop turn builds its own card in
`recommend._card`, which the sidecar pushes to `ShopProductStrip`. It shipped the raw merchant
string, so the same product carried one name on the Mart feed and another on the strip, and Eura
read the raw one out loud (the narration summary reads this same field).

WHAT THESE TESTS PIN, and why each is here rather than trusting the shared function:
  1. the wiring — `_card` actually calls `display_title` (a re-import or a refactor that drops the
     call is the failure mode this catches; the function's own rules are C4's tests, not ours)
  2. THE GATE C4 SET, re-asserted on this door — a model number is not a SKU. `_card` is a
     different call site with a different upstream (SerpAPI + Catalog rows via the shop engine),
     so "996 survives in app_feed" is not evidence about this path.
  3. the SPLIT — `classify_source` must keep receiving the RAW title. It reads the title as a
     MERCHANT-NAME signal, and cleaning is precisely what strips the merchant tail it looks for.
     A future edit that "tidies" `_card` by cleaning once at the top would silently move a
     low-credibility source into the ok tier, which no display test would ever see.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.mart import recommend as rc


class _P:
    """The engine `Product` surface `_card` reads — a dataclass in production."""

    def __init__(self, title: str, *, source: str = "Nordstrom", brand: str = "Filson") -> None:
        self.title = title
        self.brand = brand
        self.raw_price = "$120"
        self.source = source
        self.product_url = "https://example.com/p"
        self.image_url = "https://example.com/i.jpg"
        self.category = "outerwear"
        self.immersive_token = ""


# ---------------------------------------------------------------------------
# 1. the wiring
# ---------------------------------------------------------------------------

STRIPPED = [
    # (raw merchant title, what the card must show)
    ("[26174046] Mens CLARKS DESERT COAL", "Mens CLARKS DESERT COAL"),
    ("Timberland Felpe Uomo | TB0A6VG6", "Timberland Felpe Uomo"),
    ("Filson Mackinaw Wool Cruiser +3 colors", "Filson Mackinaw Wool Cruiser"),
    ("Filson Mackinaw Wool Cruiser - Navy, Men's 32", "Filson Mackinaw Wool Cruiser - Navy"),
]


@pytest.mark.parametrize(("raw", "shown"), STRIPPED)
def test_card_title_is_cleaned(raw: str, shown: str) -> None:
    assert rc._card(_P(raw))["title"] == shown


# ---------------------------------------------------------------------------
# 2. the gate — model numbers survive this door too
# ---------------------------------------------------------------------------

MODEL_NUMBERS = [
    "New Balance Made in USA 996",
    "Levi's 501 Original Fit",
    "Red Wing 8111 Iron Ranger",
    "UB301 Straight Fit",
    "Nike Air Force 1 / 07",
    "3sixteen RS-203x",
]


@pytest.mark.parametrize("title", MODEL_NUMBERS)
def test_model_numbers_survive_the_shop_card(title: str) -> None:
    assert rc._card(_P(title))["title"] == title


# ---------------------------------------------------------------------------
# 3. the split — classification still reads the RAW title
# ---------------------------------------------------------------------------


def test_classify_source_receives_the_raw_title(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def _spy(source: str, url: str, brand: str, title: str) -> str:
        seen.append(title)
        return "unclassified"

    monkeypatch.setattr(rc, "classify_source", _spy)
    raw = "Filson Mackinaw Wool Cruiser | SKU-88421"
    card = rc._card(_P(raw))

    assert seen == [raw], "classification must see the merchant string, not the cleaned one"
    assert card["title"] == "Filson Mackinaw Wool Cruiser"


def test_resale_label_still_lands_on_a_cleaned_card() -> None:
    """The `source_type` display flag is computed off the raw title and must survive the clean —
    a secondhand pick Eura frames as 'this one's on Grailed' still has to be labelled."""
    card = rc._card(_P("Filson Mackinaw Wool Cruiser | TB0A6VG6", source="Grailed"))
    assert card["source_type"] == "resale"
    assert card["title"] == "Filson Mackinaw Wool Cruiser"


def test_empty_and_missing_titles_do_not_raise() -> None:
    """`display_title` never renders nothing, and a titleless row must still produce a card —
    `push_shop_products` drops title-and-brand-less rows itself (hume.py), one layer down."""
    assert rc._card(_P(""))["title"] == ""
    assert rc._card(_P("   "))["title"] == ""
