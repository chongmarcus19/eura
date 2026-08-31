"""The revision detector, against the pairs that actually shipped wrong.

Every "revision" case below is a verbatim pair from the 2026-08-31 prod session (Railway logs,
session 522584bb / f41a3284). Every "distinct" case is a pair of consecutive real turns from the
same session that must NOT collapse. If a threshold change makes a distinct pair read as a
revision, that is a turn the user said and Eura would never answer.

Run:  cd backend && pytest tests/test_utterance_revision.py -q
"""

from __future__ import annotations

import pytest

from utils.utterance import SIMILARITY_FLOOR, classify_revision, normalize


# ---------------------------------------------------------------------------
# normalize
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        (
            "What are the latest trends going on in fashion right now.",
            "what are the latest trends going on in fashion right now",
        ),
        (
            "What are the latest trends going on in fashion right now?",
            "what are the latest trends going on in fashion right now",
        ),
        ("It's  right   now summer", "it's right now summer"),
        ("It’s right now summer", "it's right now summer"),
        ("so it's gonna be like", "so it's going to be like"),
        ("I wanna find shorts", "i want to find shorts"),
        ("  Hey.  ", "hey"),
        ("", ""),
    ],
)
def test_normalize(raw, expected):
    assert normalize(raw) == expected


def test_normalize_keeps_interior_punctuation():
    """H&M and 5" are meaning-bearing. Only TERMINAL punctuation is folded."""
    assert normalize("find me H&M shirts.") == "find me h&m shirts"
    assert normalize('shorts with a 5" inseam') == 'shorts with a 5" inseam'


# ---------------------------------------------------------------------------
# classify_revision — the real pairs
# ---------------------------------------------------------------------------

# (previous, current, expected_kind) — all three from the prod session.
REVISION_PAIRS = [
    # 17:36:25 / 17:36:30, messages=117 both. Punctuation only; the second answer scolded the user.
    (
        "What are the latest trends going on in fashion right now.",
        "What are the latest trends going on in fashion right now?",
        "exact",
    ),
    # 17:33:58 / 17:34:05, messages=43 both. He finished the sentence; she answered both halves,
    # and the second answer kept the first one's 95-degree assumption.
    (
        "It's right now summer in Texas, so it's going to be like.",
        "It's right now summer in Texas, so it's gonna be like 80 degrees. It's pretty hot.",
        "prefix",
    ),
    # 17:36:13 / 17:36:17, messages=114 both. This one the old exact-hash dedup did catch.
    (
        "No, I want to talk to you a little.",
        "No, I want to talk to you a little.",
        "exact",
    ),
    # 17:32:23 / 17:32:26, messages=8 both. Found by this test suite, not by reading the log:
    # it was first written into DISTINCT_PAIRS below and the detector disagreed. The message
    # count settled it — "Uh." was answered on its own (that turn logged handler error=true)
    # and then the finished sentence was answered again.
    (
        "Uh.",
        "Uh I'm just going to work. I work at a tech company.",
        "prefix",
    ),
    # 17:36:10 / 17:36:13, messages=114 both. The comma lands on the shared word, which is why
    # the prefix test tokenizes rather than whitespace-splitting.
    (
        "No.",
        "No, I want to talk to you a little.",
        "prefix",
    ),
]


@pytest.mark.parametrize("previous,current,expected_kind", REVISION_PAIRS)
def test_real_revision_pairs_are_detected(previous, current, expected_kind):
    kind, _similarity = classify_revision(previous, current)
    assert kind == expected_kind


# Consecutive REAL turns from the same session. None may read as a revision.
DISTINCT_PAIRS = [
    ("Make me an outfit.", "Then."),
    ("Then.", "Uh."),
    ("People actually dress it up a bit more than this.", "What did he say?"),
    ("Can you make me a outfit for going on a trail run?", "Uh I don't have any running gear at all."),
    ("Yes, find me some options.", "Can you find me shorts that are five inches in seam?"),
    ("I love you.", "No."),
    ("Can you just find me uni cloth shirts?", "Can you just find me some H and M items?"),
]


@pytest.mark.parametrize("previous,current", DISTINCT_PAIRS)
def test_distinct_turns_are_not_revisions(previous, current):
    kind, similarity = classify_revision(previous, current)
    assert kind == "", f"{previous!r} -> {current!r} misread as {kind!r} (sim={similarity:.2f})"


def test_prefix_is_word_wise_not_character_wise():
    """'the shirt' must not read as a revision of 'the shirts'. A revision adds WORDS."""
    assert classify_revision("find me the shirt", "find me the shirts")[0] != "prefix"
    assert classify_revision("find me the shirt", "find me the shirt in navy")[0] == "prefix"


def test_a_bare_yes_is_a_prefix_of_much_and_needs_the_caller_to_disagree():
    """The text leg alone over-fires on very short openers, and is supposed to.

    "no" prefixes "no i want to talk to you a little" — which in the real session WAS a revision
    (messages=114 both times). But "yes" would equally prefix "yes find me some options", which
    on a different turn is a genuine follow-up. The text cannot tell those apart, which is why
    the caller requires message-count parity as the first condition. Pinned so nobody later
    "fixes" the over-firing here and breaks the pairing rule.
    """
    assert classify_revision("Yes.", "Yes, find me some options.")[0] == "prefix"


def test_empty_input_is_never_a_revision():
    assert classify_revision("", "anything") == ("", 0.0)
    assert classify_revision("anything", "") == ("", 0.0)


def test_similarity_floor_is_documented_and_sane():
    assert 0.7 < SIMILARITY_FLOOR < 1.0
