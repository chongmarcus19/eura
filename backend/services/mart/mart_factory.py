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
# R3 Pass F (item 3, defect N3). The ceiling for the FALLBACK branch — the one that reaches for
# every look because the user's taste resolved to nothing.
#
# It is separate, and it is a LITERAL rather than "however many looks exist", for one measured
# reason: the fallback used to share `MART_LOOK_CANDIDATES`, so it truncated by FILE ORDER and
# therefore excluded the SAME look on every drop forever. kai ("techwear") lost
# `minimalist_smart_casual` — element 3 of 4 — before ranking ever ran. That is the P-D9 defect
# surviving on the branch P-D9 did not fix.
#
# "No basis to choose" is not a licence to choose by array index, so the fallback stops truncating
# at the pool we have today. It stays a literal so that authoring a fifth look is a deliberate
# cost decision (a candidate is ~5 SerpAPI calls plus a grader call) rather than an automatic one —
# kai is a permanent fallback persona until a techwear look exists.
MART_LOOK_FALLBACK_CANDIDATES = 4

_WORD = re.compile(r"[,\s/]+")
_PUNCT = re.compile(r"[^a-z0-9]+")


def _norm(s: Any) -> str:
    """Squash to bare alnum — mirrors feed_blend._norm so 'old-money' == 'old money' == 'Old_Money'."""
    return _PUNCT.sub("", str(s or "").lower())


def _look_id(lk: Any) -> str:
    return str(getattr(lk, "look_id", "") or "")


def _token_hits(lk: Any, tokens: list[str]) -> int:
    """How many of the user's taste tokens this look matches — the tier-2 relevance score."""
    text = "".join(_norm(getattr(lk, k, "")) for k in ("taste_lane", "look_id", "name"))
    return sum(1 for t in tokens if t in text)


def _select(
    looks: list[Any], taste_identity: str, limit: int, tags: list[str] | None
) -> tuple[list[Any], dict[str, Any]]:
    """The ONE implementation of candidate selection, returning both the looks and the trace.

    R3 Pass F (item 1): `select_looks_for_taste` and `explain_look_selection` are both thin
    wrappers over this, so the trace can never describe a different computation than the one that
    actually ran. Reporting the selection from a second, parallel implementation is the same shape
    as the paired-implementation defect this pass keeps finding — a report that agrees with itself
    and disagrees with production."""
    if not looks:
        return [], {
            "pool_size": 0,
            "tier1_tags": [],
            "tier1_matched": [],
            "tokens": [],
            "lexical_matched": [],
            "fell_back": False,
            "truncated": [],
            "candidates": [],
        }

    # Tier 1 — the user's resolved graph tags against the look's OWN graph tags. R3 Pass F (item 6)
    # made this a set intersection; it used to substring-match the tags against the free-text
    # `taste_lane`, which meant only two of the ten graph tags could ever hit a look (`streetwear`
    # and `minimalist` happen to appear verbatim in a lane string; `workwear`, `outdoor`, `classic`,
    # `prep` and the rest hit nothing). Measured effect of the switch: jules
    # ([minimalist, workwear, casual-default]) now also matches rugged_casual_fall on `workwear`
    # and carries two candidates instead of one — a selector with somewhere to move.
    #
    # A look with no `taste_tags` (an ad-hoc fixture, never an authored one — the file loader
    # requires them) simply matches nothing here and falls through to tier 2, as before.
    wanted = {_norm(t) for t in (tags or []) if isinstance(t, str) and _norm(t)}
    tag_matched = [lk for lk in looks if wanted & {_norm(t) for t in (getattr(lk, "taste_tags", None) or [])}]

    # Tier 1.5 (R4 Pass B, B4) — the user's taste STRING resolved to graph tags, intersected with the
    # look's own tags. Same computation as tier 1, different source: tier 1 needs a stored extraction
    # (`resolved_taste_tags`), and this needs only the string every profile already carries.
    #
    # IT REPLACES A REJECTED FIX, and the rejected one is worth recording. The measured defect is that
    # tier 2 below matches free-text TOKENS by substring, so a token appearing in several looks counts
    # exactly as much as one appearing in a single look. Richard's entire nine-token taste string
    # ("refined casual, quality-first, investment dressing, elevated basics, premium fabrics") hits the
    # look corpus on ONE token — `casual` — which is a substring of both "rugged-casual fall" and
    # "minimalist smart-casual". Two looks at one hit each, stable sort, so the tie broke on FILE ORDER
    # and a refined-casual profile led with Rugged-Casual Fall at wk0 and every drop until a card tap
    # moved it.
    #
    # The obvious repair — discount a token that matches most of the pool — was implemented against the
    # roster and withdrawn: on a four-look corpus ">half" zeroes nothing at all, and ">=half" zeroes
    # `casual` for Richard AND for `sam`, whose ONLY live token it is, dropping a correct two-candidate
    # list to a four-look fallback ranked on grader quality alone. A threshold whose correctness
    # depends on the corpus having four elements is not a rule, and fixing Richard by breaking Sam is
    # not a fix.
    #
    # Resolving through `_parse_taste` instead removes the substring matcher from the path entirely:
    # one vocabulary, the same one the brand gate, the score ledger and the rerank all read, and no
    # threshold to tune. Measured over all eleven roster profiles — richard resolves to
    # [old_money_weekend, minimalist_smart_casual] (Rugged-Casual Fall leaves his candidate list
    # BEFORE any ranking runs), and the other ten are byte-identical, including sam.
    #
    # Tier 2 stays underneath, unchanged, for a profile whose string resolves to nothing (jules, kai,
    # and any real user phrasing their taste outside the tag vocabulary) — the same reason the lane
    # gate keeps its own tier 2.
    from services.mart.harness.brand_gate import _parse_taste

    parsed = {_norm(t) for t in _parse_taste(str(taste_identity or "")) if _norm(t)}
    parsed_matched = [
        lk
        for lk in looks
        if lk not in tag_matched and parsed & {_norm(t) for t in (getattr(lk, "taste_tags", None) or [])}
    ]

    tokens = [n for t in _WORD.split(str(taste_identity or "").lower()) if len(n := _norm(t)) >= 3]

    def _matches(lk: Any) -> bool:
        text = "".join(_norm(getattr(lk, k, "")) for k in ("taste_lane", "look_id", "name"))
        return any(t in text for t in tokens)

    lexical = [lk for lk in looks if _matches(lk)] if tokens else []
    # R3 Pass F (item 3): rank the matched list before truncating it. Tier-1 tag hits still lead
    # (a resolved tag is a stronger claim than an incidental word), and within tier 2 a look that
    # matched THREE of the user's tokens outranks one that matched a single shared adjective —
    # Richard's whole lane read is the token "casual", which hits a rugged-workwear look and a
    # minimalist look equally. Stable, so equal-scoring looks keep their authored order.
    lexical = sorted(lexical, key=lambda lk: -_token_hits(lk, tokens))
    # Tier order: stored extraction, then string-resolved tags, then the lexical fallback. A resolved
    # tag is a stronger claim than an incidental shared adjective, whichever side it was resolved on.
    _stronger = tag_matched + parsed_matched
    matched = _stronger + [lk for lk in lexical if lk not in _stronger]
    # THE FALLBACK GETS ITS OWN CEILING (N3). `matched` is ordered by relevance above, so cutting
    # it at `limit` cuts the least relevant. The fallback has no relevance order at all, so cutting
    # it at `limit` cuts by array index — which is how the same look was excluded every drop.
    ordered = matched or looks
    candidates = ordered[: (limit if matched else MART_LOOK_FALLBACK_CANDIDATES)]
    return candidates, {
        "pool_size": len(looks),
        "tier1_tags": sorted(wanted),
        "tier1_matched": [_look_id(lk) for lk in tag_matched],
        # R4 Pass B (B4). Separate keys from tier 1, not merged into it: "the stored extraction
        # resolved" and "the taste string resolved" are different states with different fixes, and
        # collapsing them would hide whether B1's projection is actually reaching this door.
        "tier15_tags": sorted(parsed),
        "tier15_matched": [_look_id(lk) for lk in parsed_matched],
        "tokens": tokens,
        "lexical_matched": [_look_id(lk) for lk in lexical],
        # The fallback branch is the one that reaches for ALL looks because nothing matched — the
        # state a reader cannot otherwise distinguish from a successful lane read (Pass F, F4.1).
        "fell_back": not matched,
        "truncated": [_look_id(lk) for lk in ordered[len(candidates) :]],
        "candidates": [_look_id(lk) for lk in candidates],
    }


def explain_look_selection(
    looks: list[Any],
    taste_identity: str,
    *,
    limit: int = MART_LOOK_CANDIDATES,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """The selection trace, JSON-safe (look IDs, never Look objects) — R3 Pass F item 1.

    Pure and side-effect free. Before this, NOTHING recorded how many looks the selector saw,
    which tier resolved, or which looks the candidate cap truncated: a reviewer read
    "Rugged-Casual Fall · set-coherence 0.83" off the report and could not tell a lane read from a
    fallback. Every look number in the Pass F Step 0 report had to be traced off control flow."""
    return _select(looks, taste_identity, limit, tags)[1]


def select_looks_for_taste(
    looks: list[Any],
    taste_identity: str,
    *,
    limit: int = MART_LOOK_CANDIDATES,
    tags: list[str] | None = None,
    trace: dict[str, Any] | None = None,
) -> list[Any]:
    """Pick the candidate looks that match the user's stated taste.

    `trace` (R3 Pass F item 1): an OUT-parameter — when a dict is passed it is `update`d with the
    `explain_look_selection` payload for this call. It must be allocated PER BUILD, never per
    `Mart`: a `Mart` is long-lived across an arc (`ensure_feed` returns a stored feed as-is and
    `_commit_turn` regenerates), so a trace owned by the Mart would render week 0's `pool_size`
    and `fell_back` on week 7's report — a true number about the wrong drop, which is the exact
    failure class this instrumentation exists to kill.

    WHY THIS EXISTS: this is the CANDIDATE FILTER — it decides which looks get resolved at all, and
    therefore which ones `assemble_blend` can possibly order. It bounds resolve cost (a candidate is
    a SerpAPI sweep per role plus a grader call) and it is the only stage that can act on a taste
    string, as opposed to on resolved tags.

    It used to be the ONLY taste-bearing stage for a cold user: `assemble_blend` ranked on the
    `mart_signals.toward/away` lists, which are empty until likes accumulate, so a first drop
    ordered purely by `set_coherence` — grader quality, identical for every user — and an old-money
    user could lead with a Streetwear look. R3 Pass F closed that at the ordering layer too
    (`cold_tags`, scored against each look's own `taste_tags`), so this is no longer the last line
    of defence. It is still the first.

    Lexical, not semantic: each whitespace/comma/slash-separated token of `taste_identity` is
    normalized and matched against the look's lane/id/name. Crude, but it correctly leads
    old-money → old_money_weekend, streetwear → streetwear_everyday, etc. Replace with the
    knowledge layer's taste vocabulary when that lands.

    No match (or no taste) -> fall back to ALL looks, so a user with an unrecognized taste string
    still gets a look rather than a silently look-less drop.

    R3 Pass D (P-D9): `tags` — the user's resolved brand-graph taste tags — are consulted FIRST,
    matched against the look's `taste_lane`. The lexical string match stays underneath as the
    fallback, for the same reason the lane gate keeps its tier 2: the roster resolves through it
    today and dropping it would move every prior measurement.

    WHY: the string match is the SAME mechanism P-D1 fixed one layer down — lexically matching a
    user's natural-language taste against a fixed vocabulary, and falling back to everything for
    anyone who does not phrase their taste in it. Measured: jules ("intentional simplicity —
    taste without announcement") matched no look name, fell back to ALL, and the `limit` cap then
    truncated `minimalist_smart_casual` — the correct look, which sorts fourth — out of the
    candidate list BEFORE ranking ever ran. The remaining three then ordered by set_coherence,
    which is taste-agnostic, and a streetwear look won on grader quality alone. That is precisely
    the failure this function's own docstring says it exists to prevent, reappearing through the
    fallback.

    THE CAP IS NOT REMOVED, THE ORDER IS FIXED. Tag matches lead the candidate list, so a look
    that sorted fourth now survives the cut; the cap still bounds the resolve cost at `limit`,
    which is what it is for. Removing the truncation instead would grow the resolved-candidate
    count and change the cost profile for every persona, including the ones that are already
    correct.

    Byte-identical when `tags` is absent or matches nothing: the tag pass contributes an empty
    list and the lexical result is returned exactly as before."""
    candidates, payload = _select(looks, taste_identity, limit, tags)
    if trace is not None:
        trace.update(payload)
    return candidates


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

    When `looks` is not supplied, the app look set is loaded WHOLE and handed to the engine;
    `build_blended_feed` is the single point that narrows it to the taste candidates (R3 Pass F
    item 1 — this door used to narrow too, redundantly, which made the candidate pool
    unobservable). Callers that pass `looks` explicitly (the `mart_mcp` tools, tests) are
    unaffected."""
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
        # R3 Pass F (item 1): this door NO LONGER narrows. It used to call `select_looks_for_taste`
        # here, and `build_blended_feed` then called it AGAIN on the already-narrowed list — an
        # idempotent no-op, so it was invisible, but it made the pool unobservable: a trace taken
        # at the second call reports `pool_size=3` for a 4-look set, which is a true number about
        # the wrong pool. One narrowing point, in `build_blended_feed`, is what lets the selection
        # trace mean what it says.
        #
        # Safe because nothing reads the narrowed list except `build_blended_feed`: `Mart.looks` has
        # exactly one reader (mart.py, the `build_blended_feed` call), and the two calls were
        # already pinned as idempotent. What changes is that `Mart.looks` now holds the full set.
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
