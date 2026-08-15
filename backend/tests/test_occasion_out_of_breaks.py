"""Occasion double-count fix (board #467a).

Occasion/formality fit is graded ONLY by the situation layer (#435). B no longer emits
mechanic=='occasion' breaks, and even a STRAY one must never cap the disposition. Before this,
an occasion MAJOR break fed _max_break_severity and capped disposition at 'almost' regardless of
the situation read — green_linen (a beach-bar-appropriate look) was pinned to 'almost' for "a night
out" even when the situation layer would have said the setting was fine. Occasion was graded twice
and the harsh channel (breaks) won.
"""

from __future__ import annotations

from types import SimpleNamespace

from controller.handlers.rating_handlers import _build_fork_rating_user_msg
from services.reasoner.pipeline import _max_break_severity, derive_disposition_from_verdict


def _brk(mechanic, severity):
    return SimpleNamespace(mechanic=mechanic, severity=severity)


def _verdict(*breaks):
    return SimpleNamespace(breaks=list(breaks))


def _sit(occasion_fit, needs_clarification=False):
    """A SituationBlock stand-in.

    needs_clarification defaults False so every existing call site keeps meaning what it meant:
    these tests are about whether an OCCASION break can cap the disposition, and the clarification
    path (#467b) is a separate axis that must not quietly move any of these expectations. It is
    here because derive_disposition_from_verdict now reads it (pipeline.py), so a namespace without
    it raises AttributeError before the assertion under test is ever reached.
    """
    return SimpleNamespace(occasion_fit=occasion_fit, needs_clarification=needs_clarification)


# --- _max_break_severity excludes occasion -----------------------------------------------------
def test_max_break_severity_ignores_occasion_breaks():
    assert _max_break_severity([_brk("occasion", "major")]) is None  # occasion alone == no garment break
    assert _max_break_severity([_brk("occasion", "major"), _brk("fit", "minor")]) == "minor"
    assert _max_break_severity([_brk("proportion", "major")]) == "major"  # a real garment major still counts


# --- a stray occasion break can never cap the disposition; the situation layer drives it -------
def test_stray_occasion_break_does_not_cap_disposition():
    # occasion MAJOR + situation 'on' + no garment break -> YES. (Was 'almost' via the double-count.)
    assert derive_disposition_from_verdict(_verdict(_brk("occasion", "major")), _sit("on")) == "yes"


def test_occasion_disposition_comes_from_situation_not_breaks():
    v = _verdict(_brk("occasion", "major"))  # B no longer emits this; prove it is inert if one appears
    assert derive_disposition_from_verdict(v, _sit("off")) == "no"  # only the situation vetoes
    assert derive_disposition_from_verdict(v, _sit("borderline")) == "almost"
    assert derive_disposition_from_verdict(v, _sit("on")) == "yes"


def test_garment_major_still_caps_regardless_of_occasion():
    # a genuine garment major break still caps at 'almost' even when the occasion fits
    v = _verdict(_brk("proportion", "major"), _brk("occasion", "major"))
    assert derive_disposition_from_verdict(v, _sit("on")) == "almost"


# --- occasion COACHING must survive the removal of occasion breaks -----------------------------
# This is the load-bearing behavioral guarantee: with occasion no longer a garment break, an
# occasion-off outfit has NO break and (since C never sees the situation) NO C fix. The narrator
# must still ENGAGE via the situation BRIDGE, not fall back to prod.
def _occasion_verdict(disposition, occasion_fit, *, bridge):
    return {
        "derived": {"disposition": disposition},
        "subject": {"occasion": "a night out"},
        "situation_block": {"occasion_fit": occasion_fit, "bridge": bridge, "what_clashes": "reads too casual"},
        "verdict_block": {
            "verdict": {"judgment": "clean, well-made"},
            "whats_carrying_it": "the linen shirt",
            "breaks": [],  # NO garment break — occasion is no longer a break
        },
        "fit_block": {"fixes": []},  # C emits no fix when there are no garment breaks
    }


def test_occasion_almost_engages_via_bridge_not_prod_fallback():
    # green_linen post-fix: 'almost' from situation borderline, no break, no C fix -> voice the bridge.
    v = _occasion_verdict("almost", "borderline", bridge="swap the linen shorts for linen trousers")
    msg = _build_fork_rating_user_msg(v, "how's this look", "a night out", False, True)
    assert msg is not None  # ENGAGES via the bridge — not a prod fallback
    assert "swap the linen shorts for linen trousers" in msg  # the occasion fix is voiced


def test_occasion_no_engages_via_bridge():
    v = _occasion_verdict("no", "off", bridge="linen shorts won't clear an upscale room — swap to trousers")
    msg = _build_fork_rating_user_msg(v, "how's this", "a night out", False, True)
    assert msg is not None
    assert "swap to trousers" in msg
