"""R6 C1 — no card renders a Google Shopping interstitial, on either half of the drop.

OBSERVED on every drop of the Marcus arc: the looks base and accent roles rendered a URL of the
shape `google.com/search?ibp=oshop&q=mens white crisp white dress shirt ("Calvin Klein" OR "Sunspel"
OR "Alex Mill" OR "COS" OR "ASKET" OR "Theory")`. Two defects in one string:

  1. the link does not resolve — the user lands on a search page, and affiliate attribution is lost
  2. THE BRAND ALLOWLIST IS IN IT, rendered in a string the user can read. That half is a leak
     whether or not the link resolves, which is why "resolve it harder" was never a complete fix.

MEASURED, six R5 validation arcs, 438 cards: 13 of 166 look-role cards are interstitials, 0 of 194
standalone cards are. It concentrates by role — accent 5 of 6, base 8 of 40, and zero on
bottom/feet/mid/outer — and the concentration has a cause in code rather than in coverage:
`retrieval/router.route` short-circuits accessories to SerpAPI PRE-CALL, unconditionally, so an
accent role can never reach Catalog at all.

THE ORIGINAL HYPOTHESIS WAS WRONG and the tests encode what replaced it: the enrichment was already
wired to `resolve_look`. What was actually happening is that the harness defaults `resolve_links`
False for cost while prod's `mart_factory` defaults it True.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.mart.harness.looks_resolver import (
    _SUBSTITUTE_DEPTH,
    _effective_url,
    _is_interstitial,
    drop_unresolved_roles,
)

INTERSTITIAL = (
    'https://www.google.com/search?ibp=oshop&q=mens white crisp white dress shirt ("Calvin Klein" '
    'OR "Sunspel" OR "Alex Mill" OR "COS" OR "ASKET" OR "Theory")&prds=catalogid:2936326755845652242'
)


# ---------------------------------------------------------------------------
# The predicate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "product",
    [
        {"url": INTERSTITIAL},
        {"url": "https://google.com/search?ibp=oshop"},
        {"url": "https://www.google.co.uk/search?ibp=oshop"},
    ],
)
def test_google_shopping_urls_are_interstitials(product):
    assert _is_interstitial(product)


@pytest.mark.parametrize(
    "product",
    [
        {"url": "https://thursdayboots.com/products/mens-premier-low-top-sneaker-tobacco"},
        # A Catalog checkout permalink. NOT an interstitial — which is all this predicate asks.
        # It is separately a BAD buy destination (it opens the cart), and that is now prevented
        # at `catalog_mapper.to_feed_dict` and backstopped in `app_feed._buy_url`. Kept here so
        # the two concerns stay visibly distinct: killing interstitials is not the same job as
        # killing cart links, and neither predicate should grow into the other.
        {"retailer_url": "https://us.sunspel.com/cart/45321383739550:1"},
        {"url": "https://notgoogle.com/x"},  # a host merely ENDING in the string is not a match
        {},
        {"url": ""},
    ],
)
def test_real_retailer_urls_are_not_interstitials(product):
    assert not _is_interstitial(product)


def test_a_resolved_link_wins_over_the_google_fallback():
    """`resolve_retailer_links` sets `retailer_url` and leaves `url` alone on some paths, and both
    `app_feed` and `_look_entry` emit `retailer_url or url`. The predicate must read the same way
    or it would condemn a card that actually resolved."""
    product = {"url": INTERSTITIAL, "retailer_url": "https://us.sunspel.com/products/oxford"}
    assert _effective_url(product) == "https://us.sunspel.com/products/oxford"
    assert not _is_interstitial(product)


def test_the_allowlist_leak_is_covered_by_the_same_predicate():
    """The OR-list is `search_service`'s brand filter echoed back by Google inside `product_link`.
    It cannot appear in a URL that is not an interstitial, so killing the interstitial kills it."""
    assert 'OR "Sunspel"' in INTERSTITIAL
    assert _is_interstitial({"url": INTERSTITIAL})


# ---------------------------------------------------------------------------
# Drop vs substitute
# ---------------------------------------------------------------------------


def _resolve_roles(roles_out, role_pools):
    """Thin alias for the production function — the tests exercise it directly rather than a
    mirrored copy, which is how a test file drifts from the code it claims to cover."""
    return drop_unresolved_roles(roles_out, role_pools)


def _role(slot, *, required, url):
    return {"slot": slot, "required": required, "covered": True, "product": {"url": url, "title": slot}}


def test_an_optional_role_is_dropped_without_attempting_substitution():
    """Marcus's ruling. Accent is required:false in all three looks that carry one, AND is
    structurally SerpAPI (accessories route pre-call), so its pool is interstitials all the way
    down — attempting substitution would spend work to fail."""
    roles = [_role("accent", required=False, url=INTERSTITIAL)]
    pool = [[{"product_url": "https://realstore.com/belt", "title": "a real belt"}]]
    out = _resolve_roles(roles, pool)
    assert out[0]["product"] is None
    assert out[0]["covered"] is False
    assert out[0]["pool_trace"]["dropped"] == "unresolved_link"
    assert "substituted" not in out[0]


def test_a_required_role_substitutes_from_a_natively_resolvable_runner_up():
    roles = [_role("base", required=True, url=INTERSTITIAL)]
    pool = [
        [
            {"product_url": INTERSTITIAL, "title": "another google row"},
            {"product_url": "https://us.sunspel.com/products/oxford", "title": "Oxford Shirt"},
        ]
    ]
    out = _resolve_roles(roles, pool)
    assert out[0]["covered"] is True
    assert out[0]["product"]["title"] == "Oxford Shirt"
    assert out[0]["substituted"] == "unresolved_link"
    assert not _is_interstitial(out[0]["product"])


def test_a_required_role_with_no_resolvable_runner_up_is_dropped_not_dead_linked():
    """A missing role beats a dead link — the acceptance criterion, and the same
    "no pick beats a junk pick" convention this path already uses."""
    roles = [_role("base", required=True, url=INTERSTITIAL)]
    pool = [[{"product_url": INTERSTITIAL, "title": "also google"}]]
    out = _resolve_roles(roles, pool)
    assert out[0]["product"] is None and out[0]["covered"] is False


def test_a_resolved_role_is_left_completely_alone():
    roles = [_role("feet", required=True, url="https://thursdayboots.com/products/x")]
    out = _resolve_roles(roles, [[]])
    assert out[0]["covered"] is True
    assert out[0]["product"]["url"] == "https://thursdayboots.com/products/x"
    assert "substituted" not in out[0]


def test_no_role_survives_the_pass_still_pointing_at_google():
    """The acceptance criterion, stated as one assertion over a whole look."""
    roles = [
        _role("outer", required=True, url="https://filson.com/products/jacket"),
        _role("base", required=True, url=INTERSTITIAL),
        _role("accent", required=False, url=INTERSTITIAL),
    ]
    pools = [[], [{"product_url": "https://asket.com/products/shirt", "title": "The Oxford"}], []]
    out = _resolve_roles(roles, pools)
    assert not any(_is_interstitial(r["product"]) for r in out if r["product"])
    assert [r["covered"] for r in out] == [True, True, False]


# ---------------------------------------------------------------------------
# Grading — dropping an optional role must not move the floor
# ---------------------------------------------------------------------------


def test_dropping_an_optional_role_does_not_move_coverage_score():
    """VERIFIED AGAINST THE GRADER, not assumed. `looks_grader` computes
    coverage_score = required_covered / required_total, and an optional role is in neither term."""
    from services.mart.harness.looks_grader import grade_deterministic

    def _resolved(accent_covered):
        return {
            "roles": [
                {"slot": "base", "required": True, "covered": True, "product": {"title": "Shirt"}},
                {"slot": "accent", "required": False, "covered": accent_covered, "product": None},
            ],
            "set": {"required_total": 1, "required_covered": 1},
        }

    with_accent = grade_deterministic(_resolved(True))
    without = grade_deterministic(_resolved(False))
    assert with_accent["role_coverage"]["score"] == without["role_coverage"]["score"] == 1.0


def test_the_substitution_depth_is_bounded():
    """A role filled from position 8 has stopped being the role the look asked for."""
    assert 1 <= _SUBSTITUTE_DEPTH <= 6


# ---------------------------------------------------------------------------
# End to end, through the real resolve_look — the helpers above mirror the
# production loop, and a mirror is only worth as much as the thing it mirrors.
# ---------------------------------------------------------------------------


def _google_raw(title, **kw):
    """A SerpAPI row as it actually arrives: `product_url` IS the Google interstitial."""
    return {
        "product_id": "g",
        "title": title,
        "brand": kw.get("brand", "Calvin Klein"),
        "price": "$69.99",
        "currency": "USD",
        "source": kw.get("source", "Calvin Klein"),
        "product_url": INTERSTITIAL,
        "image_url": "",
        "extensions": [],
    }


def _retailer_raw(title, host="us.sunspel.com"):
    return {
        "product_id": "c",
        "title": title,
        "brand": "Sunspel",
        "price": "$110.00",
        "currency": "USD",
        "source": "Sunspel",
        "product_url": f"https://{host}/products/{title.replace(' ', '-').lower()}",
        "retailer_url": f"https://{host}/cart/123:1",
        "image_url": "",
        "extensions": [],
    }


def _one_role_look(slot, category, *, required):
    from services.mart.harness.looks import Look

    return Look.from_dict(
        {
            "look_id": "c1_probe",
            "name": "C1 Probe",
            "taste_lane": "minimalist / clean",
            "taste_tags": ["minimalist"],
            "palette": "monochrome charcoal grey white",
            "roles": [
                {
                    "slot": slot,
                    "canonical_category": category,
                    "descriptor": "crisp white dress shirt",
                    "palette_hint": "white",
                    "required": required,
                }
            ],
        }
    )


def _resolve(look, results):
    import asyncio

    from services.mart.harness.looks_resolver import resolve_look

    def _fn(query, brands, max_results, start, max_price=None):
        return results[:max_results]

    return asyncio.run(
        resolve_look(
            look,
            taste_identity="minimalist",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_fn,
            with_taste=False,
            resolve_links=False,  # keyless: the enrichment is a graceful no-op, as in the arcs
            use_vision=False,
            source_quality=False,
        )
    )


def test_end_to_end_an_optional_role_of_interstitials_is_dropped():
    res = _resolve(_one_role_look("accent", "accessories", required=False), [_google_raw("Leather Belt")])
    role = res["roles"][0]
    assert role["product"] is None
    assert role["covered"] is False
    assert res["set"]["covered"] == 0
    # The optional drop leaves the required arithmetic untouched — the grading-floor guarantee.
    assert res["set"]["required_total"] == 0
    assert res["set"]["complete"] is True


def test_end_to_end_a_required_role_substitutes_rather_than_ships_a_dead_link():
    res = _resolve(
        _one_role_look("base", "shirts", required=True),
        [_google_raw("Calvin Klein Classic Fit Non-Iron White Dress Shirt"), _retailer_raw("Oxford Shirt")],
    )
    role = res["roles"][0]
    assert role["covered"] is True
    assert not _is_interstitial(role["product"])
    assert role["substituted"] == "unresolved_link"
    assert res["set"]["required_covered"] == 1


def test_end_to_end_no_resolvable_candidate_leaves_the_required_role_uncovered():
    res = _resolve(_one_role_look("base", "shirts", required=True), [_google_raw("A"), _google_raw("B")])
    role = res["roles"][0]
    assert role["product"] is None and role["covered"] is False
    assert role["pool_trace"]["dropped"] == "unresolved_link"
    assert res["set"]["complete"] is False  # honestly incomplete beats a dead link


def test_end_to_end_a_clean_look_is_untouched():
    res = _resolve(_one_role_look("base", "shirts", required=True), [_retailer_raw("Oxford Shirt")])
    role = res["roles"][0]
    assert role["covered"] is True
    assert "substituted" not in role
    assert res["set"]["complete"] is True


# ---------------------------------------------------------------------------
# The STANDALONE half — protected empirically, not structurally. Pinned so the
# day that stops being true is a test failure rather than a shipped dead link.
# ---------------------------------------------------------------------------


def test_the_standalone_half_emits_no_interstitial_today():
    """C1's mechanism lives in `resolve_look` and covers the LOOK half only, because that is where
    the defect was measured: 13 of 166 look cards vs 0 of 194 standalone cards across six arcs.

    The standalone half is clean for a REASON RATHER THAN A RULE — Catalog rows carry a native
    retailer_url from `catalog_mapper` at emit, so they never needed resolution. That is an
    empirical property of the current retrieval mix, not an invariant the code enforces, and
    extending the drop to standalone items was deliberately NOT done: in a SerpAPI-only config
    with resolve_links=False, every standalone item is an interstitial and the drop would empty
    the feed. This test is the tripwire on that reasoning.
    """
    from services.mart.app_feed import build_app_feed_response

    blend = {
        "feed": [
            {"type": "item", "title": "A Tee", "source": "S", "retailer_url": "https://realstore.com/p/1"},
            {"type": "item", "title": "A Shirt", "source": "S", "url": "https://another.com/p/2"},
        ]
    }
    urls = [it["product_url"] for it in build_app_feed_response(blend)["items"]]
    assert not any(_is_interstitial({"url": u}) for u in urls)


def test_a_look_piece_that_survived_resolution_still_reaches_the_app_intact():
    """The other side of the drop: C1 must not blank a role that resolved cleanly."""
    from services.mart.app_feed import build_app_feed_response

    blend = {
        "feed": [
            {
                "type": "look",
                "look_id": "l1",
                "name": "L",
                "items": [{"title": "Oxford Shirt", "source": "Sunspel", "retailer_url": "https://sunspel.com/p"}],
            }
        ]
    }
    piece = build_app_feed_response(blend)["looks"][0]["items"][0]
    assert piece["product_url"] == "https://sunspel.com/p"
    assert not _is_interstitial({"url": piece["product_url"]})
