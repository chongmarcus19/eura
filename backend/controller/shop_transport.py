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

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

#: Hume rejects an `assistant_input` longer than this and warns that long assistant messages
#: "can cause voice hallucinations" (error W0108, seen in prod 2026-09-01 at 350 chars). Her
#: narration is written for the CLM path, where length is fine; spoken through the phone's
#: sendAssistantInput seam it has to fit.
ASSISTANT_INPUT_LIMIT = 256


def clip_for_speech(text: str, limit: int = ASSISTANT_INPUT_LIMIT) -> str:
    """Trim spoken copy to Hume's assistant_input ceiling, on a sentence boundary.

    WHOLE SENTENCES, because a human is about to say this out loud. Cutting mid-clause is worse
    than saying less — her narration leads with the picks and closes with a question, so the
    leading sentences are the part worth keeping.

    Falls back to a word boundary only when even the first sentence is too long, which should not
    happen but must not produce a rejected frame if it does.
    """
    text = (text or "").strip()
    if len(text) <= limit:
        return text

    kept = ""
    for part in re.findall(r"[^.!?]*[.!?]+|[^.!?]+$", text):
        if len(kept) + len(part) > limit:
            break
        kept += part
    kept = kept.strip()
    if kept:
        return kept

    # Not even one sentence fits. Cut at the last word boundary under the limit.
    return text[:limit].rsplit(" ", 1)[0].strip()


#: Ceiling on waiting for the background search itself. EURA_SHOP_SEARCH_TIMEOUT already bounds the
#: search; this only guards against awaiting a task that never settles.
_DELIVERY_WAIT_SEC = 30.0

# An async "push this to the phone" — returns True when a live handset took it. Mirrors
# `camera_transport.DeliverFn`; the payload is the whole frame so one seam carries cards, the
# pending signal and the terminal signal rather than three.
ShopDeliverFn = Callable[[dict], Awaitable[bool]]


async def deliver_shop_result(
    deliver: ShopDeliverFn | None,
    pending: dict,
    *,
    log_tag: str = "",
    beat: str = "",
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
    query = pending.get("query", "")

    # WAIT FOR THE SEARCH, then for its links. Scheduled from the bridge path, which returns at
    # the peek window (~2s) while the search may still be running — so this task's first job is to
    # let it finish. Non-cancelling: a failure here must leave the results intact for the
    # next-turn narration fallback.
    task = pending.get("task")
    if task is not None and not task.done():
        try:
            await asyncio.wait({task}, timeout=_DELIVERY_WAIT_SEC)
        except Exception:  # noqa: BLE001 — delivery must never cost the results
            logger.warning("%sshop_deliver: await search failed | query=%r", prefix, query, exc_info=True)

    products = pending.get("products") or []
    failed = bool(pending.get("error"))

    if deliver is None:
        # No phone attached to this controller (text door, harness, sim). Not an error — the
        # narration path still works exactly as it did.
        logger.info("%sshop_deliver: no transport | query=%r", prefix, query)
        return False

    # THE LINKS BEFORE THE REVEAL, under a deadline. Resolution started in the done-callback and
    # has been running while she said the bridge line, so it is usually finished already. On a miss
    # the cards still go out — with Google links — and the update below repairs them. A held card
    # is the bug this module exists for; an interstitial link for a few seconds is not.
    resolved = False
    if products:
        try:
            import utils.config as _cfg

            from controller.mira_controller import MiraController

            resolved = await MiraController.await_shop_resolution(
                pending, getattr(_cfg, "EURA_SHOP_RESOLVE_DEADLINE_SEC", 3.0)
            )
        except Exception:  # noqa: BLE001 — an unresolved link is a worse card, not a lost one
            logger.warning("%sshop_deliver: resolve wait failed | query=%r", prefix, query, exc_info=True)

    pushed = False
    try:
        if products:
            pushed = await deliver({"type": "shop_products", "products": products, "label": query})
    except Exception:  # noqa: BLE001 — delivery must never cost the turn or the results
        logger.warning("%sshop_deliver: card push failed | query=%r", prefix, query, exc_info=True)
        pushed = False

    if pushed and not resolved:
        # Deadline missed. Let the resolve finish and patch the strip in place — a DISTINCT frame
        # type, which tells the phone to amend the artifact rather than append a second one.
        task_r = pending.get("resolve_task")
        if task_r is not None:
            try:
                await task_r
                await deliver({"type": "shop_products_update", "products": products, "label": query})
            except Exception:  # noqa: BLE001
                logger.warning("%sshop_deliver: deferred link patch failed", prefix, exc_info=True)

    if pushed:
        # Only mark it when a handset actually took it. An unmarked slot re-pushes on the narration
        # turn, which is the correct fallback when nobody was listening — better a duplicate the
        # user never saw than a strip that never arrives.
        pending["cards_delivered"] = True

    # LAND THE PAYOFF OUT LOUD, IN HER WORDS. Without a line here both spoken beats are about
    # WAITING and nothing lands on the result — the cards appear in silence and she stays mute
    # until spoken to, which for a voice-first stylist reduces her to a search panel with a voice
    # wrapper. Carried on the terminal frame so the phone speaks it through the same seam as the
    # progress beat; no new mechanism.
    #
    # `beat` is her actual narration, generated by the caller while the link resolve was in
    # flight — she names the pieces and says which she'd pick, exactly as she does when the search
    # is fast enough to narrate inline. The canned string below is the FALLBACK for when that
    # generation failed: it announces a UI event rather than having an opinion, which is not what
    # a stylist sounds like, so it must never be the normal case. If you see it in a log, the
    # narration threw.
    _line = ""
    if pushed:
        _line = beat or ("Alright — few up on screen." if len(products) > 1 else "Alright — one up on screen.")
        if not beat:
            logger.warning("%sshop_deliver: falling back to the canned beat | query=%r", prefix, query)
        # CLIPPED AT THE BOUNDARY, not at the producer, so every path that reaches
        # sendAssistantInput is safe — the narration, the canned fallback, and anything added later.
        _full = len(_line)
        _line = clip_for_speech(_line)
        if len(_line) < _full:
            logger.info("%sshop_deliver: beat clipped %d -> %d chars", prefix, _full, len(_line))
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
