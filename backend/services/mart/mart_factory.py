"""The shared Mart factory — the ONE construction point for the converged feed (§6).

Both doors into the engine build their `Mart` here so they can't diverge: the app's REST
`GET /mart/feed` (real UUID users, state in `users.mart_state`) and the `mart_mcp` dev tools
(personas / inline profiles, ephemeral state). The construction config — look set, engine
config, blend ratio, budget tier, no-repeat window — is NOT stored in the ledger (§6: "two
doors constructing with different defaults over the same blob diverge"), so it lives here as
the single canonical prod config.

Slice 1a uses this for the app route. `mart_mcp` adopts the same constants so refining the
tools == refining the app.
"""

from __future__ import annotations

from typing import Any

# --- canonical prod config (the one place the two doors agree) -----------------
MART_LOOK_SET = "eura_mart_looks"  # the app's curated look set (empty on main until the looks PR lands)
MART_CONFIG = "brand_gate_filtered_sourced"  # CD #207 P0-A: graph-first sourced standalone engine
MART_LOOKS_COUNT = 2  # CD #189 locked blend: 2 look containers ...
MART_STANDALONE_COUNT = 7  # ... + ~7 standalone pieces = 8-10 cards
MART_BUDGET_TIER = "accessible"


def build_mart(
    profile: dict[str, Any],
    *,
    state: dict[str, Any] | None = None,
    looks: list[Any] | None = None,
    config: str = MART_CONFIG,
    looks_count: int = MART_LOOKS_COUNT,
    standalone_count: int = MART_STANDALONE_COUNT,
    budget_tier: str = MART_BUDGET_TIER,
    resolve_links: bool = True,
    **mart_kwargs: Any,
):
    """Construct a `Mart` with the canonical prod config over `profile` (+ optional hydrated
    `state`). `looks` defaults to the app look set; pass `looks=[]` (or inject seams via
    `mart_kwargs`: search_fn / need_completer / with_taste / use_vision …) for offline runs.
    The config/ratio/tier args default to the canonical constants — override only in tests.

    `resolve_links=True` (vs the Mart default False) so the app's feed carries real retailer
    URLs — the buy links the client opens."""
    from services.mart.harness.looks import get_look_set
    from services.mart.harness.mart import Mart

    if looks is None:
        looks = get_look_set(MART_LOOK_SET)
    return Mart(
        profile,
        looks=looks,
        looks_count=looks_count,
        standalone_count=standalone_count,
        budget_tier=budget_tier,
        config=config,
        resolve_links=resolve_links,
        state=state,
        **mart_kwargs,
    )


# A user's favorite brands are a SOFT lean, not a filter. Cap them so a 20-brand list can't
# crowd the taste identity out of the need-gen prompt.
MAX_FAVORITE_BRAND_LEAN = 10


def build_mart_for_user(
    user_id: str,
    *,
    db: Any = None,
    state: dict[str, Any] | None = None,
    favorite_brands: list[str] | None = None,
):
    """The REST door: project the real user's DB profile (1b translator) and construct the Mart.

    `images=[]` → pure projection (no CV) over live DB state, the feed-time convention. `state`
    is the caller's `users.mart_state` read (None first open). The route persists
    `Mart.snapshot()["ledger"]` back after `ensure_feed()`.

    `favorite_brands` join `preferences` as a SOFT lean — the same free-text channel
    need_generator already reads. They shape the NEXT drop, never the current one: the drop is
    stable by design (CD #207 P0-B), so a favorite toggle must not mutate the feed the user is
    looking at."""
    from services.closet.profile import DbProfileReader, update_profile_from_images

    profile = update_profile_from_images(user_id, [], reader=DbProfileReader(db))
    favs = [str(b).strip() for b in (favorite_brands or []) if str(b).strip()][:MAX_FAVORITE_BRAND_LEAN]
    if favs:
        profile["preferences"] = [*(profile.get("preferences") or []), *favs]
    return build_mart(profile, state=state)
