"""C1 — a total budget is a BASKET, and she was spending it twice.

`find_me_pieces`: $400 total, two gaps. Each category was searched at a $400 ceiling
independently, and she recommended the Percival at $185 plus the Beckett Simonon at $269 —
**$454, over a budget he stated.**

THE REASONING WAS NEVER WRONG. She did correct arithmetic on a different pair in the same run
($309, $91 left). The retrieval simply never knew about the constraint: `shop_budget_max` is a
per-search ceiling, the second search reads the same session value the first one did, and
nothing subtracts.

SO THE FIX IS ALLOCATION BEFORE RETRIEVAL, and the allocation is not a guess. A basket's second
ceiling is what is LEFT — total minus what she has already put in it — which needs no assumption
about how a blazer and a pair of shoes ought to split $400. Splitting evenly would be a guess,
and a wrong one: the two gaps in the wave's own case are worth $185 and $269.

WHAT COUNTS AS SPENT is the pick she NARRATED, not every product the search returned. She
recommends one thing per gap; the rest of the card set is inventory she showed and did not
endorse, and counting it would drive the remaining budget to zero after one search.

Pure, stdlib only, never raises — the same contract as `invention.py`, and for the same reason:
the handler calls it on the live shop path and a probe scores it offline.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = ["allocate_remaining", "parse_price", "spent_on"]

#: "$185", "185", "£185.00", "185 USD". The stash stores whatever the retailer gave us.
_PRICE_RE = re.compile(r"(\d[\d,]*(?:\.\d{1,2})?)")


def parse_price(value: Any) -> float | None:
    """A number, or None. Never raises, and None is not zero — a pick whose price we could not
    read must not read as free, because free is the answer that lets the basket overspend."""
    try:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return float(value)
        m = _PRICE_RE.search(str(value).replace(",", ""))
        return float(m.group(1)) if m else None
    except Exception:  # noqa: BLE001
        return None


def spent_on(stash: Any) -> float | None:
    """What the last search actually committed: the price of the pick she narrated first.

    None when the stash is empty or its top pick has no readable price. None PROPAGATES —
    `allocate_remaining` returns the untouched total rather than guessing — because a budget
    silently tightened on an unreadable price would deflect a search for the wrong reason, and
    a search that returns nothing is worse than one that returns something slightly dear.
    """
    try:
        if not isinstance(stash, (list, tuple)) or not stash:
            return None
        top = stash[0]
        return parse_price(top.get("price") if isinstance(top, dict) else None)
    except Exception:  # noqa: BLE001
        return None


def allocate_remaining(total: Any, stash: Any, *, floor: float = 25.0) -> float | None:
    """The ceiling for the NEXT search in the same basket.

    Returns None when there is nothing to allocate against — no total, or no readable spend —
    and the caller then keeps today's behaviour exactly.

    `floor` stops the second search being handed an unusable ceiling. If $380 of a $400 basket
    is gone, a $20 search returns nothing and she deflects; the honest answer there is to search
    at the floor and let her say it is tight, which is a conversation, where an empty result is
    a dead end.
    """
    try:
        cap = parse_price(total)
        if cap is None:
            return None
        used = spent_on(stash)
        if used is None:
            return None
        return max(float(floor), cap - used)
    except Exception:  # noqa: BLE001
        return None
