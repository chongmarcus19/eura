"""K4 — the weather-first ordering, pinned at the seam that was actually broken.

THE ROUND EXPECTED TO BUILD THIS AND IT WAS ALREADY BUILT. compute_lead has ranked WEATHER first
for some time, and _situation_lines hoists it independently. What was missing was not the ranking
but its INPUT: `thermal` and `precipitation` are absent from every ROOM block in the 2026-08-14
audit population, 0 of 40 in all twelve arms, and those two fields are exactly what the rank-1 arm
reads. The V6 emit contract that supplies them shipped after that audit.

SO THE FOUNDERS' COMPLAINT WAS REAL, REPRODUCED, AND IS NOW CLOSED. Measured: across the twelve
Aug-14 arms, 98 of 130 sub-50F cells name outerwear at all; the earliest arm is 4 of 12 and carries
Marcus's example verbatim -- first_day_of_business_52 at L4, 31F and windy, coached as "Belt's the
one thing -- swap the black for a medium-brown leather". Re-run live today, the same photo and
scenario emit thermal=underdressed, what_clashes="lack of outerwear for cold weather", and
compute_lead returns the weather.

These tests exist so it cannot silently reopen. A regression here looks exactly like the Aug-14
state: the ranking still present, still correct, and never armed.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from prompts.reasoner_advisor import compute_lead, render_advisor_block  # noqa: E402


def _verdict(thermal: str = "underdressed", precipitation: str = "none") -> dict:
    """A cold cell with a competing garment fix -- the exact shape of the founders' example."""
    return {
        "perception": {
            "framing": {"occluded": [], "full_body_visible": True},
            "garments": [
                {"role": "top", "description": "blue striped button-down"},
                {"role": "bottom", "description": "khaki chinos"},
            ],
        },
        "verdict_block": {
            "verdict": {"judgment": "A business-casual base."},
            "whats_carrying_it": "the button-down",
            "mechanics": {"fit": {"status": "minor", "assessment": "volume at the waistband"}},
            "breaks": [
                {
                    "id": "shirt-volume",
                    "mechanic": "fit",
                    "severity": "minor",
                    "what": "the shirt gathers at the waistband",
                }
            ],
        },
        "situation_block": {
            "for_occasion": "walking the dog and picking up groceries",
            "occasion_fit": "borderline",
            "what_clashes": "lack of outerwear for cold weather",
            "bridge": "add a warm jacket or coat",
            "thermal": thermal,
            "precipitation": precipitation,
        },
        "fit_block": {
            "fixes": [{"rank": 1, "addresses_break_id": "shirt-volume", "fix": "Re-tuck the shirt.", "source": "gap"}]
        },
        "derived": {"disposition": "almost"},
    }


def test_weather_outranks_a_garment_fix_when_he_will_be_cold():
    """Marcus's ordering, stated in session and agreed by Wahab: weather, then occasion, then
    outfit details. This is the assertion the round would have built a flag for."""
    lead = compute_lead(_verdict())
    assert lead.startswith("the weather"), lead
    assert "shirt" not in lead.lower()


def test_precipitation_alone_also_leads():
    lead = compute_lead(_verdict(thermal="adequate", precipitation="needs_cover"))
    assert lead.startswith("the weather"), lead


def test_overdressed_leads_too_it_is_not_a_cold_only_rule():
    lead = compute_lead(_verdict(thermal="overdressed"))
    assert lead.startswith("the weather"), lead


def test_without_thermal_the_weather_demotes_to_an_occasion_item():
    """THE AUG-14 STATE, AND THE REGRESSION TO WATCH FOR. With thermal unset the ranking is intact
    and inert: the cold survives only inside what_clashes, ranked as an occasion item rather than
    ahead of everything. That is what 0-of-40 looked like from the outside."""
    lead = compute_lead(_verdict(thermal="adequate"))
    # NOT a bare "weather" substring check: what_clashes itself reads "lack of outerwear for cold
    # weather", so the word survives inside an occasion-ranked lead and the naive assertion passes
    # for the wrong reason. What distinguishes the two is the RANK the lead was chosen at.
    assert lead.startswith("the occasion"), lead
    assert not lead.startswith("the weather"), lead


def test_the_advisor_block_says_the_cold_outranks_the_list():
    block = render_advisor_block(_verdict())
    assert "HE WILL BE COLD" in block
    assert "outranks everything else" in block


def test_an_adequate_thermal_does_not_manufacture_a_weather_lead():
    """The other error direction. A mild day must not produce a weather beat."""
    v = _verdict(thermal="adequate")
    v["situation_block"]["what_clashes"] = "a notch casual for the room"
    v["situation_block"].pop("bridge", None)
    block = render_advisor_block(v)
    assert "HE WILL BE COLD" not in block
    assert "IT IS COMING DOWN" not in block
