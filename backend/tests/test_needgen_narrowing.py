"""Unit tests for L1/L2 need-gen narrowing + color routing (board #224, CD #223/#225).

The #2 taste-alignment metric showed the feed loses the style lane by wk4 (lane collapses,
away leaks back). The fix: once the user has SHAPED a direction (>=2 style-resolving signals),
the generator DEEPENS that lane + HOLDS the away each cycle instead of re-rolling a diverse set;
and COLOR signals ('earth tones') route to the color channel, not the style-preference bucket.

Fully offline + deterministic. No LLM, no SerpAPI, no DB.
Run:  cd backend && pytest tests/test_needgen_narrowing.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.color_vocab import is_color_term
from services.mart.harness.mart import Mart
from services.mart.harness.need_generator import build_generation_prompt

_BASE = {"gender": "men", "taste_identity": "rugged", "preferences": [], "rejections": [], "owns": ["denim jacket"]}


def _sig(toward=None, away=None, drop=None):
    return {"toward": toward or [], "away": away or [], "drop": drop or []}


# --- is_color_term: the orthogonal color/tone axis (#173) ---


def test_is_color_term_concrete_colors_and_tone_phrases():
    for c in ("navy", "olive", "camel", "burgundy", "earth tones", "muted neutrals", "pastels"):
        assert is_color_term(c), c
    for not_c in ("old-money", "streetwear", "minimalist", "Nike", "Aime Leon Dore", ""):
        assert not is_color_term(not_c), not_c


# --- L2 activation gate: BYTE-IDENTICAL until >=2 style signals ---


def test_no_mart_signals_is_exploratory_and_unchanged():
    p = build_generation_prompt(dict(_BASE))
    assert "and you MUST include a MIX, not only gaps:" in p  # the original exploratory line
    assert "FEED FOCUS" not in p


def test_one_style_signal_is_byte_identical_to_none():
    none = build_generation_prompt(dict(_BASE))
    one = build_generation_prompt({**_BASE, "mart_signals": _sig(toward=["old-money"])})
    assert one == none  # <2 -> exploratory, byte-identical (frozen baseline untouched)


def test_color_term_does_not_advance_the_threshold():
    # old-money (style) + earth tones (color) = ONE style signal -> still exploratory (CD #223).
    p = build_generation_prompt({**_BASE, "mart_signals": _sig(toward=["old-money", "earth tones"])})
    assert "FEED FOCUS" not in p


# --- L1 narrowing: deepen the lane + hold the away ---


def test_two_style_signals_activate_narrowing():
    # toward old-money + away streetwear = 2 style signals -> narrow.
    p = build_generation_prompt({**_BASE, "mart_signals": _sig(toward=["old-money"], away=["streetwear"])})
    assert "FEED FOCUS" in p
    # R4 Pass C (C2): the lane is named by the RESOLVED TAGS, not the user's raw words, so
    # "old-money" renders as its tag set. The narrowing behaviour this test exists for is unchanged.
    assert "DEEPEN" in p and "classic" in p and "prep" in p  # deepen the lane
    assert "KEEP DIALING DOWN" in p and "streetwear" in p  # hold the away (re-stated)
    assert "and you MUST include a MIX, not only gaps:" not in p  # exploratory line replaced
    assert "noticeably" in p.lower()  # 2 signals -> not yet full intensity


def test_narrowing_on_away_only_uses_fallback_lane():
    # two AWAY style directions, no toward -> narrowing still fires; the lane phrase falls back
    # (no positive lane to deepen) but the away is held.
    p = build_generation_prompt({**_BASE, "mart_signals": _sig(away=["streetwear", "minimalist"])})
    assert "FEED FOCUS" in p
    assert "his established direction" in p  # fallback lane (no toward terms)
    assert "KEEP DIALING DOWN" in p and "streetwear" in p and "minimalist" in p


def test_three_style_signals_are_full_intensity():
    p = build_generation_prompt(
        {**_BASE, "mart_signals": _sig(toward=["old-money", "minimalist"], away=["streetwear"])}
    )
    assert "FEED FOCUS" in p and "tightly" in p.lower()  # >=3 -> full narrowing


def test_narrowing_prompt_is_pure():
    sig = {**_BASE, "mart_signals": _sig(toward=["old-money"], away=["streetwear"])}
    assert build_generation_prompt(sig) == build_generation_prompt(sig)  # deterministic / cache-key safe


# --- Part C: color routing in the Mart projection ---


def test_effective_profile_routes_color_out_of_style_preferences():
    m = Mart({"gender": "men", "taste_identity": "old-money", "preferences": [], "rejections": [], "owns": []})
    m.toward["old-money"] = 1  # style
    m.toward["earth tones"] = 1  # color
    m.away["streetwear"] = 1
    ep = m.effective_profile()
    assert "earth tones" not in ep["preferences"]  # color out of the style bucket
    # In-mart liked colors are a PREFERENCE signal -> the distinct preferred_colors axis, NEVER the
    # analysis palette (color_palette.best_colors = what flatters). eura-board #42->#43.
    assert "earth tones" in ep.get("preferred_colors", [])  # into the PREFERENCE color channel
    assert "earth tones" not in (ep.get("color_palette") or {}).get("best_colors", [])  # NOT analysis
    assert "old-money" in ep["preferences"]  # style stays the lane
    assert "earth tones" in ep["mart_signals"]["toward"]  # but still a search-side signal


def test_effective_profile_no_color_leaves_palette_and_preferred_untouched():
    m = Mart({"gender": "men", "taste_identity": "x", "preferences": [], "rejections": [], "owns": []})
    m.toward["old-money"] = 1
    ep = m.effective_profile()
    assert "color_palette" not in ep or not (ep.get("color_palette") or {}).get("best_colors")
    assert not ep.get("preferred_colors")  # no liked color -> preference axis stays empty


def test_verbose_color_phrase_routes_to_color_not_style():
    # Regression for the #232 leak (#233 item 2a): a VERBOSE descriptive color phrase — color
    # words embedded mid-sentence, not a short tone-family token — must route to the color axis,
    # not dilute the style bucket. Exercises is_color_term's re.findall token-scan branch (now in
    # color_vocab) end-to-end through the Mart routing; existing tests only cover single words +
    # short tone phrases, so this specific path was unpinned.
    phrase = "muted neutrals: oatmeal, cream, stone, with a navy anchor"
    assert is_color_term(phrase)  # the classifier, from its new home
    m = Mart({"gender": "men", "taste_identity": "old-money", "preferences": [], "rejections": [], "owns": []})
    m.toward["old-money"] = 1  # style stays the lane
    m.toward[phrase] = 1  # the verbose color phrase
    ep = m.effective_profile()
    assert phrase not in ep["preferences"]  # did NOT leak into the style bucket
    assert phrase in ep.get("preferred_colors", [])  # routed to the PREFERENCE color axis
    assert "old-money" in ep["preferences"]  # style lane intact


def test_liked_color_renders_on_gravitates_line_not_analysis():
    # End-to-end: a color the user liked in-mart, when it diverges from the analysis palette, must
    # render on the PREFERENCE line ("gravitates toward"), never be laundered as an analysed best
    # color. eura-board #42->#43.
    from services.mart.harness.need_generator import build_generation_prompt

    m = Mart(
        {
            "gender": "men",
            "taste_identity": "old-money",
            "preferences": [],
            "rejections": [],
            "owns": [],
            "color_palette": {"undertone": "cool", "best_colors": ["navy", "charcoal"]},
        }
    )
    m.toward["rust"] = 1  # a WARM color he likes, divergent from the cool analysis
    prompt = build_generation_prompt(m.effective_profile(), n=7)
    assert "colors he gravitates toward are rust" in prompt  # PREFERENCE line
    assert "his analyzed best colors are navy, charcoal" in prompt  # ANALYSIS line intact
    assert "analyzed best colors are navy, charcoal, rust" not in prompt  # not laundered into analysis
