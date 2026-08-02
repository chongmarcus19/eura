"""No-repeat windowing + L1 product rotation + terminal excludes (CD #229).

The 8-week durable-rig run (board #227) showed today's exclude-FOREVER no-repeat STARVES the
feed (tail change_rate 1.0->0.0, zero new items). These tests cover the fix:
  - L2: an exact product shown in the last N drops is excluded, then RESURFACES (no catalog burn).
  - L1: a need SLOT persists while its PRODUCT rotates (fresh product, not an empty slot).
  - terminal: liked (-> shelf + lane boost) and gesture-disliked (item, NOT brand) items bypass
    the window and never return.

All offline + deterministic (fake search + completers, with_taste off). Mirrors test_mart_surface.

Run:  cd backend && pytest tests/test_norepeat_window.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.feed import _rotate_picks
from services.mart.harness.mart import Mart
from services.mart.harness.mart_sim import run_sim

# --------------------------------------------------------------------------- #
# fakes
# --------------------------------------------------------------------------- #


def _const(content: str):
    async def fn(prompt: str) -> str:
        return content

    return fn


def _raw(title, source, brand=None):
    return {
        "product_id": f"{title}@{source}",
        "title": title,
        "brand": brand or title.split()[0],
        "price": "$80.00",
        "currency": "USD",
        "image_url": "",
        "product_url": f"https://{source}/{title}",
        "source": source,
        "extensions": [],
    }


def _search_n(n: int):
    """A need's search returns `n` distinct candidates (title 'q k', source 'bk.com') so L1
    rotation has somewhere to go. Honors start/max_results like the real seam."""

    def fn(query, brands, max_results, start, max_price=None):
        cands = [_raw(f"{query} {k}", f"b{k}.com") for k in range(n)]
        start = start or 0
        return cands[start : start + max_results] if max_results else cands[start:]

    return fn


_ONE_NEED = json.dumps([{"category": "chinos", "query": "chino", "intent": "open", "origin": "gap", "rationale": "x"}])
_TWO_NEEDS = json.dumps(
    [
        {"category": "chinos", "query": "chino", "intent": "open", "origin": "gap", "rationale": "x"},
        {"category": "knitwear", "query": "sweater", "intent": "open", "origin": "affinity", "rationale": "x"},
    ]
)

_PROFILE = {"gender": "men", "taste_identity": "rugged-casual menswear", "preferences": [], "owns": []}


def _mart(*, window=2, candidates=5, needs=_ONE_NEED, standalone_count=3, **kw):
    return Mart(
        dict(_PROFILE),
        looks=[],
        config="raw_serpapi",
        with_taste=False,
        grade_looks=False,
        resolve_links=False,
        use_vision=False,
        standalone_count=standalone_count,
        no_repeat_window=window,
        search_fn=_search_n(candidates),
        need_completer=_const(needs),
        feedback_completer=_const(json.dumps({})),
        **kw,
    )


def _ids(feed):
    return [
        (e.get("title", "").lower(), e.get("source", "").lower())
        for e in (feed or {}).get("feed", [])
        if e.get("type") != "look"
    ]


def _first(feed):
    ids = _ids(feed)
    return ids[0] if ids else None


# --------------------------------------------------------------------------- #
# _rotate_picks — the pure L1 rotation / soft-demote unit
# --------------------------------------------------------------------------- #


def test_rotate_picks_top_when_nothing_excluded():
    prods = [_raw("A", "sa", "X"), _raw("B", "sb", "Y")]
    picks, _ = _rotate_picks(prods, 1, set(), set())
    assert picks[0]["title"] == "A"  # byte-identical to products[:1]


def test_rotate_picks_skips_excluded_product():
    prods = [_raw("A", "sa", "X"), _raw("B", "sb", "Y")]
    got, _ = _rotate_picks(prods, 1, {("a", "sa")}, set())
    assert got[0]["title"] == "B"  # top pick windowed out -> rotate to the next candidate


def test_rotate_picks_soft_demotes_prior_brand():
    prods = [_raw("A", "sa", "X"), _raw("B", "sb", "Y")]
    # brand X filled this need last drop -> prefer the fresh-brand alternative (soft, not exclusion)
    picks, _ = _rotate_picks(prods, 1, set(), {"x"})
    assert picks[0]["title"] == "B"


def test_rotate_picks_soft_demote_keeps_only_option():
    prods = [_raw("A", "sa", "X")]  # X is the ONLY on-taste option -> it still wins (soft, not a kill)
    picks, _ = _rotate_picks(prods, 1, set(), {"x"})
    assert picks[0]["title"] == "A"


def test_rotate_picks_all_excluded_yields_empty_no_windowed_repeat():
    prods = [_raw("A", "sa", "X"), _raw("B", "sb", "Y")]
    picks, _ = _rotate_picks(prods, 1, {("a", "sa"), ("b", "sb")}, set())
    assert picks == []


# R3 Pass C (C1) — the rotation stats, the Problem 12 acceptance instrument.
def test_rotate_picks_reports_pool_depth_and_exclusion():
    prods = [_raw("A", "sa", "X"), _raw("B", "sb", "Y"), _raw("C", "sc", "Z")]
    _, stats = _rotate_picks(prods, 1, {("a", "sa")}, set())
    # `considered` is the pool rotation actually had; `excluded` is what the window took from it.
    assert stats == {"considered": 3, "excluded": 1}


def test_rotate_picks_stats_on_empty_pool():
    _, stats = _rotate_picks([], 1, set(), set())
    assert stats == {"considered": 0, "excluded": 0}


def test_rotate_picks_demote_keys_param_is_inert_in_c1():
    # C5 fills this; C1 only lands the signature so the two commits aren't two signature breaks.
    prods = [_raw("A", "sa", "X"), _raw("B", "sb", "Y")]
    with_arg, _ = _rotate_picks(prods, 2, set(), set(), {("x", "tee")})
    without, _ = _rotate_picks(prods, 2, set(), set())
    assert [p["title"] for p in with_arg] == [p["title"] for p in without] == ["A", "B"]


# --------------------------------------------------------------------------- #
# exclusion_set — the L2 window + terminal
# --------------------------------------------------------------------------- #


def test_exclusion_set_windows_last_n_drops_only():
    m = _mart(window=2)
    m.drops_shown = [[["a", "s"]], [["b", "s"]], [["c", "s"]]]
    # window=2 -> only the last two drops are excluded; the oldest ('a') resurfaces.
    assert m.exclusion_set() == {("b", "s"), ("c", "s")}


def test_exclusion_set_window_zero_excludes_no_neutral():
    m = _mart(window=0)
    m.drops_shown = [[["a", "s"]], [["b", "s"]]]
    assert m.exclusion_set() == set()  # neutral window off


def test_exclusion_set_terminal_always_applies():
    m = _mart(window=0)  # even with the neutral window off, terminal excludes hold
    m.saved_collection = [{"title": "Liked", "source": "ls.com"}]
    m.disliked_items = [["disliked", "ds.com"]]
    excl = m.exclusion_set()
    assert ("liked", "ls.com") in excl and ("disliked", "ds.com") in excl


# --------------------------------------------------------------------------- #
# rotation + resurface across real drops (Mart integration)
# --------------------------------------------------------------------------- #


def test_need_slot_persists_while_product_rotates():
    async def go():
        m = _mart(window=2, candidates=5)
        seen = []
        await m.ensure_feed()  # drop 0
        seen.append(_first(m.feed))
        for _ in range(2):
            await m.commit_drop()
            seen.append(_first(m.feed))
        return seen

    seen = asyncio.run(go())
    # the SAME need slot is filled every drop (never empty) with a DIFFERENT product each time.
    assert all(s is not None for s in seen)
    assert len(set(seen)) == 3  # 3 distinct products for one stable need = rotation, not churn


def test_window_resurfaces_product_after_n_drops():
    async def go():
        m = _mart(window=2, candidates=5)
        seen = []
        await m.ensure_feed()
        seen.append(_first(m.feed))
        for _ in range(3):
            await m.commit_drop()
            seen.append(_first(m.feed))
        return seen

    seen = asyncio.run(go())
    # window=2: the drop-0 product is excluded at drops 1 & 2, then eligible again at drop 3.
    assert seen[3] == seen[0] and seen[1] != seen[0] and seen[2] != seen[0]


# REMOVED 2026-07-21: test_window_zero_allows_exact_repeat.
#
# It asserted that at `window=0` the top pick repeats exactly. That stopped being true — the
# pick also moves via the prior-drop BRAND soft-demote, which is deliberately independent of
# `no_repeat_window`. (It only ever passed because `_search_n`'s candidates shared a brand by
# accident: `_raw` derives brand from the title's first word, so all five read "mens". Since
# b7b610c the feed runs the retailer-as-brand resolver, which finds no brand in "mens chino 0"
# and falls back to the source domain — handing every candidate its own.)
#
# Deleted rather than repaired because it pinned `no_repeat_window=0`, which nothing ships:
# NO_REPEAT_WINDOW is 2 and only the sim rig (`mart_sim`, `no_repeat=False`) ever passes 0. Both
# halves it would have covered are already tested at settings that DO ship — the window by
# test_window_resurfaces_product_after_n_drops, the soft-demote directly by
# test_rotate_picks_soft_demotes_prior_brand / _soft_demote_keeps_only_option above.


# --------------------------------------------------------------------------- #
# terminal signals — like (boost + removal), dislike (item, not brand)
# --------------------------------------------------------------------------- #


def test_like_boosts_lane_and_removes_item_from_feed():
    async def go():
        m = _mart(window=2, candidates=5)
        await m.ensure_feed()
        liked = _first(m.feed)
        await m.apply_signal("positive", {"title": liked[0]})  # like the shown card
        boosted, saved, excl = bool(m.toward), bool(m.saved_collection), liked in m.exclusion_set()
        await m.commit_drop()
        return liked, boosted, saved, excl, _ids(m.feed)

    liked, boosted, saved, excl, after = asyncio.run(go())
    assert boosted  # CD #229 cross-cut (2): the like BOOSTS the lane...
    assert saved  # ...saves it to the shelf...
    assert excl and liked not in after  # ...and REMOVES it from the feed churn (both halves)


def test_dislike_excludes_exact_item_never_the_brand():
    async def go():
        m = _mart(window=2, candidates=5)
        await m.ensure_feed()
        disliked = _first(m.feed)
        await m.apply_signal("negative", {"title": disliked[0]})
        state = (bool(m.disliked_items), bool(m.hard_rejections), disliked in m.exclusion_set())
        await m.commit_drop()
        return disliked, state, _ids(m.feed)

    disliked, (has_disliked, has_reject, excl), after = asyncio.run(go())
    assert has_disliked and excl and disliked not in after  # the exact item is terminally gone
    assert not has_reject  # CD #229 D3: the brand is untouched


# --------------------------------------------------------------------------- #
# snapshot round-trip + the anti-starvation headline
# --------------------------------------------------------------------------- #


def test_snapshot_roundtrips_window_state():
    m = _mart()
    m.drops_shown = [[["a", "s"]], [["b", "s2"]]]
    m.disliked_items = [["d", "ds"]]
    snap = m.snapshot()
    m2 = _mart(state=snap["ledger"])
    assert m2.drops_shown == [[["a", "s"]], [["b", "s2"]]]
    assert m2.disliked_items == [["d", "ds"]]


def test_no_tail_starvation_over_empty_weeks():
    # The board-#227 finding: exclude-forever + no new signal FREEZES the tail. With an N-week
    # window the same finite pool (3 candidates/need) keeps rotating -> every drop surfaces a new
    # item, including the tail weeks where the old behavior went to zero.
    res = asyncio.run(
        run_sim(
            dict(_PROFILE),
            [[], [], [], [], []],  # 5 pure-drop weeks, no new signal
            looks=[],
            standalone_count=2,
            config="raw_serpapi",
            with_taste=False,
            grade_looks=False,
            no_repeat_window=2,
            search_fn=_search_n(3),  # a SMALL pool: exclude-forever would starve by week 3
            need_completer=_const(_TWO_NEEDS),
            feedback_completer=_const(json.dumps({})),
        )
    )
    # every week (incl. the tail) still surfaces new items — no freeze.
    assert all(w["delta"]["new"] >= 1 for w in res["weeks"])
    assert res["summary"]["change_rate_trend"][-1] > 0  # tail did NOT go to zero
