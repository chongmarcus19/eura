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
def test_free_text_read_becomes_per_garment_items():
    # Phase 2: prod emits a PER-GARMENT list, not one blob. A comma-separated free-text read
    # comma-splits into individual garments (heuristic bridge), converging on prod's shape.
    cv = cv_context_from_read("navy blazer, white tee, dark jeans")
    assert cv == {
        "items": ["navy blazer", "white tee", "dark jeans"],
        "closet_matches": [],
        "cold_identified": False,
    }


def test_free_text_single_garment_stays_one_item():
    # No comma -> one garment -> one item (not an empty list, not a re-split).
    cv = cv_context_from_read("olive overshirt over an ecru tee")
    assert cv["items"] == ["olive overshirt over an ecru tee"]


# --- Phase 3: closet_matches / cold_identified from name-overlap against the owned closet ---
def test_owned_garment_populates_closet_matches_and_new_garment_is_cold():
    cv = cv_context_from_read("navy blazer, white tee", owned=["navy blazer"])
    assert cv["closet_matches"] == ["navy blazer"]  # owned -> nameable
    assert cv["cold_identified"] is True  # white tee is new


def test_all_owned_is_not_cold():
    cv = cv_context_from_read("navy blazer, white tee", owned=["navy blazer", "white tee"])
    assert set(cv["closet_matches"]) == {"navy blazer", "white tee"}
    assert cv["cold_identified"] is False


def test_match_is_article_and_plural_tolerant_and_returns_owned_name():
    # owned "a pair of loafers" -> normalizes to "loafers"; shown "brown loafers" contains it.
    cv = cv_context_from_read("brown loafers", owned=["a pair of loafers"])
    assert cv["closet_matches"] == ["a pair of loafers"]  # prod appends the OWNED item's name
    assert cv["cold_identified"] is False


def test_no_closet_wired_preserves_old_defaults():
    cv = cv_context_from_read("navy blazer")  # owned=None
    assert cv["closet_matches"] == [] and cv["cold_identified"] is False


def test_empty_closet_makes_everything_cold():
    cv = cv_context_from_read("navy blazer", owned=[])
    assert cv["closet_matches"] == [] and cv["cold_identified"] is True


def test_dict_explicit_matches_override_owned_computation():
    cv = cv_context_from_read(
        {"items": ["navy blazer"], "closet_matches": ["scripted match"], "cold_identified": False},
        owned=[],  # would otherwise force cold_identified True
    )
    assert cv["closet_matches"] == ["scripted match"]
    assert cv["cold_identified"] is False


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


# --- board #23: the CV read's ownership signal (closet_matched / cold_identified) reaches coaching ---
def test_owned_and_new_from_cv_read_render_in_the_prompt():
    from prompts.eura_coaching_system import build_coaching_prompt

    cv = cv_context_from_read("navy blazer, white tee", owned=["navy blazer"])
    prompt = build_coaching_prompt(
        {"cv_output": cv["items"], "closet_matched": cv["closet_matches"], "cold_identified": cv["cold_identified"]}
    )
    # The owned piece is offered as nameable, and the new piece is flagged as new — the data the
    # confidence-tier phrasing needs to say "that navy blazer you showed me" vs. treat the tee as new.
    assert "navy blazer" in prompt
    assert "already his" in prompt.lower()
    assert "Something new in frame (not previously seen/owned): yes" in prompt


def test_ownership_annotation_absent_off_camera():
    from prompts.eura_coaching_system import build_coaching_prompt

    # Voice-Mode turn (no CV output) must not render the ownership lines at all — zero noise off-camera.
    prompt = build_coaching_prompt({})
    assert "already his" not in prompt.lower()
    assert "Something new in frame" not in prompt


def test_seen_but_unowned_reads_as_none_matched_not_cold_false():
    from prompts.eura_coaching_system import build_coaching_prompt

    # Camera saw garments, none owned -> "none match his wardrobe" + something new = yes.
    cv = cv_context_from_read("charcoal topcoat", owned=[])
    prompt = build_coaching_prompt(
        {"cv_output": cv["items"], "closet_matched": cv["closet_matches"], "cold_identified": cv["cold_identified"]}
    )
    assert "none match his wardrobe" in prompt
    assert "Something new in frame (not previously seen/owned): yes" in prompt


def test_all_owned_renders_matched_and_nothing_new():
    from prompts.eura_coaching_system import build_coaching_prompt

    # Every seen garment is owned -> matched names render AND the ternary's FALSE arm fires ("no").
    cv = cv_context_from_read("navy blazer, brown loafers", owned=["navy blazer", "brown loafers"])
    prompt = build_coaching_prompt(
        {"cv_output": cv["items"], "closet_matched": cv["closet_matches"], "cold_identified": cv["cold_identified"]}
    )
    assert "navy blazer" in prompt and "brown loafers" in prompt
    assert "Something new in frame (not previously seen/owned): no" in prompt
