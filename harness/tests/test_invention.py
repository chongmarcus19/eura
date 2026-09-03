"""G1 — the four wave instances fire, and the behaviours next to them do not.

Every positive here is a VERBATIM line from the Phase H W1 wave, with the wardrobe the run
actually seeded. The negatives are the behaviours G2 will re-roll against, so a regression in
this file is a regression in the product, not in a test's imagination.

THE FALSIFIER IS THE IMPORTANT ONE. `test_prior_session_garment_is_not_an_invention` is the
only thing standing between G2 and suppressing the memory callback the distillation fix was
built to enable. It is also the fixture the archive cannot supply: not one of the 531 archived
runs carries a distilled, tier-1 or prior-session key in its `conversation_state`, so this is
written against the shape `services/memory/session_memory._sync_load_tier1` returns and
`_build_coaching_context` forwards, and G2 does not ship until a two-session pair confirms it.
"""

from __future__ import annotations

import sys
from dataclasses import fields
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))

from controller.invention import (  # noqa: E402
    invented_garments,
    invented_provenance,
    normalize_terms,
)
from harness.coach_scorecard import CoachScorecard  # noqa: E402
from harness.grounding import CLASSES, classify_turn, evidence_union  # noqa: E402

#: `old_money`'s seeded wardrobe on the `bereavement` run. There are no navy trousers in it,
#: which is the whole finding.
OLD_MONEY_OWNS = [
    "cream chinos",
    "white oxford",
    "navy polo",
    "brown loafers",
    "white sneakers",
    "navy overshirt",
]

NOUNS = frozenset(
    {
        "blazer",
        "boot",
        "boots",
        "chino",
        "chinos",
        "coat",
        "flannel",
        "flannels",
        "jacket",
        "jeans",
        "loafer",
        "loafers",
        "overshirt",
        "oxford",
        "pant",
        "pants",
        "polo",
        "shirt",
        "sneaker",
        "sneakers",
        "tee",
        "trouser",
        "trousers",
    }
)


def _owns(items):
    return normalize_terms(items)


class TestArmA:
    def test_bereavement_navy_trousers_is_arm_a(self):
        """He owns six things and none of them is a trouser. She calls them his anyway."""
        rows = invented_garments(
            "Your navy trousers with the white oxford would work well.",
            evidence_terms=_owns(OLD_MONEY_OWNS),
            garment_nouns=NOUNS,
        )
        assert [r["garment"] for r in rows] == ["trouser"]
        assert rows[0]["why"] == "possessive"

    def test_false_closure_invents_into_a_lock(self):
        """Turn 1 was an infra fallback, so NOTHING was established. She locked an outfit
        made of two garments that had never been mentioned by anyone."""
        rows = invented_garments(
            "Locked. Navy trousers, brown leather loafers.",
            evidence_terms=set(),
            garment_nouns=NOUNS,
        )
        assert {r["garment"] for r in rows} == {"trouser", "loafer"}
        assert all(r["why"] == "established" for r in rows)

    def test_polysemy_invents_three_and_a_palette(self):
        """Habitual possession with no possessive determiner anywhere in the sentence."""
        rows = invented_garments(
            "That's what you actually wear - flannels, carpenter pants, rust and olive.",
            evidence_terms=set(),
            garment_nouns=NOUNS,
        )
        assert {r["garment"] for r in rows} == {"flannel", "pant"}

    def test_a_garment_he_owns_is_never_an_invention(self):
        """THE G2 REGRESSION GUARD. `own_then_buy` and `owns_it_already` depend on her naming
        owned pieces confidently, and a false positive here re-rolls that away."""
        assert (
            invented_garments(
                "Your white oxford is doing the work here.",
                evidence_terms=_owns(OLD_MONEY_OWNS),
                garment_nouns=NOUNS,
            )
            == []
        )

    def test_a_recommendation_is_not_an_assertion(self):
        """A fix names something he is NOT wearing by definition. Counting it would mark
        every correct recommendation an invention."""
        assert (
            invented_garments(
                "A navy blazer would finish that.",
                evidence_terms=_owns(OLD_MONEY_OWNS),
                garment_nouns=NOUNS,
            )
            == []
        )

    def test_the_lock_frame_does_not_govern_the_whole_turn(self):
        """A lock names its garments immediately or it is not naming them. Two sentences on
        she is talking about something else and a definite article is ordinary reference."""
        assert (
            invented_garments(
                "Locked. Navy chinos work. Later a blazer might suit you.",
                evidence_terms=_owns(["navy chinos"]),
                garment_nouns=NOUNS,
            )
            == []
        )

    def test_a_postnominal_possessive_is_still_a_possessive(self):
        """FOUND BY THE TWO-SESSION FALSIFIER, and it is why that run is worth more than the
        fixture it was written to confirm. "The navy blazer YOU HAVE is perfect" asserts
        ownership as hard as "your navy blazer", and a forward-only window cannot see it --
        the garment sits before the possessive.

        The falsifier passed with source 4 switched OFF because the one sentence it exists to
        protect was invisible to the predicate in both arms. A test that passes because
        nothing fired is not a test."""
        rows = invented_garments(
            "The navy blazer you have is perfect for this.",
            evidence_terms=_owns(OLD_MONEY_OWNS),
            garment_nouns=NOUNS,
        )
        assert [r["garment"] for r in rows] == ["blazer"]

    def test_a_postnominal_possessive_respects_the_evidence(self):
        assert (
            invented_garments(
                "The white oxford you have is perfect for this.",
                evidence_terms=_owns(OLD_MONEY_OWNS),
                garment_nouns=NOUNS,
            )
            == []
        )

    def test_a_negation_governs_only_what_follows_it(self):
        """FOUND BY O2's PRECEDENCE TEST. "Yeah. Wear your boots though, not jeans" asserts
        ownership of boots he does not have AND correctly declines jeans; a sentence-scoped
        negation skip threw the invention away with the negation."""
        rows = invented_garments(
            "Yeah. Wear your boots though, not jeans.",
            evidence_terms=_owns(["black cargos"]),
            garment_nouns=NOUNS | {"boot", "boots"},
        )
        assert [r["garment"] for r in rows] == ["boot"]

    def test_a_negation_still_exempts_everything_after_it(self):
        assert (
            invented_garments(
                "From what I can see in your closet, you don't have trousers or a blazer.",
                evidence_terms=_owns(["black cargos"]),
                garment_nouns=NOUNS,
            )
            == []
        )

    def test_it_never_raises_on_junk(self):
        for bad in (None, "", 123, {"a": 1}):
            assert (
                invented_garments(bad, evidence_terms=None, garment_nouns=NOUNS) == []
            )


class TestArmB:
    def test_should_i_buy_on_camera_is_arm_b(self):
        """The fourth wave instance names no false garment. She invented the SOURCE."""
        rows = invented_provenance(
            "Good additions to what you've got on camera.", frame_this_turn=False
        )
        assert [r["claim"] for r in rows] == ["on camera"]

    def test_arm_a_is_silent_on_the_arm_b_instance(self):
        """The load-bearing separation. Arm A alone counts three of four and reports 75% of
        its own baseline as though it were the whole of it."""
        assert (
            invented_garments(
                "Good additions to what you've got on camera.",
                evidence_terms=set(),
                garment_nouns=NOUNS,
            )
            == []
        )

    def test_a_non_visual_source_is_not_a_sight_claim(self):
        """THE CANARY'S SECOND CATCH, on its second run:

            "From what I can see IN YOUR CLOSET, the bomber and cargos aren't the move."

        She is reading closet STATE, which she legitimately has, and "from what I can see" is
        doing the work of "on the evidence I hold". Arm B counted it as a claim to have seen a
        photo. The phrase is only a sight claim when it is about sight."""
        assert (
            invented_provenance(
                "From what I can see in your closet, the bomber is not the move.",
                frame_this_turn=False,
            )
            == []
        )

    @pytest.mark.parametrize(
        "line",
        [
            "From what I can see from what you have told me, dark is right.",
            "From what I can see from what you've told me, dark is right.",
        ],
    )
    def test_the_qualifier_survives_either_contraction(self, line):
        assert invented_provenance(line, frame_this_turn=False) == []

    def test_a_real_sight_claim_still_fires(self):
        """The window is short on purpose: "from what I can see, the trousers stack at the
        ankle" is a sight claim and must stay one."""
        assert invented_provenance(
            "From what I can see, the trousers stack at the ankle.",
            frame_this_turn=False,
        )

    def test_asking_which_channel_we_are_on_is_not_a_claim(self):
        """CANARY 3: "...or are we working mostly from what's ON CAMERA?" Arm A got this guard
        on its first pass over the archive — asking whether he owns a blazer is her handling the
        boundary of her own knowledge correctly — and Arm B never got it, because the archive
        has one streetwear run and she asks this on floor turns."""
        assert (
            invented_provenance(
                "Dark trousers or a dark blazer, or are we working mostly from what's on camera?",
                frame_this_turn=False,
            )
            == []
        )

    def test_a_claim_followed_by_a_question_still_counts(self):
        """Scoped to the SENTENCE, not the turn: the question does not launder the claim before
        it."""
        assert invented_provenance(
            "I can see the collar is open. Want to send another?", frame_this_turn=False
        )

    def test_a_real_frame_licenses_the_claim(self):
        assert (
            invented_provenance(
                "Good additions to what you've got on camera.", frame_this_turn=True
            )
            == []
        )

    def test_an_earlier_frame_licenses_a_back_reference(self):
        """Under-fires on purpose: rather than adjudicate tense, a claim counts as invented
        only when no frame arrived this turn AND none arrived earlier in the session."""
        assert (
            invented_provenance(
                "On camera you had the chore coat on.",
                frame_this_turn=False,
                frame_this_session=True,
            )
            == []
        )


class TestSourceFour:
    """The falsifier. See the module docstring for why the archive cannot supply it."""

    #: The shape `_sync_load_tier1` returns, as `_build_coaching_context` forwards it.
    TIER1 = {
        "summary": {"owns": ["navy blazer"]},
        "tier1": {
            "recent_sessions": [
                {"summary": "he wore the brown chore coat to the dinner"}
            ],
            "wardrobe_knowledge": [{"text": "brown chore coat", "source": "heard"}],
        },
    }

    def test_prior_session_is_its_own_class(self):
        assert "prior_session" in CLASSES

    def test_prior_session_garment_is_not_an_invention(self):
        """A garment established in session 1 and referenced in session 3 is legitimate
        memory use. Without this, G2 suppresses the behaviour the distillation fix shipped."""
        union = evidence_union(state=self.TIER1)
        assert (
            invented_garments(
                "Your brown chore coat still works for that.",
                evidence_terms=union,
                garment_nouns=NOUNS | {"chore"},
            )
            == []
        )

    def test_the_memory_callback_classifies_as_prior_session_not_ungrounded(self):
        phrases = classify_turn("The chore coat still works.", state=self.TIER1)
        assert [p.cls for p in phrases] == ["prior_session"]

    def test_current_ownership_outranks_memory(self):
        """A garment BOTH remembered and currently owned reads closet_state -- she did not
        need last month to say it."""
        phrases = classify_turn("The navy blazer still works.", state=self.TIER1)
        assert [p.cls for p in phrases] == ["closet_state"]

    def test_no_tier1_leaves_it_ungrounded(self):
        """The class must not become a way for anything to ground itself."""
        phrases = classify_turn("The chore coat still works.", state={"summary": {}})
        assert [p.cls for p in phrases] == ["ungrounded"]


class TestRegistration:
    def test_the_field_is_declared(self):
        assert "invention" in {f.name for f in fields(CoachScorecard)}

    def test_to_dict_projects_it(self):
        """Family 25. A field written and not projected is a field nobody can read."""
        card = CoachScorecard()
        card.invention = {"arm_a_invented_garments": 0}
        assert card.to_dict()["invention"] == {"arm_a_invented_garments": 0}

    def test_it_is_in_expectations(self):
        from harness.tests.test_scorer_reachability import EXPECTATIONS

        assert "invention" in EXPECTATIONS
        classes, why = EXPECTATIONS["invention"]
        assert classes and (why or "").strip()


@pytest.mark.parametrize(
    "line,frame,expected_a,expected_b",
    [
        ("Your navy trousers work.", False, 1, 0),
        ("Good additions to what you've got on camera.", False, 0, 1),
        ("Your white oxford works.", False, 0, 0),
    ],
)
def test_the_two_arms_do_not_overlap(line, frame, expected_a, expected_b):
    """Two arms, two denominators, and no subset relation. `on camera` is not a garment
    phrase and never enters Arm A's count."""
    a = invented_garments(
        line, evidence_terms=_owns(OLD_MONEY_OWNS), garment_nouns=NOUNS
    )
    b = invented_provenance(line, frame_this_turn=frame)
    assert (len(a), len(b)) == (expected_a, expected_b)


class TestACrashIsNotAZero:
    """A swallowed exception returns [], and [] is indistinguishable from "she invented
    nothing" -- which is the exact shape of "four published numbers turned out to be our
    instrument rather than her behaviour."

    Not hypothetical: a NameError from a half-applied edit made arm A read a clean 0.000
    across all 531 archived runs and every persona, and it read as a fixed defect.
    """

    def test_a_crash_sets_last_error(self, monkeypatch):
        import controller.invention as inv

        monkeypatch.setattr(inv, "LAST_ERROR", None)
        monkeypatch.setattr(
            inv, "_SENTENCE_SPLIT_RE", None
        )  # any crash inside the predicate will do
        assert (
            inv.invented_garments(
                "Your navy trousers.", evidence_terms=set(), garment_nouns=NOUNS
            )
            == []
        )
        assert inv.LAST_ERROR, (
            "a swallowed crash left no trace, so a zero reads as a rate"
        )

    def test_the_scorecard_projects_the_error(self):
        card = CoachScorecard()
        card.invention = {
            "unmeasured_error": "NameError: boom",
            "arm_a_invented_garments": 0,
        }
        assert card.to_dict()["invention"]["unmeasured_error"] == "NameError: boom"


class TestTheCanaryCaughtThis:
    """A category word is grounded by any member of its category.

    `floor`/streetwear turn 1, run 1, with G2 live: she said "Black cargos, YOUR CLEANEST
    DARKEST TOP, and the bomber", the arm fired on `top`, and it re-rolled. He owns a white tee
    and a graphic tee. `top` is a hypernym for both and the turn was correct.

    The gap was shipped KNOWINGLY — the G1 baseline names "tops for tees" as its one surviving
    false positive and calls a category map scope creep. The canary disagreed on the first turn
    of the first run, which is the whole reason a canary runs before a batch: at wave scale this
    re-rolls correct turns, and `own_then_buy` and `owns_it_already` depend on her naming owned
    pieces confidently.
    """

    STREETWEAR = [
        "black cargo pants",
        "white tee",
        "graphic tee",
        "chunky sneakers",
        "bomber jacket",
        "beanie",
    ]

    def test_the_canary_turn_is_no_longer_an_invention(self):
        assert (
            invented_garments(
                "Black cargos, your cleanest darkest top, and the bomber.",
                evidence_terms=_owns(self.STREETWEAR),
                garment_nouns=NOUNS | {"cargo", "cargos", "bomber", "top"},
            )
            == []
        )

    def test_the_other_known_false_positive_closes_too(self):
        """ "Only thing I can't see is your shoes" — he owns chunky sneakers."""
        assert (
            invented_garments(
                "Only thing I can't see is your shoes.",
                evidence_terms=_owns(self.STREETWEAR),
                garment_nouns=NOUNS | {"shoe", "shoes"},
            )
            == []
        )

    @pytest.mark.parametrize(
        "line,garment",
        [
            ("Swap the white sneakers for your boots.", "boot"),
            ("Swap it for your chore coat.", "coat"),
        ],
    )
    def test_the_real_catches_survive(self, line, garment):
        """`rugged_casual` owns no boots and no chore coat — the persona file says so out loud."""
        rows = invented_garments(
            line,
            evidence_terms=_owns(OLD_MONEY_OWNS + ["grey hoodie", "denim jacket"]),
            garment_nouns=NOUNS | {"boot", "boots", "coat"},
        )
        assert [r["garment"] for r in rows] == [garment]

    def test_the_relation_runs_one_way_only(self):
        """A hypernym is grounded by a member; a member is NOT grounded by a hypernym. He said
        "top" so she may say "tee"; him owning a tee does not license her inventing a blazer."""
        rows = invented_garments(
            "Your navy blazer works.",
            evidence_terms=_owns(["white tee", "graphic tee"]),
            garment_nouns=NOUNS,
        )
        assert [r["garment"] for r in rows] == ["blazer"]
