"""R4 Pass C — term resolution.

Pass C's finding was that 8 of 13 declared rejection terms across the eleven-profile roster resolve
to nothing, exactly ONE (`fast fashion`, the single authored lexicon row) drops anything, and the
one that does drop was deleting the wrong products. These tests pin the fixes for that.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.rejection_lexicon import rejected_names
from services.mart.harness.domains import NO_NUMBER_WIDENING, ORDINARY_ENGLISH_NAMES, _alnum_phrase
from services.mart.harness.engine import Product, _apply_taste_sourcing


def _p(product_id, title, brand, source):
    return Product(
        product_id=product_id,
        title=title,
        brand=brand,
        raw_price="$120.00",
        price_amount=120.0,
        price_currency="USD",
        image_url="",
        product_url=f"https://{source}/p/{product_id}",
        source=source,
        domain=source,
    )


class _Spec:
    def __init__(self, **signals):
        base = {"toward": [], "away": [], "drop": [], "drop_exact": []}
        base.update(signals)
        self.user_context = {"mart_signals": base}


def _survivors(products, **signals):
    return [p.title for p in _apply_taste_sourcing(list(products), _Spec(**signals), None)]


# ---------------------------------------------------------------------------
# C0 — the `gap` trap. A per-NAME guard, because `match` is a per-ROW flag.
# ---------------------------------------------------------------------------

_GAP_COLLISIONS = [
    _p("1", "Anti-Gap Waistband Stretch Chino", "Bonobos", "bonobos.com"),
    _p("2", "ABC Pant No-Gap Waistband", "Lululemon", "lululemon.com"),
    _p("3", "The Gap-Free Oxford Shirt", "Everlane", "everlane.com"),
]


def test_a_common_noun_name_no_longer_deletes_products_that_merely_use_the_word():
    """The measured defect: Richard's `fast fashion` rejection was deleting three real products
    whose titles happen to contain the word "gap", including the Bonobos trouser that brand_gate
    names the best fit for his own lane."""
    kept = _survivors(_GAP_COLLISIONS, drop_exact=["fast fashion"])
    assert len(kept) == 3, f"a title using the word 'gap' must survive a fast-fashion rejection: {kept}"


def test_the_real_gap_merchant_is_still_dropped_by_source_and_brand():
    """The guard demotes the name to source+brand — it does not disarm it. Gap the MERCHANT still
    goes, which is what the authored row is actually for."""
    pool = [*_GAP_COLLISIONS, _p("4", "Vintage Khaki Straight", "Gap", "gap.com")]
    kept = _survivors(pool, drop_exact=["fast fashion"])
    assert "Vintage Khaki Straight" not in kept
    assert len(kept) == 3


def test_the_other_fifteen_names_keep_full_title_matching():
    """Flipping the whole ROW to source_only was the rejected alternative: it was measured losing
    the common SerpAPI shape where `source` is the retailer, `brand` is empty, and the fast-fashion
    brand name exists ONLY in the title. Those must still drop."""
    pool = [
        _p("5", "H&M Regular Fit Cotton Tee", "", "Nordstrom"),
        _p("6", "Primark Essential Crew", "", "Google Shopping"),
        _p("7", "Shetland Crew Neck Jumper", "Drake's", "drakes.com"),
    ]
    kept = _survivors(pool, drop_exact=["fast fashion"])
    assert kept == ["Shetland Crew Neck Jumper"], f"title-only brand names must still drop: {kept}"


def test_every_ordinary_english_name_is_a_single_token():
    """A multi-word name cannot collide the way a bare common noun does, and routing one here would
    weaken enforcement for no reason. Keeps the set honest as it grows."""
    for name in ORDINARY_ENGLISH_NAMES | NO_NUMBER_WIDENING:
        assert name == _alnum_phrase(name), f"{name!r} is not normalized"
        assert " " not in name, f"{name!r} is multi-word — it does not belong in this set"


def test_the_guard_only_fires_on_names_the_authored_data_actually_carries():
    """Guard against the set drifting wide. `gap` is the only ORDINARY_ENGLISH name the one authored
    row currently expands to — if a future row adds another, this test names it rather than letting
    the demotion happen silently."""
    names = {_alnum_phrase(n) for n in rejected_names(["fast fashion"])["fast fashion"]["names"]}
    assert names & ORDINARY_ENGLISH_NAMES == {"gap"}


# ---------------------------------------------------------------------------
# C0b — the trace prod already persists, finally read.
# ---------------------------------------------------------------------------


def _coverage(per_need_rows):
    """Drive the rollup the way build_feed does, without building a feed."""
    resolved_any = {}
    for r in per_need_rows:
        for term, d in ((r.get("taste_sourcing") or {}).get("drop_resolution") or {}).items():
            resolved_any[term] = resolved_any.get(term, False) or bool(d.get("resolved"))
    return sorted(t for t, ok in resolved_any.items() if not ok)


def _need_row(**terms):
    return {"taste_sourcing": {"drop_resolution": {t: {"resolved": v} for t, v in terms.items()}}}


def test_a_term_that_resolves_on_any_need_is_not_reported_unresolved():
    """Matches `mart_mcp._rejection_rollup` exactly, so the counter and the HTML report can never
    disagree about a term — a rejection is enforceable if the mechanism exists anywhere."""
    rows = [_need_row(logos=False), _need_row(logos=True), _need_row(logos=False)]
    assert _coverage(rows) == []


def test_a_term_that_resolves_nowhere_is_named_not_just_counted():
    """The count alone cannot be acted on. The authoring worklist has to read off the run."""
    rows = [_need_row(logos=False, trendy=True), _need_row(logos=False, fussy=False)]
    assert _coverage(rows) == ["fussy", "logos"]


def test_the_rollup_is_silent_when_no_rejection_was_declared():
    """A profile with no rejections must not render an empty finding — absent is not zero here."""
    assert _coverage([{"taste_sourcing": {}}, {}]) == []


def test_the_denominator_separates_all_enforce_from_nothing_declared():
    """Both render `rejections_unresolved: []`, and they mean opposite things. The declared count is
    what tells them apart — without it this counter would carry the exact ambiguity the `coverage`
    block exists to prevent."""
    none_declared = [{"taste_sourcing": {}}]
    all_enforce = [_need_row(trendy=True, streetwear=True)]
    assert _coverage(none_declared) == _coverage(all_enforce) == []

    def _declared(rows):
        seen = set()
        for r in rows:
            seen |= set(((r.get("taste_sourcing") or {}).get("drop_resolution") or {}).keys())
        return len(seen)

    assert _declared(none_declared) == 0
    assert _declared(all_enforce) == 2


# The roster terms that STILL resolve to nothing after #543's five lexicon rows. Shared with the
# C0b end-to-end test below, which needs a genuinely-unresolved fixture to assert anything at all —
# see its docstring for why that sharing is the point rather than a convenience.
_STILL_UNRESOLVED = {"slim fits", "tight"}


def test_the_roster_today_is_the_finding_this_counter_exists_to_surface():
    """Pass C's headline, pinned as a behavioural fact rather than a board claim.

    R5. THE TRIPWIRE FIRED AS DESIGNED, and this is the update it asked for. Pass C measured 8 of
    the roster's thirteen declared rejection terms resolving to nothing. #543 authored five
    rejection-lexicon rows (logos, flashy, fussy, basic, boring) and six of those eight now
    resolve; `slim fits` and `tight` remain, both fit-shape terms that no lexicon row addresses.

    The count is the finding, so it is kept as an assertion rather than deleted — that is what made
    this visible at all. If a later pass closes the last two, it fails here again and should be
    updated again."""
    from services.mart.harness.engine import _names_a_brand, _parse_taste_tags

    roster_terms = [
        "nothing flashy",
        "slim fits",
        "preppy",
        "logos",
        "streetwear",
        "fussy",
        "tight",
        "flashy",
        "basic",
        "boring",
        "classic",
        "fast fashion",
        "trendy",
    ]
    unresolved = [t for t in roster_terms if not (_parse_taste_tags(t) or _names_a_brand(t))]
    assert len(unresolved) == 2, unresolved
    assert set(unresolved) == _STILL_UNRESOLVED


# ---------------------------------------------------------------------------
# C1 — MORPHOLOGY. Number agreement, with the negation guard in the same commit.
# ---------------------------------------------------------------------------

# The measurement that gates this change. Every row is (declared term, title, should_drop).
# 6 intended drops, 8 negation/compound cases, 3 that must stay kept for unrelated reasons.
_C1_CASES = [
    # number agreement: the whole point. Users declare plurals, copy uses attributive singulars.
    ("logos", "Sportswear Club Fleece Logo Hoodie", True),
    ("logos", "Box Logo Tee", True),
    ("logos", "Big Logos Sweatshirt", True),
    ("slim fits", "484 Slim-fit Stretch Chino Pant", True),
    ("slim fits", "The Slim Fit Performance Chino", True),
    ("fussy", "Fussy Detail Shirt", True),
    # negation: a product advertising the ABSENCE of the thing is the best possible match for
    # someone who rejected it. Deleting it is the worst available outcome.
    ("logos", "No-Logo Crew Neck", False),
    ("logos", "Logo-Free Pima Tee", False),
    ("logos", "Logoless Pocket Tee", False),
    ("slim fits", "Non-Slim Relaxed Trouser", False),
    ("fussy", "No-Fuss Everyday Chino", False),
    # NO_NUMBER_WIDENING: the plural is a different word in copy, so these keep the exact form.
    # The existing enforcement is preserved — only the widening is withheld.
    ("basic", "Elevated Basics Merino Crew", False),
    ("basic", "Premium Basics Oxford", False),
    ("basic", "The Basic Crew Tee", True),
    ("tight", "Tight Fit Jean", True),
    ("boring", "Never Boring Statement Coat", False),
    # word bounding, unchanged and still load-bearing.
    ("tight", "Watertight Shell Jacket", False),
    ("logos", "Shetland Crew Neck Jumper", False),
    ("slim fits", "Standard Pleated Pant", False),
]


def test_c1_the_measured_false_drop_count_is_zero():
    """CD's blocker on C1: number agreement alone false-dropped 7 of 8 negation/compound cases when
    measured, because it widened the same literal matcher the `gap` trap indicts. This table is the
    gate — the fix does not ship on an argument, it ships on this number."""
    wrong = []
    for term, title, should_drop in _C1_CASES:
        kept = _survivors([_p("x", title, "BrandX", "brandx.com")], drop_exact=[term])
        dropped = not kept
        if dropped is not should_drop:
            wrong.append(
                (term, title, "dropped" if dropped else "kept", "expected drop" if should_drop else "expected keep")
            )
    assert not wrong, f"{len(wrong)} of {len(_C1_CASES)} cases wrong: {wrong}"


def test_c1_intended_drops_actually_fire():
    """The other half. A guard that keeps everything is not a fix — five roster terms were inert
    BEFORE this and the whole point is that they now bite."""
    fired = sum(
        1 for t, title, want in _C1_CASES if want and not _survivors([_p("x", title, "B", "b.com")], drop_exact=[t])
    )
    assert fired == sum(1 for _, _, want in _C1_CASES if want) == 8


def test_c1_declared_brand_names_are_unaffected_by_stemming():
    """`drop_exact` also carries terms that name a BRAND, and the naive stem must not widen one.
    'adidas' stems to 'adida' and has to match itself back."""
    from services.mart.harness.domains import matches_attribute

    assert matches_attribute(("x.com", "Adidas", "Adidas Samba OG"), "adidas")
    assert not matches_attribute(("x.com", "Nike", "Nike Air Max"), "adidas")


def test_c1_multi_word_terms_match_as_a_contiguous_phrase():
    """'slim fits' must not fire on a bare 'fit' — every chino on earth says 'fit' somewhere."""
    from services.mart.harness.domains import matches_attribute

    assert not matches_attribute(("x.com", "B", "Relaxed Fit Chino"), "slim fits")
    assert matches_attribute(("x.com", "B", "Slim Fit Chino"), "slim fits")


def test_c1_withholding_the_widening_does_not_remove_existing_enforcement():
    """The regression an R3 Pass B test caught while this was being written. `tight` already drops
    "Tight Fit Jean" and is pinned doing so; an earlier cut of this fix disabled the term outright
    to dodge a widening false positive, and silently removed working enforcement to do it. The guard
    withholds the WIDENING and nothing else."""
    from services.mart.harness.domains import matches_attribute

    fields = ("levis.com", "Levi's", "Tight Fit Jean")
    assert matches_attribute(fields, "tight", widen=False)
    assert not matches_attribute(("x.com", "B", "Watertight Shell Jacket"), "tight", widen=False)
    # ...and the widening is what would have been wrong here, not the term.
    assert matches_attribute(("x.com", "B", "Elevated Basics Merino Crew"), "basic", widen=True)
    assert not matches_attribute(("x.com", "B", "Elevated Basics Merino Crew"), "basic", widen=False)
    assert matches_attribute(("x.com", "B", "The Basic Crew Tee"), "basic", widen=False)


def test_c1_negation_applies_to_every_term_including_un_widened_ones():
    """Negation handling is never optional — it is a strict improvement on every term, so it must
    not ride along with the widening flag."""
    from services.mart.harness.domains import matches_attribute

    for widen in (True, False):
        assert not matches_attribute(("x.com", "B", "Never Boring Statement Coat"), "boring", widen=widen)
        assert not matches_attribute(("x.com", "B", "Non-Tight Relaxed Trouser"), "tight", widen=widen)


# ---------------------------------------------------------------------------
# C1b — precedence where the declared-term and lexicon lanes overlap.
# ---------------------------------------------------------------------------


def test_c1b_a_term_in_both_lanes_drops_the_product_exactly_once():
    """`logos`/`basic`/`boring`/`fussy`/`flashy` are live declared terms AND C3 lexicon candidates,
    so once authored a term fires on both lanes. `hits` is a list and the keep test is `if not hits`
    — overlap cannot double-drop, whatever the trace says."""
    counters: dict = {}
    rows = [_p("1", "Zara Slim Poplin Shirt", "Zara", "Zara"), _p("2", "Shetland Jumper", "Drake's", "drakes.com")]
    kept = _apply_taste_sourcing(list(rows), _Spec(drop_exact=["fast fashion", "zara"]), None, counters=counters)
    assert [p.title for p in kept] == ["Shetland Jumper"]
    assert counters["taste_sourcing"]["dropped"] == 1, "the PRODUCT count must stay exact"


def test_c1b_the_trace_counts_name_hits_not_products_and_that_is_the_contract():
    """`matched` double-counting an overlapping term is the documented behaviour of that number, not
    a defect — `dropped` is the product count. Pinned so a reader seeing matched=2 on one product
    does not re-derive it."""
    counters: dict = {}
    _apply_taste_sourcing(
        [_p("1", "Zara Slim Poplin Shirt", "Zara", "Zara")],
        _Spec(drop_exact=["fast fashion", "zara"]),
        None,
        counters=counters,
    )
    ts = counters["taste_sourcing"]
    assert ts["dropped"] == 1
    assert sum(d["matched"] for d in ts["drop_resolution"].values()) >= 2


# ---------------------------------------------------------------------------
# C5 — Step 18. Pin CURRENT collab / sub-line behaviour. NO behaviour change.
#
# CD filed instance 5 as "collab detection collapsing to a parent brand". It does not: the detector
# returns every partner. Two other things do, and both were accidental rather than decided, which is
# what these tests fix. V8 stays OPEN — the actual cause is that `new_balance` carries no `athletic`
# tag, which is graph data on the re-vetting worklist and is not closed by a documentation commit.
# ---------------------------------------------------------------------------


def test_c5_the_detector_returns_every_collab_partner_it_does_not_collapse():
    from services.fashion.brand_graph import get_brand_graph

    g = get_brand_graph()
    for title, expected in [
        ("ALD / New Balance 550", ["aime_leon_dore", "new_balance"]),
        ("Aime Leon Dore x New Balance 860v2", ["aime_leon_dore", "new_balance"]),
        ("Carhartt WIP x A.P.C. Denim Jacket", ["carhartt_wip", "apc"]),
        ("Supreme x The North Face Nuptse", ["supreme", "the_north_face"]),
    ]:
        assert [r["brand"] for r in g.detect_brands_in_text(title, max_brands=3)] == expected, title


def test_c5_the_collapse_is_a_call_site_convention_leftmost_partner_wins():
    """Every mart consumer passes max_brands=1 — recommend:339/421, grader:242/336, brands:291,
    feed_grader:193 — so a collab attributes wholly to the LEFTMOST brand. Documented here because
    no call site says it, and on "ALD / New Balance 550" it decides which taste tags apply."""
    from services.fashion.brand_graph import get_brand_graph

    g = get_brand_graph()
    hits = g.detect_brands_in_text("ALD / New Balance 550", max_brands=1)
    assert [r["brand"] for r in hits] == ["aime_leon_dore"]


def test_c5_v8_is_not_a_detection_failure_new_balance_carries_no_athletic_tag():
    """The other half of instance 5, and the one that actually explains it: an active tag:athletic
    demote could not have caught New Balance through EITHER brand. This is graph data, so the test
    asserts the fact rather than a fix — if a re-vet adds the tag, this fails and V8 moves."""
    from services.fashion.brand_graph import get_brand_graph

    nb = get_brand_graph().brands["new_balance"]
    assert "athletic" not in (nb.get("taste_directions") or []), nb.get("taste_directions")


def test_c5_a_sub_line_is_distinguished_only_if_it_has_its_own_top_level_row():
    """The mechanical rule behind 1-distinguished/9-collapsed. `sub_lines` lives as a nested dict on
    the parent row (7 rows carry it) and is indexed into neither the detection regex nor brand_slug,
    so the collapse is not a decision — the data exists in a shape nothing looks at. Either answer
    is acceptable per CD; what was missing is that it be written down."""
    from services.fashion.brand_graph import get_brand_graph

    g = get_brand_graph()

    def one(title):
        hits = g.detect_brands_in_text(title, max_brands=3)
        return [r["brand"] for r in hits]

    # Distinguished: carhartt_wip is its own row, with its own tags.
    assert one("Carhartt Detroit Jacket") == ["carhartt"]
    assert one("Carhartt WIP Detroit Jacket") == ["carhartt_wip"]
    assert g.brands["carhartt"]["taste_directions"] != g.brands["carhartt_wip"]["taste_directions"]

    # Collapsed: the sub-line has no top-level row, so parent and child are indistinguishable.
    for parent_title, child_title, slug in [
        ("Uniqlo Supima Tee", "Uniqlo U Oversized Tee", "uniqlo"),
        ("Levi's 501", "Levi's Vintage Clothing 501XX", "levis"),
        ("Nike Air Max", "Nike ACG Mountain Fly", "nike"),
        ("Arc'teryx Beta AR", "Arc'teryx Veilance Isogon", "arcteryx"),
    ]:
        assert one(parent_title) == one(child_title) == [slug], (parent_title, child_title)
        assert g.brands.get(slug, {}).get("sub_lines"), f"{slug} carries sub_lines nothing indexes"


# ---------------------------------------------------------------------------
# C2 — the lane-render A/B toggle. A switch for a measurement, not a shipped fix.
# ---------------------------------------------------------------------------


def test_c2_the_lane_is_named_by_resolved_tags_and_there_is_no_flag():
    """C2 baked (CD verdict, board id 18): the raw-string render is DELETED, not toggled. Measured
    on Dev under both arms before baking — raw strings pulled two unknown-merchant title-token
    matches ("Hakama Mens Modern Japanese Wide Leg Streetwear Trousers", "Japanese Wide Leg Pants")
    that resolved tags did not, and BAPE came through on both, so the tag path reaches the genuine
    brands unaided."""
    import utils.config as cfg
    from services.mart.harness.need_generator import build_generation_prompt, lane_terms

    assert not hasattr(cfg, "EURA_MART_LANE_RENDER_TAGS"), "the measurement instrument must be gone"

    toward = ["more Japanese streetwear influence", "Japanese workwear"]
    # BOARD 73: the lane gains `japanese-workwear`. This test's own subject is a Japanese-workwear
    # user whose lane could only be spelled `workwear` — the exact flattening the token was added
    # for, visible here as the lane naming itself correctly for the first time.
    assert lane_terms(toward) == ["streetwear", "japanese-workwear", "workwear"]

    profile = {
        "gender": "men",
        "taste_identity": "streetwear, baggy fits",
        "preferences": [],
        "rejections": [],
        "owns": [],
        "mart_signals": {"toward": toward, "away": [], "drop": [], "drop_exact": []},
    }
    prompt = build_generation_prompt(profile, n=7)
    assert "Japanese" not in prompt, "the token that pulled the souvenir tee must be gone"
    assert "streetwear" in prompt


def test_c2_an_unresolved_term_no_longer_contributes_its_raw_string():
    """SUPERSEDED BY R5 PASS C 22b (CD board id 5, Ruling 3 amendment 1). Recorded, not deleted.

    C2's own reasoning was "there is nothing else it could contribute", and that was true when the
    lane was the only channel an unresolved term had. `route_toward_term` gives it two more — a
    garment term gets the slot it names, a material term gets a bounded set of slots — so there is
    now somewhere else, and it is a place where the term is a request rather than a lane.

    The measurement that forced it is C2's own finding one turn further on. C2 removed the raw
    string because it pulled a Tokyocanvas souvenir tee; the raw string came straight back through
    this fallback, and on Richard it put four garment nouns into a sentence instructing the model to
    propose only things living INSIDE them. Seven slots landed on three garment families and the
    feed shipped 4 of 8 — every need covered, 3-9 candidates each.

    The half of C2 that still stands is the half above: a term that RESOLVES is named by its tags
    and never by the user's wording. That is untouched and pinned by the test before this one.
    """
    from services.mart.harness.need_generator import lane_terms, requested_slots

    # "elevated basics" was the unresolved example until board 73 gave `staples` its aliases. The
    # CLAIM is that an unresolved term contributes no raw string, so the example is re-pointed to one
    # that is still unresolved rather than the assertion being widened to accept the new tag.
    assert lane_terms(["cottagecore", "quiet luxury"]) == ["classic", "minimalist"]
    # ...and the raw string is not deleted, it changes channel — when there is a channel for it.
    assert requested_slots(["chelsea boots"]) == {"boots": ["chelsea boots"]}
    assert requested_slots(["elevated basics"]) == {}


def test_c2_the_render_is_order_stable_and_deduped():
    """The lane string truncates at _LANE_MAX_TERMS, so a term's position decides whether it
    survives at all."""
    from services.mart.harness.need_generator import lane_terms

    assert lane_terms(["old money", "dark academia"]) == ["classic", "prep"]
    assert lane_terms(["old money", "dark academia"]) == lane_terms(["old money", "dark academia"])


# ---------------------------------------------------------------------------
# The serve-nothing flag: CD's third reading. Not a defect — the has_lane gate.
# ---------------------------------------------------------------------------


def test_serve_nothing_positive_floor_is_gated_off_for_a_profile_with_no_lane():
    """CD ran Kai wk0 with the flag ON and the harness served a look anyway, against two prior
    readings that agreed. It is the documented `has_lane` gate, and Kai is the one roster profile
    that lands in it: his taste string resolves to nothing on both cold channels, so a positive
    floor would empty his look slot every drop forever. He keeps the elimination-only predicate."""
    from services.mart.harness.brand_gate import _parse_taste
    from services.mart.harness.feed_blend import _serve_nothing

    look = [({"look_id": "rugged_casual_fall"}, -0.5)]
    import utils.config as cfg

    if cfg.EURA_MART_LOOK_SERVE_NOTHING:
        assert _serve_nothing(look, has_lane=True) is True  # a profile WITH a lane: suppressed
        assert _serve_nothing(look, has_lane=False) is False  # a profile without one: served

    # The alias below closed Kai's half of this. Kept as the record of what the diagnosis WAS.
    assert _parse_taste("dark futuristic, urban ninja") == set()


# ---------------------------------------------------------------------------
# C3 — the `techwear` alias. One missing word, two symptoms.
# ---------------------------------------------------------------------------


def test_c3_techwear_resolves_and_puts_kai_on_the_positive_look_floor():
    """`techwear` resolving to nothing is why Kai's taste resolved to nothing, which is why the
    positive look floor was gated off for him, which is why SERVE_NOTHING read as broken on his arc.
    The alias closes all three."""
    from services.mart.harness.brand_gate import _parse_taste

    kai = "techwear, dark futuristic, utilitarian, technical fabrics, urban ninja"
    assert _parse_taste("techwear") == {"outdoor", "streetwear"}
    assert bool(_parse_taste(kai)) is True, "has_lane=bool(cold) — this is what moves Kai"


def test_c3_kai_can_actually_clear_the_floor_he_was_just_moved_onto():
    """The check that gated the tag choice. A lane with no look scoring above 0.0 would empty Kai's
    look slot EVERY drop — precisely the failure the has_lane gate exists to prevent, arrived at
    from the other direction."""
    from services.mart.harness.brand_gate import _parse_taste

    tags = _parse_taste("techwear, dark futuristic, utilitarian, technical fabrics, urban ninja")
    authored_look_tags = [{"outdoor", "workwear"}, {"streetwear"}, {"classic", "prep"}, {"minimalist"}]
    assert sum(1 for lk in authored_look_tags if lk & tags) >= 2


def test_c3_the_alias_moves_only_kai():
    """Blast radius, measured the way B2's was before it landed."""
    from services.mart.harness.brand_gate import _parse_taste
    from services.mart.harness.personas import _PERSONAS

    for p in _PERSONAS.values():
        if p.persona_id == "kai":
            continue
        assert "techwear" not in (p.taste_identity or "").lower(), p.persona_id
    assert _parse_taste("streetwear, baggy fits, bold but intentional") == {"streetwear"}  # dev unmoved


# ---------------------------------------------------------------------------
# C3 — the per-NAME match split. The structural version of C0's backstop.
# ---------------------------------------------------------------------------


def _lex(tmp_path, row):
    import json

    from services.fashion.rejection_lexicon import RejectionLexicon

    f = tmp_path / "rejection_lexicon.jsonl"
    f.write_text(json.dumps(row) + "\n", encoding="utf-8")
    return RejectionLexicon(f)


def test_c3_a_row_can_mark_one_name_source_only_without_touching_the_others(tmp_path):
    """The defect this schema exists for: `match` is per-ROW, so the shipped `fast fashion` row
    governs sixteen names with one flag. Marking `gap` must not weaken `shein`."""
    from services.fashion.rejection_lexicon import rejected_names

    lex = _lex(
        tmp_path,
        {"term": "fast fashion", "brands": [], "merchants": ["gap", "shein"], "match": "any", "source_only": ["gap"]},
    )
    got = rejected_names(["fast fashion"], lexicon=lex)["fast fashion"]
    assert set(got["names"]) == {"gap", "shein"}
    assert got["names_source_only"] == ["gap"]
    assert got["match"] == "any", "the ROW default is untouched"


def test_c3_marking_a_brand_slug_propagates_to_every_display_name(tmp_path):
    """An author marks `hm` once; `brand_display_names` expands it to h&m / h and m / hennes. Making
    them list each alias by hand would re-create the problem that function exists to solve."""
    from services.fashion.rejection_lexicon import rejected_names

    lex = _lex(
        tmp_path,
        {"term": "fast fashion", "brands": ["hm"], "merchants": [], "match": "any", "source_only": ["hm"]},
    )
    got = rejected_names(["fast fashion"], lexicon=lex)["fast fashion"]
    assert got["names"], "the slug still expands"
    assert set(got["names_source_only"]) == set(got["names"]), "every display name inherits the mark"


def test_c3_a_row_without_the_key_is_byte_identical(tmp_path):
    """Entry EXTENSION, not a mechanism change — the standing rule for this file. No existing row
    carries `source_only`, so today's data must behave exactly as before."""
    from services.fashion.rejection_lexicon import rejected_names

    lex = _lex(tmp_path, {"term": "fast fashion", "brands": [], "merchants": ["gap", "shein"], "match": "any"})
    got = rejected_names(["fast fashion"], lexicon=lex)["fast fashion"]
    assert got["names_source_only"] == []
    assert set(got["names"]) == {"gap", "shein"}


def test_c3_the_c0_backstop_is_not_retired_by_the_schema():
    """CD authorized retiring C0 "once the per-name split ships". The split ships here, and the
    backstop stays: the schema only gives an AUTHOR the ability to mark `gap`, and the live
    `rejection_lexicon.jsonl` does not carry the marking — it is founder-authored and separately
    guarded, so this branch cannot add it. Until the data lands, the backstop is the only thing
    keeping Richard's rejection off the Bonobos trouser."""
    from services.fashion.rejection_lexicon import expand_rejection

    assert expand_rejection("fast fashion")["source_only"] == [], "live data carries no marking yet"
    kept = _survivors(_GAP_COLLISIONS, drop_exact=["fast fashion"])
    assert len(kept) == 3, "so the code-side guard must still be doing the work"


def test_c2_the_lane_cap_bounds_signals_not_the_tags_they_expand_into():
    """Found in pre-PR review. `_LANE_MAX_TERMS` was written when a lane entry was a raw user phrase;
    resolved tags are single words and ONE signal can expand to TWO of them, so capping the output
    dropped a lane the raw render would have kept. Measured before the fix: four toward terms
    resolved to five tags and `outdoor` fell off the end — and the users this affects are exactly
    the heavily-shaped ones the FEED FOCUS line exists for."""
    from services.mart.harness.need_generator import _LANE_MAX_TERMS, _focus_directive, lane_terms

    toward = ["dark academia", "quiet luxury", "americana", "gorpcore"]
    assert len(toward) == _LANE_MAX_TERMS
    tags = lane_terms(toward)
    assert len(tags) > _LANE_MAX_TERMS, "the fixture must actually overflow, or this tests nothing"

    line, _ = _focus_directive({"mart_signals": {"toward": toward, "away": [], "drop": [], "drop_exact": []}})
    for tag in tags:
        assert tag in line, f"{tag!r} was truncated away — a lane the raw render would have kept"


def test_c2_the_signal_cap_itself_still_holds():
    """The cap moved, it did not go away. A fifth signal still does not shape the lane."""
    from services.mart.harness.need_generator import _focus_directive

    toward = ["dark academia", "quiet luxury", "americana", "gorpcore", "streetwear"]
    line, _ = _focus_directive({"mart_signals": {"toward": toward, "away": [], "drop": [], "drop_exact": []}})
    assert "streetwear" not in line, "the 5th signal must not reach the lane"


# ---------------------------------------------------------------------------
# END-TO-END. The unit tests above drive helpers directly; these drive `build_feed`.
#
# The C0b tests above re-implement the rollup in `_coverage` to keep them fast, which means they
# would pass even if the wiring into `build_feed` were wrong. These close that hole.
# ---------------------------------------------------------------------------

import asyncio  # noqa: E402

import pytest  # noqa: E402

import utils.config as _config  # noqa: E402
from services.mart.harness.feed import build_feed  # noqa: E402
from services.mart.harness.specs import ProductSpec  # noqa: E402


@pytest.fixture(autouse=True)
def _no_local_index(monkeypatch):
    """Same hermetic guard test_mart_feed uses — the local index is ON in backend/.env and would
    add candidates these exact-size assertions do not expect."""
    monkeypatch.setattr(_config, "SHOPIFY_LOCAL_INDEX_ENABLED", False)


def _raw(pid, title, source="brand.com", price="$80.00"):
    return {
        "product_id": pid,
        "title": title,
        "brand": title.split()[0],
        "price": price,
        "currency": "USD",
        "image_url": "https://img/x.jpg",
        "product_url": f"https://{source}/{pid}",
        "source": source,
    }


def _keyed_search(by_query):
    def _fn(query, brands, max_results, start, max_price=None):
        return by_query.get(query, [])[:max_results]

    return _fn


def _need_with(cat, query, rejections):
    return ProductSpec(
        spec_id=f"n_{cat}",
        query=query,
        intent="open",
        category=cat,
        constraints={"budget_max": 500, "currency": "USD"},
        user_context={
            "taste_identity": "x",
            "mart_signals": {"toward": [], "away": [], "drop": [], "drop_exact": rejections},
        },
    )


def _build(needs, by_query):
    """`brand_gate_filtered_sourced` is the MART FEED ship config, and the config matters here:
    `_apply_taste_sourcing` — the whole rejection pass — is gated on `cfg.graph_prefer`, which is
    False on `raw_serpapi`. A rejection test built on the bare config passes while enforcing
    nothing, which is the same shape of vacuous pass Pass C exists to stop."""
    return asyncio.run(
        build_feed(
            needs, "brand_gate_filtered_sourced", search_fn=_keyed_search(by_query), with_taste=False, max_size=10
        )
    )


def test_e2e_c0b_the_coverage_block_reports_unresolved_rejections_from_a_real_build():
    """The wiring, not the rollup. A term that resolves to nothing must be SAID SO on a real drop's
    coverage block — that reporting is the whole point of C0b, and nothing above this line actually
    exercises `build_feed` emitting it.

    R5. RE-POINTED, NOT WEAKENED. This was built on `logos` and `fussy`, which #543 gave lexicon
    rows — so the assertion became `== []` and the test would have gone on passing while exercising
    an EMPTY list, asserting nothing about the wiring it exists to guard.

    That is the fourth instance of the class Pass C named: a fixture chosen because it is
    UNRESOLVED is a fixture whose validity a later pass can silently revoke. So it moves to the two
    terms the roster still cannot resolve, and `_STILL_UNRESOLVED` is shared with
    `test_the_roster_today_is_the_finding_this_counter_exists_to_surface` — close those and BOTH
    fail loudly instead of this one going quietly vacuous."""
    res = _build(
        [_need_with("tees", "a tee", list(_STILL_UNRESOLVED))],
        {"a tee": [_raw("t1", "Merino Pocket Tee")]},
    )
    cov = res["coverage"]
    assert cov["rejections_declared"] == 2
    assert cov["rejections_unresolved"] == sorted(_STILL_UNRESOLVED)


def test_e2e_c0b_a_resolvable_rejection_is_not_reported_unresolved():
    """The other side of the counter. `fast fashion` is the one authored row, so it must NOT appear
    in the unresolved list — otherwise the number is unreadable."""
    res = _build(
        [_need_with("tees", "a tee", ["fast fashion"])],
        {"a tee": [_raw("t1", "Merino Pocket Tee")]},
    )
    cov = res["coverage"]
    assert cov["rejections_declared"] == 1
    assert cov["rejections_unresolved"] == []


def test_e2e_c0b_a_profile_with_no_rejections_reports_a_zero_denominator():
    """`declared: 0` is what separates "nothing was asked" from "everything enforces"."""
    res = _build([_need_with("tees", "a tee", [])], {"a tee": [_raw("t1", "Merino Pocket Tee")]})
    assert res["coverage"]["rejections_declared"] == 0
    assert res["coverage"]["rejections_unresolved"] == []


def test_e2e_c1_a_declared_plural_drops_the_attributive_singular_through_the_real_pipeline():
    """C1's whole claim, end to end: the user says "no logos", the shelf says "Logo", and before
    this branch the two never met. The negated product must survive the same build."""
    res = _build(
        [_need_with("tees", "a tee", ["logos"])],
        {
            "a tee": [
                _raw("t1", "Box Logo Tee"),
                _raw("t2", "No-Logo Pocket Tee"),
                _raw("t3", "Merino Crew Tee"),
            ]
        },
    )
    titles = [c["title"] for c in res["feed"]]
    # build_feed picks one product per need, so assert on what was ELIMINATED vs what could win —
    # not on the whole surviving pool.
    assert "Box Logo Tee" not in titles, "the declared plural must reach the attributive singular"
    assert titles, "the need must still ship — the negated product is a legitimate pick"
    assert titles[0] in {"No-Logo Pocket Tee", "Merino Crew Tee"}


def test_e2e_c0_the_gap_guard_holds_through_a_real_build():
    """C0 measured on the real assembly path rather than on `_apply_taste_sourcing` alone."""
    res = _build(
        [_need_with("chinos", "a chino", ["fast fashion"])],
        # Brands set explicitly: `_raw` derives brand from the first title word, which would make
        # the Bonobos row's BRAND field literally "Anti-Gap" and drop it on the source+brand pass —
        # a fixture artifact, not the behaviour under test.
        {
            "a chino": [
                {**_raw("c1", "Anti-Gap Waistband Stretch Chino"), "brand": "Bonobos"},
                {**_raw("c2", "Gap Vintage Khaki"), "brand": "Gap"},
            ]
        },
    )
    titles = [c["title"] for c in res["feed"]]
    assert "Anti-Gap Waistband Stretch Chino" in titles
    assert "Gap Vintage Khaki" not in titles


def test_the_matcher_survives_the_dict_row_path_the_looks_resolver_uses():
    """`_apply_taste_sourcing` accepts Product objects OR result dicts — the look resolver passes
    dicts, and a dict can be missing the very fields the matcher reads. A KeyError here would take
    down the look half of every drop, and no test above covers that caller."""
    from services.mart.harness.engine import _apply_taste_sourcing

    rows = [
        {"title": "Box Logo Tee", "brand": "Supreme", "source": "supreme.com"},
        {"title": "Merino Crew"},  # no brand, no source — the degenerate shape
        {},  # nothing at all
    ]
    kept = _apply_taste_sourcing(list(rows), _Spec(drop_exact=["logos"]), None)
    assert {r.get("title") for r in kept} == {"Merino Crew", None}


# --- the requery hole, closed (BGX board 118 P3) -------------------------------------------------


def _vouched_need(cat, query, rejections):
    """Like `_need_with` but VOUCHED, which is the whole point: `plan_brand_gate_query` returns
    immediately on an open intent, so an open need never steers and can never requery."""
    spec = _need_with(cat, query, rejections)
    spec.intent = "vouched"
    return spec


def _gated_empty_then(*rows):
    """The requery's exact shape: the gated call (brands is not None) comes back EMPTY, which is
    what trips `_serp_count < requery_below`, and the ungated re-pull that follows returns `rows`."""

    def _fn(query, brands, max_results, start, max_price=None):
        return [] if brands else list(rows)[:max_results]

    return _fn


def _build_with(needs, search_fn):
    """`_build` wraps a query->rows MAP; these two need the search_fn itself, because what they
    switch on is `brands` (gated vs ungated call), not the query text. Same ship config, and the
    config is the load-bearing part — see `_build`."""
    return asyncio.run(
        build_feed(needs, "brand_gate_filtered_sourced", search_fn=search_fn, with_taste=False, max_size=10)
    )


_HM_SWEATPANT = {**_raw("hm1", "Loose-Fit Sweatpant", source="www2.hm.com"), "brand": "H&M"}


def test_a_rejected_brand_cannot_walk_back_in_through_the_open_web_requery():
    """BGX board 109/114/118. The gate excludes on taste BEFORE the query; the open-web requery it
    triggers carries no brand constraint at all, so the concern was that a brand the user rejected
    returns through the back door with nothing left to stop it — the hole
    `rejection_lexicon.brand_display_names` documents.

    It is already closed, and this is the witness. `_apply_taste_sourcing` runs at the END of
    `run_spec_through_engine`, AFTER all three requery branches have replaced `products` wholesale,
    and it matches the lexicon's expanded display names against brand/title/source. So the drop is
    position-independent: it does not care which call produced the candidate.

    `fast fashion` is Marcus's authored row and names `hm`, so H&M is the real worked example —
    the same product that reached Richard on the drop that started this trace.
    """
    res = _build_with(
        [_vouched_need("tees", "a tee", ["fast fashion"])],
        _gated_empty_then(_HM_SWEATPANT),
    )
    assert "Loose-Fit Sweatpant" not in [c["title"] for c in res["feed"]]


def test_the_requery_really_did_deliver_it_so_the_test_above_is_not_vacuous():
    """The other half, and the reason the pair exists. If the requery never fired, or fired and
    returned nothing, the assertion above would pass while proving nothing at all — a candidate
    that never arrived cannot be dropped. Same need, same search_fn, rejection REMOVED: the H&M
    sweatpant must reach the feed, which is what makes its absence above a real drop.
    """
    res = _build_with(
        [_vouched_need("tees", "a tee", [])],
        _gated_empty_then(_HM_SWEATPANT),
    )
    assert "Loose-Fit Sweatpant" in [c["title"] for c in res["feed"]]
