"""C1 — the lead is computed, not instructed. Pure: no LLM, no DB.

THE EVIDENCE THAT SETTLED THE DESIGN, from the two cells the founders argued about.

  photo 8 H4  ROOM's only clash: "The casual shoes are not suitable for a business formal
              setting." Coaching led with the SHIRT and never mentioned shoes.
  photo 2 H1  ROOM's bridge: "Swap for blazer and dress shoes." Coaching said exactly that,
              VERBATIM, and discarded both personas' taste fixes.

Opposite selections. Same CHOOSE_RULE, same prompt, same model. That is a model choosing
arbitrarily between candidates handed to it as peers, and rewriting the rule would have been a
third attempt at instructing a coin flip. P1 established the general form this run: every
constraint written as prose failed on the fixture, every one moved into code held.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.reasoner_advisor import compute_lead


def _verdict(**k):
    return {
        "derived": {"disposition": k.get("disposition", "almost")},
        "situation_block": {
            "occasion_fit": k.get("occasion_fit", "on"),
            "what_clashes": k.get("clash", ""),
            "bridge": k.get("bridge", ""),
            "needs_clarification": k.get("asking", False),
            "hinges_on": k.get("hinges", ""),
            "thermal": k.get("thermal"),
            "precipitation": k.get("precip"),
        },
        "verdict_block": {
            "breaks": k.get("breaks", []),
            "whats_carrying_it": k.get("carrying", ""),
            "verdict": {"judgment": "j"},
        },
        "fit_block": {"fixes": k.get("fixes", []), "recognition": k.get("recognition", "")},
    }


def test_the_rooms_clash_outranks_a_garment_break():
    """PHOTO 8 H4, the cell this item exists for. A garment fix cannot outrank the reason the
    outfit is wrong for the room he is walking into."""
    lead = compute_lead(
        _verdict(
            occasion_fit="borderline",
            clash="The casual shoes are not suitable for a business formal setting.",
            breaks=[{"what": "too much fabric through the torso", "severity": "major"}],
        )
    )
    assert lead.startswith("the occasion")
    assert "casual shoes" in lead


def test_an_unresolved_room_outranks_everything():
    """There is no verdict to lead with. V2 already suppressed it; the lead must agree."""
    lead = compute_lead(
        _verdict(disposition="probe", hinges="venue formality", breaks=[{"what": "x", "severity": "major"}])
    )
    assert lead.startswith("the question")
    assert "venue formality" in lead


def test_weather_outranks_the_room_when_it_exists():
    """Marcus: "weather first, occasion second, then the actual detailed outfit." The fields arrive
    with V6; the slot is wired now so V6 is a data change rather than a re-ranking."""
    lead = compute_lead(_verdict(thermal="underdressed", occasion_fit="borderline", clash="too casual"))
    assert lead.startswith("the weather")


def test_the_worst_break_leads_when_the_room_is_fine():
    lead = compute_lead(
        _verdict(
            breaks=[
                {"what": "sleeves run long", "severity": "minor"},
                {"what": "the shirt is billowing at the waist", "severity": "major"},
            ]
        )
    )
    assert lead.startswith("the garment")
    assert "billowing" in lead, "severity ordering lost — a minor break led over a major one"


def test_a_clean_outfit_leads_with_what_is_working():
    """D7: a `yes` owes him something. Leading with nothing is how a yes becomes a shrug."""
    lead = compute_lead(_verdict(disposition="yes", carrying="the sport coat and the brown palette"))
    assert lead.startswith("what is working")


def test_it_falls_back_to_recognition_before_giving_up():
    lead = compute_lead(_verdict(disposition="yes", recognition="the earth tones are exactly his lane"))
    assert lead.startswith("what makes it his")


def test_nothing_to_lead_on_returns_empty_rather_than_inventing():
    """An empty lead means the prompt gets no LEAD block at all. Fabricating one would put a
    sentence in her mouth that no stage produced."""
    assert compute_lead(_verdict(disposition="yes")) == ""
    assert compute_lead(None) == ""


def test_the_narrator_carries_the_lead_and_keeps_choose_rule():
    """CHOOSE_RULE still governs the words, the omissions and whether a question fits. What it no
    longer governs is WHICH thing leads."""
    from controller.handlers.rating_handlers import _build_fork_rating_user_msg

    v = _verdict(
        occasion_fit="borderline",
        clash="The casual shoes are not suitable for a business formal setting.",
        breaks=[{"id": "b1", "what": "too much fabric", "severity": "major", "mechanic": "fit"}],
        fixes=[{"rank": 1, "fix": "Swap to a trimmer shirt", "addresses_break_id": "b1"}],
    )
    v["subject"] = {"occasion": "presenting to the leadership team"}
    v["fit_block"]["register"] = "steer"
    msg = _build_fork_rating_user_msg(v, "how does this look", "presenting to the leadership team", False, True)
    assert "WHAT THIS TURN IS ABOUT" in msg
    assert "casual shoes" in msg
    assert "this part is YOURS" in msg


def test_no_stock_closer_examples_survive_anywhere_in_the_narrator():
    """C6 had TWO sites and the second read as a clarifying aside rather than an instruction —
    "the reaction question should be about the OUTFIT (how's that sit, does that feel right)".
    Grepping the built prompt is the only way to be sure a phrase ban actually landed."""
    import re

    from controller.handlers.rating_handlers import _build_fork_rating_user_msg

    v = _verdict(disposition="yes", carrying="the jacket")
    v["subject"] = {"occasion": "a night out"}
    v["fit_block"]["register"] = "agree"
    msg = _build_fork_rating_user_msg(v, "x", "a night out", False, True)
    offered = re.findall(r"\(how'?s [^)]*\)", msg)
    assert not offered, f"the prompt is still handing her closers: {offered}"


# --------------------------------------------------------------------------- #
# V6 — weather as a named field, which is what makes C1's first slot live       #
# --------------------------------------------------------------------------- #


def test_v6_thermal_and_precipitation_are_named_fields():
    """Before this the only weather signal in the artifact was cap_weather_veto silently moving
    occasion_fit from "off" to "borderline" — and its own docstring says "nothing in the artifact
    says 'this off is about temperature'". So nothing downstream could rank it, and precipitation
    reached the spoken line in 0 of 40 audit cells, including a 41F funeral in the rain."""
    from services.reasoner.pipeline import _map_situation_block

    block = _map_situation_block(
        {
            "occasion_fit": "on",
            "what_clashes": "",
            "bridge": "",
            "thermal": "underdressed",
            "precipitation": "needs_cover",
        }
    )
    assert block.thermal == "underdressed"
    assert block.precipitation == "needs_cover"


def test_v6_defaults_so_an_older_artifact_does_not_read_as_a_weather_problem():
    """A pre-V6 room block must read as "no weather problem", not as a missing key — otherwise
    every historical artifact starts failing for a reason unrelated to the weather."""
    from services.reasoner.pipeline import _map_situation_block

    block = _map_situation_block({"occasion_fit": "on", "what_clashes": "", "bridge": ""})
    assert (block.thermal, block.precipitation) == ("adequate", "none")


def test_the_weather_line_survives_an_unstated_occasion():
    """He can be cold on a turn where nobody said where he is going. The old situation block could
    only talk about the weather inside `if subject_occasion:`, and a line that only exists when an
    occasion does cannot be the thing that goes first."""
    from prompts.reasoner_advisor import render_advisor_block

    v = _verdict(thermal="underdressed")
    v["subject"] = {"occasion": None}
    assert "HE WILL BE COLD" in render_advisor_block(v)


def test_precipitation_reaches_the_block():
    from prompts.reasoner_advisor import render_advisor_block

    v = _verdict(precip="needs_cover")
    v["subject"] = {"occasion": "a funeral service"}
    assert "IT IS COMING DOWN" in render_advisor_block(v)


def test_the_closer_hands_her_no_phrase_to_copy():
    """C6 REVERTED, PINNED AS THE RESULT. Three attempts, all measured at n=3 over 120 draws:

      1. "END WITHOUT A QUESTION" broke board #438's ruling that the fork coaches like PROD.
      2. "name something specific — a garment in front of you" took visible_question_violations
         from 1.33 to 7.33, instructing the exact defect C4 forbids.
      3. "something you CANNOT already see", with three examples in quotes: 1.33 -> 9.33 and
         repeated_closer_max 4.33 -> 5.67. Its own example, "what shoes are you in?", came back
         VERBATIM 17 times.

    The mechanism is the one this file already documented on the `almost` line: a short stock phrase
    in the instruction is the easiest thing in the block to copy. It applies to a CONSTRAINT with
    examples exactly as it did to an instruction with examples. So the closer instruction now hands
    her NO example — and the two parentheticals that closed 16 of 120 draws are gone with it."""
    from controller.handlers.rating_handlers import _build_fork_rating_user_msg

    v = _verdict(disposition="yes", carrying="the jacket")
    v["subject"] = {"occasion": "a night out"}
    v["fit_block"]["register"] = "agree"
    msg = _build_fork_rating_user_msg(v, "x", "a night out", False, True)

    # the reaction question stays — board #438, and in a voice product it is the turn-handoff cue
    assert "reaction question" in msg.lower()
    # but no phrase she can lift verbatim
    for copied in (
        "how's that feel",
        "does that sit right",
        "what shoes are you in",
        "what are you reaching for",
        "how's it feeling",
    ):
        assert copied not in msg.lower(), copied
