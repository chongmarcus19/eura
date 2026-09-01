"""The em-dash rewrite that was computed and thrown away, and the link counter that lied.

Both from the same prod session (2026-09-01), and both invisible from the logs alone: the
rewriter's own log line printed the clean text it was about to discard, and the link line reported
`resolved=0 of 5` on rows that had never been resolvable and did not need to be.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.response_rewriter import (
    _brands_in,
    preserve_meaning,
    reduce_em_dash_density,
)
from services.mart.retailer_links import (
    classify_link_outcome,
    is_affiliate_wrappable,
    log_link_outcomes,
)

# ---------------------------------------------------------------------------
# Part 6 — the revert
# ---------------------------------------------------------------------------

# Verbatim from the log, 19:38:28. The rewriter logged the cleaned version and shipped the dash.
_PROD_LINE = "Only one came back under $30 — the Fashion Nova Tyson Hoodie in tan, $18."


def test_the_em_dash_rewrite_survives_the_meaning_check():
    """THE BUG. `reduce_em_dash_density` removes the dash, re-spaces the text and upper-cases the
    word after the break; `_brands_in` then failed to find "Fashion Nova" in the result, so
    `preserve_meaning` reverted to `before` — the text that still had the dash."""
    after = reduce_em_dash_density(_PROD_LINE)
    kept = preserve_meaning(_PROD_LINE, after, "reduce_em_dash_density", "voice")

    assert "—" not in kept, "the dash came back — preserve_meaning reverted the rewrite"
    assert "Fashion Nova" in kept


def test_the_recapitalisation_the_rewrite_performs_loses_no_brand():
    """The mechanism, isolated, and the reason pairs had to go.

    `reduce_em_dash_density` upper-cases the word after an odd-count break. Under the old
    pair-based scan that re-partitioned everything downstream of it —

        before -> {"fashion nova", "tyson hoodie", "only"}
        after  -> {"the fashion", "nova tyson", "hoodie", "only"}

    — a total set difference from a change that deleted nothing. Scanning tokens makes the
    comparison invariant to the one transformation the rewrite actually performs."""
    before = "came back under $30 — the Fashion Nova Tyson Hoodie in tan"
    after = reduce_em_dash_density(before)
    assert "The" in after, "precondition: the rewrite re-capitalises the following word"
    assert not (_brands_in(before) - _brands_in(after))


def test_a_real_meaning_loss_is_still_refused():
    """The invariant has to keep working — this is not a licence to ship any rewrite."""
    before = "The Fashion Nova hoodie is $18."
    after = "The hoodie is $18."
    assert preserve_meaning(before, after, "hypothetical", "voice") == before


def test_the_brand_and_price_guards_do_not_fire_on_the_text_door():
    """`lost=brand (he cannot SEE what it is)` fired in prod on a text turn with five product
    cards on screen. On that door the revert costs the rewrite and buys nothing."""
    before = "Grab the Rockstar Original tee, $15."
    after = "Grab the tee, $15."
    assert preserve_meaning(before, after, "hypothetical", "text") == after


def test_negation_is_guarded_on_every_door():
    """Modality narrows the SEEING costs only. A turn that says the opposite of what she meant is
    wrong everywhere."""
    before = "Those are not right for a dive bar."
    after = "Those are right for a dive bar."
    assert preserve_meaning(before, after, "hypothetical", "text") == before


def test_voice_is_the_default_so_an_unthreaded_caller_stays_strict():
    before = "The Fashion Nova hoodie is $18."
    after = "The hoodie is $18."
    assert preserve_meaning(before, after, "hypothetical") == before


# ---------------------------------------------------------------------------
# Part 2 — what the link counter should have said
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://www.taylorstitch.com/products/the-jacket",
        "https://cdn.shopify.com/s/files/1/0302/7829/x.jpg",
    ],
)
def test_a_merchant_url_is_wrappable(url):
    assert is_affiliate_wrappable(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://www.google.com/shopping/product/123",
        "https://google.co.uk/aclk?adurl=x",
        "https://shopping.google.com/x",
        "",
        None,
        "/relative/path",
    ],
)
def test_an_interstitial_or_a_non_url_is_not_wrappable(url):
    """`retailer_url` exists as a "prerequisite for affiliate rewriting: Skimlinks/Sovrn match on
    merchant URLs, not Google redirects" — a card left on a redirect is an unmonetizable tap."""
    assert is_affiliate_wrappable(url) is False


def test_a_catalog_row_reads_as_already_direct_not_as_a_failure():
    """The heart of the misreport: `catalog_mapper` sets `immersive_token=""` on purpose because
    the brand-direct URL is already final. Those rows never had a Google link to keep."""
    card = {"immersive_token": "", "product_url": "https://taylorstitch.com/p/1", "engine": "catalog"}
    assert classify_link_outcome(card) == "already_direct"


def test_a_resolved_row_reads_as_resolved():
    card = {"immersive_token": "tok", "retailer_url": "https://store.com/p", "engine": "serpapi"}
    assert classify_link_outcome(card) == "resolved"


def test_a_missing_resolver_is_distinguished_from_a_failed_lookup():
    """A missing SERPAPI_KEY makes `default_link_resolver()` return None and the whole pass a
    silent no-op — it logged `resolved=0` identically to "Google had no store link". Different
    causes, different fixes, and the old counter could not tell them apart."""
    no_key = {"immersive_token": "tok", "engine": "serpapi", "_link_resolver_ran": False}
    tried = {"immersive_token": "tok", "engine": "serpapi", "_link_resolver_ran": True}
    assert classify_link_outcome(no_key) == "unresolvable"
    assert classify_link_outcome(tried) == "failed"


def test_the_split_reports_the_prod_shape_as_healthy():
    """Five catalog rows, zero resolutions — the exact line that read as a 100% failure rate."""
    cards = [{"immersive_token": "", "product_url": f"https://brand{i}.com/p", "engine": "catalog"} for i in range(5)]
    counts = log_link_outcomes(cards, resolver_available=True)
    assert counts == {"already_direct": 5, "resolved": 0, "unresolvable": 0, "failed": 0}


def test_the_accounting_scratch_field_never_leaks_onto_a_card():
    cards = [{"immersive_token": "tok", "engine": "serpapi"}]
    log_link_outcomes(cards, resolver_available=False)
    assert "_link_resolver_ran" not in cards[0]
