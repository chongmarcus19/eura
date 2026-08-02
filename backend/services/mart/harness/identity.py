"""ONE definition of a product identity key, shared by every site that builds one.

R3 Pass C (C3). Seven places in the mart/sim harness built a `(title, source)`-shaped key, six of
them by hand with `.strip().lower()` and nothing else. That is one normalizer short of the one the
CARD RESOLVER uses: `mart._match_key` additionally HTML-unescapes and collapses internal whitespace.
So `_resolve_card` would FIND a card through one normalization and `_add_disliked` would PIN it
through a different one — a gesture that resolved could still fail to exclude, silently, because the
stored key and the next drop's candidate key never met.

The sites, and why each has to move together:

  mart._std_id             the L2 exclusion key (what a dislike pins)
  feed._identity           build_feed dedup + the no-repeat window in _rotate_picks
  feed_blend._identity     blend dedup, `exclude`, and every backfill tier's admit check
  mart_sim._item_id        the simulator — must speak the same key as the surface it measures
  mart._entry_key          feed_delta, and therefore CHANGE_RATE
  arc_report._identity     _feed_index, which resolves a delta key back to a full item record

`mart._saved_key` is deliberately NOT here: its second element is source-or-look_id, a different
contract, and folding it in would quietly change what the saved shelf matches.

`_entry_key` is the one that makes this delicate. change_rate 1.75 is a locked default; re-key five
sites and miss the sixth and the number moves for a reason that has nothing to do with behaviour,
and every measurement taken before the change silently stops being comparable to every one after.
Verified against the 11-drop Richard arc on disk: 0 of 298 card titles normalize differently under
the two rules, so change_rate is unchanged there — the divergence this closes is latent, not active,
which is exactly when it is cheapest to close.

Kept dependency-free (stdlib only, no harness imports) so every one of those modules can import it
without a cycle — `mart` already imports `feed_blend` lazily to avoid one.
"""

from __future__ import annotations

import html as _html
from typing import Any

# The six functions that must delegate to `normalize_key`. The registry test walks this and asserts
# each one agrees with the others on the same input, so a seventh site cannot be added by hand
# without either joining the list or failing the suite.
IDENTITY_SITES: tuple[tuple[str, str], ...] = (
    ("services.mart.harness.mart", "_std_id"),
    ("services.mart.harness.feed", "_identity"),
    ("services.mart.harness.feed_blend", "_identity"),
    ("services.mart.harness.mart_sim", "_item_id"),
    ("services.mart.harness.mart", "_entry_key"),
    ("services.sim.harness.arc_report", "_identity"),
)


def collapse(value: Any) -> str:
    """Decode HTML entities and collapse every run of whitespace (newlines, and the non-breaking
    spaces retailers sprinkle through titles). CASE-PRESERVING and UNBOUNDED.

    The shared half of the two normalizers below it. `mart._clean_term` stops here and then bounds
    the result, because a ledger term is a label a human reads back — lowercasing it would turn
    "Nike" into "nike" in the activity panel. `normalize_key` continues and lowercases, because an
    identity is never displayed, only compared.
    """
    return " ".join(_html.unescape(str(value or "")).split())


def normalize_key(value: Any) -> str:
    """Normalize ONE field on its way into an identity key: `collapse` plus a lowercase fold.

    NEVER TRUNCATES, and must not start: two long titles sharing an 80-character prefix would
    collapse to one key and re-open the P2 mis-target class the card resolver was rewritten to kill.

    The two functions that stay separate, and exactly how they differ (the C3 question):
      * `mart._match_key`   == this, verbatim. It delegates.
      * `mart._clean_term`  == `collapse` + truncation at TERM_MAX_LEN (80) + case preserved.
    So the difference is NOT "one truncates and one doesn't" between `_match_key` and `_std_id` —
    those two are now identical. It is between the IDENTITY normalizers (unbounded, lowercased) and
    the LEDGER normalizer (bounded, case-preserving), and they share `collapse`.
    """
    return collapse(value).lower()


def product_identity(item: dict[str, Any] | None) -> tuple[str, str]:
    """The `(title, source)` identity of one product/feed entry — the key the no-repeat window,
    the dedup passes and the terminal excludes all speak."""
    item = item or {}
    return (normalize_key(item.get("title")), normalize_key(item.get("source")))
