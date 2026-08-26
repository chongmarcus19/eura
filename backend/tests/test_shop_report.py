"""The shared product-card renderer — ONE implementation, two reports.

The mart MCP's shop views and the coaching harness's per-run commerce report render the
same object. Before services/mart/harness/shop_report.py the mart MCP owned the only copy,
as private functions inside a 3,700-line server, and the choice was to duplicate the
renderer or leave a commerce run unviewable. These tests hold the dedupe in place: if the
mart MCP grows its own second copy, `test_mart_mcp_uses_the_shared_renderer` fails.
"""

from __future__ import annotations

import pytest

from services.mart.harness import shop_report as sr

PRODUCT = {
    "title": "Tan Suede Trucker",
    "brand": "Taylor Stitch",
    "price": "$180",
    "source": "Nordstrom",
    "product_url": "https://www.nordstrom.com/s/x",
    "retailer_url": "https://www.nordstrom.com/s/x",
    "image_b64": "data:image/jpeg;base64,AAAA",
}


def test_host_of_strips_www():
    assert sr.host_of("https://www.nordstromrack.com/x") == "nordstromrack.com"
    assert sr.host_of(None) == ""


def test_card_img_prefers_baked_base64_over_a_hotlinked_url():
    """SerpAPI thumbnails are Google-CDN hotlink-protected and render as a 403 broken image
    when linked directly — that 403 is the entire reason baking exists (board #69)."""
    assert sr.card_img_src({"image_b64": "B", "image_url": "U"}) == "B"
    assert sr.card_img_src({"image_url": "U"}) == ""


def test_a_catalog_row_renders_from_its_live_url():
    """Shopify's usage guidelines say Catalog images must be rendered in real time, so those
    rows are deliberately never base64'd — and the compliance decision silently became a
    blank grey box until the renderer learned the exception."""
    assert sr.card_img_src({"engine": "catalog", "image_url": "U"}) == "U"


def test_a_reference_card_renders_from_its_url_too():
    """A reference card is Eura's own asset, not a hotlink-protected Google thumbnail. It is
    marked at the call site rather than guessed at, because 'no engine key' is also what a
    malformed product row looks like."""
    assert sr.card_img_src({"card_kind": "reference", "image_url": "U"}) == "U"
    assert sr.card_img_src({"image_url": "U"}) == ""  # unmarked stays a grey box


@pytest.mark.parametrize(
    "prod,expected",
    [
        ({"product_url": "https://www.taylorstitch.com/products/x"}, "direct"),
        ({"product_url": "https://x.com/p", "retailer_url": "https://x.com/p"}, "resolved"),
        ({"product_url": "https://www.google.com/shopping/product/1"}, "interstitial"),
        ({"product_url": "https://googleadservices.com/aclk?x=1"}, "interstitial"),
        ({}, "none"),
    ],
)
def test_link_status_asks_whether_the_url_goes_to_a_shop(prod, expected):
    """It used to ask whether `retailer_url` was set, and that was wrong in the direction
    that does damage. That field is stamped only on the Google-Shopping lane, so under
    EURA_SHOP_OPENWEB_PRIMARY a direct `taylorstitch.com/products/...` link has no token,
    no retailer_url, and was badged "google (unresolved)" — which is the opposite of true.
    The first live commerce run badged all fifteen of its products that way.

    harness/tests/test_commerce_capture.py runs this SAME table against the harness's own
    copy of the predicate, which exists because the harness never imports the backend."""
    assert sr.link_status(prod)[0] == expected


def test_a_direct_store_link_is_badged_by_host_not_flagged_as_broken():
    html = sr.shop_html({"query": "jacket", "products": [PRODUCT]})
    assert "nordstrom.com" in html and "interstitial" not in html

    bare = {**PRODUCT}
    bare.pop("retailer_url")  # the open-web shape: direct link, nothing to resolve
    html2 = sr.shop_html({"query": "jacket", "products": [bare]})
    assert "nordstrom.com" in html2 and "interstitial" not in html2


def test_a_real_google_interstitial_is_still_flagged():
    """The failure the badge exists for, and the only one it should now report."""
    bad = {**PRODUCT, "product_url": "https://www.google.com/shopping/product/1"}
    bad.pop("retailer_url")
    assert "google interstitial" in sr.shop_html({"query": "q", "products": [bad]})


def test_a_reference_card_is_not_badged_as_a_broken_retailer_link():
    """EURA_VISUAL_CARDS_ENABLED is deliberately independent of EURA_SHOP_ENABLED: a
    reference card is a comprehension aid, not commerce. Badging it 'unresolved' would
    report a failed link resolution on a card that never asked for one."""
    html = sr.run_shop_html(
        "run",
        [{"n": 1, "user": "u", "eura": "e", "reference_cards": [{"item_name": "camp collar shirt"}]}],
    )
    assert "reference card" in html and "interstitial" not in html


def test_the_run_report_renders_every_turn_in_order_including_the_empty_ones():
    """A turn that returned nothing is RENDERED as returning nothing rather than omitted:
    'no products here' and 'the harness dropped the products' have to look different."""
    html = sr.run_shop_html(
        "coach run",
        [
            {"n": 1, "user": "hi", "eura": "hello"},
            {"n": 2, "user": "find me a jacket", "eura": "three", "products": [PRODUCT]},
        ],
        meta="warm · 2 turns",
    )
    assert html.count('<div class="turn">') == 2
    assert "no cards or products on this turn" in html
    assert html.index("Turn 1") < html.index("Turn 2")
    assert "Tan Suede Trucker" in html and "warm · 2 turns" in html


def test_user_text_is_escaped_into_the_page():
    """User turns are free text and land in HTML. A stray angle bracket must not eat the
    rest of the report."""
    html = sr.run_shop_html("r", [{"n": 1, "user": "<script>x</script>", "eura": "ok"}])
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_a_product_with_no_image_gets_a_placeholder_not_a_broken_tag():
    html = sr.shop_html({"query": "q", "products": [{"title": "T", "product_url": "u"}]})
    assert "<img src=''" not in html
    assert "background:#f4f2ef" in html


def test_both_templates_load_and_expose_their_blocks():
    doc, card = sr.load_shop_template()
    assert "$cards" in doc.template and "$title" in card.template
    rdoc, turn, rcard = sr.load_run_template()
    assert "$turns" in rdoc.template
    assert "$cards" in turn.template and "$n" in turn.template
    assert "$title" in rcard.template and "$img" in rcard.template
    # The card block must not have leaked into the turn block, or every card renders twice.
    assert "$img" not in turn.template


def test_mart_mcp_uses_the_shared_renderer():
    """The dedupe gate. These were private functions in mart_mcp/server.py; the coaching
    harness needed the same cards and the wrong answer was a second copy."""
    import mart_mcp.server as m

    assert m._shop_html is sr.shop_html
    assert m._host_of is sr.host_of
    assert m._card_img_src is sr.card_img_src
    assert m._load_shop_template is sr.load_shop_template


@pytest.mark.parametrize("missing", ["query", "budget_max", "ts", "response"])
def test_a_stash_missing_a_field_still_renders(missing):
    """Old stashes predate fields. A report that raises is a report nobody reads."""
    stash = {"query": "q", "budget_max": 100, "ts": "t", "response": "r", "products": [PRODUCT]}
    stash.pop(missing)
    assert sr.shop_html(stash)
