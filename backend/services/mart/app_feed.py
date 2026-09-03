"""Serialize a harness blended-feed into the app's REST ``GET /mart/feed`` ``data`` shape.

This is the ONE place the harness engine's blended-feed dict
(``services/mart/harness/feed_blend.py::build_blended_feed``) becomes the app response.
It is a PURE function — Slice 1a calls it after ``Mart.ensure_feed()``; the MCP tools keep
rendering the raw blend. Keeping it pure + isolated is what lets the shape-contract test
(``tests/test_mart_app_contract.py``) lock the mapping without booting a route or a DB.

The mapping (which harness field → which ``MartProduct``/``MartFeedResponse`` field, and how
the retired closet-gap fields stay present under ``api/CLAUDE.md``'s never-remove-response-
fields rule) is documented in ``docs/plans/EURA_MART_SLICE1_RESPONSE_CONTRACT.md`` (§4.1c).

Design invariants the contract test enforces:
  - Every REQUIRED ``MartProduct`` / ``MartFeedResponse`` field is present (never-remove).
  - ``product_id`` is always a stable non-empty string (SerpAPI id, else a ``syn_`` hash of
    (title, source)) so ``mart_bookmarks`` / analytics keys survive.
  - Looks serialize as a NEW additive ``data.looks[]`` (containers, NOT flattened into
    ``items[]``); a saved look keys on ``look:<look_id>``.
  - ``items[]`` stays exactly ``MartProduct[]`` in feed order → the existing grid is unchanged.
  - ``page==1`` / ``has_more==False`` — the feed is one stable drop, no pages.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any
from urllib.parse import parse_qs, urlsplit

from services.mart.display_title import display_title
from services.mart.harness.identity import product_identity

logger = logging.getLogger(__name__)

# The standalone origins the engine emits (gap/affinity/enhancement). Used as the non-null
# fallback for `origin` when an entry omits it, so the field is always a stable key.
_DEFAULT_ORIGIN = "affinity"

# --------------------------------------------------------------------------------------------
# The buy link — and the cart-URL backstop
# --------------------------------------------------------------------------------------------

# Path SEGMENTS that mean "this URL is a cart or a checkout, not a product page".
#
# SEGMENTS, NOT SUBSTRINGS, and the distinction is load-bearing: `/products/checkout-tote` and
# `/products/go-cart` are legitimate product slugs that a naive `"/cart" in url` would condemn,
# and condemning a good URL is the failure that actually reaches a user (they lose the card's
# real destination for a made-up reason). Splitting on "/" makes the test exact.
_CART_PATH_SEGMENTS: frozenset[str] = frozenset({"cart", "carts", "checkout", "checkouts"})

# Shopify and most carts also expose an add-to-cart as a QUERY param on an otherwise ordinary
# path, which the segment test cannot see.
_CART_QUERY_KEYS: frozenset[str] = frozenset({"add-to-cart", "add_to_cart"})


def _is_cart_url(url: Any) -> bool:
    """True when `url` lands the user in a cart/checkout rather than on a product page.

    THE ROW THIS EXISTS FOR: Shopify Catalog's `checkout_url` is a cart permalink
    (`https://us.sunspel.com/cart/45672032862260:1?_gsid=...`) — it ADDS the variant to the cart
    and opens the cart page. `catalog_mapper` now prefers the variant's product url, so this is
    the belt-and-braces guard for anything that still slips through: a mapper regression, a
    Shopify response shape change, or a row minted by some future retrieval engine.

    Never raises. A URL it cannot parse is not a cart URL — the safe direction, because the
    caller DOWNGRADES on a true and keeps the link on a false."""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parts = urlsplit(url)
    except ValueError:  # malformed input is not our problem to diagnose here
        return False
    if any(seg.lower() in _CART_PATH_SEGMENTS for seg in parts.path.split("/") if seg):
        return True
    return any(k.lower() in _CART_QUERY_KEYS for k in parse_qs(parts.query))


def _buy_url(entry: dict[str, Any]) -> Any:
    """The URL the card's buy button opens: `retailer_url or url`, with cart URLs demoted.

    The ordinary answer is unchanged — the resolved retailer link wins over the Google Shopping
    link (board #133), which is what every existing caller and test expects.

    THE BACKSTOP NEVER DROPS THE ITEM, deliberately. A card pointing at a cart still beats no
    card at all, and the blend's short-reason instrumentation attributes every missing slot to a
    stage — a silent filter here would subtract from the drop with nothing able to say why. So
    the only move available is to prefer the OTHER url when the chosen one is a cart and the
    other one is not; when both are carts (or the other is empty) the chosen one still ships."""
    retailer, url = entry.get("retailer_url"), entry.get("url")
    # Spelled out rather than `other = url if chosen is retailer else retailer`: an identity
    # test between two strings is true or false for reasons (interning) that have nothing to do
    # with the question being asked.
    chosen, other = (retailer, url) if retailer else (url, retailer)
    if _is_cart_url(chosen) and other and not _is_cart_url(other):
        logger.warning(
            "mart: cart URL demoted on the buy link (title=%r source=%r cart=%r) — "
            "the mapper should not be minting these; check catalog_mapper.to_feed_dict",
            entry.get("title"),
            entry.get("source"),
            chosen,
        )
        return other
    return chosen


def _synth_product_id(title: Any, source: Any) -> str:
    """A STABLE synthetic id for a product SerpAPI didn't give a `product_id` (mock/dev
    path, or a sparse row). Stable so the SAME (title, source) keys the SAME bookmark across
    drops — a random id would orphan saves. Real SerpAPI ids always win when present."""
    base = f"{(title or '').strip().lower()}|{(source or '').strip().lower()}"
    return "syn_" + hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def _product_id_of(entry: dict[str, Any]) -> str:
    pid = str(entry.get("product_id") or "").strip()
    return pid or _synth_product_id(entry.get("title"), entry.get("source"))


def _look_product_id(entry: dict[str, Any]) -> str:
    """A stable, non-colliding id for a look (mart_bookmarks PK / analytics key).

    Prefer `look:<look_id>` (or the name). If BOTH are missing, derive a stable id from the
    look's piece identities instead of the bare shared constant ``"look:"`` — two nameless
    looks must not collapse to one bookmark key."""
    raw = str(entry.get("look_id") or entry.get("name") or "").strip()
    if raw:
        return f"look:{raw}"
    basis = "|".join(
        f"{(it.get('title') or '').strip().lower()}~{(it.get('source') or '').strip().lower()}"
        for it in (entry.get("items") or [])
    )
    return "look:syn_" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


def serialize_item(entry: dict[str, Any]) -> dict[str, Any]:
    """A standalone harness feed item (``type != "look"``) → a ``MartProduct``-shaped dict.

    Keeps every required ``MartProduct`` field (never-remove), maps the live product fields,
    exposes the harness-native fields (``origin``/``rationale``/``category``/…) additively,
    and pins the retired closet-gap fields to safe defaults."""
    return {
        # --- live product fields ------------------------------------------------
        # `_product_id_of` reads the RAW entry and must keep doing so: it hashes (title, source)
        # when SerpAPI gave no id, so cleaning the title first would re-key every synthetic
        # bookmark. Identity off the raw record, display off `display_title` — R6 C4.
        #
        # THE FUTURE HAZARD, recorded here because the swept code is not where it will appear:
        # nothing today matches on this string (mart_bookmarks and mart_events both key on
        # product_id, and the app uses `title` for display and accessibility labels only). But
        # `Mart._resolve_card` resolves a gesture ref by TITLE, so when the Slice 2 feedback
        # endpoints land they must send `product_id`, never the rendered title — a cleaned title
        # would silently fail to resolve against the raw one, which is the P1/P2 mis-target class
        # `harness/identity` was written to close.
        "product_id": _product_id_of(entry),
        "title": display_title(entry.get("title")),
        "brand": entry.get("brand"),
        "price": entry.get("price"),
        "currency": entry.get("price_currency") or "USD",
        "image_url": entry.get("image_url"),
        "image_urls": entry.get("image_urls") or ([entry.get("image_url")] if entry.get("image_url") else []),
        # resolved retailer link (board #133) wins over the Google Shopping link, with the
        # cart-URL backstop applied — see `_buy_url`.
        "product_url": _buy_url(entry),
        "source": entry.get("source"),
        "rating": entry.get("rating"),
        "reviews": entry.get("reviews"),
        # --- harness-native fields (1d renders these) ---------------------------
        # `origin` is the non-null taste-first replacement for the retired `gap_id`: it keys
        # the frontend keyExtractor + /mart/events and drives the badge copy (ORIGIN_LABEL).
        # Falls back to `_DEFAULT_ORIGIN` so it's never null (a null key orphans bookmarks).
        "origin": entry.get("origin") or _DEFAULT_ORIGIN,
        "rationale": entry.get("rationale"),
        "category": entry.get("category"),
        "need": entry.get("need"),
        "score": entry.get("score"),
        "retailer_url": entry.get("retailer_url"),
        "gap_category": entry.get("category") or "",
        # Pinned to "starter", NOT "gap": shipped clients fire the retired /mart/feed/item
        # scoring fetch ONLY on mode==="gap" (MartScreen.handleItemPress) — which on a
        # zero-closet user renders a fabricated 0% "Closet Integration" block, and once that
        # endpoint is retired shows a permanent error. "starter" is the safe member of the
        # frozen "starter"|"gap" union (benign "Wardrobe Essential" copy). The 1d detail modal
        # reads origin/rationale, so the mode-gated branch is gone (the field stays present).
        "mode": "starter",
    }


def serialize_look_item(it: dict[str, Any]) -> dict[str, Any]:
    """A piece INSIDE a look → a ``MartLookItem`` dict (a leaner product shape + role fields)."""
    return {
        # Same split as `serialize_item`: identity off the raw record, display cleaned.
        "product_id": _product_id_of(it),
        "title": display_title(it.get("title")),
        "brand": it.get("brand"),
        "price": it.get("price"),
        "currency": it.get("price_currency") or "USD",
        "image_url": it.get("image_url"),
        "image_urls": it.get("image_urls") or ([it.get("image_url")] if it.get("image_url") else []),
        # Same buy link, same backstop as `serialize_item` — a look's pieces are bought the
        # same way its standalone cousins are, and a cart URL is no better inside a look.
        "product_url": _buy_url(it),
        "source": it.get("source"),
        # role context (what this piece IS in the look)
        "slot": it.get("slot"),
        "category": it.get("category"),
        "descriptor": it.get("descriptor"),
        "eura_pov": it.get("eura_pov"),
        "role_score": it.get("role_score"),
        "on_color": it.get("on_color"),
    }


def serialize_look(entry: dict[str, Any]) -> dict[str, Any]:
    """A look container entry (``type == "look"``) → a ``MartLook`` dict. A look is kept WHOLE
    (CD #188), never flattened into ``items[]``. It keys on ``look:<look_id>`` so the app can
    bookmark / react to it as one unit (CD #200)."""
    items = [serialize_look_item(it) for it in (entry.get("items") or [])]
    return {
        "type": "look",
        "look_id": entry.get("look_id"),
        "product_id": _look_product_id(entry),
        "name": entry.get("name"),
        "taste_lane": entry.get("taste_lane"),
        "palette": entry.get("palette"),
        "silhouette": entry.get("silhouette"),
        "eura_pov": entry.get("eura_pov"),
        "items": items,
        "item_count": entry.get("item_count", len(items)),
        "role_total": entry.get("role_total"),
        "covered": entry.get("covered"),
        "complete": entry.get("complete"),
        "set_score": entry.get("set_score"),
        # The look's QUALITY number, mirroring `feed_blend._look_coherence`: grader coherence when
        # a grade is present, else the mean role score. The grader is off in production since the
        # look/grid decoupling, so reading `set_coherence` alone would ship a hard null on every
        # drop while the number that actually ordered the looks sat unused one key away.
        "set_coherence": (
            entry.get("set_coherence") if entry.get("set_coherence") is not None else entry.get("set_score")
        ),
    }


def _default_message(n_looks: int, n_items: int) -> str:
    if n_looks and n_items:
        return (
            f"Your drop — {n_looks} look{'s' if n_looks != 1 else ''} and {n_items} piece{'s' if n_items != 1 else ''}."
        )
    if n_looks:
        return f"Your drop — {n_looks} look{'s' if n_looks != 1 else ''}."
    if n_items:
        return f"Your drop — {n_items} piece{'s' if n_items != 1 else ''} picked for you."
    return "No picks right now — check back soon."


def _reaction_key(entry: dict[str, Any]) -> tuple[str, str]:
    """The key `Mart.reactions()` filed this entry under. Must agree with that method exactly —
    a mismatch here is a silent miss (every card reads as un-reacted), not an error."""
    if entry.get("type") == "look":
        return ("look", str(entry.get("look_id") or "").strip().lower())
    return product_identity(entry)


def _legacy_drop_summary(feed: list[dict[str, Any]]) -> str:
    """Give pre-summary stored drops a useful header without rebuilding them.

    Drops are intentionally stable and persisted whole, so anything created before
    ``drop_summary`` shipped has no model-written line to return.  Rebuilding on GET would change
    the user's Mart, spend a full generation pass, and violate that stability contract.  The
    stored cards do contain enough display metadata for a modest one-sentence description,
    though.  This is only a compatibility fallback; a need-gen summary always wins.
    """

    def _unique(values: list[Any], *, limit: int) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for value in values:
            label = " ".join(str(value or "").split()).strip()
            key = label.casefold()
            if not label or key in seen:
                continue
            seen.add(key)
            out.append(label)
            if len(out) == limit:
                break
        return out

    def _join(labels: list[str]) -> str:
        if len(labels) < 2:
            return labels[0] if labels else ""
        if len(labels) == 2:
            return f"{labels[0]} and {labels[1]}"
        return f"{', '.join(labels[:-1])}, and {labels[-1]}"

    looks = _unique([entry.get("name") for entry in feed if entry.get("type") == "look"], limit=2)
    categories = _unique(
        [entry.get("category") for entry in feed if entry.get("type") != "look"],
        limit=3,
    )

    if looks and categories:
        return f"I built this drop around {_join(looks)}, then added {_join(categories)} to round it out."
    if looks:
        return f"I built this drop around {_join(looks)}."
    if categories:
        return f"I pulled {_join(categories)} to round out your rotation."
    return ""


def build_app_feed_response(
    blend: dict[str, Any] | None,
    *,
    closet_size: int = 0,
    message: str | None = None,
    building: bool = False,
    build_failed: bool = False,
    reactions: dict[tuple[str, str], str] | None = None,
) -> dict[str, Any]:
    """Turn a harness ``build_blended_feed`` result into the ``data`` payload for
    ``GET /mart/feed`` — a superset of ``MartFeedResponse`` (``mart.types.ts``).

    Iterates ``blend["feed"]`` (the canonical ordered mix: looks lead, then items) so the
    response preserves drop ORDER — position + ``product_id`` are the diff substrate for the
    later delta surface (CD #7). ``looks`` is a NEW additive array; ``items`` stays exactly
    ``MartProduct[]``. Pagination is retired: ``page:1``/``has_more:false``, kept present so
    no client breaks. A ``None``/empty blend yields a valid EMPTY drop rather than raising —
    the route must never 500 on a feed that didn't build."""
    blend = blend or {}
    feed = blend.get("feed") or []
    items = [serialize_item(e) for e in feed if e.get("type") != "look"]
    looks = [serialize_look(e) for e in feed if e.get("type") == "look"]

    # THE WIRE CONTRACT, stated once so it cannot be got wrong: the key here is the SAME
    # `product_id` string the card carries (and the same one the client already posts back to
    # /mart/signal), so the client does a plain string lookup and never normalizes anything.
    # The identity -> product_id conversion happens HERE, server-side, deliberately: the ledger
    # speaks `product_identity` and the wire speaks `product_id`, and those two keyspaces must
    # not be collapsed — `_product_id_of` is what MINTED the id the client is holding.
    reaction_map: dict[str, str] = {}
    for entry in feed:
        kind = (reactions or {}).get(_reaction_key(entry))
        if kind:
            is_look = entry.get("type") == "look"
            reaction_map[_look_product_id(entry) if is_look else _product_id_of(entry)] = kind

    if building:
        message = message or "Eura is putting your drop together…"

    return {
        # --- MartFeedResponse required fields (never-remove) --------------------
        # "starter" (not "gap"): the safe union member — see serialize_item's mode note.
        "mode": "starter",
        "item_count": len(items),
        "closet_size": closet_size,
        "items": items,
        "message": message or _default_message(len(looks), len(items)),
        "page": 1,
        "has_more": False,
        # A first drop takes ~50s (need-gen + SerpAPI sweep + judge), past the client's 60s
        # timeout — so it builds in the BACKGROUND and this flag tells the client to show a
        # loading state and re-fetch. Additive; absent/false on every stored drop.
        "building": building,
        # A background build failed and automatic polling must stop. The client may
        # explicitly retry with GET /mart/feed?retry=true.
        "build_failed": build_failed,
        # --- MartFeedResponse optional fields kept for the header --------------
        "gap_count": len(items),
        # --- NEW additive fields (1d renders looks; feed_meta is drop provenance) ---
        "looks": looks,
        # ONE LINE, IN EURA'S VOICE, ABOUT THIS DROP (board id 14). Written by need-gen in the
        # same call that planned the needs, so it costs nothing extra, and it is what makes the
        # feedback box usable: the user cannot correct a drop they cannot see the reasoning for.
        #
        # A model-written line wins. A persisted drop from before summaries existed gets a small,
        # deterministic description from the cards it already contains, avoiding both a costly
        # rebuild and the old "2 looks and 2 pieces" header. Empty/building responses stay empty.
        "drop_summary": str(blend.get("drop_summary") or _legacy_drop_summary(feed)),
        # Which cards this user has already reacted to, so the client's card lock survives a
        # restart instead of re-opening every card for a second, double-counting tap. Always
        # present (empty on a drop with no reactions) — a client must never have to tell "no
        # reactions" apart from "field missing".
        "reactions": reaction_map,
        "feed_meta": {
            "size": blend.get("size"),
            "ratio": blend.get("ratio"),
            "origins": blend.get("origins") or {},
            "thin": blend.get("thin"),
        },
    }
