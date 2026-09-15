"""Offline tests for the knowledge->mart rule bridge (board #88 step A).

Proves the consumption logic in isolation: matching rules shape the query + collect
exclude terms, gender-scoping gates men-only rules off women's accounts, and an
un-ruled Need is left byte-identical. No network, no engine, no LLM.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness import mart_rules


def setup_function(_):
    mart_rules.load_rules(force=True)  # ensure the staging seeds are loaded fresh


def test_mens_jeans_shaped_and_excludes_skinny():
    sq = mart_rules.shape_query("mens everyday jeans", "jeans", "men")
    assert "straight fit" in sq.query.lower()
    assert "skinny" in sq.exclude_terms
    assert "slim" in sq.exclude_terms
    assert sq.fit_default == "straight"
    assert sq.applied  # a rule fired


def test_mens_chinos_rule_fires():
    # The board #90 slim-chino miss: a men's chino Need must shape toward straight.
    sq = mart_rules.shape_query("mens chinos", "chinos", "men")
    assert "straight fit" in sq.query.lower()
    assert "slim" in sq.exclude_terms


def test_womens_jeans_not_gated_by_mens_rule():
    # A women's account must get the full fit range — the men-scoped rule must NOT fire.
    sq = mart_rules.shape_query("womens jeans", "jeans", "women")
    assert sq.query == "womens jeans"  # byte-identical
    assert sq.exclude_terms == ()
    assert sq.applied == ()


def test_unruled_category_is_untouched():
    sq = mart_rules.shape_query("mens oxford shirt", "shirts", "men")
    assert sq.query == "mens oxford shirt"
    assert sq.applied == ()


def test_query_hint_not_doubled():
    # If the query already says "straight fit", the hint isn't appended again.
    sq = mart_rules.shape_query("mens straight fit jeans", "jeans", "men")
    assert sq.query.lower().count("straight fit") == 1


def test_violates_exclude_catches_slim_titles():
    ex = ("skinny", "slim")
    assert mart_rules.violates_exclude("Levi's 510 Skinny Fit Jean", ex)
    assert mart_rules.violates_exclude("Bonobos Slim Stretch Chino", ex)
    assert not mart_rules.violates_exclude("Levi's 501 Straight Leg Jean", ex)


def test_rules_match_need_generator_vocab():
    # need_generator emits 'denim'/'trousers' (not 'jeans'/'chinos') — the rules MUST
    # match its vocab or they silently no-op in a real feed. Guards that mismatch.
    assert mart_rules.shape_query("mens jeans", "denim", "men").applied
    assert mart_rules.shape_query("mens trousers", "trousers", "men").applied


def test_strips_contradicting_cut_before_appending():
    # board #101: a generator-supplied 'slim-fit' must be removed, not left next to the
    # appended 'straight fit' (the self-contradictory query we saw in the Marcus run).
    sq = mart_rules.shape_query("mens slim-fit olive green chinos", "denim", "men")
    assert "slim" not in sq.query.lower()
    assert "straight fit" in sq.query.lower()
    assert sq.query.lower() == "mens olive green chinos straight fit"


def test_fit_guidance_gender_scoped():
    # The generator-facing summary carries the men's rule and is empty for an unruled
    # gender (women have no seed rules) so the women's prompt stays unchanged.
    men = mart_rules.fit_guidance("men")
    assert "straight" in men.lower() and "skinny" in men.lower()
    assert mart_rules.fit_guidance("women") == ""


def test_append_hint_false_keeps_excludes_and_fit_default_but_not_the_hint():
    """A named brand + fit hint ("mens zara pants straight fit") is a zero-result Google
    Shopping query — SerpAPI's slowest kind (54s measured). The shop path drops the HINT only;
    the exclude floor and fit_default (which arms the post-fetch fit guard) survive."""
    hinted = mart_rules.shape_query("mens zara pants", "trousers", "men")
    bare = mart_rules.shape_query("mens zara pants", "trousers", "men", append_hint=False)
    assert hinted.query != "mens zara pants"
    assert bare.query == "mens zara pants"
    assert bare.exclude_terms == hinted.exclude_terms and bare.exclude_terms
    assert bare.fit_default == hinted.fit_default and bare.fit_default
