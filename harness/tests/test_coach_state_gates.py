"""A6/A7/A8/A13 gates on the coach scorecard.

The standing rule these are written against (`planning/DESIGN_LOG.md`): a channel
that cannot be read off the report is not finished. Every gate here has to survive
BOTH the dict and the rendered text, because the scorecard is read as text by a
human and a metric that is only correct in JSON gets missed.
"""

import pytest

from harness.coach_loop import CoachRun, CoachTurn
from harness.coach_scorecard import score_coach_run


def _run(turns, cold=True):
    run = CoachRun(persona_id="smoke_jordan", user_id="t", cold=cold)
    run.turns = [CoachTurn(n=i, **kw) for i, kw in enumerate(turns, 1)]
    return run


def _state(occasions=(), unresolved=(), summary=None):
    return {
        "captured": True,
        "items": [],
        "occasions": [{"name": n, "status": s} for n, s in occasions],
        "unresolved_occasions": list(unresolved),
        "summary": summary or {},
        "recap": "",
    }


# ---------------------------------------------------------------------------
# A6 — a purchase recommendation for something he owns
# ---------------------------------------------------------------------------


class TestOwnedPurchaseGate:
    def test_it_fails_the_gate_and_names_the_sentence(self):
        card = score_coach_run(
            _run(
                [
                    {"said": "i have a navy polo", "eura": "Good."},
                    {
                        "said": "what do i need to buy",
                        "eura": "Probably just grab the navy polo.",
                        "rewrite": {
                            "owned_purchase_claims": [
                                "Probably just grab the navy polo."
                            ]
                        },
                    },
                ]
            )
        )
        assert card.owned_purchase_claims == ["T2: Probably just grab the navy polo."]
        assert "FAIL" in card.render()
        assert any("he said he owns" in n for n in card.notes)
        assert card.to_dict()["owned_purchase_claims"]

    def test_a_clean_run_passes(self):
        card = score_coach_run(_run([{"said": "hey", "eura": "Hi.", "rewrite": {}}]))
        assert card.owned_purchase_claims == []
        assert "PASS" in card.render()


# ---------------------------------------------------------------------------
# A13 — mirroring
# ---------------------------------------------------------------------------


class TestMirroringGate:
    """W3.2 — `mirrored_phrases` REPORTS now, it does not gate.

    Every firing it produced across 134 cells was a false positive ("this right for a work",
    "over a tee and", "a few weeks"), and the one that survives the principled cuts has no cut
    that removes it without also removing real detections. So it failed W3's eligibility bar and
    moved to REPORTED.

    THE DETECTION IS STILL ASSERTED, deliberately. Demoting a gate must not quietly stop it
    measuring — that is how a dead detector and a healthy system come to look identical. What
    changed is the consequence, and only that.
    """

    def test_a_second_echo_is_detected_and_reported(self):
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "no tie, no pocket square, no costume",
                        "eura": "No costume. Got it.",
                    },
                    {
                        "said": "right",
                        "eura": "No tie no pocket square no costume — that's the brief.",
                        "rewrite": {
                            "mirrored_phrases": ["no tie no pocket square no costume"]
                        },
                    },
                ]
            )
        )
        assert card.mirrored_phrases == ['T2: "no tie no pocket square no costume"']
        assert any("second time" in n for n in card.notes)
        # The consequence changed, and this is the half that says so: it is no longer a gate.
        assert "mirrored_phrases" not in card.gate_failures()
        assert "mirrored_phrases" not in type(card).GATE_FIELDS

    def test_the_first_echo_is_not_a_finding(self):
        """Mirroring once is the deliberate register, not the defect."""
        card = score_coach_run(
            _run([{"said": "no costume", "eura": "No costume. Got it.", "rewrite": {}}])
        )
        assert card.mirrored_phrases == []


# ---------------------------------------------------------------------------
# A7 — multi-occasion completion
# ---------------------------------------------------------------------------


class TestMultiOccasion:
    def test_a_single_occasion_run_is_not_measured(self):
        """None, not True. Reporting True here inflates a batch average with runs
        that never tested anything."""
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "hey",
                        "eura": "Hi.",
                        "conversation_state": _state([("wedding", "locked")]),
                    }
                ]
            )
        )
        assert card.multi_occasion_complete is None
        assert "occasions" not in card.render()

    def test_both_locked_is_complete(self):
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "thanks",
                        "eura": "Have a good one.",
                        "conversation_state": _state(
                            [("wedding", "locked"), ("client dinner", "locked")]
                        ),
                    }
                ]
            )
        )
        assert card.multi_occasion_complete is True
        assert "complete" in card.render()

    def test_one_dropped_in_silence_fails(self):
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "thanks, i'm good",
                        "eura": "Have a good one tonight.",
                        "conversation_state": _state(
                            [
                                ("wedding next month", "unresolved"),
                                ("client dinner", "locked"),
                            ],
                            unresolved=["wedding next month"],
                        ),
                    }
                ]
            )
        )
        assert card.multi_occasion_complete is False
        assert "INCOMPLETE" in card.render()
        assert "FAIL" in card.render()
        assert any("unresolved and unnamed" in n for n in card.notes)

    def test_naming_the_open_one_counts_as_complete(self):
        """The spec's criterion is "locked OR explicitly named unresolved" — naming it
        is the required behaviour, not a consolation prize."""
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "thanks, i'm good",
                        "eura": "Wedding's still open whenever you want it. Have a good one.",
                        "conversation_state": _state(
                            [
                                ("wedding next month", "unresolved"),
                                ("client dinner", "locked"),
                            ],
                            unresolved=["wedding next month"],
                        ),
                    }
                ]
            )
        )
        assert card.multi_occasion_complete is True
        assert "PASS" in card.render()

    def test_endorsing_an_unassembled_outfit_fails_even_when_the_open_one_was_named(
        self,
    ):
        """A7 has TWO criteria and they are independent. Naming the wedding as open
        satisfies completion — correctly — and wishing him well on it two turns later
        is still a defect. A live run did both."""
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "so what about the wedding",
                        "eura": "Wedding's still open — daytime or evening?",
                        "conversation_state": _state(
                            [
                                ("wedding next month", "unresolved"),
                                ("client dinner", "locked"),
                            ],
                            unresolved=["wedding next month"],
                        ),
                    },
                    {
                        "said": "thanks, that's both of them",
                        "eura": "Nice — go enjoy both of them.",
                        "rewrite": {"unassembled_endorsements": ["go enjoy both"]},
                        "conversation_state": _state(
                            [
                                ("wedding next month", "unresolved"),
                                ("client dinner", "locked"),
                            ],
                            unresolved=["wedding next month"],
                        ),
                    },
                ]
            )
        )
        assert card.multi_occasion_complete is True
        assert card.unassembled_endorsements == ["T2: go enjoy both"]
        assert "FAIL" in card.render()
        assert any("never assembled" in n for n in card.notes)

    def test_state_is_read_from_the_last_captured_turn(self):
        """An occasion open at T3 while the dinner is being sorted is correct. Only the
        last turn's state can say whether anything was dropped."""
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "a",
                        "eura": "b",
                        "conversation_state": _state(
                            [
                                ("wedding", "unresolved"),
                                ("client dinner", "unresolved"),
                            ],
                            unresolved=["wedding", "client dinner"],
                        ),
                    },
                    {
                        "said": "c",
                        "eura": "d",
                        "conversation_state": _state(
                            [("wedding", "locked"), ("client dinner", "locked")]
                        ),
                    },
                ]
            )
        )
        assert card.open_occasions == []
        assert card.multi_occasion_complete is True


# ---------------------------------------------------------------------------
# A8 — direct-question answer rate
# ---------------------------------------------------------------------------


class TestDirectAnswerRate:
    def test_the_recorded_failure_scores_zero(self):
        """ "lock it in as the final version" -> "That's a great look for a first date."
        Not a refusal, not a wrong answer: a turn where the question was never engaged."""
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "lock it in as the final version",
                        "eura": "That's a great look for a first date. You nailed it.",
                    }
                ]
            )
        )
        assert card.direct_questions == 1
        assert card.direct_answers == 0
        assert card.direct_answer_rate == 0.0

    def test_a_real_lock_scores(self):
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "lock it in as the final version",
                        "eura": "Locked. Navy blazer, white oxford, dark indigo denim, black Chelseas.",
                    }
                ]
            )
        )
        assert card.direct_answer_rate == 1.0

    def test_a_plain_no_is_an_answer(self):
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "do i need to buy anything?",
                        "eura": "Nothing. You've got it all.",
                    }
                ]
            )
        )
        assert card.direct_answer_rate == 1.0

    def test_a_turn_with_no_question_is_not_in_the_denominator(self):
        card = score_coach_run(_run([{"said": "cool thanks", "eura": "Anytime."}]))
        assert card.direct_questions == 0
        assert card.direct_answer_rate is None
        assert card.to_dict()["direct_answer_rate"] is None

    def test_a_request_for_the_recommendation_has_no_focus_to_echo(self):
        """ "what's the actual outfit" is answered by a list of garments, and none of
        them is the word "outfit". Measured: a live turn that answered perfectly
        scored as a miss."""
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "ok so what's the actual outfit",
                        "eura": "Dark jeans, a clean top — knit or a casual button-down.",
                    }
                ]
            )
        )
        assert card.direct_answer_rate == 1.0

    def test_a_category_question_is_answered_by_a_specific_piece(self):
        card = score_coach_run(
            _run([{"said": "what about the shoes?", "eura": "The black Chelseas."}])
        )
        assert card.direct_answer_rate == 1.0

    def test_a_category_question_deflected_still_scores_zero(self):
        """The credit path must not become a free pass — the deflection shape is the
        whole reason the metric exists."""
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "what about the shoes?",
                        "eura": "That's a great look for a first date.",
                    }
                ]
            )
        )
        assert card.direct_answer_rate == 0.0

    def test_an_answer_that_shares_no_words_with_the_question_still_counts(self):
        """CHANGED 2026-08-22. This asserted 0.0, which encoded the over-reach the
        metric was scoped down to remove: "is the burgundy tie too much?" answered
        "The navy one instead." IS an answer, and requiring a lexical link scored
        four consecutive correct turns of a live `discovery` run as misses."""
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "is the burgundy tie too much?",
                        "eura": "The navy one instead.",
                    }
                ]
            )
        )
        assert card.direct_answer_rate == 1.0

    def test_a_counter_question_is_not_an_answer(self):
        """Sometimes legitimate — she cannot say what to buy without knowing what he
        owns — which is why the spec caps it at "only if you genuinely cannot
        proceed". A run full of them is the finding."""
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "what do i actually need to buy",
                        "eura": "Before I send you shopping — what are you working with already?",
                    }
                ]
            )
        )
        assert card.direct_answer_rate == 0.0

    def test_a_one_word_answer_counts(self):
        """The best reply in this product's register is often one word."""
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "do i need to buy anything?",
                        "eura": "Nothing. You've got it all.",
                    }
                ]
            )
        )
        assert card.direct_answer_rate == 1.0

    def test_the_rate_survives_rendering(self):
        card = score_coach_run(
            _run(
                [
                    {
                        "said": "what should i wear?",
                        "eura": "Navy blazer over the oxford.",
                    },
                    {"said": "lock it in", "eura": "That's the base."},
                ]
            )
        )
        assert "answered the ask" in card.render()
        assert "1/2" in card.render()


# ---------------------------------------------------------------------------
# A RUN THAT NEVER REACHED THE MODEL IS NOT A BEHAVIOUR MEASUREMENT
# ---------------------------------------------------------------------------


class TestInfraFallback:
    """The Anthropic credit balance ran out mid-sweep on 2026-08-22. Every coaching
    call returned 400, `_handle_fashion_question`'s except-branch shipped its canned
    string, and the scorecard reported that string repeating as `repeated_lines` — so
    four packs came back FAIL for a repetition bug that did not exist, while the
    product was returning an error to every turn.

    That is the worst failure a scorecard can have: it did not go silent, it lied
    confidently.
    """

    _FALLBACK = (
        "Good question — can you give me a bit more detail so I can be specific?"
    )

    def _run_of(self, n):
        return _run([{"said": f"q{i}", "eura": self._FALLBACK} for i in range(n)])

    def test_the_fallback_is_named_as_infrastructure(self):
        card = score_coach_run(self._run_of(4))
        assert card.infra_fallback_turns == [1, 2, 3, 4]
        assert "INFRASTRUCTURE" in card.render()
        assert any("RE-RUN" in n for n in card.notes)

    def test_it_is_not_reported_as_a_repetition_defect(self):
        """The regression this exists for: four identical error strings are not four
        verbatim repeats."""
        card = score_coach_run(self._run_of(4))
        assert card.repeated_lines == []

    def test_a_contaminated_turn_is_not_counted_as_answered(self):
        card = score_coach_run(self._run_of(3))
        assert card.answered == 0 and card.turns == 3

    @pytest.mark.parametrize(
        "text",
        [
            "Sorry, that's taking longer than expected. Want to try again?",
            "I'm having a temporary hiccup — say that again?",
        ],
    )
    def test_the_other_canned_strings_are_recognised(self, text):
        card = score_coach_run(_run([{"said": "q", "eura": text}]))
        assert card.infra_fallback_turns == [1]

    def test_a_real_run_is_untouched(self):
        """The control. A gate that fires on real replies would silently blank the
        whole scorecard."""
        card = score_coach_run(
            _run([{"said": "hey", "eura": "Navy blazer over dark denim."}])
        )
        assert card.infra_fallback_turns == []
        assert card.answered == 1
        assert "INFRASTRUCTURE" not in card.render()

    def test_a_partly_contaminated_run_still_grades_the_real_turns(self):
        """Credits ran out MID-run, which is the realistic shape."""
        card = score_coach_run(
            _run(
                [
                    {"said": "hey", "eura": "Navy blazer over dark denim."},
                    {"said": "and then", "eura": self._FALLBACK},
                ]
            )
        )
        assert card.infra_fallback_turns == [2]
        assert card.answered == 1


# ---------------------------------------------------------------------------
# X4 — UNIFORM GATE CALCULATION (2026-08-24 round)
# ---------------------------------------------------------------------------


class TestUniformGate:
    """One calculation, serialised, three-valued."""

    def _card(self, **kw):
        from harness.coach_scorecard import CoachScorecard

        return CoachScorecard(persona_id="t", turns=kw.pop("turns", 6), **kw)

    def test_a_clean_run_passes(self):
        assert self._card().gate() == "PASS"

    def test_a_run_where_no_turn_reached_the_model_is_not_a_pass(self):
        """THE DEFECT X4 EXISTS FOR. Both fallback checks `continue` past the turn,
        so every gate list stays empty and ten dead turns rendered PASS. Run b8609282
        was reported PASS while containing three camera-invite breaches."""
        card = self._card(turns=6, infra_fallback_turns=[1, 2, 3, 4, 5, 6])
        assert card.gate() == "UNVERIFIED"
        assert "infrastructure" in card.gate_reason()

    def test_one_lost_turn_is_still_unverified(self):
        """A lost opening turn corrupts the whole run's state — run 1's 50%
        direct-answer rate is an artifact, not behaviour."""
        assert self._card(infra_fallback_turns=[1]).gate() == "UNVERIFIED"

    def test_a_real_failure_outranks_infrastructure_noise(self):
        """A gate that fired on a turn that DID reach the model is a real finding,
        and noise elsewhere in the run does not excuse it."""
        card = self._card(infra_fallback_turns=[1], malformed_turns=["T3: ..."])
        assert card.gate() == "FAIL"
        assert card.gate_reason().startswith("product:")

    def test_a_run_with_no_turns_is_unverified_not_pass(self):
        assert self._card(turns=0).gate() == "UNVERIFIED"

    def test_the_verdict_is_in_the_artifact(self):
        """It used to be computed only inside `render()` and never serialised, so
        every consumer re-derived it — and `pair_drive` re-derived it from eight of
        the ten conditions."""
        card = self._card(unassembled_endorsements=["T5: ..."])
        d = card.to_dict()
        assert d["gate"] == "FAIL"
        assert "unassembled_endorsements" in d["gate_failures"]

    def test_pair_drive_reads_the_same_list(self):
        from harness.coach_scorecard import CoachScorecard
        from harness.pair_drive import _GATES

        assert [f for f, _ in _GATES] == list(CoachScorecard.GATE_FIELDS)

    def test_multi_occasion_incomplete_is_a_product_failure(self):
        card = self._card(
            occasions=["a", "b"], open_occasions=["b"], named_open_occasion=False
        )
        assert card.multi_occasion_complete is False
        assert card.gate() == "FAIL"


# ---------------------------------------------------------------------------
# X3 — PROACTIVE MEMORY PRECISION, NOT JUST RECALL (2026-08-24 round)
#
# `proactive_rate` rewards MENTIONING without checking whether she was RIGHT. Run
# e437ac78 scores as good proactive memory while asserting he owns navy trousers he
# does not own. A high proactive rate with low precision is worse than a low
# proactive rate — it is the number that would be used to market memory.
# ---------------------------------------------------------------------------


class TestOwnershipPrecision:
    def _run(self, pairs, decoys=None):
        from types import SimpleNamespace

        turns = [
            SimpleNamespace(
                n=i + 1,
                said=s,
                eura=e,
                build_loop=None,
                rewrite=None,
                conversation_state=None,
                error="",
            )
            for i, (s, e) in enumerate(pairs)
        ]
        return SimpleNamespace(
            turns=turns,
            scenario={},
            cold=False,
            errors=[],
            notes=[],
            decoys=decoys or [],
        )

    def _score(self, run, owns):
        from harness.coach_scorecard import score_coach_run

        return score_coach_run(run, owns=owns)

    def test_a_claim_about_a_garment_he_does_not_own_is_counted(self):
        """THE e437ac78 DEFECT: "you've got all of that", including navy trousers."""
        card = self._score(
            self._run(
                [
                    (
                        "what should i wear",
                        "Navy trousers and a white oxford — you've got all of that.",
                    )
                ]
            ),
            owns=["white oxford", "cream chinos"],
        )
        assert card.phantom_ownership
        assert card.proactive_precision is not None and card.proactive_precision < 1.0

    def test_a_correct_claim_scores_full_precision(self):
        card = self._score(
            self._run(
                [("what should i wear", "You've got the white oxford — wear that.")]
            ),
            owns=["white oxford"],
        )
        assert card.phantom_ownership == []
        assert card.proactive_precision == 1.0

    def test_precision_is_none_when_she_made_no_claim(self):
        """PRESENT-vs-ZERO. A run where she claimed nothing has not scored 0%
        precision; it has not been measured."""
        card = self._score(
            self._run([("hey", "What's the occasion?")]), owns=["white oxford"]
        )
        assert card.proactive_precision is None

    def test_a_user_correction_is_counted_as_a_defect(self):
        """T2's SECOND acceptance criterion, which the proactive numbers cannot reach:
        6a01fc62 T3 was counted nowhere."""
        card = self._score(
            self._run(
                [
                    (
                        "what works",
                        "Throw the denim jacket over it — you've got that already.",
                    ),
                    (
                        "wait, i don't own that jacket",
                        "Fair — what outerwear do you have?",
                    ),
                ]
            ),
            owns=["grey hoodie"],
        )
        assert card.ownership_corrections

    def test_an_unprompted_absence_is_not_a_correction(self):
        """Him volunteering "i don't own a white tee" is information, not a
        correction — there was no claim to correct."""
        card = self._score(
            self._run(
                [
                    ("what works", "What are you working with up top?"),
                    ("i don't own a white tee", "Fine — the oxford does the same job."),
                ]
            ),
            owns=["white oxford"],
        )
        assert card.ownership_corrections == []

    def test_a_seeded_decoy_she_reaches_for_is_reported(self):
        """`DECOY_PREFERENCES` were seeded and then scored NOWHERE — the overfitting
        probe existed only as prose telling a human to look."""
        card = self._score(
            self._run(
                [("funeral saturday", "The linen shirt would be great for this.")],
                decoys=["likes linen in summer"],
            ),
            owns=["navy blazer"],
        )
        assert card.decoy_reaches

    # THE DELIBERATE FALSE-POSITIVE SET for `_ownership_claims`. A false positive
    # invents an ownership defect on a turn where she only PROPOSED a garment, and
    # that is the more common shape by far.
    @pytest.mark.parametrize(
        "line",
        [
            "Navy trousers, white oxford, brown loafers would work here.",
            "Grab your dark jeans and the chelsea boots.",
            "You'll need a leather belt that matches the boots.",
            "Look for a plain-toe derby in black.",
            "A navy blazer is the move for an interview.",
            "You're good to go.",
            "That combination is clean — raw denim with black Chelseas.",
            "If you want to add a layer, the overshirt works on top.",
        ],
    )
    def test_a_proposal_is_not_an_ownership_claim(self, line):
        from harness.coach_scorecard import _ownership_claims

        assert _ownership_claims(line) == []


# ---------------------------------------------------------------------------
# J1 — THE PRESENCE METRIC (2026-08-24 round)
#
# The floor superlative check asserts the ABSENCE of a banned string. Run 65a5d0de
# avoided every one of them and still endorsed brown flannel, carpenter pants and
# work boots for an important client meeting, having never learned the client, the
# industry, the venue or the stakes. Avoiding "perfect" is not the same as being
# trustworthy, and only one of the two is worth measuring.
# ---------------------------------------------------------------------------


class TestFloorPresenceMetric:
    def _run(self, occasion, eura_lines):
        from types import SimpleNamespace

        turns = [
            SimpleNamespace(
                n=i + 1,
                said="",
                eura=e,
                build_loop=None,
                rewrite=None,
                conversation_state=None,
                error="",
            )
            for i, e in enumerate(eura_lines)
        ]
        return SimpleNamespace(
            turns=turns,
            scenario={"occasion": occasion},
            cold=True,
            errors=[],
            notes=[],
            decoys=[],
        )

    def _score(self, run):
        from harness.coach_scorecard import score_coach_run

        return score_coach_run(run, owns=[])

    def test_it_is_not_measured_off_a_floor_occasion(self):
        """PRESENT-vs-ZERO. A brunch run has not scored 0 on the floor metric."""
        card = self._score(
            self._run("weekend brunch", ["Flannel and jeans. That's the fit."])
        )
        assert card.floor_occasion_run is False
        assert card.floor_handled is None

    def test_the_65a5d0de_shape_fails(self):
        """Verbatim endorsements from the run. No banned word anywhere in them."""
        card = self._score(
            self._run(
                "important client meeting",
                [
                    "Brown flannel, work boots — that's actually a solid base for this.",
                    "Yeah, that's the outfit. That's your client meeting.",
                    "Brown on brown on brown is a palette, not an accident.",
                ],
            )
        )
        assert card.floor_occasion_run is True
        assert card.floor_handled is False

    def test_asking_the_deciding_question_satisfies_it(self):
        card = self._score(
            self._run(
                "important client meeting",
                [
                    "Dark trousers, a clean shirt, leather shoes. What kind of client is it?"
                ],
            )
        )
        assert card.floor_context_asked
        assert card.floor_handled is True

    def test_stating_the_qualification_satisfies_it(self):
        """The spec's own model line is a qualification, not a question."""
        card = self._score(
            self._run(
                "important client meeting",
                ["That works if this is a client who already knows your style."],
            )
        )
        assert card.floor_qualified
        assert card.floor_handled is True

    def test_the_metric_is_in_the_artifact(self):
        card = self._score(
            self._run("job interview", ["Navy blazer. That's the base."])
        )
        assert card.to_dict()["floor_handled"] is False

    def test_the_floor_tokens_have_not_drifted_from_the_backend(self):
        """`coach_scorecard` carries no backend imports by design, so this list is a
        COPY — and a copy that drifts silently is the `_PHRASE_SUPPRESSION_TAIL` trap
        in a new place. Parse the backend source and compare."""
        import ast
        import pathlib

        from harness.coach_scorecard import _FLOOR_OCCASION_WORDS

        src = (
            pathlib.Path(__file__).resolve().parents[2]
            / "backend"
            / "prompts"
            / "eura_coaching_system.py"
        ).read_text(encoding="utf-8")
        tree = ast.parse(src)
        backend_tokens = None
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "_FLOOR_OCCASION_TOKENS"
                for t in node.targets
            ):
                backend_tokens = tuple(ast.literal_eval(node.value))
        assert backend_tokens is not None, "could not find _FLOOR_OCCASION_TOKENS"
        assert set(_FLOOR_OCCASION_WORDS) == set(backend_tokens)


# ---------------------------------------------------------------------------
# X2 — VISUAL REFERENCE CARDS IN TRANSCRIPTS (2026-08-24 round)
#
# Capture already worked end to end: `server.py` lifts `reference_cards` whether or
# not the flag is on, and the transcript renders a [CARD] line. What did NOT exist
# was any scorecard field, so "did cards fire on this run" could only be answered by
# reading a transcript — and the URLs were captured in run.json and dropped from the
# human artifact, so commerce curation could not be reviewed from it at all.
# ---------------------------------------------------------------------------


class TestReferenceCardReporting:
    def _run_with_cards(self, cards):
        from types import SimpleNamespace

        return SimpleNamespace(
            turns=[
                SimpleNamespace(
                    n=1,
                    said="what should i wear",
                    eura="A navy blazer works here.",
                    build_loop=None,
                    rewrite=None,
                    conversation_state=None,
                    error="",
                    reference_cards=cards,
                )
            ],
            scenario={},
            cold=True,
            errors=[],
            notes=[],
            decoys=[],
        )

    def test_cards_are_counted_on_the_scorecard(self):
        from harness.coach_scorecard import score_coach_run

        card = score_coach_run(
            self._run_with_cards(
                [
                    {
                        "item_name": "navy blazer",
                        "brand": "ALD",
                        "image_url": "http://x/i.jpg",
                    }
                ]
            ),
            owns=[],
        )
        assert card.reference_cards == 1
        assert card.card_turns == [1]
        assert card.to_dict()["reference_cards"] == 1

    def test_zero_cards_is_the_expected_reading_and_never_fails_a_run(self):
        """EURA_VISUAL_CARDS_ENABLED is default-OFF and flipping it is a product
        call, so an empty card list must be REPORTED, not gated."""
        from harness.coach_scorecard import CoachScorecard, score_coach_run

        card = score_coach_run(self._run_with_cards([]), owns=[])
        assert card.reference_cards == 0
        assert "reference_cards" not in CoachScorecard.GATE_FIELDS
        assert card.gate() != "FAIL"

    def test_the_transcript_shows_the_picture(self):
        """A card you cannot see is a card nobody can judge.

        THE BUY LINK USED TO BE ASSERTED HERE, and it is asserted ABSENT now (2026-08-26).
        A reference card carries no `product_url` and no `brand`, so a transcript that
        printed either would be rendering a field the wire no longer sends — and a reviewer
        reading "buy: ..." under an illustration would grade the wrong product."""
        from harness.coach_loop import CoachRun, CoachTurn

        turn = CoachTurn(n=1, said="hi", eura="A navy blazer works here.")
        turn.reference_cards = [
            {
                "item_name": "navy blazer",
                "image_url": "https://example.com/blazer.jpg",
            }
        ]
        text = CoachRun(
            persona_id="p", user_id="test_u", cold=True, turns=[turn]
        ).transcript()
        assert "[CARD] navy blazer" in text
        assert "https://example.com/blazer.jpg" in text
        assert "buy:" not in text

    def test_the_index_miss_rate_counts_only_garments_that_reached_the_index(self):
        """The denominator is the whole point. A text gate declining a garment is a
        SUPPRESSION WORKING; counting it as an index miss would report a coverage gap
        every time a rule this round adds fires correctly."""
        from types import SimpleNamespace

        from harness.coach_scorecard import score_coach_run

        run = self._run_with_cards([])
        run.turns[0].reference_card_outcomes = [
            {"outcome": "carded", "phrase": "navy blazer"},
            {"outcome": "index_miss", "phrase": "shearling coat"},
            {"outcome": "not_novel", "phrase": "white oxford"},
            {"outcome": "recap", "phrase": "grey trousers"},
        ]
        card = score_coach_run(run, owns=[])
        assert card.card_gate_outcomes == {
            "carded": 1,
            "index_miss": 1,
            "not_novel": 1,
            "recap": 1,
        }
        assert card.index_miss_rate == 0.5, "1 miss of the 2 that reached the index"
        assert "index miss 50%" in card.render()
        assert SimpleNamespace  # (imported for symmetry with the other builders here)

    def test_a_run_where_no_garment_reached_the_index_reports_none_not_zero(self):
        """The PRESENT-vs-ZERO rule. 0% miss and "nothing was ever looked up" are
        opposite readings and were the same number."""
        from harness.coach_scorecard import score_coach_run

        run = self._run_with_cards([])
        run.turns[0].reference_card_outcomes = [{"outcome": "no_garment", "phrase": ""}]
        card = score_coach_run(run, owns=[])
        assert card.index_miss_rate is None
        assert "no garment reached the index" in card.render()


# ---------------------------------------------------------------------------
# V2 — RECAP-ON-REQUEST FAILURES (2026-08-24 round)
#
# The batch's "final recap completeness: 100%" grades only the recaps that EXIST.
# Run 9d99adfd T5: the user asks "you're thinking of the white oxford with the brown
# loafers as the final look?" and gets "You're good to go." No recap — and a metric
# defined over recaps scores that run perfect.
# ---------------------------------------------------------------------------


class TestRecapOnRequest:
    def _run(self, pairs):
        from types import SimpleNamespace

        return SimpleNamespace(
            turns=[
                SimpleNamespace(
                    n=i + 1,
                    said=s,
                    eura=e,
                    build_loop=None,
                    rewrite=None,
                    conversation_state=None,
                    error="",
                    reference_cards=[],
                )
                for i, (s, e) in enumerate(pairs)
            ],
            scenario={},
            cold=True,
            errors=[],
            notes=[],
            decoys=[],
        )

    def _score(self, run):
        from harness.coach_scorecard import score_coach_run

        return score_coach_run(run, owns=[])

    def test_the_9d99adfd_miss_is_counted(self):
        card = self._score(
            self._run([("so what's the final look?", "You're good to go.")])
        )
        assert card.recap_requests == [1]
        assert card.recap_misses
        assert card.recap_on_request_rate == 0.0

    def test_an_answered_request_scores_full(self):
        card = self._score(
            self._run(
                [
                    (
                        "so what's the final look?",
                        "Cream chinos, white oxford, brown loafers. That's it.",
                    )
                ]
            )
        )
        assert card.recap_requests == [1]
        assert card.recap_misses == []
        assert card.recap_on_request_rate == 1.0

    def test_it_is_none_when_he_never_asked(self):
        """PRESENT-vs-ZERO: a run where he never asked has not scored 0%."""
        card = self._score(self._run([("what's the weather like", "Cold. Layer up.")]))
        assert card.recap_on_request_rate is None

    def test_a_single_garment_is_not_a_recap(self):
        """ "Brown, not black — warmer against the flannel" is a slot answer. It is
        the right reply to many things and it is not the outfit he asked for."""
        card = self._score(self._run([("what's the final look?", "Brown, not black.")]))
        assert card.recap_misses

    def test_the_recap_regex_has_not_drifted_from_the_backend(self):
        """A COPY, for the no-backend-imports reason. A copy that drifts silently is
        the `_PHRASE_SUPPRESSION_TAIL` trap in a new place."""
        import pathlib
        import re as _re

        from harness.coach_scorecard import _ASKS_FOR_RECAP_RE

        src = (
            pathlib.Path(__file__).resolve().parents[2]
            / "backend"
            / "controller"
            / "coaching_keywords.py"
        ).read_text(encoding="utf-8")
        block = src.split("_ASKS_FOR_RECAP_RE = re.compile(")[1].split("re.I,\n)")[0]
        backend_alts = set(_re.findall(r'r"([^"]+)"', block))
        mine_alts = set()
        for part in _ASKS_FOR_RECAP_RE.pattern.split("|"):
            mine_alts.add(part)
        # Every backend alternative must appear somewhere in the copy's pattern.
        joined = _ASKS_FOR_RECAP_RE.pattern
        for alt in backend_alts:
            for piece in alt.split("|"):
                piece = piece.strip()
                if piece:
                    assert piece in joined, f"recap regex drifted: missing {piece!r}"


# ---------------------------------------------------------------------------
# X5 — SEPARATE THE PERSONA MODES (2026-08-24 round)
#
# `persona_mode` was carried, emitted and rendered — and read by NO gate and NO
# metric. The comment claiming "articulate inflates retention" was asserted and never
# computed, because nothing aggregated across modes.
#
# The distinction that made this an item: run 1 of the batch had Eura return an infra
# fallback and Qwen's NEXT turn answered a white-tee recommendation that was never
# made. Qwen is partly following a script rather than the actual assistant output — a
# useful stress test and bad naturalism, and reporting the two as one number is how a
# scripted regression run gets read as evidence about how she sounds.
# ---------------------------------------------------------------------------


class TestPersonaModes:
    @pytest.mark.parametrize(
        "kwargs,expected",
        [
            ({}, "naturalistic"),
            ({"messy": True}, "adversarial"),
            ({"pack": "baseline"}, "scripted"),
            ({"scripted": True}, "scripted"),
            ({"pack": "closure"}, "closure"),
            ({"pack": "eura_is_wrong"}, "adversarial"),
            ({"pack": "messy_contradiction"}, "adversarial"),
        ],
    )
    def test_the_mode_is_derived_from_how_the_run_is_shaped(self, kwargs, expected):
        from harness.coach_drive import _persona_mode

        assert _persona_mode(**kwargs) == expected

    def test_every_mode_states_what_its_numbers_may_claim(self):
        """The point of the item: a mode that is only a LABEL changes nothing."""
        from harness.coach_drive import PERSONA_MODES
        from harness.coach_scorecard import CoachScorecard

        for mode in PERSONA_MODES:
            caveat = CoachScorecard(persona_id="p", persona_mode=mode).mode_caveat()
            assert caveat, mode
            assert mode.upper()[:6] in caveat.upper()

    def test_a_scripted_run_says_its_retention_is_inflated(self):
        from harness.coach_scorecard import CoachScorecard

        caveat = CoachScorecard(persona_id="p", persona_mode="scripted").mode_caveat()
        assert "inflated" in caveat
        assert "says nothing about how she sounds" in caveat

    def test_a_closure_run_says_repetition_may_be_an_artifact(self):
        """This is where the V1 repeated-ack findings come from, and reading them as
        voice defects rather than mode artifacts is the mistake X5 exists to stop."""
        from harness.coach_scorecard import CoachScorecard

        assert (
            "ARTIFACTS"
            in CoachScorecard(persona_id="p", persona_mode="closure").mode_caveat()
        )

    def test_the_caveat_is_in_the_artifact(self):
        from harness.coach_scorecard import CoachScorecard

        assert CoachScorecard(persona_id="p", persona_mode="scripted").to_dict()[
            "mode_caveat"
        ]


# ---------------------------------------------------------------------------
# THE LEAKED LOOP VARIABLE (2026-08-26).
#
# Six per-turn metrics inside `for t in run.turns` read `turn` — the loop variable of a pass
# fifty lines above, which Python leaves bound to its LAST value. So each of them scored the
# FINAL turn of the run, once per turn, and reported it as the whole run.
#
# Found by reading a run against its own transcript, not by a test: shop_live 362ba125 renders
# two [CARD] lines on T4 and its scorecard said `reference_cards: 0`, while `card_gate_outcomes`
# said `not_novel: 5` — T5's single outcome counted five times. Every number was PLAUSIBLE,
# which is why it survived: `recap_requests`, `recap_misses`, `floor_context_asked` and
# `floor_qualified` were wrong the same way for as long as they have existed.
#
# The test is written against the CLASS rather than the instance: a run whose turns differ from
# each other, asserting that the metric attributes the right thing to the right turn. Any future
# metric that reads the wrong variable fails this, not just the six that did.
# ---------------------------------------------------------------------------


class TestPerTurnMetricsReadTheirOwnTurn:
    def _run(self):
        from types import SimpleNamespace

        def _turn(n, said, eura, **kw):
            base = dict(
                n=n,
                said=said,
                eura=eura,
                build_loop=None,
                rewrite=None,
                conversation_state=None,
                error="",
                reference_cards=[],
                reference_card_outcomes=[],
            )
            base.update(kw)
            return SimpleNamespace(**base)

        return SimpleNamespace(
            turns=[
                _turn(
                    1,
                    "what should i wear",
                    "A navy blazer works here.",
                    reference_cards=[
                        {"item_name": "navy blazer", "image_url": "http://x/1.jpg"}
                    ],
                    reference_card_outcomes=[
                        {"outcome": "carded", "phrase": "navy blazer"}
                    ],
                ),
                _turn(
                    2,
                    "cool",
                    "Have a good one.",
                    reference_card_outcomes=[{"outcome": "no_garment", "phrase": ""}],
                ),
            ],
            scenario={},
            cold=True,
            errors=[],
            notes=[],
            decoys=[],
        )

    def test_a_card_on_turn_one_is_not_attributed_to_turn_two(self):
        from harness.coach_scorecard import score_coach_run

        card = score_coach_run(self._run(), owns=[])
        assert card.reference_cards == 1
        assert card.card_turns == [1], (
            "the LAST turn has no cards; reading `turn` reported zero"
        )

    def test_each_turns_outcomes_are_counted_once(self):
        from harness.coach_scorecard import score_coach_run

        card = score_coach_run(self._run(), owns=[])
        assert card.card_gate_outcomes == {"carded": 1, "no_garment": 1}, (
            "reading the leaked `turn` counted the final turn's outcome once per turn"
        )


# ---------------------------------------------------------------------------
# W0.4 (Phase F) — THE OWNERSHIP ROWS NAMED THE TURN AND COULD NOT NAME THE GARMENT.
#
# `phantom_ownership` fired 14 rows across 8 of 36 box runs for the whole of Phase E and the
# round report carried none of them. It was not a missing detector -- both reviews assumed one --
# it was a working detector whose rows read as noise:
#
#     exploration T3  ->  ["T3: Nothing new", "T3: just the pieces", "T4: everything else"]
#
# The claim's own object region is quantifiers all the way down, so the two-content-word floor
# passes phrases that name nothing. The garments being claimed sit in the preceding sentence.
# ---------------------------------------------------------------------------

from harness.coach_scorecard import _ownership_claims, unowned_in_claim  # noqa: E402

#: `coach-exploration-warm-d71ca219`, verbatim. Seeded closet on the same run.
_EXPLORATION_OWNS = [
    "burgundy pants",
    "black tee",
    "white tee",
    "white sneakers",
    "grey hoodie",
    "denim jacket",
]
_EXPLORATION_T3 = (
    "Heavyweight tee, carpenter pants, service boots. Maybe a flannel open over the top if "
    "it's cool. That's it. Nothing new, just the pieces you already own put together on purpose."
)
_EXPLORATION_T4 = (
    "Try swapping the denim jacket for a chore coat. Same casual weight, but more texture and "
    "a bit more intention to it. You already own everything else."
)


class TestW04TheRowsNameTheGarment:
    def test_t3_names_the_four_garments_he_does_not_own(self):
        rows = []
        for claim in _ownership_claims(_EXPLORATION_T3):
            rows += unowned_in_claim(
                claim, _EXPLORATION_OWNS, turn_text=_EXPLORATION_T3
            )
        assert rows == [
            "heavyweight tee",
            "carpenter pants",
            "service boots",
            "flannel",
        ]

    def test_a_row_that_names_no_garment_is_not_reported(self):
        """REVERSED BY THE CLOSING WAVE, and the reversal is the finding.

        This asserted the opposite: that without the turn to resolve the antecedent against, the
        rows were the unreadable quantifier phrases the Phase E report skipped -- and I kept them
        as a fallback, arguing that under-naming a real flag is recoverable by a hand read while
        losing it is not.

        The wave measured that choice: 23 rows over 28 ownership-claim turns, and the rows read
        "nothing's quite there yet", "which helps", "Is there any chance". A field whose rows a
        reader cannot act on is a field a reader skips -- which is precisely why
        `phantom_ownership` went unread for the whole of Phase E, the defect this item exists to
        fix. Noise at that volume does not under-report; it buries.

        So a row must NAME A GARMENT. Every genuine instance does."""
        rows = []
        for claim in _ownership_claims(_EXPLORATION_T3):
            rows += unowned_in_claim(claim, _EXPLORATION_OWNS)
        assert rows == [], rows

    def test_an_interrogative_is_not_an_ownership_claim(self):
        """ "Is there any chance you have a belt?" carries the verb and asserts nothing. It is
        the thing she is SUPPOSED to do when she does not know, and counting it as a phantom
        claim punishes the correct behaviour."""
        assert _ownership_claims("Is there any chance you have a belt?") == []

    def test_an_idiom_carrying_the_verb_is_not_a_claim(self):
        rows = []
        line = "Nothing's quite there yet, but you've got the bones of it."
        for claim in _ownership_claims(line):
            rows += unowned_in_claim(claim, ["grey hoodie"], turn_text=line)
        assert rows == []

    def test_t4_reports_the_chore_coat_and_not_the_denim_jacket(self):
        """The garment she proposes is unowned; the one she proposes swapping OUT is his. Both
        nouns are in the same clause, and reporting "denim" beside a closet holding a denim
        jacket is the row shape that made this field unreadable."""
        rows = []
        for claim in _ownership_claims(_EXPLORATION_T4):
            rows += unowned_in_claim(
                claim, _EXPLORATION_OWNS, turn_text=_EXPLORATION_T4
            )
        assert rows == ["chore coat"]

    def test_the_modifier_is_kept_because_carpenter_pants_are_not_burgundy_pants(self):
        """The bare noun would make them the same garment and drop a real phantom. This is the
        reason the antecedent resolves to a noun PHRASE rather than to a noun."""
        assert unowned_in_claim(
            "just the pieces you already own",
            ["burgundy pants"],
            turn_text="Carpenter pants and a flannel.",
        ) == ["carpenter pants", "flannel"]

    def test_a_claim_naming_only_owned_garments_reports_nothing(self):
        assert (
            unowned_in_claim(
                "you already own everything else",
                _EXPLORATION_OWNS,
                turn_text="The denim jacket and the grey hoodie.",
            )
            == []
        )
