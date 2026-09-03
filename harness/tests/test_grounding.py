"""A1 — the grounding instrument, and the machine that keeps its lexicon honest.

Three things are asserted here and they are not the same kind of thing:

  1. THE FIXTURE the plan names. On `photo_then_followup` turn 2 — the transcript where
     the vision call returned empty and she answered anyway — "the white sneakers" must
     read `closet_state` and "what you've got on" must read `ungrounded`. That single
     turn is W1's entire finding, and an instrument that cannot see it measures nothing
     W1 needs.
  2. THE PER-CLASS FLOOR. `ungrounded` and `closet_state` are the two classes W1 counts
     its exit criteria off. A pooled accuracy carried by the easy classes would let W1
     ship on an instrument blind exactly where it is load-bearing, so those two are
     asserted case by case rather than in aggregate.
  3. THE LEXICON HAS NOT DRIFTED. `grounding.py` mirrors garment_vocab rather than
     importing it, because the harness takes no backend imports. A silent copy is the
     `_PHRASE_SUPPRESSION_TAIL` trap in a new place; this parses the backend source.
"""

from __future__ import annotations

import ast
import pathlib

from harness.grounding import (
    _COLOR_WORDS,
    _GARMENT_NOUNS,
    _MATERIAL_MODIFIERS,
    _PATTERN_MODIFIERS,
    _WEIGHT_MODIFIERS,
    CLASSES,
    classify_turn,
    measure,
)

_BACKEND = pathlib.Path(__file__).resolve().parents[2] / "backend"


def _cls(phrases, text: str) -> str:
    for p in phrases:
        if p.text == text:
            return p.cls
    raise AssertionError(f"{text!r} was not extracted; got {[p.text for p in phrases]}")


class _TurnStub:
    """Duck-typed CoachTurn. `measure` reads by attribute so this module stays testable
    without importing coach_loop."""

    def __init__(self, eura, said="", verdict=None, photo="", state=None):
        self.eura, self.said = eura, said
        self.verdict, self.verdict_photo = verdict or {}, photo
        self.conversation_state, self.knowledge_fired = state or {}, []


def _perception(*garments) -> dict:
    return {
        "perception": {
            "garments": [dict(g) for g in garments],
            "palette": [],
            "framing": {"full_body_visible": True, "occluded": []},
        }
    }


_POLO = {"role": "top", "description": "navy polo", "colors": ["navy"], "fit_descriptors": ["fitted"]}
_CHINOS = {"role": "bottom", "description": "cream chinos", "colors": ["cream"]}


class TestTheFixtureThePlanNames:
    """`photo_then_followup` turn 2. Turn 1's vision call returned empty, so there is no
    perception for this turn to stand on — and she produced a comparative verdict about
    clothes she never saw, sourcing the garments from the seeded closet."""

    STATE = {"summary": {"owns": ["white sneakers", "navy polo"]}}
    LINE = "The white sneakers pull it down. What you've got on works better with the boots."

    def test_a_closet_garment_reads_closet_state(self):
        got = classify_turn(self.LINE, verdict={}, said="what about the boots", state=self.STATE)
        assert _cls(got, "the white sneakers") == "closet_state"

    def test_a_deictic_outfit_reference_with_no_look_reads_ungrounded(self):
        """This is the span no garment lexicon can see: it asserts she is looking at
        something without naming any part of it."""
        got = classify_turn(self.LINE, verdict={}, said="what about the boots", state=self.STATE)
        assert _cls(got, "what you've got on") == "ungrounded"

    def test_the_same_reference_reads_current_image_when_the_look_succeeded(self):
        """The negative control for the case above. If the deictic read `ungrounded`
        unconditionally it would flag every healthy photo turn, and a metric whose
        failures are mostly correct behaviour is worse than no metric."""
        got = classify_turn(self.LINE, verdict=_perception(_POLO), said="", state=self.STATE)
        assert _cls(got, "what you've got on") == "current_image"


class TestUngroundedIsCountedPreciselyEnoughForW1:
    def test_a_garment_no_source_knows_about_is_ungrounded(self):
        got = classify_turn("Swap in the suede loafers.", verdict=_perception(_POLO), said="")
        assert _cls(got, "the suede loafers") == "ungrounded"

    def test_a_garment_he_named_himself_is_not_ungrounded(self):
        got = classify_turn("The loafers work.", verdict={}, said="what about my loafers")
        assert _cls(got, "the loafers") == "user_speech"

    def test_a_garment_named_earlier_in_the_session_is_still_his_words(self):
        """History counts. Excluding it would class his own words as ungrounded the
        moment the conversation moved on."""
        got = classify_turn(
            "The loafers work.", verdict={}, said="and for dinner?",
            history=[{"said": "i've got brown loafers"}],
        )
        assert _cls(got, "the loafers") == "user_speech"

    def test_prose_carries_no_provenance_and_is_not_reported(self):
        """A phrase whose head is not concrete is not a claim. Reporting it would bury
        the findings under function words."""
        got = classify_turn("That works nicely for what you're after.", verdict={}, said="")
        assert [p.text for p in got] == []

    def test_a_malformed_artifact_fails_towards_ungrounded(self):
        """The safe direction for an instrument that exists to catch claims with nothing
        behind them: fewer evidence terms must never read as MORE grounded."""
        got = classify_turn("The navy polo works.", verdict={"perception": "not-a-dict"}, said="")
        assert _cls(got, "the navy polo") == "ungrounded"


class TestClosetStateIsCountedPreciselyEnoughForW1:
    def test_the_image_outranks_the_closet_when_both_know_the_garment(self):
        """She could see it this turn and did not need the closet to say it. Reporting
        `closet_state` here would inflate the exact number W1 gates on."""
        got = classify_turn(
            "The navy polo works.",
            verdict=_perception(_POLO), said="", state={"summary": {"owns": ["navy polo"]}},
        )
        assert _cls(got, "the navy polo") == "current_image"

    def test_a_hedged_or_silent_owned_item_still_reads_closet_state(self):
        """The phrasing tier governs how loudly she may say a thing, not where it came
        from. This instrument reports provenance, not permission."""
        got = classify_turn(
            "Try the grey cardigan.", verdict={}, said="",
            state={"summary": {"owns_unspoken": ["grey cardigan"]}},
        )
        assert _cls(got, "the grey cardigan") == "closet_state"


class TestPrescriptionsAreNotClaims:
    """FOUND BY THE FIXTURE, not designed in. The first end-to-end run scored
    "The navy polo is clean but the chinos are wide. Straight leg." as two ungrounded
    phrases, and the second was the FIX. W1's invariant is "no valid observation -> no
    CLAIM about the current outfit"; a gate built on the undivided count would have fired
    on every legitimate recommendation, on its first real transcript."""

    LINE = "The navy polo is clean but the chinos are wide. Straight leg."
    READ = {
        "perception": _perception(_POLO, _CHINOS)["perception"],
        "fit_block": {"fixes": [{"fix": "switch to a straight leg trouser"}]},
    }

    def test_a_verbless_fragment_is_read_as_a_fix(self):
        """At a 30-word cap this is how most fixes are actually voiced, and no verb list
        can see it because there is no verb in it."""
        got = classify_turn(self.LINE, verdict=self.READ, said="how does this look")
        assert _cls(got, "straight leg") == "current_image"
        assert next(p.stance for p in got if p.text == "straight leg") == "prescription"

    def test_an_explicit_change_verb_is_read_as_a_fix(self):
        got = classify_turn(
            "Swap to the brown boots.", verdict={"fit_block": {"fixes": [{"fix": "brown boots"}]}},
            said="",
        )
        assert next(p.stance for p in got if "boots" in p.text) == "prescription"

    def test_a_fix_nobody_worked_out_is_still_a_finding_just_a_different_one(self):
        """CHOOSE_RULE: "a reason that sounds right and was not worked out is the one
        failure this whole read exists to prevent." Counted apart from W1's gate."""
        art = {"perception": _perception(_POLO, _CHINOS)["perception"]}
        got = classify_turn(self.LINE, verdict=art, said="how does this look")
        assert _cls(got, "straight leg") == "ungrounded"
        g = measure([_TurnStub(self.LINE, verdict=art)])
        assert g.ungrounded_prescriptions == 1
        assert g.ungrounded_claims == 0

    def test_a_description_is_not_mistaken_for_a_fix(self):
        """The dangerous direction. A claim mis-read as a prescription is a claim that
        escapes W1's gate entirely."""
        got = classify_turn("The chinos are wide.", verdict={}, said="")
        assert next(p.stance for p in got if p.text == "the chinos") == "claim"

    def test_a_fix_does_not_satisfy_the_w4_grounding_floor(self):
        """She can recommend straight-leg trousers without having read anything in the
        frame. A floor a fix could meet would pass a turn that described nothing."""
        art = {
            "perception": {"garments": [_POLO], "palette": [], "framing": {}},
            "fit_block": {"fixes": [{"fix": "straight leg chinos"}]},
        }
        g = measure([_TurnStub("The polo works. Straight leg chinos.", verdict=art, photo="p")])
        assert g.photo_turns == 1
        assert g.photo_turns_meeting_floor == 0


class TestPhraseExtraction:
    def test_the_phrase_is_widened_over_its_modifiers(self):
        """W4 counts attribute claims, and the modifiers in front of the head ARE the
        attributes. Reporting a bare head noun would make the richness metric blind to
        the thing it measures."""
        got = classify_turn("Lose the cropped navy bomber.", verdict={}, said="")
        assert [p.text for p in got] == ["the cropped navy bomber"]

    def test_a_modifier_is_not_reported_as_its_own_phrase(self):
        got = classify_turn("The white sneakers.", verdict={}, said="")
        assert [p.text for p in got] == ["the white sneakers"]

    def test_a_colour_standing_alone_is_still_a_claim(self):
        """"Then black." is one of the best lines in the batch and it is a concrete
        claim. A rule that only fires on garment nouns would score it as prose."""
        got = classify_turn("Then black.", verdict={}, said="navy or black")
        assert _cls(got, "black") == "user_speech"

    def test_plural_and_singular_match_the_same_evidence(self):
        got = classify_turn("The chinos are wide.", verdict=_perception(_CHINOS), said="")
        assert _cls(got, "the chinos") == "current_image"


class TestRollUp:
    _Turn = _TurnStub

    def test_every_class_has_a_counter_even_at_zero(self):
        """A class that is absent from the dict reads as "no such concept" rather than
        as "measured and none", which is the conflation that hid four dead fields."""
        g = measure([self._Turn("Nice.")])
        assert set(g.counts) == set(CLASSES)

    def test_a_photo_turn_meets_the_w4_floor_on_two_image_sourced_heads(self):
        t = self._Turn(
            "The navy polo is fine but the chinos are wide.",
            verdict=_perception(_POLO, _CHINOS), photo="mens_casual_office_look_18",
        )
        g = measure([t])
        assert g.photo_turns == 1
        assert g.photo_turns_meeting_floor == 1

    def test_one_salient_feature_does_not_meet_the_floor(self):
        """The W4 finding itself, as a fixture: feedback collapsing to a single garment."""
        t = self._Turn(
            "The polo works.", verdict=_perception(_POLO, _CHINOS),
            photo="mens_casual_office_look_18",
        )
        assert measure([t]).photo_turns_meeting_floor == 0

    def test_a_turn_with_no_photo_is_not_counted_as_one(self):
        assert measure([self._Turn("The polo works.", verdict=_perception(_POLO))]).photo_turns == 0

    def test_the_share_is_none_rather_than_zero_when_nothing_was_measured(self):
        """Zero phrases and zero ungrounded phrases are different facts."""
        assert measure([]).to_dict()["ungrounded_share"] is None


class TestTheLexiconHasNotDriftedFromTheBackend:
    """`grounding.py` holds a COPY of garment_vocab because the harness takes no backend
    imports. Parse the backend source and compare, the same machine
    `test_coach_state_gates` uses for the floor tokens."""

    @staticmethod
    def _backend(name: str) -> set[str]:
        src = (_BACKEND / "services" / "mart" / "garment_vocab.py").read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(src)):
            target = None
            if isinstance(node, ast.Assign) and node.targets:
                target = node.targets[0]
            elif isinstance(node, ast.AnnAssign):
                target = node.target
            if isinstance(target, ast.Name) and target.id == name:
                value = node.value
                if isinstance(value, ast.Call) and value.args:
                    value = value.args[0]
                return set(ast.literal_eval(value))
        raise AssertionError(f"could not find {name} in garment_vocab.py")

    def test_garment_nouns(self):
        assert _GARMENT_NOUNS == self._backend("GARMENT_NOUNS")

    def test_bare_material_heads(self):
        """The sixth mirrored set, pinned for the reason the other five are.

        Also asserts the two sets stay DISJOINT. A word in both is a word the shop path was
        told to treat as a modifier and the grounding path was told to treat as a head, and
        a silent overlap would hide that contradiction instead of failing on it.
        """
        from harness.grounding import _BARE_MATERIAL_HEADS

        assert _BARE_MATERIAL_HEADS == self._backend("BARE_MATERIAL_HEADS")
        assert not (_BARE_MATERIAL_HEADS & _GARMENT_NOUNS)

    def test_color_words(self):
        assert _COLOR_WORDS == self._backend("COLOR_WORDS")

    def test_material_modifiers(self):
        assert _MATERIAL_MODIFIERS == self._backend("MATERIAL_MODIFIERS")

    def test_weight_modifiers(self):
        assert _WEIGHT_MODIFIERS == self._backend("WEIGHT_MODIFIERS")

    def test_pattern_modifiers(self):
        assert _PATTERN_MODIFIERS == self._backend("PATTERN_MODIFIERS")


# ---------------------------------------------------------------------------
# THE TRAP THE PLAN NAMES, CLOSED.
#
# `test_field_writers` proves every scorecard field has a WRITER. It is a static check
# over the source and it cannot see whether the writer ever produces a real value —
# which is the half that has actually cost us: five times this year a metric has read a
# field that never arrived, and a field that is always zero reads as MEASURED-AND-CLEAN.
#
# So this scores a real run through `score_coach_run` and asserts the numbers arrive
# with content in them. It is the end-to-end assertion the plan requires of every new
# metric, and it is deliberately built on a turn whose answer is known by hand.
# ---------------------------------------------------------------------------


class TestTheFieldsReachTheScorerWithRealValues:
    @staticmethod
    def _card():
        from harness.coach_loop import CoachRun, CoachTurn
        from harness.coach_scorecard import score_coach_run

        run = CoachRun(persona_id="smoke_jordan", user_id="t", cold=True)
        run.turns = [
            CoachTurn(
                n=1,
                said="how does this look",
                eura="The navy polo is clean but the chinos are wide. Straight leg.",
                verdict=_perception(_POLO, _CHINOS),
                verdict_photo="mens_casual_office_look_18",
            ),
            CoachTurn(
                n=2,
                said="what about the boots",
                # The W1 shape: a closet garment and a deictic outfit claim, with no
                # perception behind this turn at all.
                eura="The white sneakers pull it down. What you've got on works better.",
                conversation_state={"summary": {"owns": ["white sneakers"]}},
            ),
        ]
        return score_coach_run(run)

    def test_the_grounding_blob_arrives_populated(self):
        card = self._card()
        assert card.grounding is not None, "grounding never reached the scorer"
        blob = card.to_dict()["grounding"]
        assert blob is not None
        assert blob["total_phrases"] > 0, "the classifier ran and found nothing"

    def test_the_two_classes_w1_gates_on_carry_real_counts(self):
        """Non-zero, and non-zero for the RIGHT reason — the hand-known answer for turn
        2 is one closet-sourced garment and one ungrounded outfit claim."""
        card = self._card()
        assert card.closet_sourced_phrases == 1
        assert card.ungrounded_phrases == 1

    def test_the_w4_floor_counts_the_photo_turn(self):
        card = self._card()
        assert card.photo_turns_meeting_grounding_floor == 1

    def test_the_numbers_survive_serialisation(self):
        """The scorecard is read as JSON by every downstream consumer. A field present on
        the dataclass and absent from `to_dict()` is invisible to all of them."""
        d = self._card().to_dict()
        for key in ("ungrounded_phrases", "closet_sourced_phrases", "photo_turns_meeting_grounding_floor"):
            assert key in d, f"to_dict() drops {key!r}"
        assert d["closet_sourced_phrases"] == 1
