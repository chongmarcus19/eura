"""R5 Pass B — resolution and honesty. What a user's words resolve to, and what we tell them.

Pass B's five problems are one layer: an utterance or gesture arrives, something resolves (or does
not), and a reply claims something about it. Each section below pins one of those.

P5-CODE — COLOUR ROUTING (CD board id 3 §2, id 5 ruling A4)

    `is_color_term` used to return True if ANY token was a colour word. `denim` is a member of the
    `blue` and `indigo` families — it is a real colour name — so "Japanese raw denim" tested True,
    `classify_directions` routed it to the `color` class, `color` is not in STYLE_CLASSES, and the
    term landed at counted=False. The user asked for a FABRIC and the system heard a COLOUR.

    Observed on the R4 validation arc, state line verbatim:
        toward: Japanese raw denim → colour · 0 counted, NOT narrowed (needs 2)
    and the drop that followed replaced two selvedge jeans and an indigo chambray with a leather
    belt, a slub tee and a merino crew. Less denim-focused, from a request for more denim.

    The blast radius was never about denim: 10 of 15 realistic toward terms went the same way.

Fully offline + deterministic. No LLM, no SerpAPI, no DB.
Run:  cd backend && pytest tests/test_mart_r5_pass_b.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.color_vocab import is_color_term
from services.mart.harness.need_generator import classify_directions

# ---------------------------------------------------------------------------------------------
# P5-CODE — colour routing
# ---------------------------------------------------------------------------------------------

# THE BLAST-RADIUS SET, verbatim from the R5 Pass B step 10 report and re-run as the acceptance
# read (CD board id 3 §2: "report the 15-term set again after the fix, same terms"). Ten
# garment-bearing terms that were routed as colour, and five controls that were not — the controls
# are load-bearing, because a fix that simply weakened colour routing would leave them unchanged
# and still look like a pass.
_COLOUR_SWALLOWED = [
    "navy blazers",
    "olive chore coat",
    "denim jacket",
    "black leather boots",
    "cream knitwear",
    "camel overcoat",
    "japanese raw denim",
    "white sneakers",
    "brown suede chelsea boots",
    "grey flannel trousers",
]
_CONTROLS_UNCHANGED = {
    "more tailoring": "unresolved",
    "selvedge jeans": "unresolved",
    "workwear": "tag",
    "streetwear": "tag",
    "rugged workwear": "tag",
}


def test_a_garment_term_carrying_a_colour_word_is_not_a_colour_signal():
    """The ten that R5 Pass B measured leaving the style lane. Each names a garment; each merely
    CONTAINS a colour word. None of them is a colour signal."""
    got = classify_directions({"toward": _COLOUR_SWALLOWED})
    for term in _COLOUR_SWALLOWED:
        assert got[term]["class"] != "color", f"{term} still routed as colour: {got[term]}"


def test_those_same_terms_now_count_as_lane_signals():
    """Not routed as colour is only half of it. `color` is excluded from STYLE_CLASSES, so the
    defect's actual cost was `counted=False` — the term left the style lane, `_focus_directive`
    saw one fewer signal, and at fewer than two signals it emits no FEED FOCUS line at all. The
    fix is only a fix if these reach the lane."""
    got = classify_directions({"toward": _COLOUR_SWALLOWED})
    for term in _COLOUR_SWALLOWED:
        assert got[term]["counted"] is True, f"{term} still not counted: {got[term]}"


def test_the_controls_did_not_move():
    """A fix that closed this by disabling colour routing would pass the two tests above and be
    wrong. These five carry no colour word and must classify exactly as they did before."""
    got = classify_directions({"toward": list(_CONTROLS_UNCHANGED)})
    for term, expected in _CONTROLS_UNCHANGED.items():
        assert got[term]["class"] == expected, f"{term}: {got[term]['class']} != {expected}"


def test_a_bare_colour_still_routes_to_the_colour_channel():
    """THE GUARD ON THE FIX, and the reason it is a separate test from the three above (CD board
    id 3 §2a: "a bare colour term must still route to the colour channel — do not close this by
    disabling colour routing").

    Concrete colours, tone families, modifier-plus-colour phrases, and the verbose look-palette
    strings that `test_needgen_narrowing` already pins from the other side.
    """
    for term in (
        "navy",
        "olive",
        "camel",
        "cream",
        "charcoal",
        "burgundy",
        "indigo",
        "pastels",
        "earth tones",
        "muted neutrals",
        "faded indigo",
        "off white",
        "navy blue",
        "deep burgundy",
        "light grey",
        "muted neutrals: oatmeal, cream, stone, with a navy anchor",
    ):
        assert is_color_term(term), term


def test_bare_denim_is_a_fabric_not_a_shade():
    """The one bare term that changes channel, ruled explicitly rather than shipped quietly
    (Marcus via CD board id 5, ruling A4: "a user typing denim means the fabric").

    Pinned as its own test because it is the single edge that sits ON the constraint the test
    above enforces — a bare term, in the colour vocabulary, that must NOT route to colour. A
    future reader tempted to "restore" it should read that ruling first.
    """
    assert is_color_term("denim") is False
    # ...and the row itself is untouched: denim is still a member of the blue/indigo families for
    # the post-hoc palette match, which is what CD board id 3 §2b protected. Fix the mechanism,
    # not the row.
    from services.fashion.color_vocab import COLOR_FAMILY

    assert "denim" in COLOR_FAMILY["blue"]
    assert "denim" in COLOR_FAMILY["indigo"]


def test_the_two_garment_vocabularies_are_both_load_bearing():
    """`_names_a_garment` unions `has_garment_noun` and `canonical_category`, and the union is not
    belt-and-braces — each half uniquely catches two of the ten.

    If a later change drops one half, this fails with the specific terms that regressed rather
    than with a vague count.
    """
    import re

    from services.fashion.brand_graph_schema import canonical_category
    from services.mart.garment_vocab import has_garment_noun

    def by_category(t: str) -> bool:
        return any(canonical_category(tok) for tok in re.findall(r"[a-z]+", t.lower()))

    # Only the graph-category half sees these — neither `knitwear` nor `denim` is a head noun.
    for term in ("cream knitwear", "japanese raw denim"):
        assert not has_garment_noun(term) and by_category(term), term
    # Only the garment-noun half sees these — neither `coat` nor `overcoat` is a graph category.
    for term in ("olive chore coat", "camel overcoat"):
        assert has_garment_noun(term) and not by_category(term), term


# ---------------------------------------------------------------------------------------------
# B2 — the lexicon forgives phrasing (CD board id 5, ruling A3)
# ---------------------------------------------------------------------------------------------
#
# `expand_rejection("logos")` resolved to 14 brands; `expand_rejection("logo-heavy stuff")` resolved
# to nothing — while `logo-heavy` IS an authored alias. The user expressed a rejection the lexicon
# can enforce, phrased it in their own words, and got nothing.
#
# Measured against the six shipped rows: 8 of 25 realistic phrasings resolved before, 24 after.
# `logoed stuff` is the honest remaining miss — a morphological variant, not a wrapper.


def _resolved(term: str) -> bool:
    from services.fashion.rejection_lexicon import expand_rejection

    return bool(expand_rejection(term)["resolved"])


def test_wrapper_words_no_longer_block_an_authored_row():
    """Determiners, negation, intensifiers and filler head-nouns are content-free. Stripping them
    is what makes one authored row reach every way a user says it."""
    for term in (
        "logo-heavy stuff",
        "the logo-heavy stuff",
        "logo heavy stuff",  # the hyphen is on the AUTHORED side, not the query's
        "big logos",
        "loud logos",
        "logo stuff",
        "fast fashion stuff",
        "fast-fashion brands",
        "flashy stuff",
        "anything flashy",
        "too flashy",
        "fussy stuff",
        "boring stuff",
        "ornate details",
    ):
        assert _resolved(term), term


def test_a_category_constrained_rejection_does_not_expand_to_the_whole_row():
    """THE SAFETY PROPERTY, and the reason the wrapper lists contain no garment or material words.

    "flashy sneakers" is a rejection of a CATEGORY of flashy thing. Resolving it to the `flashy`
    row would prune eleven brands across every category the user never mentioned — far more than
    they asked for, and the exact over-reach class Marcus ruled against for `away` terms generally
    ("less should not mean none").
    """
    for term in (
        "flashy sneakers",
        "logo tees",
        "boring jeans",
        "basic denim jacket",
        "fast fashion jeans",
    ):
        assert not _resolved(term), term


def test_a_wrapper_only_phrase_resolves_to_nothing():
    """Stripping must not leave an empty key that matches everything."""
    for term in ("stuff", "the", "too", "nothing", "all the stuff"):
        assert not _resolved(term), term


def test_an_authored_key_still_resolves_literally_and_first():
    """The literal index is untouched: this change can only ever turn a MISS into a hit."""
    for term in ("logos", "logo-heavy", "fast fashion", "flashy", "fussy", "basic", "basics", "boring"):
        assert _resolved(term), term


def test_a_canon_collision_between_two_rows_resolves_to_neither():
    """Guard on future authoring. A canon key two different rows claim identifies neither, so it is
    dropped rather than resolved to whichever row loaded last — the same ruling `_resolve_card` took
    for an ambiguous card ref. Today's six rows collide on nothing, so this is built on a fixture."""
    import json
    import tempfile
    from pathlib import Path

    from services.fashion.rejection_lexicon import RejectionLexicon, expand_rejection

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "lex.jsonl"
        p.write_text(
            "\n".join(
                json.dumps(r)
                for r in (
                    {"term": "logos", "brands": ["supreme"]},
                    {"term": "the logo", "brands": ["bape"]},  # canonicalizes to "logo" as well
                )
            )
        )
        lex = RejectionLexicon(p)
        # Both authored keys still resolve literally...
        assert lex.resolve("logos") is not None
        assert lex.resolve("the logo") is not None
        # ...but the contested canon key resolves to neither, rather than to whichever loaded last.
        assert lex.resolve("big logo stuff") is None
        assert expand_rejection("big logo stuff", lexicon=lex)["resolved"] is False


# ---------------------------------------------------------------------------------------------
# B3 — brand resolved from the product, not the merchant (CD board id 5, ruling A2)
# ---------------------------------------------------------------------------------------------
#
# `catalog_mapper` writes the seller's DISPLAY NAME to `brand`, and a storefront display name
# carries its region. Measured over the 60 feed reports in `evals/`: `Sunspel US` appears 43 times,
# `Sunspel` once. `brand_slug("Sunspel US")` was '' — so the same brand was two ledger keys and the
# 43-count one wrote nothing at all.

# The ten region/punctuation variants observed in the harvest, with what each should fold to.
# `None` means "no fold available" and is as much a part of the acceptance read as the seven hits:
# the misses must be honest rather than guessed at.
_OBSERVED_VARIANTS = {
    "Sunspel US": "sunspel",
    "Drakes US": "drakes",
    "Kith Canada": "kith",
    "Schott N.Y.C.": "schott_nyc",
    "COS US": "cos",
    "Zara USA": "zara",
    "Belstaff US": "belstaff",
    "us.bape.com": None,  # domain form, not a display name
    "stussy.com": None,  # domain form
    "Dents US": None,  # genuinely off-graph brand — nothing to fold onto
}


def test_a_region_tagged_seller_name_folds_onto_its_graph_brand():
    from services.fashion.brand_graph import brand_slug
    from services.mart.harness.brands import canonical_brand_name

    for observed, expected_slug in _OBSERVED_VARIANTS.items():
        got = brand_slug(canonical_brand_name(observed))
        assert got == (expected_slug or ""), f"{observed} -> {got!r}, expected {expected_slug!r}"


def test_sunspel_is_one_ledger_key_not_two():
    """The sharpest number in the step 7 harvest, as an assertion: 43 cards under one spelling and
    1 under another must reach the SAME score target, or every like on the 43 is dropped."""
    from services.mart.harness.brands import canonical_brand_name
    from services.mart.harness.mart import _score_targets

    a = _score_targets(canonical_brand_name("Sunspel US"), brand_only=True)
    b = _score_targets(canonical_brand_name("Sunspel"), brand_only=True)
    assert a == b == [("brand", "sunspel")]


def test_a_name_the_graph_already_agrees_with_is_returned_untouched():
    """The fold can only turn an unresolvable name into a resolvable one. It must never rewrite a
    brand the graph already knows — including one whose own name ends in a region-shaped token."""
    from services.mart.harness.brands import canonical_brand_name

    for name in ("Sunspel", "Taylor Stitch", "Alex Mill", "Kith", "New Balance"):
        assert canonical_brand_name(name) == name


def test_an_off_graph_merchant_is_left_alone_rather_than_guessed_at():
    from services.mart.harness.brands import canonical_brand_name

    for name in ("6pm.com", "Emporio Armani", "Walmart - LLBB CORP INC", "Joy-Per's Shoes"):
        assert canonical_brand_name(name) == name


def test_the_catalog_and_open_web_paths_both_fold():
    """The reason this is a mechanism and not a Catalog-scoped alias list: `COS US` and `Zara USA`
    arrive on the SerpAPI path, which no alias list scoped to the 30 gated shop GIDs would reach."""
    from services.mart.harness.brands import resolve_brand

    catalog = {"engine": "catalog", "brand": "Sunspel US", "source": "Sunspel US", "title": "The Riviera Polo"}
    assert resolve_brand(catalog) == "Sunspel"
    open_web = {"engine": "serpapi", "brand": "", "source": "COS US", "title": "Relaxed Merino Crew"}
    assert resolve_brand(open_web) == "COS"


def test_the_title_derived_path_is_untouched():
    """B3 folds SOURCE-derived names only. A title that the graph matches still wins outright —
    this is the New Balance case from the step 7 report, which resolved despite a 6pm.com source
    and is the evidence that brand comes from the product and not the merchant."""
    from services.mart.harness.brands import resolve_brand

    row = {"engine": "serpapi", "brand": "", "source": "6pm.com", "title": "New Balance 990v6 Made in USA"}
    assert resolve_brand(row) == "New Balance"


def test_an_off_graph_brand_still_writes_nothing_to_the_brand_channel():
    """CD board id 3 §3 as amended: write nothing where nothing resolves. A brand with no graph row
    gets NO brand key from a card gesture — and after B3 it still writes none, because the fold has
    nothing to fold onto. Pinned so a later widening of the fold cannot quietly start attaching
    scores to merchants.

    BGX: `Danner` WAS this fixture's lead example and is now IN the graph (595bc9d0, the 30
    founder-approved brands), so it stopped being off-graph and the assertion started failing for
    the right reason — the brand resolves now. Dropped from the list rather than the list being
    weakened. This is the fixture-revocation pattern again: a fixture chosen because a brand was
    ABSENT is a fixture an authoring pass can silently revoke, so the guard below asserts the
    premise instead of assuming it."""
    from services.fashion.brand_graph import get_brand_graph
    from services.mart.harness.brands import canonical_brand_name
    from services.mart.harness.mart import _score_targets

    off_graph = ("Emporio Armani", "Huckberry", "6pm.com")
    known = get_brand_graph().brands
    # The premise, asserted rather than assumed — if a later pass authors one of these, THIS fails
    # by name instead of the assertion below failing with no explanation.
    for name in off_graph:
        assert canonical_brand_name(name) not in known, f"{name} is in the graph now — re-point this fixture"
    for name in off_graph:
        assert _score_targets(canonical_brand_name(name), brand_only=True) == []


# ---------------------------------------------------------------------------------------------
# B4 — the reply says what actually resolved (CD board id 3 §4, amended by id 5 ruling A1)
# ---------------------------------------------------------------------------------------------
#
# `_feedback_reply` was built from the classifier's terms alone, so it said "leaning more into X"
# whether X had moved anything or not. `_score` RETURNS the targets it landed on and
# `apply_feedback` discarded that return at all three call sites.
#
# Both halves of the acceptance criterion are pinned here: no reply claims a steer for a term that
# resolved to nothing, AND no reply denies a steer for a term that is carried.

import asyncio  # noqa: E402

from services.mart.harness.mart import Mart  # noqa: E402

_PROFILE = {
    "gender": "men",
    "taste_identity": "heritage menswear",
    "preferences": [],
    "rejections": [],
    "owns": [],
}


def _reply(parsed: dict) -> str:
    """Drive `apply_feedback` with a FROZEN classifier response, so this is offline and exercises
    the real write path rather than `_feedback_reply` in isolation."""
    import json

    async def _completer(_prompt: str) -> str:
        return json.dumps(parsed)

    async def _run() -> str:
        m = Mart(_PROFILE, feedback_completer=_completer)
        m.feed = {"feed": []}
        turn = await m.apply_feedback("frozen", regen_now=False)
        return str(turn["reply"])

    return asyncio.run(_run())


def _t(term: str, strength: str = "strong") -> dict:
    return {"term": term, "strength": strength}


def test_a_term_that_moved_a_brand_score_is_claimed_outright():
    assert _reply({"toward": [_t("Uniqlo")], "away": [], "target_negative": []}) == (
        "Got it — leaning more into Uniqlo."
    )


def test_a_fully_resolved_message_is_byte_identical_to_before():
    """The change is additive. A message whose every term moves a score target must produce exactly
    the sentence it produced before B4, or this is a copy rewrite wearing an honesty fix."""
    assert _reply({"toward": [_t("classic")], "away": [_t("streetwear")], "target_negative": []}) == (
        "Got it — leaning more into classic and dialing back the streetwear."
    )


def test_a_carried_term_is_not_denied():
    """THE MIRROR HALF, and the reason the one-read version of this ruling was withdrawn.
    `scarves` returns [] from `_score` and is a counted lane signal that reaches the generation
    prompt. Telling the user it did nothing would be the same defect pointing the other way."""
    got = _reply({"toward": [_t("scarves")], "away": [], "target_negative": []})
    assert "leaning more into" not in got  # not over-claimed
    # R5 Pass F. Two changes land on this line and both strengthen it. F0b moved `scarves` out of
    # the hedged bucket entirely — it routes to the scarves slot, so it is now an unhedged claim —
    # and board id 32 ruling 1 replaced "steer" with a human verb. The property this test exists for
    # is unchanged and now holds more strongly: the term is named and it is not denied.
    assert "scarves" in got and "find some scarves" in got  # not denied either
    assert "pin to a category" not in got  # and no longer even hedged


def test_the_hedge_does_not_claim_to_know_what_the_term_was():
    """An off-graph BRAND and an unresolved STYLE PHRASE are indistinguishable at reply time — the
    only mechanism that could tell them apart is the graph lookup that just returned nothing. One
    sentence has to be true of both, so it must not name a kind."""
    brandish = _reply({"toward": [_t("Danner")], "away": [], "target_negative": []})
    phrase = _reply({"toward": [_t("elevated basics")], "away": [], "target_negative": []})
    assert brandish.replace("Danner", "X") == phrase.replace("elevated basics", "X")


def test_a_rejection_that_resolved_to_nothing_is_not_announced_as_a_positive_steer():
    """Case A, end to end. "I do not like Uniqlo, their shirts do not fit me, stop showing me
    Uniqlo" parses to away=[Uniqlo/eliminate] + target_negative=[shirts]. Uniqlo moves a brand
    score; `shirts` moves nothing and resolves to nothing in the rejection lexicon either.

    The reply must claim enforcement for the one that resolved and NOT promise more of the one that
    did not — "I'll steer with shirts" for a term the user rejected reads as a promise to show more
    of it, which is the same over-claim in a new place."""
    got = _reply({"toward": [], "away": [_t("Uniqlo", "eliminate")], "target_negative": ["shirts"]})
    assert "dialing back the Uniqlo" in got
    # Wording moved at board id 32 ruling 1. The property is the load-bearing half: a term the user
    # REJECTED must never be phrased as a promise to show more of it, whatever the verb is.
    assert "ease off shirts" in got
    assert "toward shirts" not in got
    assert "find some shirts" not in got


def test_a_colour_is_neither_claimed_as_a_lane_nor_called_a_miss():
    """DEVIATION FROM THE RULING AS WRITTEN, pinned so it is visible rather than smuggled. Ruling
    A1 defines bucket 3 as "no score target, counted=FALSE — the honest miss". A colour term
    satisfies that literally and is NOT a miss: `effective_profile` routes it to `preferred_colors`,
    which `need_generator._color_guidance` reads. Under the literal rule "more navy" would be told
    it did nothing."""
    got = _reply({"toward": [_t("navy")], "away": [], "target_negative": []})
    assert "colour" in got and "navy" in got.lower()
    assert "leaning more into" not in got


def test_a_message_that_produced_no_signal_at_all_still_says_so():
    assert _reply({"toward": [], "away": [], "target_negative": []}) == "I can't handle a request like that just yet."


def test_resolution_is_optional_and_defaults_to_the_old_sentence():
    """Every caller that does not pass a resolution map — and every existing test — must get the
    byte-identical string it got before."""
    from services.mart.harness.mart import _feedback_reply

    assert _feedback_reply(["a"], ["b"]) == "Got it — leaning more into a and dialing back the b."
    assert _feedback_reply([], []) == "I can't handle a request like that just yet."


# ---------------------------------------------------------------------------------------------
# P2 Case A — the classifier separates the target span from the reason span
# ---------------------------------------------------------------------------------------------
#
# "I do not like Uniqlo, their shirts do not fit me" wrote a rejection for `shirts` — the REASON
# span — into `target_negative`, which is W_ELIMINATION by assignment, the harshest channel there
# is. And "running shoes that work for flat feet" welded the reason onto the term
# ("running shoes for flat feet"), producing a ledger key that resolves to nothing anywhere.
#
# Opposite errors, one root cause: the prompt had no notion of a target versus a justification.
#
# THIS IS A PROMPT CHANGE, so the behaviour it buys is measured against a live classifier and
# reported on the board, not asserted here — a unit test cannot pin a model. What IS pinned here is
# that the axis is PRESENT in the prompt, so a later edit cannot silently drop it and leave the
# board's before/after table describing a prompt that no longer exists.


def test_the_prompt_carries_a_target_versus_reason_axis():
    from services.mart.harness.mart import build_feedback_prompt

    p = build_feedback_prompt("anything")
    assert "STEP 0 — SEPARATE THE TARGET FROM THE REASON" in p
    assert "ONLY THE TARGET BECOMES A TERM" in p
    # The two observed inversions are carried as worked examples, because they are the cases the
    # axis exists for and a rule without its example measured worse.
    assert "DO NOT emit shirts" in p
    assert '"running shoes for flat feet"' in p


def test_the_prompt_says_an_ask_is_a_positive():
    """Probe 7 ("Show me boots that work for wide feet") returned COMPLETELY EMPTY, 3/3 — a clean
    request produced no signal at all. A total no-op is a distinct failure from a wrong parse."""
    from services.mart.harness.mart import build_feedback_prompt

    p = build_feedback_prompt("anything")
    assert "ASKING FOR SOMETHING IS WANTING MORE OF IT" in p
    assert "Never return an empty result" in p


def test_the_prompt_is_still_pure_and_cacheable():
    """`build_feedback_prompt` doubles as a cache key. Adding a step must not make it
    non-deterministic."""
    from services.mart.harness.mart import build_feedback_prompt

    a = build_feedback_prompt("less denim", feed_brands=["Uniqlo", "Sunspel"])
    b = build_feedback_prompt("less denim", feed_brands=["Uniqlo", "Sunspel"])
    assert a == b
    assert build_feedback_prompt("less denim") != a  # the feed context still varies it
