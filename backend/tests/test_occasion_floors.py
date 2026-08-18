"""THE NO-PHOTO GATE — board #581 §1, and it is the acceptance test for the whole recalibration.

    THE FLOOR MUST BE COMPUTABLE WITHOUT SEEING THE PHOTO.

Not a style preference. The defect this replaces is one specific failure, measured at #580: THE
READ graded biz_casul against "interviews WHERE A SUIT IS NOT EXPLICITLY EXPECTED" — it read the
outfit, inferred a lenient reading of the occasion from it, and then judged the outfit against that.
The floor was derived from the thing it was meant to judge. Same class of violation as #342: taste
cannot touch the verdict because taste is downstream of it, and the outfit cannot touch the floor
for exactly the same reason.

So every test in this file runs with NO IMAGE IN HAND. If a change to the floor layer cannot be
graded here, it has not implemented the spec.
"""

from __future__ import annotations

from services.reasoner.floors import (
    FLOOR_BUCKETS,
    FloorCheck,
    FloorSpec,
    OccasionFloor,
    find_override,
    is_replacement,
    should_ask,
    worst_check,
)


def _check(bucket: str, satisfied=(), missing=(), disq=()) -> FloorCheck:
    return FloorCheck(
        bucket=bucket,
        satisfied=list(satisfied),
        missing=list(missing),
        disqualifiers_present=list(disq),
    )


# --------------------------------------------------------------------------------------------
# The bucket vocabulary
# --------------------------------------------------------------------------------------------
def test_the_buckets_are_ordered_and_can_express_the_case_that_broke():
    """Ordered least to most formal, because 'do the plausible floors span more than one bucket' is
    a distance question and the ask trigger is computed from it.

    business_formal is not decoration: the old set was (formal, business_casual, casual), and a bank
    interview sits between two of them. With nowhere to put it the model free-formed the bar, which
    is how it ended up grading against 'interviews where a suit is not explicitly expected'."""
    assert FLOOR_BUCKETS == ("casual", "business_casual", "business_formal", "formal")
    assert FLOOR_BUCKETS.index("business_casual") < FLOOR_BUCKETS.index("business_formal")


# --------------------------------------------------------------------------------------------
# The override tier — empty at v1, and that is the shipping path
# --------------------------------------------------------------------------------------------
def test_the_override_file_is_empty_and_that_is_the_v1_path():
    """Floors are generated; this file is the exception list. An empty result here means every
    occasion goes to generation, which is exactly what v1 ships."""
    assert find_override("a job interview at a bank") is None
    assert find_override("a black tie wedding") is None


def test_an_override_row_wins_and_matching_survives_punctuation():
    """When Marcus does author a row it must beat generation — that is the whole point of the tier
    — and it must not miss because the user's phrasing carried a capital or a stray comma."""
    from services.reasoner import floors

    rows = [
        {
            "occasion": "tech company interview",
            "aliases": ["interview at a tech company"],
            "plausible": [{"bucket": "business_casual", "required": ["a clean collar"], "disqualifying": ["a tie"]}],
        }
    ]
    original = floors._load_overrides
    floors._load_overrides = lambda: rows
    try:
        for phrasing in ("tech company interview", "Tech Company Interview!", "interview at a tech company"):
            got = find_override(phrasing)
            assert got is not None, phrasing
            assert got.source == "override"
            assert got.resolved.bucket == "business_casual"
            assert "a tie" in got.resolved.disqualifying  # the founder view a base model gets wrong
    finally:
        floors._load_overrides = original


def test_a_malformed_override_row_cannot_break_every_other_occasion():
    """One bad line in a curated file must not take the floor layer down for every user."""
    from services.reasoner import floors

    original = floors._OVERRIDES_PATH
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "occasion_floors.jsonl"
        p.write_text('{"occasion": "x", NOT JSON\n{"occasion": "gala", "plausible": [{"bucket": "formal"}]}\n')
        floors._OVERRIDES_PATH = p
        try:
            assert find_override("gala") is not None
        finally:
            floors._OVERRIDES_PATH = original


# --------------------------------------------------------------------------------------------
# is_replacement — the bridge fix, checked against CD's own hand labels
# --------------------------------------------------------------------------------------------
def test_a_disqualifier_is_a_replacement_and_keeps_the_veto():
    """gym clothes at a black tie wedding. A disqualifier must be REMOVED, so the outfit does not
    survive the fix — and this is the archetype config names for the rule and the case Marcus
    explicitly kept 'no' for."""
    assert is_replacement(_check("formal", satisfied=["shoes"], disq=["athletic wear"])) is True


def test_a_missing_requirement_is_an_addition_and_softens():
    """biz_casul at a black tie gala: no disqualifier, and the trousers and shoes still serve. The
    fix is 'add a tuxedo jacket', so the outfit survives it -> borderline, not a flat no."""
    assert is_replacement(_check("formal", satisfied=["dress trousers"], missing=["a tuxedo jacket"])) is False


def test_satisfying_nothing_is_a_replacement_even_without_a_disqualifier():
    """The case none of us listed at #579: black_tank at a black tie wedding. No disqualifier, but
    nothing required is present either, and calling that an 'addition' would describe a complete
    change of clothes as putting a jacket on."""
    assert is_replacement(_check("formal", satisfied=[], missing=["a tuxedo", "a bow tie"])) is True


def test_a_passing_outfit_is_never_a_replacement():
    assert is_replacement(_check("business_casual", satisfied=["a collar", "clean shoes"])) is False


# --------------------------------------------------------------------------------------------
# should_ask — the #591 bound. Both conditions, or Eura becomes an interrogator.
# --------------------------------------------------------------------------------------------
def test_it_asks_when_the_answer_actually_depends_on_the_answer():
    """'the office' with no occupation on file spans business_casual to business_formal, and
    biz_casul clears one while failing the other. The question changes the verdict, so ask.

    This is the rule-10 case that fires 0/4 today despite the rule being fully written in the
    prompt — the layer does not know that it does not know."""
    floor = OccasionFloor(
        occasion="the office",
        plausible=[FloorSpec("business_casual"), FloorSpec("business_formal")],
        hinges_on="workplace formality",
    )
    checks = [_check("business_casual", satisfied=["a collar"]), _check("business_formal", missing=["a jacket"])]
    assert should_ask(floor, checks) is True


def test_it_does_not_ask_when_the_answer_would_not_change():
    """'a night out' is under-specified too. If every vague occasion fired a question Eura would be
    an interrogator, and probe-before-prescribe is ratified as THE ONE EXCEPTION to act-first, not a
    default. Spanning buckets is necessary and NOT sufficient."""
    floor = OccasionFloor(
        occasion="a night out",
        plausible=[FloorSpec("casual"), FloorSpec("business_casual")],
        hinges_on="venue formality",
    )
    both_pass = [_check("casual", satisfied=["a collar"]), _check("business_casual", satisfied=["a collar"])]
    assert should_ask(floor, both_pass) is False

    both_fail = [_check("casual", missing=["a top"]), _check("business_casual", missing=["a top"])]
    assert should_ask(floor, both_fail) is False


def test_an_unambiguous_occasion_never_asks():
    """One bucket means nothing to resolve, whatever the checklist says."""
    floor = OccasionFloor(occasion="a black tie wedding", plausible=[FloorSpec("formal")])
    assert should_ask(floor, [_check("formal", missing=["a tuxedo"])]) is False


# --------------------------------------------------------------------------------------------
# worst_check — which bar applies when we are not asking
# --------------------------------------------------------------------------------------------
def test_the_stricter_reading_wins_when_the_verdict_is_the_same_either_way():
    """With the ask trigger already handling 'the answer differs', a remaining span means the
    verdict holds either way — so taking the more formal reading is the safe direction for a floor
    and costs nothing."""
    checks = [_check("casual", satisfied=["a top"]), _check("business_formal", satisfied=["a top"])]
    assert worst_check(checks).bucket == "business_formal"
    assert worst_check([]) is None


def test_resolution_shape_holds_without_any_image():
    """The invariant itself, stated as a test: an occasion resolves to a floor with no photo, no
    garment list and no model output anywhere in the call."""
    floor = OccasionFloor(occasion="a funeral", plausible=[FloorSpec("formal", required=["dark tailoring"])])
    assert floor.resolved is not None and floor.resolved.bucket == "formal"
    assert floor.spans_buckets is False
    assert floor.to_dict()["plausible"][0]["required"] == ["dark tailoring"]


# ---------------------------------------------------------------------------
# `replaces` — the funeral case (board #3 follow-up, audit photo 8)
# ---------------------------------------------------------------------------
# "This is almost there — tuck the shirt into the trousers before the jacket goes back on", said
# about a jacket and cargo trousers at a funeral service. Marcus: "it should just say this is not
# appropriate for a funeral service, period."
#
# is_replacement was asking the right question and had nothing to answer it with, so it guessed from
# whether ANYTHING was satisfied. The jacket satisfied "a jacket", so the guess said "he can add his
# way out of this" and the veto rode entirely on the generated floor happening to enumerate cargo
# trousers as disqualifying. The floor now declares which requirements adding cannot reach.


def _formal_floor(**kw):
    from services.reasoner.floors import FloorSpec, OccasionFloor

    return OccasionFloor(occasion="a funeral service", plausible=[FloorSpec("formal", **kw)])


def test_a_missing_replacement_requirement_is_not_bridgeable():
    """PHOTO 8. Partially right — the jacket satisfies something — but what is missing has to
    replace what he is already wearing, so no addition reaches it."""
    from services.reasoner.floors import FloorCheck, is_replacement

    spec = _formal_floor(
        required=["dark tailoring", "dress shoes"], replaces=["dark tailoring", "dress shoes"]
    ).plausible[0]
    check = FloorCheck(bucket="formal", satisfied=["a jacket"], missing=["dark tailoring"], disqualifiers_present=[])
    assert is_replacement(check, spec) is True


def test_a_missing_ADDITION_requirement_stays_bridgeable():
    """THE OTHER HALF, and the reason this is not just 'missing anything at a coded room is a no'.
    A tie goes on over the shirt he is wearing. "Nearly there, add a tie" is the honest answer, and
    a fix that collapsed this into a hard no would be worse than the defect it replaced."""
    from services.reasoner.floors import FloorCheck, is_replacement

    spec = _formal_floor(required=["a tie", "a suit"], replaces=["a suit"]).plausible[0]
    check = FloorCheck(bucket="business_formal", satisfied=["a suit"], missing=["a tie"], disqualifiers_present=[])
    assert is_replacement(check, spec) is False


def test_replaces_matches_verbatim_text_case_and_space_insensitively():
    """Step 3 is told to quote requirement text VERBATIM into missing, so the match only has to
    survive case and whitespace — not paraphrase. Asserted so nobody loosens it into a fuzzy match."""
    from services.reasoner.floors import FloorCheck, is_replacement

    spec = _formal_floor(required=["Dark Tailoring"], replaces=["Dark Tailoring"]).plausible[0]
    assert is_replacement(FloorCheck(bucket="formal", satisfied=["a jacket"], missing=["  dark   tailoring "]), spec)
    # ...and a requirement that merely CONTAINS the words is not the same requirement.
    assert not is_replacement(
        FloorCheck(bucket="formal", satisfied=["a jacket"], missing=["dark tailoring or a dark suit"]), spec
    )


def test_absent_replaces_reproduces_the_old_behaviour_exactly():
    """The safe default. A step-1 response without the key, an override row without it, and a spec
    that was never given one must all behave the way they did before this field existed."""
    from services.reasoner.floors import FloorCheck, is_replacement

    spec = _formal_floor(required=["dark tailoring"]).plausible[0]
    partially_right = FloorCheck(bucket="formal", satisfied=["a jacket"], missing=["dark tailoring"])
    satisfies_nothing = FloorCheck(bucket="formal", satisfied=[], missing=["dark tailoring"])
    disqualified = FloorCheck(bucket="formal", satisfied=["a jacket"], disqualifiers_present=["gym shorts"])
    assert is_replacement(partially_right, spec) is False  # the old guess, unchanged
    assert is_replacement(satisfies_nothing, spec) is True  # the black_tank clause, unchanged
    assert is_replacement(disqualified, spec) is True  # the disqualifier clause, unchanged
    assert is_replacement(partially_right, None) is False  # and with no spec at all


def test_the_funeral_turn_reaches_disposition_no_end_to_end():
    """The whole join, because the defect was only visible at the end of it: floor fold -> occasion
    fit -> disposition. This is the assertion that would have caught photo 8."""
    from services.reasoner.config import derive_disposition
    from services.reasoner.floors import FloorCheck
    from services.reasoner.pipeline import apply_floor
    from services.reasoner.schema import SituationBlock

    floor = _formal_floor(required=["dark tailoring", "dress shoes"], replaces=["dark tailoring", "dress shoes"])
    check = FloorCheck(bucket="formal", satisfied=["a jacket"], missing=["dark tailoring"], disqualifiers_present=[])
    situation = SituationBlock(occasion_fit="borderline", what_clashes="", bridge="")
    apply_floor(situation, floor, [check])
    assert situation.occasion_fit == "off"
    assert derive_disposition(occasion_fit=situation.occasion_fit, max_break_severity="major") == "no"


def test_replaces_is_dropped_when_it_is_not_a_declared_requirement():
    """`replaces` can only ever HARDEN the read, so it is the strict half of the contract: a model
    naming a replacement it never required would otherwise smuggle in a veto for something the floor
    does not actually demand."""
    from services.reasoner.phases import floor_spec_from_payload

    spec = floor_spec_from_payload({"bucket": "formal", "required": ["a suit"], "replaces": ["a helmet", "a suit"]})
    assert spec.replaces == ["a suit"]
    assert floor_spec_from_payload({"bucket": "formal", "required": ["a suit"]}).replaces == []
