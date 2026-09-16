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
# CD #207 P0-A: graph-first sourced standalone engine, + the source-level budget cap (2026-09-16).
MART_CONFIG = "brand_gate_filtered_sourced_capped"
MART_LOOKS_COUNT = 2  # CD #189 locked blend: 2 look containers ...
# ... + 8 standalone pieces. A PRODUCT call, not a measured one: the grid renders two-up
# (`MartScreen`, numColumns={2}) and an even count leaves no orphaned card in the last row.
#
# It is NOT the fix for the underfill — decoupling the look from the grid's family caps is, and it
# took the measured grid from 3 of 7 to 7 of 7 on its own. This raises the ceiling that fill now
# reaches. Kept as its own commit so a regression is attributable to one change or the other.
MART_STANDALONE_COUNT = 8
MART_BUDGET_TIER = "accessible"
# Candidate looks handed to the engine. RETIRED as a prod value (2026-08): `build_blended_feed`
# passes `limit=looks_count`, so production resolves exactly the number it ships rather than
# resolving 3 to trim to 2. Kept as the DEFAULT for direct `select_looks_for_taste` /
# `explain_look_selection` callers — the dev tools and the tests — which have no `looks_count` of
# their own and whose expectations are written against a 3-wide candidate list.
#
# `MART_LOOK_FALLBACK_CANDIDATES` used to sit beside this: a wider ceiling for the no-basis branch,
# because an all-zero pool ordered by file index exactly like the fallback defect N3 was written to
# fix, so the net was widened and the ranker sorted it out downstream. Selection now ranks the pool
# unconditionally (tier, then authored order, when nothing scores), so there is no second ordering
# to hedge against and the second ceiling is gone with the branch that needed it.
MART_LOOK_CANDIDATES = 3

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
    looks: list[Any],
    taste_identity: str,
    limit: int,
    tags: list[str] | None,
    tag_scores: dict[str, float] | None = None,
) -> tuple[list[Any], dict[str, Any]]:
    """The ONE implementation of candidate selection, returning both the looks and the trace.

    R3 Pass F (item 1): `select_looks_for_taste` and `explain_look_selection` are both thin
    wrappers over this, so the trace can never describe a different computation than the one that
    actually ran. Reporting the selection from a second, parallel implementation is the same shape
    as the paired-implementation defect this pass keeps finding — a report that agrees with itself
    and disagrees with production.

    R5 PASS D (30a) — THE SELECTOR AND THE RANKER NOW READ ONE QUANTITY.

    The tiers below decide MEMBERSHIP from the profile alone: `taste_identity` and
    `resolved_taste_tags`, both frozen at onboarding — `Mart.effective_profile()` rewrites
    preferences/rejections and ADDS `mart_signals`/`mart_scores`, and touches neither of these. The
    RANKER (`feed_blend._look_taste_score`) reads the live ledger. So the two gates read different
    data, and the negative half of the ledger could only ever reach the second one.

    MEASURED, Marcus's R4 arc (evals/run_state/run_94d61778bce53a37.json): his w4 pivot writes
    classic +10 / minimalist +5 / outdoor -5 / workwear -5, and `candidates` renders
    ['rugged_casual_fall'] identically on w1 through w10, straight across the pivot. The one
    candidate then scores -0.50, `_serve_nothing` fires correctly, and SEVEN CONSECUTIVE DROPS
    served no look at all — while `old_money_weekend` (+0.50, precisely the tailored/refined/classic
    lane he had just asked for) sat in the pool and was never resolved.

    So this ranks the pool by the SAME score `assemble_blend` orders on, and the tiers become the
    TIEBREAK rather than the selector. `tag_scores` is `Mart.mart_scores()["tag"]`; the cold channel
    is derived HERE from `tags` + `_parse_taste(taste_identity)` rather than passed in, because that
    is exactly what `feed_blend` hands the ranker and a second construction of it is a second thing
    to keep in sync.

    SELECTION IS A RANKING, NOT A FILTER (2026-08, the look/grid decoupling).

    Membership used to be `matched + positively-scored`, which made this a filter with a ranked
    tail: a rugged-casual profile scored 3 of the 4 authored looks at exactly 0.0, they were cut,
    and `looks_count=2` shipped ONE look. The slot went unfilled because nothing was ELIGIBLE for
    it, not because nothing was good enough. The look strip only has to fit the user's aesthetic or
    sit adjacent to it, so the whole pool is ranked and the top `limit` ship; the tiers survive as
    the TIEBREAK. The quality bar moved downstream to `feed_blend._serve_nothing`, which withholds
    the strip entirely when every candidate scores <= 0.0 — no strip beats a wrong strip.

    PROPERTIES THIS MUST KEEP:
      * NEVER CUTS TO ZERO CANDIDATES from a non-empty pool. `_look_selection_line` renders
        "SERVED NO LOOK (every candidate eliminated...)" only when `candidates` is non-empty and no
        look shipped (mart_mcp/server.py). An empty candidate list would make a SERVE_NOTHING drop
        render identically to a standalone-only config — defect N6, found and fixed once already.
        Negatives are never filtered here; the `limit` cap is what drops them, and ranking the whole
        pool means it always leaves `min(limit, len(looks))`.
      * SCORE PASS ALWAYS RUNS. It used to be gated on `scores or cold`, so a no-lane profile
        skipped ranking entirely and took a file-order fallback. An all-zero pool now orders by tier
        then authored position, which is what that fallback wanted in the first place.
      * COST IS BOUNDED BY `limit` AND NOTHING ELSE. The separate no-basis ceiling is retired:
        production asks for exactly the number it ships, so a candidate resolved is a candidate
        served.

    The scorer itself is NOT modified — it is R3's P1 and Pass D's rules put it off limits. It is
    called. `complete=True` is passed because coverage is a RESOLUTION outcome and cannot be a
    SELECTION input; the ranker keeps its own `complete is False` clamp, so the two numbers differ
    by design and the report says so."""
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
            "selection_scores": {},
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
    # `matched` no longer decides MEMBERSHIP — the score pass below ranks the whole pool and this
    # list survives only as the TIEBREAK (via `_tier_rank`) and as the `fell_back` signal. There is
    # no `ordered = matched or looks` fallback any more: that line, and the separate wider ceiling
    # N3 gave it, both existed because an all-zero pool would otherwise order by array index. The
    # pool is now always ranked, so array order is unreachable and the hedge is gone with it.

    # R5 Pass D (30a). THE SCORE PASS — now unconditional and pool-wide.
    #
    # MEMBERSHIP WAS `matched` UNION `scores positively`, and that is what this pass reversed. The
    # argument for the narrower rule was that on a pool whose looks carry no `taste_tags` nothing
    # can score, every look ties at 0.0, and the tier filter's work is silently discarded. True —
    # but the tier work is preserved as the tiebreak instead of as a gate, so a matched look still
    # beats an unmatched one at equal score and the discard never happens.
    #
    # What the narrow rule cost: a look that scores 0.0 and matched no tier could not be a
    # candidate at all, so a rugged-casual profile (3 of 4 authored looks at exactly 0.0) shipped
    # ONE look against `looks_count=2`. The slot went unfilled for want of an ELIGIBLE look, not a
    # good one — and the look strip only has to fit the user's aesthetic or sit adjacent to it.
    #
    # ORDERING is by score, with the tier position as the tiebreak — so two looks the ledger cannot
    # separate keep the relevance order the tiers computed, and equal-tier looks keep their authored
    # file order.
    scores = {str(k).strip().lower(): float(v) for k, v in (tag_scores or {}).items()}
    # The cold channel, in the RANKER's normalisation (strip+lower), NOT `_norm`. `_look_taste_score`
    # compares against `[t.strip().lower() for t in look.taste_tags]`, so a `_norm`ed set would turn
    # 'casual-default' into 'casualdefault' and silently match nothing — a zero that reads exactly
    # like "this user has no lane".
    cold = {t.strip().lower() for t in (tags or []) if isinstance(t, str) and t.strip()} | {
        t.strip().lower() for t in _parse_taste(str(taste_identity or "")) if t.strip()
    }
    selection_scores: dict[str, float] = {}
    _score_by_obj: dict[int, float] = {}
    from services.mart.harness.feed_blend import _look_taste_score  # function-local: see module head

    # STRONGEST tier wins, not the last one written. A look can appear in several groups —
    # old_money_weekend resolves at tier 1.5 for "old-money prep..." AND matches the token
    # "old" at tier 2 — and a plain dict comprehension over the groups in order lets the
    # WEAKEST tier overwrite the strongest, because lexical is written last. That silently
    # demoted a tier-1.5 look below a tier-1.5 look it was tied with on score, which is the
    # `_stronger` ordering this function already exists to protect, undone in the tiebreak.
    _tier_rank: dict[int, int] = {}
    for i, group in enumerate((tag_matched, parsed_matched, lexical)):
        for lk in group:
            _tier_rank.setdefault(id(lk), i)
    _file_order = {id(lk): i for i, lk in enumerate(looks)}

    def _score(lk: Any) -> float:
        entry = {"taste_tags": list(getattr(lk, "taste_tags", None) or []), "complete": True}
        return round(_look_taste_score(entry, scores, cold), 4)

    # SCORED PER LOOK, CARRIED POSITIONALLY — the same decision, for the same reason, that
    # `feed_blend.assemble_blend` records one layer down: a `{look_id: score}` dict used as the
    # SORT's lookup collapses two looks that share an id (or two carrying none) onto one key,
    # and then BOTH sort on whichever was computed last. That was measured there before it was
    # fixed — an eliminated look at -10 read as 0.0 and led the feed — and look_id uniqueness is
    # still enforced nowhere. `selection_scores` below stays keyed by id for the REPORT, which
    # is lossy by the same accepted trade-off `look_buckets` makes; nothing decides on it.
    _score_by_obj = {id(lk): _score(lk) for lk in looks}
    # ELIGIBLE IS THE WHOLE POOL. It used to be `matched + promoted` — a look the tiers never
    # admitted got in only on a POSITIVE claim from the ledger or the cold channel — which made
    # this a FILTER with a ranked tail rather than a ranking. Measured cost: a rugged-casual
    # profile scored 3 of the 4 authored looks at exactly 0.0, the membership rule cut them, and
    # `looks_count=2` shipped ONE look. The slot was not filled because nothing was eligible for
    # it, not because nothing was good enough.
    #
    # The product ruling is that the look strip only has to fit the user's aesthetic or sit
    # ADJACENT to it — something they would like or might like — so a 0.0 look is a legitimate
    # second card. Rank the pool and take the top `limit`; the tiers survive intact as the
    # TIEBREAK, so a matched look still beats an unmatched one at equal score and authored order
    # still breaks the rest.
    #
    # THE QUALITY BAR MOVES DOWNSTREAM, it is not removed. `feed_blend._serve_nothing` zeroes
    # the look half when EVERY ranked candidate scores <= 0.0, which is exactly the user who
    # matches none of the authored looks — they get no strip rather than a wrong one. That floor
    # is what makes widening membership safe, and it is why the two ship together.
    eligible = looks
    ordered = sorted(
        eligible,
        key=lambda lk: (-_score_by_obj[id(lk)], _tier_rank.get(id(lk), 3), _file_order[id(lk)]),
    )
    selection_scores = {_look_id(lk): _score_by_obj[id(lk)] for lk in looks}

    # ONE CEILING, ALWAYS `limit`. The no-basis branch reached for `MART_LOOK_FALLBACK_CANDIDATES`
    # because an all-zero ordering was indistinguishable from the file-order fallback N3 was written
    # to fix, so it widened the net and let the ranker sort it out later. With the pool ranked
    # unconditionally there is no second ordering to hedge against — an all-zero pool orders by
    # tier then authored position, which is exactly what the fallback wanted — and the extra
    # candidates are now pure resolve cost, since production asks for precisely the number it ships.
    candidates = ordered[:limit]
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
        # R5 Pass D (30b). The score the SELECTOR ordered on, for every look in the pool — including
        # the ones that never became candidates, which is the whole point. `look_buckets` on the
        # report has only ever carried scores for looks that were RESOLVED, so a look the selector
        # dropped has been invisible: for the ten drops of Marcus's R4 arc the report showed one
        # bucket, and nothing anywhere said that two looks scoring +0.50 were sitting in the pool.
        # Empty dict when no lane and no ledger — i.e. when the score pass did not run at all.
        "selection_scores": selection_scores,
    }


def explain_look_selection(
    looks: list[Any],
    taste_identity: str,
    *,
    limit: int = MART_LOOK_CANDIDATES,
    tags: list[str] | None = None,
    tag_scores: dict[str, float] | None = None,
) -> dict[str, Any]:
    """The selection trace, JSON-safe (look IDs, never Look objects) — R3 Pass F item 1.

    Pure and side-effect free. Before this, NOTHING recorded how many looks the selector saw,
    which tier resolved, or which looks the candidate cap truncated: a reviewer read
    "Rugged-Casual Fall · set-coherence 0.83" off the report and could not tell a lane read from a
    fallback. Every look number in the Pass F Step 0 report had to be traced off control flow."""
    return _select(looks, taste_identity, limit, tags, tag_scores)[1]


def select_looks_for_taste(
    looks: list[Any],
    taste_identity: str,
    *,
    limit: int = MART_LOOK_CANDIDATES,
    tags: list[str] | None = None,
    trace: dict[str, Any] | None = None,
    tag_scores: dict[str, float] | None = None,
) -> list[Any]:
    """Pick the candidate looks that match the user's stated taste.

    R5 Pass D (30a): `tag_scores` — the live decayed tag ledger (`Mart.mart_scores()["tag"]`) — now
    reaches this stage, so the filter and the ranker order on ONE quantity. Absent (a plain profile,
    a direct caller, a test) -> the score pass does not run and the tier order governs exactly as
    before. See `_select` for why that mattered and what it was measured against.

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
    candidates, payload = _select(looks, taste_identity, limit, tags, tag_scores)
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
