"""K11 — both error directions on the critic-speak scorer, and the three sites that fed it.

THE SCORER IS THE RISK HERE, not the fix. A bare /carry/ matches "You carrying a bag tonight?",
"something you can carry rather than strap" and "you'll carry the room in it" -- three ordinary,
wanted sentences from the real Aug-14 audit output. Counting those inflates the defect by about a
third, in the direction that would justify the wholesale register rewrite this round refuses. So
the exemptions are pinned as hard as the hits.

THE THREE SITES. The ban shipped 2026-08-13 and did not bind, because two other places handed the
coaching model the very words it forbids on the same turn: the advisor block's label and
CHOOSE_RULE. Measured paired at n=10, before 8/10 and after 1/10.
"""

from __future__ import annotations

import re

import pytest

from harness.taste_labels.critic_speak import FAMILIES, is_exempt, report, score_turn

# --------------------------------------------------------------- true positives
# Every one is a real line from the 2026-08-14 audit runs.
HITS = [
    "That sport coat is doing a lot for you — the whole warm palette hangs off it.",
    "The jacket is doing a lot of the heavy lifting here.",
    "Sport coat's carrying this — really nice.",
    "It's carrying this whole look.",
    "The jacket's doing a lot — that grid has real authority for a leadership room.",
    "the brown check gives the whole tonal palette somewhere to anchor.",
    "they give the dark base somewhere to land.",
]

# --------------------------------------------------------------- true negatives
# Ordinary speech a bare regex over-counts, plus the register the founders asked FOR.
MISSES = [
    "You carrying a bag tonight?",
    "If you've got a top-handle bag or something you can carry rather than strap, that cleans it right up.",
    "Jacket's strong — you'll carry the room in it.",
    "I like the way the sports coat looks on you.",
    "The boots are the right weight for the rest of it.",
    "That flower print looks really good on you.",
    "That sport coat is a strong pick for an outdoor wedding.",
    "The check and the tie share the same warmth, so it holds together.",
]


@pytest.mark.parametrize("line", HITS)
def test_the_named_families_are_caught(line):
    assert score_turn(line), line


@pytest.mark.parametrize("line", MISSES)
def test_ordinary_speech_is_not_critic_speak(line):
    """The false-positive direction. Over-counting here is the flattering error."""
    assert not score_turn(line), line


def test_the_carry_exemptions_fire_before_the_families():
    assert is_exempt("You carrying a bag tonight?")
    assert is_exempt("Jacket's strong — you'll carry the room in it.")
    assert not is_exempt("Sport coat's carrying this — really nice.")


def test_report_publishes_n_and_refuses_to_be_quoted_bare():
    r = report(HITS + MISSES)
    assert r["n_turns"] == len(HITS) + len(MISSES)
    assert r["turns_with_any_hit"] == len(HITS)
    assert "read_this_before_quoting_a_number" in r


def test_every_family_the_founders_named_is_covered():
    assert set(FAMILIES) == {
        "garment_is_doing_the_work",
        "somewhere_to_land",
        "across_the_room_presence",
        "in_the_pocket",
        "mechanics_interrogation",
    }


# --------------------------------------------------------------- the three sites


def _persona_source() -> str:
    from pathlib import Path

    return (
        Path(__file__).resolve().parents[2]
        / "backend"
        / "controller"
        / "eura_persona.py"
    ).read_text()


def _advisor_source() -> str:
    from pathlib import Path

    return (
        Path(__file__).resolve().parents[2]
        / "backend"
        / "prompts"
        / "reasoner_advisor.py"
    ).read_text()


def test_site_1_the_ban_names_the_construction_not_a_list_of_literals():
    """It enumerated three literals and the model varied the surface: 'doing a lot FOR YOU',
    'doing a lot OF THE HEAVY LIFTING', 'somewhere to ANCHOR'."""
    src = _persona_source()
    assert "NEVER MAKE A GARMENT THE AGENT THAT RESCUES THE OUTFIT" in src
    for variant in (
        "doing a lot for you",
        "heavy lifting",
        "doing everything",
        "hanging off it",
    ):
        assert variant in src, variant


def test_site_2_the_advisor_label_does_not_speak_the_banned_words():
    """render_advisor_block handed the model 'what is carrying it:' on the same turn the system
    prompt banned exactly that."""
    src = _advisor_source()
    assert 'mechanical.append(f"  - what is working: {carrying}")' in src
    assert 'f"  - what is carrying it: {carrying}"' not in src


def test_site_3_choose_rule_does_not_speak_the_banned_words():
    src = _advisor_source()
    assert "lead where the read leads: what is working when nothing is broken" in src
    assert "what is carrying it when nothing is broken" not in src


def test_the_field_itself_is_not_renamed():
    """Only the words handed to the model change. Renaming the schema field would invalidate every
    persisted artifact and is not what the defect asked for."""
    src = _advisor_source()
    assert 'verdict_block.get("whats_carrying_it")' in src


def test_compute_lead_was_already_right_and_is_untouched():
    """The codebase already said 'what is working' in one of the two renderers. This is the two
    agreeing, not a new framing."""
    src = _advisor_source()
    assert re.search(r'return f"what is working — \{carrying\}"', src)
