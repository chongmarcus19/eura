"""S3: one ask, then a default with the assumption said out loud.

THE WIDEST DEFECT THE cdv3 WAVE LEFT, and this round's OFF-arm baseline put a number on it:
0/3 on `interrupts` and 0/3 on `monosyllabic`. She asks, does not get an answer, and either
asks again or proceeds as though answered.

  `interrupts`   "Which jacket are you in right now?" at T2, T3 and T4. Never answered. All
                 three reps close cleanly having accomplished nothing.
  `monosyllabic` "What's your office like. More casual, or do people dress it up?" -> "yeah"
                 -> a full outfit. "Yeah" is not an answer to an either/or, and she never
                 said she was assuming anything.

WHY TOPICS AND NOT SENTENCES. `response_rewriter._question_key` returns "jacket right" for
"Which jacket are you in right now?" and "about asking jacket" for "Which jacket were you
asking about?" -- one jacket, three asks, three keys. That is the key
`suppress_repeat_question` matches on, so the shipped suppressor cannot see this shape either.

EVERY CASE BELOW IS A LINE FROM A REAL RUN. `answers_topic` read backwards three times while
this was being built, and each time the fix came from a transcript rather than from thinking
harder about the rule.
"""

import pytest

from controller.coaching_keywords import answers_topic, question_topics, unanswered_topics


# ---------------------------------------------------------------------------------------
# what counts as an ask
# ---------------------------------------------------------------------------------------


def test_a_question_is_keyed_by_what_it_is_about():
    assert question_topics("Which jacket are you in right now?") == ["jacket"]
    assert question_topics("Which jacket were you asking about?") == ["jacket"]


def test_a_report_of_a_question_is_not_a_fresh_ask():
    """`interrupts` T3. Counting it would inflate every ask count in the wave."""
    assert question_topics("You were asking about a jacket. I had just asked which one.") == []


def test_her_questions_do_not_need_a_question_mark():
    """Recorded in `_ANY_QUESTION_RE`: she ends questions on a full stop constantly."""
    assert question_topics("What's your office like. More casual, or do people dress it up?") == ["office"]


# ---------------------------------------------------------------------------------------
# what counts as an answer -- three lines, three bugs, all from transcripts
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reply,topic,expected,why",
    [
        ("the navy one", "jacket", True, "a direct answer, short"),
        ("black tie", "dress code", True, "two words, answers without repeating the topic"),
        ("my office is pretty casual", "office", True, "names the topic"),
        ("yeah", "office", False, "AN AFFIRMATION IS NOT AN ANSWER TO AN EITHER/OR -- monosyllabic T2"),
        ("dunno", "jacket", False, "a shrug"),
        (
            "no forget the boots, what about the jacket, is the jacket the problem",
            "jacket",
            False,
            "REDIRECT. Names the jacket twice and answers nothing -- interrupts T2. A name check "
            "placed before the redirect check marked this answered and S3 never fired.",
        ),
        (
            "sorry i got pulled away. what were we doing",
            "jacket",
            False,
            "HE ASKED SOMETHING BACK. Six words, no redirect vocabulary, an answer to nothing.",
        ),
        (
            "right. so what did we land on for the top half",
            "jacket",
            False,
            "A QUESTION WITH NO QUESTION MARK, opening on a discourse marker. Matching only the "
            "start of the whole reply let this read as substantive and popped the topic.",
        ),
    ],
)
def test_answers_topic(reply, topic, expected, why):
    assert answers_topic(reply, topic) is expected, why


# ---------------------------------------------------------------------------------------
# the two packs, end to end
# ---------------------------------------------------------------------------------------


def test_interrupts_keeps_the_jacket_open_across_the_whole_pack():
    """THE REGRESSION. Every intermediate version of this popped the topic somewhere."""
    hers = [
        "Yeah they work.",
        "What jacket are you working with?",
        "You were asking about a jacket.",
        "We got cut off. What are you working with up top?",
    ]
    his = [
        "no forget the boots",
        "sorry i got pulled away. what were we doing",
        "right. so what did we land on for the top half",
        "ok good",
    ]
    assert unanswered_topics(hers, his).get("jacket") == 1


def test_monosyllabic_yeah_leaves_the_office_question_open():
    assert unanswered_topics(["What's your office like. More casual, or do people dress it up?"], ["yeah"]) == {
        "office": 1
    }


def test_an_answered_topic_leaves_the_map():
    assert unanswered_topics(["What jacket are you in?"], ["the navy blazer"]) == {}


def test_a_topic_answered_later_does_not_count():
    assert unanswered_topics(["What jacket?", "Right."], ["hold on", "the navy one"]) == {}


# ---------------------------------------------------------------------------------------
# the contract every predicate in this module carries
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("junk", [None, "", 42, [], {"a": 1}, "   "])
def test_nothing_raises_into_the_caller(junk):
    assert question_topics(junk) == []
    assert answers_topic(junk, "jacket") is False
    assert unanswered_topics(junk, junk) == {}


def test_the_flag_defaults_off_so_none_of_this_is_live_yet():
    from controller.s_flags import S3_ONE_ASK, s_on

    import os

    os.environ.pop(S3_ONE_ASK, None)
    assert s_on(S3_ONE_ASK) is False


# ---------------------------------------------------------------------------------------
# the alignment, which is the part that is easy to get silently wrong
# ---------------------------------------------------------------------------------------


def test_her_turn_is_paired_with_his_next_reply_not_his_previous_one():
    """OFF BY ONE HERE AND S3 FIRES ON THE WRONG TURNS, WITH NOTHING RAISED.

    `conversation_history` stores exchanges as {user, mira}: his words and then hers, from the
    SAME turn. So her turn i is answered by the user half of exchange i+1, and the controller
    shifts by one to line them up. Get it backwards and every question is judged against the
    reply that preceded it -- which reads as answered almost always, because his opening turn
    is usually substantive.

    This pins the shift by making the two orderings give opposite answers.
    """
    hers = ["What jacket are you in?", "Right."]
    his_replies_shifted = ["hold on, forget it", ""]  # what the controller passes
    his_replies_unshifted = ["the navy blazer", "hold on, forget it"]  # the wrong pairing

    assert unanswered_topics(hers, his_replies_shifted) == {"jacket": 1}
    assert unanswered_topics(hers, his_replies_unshifted) == {}


def test_the_controller_shifts_the_history_by_one():
    """The expression itself, pinned at source, because the behavioural path needs a database."""
    import re
    from pathlib import Path

    src = (Path(__file__).parent.parent / "controller" / "eura_controller.py").read_text()
    code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#"))
    assert re.search(r"_unanswered_topics\(\s*eura,\s*user\[1:\]\s*\+\s*\[\"\"\]\s*\)", code), (
        "the one-turn shift that pairs her question with his NEXT reply is gone or changed"
    )
