"""CRITIC-SPEAK — the register complaint from the 2026-08-12 founder review, pinned.

"I wish it sounded like you were talking to a friend" was the note every part of that session ended
on, and the examples were not schema leaks. Every one of these is fluent English:

    "The socks are doing exactly what you want"
    "That botanical print is carrying the whole thing"
    "the scale of it gives you that across-the-room presence"
    "they give the dark base somewhere to land"

Founder response: "no one talks like that genuinely." It is the register of a caption under a
runway photo, not of somebody standing in your kitchen.

WHY A DETERMINISTIC BACKSTOP AND NOT JUST A PROMPT BAN. Prompt-only bans on NATURAL phrases do not
hold — that is the whole reason the SWAP mechanism exists (#601/#602 established it for the
pipeline-vocabulary leak). These are worse than schema tokens for exactly that reason: nothing about
them looks wrong to the model.

THE FALSE-POSITIVE HALF IS THE HARD HALF, and it is why the negative cases below carry as much
weight as the positive ones. "the tailoring is doing a lot for the shoulders" is a good sentence
saying something specific. A scrub that mangles it to catch "the proportions are doing a lot" has
made the voice worse in the name of improving it, and it would do so silently.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from controller.response_rewriter import _PHRASE_SWAP_PATTERNS, scrub_phrase_tics


@pytest.fixture(autouse=True)
def _quiet_detect_logs():
    """The DETECT patterns log at WARNING by design. Silence them so a real failure is readable."""
    logging.disable(logging.CRITICAL)
    yield
    logging.disable(logging.NOTSET)


# (input, expected) — the inputs are the transcript lines, near-verbatim.
_SCRUBBED = [
    # Photo 5's coaching, the line Marcus read out loud.
    ("That botanical print is carrying the whole thing.", "That botanical print is the best part of this."),
    # Number agreement: the verb is CAPTURED, so a plural subject stays plural.
    ("The socks are carrying the fit.", "The socks are the best part of this."),
    ("The proportions are doing a lot of work.", "The proportions are the strongest part."),
    ("The proportions are doing a lot.", "The proportions are the strongest part."),
    # The verb is kept here rather than replaced, so give/gives both stay agreeing.
    (
        "The heavier boot gives the dark base somewhere to land.",
        "The heavier boot gives the dark base balance.",
    ),
    ("They give the dark base somewhere to land.", "They give the dark base balance."),
    # Asked for by name in the prior session: "pulling it too formal" -> "making it too formal".
    ("That is pulling it too formal for the vibe.", "That is making it too formal for the vibe."),
    ("The jacket is pulling it loud.", "The jacket is making it loud."),
    # Bare "right" so it composes with whatever the sentence already says.
    (
        "Swap it for a tee and you're more in the pocket for today.",
        "Swap it for a tee and you're more right for today.",
    ),
    ("That is right in the pocket.", "That is right."),
]

# Ordinary English that shares surface vocabulary with the tics above.
_UNTOUCHED = [
    "She is carrying a tote bag.",
    "He is carrying the groceries.",
    # The discriminator: "doing a lot FOR something" is specific, "doing a lot." is the tic.
    "The tailoring is doing a lot for the shoulders.",
    "Giving it a minute to breathe.",
    "The boots land right where you want them.",
]


@pytest.mark.parametrize(("raw", "expected"), _SCRUBBED)
def test_critic_speak_is_swapped_for_something_a_person_would_say(raw, expected):
    assert scrub_phrase_tics(raw) == expected


@pytest.mark.parametrize("raw", _UNTOUCHED)
def test_ordinary_english_survives(raw):
    assert scrub_phrase_tics(raw) == raw


def test_swap_replacements_expand_backreferences():
    """THE MECHANISM, pinned separately from the patterns that depend on it.

    The applier splices spans by index rather than calling pat.sub(), because that is what lets
    overlapping CUT and SWAP candidates be de-duplicated against each other. The consequence is that
    a `\\1` in a replacement string is NOT expanded by the splice — it would be written into the
    response literally, and the user would be read the characters backslash-one out loud.

    Caught the first time a verb-preserving swap was written. Expansion now happens at match time.
    Anything that reintroduces raw-string splicing breaks every agreement-preserving pattern at once
    and this is the test that says so.
    """
    assert scrub_phrase_tics("The socks are carrying the fit.") == "The socks are the best part of this."
    assert "\\1" not in scrub_phrase_tics("That print is carrying the whole thing.")


def test_every_swap_pattern_with_a_backreference_has_a_group_to_expand():
    """A replacement referencing \\2 against a pattern with one group raises at match time. The
    applier swallows exceptions and returns the response unscrubbed, so this would fail SILENTLY —
    the scrub would simply stop working and nothing would say so."""
    for pat, repl in _PHRASE_SWAP_PATTERNS:
        for ref in {int(c) for i, c in enumerate(repl) if c.isdigit() and i and repl[i - 1] == "\\"}:
            assert ref <= pat.groups, f"{pat.pattern!r} has {pat.groups} groups but its replacement uses \\{ref}"
