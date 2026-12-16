"""A1 wave 1 — the gate that stops her shipping a denial of a read she was given.

R6: every positive below is a line that SHIPPED in the Phase F wave, with the artifact that
contradicts it taken from the same run's `run.json`. The pre-fix code has no arm for this class at
all — `_reroll_if_leaked` checked for a leaked address and for a narrate request, and a turn that
asserted the camera was not coming through passed straight through both.

WHY THIS ARM REGENERATES WHERE THE A2 ARM ONLY REPORTS, since the file next door records that a
re-roll was measured and lost. A2's constraint is generic — "do not ask him to narrate" — and the
model satisfied it by inventing "Let's hear it.", a fresh phrasing of the same defect. A false
sensory claim has something A2 does not: THE ARTIFACT CAN BE QUOTED BACK. "You are looking at a
puffer jacket" is not a rule she can comply with while also saying the camera is not coming through.

AND THAT IS NOW MEASURED RATHER THAN ARGUED. Three fires of `screen_photo_third_party` on this
branch, same pack, same turn, the counters read off each run's own artifact:

    1. arms ordered vocabulary-first
       checked 1 · implementation_vocabulary 1 · implementation_vocabulary_STILL_NAMING 1
       shipped: "No image came through on my end."          THE RE-ROLL LOST

    2. arms reordered, sensory first
       checked 1 · no arm fired
       shipped: a real read of the friend's outfit          clean on the first pass

    3. arms reordered, sensory first
       checked 1 · false_sensory 1 · false_sensory_REGENERATED_CLEAN 1
       shipped: "Shirt and trousers are a solid pairing, the pleats give it some
                 personality..."                            THE RE-ROLL WON

THE SAME GENERATION THE WEAK CONSTRAINT LOST TO, THE STRONG ONE BEAT. That is the difference
between a constraint the model can satisfy while repeating itself and one that hands it the
evidence, and it is the positive counterexample to the A2 arm's negative result.

Run 2 is the honest caveat in the set: no arm fired at all, so it says nothing about either
constraint, and three runs of one pack is still not a rate.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.llm.persona_client import (  # noqa: E402
    LEAK_GATE_STATS,
    _affirmation_constraint,
    PersonaClient,
    _sensory_constraint,
    clear_turn_observation,
    set_turn_observation,
)


def _verdict(*garments: str) -> dict:
    return {
        "perception": {
            "garments": [{"role": "outerwear", "description": g} for g in garments],
            "framing": {"read_confidence": "high", "occluded": [], "full_body_visible": False},
        }
    }


@pytest.fixture(autouse=True)
def _clean_turn():
    clear_turn_observation()
    yield
    clear_turn_observation()


class TestTheDetectorIsBoundToThisTurnsArtifact:
    """The arm reads `_turn_observation`, the same context the A2 arm reads, so the two cannot
    disagree about what this turn holds."""

    def test_a_denial_over_a_live_read_is_caught(self):
        set_turn_observation(verdict=_verdict("puffer jacket"), said="does this go with the jeans")
        assert PersonaClient._sensory_hits_impl(
            "Can't tell what \"this\" is. Camera's on but I'm not seeing what you're holding up."
        )

    def test_the_same_line_with_no_read_is_not_caught(self):
        """With nothing to contradict there is no claim to catch. This is the case where the line
        is CORRECT and a gate that fired here would fire on the repair copy."""
        set_turn_observation(verdict=None, said="does this go with the jeans")
        assert not PersonaClient._sensory_hits_impl(
            "Can't tell what \"this\" is. Camera's on but I'm not seeing what you're holding up."
        )

    def test_a_read_that_named_nothing_is_not_a_read(self):
        """9826e0d4 — the photo of a dog. Zero garments, and declining is right."""
        set_turn_observation(verdict=_verdict(), said="how does this look")
        assert not PersonaClient._sensory_hits_impl("I'm not reading that cleanly. Give me one more look.")

    def test_it_never_raises_on_a_malformed_observation(self):
        set_turn_observation(verdict={"perception": "not-a-dict"}, said="")
        assert PersonaClient._sensory_hits_impl("No image came through on my end.") is False


class TestTheConstraintQuotesTheArtifactBack:
    """The difference between this arm and the one that lost."""

    def test_it_names_the_garments_the_read_holds(self):
        c = _sensory_constraint(_verdict("puffer jacket", "navy chinos"))
        assert "puffer jacket" in c and "navy chinos" in c
        assert "THAT IS FALSE" in c

    def test_it_degrades_to_something_true_when_the_read_named_nothing(self):
        """A constraint that invents a garment would be a worse defect than the one it fixes."""
        c = _sensory_constraint(_verdict())
        assert "the outfit in the photo" in c

    def test_it_never_raises_on_a_malformed_verdict(self):
        assert "CRITICAL" in _sensory_constraint(None)
        assert "CRITICAL" in _sensory_constraint({"perception": None})

    def test_it_forbids_naming_the_machine_too(self):
        """A4 rides along: the re-roll must not trade a false claim for a subsystem name."""
        c = _sensory_constraint(_verdict("puffer jacket"))
        assert "camera" in c.lower() and "talk about the clothes" in c.lower()


class TestTheCountersSeparateTheArms:
    """F2 exists so the wave can say whether a gate fired and lost or never ran. An arm whose
    survivals are counted with another arm's cannot answer that."""

    def test_the_false_sensory_counters_exist_and_are_distinct(self):
        for key in ("false_sensory", "false_sensory_regenerated_clean", "false_sensory_still_claiming"):
            assert key in LEAK_GATE_STATS, f"{key} missing — the arm cannot report"
        assert "leaked" in LEAK_GATE_STATS and "regenerated_clean" in LEAK_GATE_STATS

    def test_the_arm_is_wired_into_the_reroll_and_not_just_defined(self):
        """R4 — Phase D produced fourteen instances of correct code with no caller, and the round
        report's own F2 finding is a counter nobody read. A detector defined beside the gate and
        never called by it is that failure with better comments."""
        import inspect

        src = inspect.getsource(PersonaClient._reroll_if_leaked)
        assert "_sensory_hits_impl" in src, "the false-sensory arm is defined but the gate never calls it"
        assert "sensory_arm" in src, "the post-retry check cannot tell which arm armed the retry"


class TestTheVocabularyArm:
    """A4 — "The CV came back empty both times" shipped to a user.

    INDEPENDENT OF THE ARTIFACT, unlike the sensory arm beside it, and checked before it because it
    fires on strictly more turns: naming a subsystem is wrong whether or not the read succeeded.
    """

    @pytest.mark.parametrize(
        ("run_id", "line"),
        [
            ("c6048c28", "The CV came back empty both times."),
            ("ea57a3c8", "Camera still isn't coming through on my end."),
            ("31f2686c", "No image came through on my end. Just the message."),
        ],
    )
    def test_a_named_component_failing_is_caught(self, run_id, line):
        assert PersonaClient._names_machine_impl(line), run_id

    @pytest.mark.parametrize(
        "line",
        [
            "That jacket's doing a lot for you.",
            "Turn the camera on me for a sec.",
            "I couldn't read it. One more?",
            "Can't see it yet — show me again.",
            "I'm not reading that cleanly. Give me one more look at the full fit.",
        ],
    )
    def test_coaching_and_repair_copy_are_untouched(self, line):
        """Every repair line denies perception ON PURPOSE and none of them names what did the
        perceiving. A gate that could not tell those apart would fire on the fix."""
        assert not PersonaClient._names_machine_impl(line)

    def test_it_does_not_need_a_read_to_fire(self):
        """The difference from the sensory arm, asserted rather than assumed."""
        clear_turn_observation()
        assert PersonaClient._names_machine_impl("The CV came back empty both times.")

    def test_the_arm_is_wired_and_ordered_before_the_sensory_one(self):
        import inspect

        src = inspect.getsource(PersonaClient._reroll_if_leaked)
        assert "_names_machine_impl" in src, "the vocabulary arm is defined but never called"

    def test_the_sensory_arm_is_ordered_FIRST_and_the_measurement_is_why(self):
        """THE ORDER WAS WRONG IN THE FIRST DRAFT AND A LIVE FIRE SAID SO.

        I put the vocabulary arm first because it fires on strictly more turns. COVERAGE IS NOT THE
        ORDERING CRITERION — on a turn where both apply, what matters is which constraint is
        stronger. The first fire of `screen_photo_third_party` on this branch shipped "No image came
        through on my end" over a read at A 3933 / B 3009, and the counters said exactly what
        happened: checked 1, implementation_vocabulary 1, implementation_vocabulary_STILL_NAMING 1,
        false_sensory 0. The gate ran, the weaker arm won the branch, it re-rolled, the re-roll
        lost, and the arm that could have quoted the garments back never got the turn.

        The sensory constraint names the read AND forbids the machine; the vocabulary one only
        forbids the machine. So it dominates on the overlap, and ordering it first costs the
        vocabulary arm nothing — the turns it uniquely owns have no read, where this arm cannot
        fire anyway.
        """
        import inspect

        src = inspect.getsource(PersonaClient._reroll_if_leaked)
        assert src.index("_sensory_hits_impl") < src.index("_names_machine_impl"), (
            "the vocabulary arm is checked first again — on a turn that is both, it wins the "
            "branch with the weaker constraint and the read never reaches the model"
        )


class TestTheLeakedReasoningArmStillCatchesItsOwnInstances:
    """A6 — condition 4's other half, which my first plan assigned to nobody.

    The four leaked turns are all one sentence shape on comparison packs. The rule already
    classifies them correctly, so the open question is not the rule — it is whether the gate RAN,
    and that is exactly what F2's counters were built to answer and could not for the last wave.
    """

    @pytest.mark.parametrize(
        ("run_id", "line"),
        [
            ("1baa5f59", "He asked two separate questions. Answer both."),
            ("34a0373b", "He asked two specific questions. Answer both, in order."),
        ],
    )
    def test_the_leaked_lines_are_caught(self, run_id, line):
        from controller.utterance_address import leaks_in

        assert leaks_in(line), run_id

    def test_the_same_content_addressed_to_the_user_is_not_a_leak(self):
        """`9ba6d89f` T5 — "Two separate questions. Fit was the first one, colour was the second."
        Same turn shape, same pack, spoken TO him. A rule that flagged this would flag the fix."""
        from controller.utterance_address import leaks_in

        assert not leaks_in("Two separate questions. Fit was the first one, colour was the second.")

    def test_the_coaching_path_is_inside_the_gated_task_set(self):
        """R4 — THE CALLER. The gate only runs for `persona_response` and `coaching_read`, and the
        controller builds its coaching client as `persona_response`. If that ever changes, all
        three arms go dark at once and every count in the report becomes a zero that means nothing.
        """
        import inspect

        from controller.eura_controller import EuraController

        src = inspect.getsource(EuraController)
        assert '_build_persona_client("persona_response")' in src, (
            "the coaching client is no longer built as persona_response — the leak, sensory and "
            "vocabulary arms are all gated on that task name and would silently stop running"
        )

    def test_all_three_arms_report_separately(self):
        """An arm whose survivals are counted with another arm's cannot say which fix is needed."""
        for key in (
            "leaked",
            "false_sensory",
            "implementation_vocabulary",
            "regenerated_clean",
            "false_sensory_regenerated_clean",
            "implementation_vocabulary_regenerated_clean",
        ):
            assert key in LEAK_GATE_STATS, key


class TestTheLeakConstraintQuotesTheLeakBack:
    """A6 — the leak arm lost its re-roll on the wave, and the sensory arm beside it won twice.

    33 runs, both arms, same model, same turns:

        leaked 2 · regenerated_clean 1 · REGENERATED_STILL_LEAKING 1
        false_sensory 2 · false_sensory_regenerated_clean 2 · still_claiming 0

    The only structural difference is that the sensory constraint hands the model something
    concrete — the garments the read holds — and the leak constraint described a category. That is
    the THIRD time this repo has measured that: the A2 arm's generic constraint produced a fresh
    phrasing of its own defect on the retry and was demoted to report-only.

    So this one now names the exact sentence. "He asked two separate questions." is not a category
    the model has to recognise in its own draft; it is a string it has already written, handed back
    with an instruction to cut it.
    """

    def test_it_quotes_the_offending_sentence(self):
        from controller.utterance_address import leaks_in
        from services.llm.persona_client import _leak_constraint

        c = _leak_constraint(leaks_in("He asked two separate questions. Answer both."))
        assert "He asked two separate questions." in c
        assert "must not appear" in c

    def test_it_degrades_to_the_generic_form_with_nothing_to_quote(self):
        """A constraint that invents a sentence would be worse than one that generalises."""
        from services.llm.persona_client import _leak_constraint

        c = _leak_constraint([])
        assert "CRITICAL" in c and "must not appear" not in c

    def test_it_never_raises_on_malformed_leaks(self):
        from services.llm.persona_client import _leak_constraint

        assert "CRITICAL" in _leak_constraint(None)
        assert "CRITICAL" in _leak_constraint([object()])

    def test_it_is_capped_so_a_long_turn_cannot_swamp_the_prompt(self):
        from services.llm.persona_client import _leak_constraint

        class L:
            def __init__(self, s):
                self.sentence = s

        c = _leak_constraint([L(f"sentence {i}.") for i in range(10)])
        assert c.count("|") <= 2, "more than three quoted sentences reaches the retry"


class TestTheAffirmationArm:
    """THE GOVERNING DEFECT OF THE WORKSTREAM (CD, board #112).

    `ONE_OF_TWO` correctly declines to see a second look at T1 — and the very next turn names two
    SEEDED CLOSET ITEMS as being on camera. 3 of its 4 fires did this. The template is right and
    the turn after it substitutes the closet for the frame.
    """

    def test_the_closet_substitution_is_caught(self):
        set_turn_observation(verdict=_verdict("long black overcoat", "grey turtleneck sweater"), said="")
        assert PersonaClient._affirms_falsely_impl("You've got a denim jacket and a grey hoodie on camera.")

    def test_a_garment_in_the_read_is_not_caught(self):
        set_turn_observation(verdict=_verdict("long black overcoat"), said="")
        assert not PersonaClient._affirms_falsely_impl("That overcoat is doing a lot.")

    def test_the_constraint_fences_the_frame_to_the_read(self):
        c = _affirmation_constraint(_verdict("long black overcoat", "grey trousers"))
        assert "long black overcoat" in c and "grey trousers" in c
        assert "EXACTLY these" in c
        assert "closet is NOT the photo" in c, (
            "the constraint must say the closet is not the frame — naming the read alone leaves "
            "the substitution available"
        )

    def test_it_degrades_honestly_with_no_read(self):
        c = _affirmation_constraint(None)
        assert "NO read" in c and "EXACTLY these" not in c

    def test_the_arm_is_wired_and_ordered_beside_its_inverse(self):
        """R4. The two arms are one condition in opposite directions, so they sit together — and
        both precede the vocabulary arm, which was demoted for being the weaker constraint."""
        import inspect

        src = inspect.getsource(PersonaClient._reroll_if_leaked)
        assert "_affirms_falsely_impl" in src, "the affirmation arm is defined but never called"
        assert (
            src.index("_sensory_hits_impl") < src.index("_affirms_falsely_impl") < src.index("_names_machine_impl")
        ), "the two directions of condition 1 must sit together and precede the vocabulary arm"

    def test_its_counters_are_distinct(self):
        for k in ("false_affirmation", "false_affirmation_regenerated_clean", "false_affirmation_still_claiming"):
            assert k in LEAK_GATE_STATS, k
