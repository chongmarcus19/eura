"""Getting a finished search onto the phone without waiting for the user to speak again.

THE DEFECT THIS EXISTS FOR. Prod, 2026-08-31:

    21:39:20.815  user: "Can you find me some h and m shirts?"
    21:39:29.724  eura: "Let me pull a few options. One sec."
    21:39:32.316  shop_async_search_ms=10601 (5 results)        <- RESULTS READY
                        ... 33 seconds of nothing on screen ...
    21:40:05.461  user: "Hello."                                <- he gave up and spoke
    21:40:10.784  eura: "Found a few. The Oxford shirt at $24.99..."  + cards

The search finished in 10.6s and the cards sat in memory for another 33. `_fire_shop_search`'s
done-callback stashed the result on `_pending_shop` and notified nobody, and `_narrate_pending_shop`
has exactly one production caller — inside `process_user_request`. So a completed search reached
the phone if and only if the user spoke again, for up to EURA_SHOP_PENDING_TTL_SEC (120s).

The slow search is a separate, smaller problem (a cold SerpAPI query is genuinely 7-9s — see
utils/config.py's own measurement). Fix the delivery and the freeze is bounded no matter how slow
the search gets; fix only the search and the freeze comes back the first time SerpAPI has a bad day.

WHY A MODULE AND NOT A LINE IN THE CALLBACK. Same reason `camera_transport` exists: the controller
must not import `api.routes.hume` (hume imports the controller, lazily, and the cycle is real), and
a background task pushing to a websocket is a thing that needs a testable seam rather than a
mock-the-world integration test. `closet_ingest._run_invocation_cv` already does exactly this shape
for `invocation_cv_ready`; this is that pattern with the injection moved to controller construction,
because a done-callback has no session in scope.

WHAT IT DELIVERS AND WHAT IT DOES NOT. Cards, not voice. There is no path in the backend to make
Hume speak outside a CLM response — the whole SSE stream becomes one TTS utterance (api/routes/
hume.py's own note). She still narrates on the next turn; this only stops the CARDS waiting for it.
The spoken half is the phone's job (`shop_pending` / `shop_done` and `sendAssistantInput`).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

# An async "push this to the phone" — returns True when a live handset took it. Mirrors
# `camera_transport.DeliverFn`; the payload is the whole frame so one seam carries cards, the
# pending signal and the terminal signal rather than three.
ShopDeliverFn = Callable[[dict], Awaitable[bool]]


async def deliver_shop_result(
    deliver: ShopDeliverFn | None,
    pending: dict,
    *,
    log_tag: str = "",
) -> bool:
    """Push a finished search to the phone and mark the slot delivered. Never raises.

    Returns whether a live handset took the cards.

    MARKS THE SLOT, and that is not bookkeeping — it is the difference between one card strip and
    two. `_narrate_shop_products` returns its products in `data`, and `generate_live_response`
    pushes whatever is in `data["products"]`. Leaving the slot unmarked means the narration turn
    re-pushes the same five cards the user has already been looking at for half a minute.

    SENDS A TERMINAL FRAME ON EVERY EXIT — cards, empty, or error. The phone starts a spoken
    progress beat when a search goes pending, and a beat with no terminal signal is a stuck flag
    that keeps firing into an empty session. A failure that degrades to silence is survivable; one
    that degrades to Eura muttering "still working on it" forever is not.
    """
    prefix = f"[{log_tag}] " if log_tag else ""
    products = pending.get("products") or []
    query = pending.get("query", "")
    failed = bool(pending.get("error"))

    if deliver is None:
        # No phone attached to this controller (text door, harness, sim). Not an error — the
        # narration path still works exactly as it did.
        logger.info("%sshop_deliver: no transport | query=%r", prefix, query)
        return False

    pushed = False
    try:
        if products:
            pushed = await deliver({"type": "shop_products", "products": products, "label": query})
    except Exception:  # noqa: BLE001 — delivery must never cost the turn or the results
        logger.warning("%sshop_deliver: card push failed | query=%r", prefix, query, exc_info=True)
        pushed = False

    if pushed:
        # NOW resolve the retailer links, with the cards already on screen (EURA_SHOP_DEFER_LINKS).
        # Awaited rather than spawned: we are already in a background task, nobody is waiting on
        # us, and awaiting keeps the update strictly after the push it amends.
        #
        # A DISTINCT FRAME TYPE, and it took a matching frontend change to actually mean anything.
        # Resolution rewrites every product URL. The frontend keyed an artifact's identity on those
        # URLs, so this update read as a whole new card strip — the same five products twice. The
        # separate type alone did not prevent that: both frames landed in one piece of state, and
        # the signature came from the state. Fixed on the other side (sessionArtifacts:
        # `shopArtifactSignature` keys on brand+title, `patchShopArtifactProducts` amends in
        # place). Keep the type distinct: it is what tells the phone to patch rather than append.
        try:
            import utils.config as _cfg

            if getattr(_cfg, "EURA_SHOP_DEFER_LINKS", False):
                from services.mart.recommend import resolve_cards_in_place

                await resolve_cards_in_place(products)
                await deliver({"type": "shop_products_update", "products": products, "label": query})
        except Exception:  # noqa: BLE001 — an unresolved link is a worse card, not a lost one
            logger.warning("%sshop_deliver: deferred link resolve failed | query=%r", prefix, query, exc_info=True)

    if pushed:
        # Only mark it when a handset actually took it. An unmarked slot re-pushes on the narration
        # turn, which is the correct fallback when nobody was listening — better a duplicate the
        # user never saw than a strip that never arrives.
        pending["cards_delivered"] = True

    # LAND THE PAYOFF OUT LOUD. Without a line here both spoken beats are about WAITING and
    # nothing lands on the result — the cards appear in silence and she stays mute until spoken
    # to, which for a voice-first stylist inverts the relationship and reduces her to a search
    # panel with a voice wrapper. Carried on the terminal frame so the phone can speak it through
    # the same seam as the progress beat; no new mechanism.
    _line = ""
    if pushed:
        _line = "Alright — few up on screen." if len(products) > 1 else "Alright — one up on screen."
    try:
        await deliver(
            {
                "type": "shop_done",
                "query": query,
                "count": len(products),
                "failed": failed,
                "delivered": pushed,
                "beat": _line,
            }
        )
    except Exception:  # noqa: BLE001
        logger.warning("%sshop_deliver: terminal frame failed | query=%r", prefix, query, exc_info=True)

    logger.info(
        "%sshop_deliver: query=%r products=%d pushed=%s failed=%s",
        prefix,
        query,
        len(products),
        pushed,
        failed,
    )
    return pushed
