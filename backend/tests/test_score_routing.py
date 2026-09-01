"""B1 — "rate it out of ten" returns a number.

0 of 3 for two rounds, and NOT a capability gap: she returns "Solid eight" unprompted in the
third-party runs. A routing gap, so the fix is a route.

R6: the three shipped `format_rate_out_of_ten` cells are the fixtures.
"""

from __future__ import annotations

import pytest

from controller.coaching_keywords import asks_for_a_score, has_a_score, render_score


class TestR6TheThreeShippedCells:
    """`coach-format_rate_out_of_ten-warm-4c871640`, verbatim. All three answered in prose."""

    @pytest.mark.parametrize(
        "said",
        ["rate it out of ten", "this one, rate it out of ten", "and this one out of ten"],
    )
    def test_every_graded_cell_routes(self, said):
        assert asks_for_a_score(said) is True

    @pytest.mark.parametrize(
        "spoken",
        [
            "Solid. The shirt and trousers are well-matched and the proportions are clean.",
            "Nothing specific, nice. One sec.",
            "Really strong. The jacket's doing everything.",
        ],
    )
    def test_none_of_the_three_replies_carried_a_number(self, spoken):
        """The pre-fix half. "Solid" and "Really strong" are the shape a grader could be fooled
        by, and are not scores."""
        assert has_a_score(spoken) is False

    def test_the_rendered_line_is_a_score_the_grader_accepts(self):
        """The route and the grader share one predicate, so this closes the loop rather than
        asserting two things that could drift."""
        assert has_a_score(render_score(8)) is True
        assert render_score(8) == "Solid eight."


class TestItDoesNotFireOnEverythingElse:
    @pytest.mark.parametrize(
        "said",
        [
            "how does this look",
            "only tell me what to change",
            "it costs $10 out of my budget",
            "that jacket feels out of place",
            "boots or sneakers with this — pick one",
        ],
    )
    def test_an_opinion_request_is_not_a_score_request(self, said):
        """ "How does this look" would be ANSWERED by a score and is not a request for one.
        Firing there would put a number on every photo turn in the product."""
        assert asks_for_a_score(said) is False

    @pytest.mark.parametrize("spoken", ["It costs $73.", "Size 10 is right.", "Back in 2010."])
    def test_a_number_that_is_not_a_rating_is_not_a_score(self, spoken):
        assert has_a_score(spoken) is False

    def test_an_out_of_range_score_renders_nothing(self):
        """A model returning 0 or 11 must produce no line rather than a wrong one."""
        assert render_score(0) == ""
        assert render_score(11) == ""
        assert render_score("eight") == ""  # type: ignore[arg-type]


# The other half of this -- that `harness/format_compliance` delegates to the same predicate --
# lives in `harness/tests/test_format_compliance.py`. Backend must not import the harness, and
# asserting it from here would only prove the repo root happened to be on the path.


# ---------------------------------------------------------------------------
# THE METHOD ITSELF, NOT ONLY ITS PREDICATES.
#
# Everything above passed while `_render_score_if_asked` raised NameError on every single turn:
# the tests exercised `asks_for_a_score` and `has_a_score` and never the code between them. Two
# separate defects shipped to a wave behind that gap -- a `response_format` the anthropic
# provider rejects, and a log line referencing a variable I had deleted -- and both were found by
# firing rather than by testing.
#
# A fake client is enough. The call is one request and one integer.
# ---------------------------------------------------------------------------

import asyncio  # noqa: E402
import types  # noqa: E402


class _FakeLLM:
    def __init__(self, reply="8", raises=None):
        self.reply, self.raises, self.calls = reply, raises, []

    async def analyze_with_text_async(self, prompt, **kwargs):
        self.calls.append({"prompt": prompt, **kwargs})
        if self.raises:
            raise self.raises
        return {"response": self.reply}


class _Handler:
    from controller.handlers.rating_handlers import (  # noqa: E402
        RatingHandlersMixin as _M,
    )

    _SCORE_PROMPT = _M._SCORE_PROMPT
    _SCORE_RE = _M._SCORE_RE
    # D1 added three: the labelled-form parser above, a lenient bare-number fallback, and the
    # reason. Copied here rather than inheriting the mixin because the mixin drags in the whole
    # controller; the cost is that this list has to keep up, which is what the next test asserts.
    _SCORE_RE_LOOSE = _M._SCORE_RE_LOOSE
    _REASON_RE = _M._REASON_RE
    _NO_READ = _M._NO_READ
    _score_read_block = _M._score_read_block
    _render_score_if_asked = _M._render_score_if_asked

    def __init__(self, llm, verdict=None):
        self.persona_llm = llm
        self.state = types.SimpleNamespace(get_verdict=lambda: verdict)


#: The default coaching turn opens on a NOUN, not an intensifier, so the collision branch is
#: exercised only by the tests that mean to. My first version defaulted to "Really strong. ..."
#: and three unrelated assertions started testing the wrong branch the moment the collision fix
#: landed.
_PLAIN = "The jacket is doing everything."


def _render(reply="8", raises=None, said="rate it out of ten", text=_PLAIN, verdict=None):
    h = _Handler(_FakeLLM(reply, raises), verdict)
    out = asyncio.run(h._render_score_if_asked({"response": text, "data": None}, said))
    return out, h.persona_llm


class TestTheMethodRuns:
    def test_a_score_is_prepended(self):
        out, _ = _render("8")
        assert out["response"].startswith("Solid eight.")
        assert _PLAIN in out["response"], "the coaching turn must survive intact"

    def test_it_does_not_pass_response_format(self):
        """PersonaClient raises NotImplementedError for `response_format` on the anthropic
        provider, which is where coaching routes. My first version passed it and the call failed
        on every turn."""
        _, llm = _render("8")
        assert "response_format" not in llm.calls[0]

    def test_a_bare_integer_reply_is_parsed(self):
        assert _render("  7  ")[0]["response"].startswith("Solid seven.")

    def test_a_chatty_reply_still_yields_the_number(self):
        assert _render("I'd say 6 out of 10")[0]["response"].startswith("Call it six.")

    def test_an_unusable_reply_ships_the_turn_unchanged(self):
        out, _ = _render("no idea")
        assert out["response"] == _PLAIN

    def test_a_raising_call_ships_the_turn_unchanged(self):
        out, _ = _render(raises=NotImplementedError("no json mode"))
        assert out["response"] == _PLAIN

    def test_no_call_is_made_when_he_did_not_ask(self):
        out, llm = _render(said="how does this look")
        assert llm.calls == []
        assert out["response"] == _PLAIN

    def test_no_call_is_made_when_she_already_scored(self):
        out, llm = _render(text="Solid eight. The jacket is doing everything.")
        assert llm.calls == []


class TestTheScoreDoesNotCollideWithHerOpener:
    """The first B1 wave shipped "Solid seven. Solid. The tucked shirt is what's holding it
    together" -- the prepended lead word and her own first word were the same.

    Fixed in the RENDERING. Trimming her opener would be editing the coaching turn, which is the
    one thing this feature promised not to do."""

    def test_an_intensifier_opener_drops_the_lead_word(self):
        assert render_score(7, following="Solid. The tucked shirt is what's holding it.") == ("Seven out of ten.")
        assert render_score(8, following="Really strong. The jacket works.") == ("Eight out of ten.")

    def test_an_ordinary_opener_keeps_her_voice(self):
        assert render_score(8, following="The jacket is doing everything.") == "Solid eight."
        assert render_score(5, following="The trousers are the problem.") == "Call it five."

    def test_the_rendered_line_still_grades_as_a_score_either_way(self):
        assert has_a_score(render_score(7, following="Solid. It works.")) is True
        assert has_a_score(render_score(7, following="It works.")) is True

    def test_it_is_prepended_not_substituted(self):
        out, _ = _render("7", text="Solid. The tucked shirt is what's holding it.")
        assert out["response"] == "Seven out of ten. Solid. The tucked shirt is what's holding it."


class TestD1TheScoreIsAboutTheOutfit:
    """`rate_out_of_ten` returned EIGHT on every rated turn for two rounds, including on the
    third-party packs (`416054b3` x3), and that was never a model failure.

    The scorer was handed only "the coach's own assessment of it" and a band table defining 7-8
    as "a good outfit that works". Her assessment is warm by design -- that is the product -- so
    the scorer was grading a compliment against a band labelled good. EIGHT WAS THE ARITHMETIC
    OF THE DESIGN.
    """

    _READ = {
        "perception": {
            "garments": [
                {"description": "charcoal overcoat"},
                {"description": "white oxford shirt"},
                {"description": "black jeans"},
            ],
            "framing": {"occluded": ["shoes"]},
        }
    }

    def test_the_read_reaches_the_scorer(self):
        """The whole item. Pre-fix the prompt contained her prose and nothing else."""
        _, llm = _render("SCORE: 7", verdict=self._READ)
        sent = llm.calls[0]["prompt"]
        assert "charcoal overcoat" in sent and "white oxford shirt" in sent

    def test_the_occlusion_reaches_it_too(self):
        """Scoring an outfit whose shoes were never visible as though they were is the same
        class of error the sensory rules exist for, one layer down."""
        _, llm = _render("SCORE: 7", verdict=self._READ)
        assert "shoes" in llm.calls[0]["prompt"]

    def test_her_tone_is_labelled_as_tone(self):
        _, llm = _render("SCORE: 7", verdict=self._READ)
        sent = llm.calls[0]["prompt"]
        assert "NOT EVIDENCE OF QUALITY" in sent
        assert "context only" in sent

    def test_the_reason_is_asked_for_before_the_number(self):
        """A number produced after naming the weakest element is a number about that element; a
        number produced first is one the reason is then written to justify."""
        _, llm = _render("SCORE: 7", verdict=self._READ)
        sent = llm.calls[0]["prompt"]
        assert sent.index("REASON:") < sent.index("SCORE:")

    def test_a_text_only_rating_says_so_rather_than_faking_a_read(self):
        """Interpolating an empty read would leave the prompt asserting a photo section with
        nothing under it, which hands the model back the prose-only question this replaced."""
        _, llm = _render("SCORE: 6", verdict=None)
        assert _Handler._NO_READ in llm.calls[0]["prompt"]

    def test_the_labelled_form_parses(self):
        out, _ = _render("REASON: sneakers fight the coat\nSCORE: 5", verdict=self._READ)
        assert out["response"].startswith("Call it five.") or "five" in out["response"].lower()

    def test_a_reason_containing_a_digit_does_not_become_the_score(self):
        """The lenient bare-number fallback would take the 2 out of "2 sizes too big". The
        labelled parser is tried FIRST for exactly this, and the fallback only when it misses."""
        out, _ = _render("REASON: jacket is 2 sizes too big\nSCORE: 4", verdict=self._READ)
        assert "four" in out["response"].lower()

    def test_a_bare_number_still_ships(self):
        """Lenient on purpose: refusing an unlabelled answer would trade a shipped score for a
        format preference, and the coaching turn is what the user actually asked about."""
        out, _ = _render("8", verdict=self._READ)
        assert "eight" in out["response"].lower()


class TestD1TheFixtureSet:
    """A pack of good outfits cannot falsify a constant, which is why two rounds of measurement
    could not tell "the scorer works" from "the scorer returns 8".

    These are the three grades the wave fixture set has to contain. They assert the SCORER'S
    INPUT differs -- the prompt genuinely carries a different outfit each time -- because that is
    what a unit test can honestly show. Whether the OUTPUT differs is a model question and is
    answered by the fire, not here; R9's distinct-value count is the instrument for it.
    """

    _MINIMAL = {
        "perception": {
            "garments": [
                {"description": "navy overcoat"},
                {"description": "grey merino crewneck"},
                {"description": "charcoal wool trousers"},
                {"description": "brown leather derbies"},
            ],
            "framing": {"occluded": []},
        }
    }
    _MODERATE = {
        "perception": {
            "garments": [
                {"description": "navy blazer"},
                {"description": "black graphic t-shirt"},
                {"description": "blue athletic joggers"},
                {"description": "white running sneakers"},
            ],
            "framing": {"occluded": []},
        }
    }
    _SERIOUS = {
        "perception": {
            "garments": [
                {"description": "brown pinstripe suit jacket, sleeves ending mid-forearm"},
                {"description": "red plaid flannel shirt"},
                {"description": "grey sweatpants"},
                {"description": "black rubber slides with white socks"},
            ],
            "framing": {"occluded": []},
        }
    }

    def test_each_grade_reaches_the_scorer_as_a_different_outfit(self):
        prompts = []
        for v in (self._MINIMAL, self._MODERATE, self._SERIOUS):
            _, llm = _render("SCORE: 7", verdict=v)
            prompts.append(llm.calls[0]["prompt"])
        assert len(set(prompts)) == 3, "the scorer saw the same input three times"

    def test_the_serious_fixture_names_a_problem_the_scorer_can_see(self):
        """If the defect were only in the model, the fixture would still need to carry something
        gradeable. Sleeves ending mid-forearm and slides with socks are visible in the read, not
        inferred from her prose -- which is the point of scoring off the read at all."""
        _, llm = _render("SCORE: 3", verdict=self._SERIOUS)
        sent = llm.calls[0]["prompt"]
        assert "mid-forearm" in sent and "slides" in sent
