"""W2 Step 0a — the timeout carry line must be English before it is reused.

WHY THIS RAN FIRST. `EURA_S7_TIMEOUT_CARRY` (s_flags.py) has existed, default off, since the S7
work, and `base__timeout_carry_{bereavement,casual,wedding}` exist to exercise it. They have
returned UNVERIFIED in every wave because the flag has never been on, so nobody had seen the
output. W2 plans to port this mechanism to the `api_error` path — a flag flip is an hour and zero
code and it settles whether that is a reuse or a rewrite.

WHAT THE FLIP FOUND. The mechanism works: the occasion survives the failure, which is the whole
point of the item. The COPY did not. Three of nine lines were broken English, because the
template is `For {occasion},` and the FSM's `occasion` is not guaranteed to be a noun phrase — it
can hold a clause lifted straight from the utterance:

    "For a there's a memorial on saturday, the safe version is..."
    "For a meeting friends for a pint later, you're safe in..."
    "For a casual, you're safe in..."

`_s7_with_article` already existed for the nearby case ("For funeral on saturday" is not English)
and its docstring names that problem exactly — it just assumed the slot always held a noun phrase.

A fallback whose job is to sound like she kept the request cannot ship a sentence that reads as a
bug. When the slot is not fillable, the no-occasion line still says the request survived and is
grammatical, so that is the honest degradation.

STILL OPEN, AND IT IS A COPY DECISION RATHER THAN A DEFECT IN THIS FILE: a wedding takes
`_S7_ORDINARY`, which offers "something plain and dark on the bottom with a clean top". That is
funeral advice. `_occasion_is_sensitive` splits bereavement from everything else, but a wedding is
a floor occasion that is not a bereavement, and it has no line of its own. Flagged for Marcus
rather than invented here.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.mira_controller import MiraController  # noqa: E402


class TestOnlyANounPhraseIsSpliced:
    def test_a_bare_head_noun_gets_its_article_back(self):
        assert MiraController._s7_with_article("funeral service on saturday") == ("a funeral service on saturday")
        assert MiraController._s7_with_article("interview") == "an interview"

    def test_an_existing_determiner_is_left_alone(self):
        assert MiraController._s7_with_article("a wedding") == "a wedding"
        assert MiraController._s7_with_article("my brother's wedding") == "my brother's wedding"

    def test_a_clause_is_refused_rather_than_spliced(self):
        """The three lines the flag flip actually produced."""
        for clause in (
            "there's a memorial on saturday",
            "meeting friends for a pint later",
            "i'm going to a wedding",
            "got a funeral saturday",
        ):
            assert MiraController._s7_with_article(clause) is None, clause

    def test_a_bare_class_is_refused(self):
        """ "For a casual" is not English, and `casual` is not an occasion he named."""
        for cls in ("casual", "formal", "work"):
            assert MiraController._s7_with_article(cls) is None, cls

    def test_empty_is_refused(self):
        assert MiraController._s7_with_article("") is None
        assert MiraController._s7_with_article("   ") is None


class TestTheTemplatesStayOneLiteralEach:
    """`test_infra_fallback_coverage` scans these literal by literal, so a split string would
    hide a canned line from every instrument that counts them. Pinned here too because the fix
    above edits the code immediately around them."""

    def test_each_carry_line_is_a_single_literal(self):
        src = Path(__file__).parent.parent.joinpath("controller/mira_controller.py").read_text()
        for name, stem in (
            ("_S7_SENSITIVE", "the safe version is your darkest plain pieces"),
            ("_S7_ORDINARY", "you're safe in something plain and dark on the bottom"),
            ("_S7_NO_OCCASION", "Nothing's lost, I've still got what you asked."),
            ("_S7_AGAIN", "What I said stands, and I've still got what you asked for."),
        ):
            assert stem in src, f"{name} lost its countable stem"
