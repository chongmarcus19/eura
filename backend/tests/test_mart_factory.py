"""Slice 1a: the shared Mart factory + the stable-drop / persistence contract.

Offline + deterministic (fake search_fn + fake need completer, raw_serpapi, with_taste off) —
no LLM, no SerpAPI, no DB. Proves:
  - build_mart stamps the canonical prod config (the two doors can't diverge, §6);
  - a first build produces a drop that serializes to the app response (product_id present);
  - hydrating a Mart from the persisted ledger serves the STORED drop WITHOUT rebuilding
    (CD #294 — the reason drop persistence is in Slice 1).

Run:  cd backend && pytest tests/test_mart_factory.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.app_feed import build_app_feed_response
from services.mart.mart_factory import (
    MART_BUDGET_TIER,
    MART_CONFIG,
    MART_LOOK_CANDIDATES,
    MART_LOOKS_COUNT,
    MART_STANDALONE_COUNT,
    build_mart,
    explain_look_selection,
    select_looks_for_taste,
)

_PROFILE = {
    "gender": "men",
    "taste_identity": "rugged-casual menswear",
    "preferences": ["earthy tones"],
    "rejections": ["flashy"],
    "owns": ["denim jacket"],
    "color_palette": {"undertone": "warm", "best_colors": ["olive", "rust"]},
}

_NEEDS = json.dumps(
    [
        {"category": "sneakers", "query": "white sneakers", "intent": "open", "origin": "gap", "rationale": "x"},
        {"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "affinity", "rationale": "x"},
        {"category": "knitwear", "query": "wool sweater", "intent": "open", "origin": "enhancement", "rationale": "x"},
    ]
)


def _const(content: str):
    async def fn(prompt: str) -> str:
        return content

    return fn


def _raw(title, source="brand.com", price="$80.00"):
    return {
        "product_id": f"pid-{source}-{title}",
        "title": title,
        "brand": title.split()[0],
        "price": price,
        "price_currency": "USD",
        "image_url": "",
        "product_url": f"https://{source}/{title}",
        "source": source,
        "extensions": [],
    }


def _query_search(query, brands, max_results, start, max_price=None):
    cands = [
        _raw(f"{query} item", source="brand-a.com"),
        _raw(f"{query} alt", source="brand-b.com"),
    ]
    start = start or 0
    return cands[start : start + max_results] if max_results else cands[start:]


def _boom_search(*a, **k):
    raise AssertionError("search_fn must NOT be called when a stored drop is served")


def _offline_mart(**kw):
    return build_mart(
        dict(_PROFILE),
        looks=[],
        config="raw_serpapi",  # no brand gate / graph / judge -> deterministic offline
        standalone_count=3,
        with_taste=False,
        grade_looks=False,
        use_vision=False,
        resolve_links=False,
        need_completer=_const(_NEEDS),
        **kw,
    )


class _Look:
    """Minimal Look stand-in — select_looks_for_taste reads taste_lane/look_id/name/taste_tags."""

    def __init__(self, look_id, taste_lane, name="", taste_tags=()):
        self.look_id, self.taste_lane, self.name = look_id, taste_lane, name
        self.taste_tags = list(taste_tags)


_LOOK_SET = [
    _Look("old_money_weekend", "old-money / heritage", "Old Money Weekend", ["classic", "prep"]),
    _Look("streetwear_everyday", "streetwear", "Streetwear Everyday", ["streetwear"]),
    _Look("rugged_casual_fall", "rugged-casual fall", "Rugged-Casual Fall", ["outdoor", "workwear"]),
    _Look("minimalist_smart_casual", "minimalist / clean", "Minimalist Smart Casual", ["minimalist"]),
]


def _ids(looks):
    return [lk.look_id for lk in looks]


def test_select_looks_leads_with_the_users_taste_lane():
    # A cold user has NO mart_signals, so the engine orders looks by set_coherence alone — an
    # old-money user could lead with Streetwear. Candidate selection prevents that.
    # R4 Pass B (B4): tier 1.5 resolves the taste STRING through `_parse_taste`, and "quiet luxury"
    # already carried `minimalist` in that shared vocabulary — so this profile now also carries the
    # minimalist look as a second, lower-ranked candidate. The claim under test is that the old-money
    # user LEADS with the old-money look, which is what the ranker consumes; asserting the exact list
    # made the test a pin on candidate-pool WIDTH, which is a cost decision, not this test's subject.
    assert _ids(select_looks_for_taste(_LOOK_SET, "old-money prep, tailored ivy, quiet luxury"))[0] == (
        "old_money_weekend"
    )
    # AMENDED: selection ranks the whole pool now, so a streetwear user gets 3 candidates rather
    # than 1 — the on-lane look LEADS and the rest are adjacent filler for the second slot. The
    # claim under test was always about the lead; the exact list was pinning pool WIDTH.
    assert _ids(select_looks_for_taste(_LOOK_SET, "streetwear, sneakers, hype"))[0] == "streetwear_everyday"
    assert "minimalist_smart_casual" in _ids(select_looks_for_taste(_LOOK_SET, "minimalist, clean lines"))


def test_select_looks_is_normalization_insensitive():
    for phrasing in ("old money", "Old-Money", "old_money classic"):
        assert "old_money_weekend" in _ids(select_looks_for_taste(_LOOK_SET, phrasing)), phrasing


def test_an_unrecognized_taste_still_yields_candidates_up_to_the_limit():
    """AMENDED. An unrecognized taste string must still not yield a silently look-less drop — but
    it now returns `limit` candidates rather than the whole pool, because ranking replaced the
    filter and there is no separate no-basis ceiling to widen to. Nothing scores, so the order is
    tier-then-authored, which is what the old fallback ceiling was reaching for anyway."""
    assert _ids(select_looks_for_taste(_LOOK_SET, "cyberpunk goblincore")) == _ids(_LOOK_SET)[:MART_LOOK_CANDIDATES]
    assert _ids(select_looks_for_taste(_LOOK_SET, "")) == _ids(_LOOK_SET)[:MART_LOOK_CANDIDATES]
    assert select_looks_for_taste([], "old-money") == []


def test_the_fallback_does_not_truncate_by_file_order(monkeypatch):
    """R3 Pass F (item 3, defect N3) — THE REGRESSION THIS PASS EXISTS TO FIX ON THIS BRANCH.

    P-D9 fixed truncation-by-file-order on the MATCHED branch and left the FALLBACK branch alone,
    so a persona whose taste resolves to nothing lost the SAME look on every drop forever: the
    pool's 4th element, cut before ranking ran. It was invisible because nothing recorded which
    looks the cap ate.

    The fallback means "no basis to choose". Choosing by array index is not a basis.

    FIXTURE RE-POINTED (R4 Pass C). This was built on kai's "techwear" string as THE canonical
    resolves-to-nothing case; C3 authored the `techwear` alias, so that string now resolves and no
    longer exercises the fallback branch at all. Same staleness class Pass B found in Pass G's
    suite one round earlier. Re-pointed at a term measured still unresolved, with the guard below
    so that if a later pass resolves THIS one too, the test fails loudly instead of quietly
    becoming a matched-branch test."""
    from services.mart.harness.brand_gate import _parse_taste

    unresolved = "cottagecore y2k balletcore"
    assert _parse_taste(unresolved) == set(), "fixture must actually be unresolved, or this tests nothing"
    trace = {}
    got = select_looks_for_taste(_LOOK_SET, unresolved, trace=trace)
    assert trace["fell_back"] is True, "the no-basis state is still reported"
    # AMENDED: the separate, wider fallback ceiling is retired along with the branch that needed
    # it. N3's defect was truncating by ARRAY INDEX before any ranking ran; the pool is now always
    # ranked (tier, then authored order) and cut at one ceiling, so a no-basis cut is a cut through
    # an ordering rather than through a file. `truncated` still names what the cut ate, which is
    # the instrumentation N3 was actually missing.
    assert _ids(got) == _ids(_LOOK_SET)[:MART_LOOK_CANDIDATES]
    assert trace["truncated"] == _ids(_LOOK_SET)[MART_LOOK_CANDIDATES:], "the cut must name what it ate"

    # And the ceiling is still a ceiling — a larger pool is bounded by the same single limit.
    many = [_Look(f"lane_{i}", f"lane {i}") for i in range(9)]
    assert len(select_looks_for_taste(many, unresolved)) == MART_LOOK_CANDIDATES


def test_the_fallback_fix_is_inert_for_personas_that_actually_match():
    """CD asked to confirm the N3 fix does not move anyone else. It does not: jules resolves via
    tier 1 and dev via tier 2, and none of them ever reached the cap.

    R4 Pass B (B4): richard MOVED, deliberately — he is the persona the pass exists for. His whole
    lane read was the token `casual`, a substring of BOTH "rugged-casual fall" and "minimalist
    smart-casual", so two looks tied at one hit and the tie broke on FILE ORDER. Tier 1.5 resolves
    his string to {classic, minimalist} and the off-lane look stops leading.

    R5 PASS D (30a): richard's LEAD moved again, from old_money_weekend to minimalist_smart_casual,
    and this is selection catching up with what was already shipping. Both are tier-1.5 matches, so
    the tiers cannot separate them and the old order was file order. The SCORE can: his cold channel
    resolves to {classic, minimalist}, which is 1/1 of the minimalist look's tags (+0.50) and 1/2 of
    the old-money look's (+0.25). `assemble_blend` has always ordered on exactly that number, and
    Minimalist Smart-Casual is what led all six of his Pass B drops
    (evals/run_state/run_05d13e7d4c05de00.json). The selector was disagreeing with the ranker about
    the same user; now it does not. What must NOT move is the defect this test was written for."""
    jules = select_looks_for_taste(
        _LOOK_SET,
        "intentional simplicity - taste without announcement",
        tags=["minimalist", "workwear", "casual-default"],
    )
    richard = select_looks_for_taste(
        _LOOK_SET, "refined casual, quality-first, investment dressing, elevated basics, premium fabrics"
    )
    dev = select_looks_for_taste(_LOOK_SET, "streetwear, baggy fits, bold but intentional")
    # AMENDED for ranking-not-filtering: each of these now carries `limit` candidates instead of
    # only the matched ones. Every LEAD assertion — which is what this test was written to protect
    # — is unchanged, and that is the point: widening membership moved nobody's lead.
    assert _ids(dev)[0] == "streetwear_everyday"
    assert _ids(richard)[0] == "minimalist_smart_casual", "the lead is the highest-scoring lane match"
    assert _ids(richard)[0] != "rugged_casual_fall", "the wk0 defect: a refined profile led with rugged"
    # Still the tier property this test has always pinned: both tier-1.5 looks outrank the
    # shared-adjective lexical match, which stays last.
    assert _ids(richard)[:2] == ["minimalist_smart_casual", "old_money_weekend"]
    assert _ids(richard)[-1] == "rugged_casual_fall", "tier 1.5 must outrank the shared-adjective match"
    # jules still LEADS with her scored look; the unmatched remainder fills the tail.
    assert _ids(jules)[0] == "minimalist_smart_casual"
    assert set(_ids(jules)[:2]) == {"rugged_casual_fall", "minimalist_smart_casual"}


def test_tier1_matches_graph_tags_not_the_free_text_lane():
    """R3 Pass F (item 6). Tier 1 used to substring-match resolved tags against `taste_lane`, so
    only `streetwear` and `minimalist` — the two tags that happen to appear verbatim in a lane
    string — could ever hit. `workwear`, `outdoor`, `classic`, `prep` and the rest hit nothing,
    which is why a user asking for less rugged workwear moved no look."""
    trace = {}
    select_looks_for_taste(_LOOK_SET, "", tags=["workwear"], trace=trace)
    assert trace["tier1_matched"] == ["rugged_casual_fall"], "a tag absent from the lane TEXT must still match"
    for tag in ("classic", "prep", "outdoor", "minimalist", "streetwear"):
        t = {}
        select_looks_for_taste(_LOOK_SET, "", tags=[tag], trace=t)
        assert t["tier1_matched"], f"graph tag {tag!r} reaches no look"


def test_select_looks_caps_candidates():
    # Every candidate is fully RESOLVED (a SerpAPI sweep per role) before the blend trims to
    # looks_count — so the candidate list bounds real cost + latency.
    many = [_Look(f"casual_{i}", "casual") for i in range(10)]
    assert len(select_looks_for_taste(many, "casual")) == MART_LOOK_CANDIDATES


def test_select_looks_ignores_short_noise_tokens():
    # 1-2 char tokens ("a", "of") must not match everything -> the no-basis path, which now cuts at
    # the single `limit` rather than a wider fallback ceiling.
    assert _ids(select_looks_for_taste(_LOOK_SET, "a of in")) == _ids(_LOOK_SET)[:MART_LOOK_CANDIDATES]


def test_select_looks_is_idempotent():
    # CD Pass C: re-filtering the SAME taste must be a no-op (matched looks all still match).
    # The prod double-application is gone as of Pass F item 1, but idempotence is still the
    # property that made collapsing it safe, so it stays pinned.
    for taste in ("old-money prep", "streetwear hype", "cyberpunk goblincore", ""):
        once = select_looks_for_taste(_LOOK_SET, taste)
        assert _ids(select_looks_for_taste(once, taste)) == _ids(once), taste


def test_the_trace_describes_this_build_not_the_first_one():
    """R3 Pass F (item 1), the staleness trap.

    A `Mart` is LONG-LIVED across an arc — `ensure_feed` returns a stored drop as-is and
    `_commit_turn` regenerates — and the Pass E C1 probe deliberately drove five drops through one
    Mart so the ledger could accumulate. A trace owned by the Mart, or written once and kept, would
    therefore render week 0's `pool_size` and `fell_back` on week 7's report: a true number about
    the wrong drop, which is precisely what this instrumentation exists to prevent.

    So the trace is an out-parameter allocated per build, and it must fully describe the call it
    was passed to — never merge with, or defer to, an earlier one."""
    trace = {}
    select_looks_for_taste(_LOOK_SET, "streetwear hype", trace=trace)
    assert trace["candidates"][0] == "streetwear_everyday"
    assert trace["fell_back"] is False

    # Reusing the SAME dict for a different selection must overwrite it, not preserve the first.
    select_looks_for_taste(_LOOK_SET, "cyberpunk goblincore", trace=trace)
    assert trace["fell_back"] is True, "a second build must not inherit the first build's verdict"
    assert trace["candidates"] == _ids(_LOOK_SET)[:MART_LOOK_CANDIDATES]
    assert trace["pool_size"] == 4


def test_explain_look_selection_matches_what_selection_actually_did():
    """The trace and the selection are two views of ONE computation (`_select`). Reporting from a
    parallel implementation is the paired-implementation defect in miniature: a report that agrees
    with itself and disagrees with production."""
    for taste, tags in (
        ("intentional simplicity - taste without announcement", ["minimalist", "workwear", "casual-default"]),
        ("refined casual, quality-first, investment dressing, elevated basics", None),
        ("techwear, dark futuristic, utilitarian, urban ninja", None),
        ("streetwear, baggy fits, bold but intentional", None),
    ):
        explained = explain_look_selection(_LOOK_SET, taste, tags=tags)
        assert explained["candidates"] == _ids(select_looks_for_taste(_LOOK_SET, taste, tags=tags)), taste


# --- the WIRING: build_mart's default path is what actually runs in prod ------------------
def test_build_mart_default_path_hands_over_the_whole_set(monkeypatch):
    """R3 Pass F (item 1): this door NO LONGER narrows — `build_blended_feed` is the single
    narrowing point.

    It used to narrow here and then `build_blended_feed` narrowed the same list again. The second
    pass was idempotent, so the redundancy was invisible; what it cost was OBSERVABILITY. A
    selection trace taken at the second call reports `pool_size=3` for a four-look set — a true
    number about the wrong pool, which is the failure class this pass has now hit six times."""
    import services.mart.harness.looks as looks_mod

    monkeypatch.setattr(looks_mod, "get_look_set", lambda set_id: list(_LOOK_SET))
    mart = build_mart({"gender": "men", "taste_identity": "old-money prep, quiet luxury"})
    assert _ids(mart.looks) == _ids(_LOOK_SET), "the whole pool reaches the engine; the blend narrows it"


def test_build_mart_with_explicit_looks_does_not_narrow_or_read_the_set(monkeypatch):
    # mart_mcp / mart_surface pass `looks` explicitly — their behavior must be untouched, and the
    # look-set file must not even be read.
    import services.mart.harness.looks as looks_mod

    def _boom(set_id):
        raise AssertionError("explicit looks must not trigger a look-set read")

    monkeypatch.setattr(looks_mod, "get_look_set", _boom)
    mart = build_mart({"taste_identity": "streetwear"}, looks=list(_LOOK_SET))
    assert _ids(mart.looks) == _ids(_LOOK_SET)  # all four, unnarrowed


def test_build_mart_without_taste_identity_still_yields_candidate_looks(monkeypatch):
    import services.mart.harness.looks as looks_mod

    monkeypatch.setattr(looks_mod, "get_look_set", lambda set_id: list(_LOOK_SET))
    mart = build_mart({"gender": "men"})  # no taste_identity at all
    assert mart.looks, "a taste-less profile must not lose looks entirely"


def test_factory_stamps_canonical_config():
    # build_mart(profile) with no overrides = the canonical prod config both doors share.
    mart = build_mart(dict(_PROFILE), looks=[])  # looks=[] to skip the look-set file read
    assert mart.config == MART_CONFIG
    assert mart.looks_count == MART_LOOKS_COUNT
    assert mart.standalone_count == MART_STANDALONE_COUNT
    assert mart.budget_tier == MART_BUDGET_TIER
    assert mart.resolve_links is True  # app wants real retailer buy-links


def test_first_build_produces_serializable_drop_with_product_ids():
    async def go():
        mart = _offline_mart(search_fn=_query_search)
        await mart.ensure_feed()
        data = build_app_feed_response(mart.feed, closet_size=4)
        assert data["closet_size"] == 4
        assert data["items"], "expected standalone picks in the drop"
        assert all(it["product_id"] for it in data["items"])
        assert data["page"] == 1 and data["has_more"] is False
        return data

    asyncio.run(go())


def test_persisted_drop_is_served_without_rebuild():
    async def go():
        # 1. first build -> persist the ledger
        mart = _offline_mart(search_fn=_query_search)
        await mart.ensure_feed()
        ledger = mart.snapshot()["ledger"]
        assert ledger.get("feed"), "the built drop must be in the persisted ledger"

        # 2. hydrate a fresh Mart from that ledger; its search_fn would BLOW UP if it rebuilt.
        mart2 = _offline_mart(search_fn=_boom_search, state=ledger)
        served = await mart2.ensure_feed()  # must serve stored, not rebuild
        assert served == mart.feed
        # and it still serializes to the same items
        d1 = build_app_feed_response(mart.feed)
        d2 = build_app_feed_response(mart2.feed)
        assert [i["product_id"] for i in d2["items"]] == [i["product_id"] for i in d1["items"]]

    asyncio.run(go())


# ---------------------------------------------------------------------------
# R3 Pass D (P-D9) — look selection was purely lexical, so a user-language taste
# string fell back to ALL looks and the cap truncated the right one out.
# ---------------------------------------------------------------------------


def test_resolved_tags_lead_selection_when_the_string_matches_nothing():
    """The measured failure: jules ("intentional simplicity - taste without announcement")
    matched no look name, fell back to ALL, and the cap truncated minimalist_smart_casual — the
    correct look, which sorts fourth — out BEFORE ranking. The remaining three then ordered by
    set_coherence, which is taste-agnostic, and a streetwear look won on grader quality."""
    anchor = "intentional simplicity - taste without announcement"

    # Without tags there is still no lexical match, so this is the no-basis fallback. R3 Pass F
    # (item 3) changed what that costs: the fallback no longer truncates, so the right look is at
    # least PRESENT — but it is present alongside three off-lane looks, in file order, with no
    # basis to rank them. Not losing the look is not the same as choosing it.
    assert _ids(select_looks_for_taste(_LOOK_SET, anchor, limit=3)) == _ids(_LOOK_SET)[:3]

    # With the resolved tags: the lane matches lead and survive the cap, and the off-lane looks are
    # gone. R3 Pass F (item 6) widened what "lane match" means — tier 1 now intersects the look's
    # OWN graph tags instead of substring-searching its free-text lane, so `workwear` reaches
    # rugged_casual_fall (tags [outdoor, workwear]) where before it reached nothing at all. jules
    # therefore carries TWO candidates, which is the difference between a selector that can move
    # and one that cannot.
    #
    # R5 Pass D (30a): the two candidates are unchanged; their ORDER now comes from the score
    # rather than from file position. jules's tags cover 1/1 of the minimalist look (+0.50) and
    # only 1/2 of the rugged look's [outdoor, workwear] (+0.25), and the minimalist look is the one
    # this test's own docstring calls "the correct look". Selection and ranking now say so together.
    # AMENDED for ranking-not-filtering: the two tag-matched looks still LEAD, in the same order.
    # The third slot is adjacent filler the old membership rule would have left empty.
    assert _ids(select_looks_for_taste(_LOOK_SET, anchor, limit=3, tags=["minimalist", "workwear"]))[:2] == [
        "minimalist_smart_casual",
        "rugged_casual_fall",
    ]


def test_tags_reorder_before_the_cap_rather_than_removing_it():
    """The cap bounds resolve cost and stays. What changes is WHO survives it — a tag-matched
    look that sorted last now leads. Removing the truncation instead would grow the resolved
    candidate count for every persona, including the ones already correct."""
    picked = select_looks_for_taste(_LOOK_SET, "streetwear, sneakers, hype", limit=2, tags=["minimalist"])
    assert _ids(picked) == ["minimalist_smart_casual", "streetwear_everyday"]  # tag first, lexical second
    assert len(picked) <= 2  # cap intact


def test_selection_is_byte_identical_when_no_tags_are_carried():
    """Every pre-existing persona carries no resolved tags, so their candidate lists — and every
    measurement taken on them — must not move."""
    for taste in (
        "refined casual, quality-first, investment dressing, elevated basics, premium fabrics",
        "streetwear, baggy fits, bold but intentional",
        "rugged-casual menswear, muted earthy tones, considered not fussy",
        "old-money prep, tailored ivy, quiet luxury",
    ):
        assert _ids(select_looks_for_taste(_LOOK_SET, taste)) == _ids(
            select_looks_for_taste(_LOOK_SET, taste, tags=None)
        ), taste
    # An empty / unmatchable tag list must also change nothing.
    # AMENDED for ranking-not-filtering: the LEAD is what carrying no tags must not move, and it
    # does not. The tail is now adjacent filler rather than absent.
    assert _ids(select_looks_for_taste(_LOOK_SET, "streetwear", tags=[]))[0] == "streetwear_everyday"
    assert _ids(select_looks_for_taste(_LOOK_SET, "streetwear", tags=["athletic"]))[0] == "streetwear_everyday"


def test_tags_match_the_lane_only_not_the_id_or_name():
    """A lane is the look's own taste claim. Ids and names carry incidental words ("fall",
    "weekend", "casual") that would match a tag by accident and steer selection on a coincidence."""
    look = _Look("autumn_workwear_weekend", "rugged-casual fall", "Workwear Weekend")
    assert _ids(select_looks_for_taste([look], "zzz", tags=["workwear"])) == ["autumn_workwear_weekend"]  # fallback
    # ...i.e. it fell back to ALL rather than tag-MATCHING: the tag is in the id/name, not the lane.
    assert _ids(select_looks_for_taste([look, _LOOK_SET[3]], "zzz", tags=["workwear"])) == [
        "autumn_workwear_weekend",
        "minimalist_smart_casual",
    ]


# R3 Pass F (item 2): the registry generalized from ONE function to the whole look taste-read
# surface. `callee -> (required kwargs, minimum call sites)`.
#
# Every entry is a door where a taste channel enters the look path. The failure this catches is
# always the same: a second call site is added, nobody remembers the kwarg, and the new door
# silently ignores a whole class of signal. That has now happened five times on this project and
# the fifth was found inside the fix for the fourth.
#
# The minimum-call-site floor matters as much as the kwarg check — a door that DISAPPEARS (a
# refactor that inlines a call) is just as invisible as one that is added.
_LOOK_TASTE_DOORS: dict[str, tuple[tuple[str, ...], int]] = {
    # P-D9: resolved graph tags reach look SELECTION. One prod call site since Pass F item 1
    # collapsed build_mart's redundant narrowing.
    # R5 Pass D (30a): `tag_scores` joins it. The stored tags are FROZEN AT ONBOARDING —
    # `effective_profile` never rewrites them — so without the live ledger the selector could not
    # see a pivot at all, and Marcus's w4 demote left `candidates` unchanged for seven drops while
    # the ranker sank the one candidate to -0.50 and served nothing.
    "select_looks_for_taste": (("tags", "tag_scores"), 1),
    # CD #207 P0-C + Pass F item 7: reaction signals AND the continuous ledger reach look ROLE
    # resolution, so a look's pieces respect the same rejections and eliminations the standalone
    # half does.
    "_resolve_look": (("mart_signals", "mart_scores"), 1),
    # Pass F item 5: look ORDERING reads the score ledger and the cold-start tags — not the legacy
    # free-text toward/away lists, which could not tell a -3 from a -10.
    "assemble_blend": (("tag_scores", "cold_tags"), 1),
}


def test_every_look_taste_door_passes_its_channel():
    """REGISTRY TEST (CD board id 20, extended R3 Pass F item 2), modelled on C3's identity-key
    registry.

    P-D9 was fixed on one door, self-review found a second, and the acceptance gate ran on a third
    construction path. A hand-maintained list of doors cannot catch the door nobody enumerated — so
    this walks the AST of the whole backend and asserts every call to a registered callee passes
    its required kwargs. A new caller cannot be added silently: it either joins the contract or
    fails here."""
    import ast

    backend = Path(__file__).parent.parent
    skip = {".venv", ".venv311", "__pycache__", "node_modules", "tests"}
    missing: list[str] = []
    found: dict[str, int] = dict.fromkeys(_LOOK_TASTE_DOORS, 0)
    for py in backend.rglob("*.py"):
        if any(part in skip for part in py.parts):
            continue
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
            if name not in _LOOK_TASTE_DOORS:
                continue
            required, _ = _LOOK_TASTE_DOORS[name]
            found[name] += 1
            passed = {kw.arg for kw in node.keywords}
            if absent := [k for k in required if k not in passed]:
                missing.append(f"{py.relative_to(backend)}:{node.lineno} {name}() missing {absent}")

    for name, (_, floor) in _LOOK_TASTE_DOORS.items():
        assert found[name] >= floor, f"expected >= {floor} call site(s) of {name}, found {found[name]}"
    assert not missing, "a look taste-read door that ignores its channel:\n  " + "\n  ".join(missing)


# ---------------------------------------------------------------------------------------------
# R5 Pass D (30c) — THE FROZEN PRE-REGISTRATION.
#
# CD's requirement for step 30: pre-register the expected routing for every roster persona plus
# post-pivot Marcus, and freeze it as the offline check BEFORE the code is written. This is that
# table. It was computed on 0d4dc737 by running the real `_select` and the real
# `_look_taste_score`, and it is the contract 30a has to satisfy.
#
# It runs against the REAL look set on disk, not the `_LOOK_SET` fixture above, because the ruling
# it protects ("the existing four looks cover every men's lane once the matcher reads the live
# ledger") is a claim about the authored set. If a look is ever added, removed or re-tagged this
# test fails — which is correct: the ruling was taken against this pool and a changed pool needs a
# re-ruling, not a silently-updated expectation.
#
# The five `sweep:` lanes are inline profiles from evals/shopify_sweep/sweep_10persona.py. That
# file was never committed and is gone from disk; the taste strings were recovered from its .pyc,
# so the LANES are real and the persona names are inferred from the code comments referencing them.
# ---------------------------------------------------------------------------------------------

# (label, taste_identity, resolved_taste_tags, tag_scores, expected leading candidate)
_PREREG: tuple[tuple[str, str, list[str] | None, dict[str, float] | None, str], ...] = (
    (
        "marcus (cold)",
        "rugged-casual menswear, muted earthy tones, considered not fussy",
        None,
        None,
        "rugged_casual_fall",
    ),
    # THE ROW THIS PASS EXISTS FOR. Same profile, same frozen taste string, plus the w4 pivot
    # ledger. Before 30a: candidates ['rugged_casual_fall'] at -0.50 and SERVE_NOTHING, seven drops
    # running. After: the +0.50 look he asked for.
    (
        "marcus POST-PIVOT",
        "rugged-casual menswear, muted earthy tones, considered not fussy",
        None,
        {"classic": 10.0, "minimalist": 5.0, "outdoor": -5.0, "workwear": -5.0},
        "old_money_weekend",
    ),
    ("dev", "streetwear, baggy fits, bold but intentional", None, None, "streetwear_everyday"),
    ("theo", "clean old-money, tailored, neutral palette", None, None, "old_money_weekend"),
    ("cole", "workwear, utilitarian, rugged", None, None, "rugged_casual_fall"),
    (
        "jules",
        "intentional simplicity - taste without announcement",
        ["minimalist", "workwear", "casual-default"],
        None,
        "minimalist_smart_casual",
    ),
    (
        "richard",
        "refined casual, quality-first, investment dressing, elevated basics, premium fabrics",
        None,
        None,
        "minimalist_smart_casual",
    ),
    (
        "sweep:preppy",
        "classic preppy, tailored professional, polished, structured silhouettes",
        None,
        None,
        "old_money_weekend",
    ),
    (
        "sweep:techwear (kai)",
        "techwear, dark futuristic, utilitarian, technical fabrics, urban ninja",
        None,
        None,
        "streetwear_everyday",
    ),
    (
        "sweep:outdoorsy (sam)",
        "casual outdoorsy, earthy tones, durable and functional",
        None,
        None,
        "rugged_casual_fall",
    ),
)


def _real_look_set():
    from services.mart.harness.looks import get_look_set
    from services.mart.mart_factory import MART_LOOK_SET

    looks = get_look_set(MART_LOOK_SET)
    assert len(looks) == 4, "the pre-registration was ruled against a four-look pool; see the note above"
    return looks


def test_prereg_every_mens_lane_leads_with_its_scored_look():
    """R5 Pass D (30c). The frozen table. One row per lane; the assertion is the LEADING candidate,
    because that is what `assemble_blend` ships at looks_count=1."""
    looks = _real_look_set()
    for label, taste, tags, scores, expected in _PREREG:
        got = select_looks_for_taste(looks, taste, tags=tags, tag_scores=scores)
        assert got, f"{label}: a men's lane must never select zero candidates"
        assert got[0].look_id == expected, f"{label}: expected {expected}, got {got[0].look_id}"


def test_prereg_the_pivot_row_is_the_one_that_moves():
    """The blast radius, pinned. Every lane's LEAD is identical with and without the ledger except
    post-pivot Marcus — that is the claim the ruling was taken on, and a change to any other row is
    a regression rather than an improvement."""
    looks = _real_look_set()
    for label, taste, tags, scores, expected in _PREREG:
        if not scores:
            continue
        cold_only = select_looks_for_taste(looks, taste, tags=tags)
        assert cold_only[0].look_id != expected, f"{label}: the ledger must be what moves this row"
    moved = [
        label
        for label, taste, tags, scores, _ in _PREREG
        if scores
        and select_looks_for_taste(looks, taste, tags=tags, tag_scores=scores)[0].look_id
        != select_looks_for_taste(looks, taste, tags=tags)[0].look_id
    ]
    assert moved == ["marcus POST-PIVOT"], f"exactly one row may move on the ledger, moved: {moved}"


def test_prereg_a_demoted_lane_stops_leading_but_is_still_a_candidate():
    """G9 is ratified: tags DEMOTE, they never DROP. So Marcus's rugged look must fall behind the
    looks he asked for and still be selectable — the elimination decision belongs to
    `_serve_nothing` at the ranking layer, not to the candidate filter."""
    looks = _real_look_set()
    pivot = {"classic": 10.0, "minimalist": 5.0, "outdoor": -5.0, "workwear": -5.0}
    trace: dict = {}
    got = select_looks_for_taste(
        looks, "rugged-casual menswear, muted earthy tones, considered not fussy", tag_scores=pivot, trace=trace
    )
    ids = [lk.look_id for lk in got]
    assert ids[0] == "old_money_weekend"
    # AMENDED only in WHERE the demoted look sits. Production now selects `looks_count` (2)
    # candidates, so at the default 3-wide limit the negative-scoring look is the last one in and
    # at prod width it is cut by the ceiling rather than ranked last. The G9 property is unchanged
    # and is what this asserts: selection DEMOTES it, it never filters it out — a pool-wide ranking
    # cannot filter anything, which makes G9 structural here rather than a rule to remember.
    # G9 — tags DEMOTE, they never DROP — restated for a pool-wide ranking. The demoted look sorts
    # BELOW every zero-scoring look, so at a 3-wide limit the ceiling cuts it. That is not the
    # candidate filter removing it: `truncated` names it, ranked last, on a negative score. A
    # ranking cannot filter, which makes G9 structural here rather than a rule to remember.
    assert "rugged_casual_fall" not in ids, "a lane scored -0.5 must not outrank an unscored one"
    assert trace["truncated"][-1] == "rugged_casual_fall", "ranked last and cut by the ceiling, not filtered"
    assert trace["selection_scores"]["rugged_casual_fall"] < 0, "it is ranked on a negative, not dropped"
    assert trace["selection_scores"]["rugged_casual_fall"] == -0.5, "the observed R4 number, to the digit"
    assert trace["selection_scores"]["old_money_weekend"] == 0.5


def test_selection_never_yields_zero_candidates_from_a_non_empty_pool():
    """Defect N6's guard. `_look_selection_line` renders "SERVED NO LOOK (every candidate
    eliminated...)" only when `candidates` is non-empty, so a selector that cut to zero would make
    a SERVE_NOTHING drop render identically to a standalone-only config — the exact state that
    instrumentation exists to distinguish."""
    looks = _real_look_set()
    for scores in (
        {
            "outdoor": -10.0,
            "workwear": -10.0,
            "classic": -10.0,
            "prep": -10.0,
            "minimalist": -10.0,
            "streetwear": -10.0,
        },
        {"athletic": -10.0},
        {},
    ):
        for taste in ("rugged-casual menswear", "cyberpunk goblincore", ""):
            got = select_looks_for_taste(looks, taste, tag_scores=scores)
            assert got, f"empty candidate list for taste={taste!r} scores={scores}"


def test_selection_scores_cover_the_whole_pool_not_just_the_survivors():
    """30b. `look_buckets` on the report only ever carried scores for looks that were RESOLVED,
    which is why two +0.50 looks sat unresolved in Marcus's pool for seven drops with no number
    anywhere to show it."""
    looks = _real_look_set()
    trace: dict = {}
    select_looks_for_taste(looks, "streetwear, baggy fits", trace=trace, tag_scores={"streetwear": 5.0})
    assert set(trace["selection_scores"]) == {lk.look_id for lk in looks}
    assert len(trace["candidates"]) < len(looks), "this fixture must actually cut something"


def test_a_profile_with_no_lane_and_no_ledger_still_gets_candidates():
    """AMENDED. This used to assert the score pass did not RUN for a profile with no lane and no
    ledger — the gate was `if scores or cold`. The pass is unconditional now, so it runs and
    produces an all-zero map; the property that actually mattered is unchanged and is what this
    asserts instead.

    THE POPULATION AND THE REASON ARE THE SAME. A profile whose taste resolves to nothing must
    never end up permanently look-less. It keeps candidates (ranked by tier, then authored order,
    since nothing scores), and `_serve_nothing`'s positive floor stays gated on `has_lane` — an
    all-zero pool with no lane does NOT arm it, so the strip still ships. That gating is what makes
    the floor safe to turn on, and it is pinned in test_mart_r4_pass_b/c rather than here."""
    looks = _real_look_set()
    from services.mart.harness.brand_gate import _parse_taste

    unresolved = "cottagecore y2k balletcore"
    assert _parse_taste(unresolved) == set(), "fixture must actually be unresolved, or this tests nothing"
    trace: dict = {}
    got = select_looks_for_taste(looks, unresolved, trace=trace)
    assert [lk.look_id for lk in got] == [lk.look_id for lk in looks][:MART_LOOK_CANDIDATES]
    assert trace["fell_back"] is True
    assert set(trace["selection_scores"].values()) == {0.0}, "nothing scores, so nothing can lead on score"


def test_prereg_the_second_look_stays_on_lane_at_prod_ratio():
    """R5 Pass D (30d) — CD's scheduled check, not a footnote.

    30a changes candidate ORDER for five lanes, which is invisible at the pinned 1:7 validation
    ratio and visible at the prod MART_LOOKS_COUNT=2, where the second candidate is a second SHIPPED
    look. Measured here rather than assumed: no lane's second candidate may carry a negative score,
    because a look the ledger says the user does not want must never be the thing a demote promotes
    into the drop.

    Post-pivot Marcus is the row that proves it does the right thing at 2 as well as at 1: his
    second look is minimalist_smart_casual (+0.50), and rugged_casual_fall (-0.50) sorts third and
    never ships."""
    looks = _real_look_set()
    for label, taste, tags, scores, _ in _PREREG:
        got = select_looks_for_taste(looks, taste, tags=tags, tag_scores=scores)
        trace: dict = {}
        select_looks_for_taste(looks, taste, tags=tags, tag_scores=scores, trace=trace)
        for rank, lk in enumerate(got[:MART_LOOKS_COUNT]):
            score = trace["selection_scores"][lk.look_id]
            assert score >= 0.0, f"{label}: look #{rank + 1} {lk.look_id} would ship at {score:+.2f}"


# --------------------------------------------------------------------------- #
# The look/grid decoupling — the branch's PURPOSE, pinned end to end
# --------------------------------------------------------------------------- #


def _grid_needs(n: int) -> str:
    """`n` needs in DISTINCT categories and garment families, so the only thing that can cost a
    slot is a defect rather than a legitimate cap."""
    spec = [
        ("outerwear", "waxed field jacket"),
        ("knitwear", "merino crew sweater"),
        ("chinos", "straight fit chinos"),
        ("boots", "moc toe boots"),
        ("shirts", "flannel overshirt"),
        ("belts", "leather belt"),
        ("tees", "heavyweight cotton tee"),
        # DISTINCT garment families, verified through `canonical_garment` — "loopback crewneck"
        # sat here and resolves to `sweater`, colliding with the merino sweater above and costing
        # a slot to the garment cap doing its job. A fixture that trips a real cap cannot measure
        # whether the LOOK cost a slot.
        # ONE BOTTOM ONLY, and `chinos` above is it. `denim` sat here and the role-composition
        # cap (board id 15, default-on) correctly refused it as a second bottom — costing a slot
        # to a legitimate cap, which is precisely what this fixture's own docstring says it must
        # not do. `scarves` is a distinct category AND a distinct garment family, so it measures
        # the look's cost without tripping anything.
        ("scarves", "wool scarf"),
        ("sweatpants", "fleece sweatpant"),
        ("hats", "wool watch cap"),
    ][:n]
    return json.dumps(
        [{"category": c, "query": q, "intent": "open", "origin": "affinity", "rationale": "x"} for c, q in spec]
    )


def _resolvable_looks():
    """REAL `Look` objects, not the selection-only `_Look` stub above — this block resolves looks
    end to end, and the stub carries no `roles` for the resolver to fill."""
    from services.mart.harness.looks import Look

    def _mk(look_id, lane, tags):
        return Look.from_dict(
            {
                "look_id": look_id,
                "name": look_id,
                "taste_lane": lane,
                "taste_tags": list(tags),
                "gender": "men",
                "palette": "earthy warm",
                "roles": [
                    {
                        "slot": "outer",
                        "canonical_category": "outerwear",
                        "descriptor": "field jacket",
                        "required": True,
                    },
                    {"slot": "feet", "canonical_category": "boots", "descriptor": "moc-toe boots", "required": True},
                ],
            }
        )

    return [
        _mk("rugged_casual_fall", "rugged-casual fall", ["outdoor", "workwear"]),
        _mk("old_money_weekend", "old-money / heritage", ["classic", "prep"]),
        _mk("streetwear_everyday", "streetwear", ["streetwear"]),
        _mk("minimalist_smart_casual", "minimalist / clean", ["minimalist"]),
    ]


def _deep_search(query, brands, max_results, start, max_price=None, **kw):
    """A deep pool whose brands are distinct PER QUERY — a healthy retrieval response.

    The per-query part matters: `_raw` derives brand from the source domain (the engine's
    `resolve_brand` overwrites the `brand` key when the title carries no graph brand), so a shared
    `brand-{i}.com` across needs makes every need's top pick the same brand and `max_per_brand=2`
    caps the grid at 2 — a fixture artifact that reads exactly like the defect under test."""
    slug = "".join(ch for ch in (query or "").replace(" ", "-") if ch.isalnum() or ch == "-")
    out = [_raw(f"{query} {i}", source=f"{slug}-{i}.com") for i in range(8)]
    start = start or 0
    return out[start : start + max_results] if max_results else out[start:]


def test_the_grid_ships_the_full_count_with_a_look_in_the_drop():
    """THE REGRESSION THIS BRANCH EXISTS TO PREVENT, asserted on the wire the phone reads.

    Before the decoupling a look's pieces seeded the per-brand / per-garment / per-category caps,
    so one look card cost four grid cards: measured 3 of 7 items with a look present against 7 of 7
    with none, flat across pool depth 1 -> 30. Nothing refilled the slots, because a need's
    reserves share its garment and the backfill refused them at the same cap.

    Asserted through `build_mart` + `build_app_feed_response` rather than `assemble_blend`, because
    the unit-level caps were never the thing that was wrong — the wire's `item_count` was."""
    from services.mart.app_feed import build_app_feed_response

    mart = build_mart(
        dict(_PROFILE),
        looks=_resolvable_looks(),
        config="raw_serpapi",
        with_taste=False,
        grade_looks=False,
        use_vision=False,
        resolve_links=False,
        search_fn=_deep_search,
        need_completer=_const(_grid_needs(MART_STANDALONE_COUNT)),
    )
    asyncio.run(mart.ensure_feed())
    wire = build_app_feed_response(mart.feed, closet_size=0)

    assert wire["item_count"] == MART_STANDALONE_COUNT, (
        f"the grid shipped {wire['item_count']} of {MART_STANDALONE_COUNT} "
        f"— short_reasons={mart.feed['standalone_meta']['short_reasons']}"
    )
    assert mart.feed["looks_included"] >= 1, "a look must still ship — the halves are independent, not exclusive"
    assert mart.feed["thin"] is False


def test_a_look_costs_the_grid_nothing():
    """The counterfactual, on one assertion: the SAME needs and the SAME pool must fill the grid
    identically whether or not a look is in the drop. This is the property, stated directly —
    the test above would still pass if looks cost one slot instead of four."""
    from services.mart.app_feed import build_app_feed_response

    def _run(looks):
        mart = build_mart(
            dict(_PROFILE),
            looks=looks,
            config="raw_serpapi",
            with_taste=False,
            grade_looks=False,
            use_vision=False,
            resolve_links=False,
            search_fn=_deep_search,
            need_completer=_const(_grid_needs(MART_STANDALONE_COUNT)),
        )
        asyncio.run(mart.ensure_feed())
        return build_app_feed_response(mart.feed, closet_size=0)["item_count"]

    with_look, without = _run(_resolvable_looks()), _run([])
    assert with_look == without == MART_STANDALONE_COUNT, f"look cost the grid {without - with_look} slot(s)"


def test_production_resolves_exactly_the_looks_it_ships():
    """The cost half of the change, and silently reversible: selection is a pre-resolution ranking
    now, so `build_blended_feed` passes `limit=looks_count` instead of MART_LOOK_CANDIDATES. Losing
    that line resolves a third more looks per drop (a per-role SerpAPI sweep each) for a candidate
    that cannot ship, and no other test would notice."""
    mart = build_mart(
        dict(_PROFILE),
        looks=_resolvable_looks(),
        config="raw_serpapi",
        with_taste=False,
        grade_looks=False,
        use_vision=False,
        resolve_links=False,
        search_fn=_deep_search,
        need_completer=_const(_grid_needs(3)),
    )
    asyncio.run(mart.ensure_feed())
    assert mart.feed["looks_available"] == MART_LOOKS_COUNT, "resolved more looks than it can ship"
    assert len(mart.feed["look_selection"]["candidates"]) == MART_LOOKS_COUNT


def test_the_look_taste_floor_ships_on_by_default():
    """`EURA_MART_LOOK_SERVE_NOTHING` is what makes pool-wide ranking safe: selection stopped
    filtering to looks that MATCH, so without the floor a user outside all four authored lanes
    would be handed a wrong look every drop. Every other test monkeypatches the flag, which means
    nothing pinned the SHIPPED default — and flipping it back is a one-character silent revert of
    the quality bar."""
    import utils.config as _config

    assert _config.EURA_MART_LOOK_SERVE_NOTHING is True
