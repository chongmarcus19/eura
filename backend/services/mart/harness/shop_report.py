"""Product-card rendering, in ONE place.

Every surface that shows a human what commerce actually returned — the mart MCP's
`view_shop_results` / `get_shop_results` / `open_shop_results`, and the coaching
harness's per-run report — renders the same object: a product with a title, a
brand, a price, a source, a link and a picture. Before this module the mart MCP
owned the only implementation, as private functions inside a 3,700-line server,
and the coach harness could not reach it. The choice was to duplicate the renderer
or to leave a commerce run unviewable, and both are wrong.

The FORMAT stays in `templates/` rather than in code, which is the convention the
mart reports already follow: a run fills slots, and a restyle is a template edit
with no Python change. `string.Template` ($-substitution) is used so the CSS
braces pass through untouched.

TWO REPORTS, ONE CARD. `shop_html` renders one stash — a single shop turn, which
is what the mart MCP asks for. `run_shop_html` renders a whole coaching run: every
turn in order, what she said, and what (if anything) the user would have SEEN next
to it. They share `_card_html`, so a card cannot look one way in one report and
another way in the other.
"""

from __future__ import annotations

import html as _html
import string
from pathlib import Path
from typing import Any

__all__ = [
    "card_img_src",
    "host_of",
    "link_status",
    "lane_label",
    "load_run_template",
    "load_shop_template",
    "run_shop_html",
    "shop_html",
]

TEMPLATES = Path(__file__).resolve().parent / "templates"
SHOP_TEMPLATE_PATH = TEMPLATES / "shop_report.html"
RUN_TEMPLATE_PATH = TEMPLATES / "shop_run_report.html"

_shop_template_cache: tuple[string.Template, string.Template] | None = None
_run_template_cache: tuple[string.Template, string.Template, string.Template] | None = None


def host_of(url: Any) -> str:
    """Bare hostname for the retailer-link badge (board #133), e.g. 'nordstromrack.com'."""
    from urllib.parse import urlparse

    try:
        host = urlparse(str(url or "")).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


#: Hosts that mean "Google sent you to a comparison page, not to a store". `product_link`
#: from SerpAPI's google_shopping engine is one of these; `aclk` is its ad redirector.
GOOGLE_HOSTS = ("google.com", "google.co.uk", "googleadservices.com")


def link_status(it: dict[str, Any]) -> tuple[str, str]:
    """Is this card's buy link a real store page? Returns (kind, host).

    kind is "resolved" | "direct" | "interstitial" | "none".

    WHY THIS IS NOT JUST `retailer_url`. It was, and it was WRONG in the direction that
    does damage. `retailer_url` is stamped by services/mart/retailer_links.py only when an
    `immersive_product_page_token` was resolved — which happens on the GOOGLE SHOPPING lane
    and nowhere else. With EURA_SHOP_OPENWEB_PRIMARY on, results arrive from the open web
    with `taylorstitch.com/products/...` already on the row: no token, so nothing to
    resolve, so no `retailer_url`. The first live commerce run (coach-shop_live-warm-321e4aef,
    2026-08-26) returned fifteen products, every one a direct store page, and a badge keyed
    on `retailer_url` alone called all fifteen "google (unresolved)".

    That is worse than no badge. A reviewer told the links are broken stops reading the
    cards, and the number they would have reported — "100% of commerce links dead" — is the
    opposite of the truth. So the question asked here is the one that actually matters to a
    user: does this URL go to a shop. "resolved" and "direct" both do; only "interstitial"
    is the failure the badge was built to catch.
    """
    url = str(it.get("product_url") or it.get("url") or "").strip()
    if not url:
        return "none", ""
    host = host_of(url)
    if any(host == g or host.endswith("." + g) for g in GOOGLE_HOSTS):
        return "interstitial", host
    # A resolved token and a natively-direct link both land on a store; keeping them
    # distinct lets a report show WHICH lane produced the link without implying the
    # open-web one is broken.
    return ("resolved" if it.get("retailer_url") else "direct"), host


def card_img_src(it: dict[str, Any]) -> str:
    """The `src` a report card should render, or "" for the grey placeholder.

    R4 Pass B (N4). Catalog rows are deliberately never base64'd — Shopify's usage guidelines say
    images "must be rendered in real-time (not downloaded to servers)", and baking base64 into a
    saved report is exactly downloading to a server. `_embed_images` honours that by skipping them.
    But the card renderers only ever read `image_b64`, so every Catalog-served row rendered as a
    blank grey box — the compliance decision silently became a rendering bug, and after tier 2 most
    of the feed is Catalog.

    A LIVE URL IS THE COMPLIANT ANSWER, not a workaround. The browser fetches the CDN image at
    render time and nothing is stored server-side, which is what the rule asks for. The URL is
    already on the row from the Catalog response.

    THE FALLBACK IS SCOPED TO ROWS THAT HAVE NO BASE64, WHICH IS THE POINT. It is not a universal
    "use the URL if you have one": the SerpAPI thumbnails are Google-CDN hotlink-protected and
    render as a 403 broken image when linked directly — that 403 is the entire reason
    `_embed_images` exists (board #69). So base64 wins wherever it exists, and the raw URL is used
    only where the base64 was deliberately withheld.

    A REFERENCE CARD IS THE THIRD CASE. It carries no `engine` and no base64 unless something baked
    one, and its `image_url` is Eura's own asset rather than a hotlink-protected Google thumbnail —
    so it renders from the URL. Marked by `card_kind='reference'` at the call site rather than
    guessed at here, because "no engine key" is also what a malformed product row looks like.
    """
    b64 = str(it.get("image_b64") or "")
    if b64:
        return b64
    if (it.get("engine") or "") == "catalog" or it.get("card_kind") == "reference":
        return str(it.get("image_url") or "")
    return ""


#: What the retrieval layer calls each lane (`services/mart/retrieval/base.py`).
LANE_LABELS = {"catalog": "Shopify Catalog", "serpapi": "SerpAPI (open web)"}


def lane_label(it: dict[str, Any]) -> str:
    """Which lane served this row, for the face of the artifact.

    THE REASON THIS IS RENDERED RATHER THAN REASONED ABOUT. Between 2026-08-26 posts 9 and 10,
    two people reached opposite conclusions about which lane the commerce runs had measured, by
    reading a flag name and inferring. `retrieval/base.py` puts `engine` on every row exactly so
    a mixed pool stays attributable — Branch B blends Catalog survivors with SerpAPI backfill
    inside ONE result set, so the lane is a property of the ROW and not of the run. A per-run
    note could not be correct even in principle.

    "lane unknown" is honest and load-bearing: `recommend._card` dropped `engine` until this
    round, so every product captured before it reads unknown rather than being guessed at.
    """
    engine = str(it.get("engine") or "").strip().lower()
    if not engine:
        # The URL is a weaker but real signal — Catalog rows carry Shopify's own campaign tag.
        url = str(it.get("product_url") or "")
        if "utm_medium=catalog" in url:
            return "Shopify Catalog (by url tag)"
        return "lane unknown"
    return LANE_LABELS.get(engine, engine)


def _split(raw: str, *markers: str) -> list[str]:
    """Cut a template into its blocks on `<!--NAME-->` ... `<!--/NAME-->` fences."""
    out = [raw]
    for m in markers:
        head, _, tail = out.pop().partition(f"<!--{m}-->")
        out += [head, tail.replace(f"<!--/{m}-->", "").strip()]
    return out


def load_shop_template() -> tuple[string.Template, string.Template]:
    """Load + cache the single-stash report template as (document, card).

    Read ONCE and cached: the format isn't rebuilt per run, only its data slots.
    """
    global _shop_template_cache
    if _shop_template_cache is None:
        doc, card = _split(SHOP_TEMPLATE_PATH.read_text(encoding="utf-8"), "CARD")
        _shop_template_cache = (string.Template(doc), string.Template(card))
    return _shop_template_cache


def load_run_template() -> tuple[string.Template, string.Template, string.Template]:
    """Load + cache the whole-run report template as (document, turn, card)."""
    global _run_template_cache
    if _run_template_cache is None:
        doc, turn, card = _split(RUN_TEMPLATE_PATH.read_text(encoding="utf-8"), "TURN", "CARD")
        _run_template_cache = (
            string.Template(doc),
            string.Template(turn),
            string.Template(card),
        )
    return _run_template_cache


def _card_html(card_t: string.Template, it: dict[str, Any]) -> str:
    """ONE product card. Shared by both reports so they cannot drift."""
    img = card_img_src(it)
    img_tag = f"<img src='{img}' alt=''>" if img else "<div style='height:230px;background:#f4f2ef'></div>"
    # Board #133 verification: fold the resolved-retailer badge into the source slot
    # (no template change needed). retailer_url present => link resolved.
    #
    # A REFERENCE CARD HAS NO RETAILER AND IS NOT MEANT TO — it is a comprehension aid, not
    # commerce (EURA_VISUAL_CARDS_ENABLED is deliberately independent of EURA_SHOP_ENABLED).
    # Badging it "google (unresolved)" would report a broken link resolution on a card that
    # never asked for one.
    is_reference = it.get("card_kind") == "reference"
    if is_reference:
        badge = " · reference card · illustration, not an offer"
        src = str(it.get("source") or "")
    else:
        src = str(it.get("source") or "?")
        kind, host = link_status(it)
        badge = {
            "resolved": f" · 🔗 {host}",
            "direct": f" · 🔗 {host}",
            "interstitial": " · ⚠️ google interstitial (no store link)",
            "none": " · ⚠️ no link",
        }[kind]
        badge += " · " + lane_label(it)
    # A CARD WHOSE PICTURE DID NOT LOAD MUST SAY SO. `_bake_row` swallows a failed fetch and
    # leaves the grey placeholder, which is also what a row that never had an image looks like
    # — so a reader eyeballing the page infers "no picture" from an absence and cannot tell a
    # broken CDN from a product with no photo. Same class as the link badge: state it, do not
    # leave it to be inferred from a missing thing.
    if not img and (it.get("image_url") or it.get("image_b64")):
        badge += " · ⚠️ image failed to load"
    # A REFERENCE CARD HAS NO BRAND, PRICE OR LINK TO RENDER (2026-08-26). Rendering "?" for
    # each of the three, as the shop path does, told a reviewer that three fields were MISSING
    # from a card whose whole contract is that they do not exist — and a "?" price beside a
    # picture is exactly the storefront reading this round removed. The absence is stated
    # instead, in the badge, and the slots go empty.
    return card_t.substitute(
        img=img_tag,
        url=_html.escape("" if is_reference else str(it.get("product_url") or "#")),
        title=_html.escape(str(it.get("title") or it.get("item_name") or "")),
        brand=_html.escape("" if is_reference else str(it.get("brand") or "?")),
        price=_html.escape("" if is_reference else str(it.get("price") or "?")),
        source=_html.escape(src + badge),
    )


def shop_html(stash: dict[str, Any]) -> str:
    """Fill the shop report template with ONE stash's data (images already base64-baked).

    Format/CSS live in templates/shop_report.html — this only injects values into the slots
    ($query/$budget/$ts/$grade/$response/$cards, and per card $img/$url/$title/$brand/
    $price/$source).
    """
    from eura_mcp.build_loop import render_in_budget as _render_in_budget

    doc_t, card_t = load_shop_template()
    g = stash.get("shop_grade") or {}
    grade = (
        f"grade: count {g.get('count')} · all_image {g.get('all_have_image')} · "
        f"all_url {g.get('all_have_url')} · budget {_render_in_budget(g)} · "
        f"brands {_html.escape(', '.join(g.get('brands') or []))}"
    )
    cards = [_card_html(card_t, it) for it in stash.get("products", [])]
    return doc_t.substitute(
        query=_html.escape(str(stash.get("query") or "?")),
        budget=_html.escape(str(stash.get("budget_max"))),
        ts=_html.escape(str(stash.get("ts") or "")),
        grade=grade,
        response=_html.escape(str(stash.get("response") or "")),
        cards="".join(cards),
    )


def run_shop_html(title: str, turns: list[dict[str, Any]], meta: str = "") -> str:
    """The WHOLE RUN, in order: each turn's words and what the user would have SEEN with them.

    This is the artifact a commerce batch is read from. A per-stash report answers "what did
    that one search return"; a reviewer grading a conversation needs "she said this, and THIS
    is what was on the screen while she said it" — which is a property of the turn, not of the
    search. A turn that returned nothing is RENDERED AS RETURNING NOTHING rather than omitted,
    because "no products here" and "the harness dropped the products" have to look different.

    `turns` are plain dicts: {n, user, eura, products, reference_cards, note}. Nothing here
    fetches or bakes — images must already be on the rows (base64 for SerpAPI thumbnails,
    which 403 on a direct hotlink; live URLs for Catalog and reference cards).
    """
    doc_t, turn_t, card_t = load_run_template()
    blocks = []
    for t in turns:
        products = list(t.get("products") or [])
        refs = [{**r, "card_kind": "reference"} for r in (t.get("reference_cards") or []) if isinstance(r, dict)]
        rows = products + refs
        cards = "".join(_card_html(card_t, it) for it in rows if isinstance(it, dict))
        if not cards:
            # The empty state is deliberate and load-bearing — see the docstring.
            cards = "<div class='none'>no cards or products on this turn</div>"
        blocks.append(
            turn_t.substitute(
                n=_html.escape(str(t.get("n") or "?")),
                user=_html.escape(str(t.get("user") or "")),
                eura=_html.escape(str(t.get("eura") or "")),
                note=_html.escape(str(t.get("note") or "")),
                count=f"{len(products)} product(s) · {len(refs)} reference card(s)",
                cards=cards,
            )
        )
    return doc_t.substitute(
        title=_html.escape(title or "coach run"),
        meta=_html.escape(meta),
        turns="".join(blocks),
    )
