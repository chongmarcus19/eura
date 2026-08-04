"""Rejection gating of the brand pool (board #31 item 3a / board #36 Plan A).

select_brands must EXCLUDE brands whose taste_directions overlap the user's rejected
(`mart_signals.away`) taste terms — a hard exclusion at pool selection, stronger than the
downstream demote in engine._apply_taste_sourcing. A user who rejected "streetwear" must not
see a streetwear brand (e.g. Supreme) in the pool at all.

Driven against the real brand graph. Feed (need_generator) and looks (looks_resolver) thread
mart_signals onto spec.user_context before the engine runs; the shop path does not, so gating
no-ops there by design (board #36 Q3).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph import get_brand_graph
from services.mart.harness import mart_rules
from services.mart.harness.brand_gate import _lower_set, select_brands
from services.mart.harness.specs import ProductSpec


def setup_function(_):
    mart_rules.load_rules(force=True)


def _spec(category, taste, away=None):
    uc = {"gender": "men", "taste_identity": taste, "owned_brands": []}
    if away is not None:
        uc["mart_signals"] = {"away": away}
    return ProductSpec(
        spec_id="s",
        query="q",
        intent="vouched",
        category=category,
        constraints={"currency": "USD"},
        user_context=uc,
    )


def _taste_dirs(graph, slug):
    rec = graph.brands.get(slug, {})
    return _lower_set(rec.get("taste_directions"))


def test_rejecting_streetwear_demotes_streetwear_brands_out_of_a_deep_shelf():
    """R3 Pass G. This asserted a HARD DROP until Marcus ruled that "less" is not "none".

    The user-facing invariant is unchanged and still checked: after "less streetwear", no streetwear
    brand reaches the steered list on a shelf with real depth. What changed is the MECHANISM — the
    brand stays a candidate and is sunk in the ranking, and the `max_brands` cut is what removes it.
    That is the only shape a demote can take here, because the returned list is an OR-filter whose
    order reaches nothing; membership is the sole lever.
    """
    graph = get_brand_graph()
    base, _ = select_brands(_spec("tees", "streetwear, bold"), graph)
    # Sanity: without rejection, the streetwear tee pool leads with streetwear brands.
    assert any("streetwear" in _taste_dirs(graph, b) for b in base), base

    gated, dbg = select_brands(_spec("tees", "streetwear, bold", away=["streetwear"]), graph)
    # Core invariant, unchanged: no SELECTED brand carries the rejected tag on a deep shelf.
    for b in gated:
        assert "streetwear" not in _taste_dirs(graph, b), f"{b} slipped through with streetwear tag"
    assert "supreme" not in gated
    # ...but it was DEMOTED, not deleted. Both halves matter: an empty `eliminated_by_rejection`
    # used to mean "the rejection did nothing", and it now means "it demoted", so the trace has to
    # say which.
    demoted = {d["brand"] for d in dbg["demoted_by_rejection"]}
    assert "supreme" in demoted, dbg["demoted_by_rejection"]
    assert "supreme" not in dbg["eliminated_by_rejection"]
    assert every_penalty_positive(dbg)


def every_penalty_positive(dbg):
    return all(d["penalty"] > 0 for d in dbg["demoted_by_rejection"])


def test_a_thin_lane_still_ships_the_demoted_brand():
    """The other half of "not necessarily none of it". On a shelf too thin for the `max_brands` cut
    to bite, the demoted brand survives into the steered list rather than leaving the user with an
    empty slot. Under the old hard drop this lane returned nothing and burned a second SerpAPI call
    on an unconstrained open-web requery."""
    graph = get_brand_graph()
    # `sweatpants` maps to the `joggers` shelf, which the graph covers with a single brand.
    thin, dbg = select_brands(_spec("sweatpants", "streetwear", away=["streetwear"]), graph)
    assert thin, "a thin lane must not be emptied by a dial-down"
    assert {d["brand"] for d in dbg["demoted_by_rejection"]} & set(thin)


def test_the_magnitude_bands_reach_the_gate_and_only_eliminate_removes():
    """THE acceptance criterion for the ruling, and there was nothing like it before.

    The gate never read `mart_scores`, so soft / strong / eliminate pruned identically — measured
    byte-identical at -3, -5 and -10 (board id 12). The bands the classifier exists to produce could
    not reach retrieval at all.

    STATED PRECISELY, because it is easy to overclaim here. What differs by band is the PENALTY
    (soft and strong) and the KIND of action (eliminate removes). Whether a 3.0 and a 5.0 penalty
    then select a DIFFERENT set depends on the shelf: measured on Marcus, both leave the same 3-6
    away-lane brands in the steer, because their fit is high enough that either penalty still clears
    the zero-fit field. So this asserts what is true — the bands reach the ranking, and only
    eliminate deletes — and does not assert a three-rung ladder in the output that does not exist.
    """
    graph = get_brand_graph()

    def _run(score):
        spec = _spec("tees", "streetwear, bold", away=["streetwear"])
        if score is not None:
            spec.user_context["mart_scores"] = {"tag": {"streetwear": score}}
        sel, dbg = select_brands(spec, graph)
        return sel, dbg, {d["brand"]: d["penalty"] for d in dbg["demoted_by_rejection"]}

    _, _, soft = _run(-3.0)
    _, _, strong = _run(-5.0)
    elim_sel, elim_dbg, elim_demoted = _run(-10.0)

    # soft and strong both DEMOTE, and strong sinks harder than soft.
    assert soft and strong, (soft, strong)
    assert soft["supreme"] == 3.0 and strong["supreme"] == 5.0
    # eliminate crosses the drop threshold and REMOVES — the one strength that still deletes.
    assert "supreme" not in elim_demoted
    assert "supreme" in elim_dbg["eliminated_by_rejection"]
    assert "supreme" not in elim_sel


def test_a_positive_score_overrides_a_stale_away_list():
    """E3: the drop is a threshold on a LIVE value, never a latch. The legacy `away` list and the
    ledger can disagree — "less streetwear" then "actually more of that" — and the ledger wins. A
    demote that outlived its correction is the failure E5 names on the seeding path."""
    graph = get_brand_graph()
    spec = _spec("tees", "streetwear, bold", away=["streetwear"])
    spec.user_context["mart_scores"] = {"tag": {"streetwear": 4.0}}
    sel, dbg = select_brands(spec, graph)
    assert dbg["demoted_by_rejection"] == []
    assert dbg["eliminated_by_rejection"] == []
    assert any("streetwear" in _taste_dirs(graph, b) for b in sel), sel


def test_no_signals_is_unchanged():
    """No mart_signals -> identical pool to a bare spec, nothing excluded by rejection."""
    graph = get_brand_graph()
    bare, dbg_bare = select_brands(_spec("sneakers", "streetwear"), graph)
    # mart_signals present but away empty -> still a no-op.
    empty_away, dbg_empty = select_brands(_spec("sneakers", "streetwear", away=[]), graph)
    assert bare == empty_away
    assert dbg_bare["eliminated_by_rejection"] == []
    assert dbg_empty["eliminated_by_rejection"] == []


def test_a_tag_rejection_no_longer_empties_the_pool():
    """R3 Pass G, re-pointed. This used to assert that a broad taste rejection could empty the pool
    and fall through to the open-web requery (board #36 Q2). Under the demote it CANNOT, by
    construction — nothing is removed on tags alone.

    That is a deliberate loss and it is an improvement: the requery it triggered was unconstrained
    and could return the very brand that was rejected (`rejection_lexicon.brand_display_names`
    documents the hole). Kept as a test rather than deleted because "a dial-down never starves a
    need" is now a real invariant that wants a witness.
    """
    graph = get_brand_graph()
    broad = ["streetwear", "classic", "minimalist", "workwear", "prep", "athletic", "outdoor"]
    gated, dbg = select_brands(_spec("tees", "streetwear", away=broad), graph)
    assert gated, "a tag dial-down must never empty a lane"
    assert dbg["eliminated_by_rejection"] == []  # tags remove nothing on their own
    assert dbg["demoted_by_rejection"], "the rejection must still be visible as a demote"


def test_the_lexicon_still_removes_rather_than_demotes():
    """The half of the old behaviour the ruling KEEPS. Naming a brand is unambiguous, so a lexicon
    hit still deletes — it is inferring a whole lane from one adjective that stopped deleting.
    Both paths run in the same loop, so this is the guard against the demote leaking across.

    Uses the real lexicon: Marcus's `fast fashion` row names shein / hm / zara, all of them tees
    brands, so the shelf exercises both paths at once.
    """
    graph = get_brand_graph()
    _gated, dbg = select_brands(_spec("tees", "streetwear", away=["fast fashion"]), graph)
    removed = set(dbg["eliminated_by_rejection"])
    demoted = {d["brand"] for d in dbg["demoted_by_rejection"]}
    assert {"shein", "hm", "zara"} & removed, removed
    assert not ({"shein", "hm", "zara"} & demoted), "a lexicon-named brand must be removed, not sunk"
