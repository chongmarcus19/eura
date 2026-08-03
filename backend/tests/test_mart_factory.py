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
    """Minimal Look stand-in — select_looks_for_taste only reads taste_lane/look_id/name."""

    def __init__(self, look_id, taste_lane, name=""):
        self.look_id, self.taste_lane, self.name = look_id, taste_lane, name


_LOOK_SET = [
    _Look("old_money_weekend", "old-money / heritage", "Old Money Weekend"),
    _Look("streetwear_everyday", "streetwear", "Streetwear Everyday"),
    _Look("rugged_casual_fall", "rugged-casual fall", "Rugged-Casual Fall"),
    _Look("minimalist_smart_casual", "minimalist / clean", "Minimalist Smart Casual"),
]


def _ids(looks):
    return [lk.look_id for lk in looks]


def test_select_looks_leads_with_the_users_taste_lane():
    # A cold user has NO mart_signals, so the engine orders looks by set_coherence alone — an
    # old-money user could lead with Streetwear. Candidate selection prevents that.
    assert _ids(select_looks_for_taste(_LOOK_SET, "old-money prep, tailored ivy, quiet luxury")) == [
        "old_money_weekend"
    ]
    assert _ids(select_looks_for_taste(_LOOK_SET, "streetwear, sneakers, hype")) == ["streetwear_everyday"]
    assert "minimalist_smart_casual" in _ids(select_looks_for_taste(_LOOK_SET, "minimalist, clean lines"))


def test_select_looks_is_normalization_insensitive():
    for phrasing in ("old money", "Old-Money", "old_money classic"):
        assert "old_money_weekend" in _ids(select_looks_for_taste(_LOOK_SET, phrasing)), phrasing


def test_select_looks_falls_back_to_all_when_nothing_matches():
    # An unrecognized taste string must not yield a silently look-less drop.
    assert _ids(select_looks_for_taste(_LOOK_SET, "cyberpunk goblincore")) == _ids(_LOOK_SET)[:MART_LOOK_CANDIDATES]
    assert _ids(select_looks_for_taste(_LOOK_SET, "")) == _ids(_LOOK_SET)[:MART_LOOK_CANDIDATES]
    assert select_looks_for_taste([], "old-money") == []


def test_select_looks_caps_candidates():
    # Every candidate is fully RESOLVED (a SerpAPI sweep per role) before the blend trims to
    # looks_count — so the candidate list bounds real cost + latency.
    many = [_Look(f"casual_{i}", "casual") for i in range(10)]
    assert len(select_looks_for_taste(many, "casual")) == MART_LOOK_CANDIDATES


def test_select_looks_ignores_short_noise_tokens():
    # 1-2 char tokens ("a", "of") must not match everything.
    assert _ids(select_looks_for_taste(_LOOK_SET, "a of in")) == _ids(_LOOK_SET)[:MART_LOOK_CANDIDATES]


def test_select_looks_is_idempotent():
    # CD Pass C: build_blended_feed re-applies this filter, but production's build_mart already
    # narrowed the set once. Re-filtering the SAME taste must be a no-op (matched looks all still
    # match) — otherwise the prod double-application would drift.
    for taste in ("old-money prep", "streetwear hype", "cyberpunk goblincore", ""):
        once = select_looks_for_taste(_LOOK_SET, taste)
        assert _ids(select_looks_for_taste(once, taste)) == _ids(once), taste


# --- the WIRING: build_mart's default path is what actually runs in prod ------------------
def test_build_mart_default_path_narrows_the_look_set_by_taste(monkeypatch):
    import services.mart.harness.looks as looks_mod

    monkeypatch.setattr(looks_mod, "get_look_set", lambda set_id: list(_LOOK_SET))
    mart = build_mart({"gender": "men", "taste_identity": "old-money prep, quiet luxury"})
    assert _ids(mart.looks) == ["old_money_weekend"], "the app door must hand the engine on-taste looks"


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
    assert len(mart.looks) == MART_LOOK_CANDIDATES, "a taste-less profile must not lose looks entirely"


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

    # Today, without tags: no lexical match -> fall back to all -> capped -> right look GONE.
    assert _ids(select_looks_for_taste(_LOOK_SET, anchor, limit=3)) == [
        "old_money_weekend",
        "streetwear_everyday",
        "rugged_casual_fall",
    ]

    # With the resolved tags: the lane match leads and survives the cap.
    assert _ids(select_looks_for_taste(_LOOK_SET, anchor, limit=3, tags=["minimalist", "workwear"])) == [
        "minimalist_smart_casual"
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
    assert _ids(select_looks_for_taste(_LOOK_SET, "streetwear", tags=[])) == ["streetwear_everyday"]
    assert _ids(select_looks_for_taste(_LOOK_SET, "streetwear", tags=["athletic"])) == ["streetwear_everyday"]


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


def test_every_call_site_of_select_looks_for_taste_passes_tags():
    """REGISTRY TEST (CD board id 20), modelled on C3's identity-key registry.

    P-D9 was fixed on one door, self-review found a second, and the acceptance gate ran on a
    third construction path. A hand-maintained list of doors cannot catch the door nobody
    enumerated — so this walks the AST of the whole backend and asserts that EVERY call to
    `select_looks_for_taste` passes `tags`. A fourth caller cannot be added silently; it either
    joins the contract or fails here.

    Enumerated at the time of writing: `mart_factory.build_mart` (REST feed, and only when the
    caller does NOT pass looks explicitly) and `feed_blend.build_blended_feed` (harness, mart_mcp
    blended_feed AND mart_surface, mart_sim, sandbox — every path that hands Mart a look set).
    """
    import ast

    backend = Path(__file__).parent.parent
    skip = {".venv", ".venv311", "__pycache__", "node_modules", "tests"}
    missing, found = [], 0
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
            if name != "select_looks_for_taste":
                continue
            found += 1
            if not any(kw.arg == "tags" for kw in node.keywords):
                missing.append(f"{py.relative_to(backend)}:{node.lineno}")

    assert found >= 2, f"expected at least the two known call sites, found {found}"
    assert not missing, (
        "select_looks_for_taste called without `tags` — a look-selection door that ignores "
        f"resolved taste tags: {missing}"
    )
