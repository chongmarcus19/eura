"""R3 Pass E — the continuous signal model (Steps 0-3).

WHAT THESE PIN, and why each is here rather than being obvious:

The silent-failure surface. A score written under one key and read under another is not an error
anywhere — it is a miss, and a miss is indistinguishable from "no signal". That is the defect class
Passes C, D and E have now hit five times, so the write/read key symmetry is pinned directly rather
than inferred from a behavioural test that would pass for the wrong reason.

The arithmetic. Elimination-by-assignment and the +3 escape budget are the two numbers the whole
reversibility argument rests on ("a hard block is a latch; this is a threshold on a live value").
If the floor and the threshold drift together the model silently becomes either irreversible or
un-eliminable, and neither shows up as a failure anywhere else.

The degeneracy guarantee. A caller with no scores must sort byte-identically to before. That is
what makes this shippable against the frozen A/B configs and every non-Mart caller, and it is the
only reason the blast radius is bounded to signalled users.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph import brand_slug
from services.mart.harness import engine as eng
from services.mart.harness.mart import (
    ACCUM_FLOOR_BRAND,
    SCORE_DROP_AT,
    SCORE_FLOOR,
    SCORE_STRONG,
    W_BRAND_DISLIKE,
    W_DIRECTION,
    W_ELIMINATION,
    W_GESTURE,
    W_INTEREST,
    W_SOFT,
    Mart,
    _clean_scores,
    _score_targets,
)


@pytest.fixture(autouse=True)
def _decay_live(monkeypatch):
    """Pin decay LIVE for this module, regardless of the developer's environment.

    `EURA_MART_DISABLE_SCORE_DECAY` is set in `backend/.env` for the R3 validation run, and the
    tests below assert the decay CURVE — so without this they fail on the machine running the
    validation and pass in CI, which has no `.env`. A local-red / CI-green split is the exact
    divergence this repo keeps getting bitten by, and it is worse than either colour alone because
    it teaches people to ignore local failures.

    The rule underneath it: a test OF a mechanism must not read the ambient switch FOR that
    mechanism. Same precedent as `test_reasoner_readpath` monkeypatching `OFFLINE_DISABLE_DECAY`.
    The one test that asserts the pin WORKS sets it True itself, on top of this.
    """
    import utils.config as config

    monkeypatch.setattr(config, "EURA_MART_DISABLE_SCORE_DECAY", False)


def _mart(**profile) -> Mart:
    base = {"gender": "men"}
    base.update(profile)
    return Mart(base, looks=[])


# --------------------------------------------------------------------------- #
# Step 0 — the slug resolver
# --------------------------------------------------------------------------- #


def test_brand_slug_folds_spellings_and_rejects_off_graph():
    assert brand_slug("Taylor Stitch") == "taylor_stitch"
    assert brand_slug("TAYLOR  STITCH") == "taylor_stitch"
    assert brand_slug("taylor_stitch") == "taylor_stitch"
    # Off-graph returns "" — NOT the raw string. Keying a score on a retailer name or on the
    # leading-proper-token guess ("Waxed", "Bridger") would attach a user's signal to a merchant or
    # to an adjective, which is the retailer-as-brand defect `resolve_brand` exists to close.
    assert brand_slug("Huckberry") == ""
    assert brand_slug("Waxed") == ""
    assert brand_slug("") == ""
    assert brand_slug(None) == ""


def test_a_brand_the_graph_does_not_know_resolves_to_nothing():
    """A spoken positive on an unauthored brand is droppable, which is why the drop warns.

    R3 Pass G: this used to name Alex Mill, which shipped in the 20-brand local Shopify index with
    no graph record — E14's live instance of the gap. Marcus has since authored that row, closing
    it, and the test went red without the BEHAVIOUR changing. The subject here is "a brand the
    graph does not know", so it must not name a real brand: every real brand is one authoring
    decision away from invalidating the test, and the failure looks like a regression when it is a
    fix landing.
    """
    assert brand_slug("Nonesuch Supply Co") == ""


# --------------------------------------------------------------------------- #
# Step 1 — routing, magnitude, persistence
# --------------------------------------------------------------------------- #


def test_score_targets_routes_brand_before_tag_and_lane_fans_out():
    assert _score_targets("Taylor Stitch") == [("brand", "taylor_stitch")]
    # A lane term reaches EVERY tag it resolves to — that is what makes it a lane signal.
    assert _score_targets("rugged workwear") == [("tag", "outdoor"), ("tag", "workwear")]
    # Neither -> [] -> the caller keeps it as prompt-only text rather than losing it.
    assert _score_targets("nothing flashy") == []


def test_write_and_read_use_the_same_key():
    """The silent-failure case. A display-cased write must be readable by a slug-keyed read."""
    m = _mart()
    m._score("Taylor Stitch", W_GESTURE)
    assert m.score_for("brand", "taylor_stitch") == W_GESTURE
    assert "taylor_stitch" in m.mart_scores()["brand"]
    assert "Taylor Stitch" not in m.mart_scores()["brand"]


def test_scores_accumulate_and_positives_offset_negatives():
    m = _mart()
    for _ in range(3):
        m._score("Taylor Stitch", -W_GESTURE)
    assert m.score_for("brand", "taylor_stitch") == -3.0
    m._score("Taylor Stitch", W_SOFT)  # "actually I like them" — same target, opposite direction
    assert m.score_for("brand", "taylor_stitch") == 0.0


def test_elimination_assigns_and_costs_exactly_three_to_escape():
    """The reversibility budget. Assignment (not addition) makes ten-likes-immunity structurally
    impossible; the floor-to-threshold gap makes a stray tap unable to undo an explicit never."""
    m = _mart()
    for _ in range(14):  # deep accumulated dislike, well past the floor...
        m._score("Red Wing", -W_GESTURE)
    # ...clamps, does not run away.
    #
    # R5 PASS E (36a) — THIS PIN'S PROPERTY WAS DELIBERATELY REVERSED FOR THE BRAND CHANNEL, and it
    # is updated rather than weakened. It used to assert ACCUM_FLOOR (-7) and "taps alone never
    # cross the door". Marcus, board id 59: "A user who dislikes a brand four times has given a
    # clearer signal than someone who checked a box once at onboarding. The current system weights
    # the onboarding checkbox at more than double. That is backwards."
    #
    # So on BRAND, accumulation may now reach removal. The clamp is ACCUM_FLOOR_BRAND (SCORE_FLOOR),
    # kept in place rather than deleted so `_score`'s MONOTONIC guarantee survives — see below.
    # The lane rule is untouched and is asserted on the tag channel in test_r3_validation_guards.
    assert m.score_for("brand", "red_wing") == ACCUM_FLOOR_BRAND
    assert m.score_for("brand", "red_wing") <= SCORE_DROP_AT, "36a: taps alone now DO cross the door"

    # MONOTONIC, unchanged and still load-bearing: a further negative on a floored score must not
    # lift it. This is why the brand clamp is set to SCORE_FLOOR rather than removed outright.
    m._score("Red Wing", -W_GESTURE)
    assert m.score_for("brand", "red_wing") == ACCUM_FLOOR_BRAND

    m._score("Red Wing", W_ELIMINATION, assign=True)
    assert m.score_for("brand", "red_wing") == SCORE_FLOOR

    # THE REVERSAL, unchanged in mechanism and now MORE load-bearing than when it was written: with
    # brand decay off (36d), a positive is the ONLY way back where time used to be a second path.
    # Three card likes clear -10 to -7 — symmetrical in COUNT with the three dislikes that remove a
    # brand at -2.7 each, asymmetrical in WEIGHT, and that asymmetry is deliberate (board id 66,
    # ruling 2b): a user saying "I want them back" is a stronger signal than a tap.
    m._score("Red Wing", W_GESTURE)
    assert m.score_for("brand", "red_wing") <= SCORE_DROP_AT, "one stray tap must not un-eliminate"
    m._score("Red Wing", W_GESTURE)
    m._score("Red Wing", W_GESTURE)
    assert m.score_for("brand", "red_wing") > SCORE_DROP_AT, "a net +3 must restore it"


def test_declared_rejections_seed_at_elimination_but_never_overwrite_a_correction():
    """The seed runs on EVERY construction, after load_state. An unconditional assign re-stamps -10
    on every session open and silently wipes any correction the user has since made — declare
    "trendy" at onboarding, say "actually, more trendy" twice, reopen the app, and the ledger is
    back at -10 as if they had never spoken. That breaks §1's "no signal is irreversible" through
    the back door: the countervailing signal lands, persists, and is then overwritten."""
    m = _mart(rejections=["trendy"])
    assert m.score_for("tag", "fashion-forward") == W_ELIMINATION
    m._seed_declared_rejections()  # idempotent on an untouched ledger
    assert m.score_for("tag", "fashion-forward") == W_ELIMINATION

    m._score("trendy", W_SOFT)
    m._score("trendy", W_SOFT)
    corrected = m.score_for("tag", "fashion-forward")
    assert corrected == W_ELIMINATION + 2 * W_SOFT

    reloaded = Mart({"gender": "men", "rejections": ["trendy"]}, looks=[], state=m.snapshot()["ledger"])
    assert reloaded.score_for("tag", "fashion-forward") == corrected, "the seed overwrote a correction"
    # A user who has never touched the term is still seeded from drop zero.
    assert _mart(rejections=["trendy"]).score_for("tag", "fashion-forward") == W_ELIMINATION


def test_off_graph_brand_write_is_logged_not_silent(caplog):
    # Synthetic brand, same reason as `test_a_brand_the_graph_does_not_know_resolves_to_nothing`:
    # E9's contract is about brands the graph does not carry, not about any particular brand.
    m = _mart()
    with caplog.at_level("WARNING"):
        assert m._score("Nonesuch Supply Co", W_SOFT) == []
    assert "Nonesuch Supply Co" in caplog.text and "dropped" in caplog.text


def test_clean_scores_preserves_floats_where_clean_bucket_would_truncate():
    """`_clean_bucket` coerces with int(v). Routing a score through it would turn +0.5 into 0 and a
    passive-interest signal would vanish on the first reload while looking like it never landed."""
    out = _clean_scores({"taylor_stitch": {"score": 0.5, "ts": "2026-08-04T00:00:00+00:00"}})
    assert out["taylor_stitch"]["score"] == 0.5
    # Colliding keys sum and keep the LATEST timestamp (the freshest signal resets decay).
    out = _clean_scores({"a": {"score": 1.5, "ts": "2026-01-01"}, "A": {"score": 1.0, "ts": "2026-06-01"}})
    assert out["a"]["score"] == 2.5 and out["a"]["ts"] == "2026-06-01"
    # Garbage never reaches the ledger, and the floor is enforced on READ as well as write —
    # load_state is an external-input boundary and must defend itself whatever wrote the row.
    assert _clean_scores({"x": {"score": "nonsense"}}) == {}
    assert _clean_scores({"x": {"score": -999}})["x"]["score"] == SCORE_FLOOR


def test_scores_round_trip_through_snapshot_and_load_state():
    m = _mart()
    m._score("Taylor Stitch", 2.5)
    m._score("rugged workwear", -W_SOFT)
    m2 = Mart({"gender": "men"}, looks=[], state=m.snapshot()["ledger"])
    assert m2.score_for("brand", "taylor_stitch") == 2.5
    assert m2.score_for("tag", "workwear") == -W_SOFT


def test_legacy_integer_ledger_migrates_without_a_migration_script():
    """A blob written before Pass E has no score keys. It must hydrate, not raise, and the derived
    scores must carry NO timestamp — stamping `now` would tell the decay pass that a signal from six
    months ago was expressed today."""
    legacy = {"toward": {"Taylor Stitch": 2}, "away": {"rugged workwear": 1}, "hard_rejections": ["Red Wing"]}
    m = Mart({"gender": "men"}, looks=[], state=legacy)
    assert m.score_for("brand", "taylor_stitch") == 2 * W_GESTURE
    assert m.score_for("tag", "workwear") == -W_GESTURE
    assert m.score_for("brand", "red_wing") == W_ELIMINATION
    assert all(v["ts"] is None for v in m.brand_scores.values())


def test_mart_signals_key_roster_is_unchanged():
    """Scores travel as their OWN channel. Ten files pin this four-key list contract, and the
    look-path guard asserts `set(mart_signals) <= SIGNAL_KEYS` — widening it here would break both
    for no gain, because a target->float map is a different shape, not a fifth bucket."""
    m = _mart(rejections=["trendy"])
    assert set(m.mart_signals()) == {"toward", "away", "drop", "drop_exact"}
    assert set(m.mart_scores()) == {"brand", "tag"}
    assert "mart_scores" in m.effective_profile()


# --------------------------------------------------------------------------- #
# Step 1 — gesture semantics
# --------------------------------------------------------------------------- #


def _feed_with(brand: str, title: str = "Waxed Trucker Jacket") -> dict:
    return {"feed": [{"type": "item", "brand": brand, "title": title, "source": "filson.com"}], "size": 1}


def test_card_dislike_writes_a_brand_score_but_never_the_legacy_away_bucket():
    """CD §7/§9: the dislike now writes -1 to the BRAND score. D3 survives because D3 forbids a
    brand-level BLOCK — one tap is -1 against a -8 threshold. The integer `away` bucket stays
    untouched: there a single tap would promote to a hard AVOID prompt line at PROMOTE_THRESHOLD=2."""
    m = _mart()
    m.feed, m.dirty = _feed_with("Filson"), False
    asyncio.run(m.apply_signal("negative", {"title": "Waxed Trucker Jacket", "source": "filson.com"}))
    assert m.score_for("brand", "filson") == -W_BRAND_DISLIKE  # R5 Pass E (36d)
    assert m.away == {}, "a card dislike must not reach the legacy away bucket"
    assert m.disliked_items, "the exact-item exclusion is the other half and must still land"


def test_three_card_likes_are_a_preference_not_a_sweep():
    """Marcus, board id 10: three taps must NOT reach tier +2. At the old 3.0 boundary they did, and
    tier +2 means "wins the top slot of every need it enters" — measured, 3-4 of 7 feed slots off
    three taps. Five likes, or one spoken strong preference, is what the top tier costs now.

    THREE DISTINCT CARDS, ONE BRAND — which is what this test has always been about ("three likes
    on one brand is a soft preference expressed through action", `apply_signal`). It used to like
    the SAME card three times, a state production cannot reach: the first like puts the item on the
    saved shelf, and `_terminal_excludes` reads that shelf to bar it from every later drop, so it
    can never come back to be liked again. The only thing that ever produced a repeat was the
    double-count bug the repeat guard now closes, so the old form measured the defect. The
    arithmetic it pins — 3 x W_GESTURE, tier 1, short of SCORE_STRONG — is unchanged."""
    m = _mart()
    for title in ("Waxed Trucker Jacket", "Mackinaw Cruiser", "Tin Cloth Vest"):
        m.feed, m.dirty = _feed_with("Filson", title), False
        asyncio.run(m.apply_signal("positive", {"title": title, "source": "filson.com"}))
    assert m.score_for("brand", "filson") == 3 * W_GESTURE
    assert m.score_for("brand", "filson") < SCORE_STRONG
    assert eng._taste_tier(m.score_for("brand", "filson")) == 1
    # Five reaches it; so does one spoken strong preference on its own.
    assert eng._taste_tier(5 * W_GESTURE) == 2
    assert eng._taste_tier(W_DIRECTION) == 2


# --- the repeat guard (board id 5 P0) ------------------------------------------------------
#
# `MartScreen.reactionsByProductId` is plain `useState`, so an app restart re-opened every card
# and a second tap landed a second weight. The terminal sets were already idempotent; the SCORE
# writes were not.


def test_a_repeated_like_does_not_move_the_ledger_twice():
    m = _mart()
    m.feed, m.dirty = _feed_with("Filson"), False
    ref = {"title": "Waxed Trucker Jacket", "source": "filson.com"}
    first = asyncio.run(m.apply_signal("positive", ref))
    m.dirty = False
    second = asyncio.run(m.apply_signal("positive", ref))

    assert m.score_for("brand", "filson") == W_GESTURE, "the second like must write nothing"
    assert m.toward.get("Filson") == 1
    assert len(m.saved_collection) == 1
    # The user tapped save and the item IS saved — reporting a failure would be a lie.
    assert second["reply"] == first["reply"]
    assert not second.get("unresolved")
    assert second.get("repeat") is True and "repeat" not in first
    assert not m.dirty, "a repeat changed nothing, so it must not arm a rebuild"


def test_a_repeated_dislike_does_not_move_the_ledger_twice():
    m = _mart()
    m.feed, m.dirty = _feed_with("Filson"), False
    ref = {"title": "Waxed Trucker Jacket", "source": "filson.com"}
    first = asyncio.run(m.apply_signal("negative", ref))
    m.dirty = False
    second = asyncio.run(m.apply_signal("negative", ref))

    assert m.score_for("brand", "filson") == -W_BRAND_DISLIKE, "the second dislike must write nothing"
    assert m.disliked_items == [["waxed trucker jacket", "filson.com"]]
    assert second["reply"] == first["reply"]
    assert not second.get("unresolved")
    assert second.get("repeat") is True and "repeat" not in first
    assert not m.dirty


def test_the_guard_keys_each_terminal_set_with_its_own_key():
    """A like and a dislike are separate kinds against separate sets — liking a card must not make
    a later dislike of it look like a repeat (that is a mind-change, and reversing it is undo)."""
    m = _mart()
    m.feed, m.dirty = _feed_with("Filson"), False
    ref = {"title": "Waxed Trucker Jacket", "source": "filson.com"}
    asyncio.run(m.apply_signal("positive", ref))
    turn = asyncio.run(m.apply_signal("negative", ref))
    assert not turn.get("repeat")
    assert m.disliked_items, "the dislike still landed"


def test_interest_writes_half_weight_to_the_category_not_the_brand():
    """CD ruled '+0.5 on brand'; this holds the CATEGORY target because routing it to brand would
    silently reverse CD #207 P1-B ('a tap signals the GARMENT CATEGORY, not the retailer'), which is
    still live policy. Contested back to CD — if brand was intended, P1-B must be superseded by name.
    Pinned so the reversal cannot happen by accident."""
    m = _mart()
    m.feed = {"feed": [{"type": "item", "brand": "Filson", "title": "Waxed Trucker Jacket", "category": "outerwear"}]}
    m.dirty = False
    asyncio.run(m.apply_signal("interest", {"title": "Waxed Trucker Jacket"}))
    assert m.interest.get("outerwear") == 1
    assert m.score_for("brand", "filson") == 0.0, "interest must not write the retailer"
    assert W_INTEREST == 0.5


# --------------------------------------------------------------------------- #
# Step 2 — the bucketed sort
# --------------------------------------------------------------------------- #


def test_taste_tier_buckets_and_keeps_ties_alive():
    assert eng._taste_tier(0.0) == 0
    assert eng._taste_tier(0.5) == 1
    assert eng._taste_tier(3.0) == 1  # three card taps: a preference, not the top tier
    assert eng._taste_tier(5.0) == 2
    # The whole reason for bucketing: +9 and +5 must LAND IN THE SAME TIER so the sort still ties
    # and SerpAPI relevance (`i`) can arbitrate. A raw float makes axes 3-5 dead code.
    assert eng._taste_tier(9.0) == eng._taste_tier(5.0)
    assert eng._taste_tier(-1.0) == -1
    assert eng._taste_tier(-5.0) == -2
    # With no score at all it falls back to the shipped ±1 ternary, clamped.
    assert eng._taste_tier(0.0, fallback=1) == 1
    assert eng._taste_tier(0.0, fallback=-1) == -1


def test_lane_contribution_is_max_magnitude_not_sum():
    """Brands carry 2.42 taste directions on average. Summing would rank on BREADTH — a brand
    matching three of the user's tags outscoring one matching a single tag, three-to-one, for the
    same signal. That is the tag-mass defect `lane_purity` exists to fix; it must not come back."""
    dirs = {"workwear", "outdoor", "classic"}
    tags = {"workwear": -5.0, "outdoor": -5.0, "classic": -5.0}
    assert eng._candidate_score({}, dirs, {}, tags) == -5.0
    # Max-MAGNITUDE, so a strong negative is not masked by a weak positive.
    assert eng._candidate_score({}, dirs, {}, {"workwear": -5.0, "classic": 1.0}) == -5.0


def test_score_boundaries_agree_with_the_ledger():
    """Two modules hold these numbers. The paired-implementation shape this pass keeps finding is a
    second definition that drifts, so pin them against each other rather than trusting comments."""
    assert eng._SCORE_DROP_AT == SCORE_DROP_AT
    assert eng._TIER_STRONG == SCORE_STRONG == 5.0


def test_sort_is_unchanged_when_no_scores_are_present():
    """The degeneracy guarantee — what bounds the blast radius to signalled users and keeps the
    frozen A/B arms comparable."""
    from services.mart.harness.specs import ProductSpec

    def _p(pid, brand, source):
        return eng.Product(
            product_id=pid,
            title=f"{brand} Jacket",
            brand=brand,
            raw_price="$100",
            price_amount=100.0,
            price_currency="USD",
            image_url="",
            product_url=f"https://{source}/x",
            source=source,
            domain=source,
        )

    products = [_p("a", "Filson", "filson.com"), _p("b", "Generic", "randomshop.com")]
    spec = ProductSpec(spec_id="s0", query="jacket", intent="vouched", user_context={"gender": "men"})
    out = eng._apply_taste_sourcing(list(products), spec, eng._safe_graph())
    assert [p.product_id for p in out] == ["a", "b"], "graph-first ordering must be preserved"
    assert all(p.taste_tier == 0 for p in out)


def test_a_deeply_negative_in_graph_brand_now_sinks_below_off_graph():
    """The measured defect this whole change exists to fix: with `not in_graph` as axis 1, a curated
    brand the user asked to see less of still beat every off-graph candidate, so the demote could
    not sink it. Observed live on Marcus — Filson and Taylor Stitch kept shipping post-pivot."""
    from services.mart.harness.specs import ProductSpec

    def _p(pid, brand, source):
        return eng.Product(
            product_id=pid,
            title=f"{brand} Jacket",
            brand=brand,
            raw_price="$100",
            price_amount=100.0,
            price_currency="USD",
            image_url="",
            product_url=f"https://{source}/x",
            source=source,
            domain=source,
        )

    products = [_p("filson", "Filson", "filson.com"), _p("other", "Generic", "randomshop.com")]
    spec = ProductSpec(
        spec_id="s0",
        query="jacket",
        intent="vouched",
        user_context={"gender": "men", "mart_scores": {"brand": {"filson": -5.0}, "tag": {}}},
    )
    out = eng._apply_taste_sourcing(list(products), spec, eng._safe_graph())
    assert [p.product_id for p in out] == ["other", "filson"]


def test_eliminated_brand_is_dropped_and_ships_short_rather_than_re_admitting():
    from services.mart.harness.specs import ProductSpec

    def _p(pid, brand, source):
        return eng.Product(
            product_id=pid,
            title=f"{brand} Boot",
            brand=brand,
            raw_price="$100",
            price_amount=100.0,
            price_currency="USD",
            image_url="",
            product_url=f"https://{source}/x",
            source=source,
            domain=source,
        )

    counters: dict = {}
    spec = ProductSpec(
        spec_id="s0",
        query="boots",
        intent="vouched",
        user_context={"gender": "men", "mart_scores": {"brand": {"red_wing": -10.0}, "tag": {}}},
    )
    out = eng._apply_taste_sourcing([_p("rw", "Red Wing", "redwing.com")], spec, eng._safe_graph(), counters=counters)
    assert out == [], "M1: an elimination that empties a need ships short, it does not re-admit"
    assert counters["taste_sourcing"]["eliminated_brands"] == ["red_wing"]
    assert counters["taste_sourcing"]["floor_fired"] is True


def test_a_tag_at_the_elimination_level_demotes_but_never_drops():
    """Scoped to BRAND targets only. `trendy` resolves to `fashion-forward`, and enforcing that tag
    as a drop cut Todd Snyder, Our Legacy, A.P.C. and Acne Studios from a quality-first persona."""
    from services.mart.harness.specs import ProductSpec

    p = eng.Product(
        product_id="ts",
        title="Todd Snyder Jacket",
        brand="Todd Snyder",
        raw_price="$100",
        price_amount=100.0,
        price_currency="USD",
        image_url="",
        product_url="https://toddsnyder.com/x",
        source="toddsnyder.com",
        domain="toddsnyder.com",
    )
    spec = ProductSpec(
        spec_id="s0",
        query="jacket",
        intent="vouched",
        user_context={"gender": "men", "mart_scores": {"brand": {}, "tag": {"fashion-forward": -10.0}}},
    )
    out = eng._apply_taste_sourcing([p], spec, eng._safe_graph())
    assert len(out) == 1, "a lane signal demotes; only a named brand is unambiguous enough to drop"


# --------------------------------------------------------------------------- #
# Step 3 — the rotation exemption and the lane gate
# --------------------------------------------------------------------------- #


def test_strong_brand_survives_the_prior_drop_rotation_demote():
    """Without this the score model is capped at alternating drops however large the score gets:
    `_prior_drop_brands` is feed-wide and its boolean outranks everything the engine sorted."""
    from services.mart.harness.feed import _rotate_picks

    strong = {"brand": "Filson", "title": "Waxed Jacket", "source": "filson.com", "taste_tier": 2}
    fresh = {"brand": "Generic", "title": "Other Jacket", "source": "x.com", "taste_tier": 0}
    picks, _ = _rotate_picks([strong, fresh], 2, set(), {"filson"})
    assert picks[0]["brand"] == "Filson", "a strongly-scored brand must not be rotated out"

    weak = {**strong, "taste_tier": 0}
    picks, _ = _rotate_picks([weak, fresh], 2, set(), {"filson"})
    assert picks[0]["brand"] == "Generic", "an unscored prior-drop brand still rotates"


def test_lane_gate_admits_a_positively_scored_off_lane_brand(monkeypatch):
    """CD ruling R-A. The gate runs pre-injection on a different channel from the score ledger, so
    without this it silently overrules an explicit signal: the user says "more Drake's", Drake's is
    classic/prep, their lane is workwear, and the row dies before any rerank can see it."""
    import utils.config as config
    from services.mart.harness.specs import ProductSpec
    from services.shopify import query as q

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    rows = [{"brand": "Drake's"}, {"brand": "Filson"}]
    spec = ProductSpec(
        spec_id="s0",
        query="shirt",
        intent="vouched",
        user_context={"gender": "men", "taste_identity": "rugged workwear", "mart_scores": {"brand": {}, "tag": {}}},
    )
    kept = q._lane_gate(list(rows), spec)
    assert [r["brand"] for r in kept] == ["Filson"], "baseline: the off-lane brand is gated out"

    spec.user_context["mart_scores"] = {"brand": {"drakes": 3.0}, "tag": {}}
    kept = q._lane_gate(list(rows), spec)
    assert {r["brand"] for r in kept} == {"Drake's", "Filson"}, "a positive score must admit it"


# --------------------------------------------------------------------------- #
# Step 4 — the magnitude classifier (flag-gated, pending founder review R-C)
# --------------------------------------------------------------------------- #


def test_the_magnitude_prompt_is_what_ships_now_that_the_flag_is_gone():
    """FLAG-REMOVAL SAFETY NET (R4 Pass C). This used to pin the legacy prompt on the off path.
    `EURA_MART_MAGNITUDE_CLASSIFIER` shipped ON by config default and is now baked in, so the
    assertion is inverted: the classifier prompt must be what `build_feedback_prompt` returns
    unconditionally. If a call site were missed and the flag lookup silently went falsy, the legacy
    prompt would come back and this fails."""
    import utils.config as config
    from services.mart.harness.mart import build_feedback_prompt

    assert not hasattr(config, "EURA_MART_MAGNITUDE_CLASSIFIER"), "flag must be gone, not defaulted"
    p = build_feedback_prompt("less streetwear", feed_brands=["Nike"])
    assert "STEP 1" in p and "strength" in p.lower(), "the magnitude prompt, not the legacy one"
    assert "Nike" in p


def test_strength_maps_to_the_ladder():
    from services.mart.harness.mart import STRENGTH_WEIGHTS, _as_weighted

    assert STRENGTH_WEIGHTS["soft"] == W_SOFT
    assert STRENGTH_WEIGHTS["strong"] == 5.0
    assert STRENGTH_WEIGHTS["eliminate"] == 10.0
    out = _as_weighted([{"term": "Nike", "strength": "eliminate"}], -1.0)
    assert out == {"Nike": -10.0}
    assert _as_weighted([{"term": "old-money", "strength": "strong"}], 1.0) == {"old-money": 5.0}
    # "direction" was the middle tier's first name and is kept as an alias, so a response still
    # carrying it maps to the same weight instead of silently degrading to soft.
    assert _as_weighted([{"term": "old-money", "strength": "direction"}], 1.0) == {"old-money": 5.0}


def test_unknown_or_missing_strength_degrades_to_soft_never_to_eliminate():
    """The failure mode that matters. A model that omits the field, or invents a label, must
    UNDER-react: under-reacting costs one more sentence, removing a brand the user still wanted
    looks like Eura deciding on its own."""
    from services.mart.harness.mart import _as_weighted

    assert _as_weighted(["Nike"], -1.0) == {"Nike": -W_SOFT}  # bare string (legacy shape)
    assert _as_weighted([{"term": "Nike"}], -1.0) == {"Nike": -W_SOFT}  # field absent
    assert _as_weighted([{"term": "Nike", "strength": "nuke"}], -1.0) == {"Nike": -W_SOFT}  # invented


def test_a_positive_can_never_be_an_elimination():
    """Enforced in code as well as stated in the prompt — a prompt rule that is only a prompt rule
    can be broken by one bad generation."""
    from services.mart.harness.mart import _as_weighted

    assert _as_weighted([{"term": "old-money", "strength": "eliminate"}], 1.0) == {"old-money": 5.0}


def test_the_prompt_never_names_the_strength_tier_after_the_sign_axis():
    """Regression pin for a sign inversion this prompt INTRODUCED and the shipped one does not have.

    The middle tier was first called "direction", which collides with the toward/away axis. Asked to
    label "a little less denim would be good" with a strength called `direction`, the model put
    denim in TOWARD — dialling UP the thing the user asked to reduce, stably across runs. The
    shipped prompt gets that sentence right, so it was a regression, caught before it shipped.

    The prompt must decide the LIST before the STRENGTH, and must not reuse a sign word as a tier
    name. Both are pinned here because neither shows up as a failure anywhere else — a sign
    inversion produces a confident, well-formed parse that is exactly backwards."""
    from services.mart.harness.mart import build_feedback_prompt

    p = build_feedback_prompt("a little less denim would be good")
    assert '"direction"' not in p, "a tier named for the sign axis inverts the sign"
    assert p.index("STEP 1") < p.index("STEP 2"), "the list must be decided before the strength"
    assert "a little less denim would be good" in p, "the inverting sentence is pinned as an example"
    assert "HEDGE DOWNGRADES, IT NEVER FLIPS" in p


def test_direction_dials_down_but_elimination_stops_the_brand():
    """The boundary CD asked to be reviewed hardest. A dial-down must leave the lane shipping;
    an elimination must actually cross the drop threshold."""
    m = _mart()
    m._score("Red Wing", -5.0)  # "less rugged workwear" strength=direction
    assert m.score_for("brand", "red_wing") > SCORE_DROP_AT, "a dial-down must not eliminate"
    m2 = _mart()
    m2._score("Red Wing", -10.0, assign=True)  # "no more Red Wing" strength=eliminate
    assert m2.score_for("brand", "red_wing") <= SCORE_DROP_AT


def test_apply_feedback_uses_parsed_strength_and_assigns_on_eliminate():
    async def completer(_prompt: str) -> str:
        return (
            '{"toward": [{"term": "old-money", "strength": "direction"}],'
            ' "away": [{"term": "Red Wing", "strength": "eliminate"},'
            '          {"term": "Taylor Stitch", "strength": "soft"}],'
            ' "target_negative": []}'
        )

    m = Mart({"gender": "men"}, looks=[], feedback_completer=completer)
    m.feed, m.dirty = {"feed": [], "size": 0}, False
    for _ in range(3):  # bank goodwill first — an eliminate must ASSIGN straight through it
        m._score("Red Wing", W_GESTURE)
    asyncio.run(m.apply_feedback("no more Red Wing, less Taylor Stitch, more old-money", regen_now=False))

    assert m.score_for("brand", "red_wing") == W_ELIMINATION, "eliminate assigns, it does not add"
    assert m.score_for("brand", "taylor_stitch") == -W_SOFT
    assert m.score_for("tag", "classic") == 5.0 and m.score_for("tag", "prep") == 5.0


def test_apply_feedback_falls_back_to_soft_on_the_legacy_shape():
    """The flag-off path end to end: bare strings, every term at the soft tier, nothing eliminated."""

    async def completer(_prompt: str) -> str:
        return '{"toward": ["old-money"], "away": ["Red Wing"], "target_negative": []}'

    m = Mart({"gender": "men"}, looks=[], feedback_completer=completer)
    m.feed, m.dirty = {"feed": [], "size": 0}, False
    asyncio.run(m.apply_feedback("less Red Wing, more old-money", regen_now=False))
    assert m.score_for("brand", "red_wing") == -W_SOFT
    assert m.score_for("brand", "red_wing") > SCORE_DROP_AT


# --------------------------------------------------------------------------- #
# Step 5 — decay
# --------------------------------------------------------------------------- #


def _at(days_ago: float):
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 8, 4, tzinfo=timezone.utc)
    return now, {"score": -5.0, "ts": (now - timedelta(days=days_ago)).isoformat()}


def test_decay_halves_on_the_half_life_and_is_monotonic():
    from services.mart.harness.mart import SCORE_HALF_LIFE_DAYS, decay_score

    now, fresh = _at(0)
    assert decay_score(fresh, now=now) == -5.0
    _, half = _at(SCORE_HALF_LIFE_DAYS)
    assert decay_score(half, now=now) == -2.5
    _, quarter = _at(SCORE_HALF_LIFE_DAYS * 2)
    assert decay_score(quarter, now=now) == -1.25
    seq = [abs(decay_score(_at(d)[1], now=now)) for d in (0, 14, 28, 56, 112)]
    assert seq == sorted(seq, reverse=True), "decay must be monotonic non-increasing"


def test_a_faded_score_disappears_rather_than_lingering_as_noise():
    """Without a cutoff a score asymptotes toward zero forever and a six-month-old tap keeps a brand
    fractionally tilted for the life of the account."""
    from services.mart.harness.mart import SCORE_EPSILON, decay_score

    now, old = _at(365)
    assert decay_score(old, now=now) == 0.0
    assert abs(-5.0 * 0.5 ** (365 / 56.0)) < SCORE_EPSILON


def test_a_migrated_legacy_signal_has_no_timestamp_and_does_not_decay():
    """Stamping `now` at migration would tell the decay pass a six-month-old signal was expressed
    today. A null ts reads undecayed, matching how closet/confidence.decay treats a NULL."""
    from services.mart.harness.mart import decay_score

    now, _ = _at(0)
    assert decay_score({"score": -5.0, "ts": None}, now=now) == -5.0


def test_clock_skew_is_clamped_not_amplified():
    """A negative elapsed time through an exponential would GROW the score."""
    from services.mart.harness.mart import decay_score

    now, future = _at(-30)
    assert decay_score(future, now=now) == -5.0


def test_decay_is_read_time_and_never_mutates_the_ledger():
    """There is no background job infrastructure, and mutating on rebuild would compound — two
    rebuilds in one session would decay twice for zero elapsed time."""
    m = _mart()
    m._score("Taylor Stitch", -W_SOFT)
    stored = m.brand_scores["taylor_stitch"]["score"]
    m.mart_scores()
    m.mart_scores()
    assert m.brand_scores["taylor_stitch"]["score"] == stored


def test_decay_can_be_pinned_off_for_reproducible_validation_runs(monkeypatch):
    """5-runs-averaged validation cannot be a function of the wall clock."""
    import utils.config as config
    from services.mart.harness.mart import decay_score

    now, old = _at(112)
    assert decay_score(old, now=now) == -1.25
    monkeypatch.setattr(config, "EURA_MART_DISABLE_SCORE_DECAY", True)
    # R5 Pass E (E1) NARROWED THIS FLAG, and the narrowing matches this test's own rationale rather
    # than contradicting it. The docstring says validation cannot be a function of the WALL CLOCK.
    # An explicit `now` is not the wall clock — the same simulated instant yields the same number on
    # every run, forever — so the reason the switch exists does not apply to a caller that supplied
    # one. Suppressing decay for an explicit instant too made the E1 clock seam inert wherever the
    # flag is set, which is the working .env.
    #
    # The property this test protects is unchanged and is asserted below: an UNCLOCKED read is
    # undecayed while the switch is on.
    assert decay_score(old, now=now) == -1.25, "an explicit instant decays; it is not the wall clock"
    assert decay_score(old) == -5.0, "an unclocked read is still pinned off — the guarantee that matters"


def test_mart_scores_emits_decayed_values_and_omits_faded_targets():
    from datetime import datetime, timedelta, timezone

    # R5 Pass E (36d): the exemplar moved from the BRAND channel to the TAG channel because brand
    # scores no longer decay at all (Marcus, board id 59). The property under test — a faded target
    # drops out rather than shipping a ~0.0 — is unchanged and is what the tag half still asserts.
    m = _mart()
    m._score("workwear", -W_SOFT)
    m._score("streetwear", -W_SOFT)
    old = (datetime.now(timezone.utc) - timedelta(days=400)).isoformat()
    m.tag_scores["streetwear"]["ts"] = old
    scores = m.mart_scores()["tag"]
    assert "workwear" in scores
    assert "streetwear" not in scores, "a faded target must drop out, not ship a ~0.0"

    # THE BRAND HALF, pinned from the other side: same age, no fade. "I don't like Uniqlo" is a
    # brand preference and those are durable — a -10 used to decay past the drop threshold in ~18
    # days, so four rejections came back in three weeks.
    m._score("Red Wing", -W_SOFT)
    m.brand_scores["red_wing"]["ts"] = old
    assert m.mart_scores()["brand"]["red_wing"] == -W_SOFT


# --------------------------------------------------------------------------- #
# Step 6 — the score render
# --------------------------------------------------------------------------- #


def test_scores_reach_the_report_line_strongest_first():
    from mart_mcp.server import _short_line

    out = _short_line(
        {
            "standalone_meta": {
                "signal_effect": {
                    "needs": 7,
                    "scores": {"tag:workwear": -5.0, "brand:taylor_stitch": 3.0},
                    "requeried": 0,
                    "reranked": 7,
                    "reordered": 5,
                }
            }
        }
    )
    assert "scores {tag:workwear -5, brand:taylor_stitch +3}" in out
    assert "reordered 5 of 7 reranked" in out


def test_spec_scores_flattens_and_drops_zeros():
    from services.mart.harness.feed import _spec_scores
    from services.mart.harness.specs import ProductSpec

    spec = ProductSpec(
        spec_id="s0",
        query="jacket",
        intent="vouched",
        user_context={"mart_scores": {"brand": {"filson": -5.0, "gap": 0.0}, "tag": {"workwear": -5.0}}},
    )
    assert _spec_scores(spec) == {"brand:filson": -5.0, "tag:workwear": -5.0}
    assert _spec_scores(ProductSpec(spec_id="s1", query="x", intent="vouched", user_context={})) == {}


# --------------------------------------------------------------------------- #
# Step 7 — the validation seam
# --------------------------------------------------------------------------- #


def test_diagnostics_defaults_off_so_the_persisted_row_stays_bounded():
    """`per_need` is persisted to users.mart_state and the per-candidate array is the only
    UNBOUNDED part of it. The validation harness needs it to measure a liked brand's RANK rather
    than its bare appearance, so it is opt-in — never on by default."""
    assert _mart().diagnostics is False
    assert Mart({"gender": "men"}, looks=[], diagnostics=True).diagnostics is True


def test_tier_three_backfill_no_longer_bypasses_the_brand_cap():
    """Marcus, board id 10, option A. Tier 3 used to pass `enforce_brand=False` on the rule "a 3rd
    item of one brand beats shipping short". Under the score model that rule inverted: a positively
    scored brand wins every need's top slot, so the reserves are that brand too, the main pass
    defers the overflow on the brand cap, and tier 3 re-admitted exactly what the cap excluded.
    Measured: 6 of 9 drops over the cap, tier 3 had fired in 6 of those 6.

    The feed ships SHORT instead — the M1 semantics already ratified here."""
    from services.mart.harness import feed_blend

    src = Path(feed_blend.__file__).read_text(encoding="utf-8")
    assert "_admit(it, enforce_brand=False)" not in src, (
        "tier-3 backfill must honour max_per_brand — bypassing it re-admits the monopoly the cap "
        "just excluded, and the cap becomes the thing that CREATES the deferred pool"
    )
    assert "if _admit(it, enforce_brand=True):" in src


def test_brand_cap_holds_when_one_brand_dominates_the_pool():
    """End to end on the assembler: a single brand supplying every slot cannot exceed the cap, and
    the feed ships short rather than filling with more of it."""
    from services.mart.harness.feed_blend import assemble_blend

    items = [
        {
            "type": "item",
            "brand": "Taylor Stitch",
            "title": f"Shirt {i}",
            "source": "taylorstitch.com",
            "need": f"n{i}",
            "category": f"c{i}",
            "garment": f"g{i}",
            "score": 0.9,
        }
        for i in range(7)
    ]
    blend = assemble_blend([], items, looks_count=0, standalone_count=7, backfill=True)
    got = [it for it in blend["feed"] if it.get("type") != "look"]
    assert len(got) <= 2, f"one brand took {len(got)} slots — the cap is not hard"


# --------------------------------------------------------------------------- #
# The seam: does a score actually REACH the sort?
# --------------------------------------------------------------------------- #


def test_scores_reach_the_need_user_context():
    """THE silent-no-op seam. Every unit test above proves the sort reads `mart_scores` off
    `spec.user_context` — none of them prove anything ever PUTS it there. This pass has now found
    that exact shape four times (P-D1's resolved tags, P-D9's look doors, the signal_effect rollup
    dropped by an explicit key list, and the score keys themselves). A ledger that never reaches a
    Need is indistinguishable from a user with no signals."""
    import json

    from services.mart.harness.need_generator import generate_needs

    payload = json.dumps([{"category": "outerwear", "query": "field jacket", "intent": "vouched", "origin": "gap"}])

    async def _fake(_prompt: str) -> str:
        return payload

    class _EmptyGraph:
        brands: dict = {}

        def get_brand(self, _slug):
            return None

    m = _mart()
    m._score("Taylor Stitch", W_SOFT)
    m._score("rugged workwear", -W_DIRECTION)

    needs = asyncio.run(generate_needs(m.effective_profile(), completer=_fake, graph=_EmptyGraph()))
    uc = needs[0].user_context
    assert uc["mart_scores"]["brand"]["taylor_stitch"] == W_SOFT
    assert uc["mart_scores"]["tag"]["workwear"] == -W_DIRECTION

    # And a profile with NO scores must leave the key absent, so an eval/frozen-A/B Need stays
    # byte-identical rather than carrying an empty dict.
    plain = asyncio.run(generate_needs({"gender": "men"}, completer=_fake, graph=_EmptyGraph()))
    assert "mart_scores" not in plain[0].user_context


def test_a_scored_brand_changes_the_pick_end_to_end():
    """Ledger -> effective_profile -> Need.user_context -> engine sort -> the item that ships.
    Every hop in one test, because each unit test proves one hop and the failures this pass has
    corrected were all BETWEEN hops."""
    from services.mart.harness.feed import build_feed
    from services.mart.harness.specs import ProductSpec

    def _row(pid, brand, source):
        return {
            "product_id": pid,
            "title": f"{brand} Field Jacket",
            "brand": brand,
            "price": "$200.00",
            "currency": "USD",
            "image_url": "",
            "product_url": f"https://{source}/{pid}",
            "source": source,
            "rating": None,
            "reviews": None,
            "extensions": [],
            "immersive_token": "",
        }

    rows = [_row("a", "Filson", "filson.com"), _row("b", "Todd Snyder", "toddsnyder.com")]

    def _spec(scores):
        return ProductSpec(
            spec_id="gen_outerwear_0",
            query="waxed field jacket",
            category="outerwear",
            intent="vouched",
            constraints={},
            user_context={"gender": "men", "mart_scores": scores},
        )

    neutral = asyncio.run(
        build_feed(
            [_spec({"brand": {}, "tag": {}})],
            "brand_gate_filtered_sourced",
            search_fn=lambda *a, **k: rows,
            with_taste=False,
        )
    )
    boosted = asyncio.run(
        build_feed(
            [_spec({"brand": {"todd_snyder": 5.0}, "tag": {}})],
            "brand_gate_filtered_sourced",
            search_fn=lambda *a, **k: rows,
            with_taste=False,
        )
    )
    assert neutral["feed"] and boosted["feed"]
    assert boosted["feed"][0]["brand"] == "Todd Snyder", "a +5 brand must win its need's slot"
    # The scores also have to be VISIBLE, or the run is uncertifiable (Step 6).
    assert boosted["signal_effect"]["scores"] == {"brand:todd_snyder": 5.0}


def test_latest_ts_prefers_the_later_instant_across_offsets():
    """Added in self-review: `_clean_scores` compared timestamps as STRINGS, which is only correct
    while every writer emits the same UTC offset — and it runs at an external-input boundary
    hydrating a DB blob. The loser's stamp became the decay clock, so a score faded faster than the
    user's last signal warranted."""
    from services.mart.harness.mart import _latest_ts

    earlier, later = "2026-01-01T00:00:00+00:00", "2026-06-01T00:00:00+00:00"
    assert _latest_ts(earlier, later) == later
    assert _latest_ts(later, earlier) == later
    # Same instant, different offsets — must not be ordered by their string form.
    utc, offset = "2026-08-04T00:00:00+00:00", "2026-08-03T20:00:00-05:00"
    assert _latest_ts(utc, offset) in (utc, offset)
    assert _latest_ts(offset, utc) in (utc, offset)
    # A null or unparseable side yields to the one that parses; neither parsing is not a crash.
    assert _latest_ts(None, later) == later
    assert _latest_ts(later, None) == later
    assert _latest_ts("not-a-date", later) == later
    assert _latest_ts("not-a-date", None) is None


def test_a_decayed_score_stops_steering_the_sort():
    """Decay is only real if it reaches the sort. `mart_scores()` is the seam, and it drops faded
    targets rather than emitting a ~0.0 — so an old signal must vanish from what the engine sees,
    not merely shrink."""
    from datetime import datetime, timedelta, timezone

    # R5 Pass E (36d): exemplar moved to the TAG channel — brand no longer decays. The property is
    # unchanged: decay is only real if it reaches the sort.
    m = _mart()
    m._score("workwear", -W_SOFT)
    assert m.mart_scores()["tag"]
    m.tag_scores["workwear"]["ts"] = (datetime.now(timezone.utc) - timedelta(days=500)).isoformat()
    assert m.mart_scores()["tag"] == {}, "a faded signal must leave the rerank's input entirely"
    assert m.tag_scores["workwear"]["score"] == -W_SOFT, "the ledger itself is not mutated"

    # And the brand channel's converse: 500 days old, still steering. This is the whole point of
    # the split — a brand rejection the user has not reversed is still in force.
    m._score("Taylor Stitch", -W_SOFT)
    m.brand_scores["taylor_stitch"]["ts"] = (datetime.now(timezone.utc) - timedelta(days=500)).isoformat()
    assert m.mart_scores()["brand"] == {"taylor_stitch": -W_SOFT}
