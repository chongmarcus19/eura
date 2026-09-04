"""A brand the user names must reach the search, on the FIRST turn of a hunt.

Prod 2026-09-04, 18:22:12 — one turn, one dropped token, the whole brand path lost:

    USER   "Can you find me some pants from zara?"
    LOG    shop_async: fired background search for 'pants'
    LOG    retrieval_route engine=catalog tier=2 need='trousers' products=14 kept=14
    LOG    [SHOP] path=primary category=trousers open_raw=14 vouched=0 final=5
    EURA   "Quick heads-up, none of these actually came from Zara..."

The classifier's `item` param is specified as "the garment phrase", so gpt-4o-mini returned
`pants`. Zara has no Shopify shop GID, so the need routes Branch A to the UNGATED tier-2 call —
which is never thin. It returned other people's storefronts, and `needs_open_web` (the widening
that exists for exactly this brand) reads the QUERY, saw no brand, and never fired.

The pivot branch has prepended a named brand to the PRIOR query since 2026-08-26, which is why
the SECOND turn of a hunt works. This covers the first.

Run:  cd backend && pytest tests/test_shop_query_brand_reinject.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.chat_handlers import _cap_query_words, _clean_shop_query, _reinject_brand
from services.mart.first_party import named_brands
from services.mart.garment_vocab import reinject_modifiers


def _built(utterance: str, extracted_item: str) -> str:
    """The handler's fresh-extraction query, end to end, as it runs in production."""
    base = _clean_shop_query(extracted_item or utterance)
    return _reinject_brand(_cap_query_words(reinject_modifiers(base, utterance)), utterance)


# ---------------------------------------------------------------------------
# 1. The prod turn.
# ---------------------------------------------------------------------------


def test_the_prod_failure_specifically():
    assert _built("Can you find me some pants from zara?", "pants") == "Zara pants"


def test_the_dropped_brand_is_what_the_downstream_guards_read():
    """`needs_open_web`, `_named_shop_brands` and `_named_query_brands` all key on the query
    string. Restoring the token is the whole fix — nothing downstream changed."""
    assert named_brands(_built("Can you find me some pants from zara?", "pants")) == ["zara"]


# ---------------------------------------------------------------------------
# 2. It restores, and only restores.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "utterance,item,expected",
    [
        ("find me some uniqlo oxford shirts", "oxford shirts", "Uniqlo oxford shirts"),
        ("can you look for a jacket from patagonia", "jacket", "Patagonia jacket"),
        # Modifiers the utterance stated survive alongside the brand.
        # `reinject_modifiers` restores colour/material only — "wide leg" is out of its scope and
        # always has been. The point here is that the brand LEADS what it does restore.
        ("find me some black pants from zara", "pants", "Zara black pants"),
    ],
)
def test_a_named_brand_is_restored(utterance, item, expected):
    assert _built(utterance, item) == expected


@pytest.mark.parametrize(
    "utterance,item",
    [
        # No brand named — the overwhelming majority of shop turns, unchanged.
        ("find me a navy field jacket", "navy field jacket"),
        ("show me some chelsea boots under $300", "chelsea boots"),
        ("i need new jeans", "jeans"),
    ],
)
def test_a_turn_that_names_no_brand_is_untouched(utterance, item):
    base = _clean_shop_query(item or utterance)
    expected = _cap_query_words(reinject_modifiers(base, utterance))
    assert _built(utterance, item) == expected


def test_a_brand_the_extraction_kept_is_not_doubled():
    """The classifier prompt now asks for the brand too, so the common case must be a no-op —
    "Zara zara pants" would narrow the search on a duplicated token."""
    assert _built("find me some pants from zara", "zara pants") == "zara pants"


def test_a_second_brand_is_never_added_to_a_query_that_has_one():
    assert _reinject_brand("uniqlo chinos", "find me uniqlo chinos, not that patagonia stuff") == "uniqlo chinos"


# ---------------------------------------------------------------------------
# 3. Named to be AVOIDED is not named to be searched.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "utterance",
    [
        "find me some pants, not zara",
        "find me some pants, anything but zara",
        "find me pants instead of zara",
        "find me some pants, i hate zara",
        "find me some pants other than zara",
    ],
)
def test_an_excluded_brand_is_never_injected(utterance):
    assert _reinject_brand("pants", utterance) == "pants"


def test_a_negation_earlier_in_the_sentence_does_not_scope_the_brand():
    """Short window, same discipline as `shop_correction._negated_at`: "I don't want fast
    fashion, find me zara" asserts Zara, it does not reject it."""
    assert _reinject_brand("pants", "i don't want anything cheap, find me zara pants") == "Zara pants"


# ---------------------------------------------------------------------------
# 4. Never grows a query past the cap, never invents one.
# ---------------------------------------------------------------------------


def test_the_brand_leads_so_the_cap_cannot_clip_it():
    long_q = "dark olive heavyweight cotton twill relaxed chore jacket"
    got = _reinject_brand(long_q, f"find me a {long_q} from patagonia")
    assert got.startswith("Patagonia ")
    assert len(got.split()) <= 8


def test_an_empty_query_is_left_for_the_deflect_gate():
    assert _reinject_brand("", "anything from zara") == ""


def test_a_two_letter_slug_cannot_match_inside_another_word():
    """H&M slugs to "hm" in both `brand` and `full_name`, and `first_party.named_brands` records
    what a bare substring test does with that. A spurious hit would place the negation window at
    the wrong offset — here, far enough left to catch the unrelated "not"."""
    assert _reinject_brand("shirts", "i do not care about rhythm, find me h&m shirts") == "H&M shirts"
