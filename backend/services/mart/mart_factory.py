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

import re
from typing import Any

# --- canonical prod config (the one place the two doors agree) -----------------
MART_LOOK_SET = "eura_mart_looks"  # the app's curated look set
MART_CONFIG = "brand_gate_filtered_sourced"  # CD #207 P0-A: graph-first sourced standalone engine
MART_LOOKS_COUNT = 2  # CD #189 locked blend: 2 look containers ...
MART_STANDALONE_COUNT = 7  # ... + ~7 standalone pieces = 8-10 cards
MART_BUDGET_TIER = "accessible"
# Candidate looks handed to the engine. Every candidate is fully RESOLVED (a SerpAPI sweep per
# role) before `assemble_blend` trims to `looks_count`, so this bounds the wasted resolve cost.
MART_LOOK_CANDIDATES = 3

_WORD = re.compile(r"[,\s/]+")
_PUNCT = re.compile(r"[^a-z0-9]+")


def _norm(s: Any) -> str:
    """Squash to bare alnum — mirrors feed_blend._norm so 'old-money' == 'old money' == 'Old_Money'."""
    return _PUNCT.sub("", str(s or "").lower())


def select_looks_for_taste(looks: list[Any], taste_identity: str, *, limit: int = MART_LOOK_CANDIDATES) -> list[Any]:
    """Pick the candidate looks that match the user's stated taste.

    WHY THIS EXISTS: `assemble_blend` ranks looks by `mart_signals.toward/away` — which are EMPTY
    for a cold user, because they only accumulate from likes/feedback. So without this, a first
    drop orders looks purely by `set_coherence` (grader quality, taste-agnostic) and an old-money
    user leads with a Streetwear look. That is the deferred "toward-signal vocab gap" (plan §3.8);
    this is the app-door mitigation, deliberately kept OUT of the engine so `assemble_blend` and
    the frozen A/B measurement are untouched.

    Lexical, not semantic: each whitespace/comma/slash-separated token of `taste_identity` is
    normalized and matched against the look's lane/id/name. Crude, but it correctly leads
    old-money → old_money_weekend, streetwear → streetwear_everyday, etc. Replace with the
    knowledge layer's taste vocabulary when that lands.

    No match (or no taste) -> fall back to ALL looks, so a user with an unrecognized taste string
    still gets a look rather than a silently look-less drop."""
    if not looks:
        return []
    tokens = [n for t in _WORD.split(str(taste_identity or "").lower()) if len(n := _norm(t)) >= 3]
    if not tokens:
        return looks[:limit]

    def _matches(lk: Any) -> bool:
        text = "".join(_norm(getattr(lk, k, "")) for k in ("taste_lane", "look_id", "name"))
        return any(t in text for t in tokens)

    matched = [lk for lk in looks if _matches(lk)]
    return (matched or looks)[:limit]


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
    URLs — the buy links the client opens.

    When `looks` is not supplied, the app look set is loaded and narrowed to the candidates that
    match the profile's `taste_identity` (see `select_looks_for_taste` — a cold user has no
    `mart_signals`, so the engine alone would order looks taste-blind). Callers that pass `looks`
    explicitly (the `mart_mcp` tools, tests) are unaffected."""
    from services.mart.harness.looks import get_look_set
    from services.mart.harness.mart import Mart

    # Ambient SEASON lever (convergence): stamp calendar_season onto the profile HERE — the one
    # construction point BOTH doors share (§6) — so the app REST feed and the mart_mcp feed lean
    # on the SAME hemisphere+month signal coaching already uses (agent_tools.get_current_season),
    # and can't diverge. Resolved at build time (not inside build_generation_prompt, which must stay
    # a pure cache key); the key then varies by month, refreshing the feed seasonally. Non-destructive
    # + only when absent, so a caller/persona that pre-sets calendar_season (e.g. an MCP scenario
    # testing a fixed season) keeps control. Northern default matches coaching's proactive_context.
    if not profile.get("calendar_season"):
        from services.agent.agent_tools import get_current_season

        season = (get_current_season() or {}).get("season")
        if season and season != "unknown":
            profile = {**profile, "calendar_season": season}

    if looks is None:
        looks = select_looks_for_taste(get_look_set(MART_LOOK_SET), profile.get("taste_identity", ""))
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


def build_mart_for_user(user_id: str, *, db: Any = None, state: dict[str, Any] | None = None):
    """The REST door: project the real user's DB profile (1b translator) and construct the Mart.

    `images=[]` → pure projection (no CV) over live DB state, the feed-time convention. `state`
    is the caller's `users.mart_state` read (None first open). The route persists
    `Mart.snapshot()["ledger"]` back after `ensure_feed()`.

    Does not read any hand-curated favorite-brands list: manual curation is the closet-first
    friction the product rejects, so the brand-picker UI + `user_favorite_brands` table were
    removed (convergence PR D). Eura learns brand affinity IMPLICITLY instead — a positive
    signal on a card resolves to the
    item's brand and increments the ledger's `toward` (mart.py `_resolve_card` / `apply_signal`),
    which `effective_profile()` projects into the engine's graph-prefer boost. That is the one
    brand channel; it lands with Slice 2's feedback endpoints."""
    from services.closet.profile import DbProfileReader, update_profile_from_images

    profile = update_profile_from_images(user_id, [], reader=DbProfileReader(db))
    return build_mart(profile, state=state)
