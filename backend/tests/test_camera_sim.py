"""Camera-sim Phase 1: a scripted on-body read feeds coaching's cv_context.

The build-loop's `send_message(camera_result=...)` already monkeypatches the rate-me scorer.
Phase 1 makes the SAME read ALSO fill `cv_context`, so a coaching turn is aware of what's on
the body (the sim mirror of prod reusing one vision read for both the verdict and cv_context).

These stay offline/hermetic — they exercise the derivation + the prompt render seam directly,
no controller / DB / vision.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from eura_mcp.camera_sim import cv_context_from_read


# --- derivation: one scripted read -> the {items, closet_matches, cold_identified} shape ---
def test_free_text_read_becomes_the_worn_items():
    cv = cv_context_from_read("navy blazer, white tee, dark jeans")
    assert cv == {"items": ["navy blazer, white tee, dark jeans"], "closet_matches": [], "cold_identified": False}


def test_dict_read_honors_explicit_items_and_matches():
    cv = cv_context_from_read(
        {"items": ["navy blazer", "white tee"], "closet_matches": ["that navy blazer"], "cold_identified": True}
    )
    assert cv["items"] == ["navy blazer", "white tee"]
    assert cv["closet_matches"] == ["that navy blazer"]
    assert cv["cold_identified"] is True


def test_dict_rating_read_falls_back_to_reasoning():
    # A scripted VERDICT dict (score/reasoning) still yields a usable on-body description.
    cv = cv_context_from_read({"score": 7, "reasoning": "olive overshirt over an ecru tee"})
    assert cv["items"] == ["olive overshirt over an ecru tee"]


def test_empty_read_is_none_so_coaching_stays_unaware():
    assert cv_context_from_read("") is None
    assert cv_context_from_read(None) is None


# --- render seam: the derived items reach the coaching prompt's "What you see" line ---
def test_scripted_read_renders_as_cv_output_in_the_prompt():
    from prompts.eura_coaching_system import build_coaching_prompt

    cv = cv_context_from_read("olive overshirt over an ecru tee")
    seen = build_coaching_prompt({"cv_output": cv["items"]})
    assert "olive overshirt over an ecru tee" in seen, "coaching must see the scripted on-body read"
    assert "nothing — Voice Mode" not in seen

    # No read -> the existing default is untouched (byte-identical to today).
    unseen = build_coaching_prompt({})
    assert "nothing — Voice Mode" in unseen
