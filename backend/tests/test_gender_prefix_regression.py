"""Board P0 — gender prefix (mens/womens) must survive to the SerpAPI query.

Root cause: profiles seed known_facts.identity.clothing_gender="male", but the mart engine's
query gender speaks exactly "men"/"women". recommend_products dropped any other spelling, so the
mens/womens prefix vanished from every query. normalize_gender canonicalizes the value at the
handler read AND in recommend_products (defense in depth). Pure-function coverage of that chain.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.garment_vocab import normalize_gender
from services.mart.harness.engine import _gender, _gender_query, resolve_query_gender
from services.mart.harness.specs import ProductSpec


def test_normalize_gender_maps_all_conventions():
    assert normalize_gender("male") == "men"
    assert normalize_gender("female") == "women"
    assert normalize_gender("MALE") == "men"  # case-insensitive
    assert normalize_gender("men") == "men"  # canonical passes through
    assert normalize_gender("women") == "women"
    # unknown/empty -> "" so the caller applies its own default
    assert normalize_gender(None) == ""
    assert normalize_gender("") == ""
    assert normalize_gender("nonbinary") == ""


def _query_gender_for(clothing_gender: str, query: str) -> str:
    """Mimic the post-normalization user_context -> engine query-gender chain."""
    g = normalize_gender(clothing_gender) or clothing_gender
    user_context = {"gender": g} if g in ("men", "women") else {}
    spec = ProductSpec(spec_id="t", query=query, intent="vouched", user_context=user_context)
    resolved = resolve_query_gender(spec.query, _gender(spec))
    return _gender_query(query, resolved)


def test_male_profile_prepends_mens_prefix():
    # The exact board regression: every one of these lacked the prefix; all must carry it now.
    assert _query_gender_for("male", "technical shell jacket") == "mens technical shell jacket"
    assert _query_gender_for("male", "navy sweater") == "mens navy sweater"
    assert _query_gender_for("male", "black boots") == "mens black boots"
    assert _query_gender_for("male", "button-down shirt") == "mens button-down shirt"


def test_female_profile_prepends_womens_prefix():
    assert _query_gender_for("female", "everyday tote bag") == "womens everyday tote bag"


def test_query_already_naming_gender_is_not_double_prefixed():
    assert _query_gender_for("male", "mens flannel") == "mens flannel"


def test_explicit_cross_gender_cue_still_overrides_account():
    # A male account asking for a women's piece gets womens results for that query.
    assert _query_gender_for("male", "womens crewneck") == "womens crewneck"
