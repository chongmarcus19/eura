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
    def test_a_second_echo_fails_the_gate(self):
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
        assert "FAIL" in card.render()
        assert any("second time" in n for n in card.notes)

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
