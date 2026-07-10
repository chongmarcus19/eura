"""Unit tests for canonical_garment — the cross-brand garment dedup key (R2 Pass A).

Pure function, no LLM/DB/network. Pins the head-final extraction, the deliberately-minimal
family map, and — critically — that `first_garment_noun` is left untouched (the intent
classifier, `_clean_shop_query` and `recommend._dedup` all depend on its first-match semantics).

Run:  cd backend && pytest tests/test_garment_vocab_canonical.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from services.mart.garment_vocab import canonical_garment, first_garment_noun


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        # The two R1 bugs this key exists to catch: cross-brand and same-brand duplicates.
        ("A&F Merino Crew Sweater", "sweater"),
        ("Banana Republic Merino Crew Sweater", "sweater"),
        ("J.Crew Broken-in Straight Chino", "chino"),
        ("J.Crew 770 Straight-fit Chino", "chino"),
        # Head-final: the LAST noun is the garment. first_garment_noun gets these wrong.
        ("Oxford Shirt", "shirt"),
        ("Poplin Shirt", "shirt"),
        ("Reversible Bomber Jacket", "jacket"),
        ("Supreme Puffy Jacket", "jacket"),
        ("Chelsea Boot", "boot"),
        ("Chore Coat", "coat"),
        ("Sweater Vest", "vest"),
        ("Shirt Jacket", "jacket"),
        # _norm folds the plurals; no family entry needed.
        ("Broken-in Straight Chinos", "chino"),
        ("Boots for Men", "boot"),
        ("Levi's 501 Original Fit Jeans", "jeans"),
        # Family map: spelling + dialect variants, and the editorial neckline collapse.
        ("Everlane Organic Cotton Tee", "tee"),
        ("Uniqlo Cotton T-Shirt", "tee"),
        ("Nike Air Force 1 Trainers", "sneaker"),
        ("Cotton Crewneck", "sweater"),
        ("Merino Turtleneck", "sweater"),
        # `knit` is NOT mapped to sweater — it is a modifier, not a head noun. See
        # test_a_modifier_noun_is_never_mapped_to_a_family.
        ("Lambswool Knit", "knit"),
        # Hyphenated compounds. _TOKEN_RE keeps the hyphen inside the token, so a bare
        # `tok in GARMENT_NOUNS` used to miss all of these and hand back an empty key.
        ("Banana Republic Merino Crew Sweater-Neck", "sweater"),
        ("Merino Crew-Neck", "sweater"),
        ("Wool Mock-Neck", "sweater"),
        ("Quarter-Zip Sweater", "sweater"),
        ("Flannel Over-Shirt", "overshirt"),
        ("Nike Sweat-Shirt", "sweatshirt"),
        ("Oxford Cloth Button-Down", "oxford"),
        # No garment noun -> no key. Such items are never capped.
        ("Leather Wallet", ""),
        ("Half-Zip Pullover", ""),
        ("", ""),
    ],
)
def test_canonical_garment_keys(title: str, expected: str) -> None:
    assert canonical_garment(title) == expected


def test_hyphen_bypass_is_closed():
    """CD's R2 Pass A regression: Theo shipped two merino crew sweaters because
    "Sweater-Neck" is one hyphenated token, matched no garment noun, and an empty key is
    never capped. The two titles must now share a key.
    """
    assert canonical_garment("Banana Republic Merino Crew Sweater-Neck") == "sweater"
    assert canonical_garment("A&F Merino Crew Sweater") == canonical_garment("Banana Republic Merino Crew Sweater-Neck")


def test_hyphen_handling_preserves_the_vocabularys_own_hyphenated_nouns():
    """Why the fix is not "split the tokenizer on hyphens".

    "t-shirt" IS a GARMENT_NOUN and a _GARMENT_FAMILY key. A naive split yields "shirt",
    which would key every tee as a shirt and collide it with an oxford shirt. The whole token
    must be tried before any splitting.
    """
    assert canonical_garment("Uniqlo Cotton T-Shirt") == "tee"
    assert canonical_garment("Everlane T-Shirts") == "tee"
    assert canonical_garment("Uniqlo Cotton T-Shirt") != canonical_garment("Brooks Brothers Oxford Shirt")


def test_hyphenated_compound_is_head_final_too():
    # Within a compound the LAST matching part wins, same rule as across the title.
    assert canonical_garment("Wool Shirt-Jacket") == "jacket"


def test_no_cross_garment_collapse_for_ambiguous_head_nouns():
    """`oxford -> shirt` and `derby -> boot` are excluded from the family map on purpose.

    Both words are garment nouns in their own right AND name a shoe. Collapsing them would key
    a dress shoe as a shirt, so the cap would drop it against a genuine oxford shirt.
    """
    assert canonical_garment("Allen Edmonds Leather Oxfords") == "oxford"
    assert canonical_garment("Brooks Brothers Oxford Shirt") == "shirt"
    assert canonical_garment("Loake Derbys") == "derby"


def test_a_modifier_noun_is_never_mapped_to_a_family():
    """Every _GARMENT_FAMILY key must be a HEAD noun, never a modifier.

    "glove" and "tie" are not in GARMENT_NOUNS, so the head-final scan of "Knit Gloves" lands on
    the modifier `knit`. Mapping `knit -> sweater` would therefore key a glove as a sweater and
    let the per-garment cap DROP it against a real sweater. Leaving `knit` unmapped keys it as
    its own family — an under-cap (missed dedup), which is the safe failure direction.
    """
    assert canonical_garment("Knit Gloves") == "knit"
    assert canonical_garment("Knit Tie") == "knit"
    assert canonical_garment("Knit Gloves") != canonical_garment("A&F Merino Crew Sweater")
    # ...while genuine head nouns still collapse.
    assert canonical_garment("Cotton Crewneck") == canonical_garment("Merino Wool Sweater") == "sweater"


@pytest.mark.parametrize(
    ("plural", "singular", "expected"),
    [
        ("Taylor Stitch Selvedge Jeans", "Tommy Hilfiger Straight Jean", "jeans"),
        ("Patagonia Cargo Shorts", "Bonobos Chino Short", "shorts"),
        ("Wool Flannel Trousers", "Pleated Trouser", "trousers"),
    ],
)
def test_plural_only_nouns_key_the_same_in_either_spelling(plural, singular, expected):
    """Board id=7: GARMENT_NOUNS stores jeans/shorts/trousers plural-only, so a title in the
    SINGULAR ("Straight Jean") keyed '' and slipped past the per-garment cap while the plural
    keyed 'jeans'. Both spellings must now produce the same key.
    """
    assert canonical_garment(plural) == expected
    assert canonical_garment(singular) == expected
    assert canonical_garment(plural) == canonical_garment(singular)


def test_singular_short_is_not_mislabeled_as_the_earlier_noun():
    # Extra teeth on the shorts case: before the fix the invisible singular 'short' let
    # head-final fall back to 'chino', so "Chino Short" wrongly keyed as a chino.
    assert canonical_garment("Chino Short") == "shorts"
    assert canonical_garment("Chino Short") != canonical_garment("Slim Fit Chino")


def test_short_as_an_adjective_does_not_hijack_the_key():
    # "short" only wins when it is the last garment-ish token (i.e. actually means shorts).
    # As a leading adjective, head-final keeps the real head noun.
    assert canonical_garment("Short Sleeve Henley") == "henley"
    assert canonical_garment("Short Trench Coat") == "coat"


def test_pants_and_trousers_stay_distinct():
    # Cargo pants and tailored trousers are different garments; no family entry joins them.
    assert canonical_garment("Cargo Pants") != canonical_garment("Slim Fit Trousers")


def test_coarse_by_construction_two_jackets_collide():
    # Documented limit: head-final keying cannot separate a denim from a puffer jacket.
    # Pinned so a future change to the family map is a deliberate decision, not a surprise.
    assert canonical_garment("Levi's Denim Jacket") == canonical_garment("Uniqlo Puffer Jacket") == "jacket"


def test_first_garment_noun_semantics_are_unchanged():
    # Shared with the intent classifier / _clean_shop_query / recommend._dedup. If these flip,
    # canonical_garment was implemented by mutating the wrong function.
    assert first_garment_noun("Oxford Shirt") == "oxford"
    assert first_garment_noun("Reversible Bomber Jacket") == "bomber"
    assert first_garment_noun("Supreme Puffy Jacket") == "jacket"
    assert first_garment_noun("Leather Wallet") == ""
