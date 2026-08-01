"""The P9 variance probe's statistics (board #6 Problem 9).

These functions produce the numbers `docs/plans/EURA_MART_R3_VALIDATION_PROTOCOL.md` gates on —
the minimum detectable effect and the required run count. Every downstream pass (Problems 3, 4,
5, 15) inherits an acceptance criterion computed here, and a wrong MDE mis-gates all of them
SILENTLY: the run completes, prints a confident number, and the criterion is simply wrong.

Offline + pure. No SerpAPI, no LLM, no disk.

Run:  cd backend && pytest tests/test_mart_variance_probe.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from scripts.mart_variance_probe import INLINE_PROFILES, WK4_FEEDBACK, mde_multiplier, required_n

# --------------------------------------------------------------------------- #
# minimum detectable effect
# --------------------------------------------------------------------------- #


def test_mde_multiplier_at_n5_is_about_two_pooled_sds():
    # The headline number in the protocol: at 5 runs per arm the design can only see an effect
    # roughly TWICE the run-to-run noise. Stated so a null reads as "underpowered", not "no
    # effect". (t.975,8 + t.80,8) * sqrt(2/5) = (2.306 + 0.889) * 0.6325.
    assert round(mde_multiplier(5), 4) == 2.0207


def test_mde_falls_as_n_rises():
    # Monotonic — more runs, smaller detectable effect. A regression that inverted this would
    # make every criterion LOOSER at higher N, which is the dangerous direction.
    assert mde_multiplier(5) > mde_multiplier(13) > mde_multiplier(32)


# --------------------------------------------------------------------------- #
# required N
# --------------------------------------------------------------------------- #


def test_required_n_recovers_the_protocols_published_figures():
    # The two numbers the corrected comparator produced and the protocol cites as the basis for
    # the "escalate to 13" tier: graph_brand_share ~15/arm, feed_coherence ~13/arm.
    assert required_n(-0.0572, 0.0554) == 15
    assert required_n(-0.0831, 0.0745) == 13


def test_a_larger_effect_needs_fewer_runs():
    assert required_n(0.30, 0.05) < required_n(0.03, 0.05)


def test_a_zero_effect_has_no_finite_required_n():
    # No sample size detects an effect of exactly zero. Returning a number here would invite a
    # downstream pass to "just run N more" against something unmeasurable.
    assert required_n(0.0, 0.05) is None
    assert required_n(0.05, 0.0) is None  # and no spread means no usable d either


def test_required_n_is_never_below_two():
    # A huge observed effect over a tiny SD can compute n < 2, where SD is undefined. The floor
    # keeps the protocol from ever recommending a single-run "average".
    assert required_n(10.0, 0.001) == 2


# --------------------------------------------------------------------------- #
# arm inputs — the fault that invalidated the first comparator run
# --------------------------------------------------------------------------- #


def test_the_comparator_string_is_devs_verbatim_wk4_not_the_default_script():
    # The struck run applied DEFAULT_SCRIPT[0] ("less streetwear, more old-money") and called it
    # Dev's wk4 feedback. On a streetwear persona that is a CONTRADICTING pivot — the Marcus
    # pattern, which failed — where Dev wk4 REINFORCED his lane, which is the whole reason it was
    # the known-good comparator. Pinning the string so the substitution cannot recur silently.
    from services.mart.harness.mart_sim import DEFAULT_SCRIPT

    struck = DEFAULT_SCRIPT[0][0]["feedback"]
    assert WK4_FEEDBACK == "more Japanese streetwear influence, less athletic brands"
    assert struck != WK4_FEEDBACK


def test_richards_inline_profile_is_present_and_shaped_like_a_profile():
    # Richard is NOT a roster persona, so his run left no sim log and his reports are
    # indistinguishable among the inline files — the P9 baseline had to be recovered from
    # evals/shopify_sweep/sweep_10persona.py. Keeping the recovered copy pinned here.
    r = INLINE_PROFILES["richard"]
    assert r["gender"] == "men"
    assert "quality-first" in r["taste_identity"]
    assert "fast fashion" in r["rejections"]
    assert r["owns"], "an empty owns list would silently change what the need generator produces"
