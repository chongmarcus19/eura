"""(d) REASONER-AS-ADVISOR — the advisor block rendered for the coaching call (board #476/#477/#478).

Pure, no LLM/DB. These tests prove the BLOCK: what reaches coaching, what is curated out, and that a
malformed artifact degrades to silence rather than to leaked structure. Whether the SPOKEN LINE is
register-clean and answers what he asked is LLM behaviour, graded live per evals/reasoner/
ADVISOR_PREDICTION.md — not assertable here.
"""

from __future__ import annotations

from prompts.reasoner_advisor import CHOOSE_RULE, render_advisor_block


def _verdict(**over):
    v = {
        "derived": {"disposition": "almost"},
        "subject": {"occasion": "date night"},
        "verdict_block": {
            "verdict": {"judgment": "a clean casual fit let down at the waist"},
            "whats_carrying_it": "the olive overshirt",
            "occasion_read": "weekend errands, not an evening out",
            "mechanics": {
                "proportion": {"assessment": "the hem sits below the hip and shortens the leg", "status": "broken"},
                "color": {"assessment": "olive and ecru sit together well", "status": "working"},
                "fit": {"assessment": "the shoulder is clean", "status": "working"},
                "layering": {"assessment": "one layer too few for the temperature", "status": "minor"},
            },
            "breaks": [
                {"id": "b1", "mechanic": "layering", "what": "no mid layer", "severity": "minor"},
                {"id": "b2", "mechanic": "proportion", "what": "the hem breaks the line", "severity": "major"},
            ],
        },
        "situation_block": {"occasion_fit": "borderline", "what_clashes": "reads daytime", "bridge": "swap the tee"},
        "fit_block": {
            "direction_alignment": {"aligned": "on_lane"},
            "fixes": [
                {"rank": 1, "fix": "shorten the overshirt", "taste_direction": "workwear", "source": "gap"},
                {
                    "rank": 2,
                    "fix": "add the grey knit",
                    "taste_direction": "minimalist",
                    "source": "substitute_from_closet",
                    "closet_item": {"item_id": "item-9f3", "confidence": 0.9, "phrasing_tier": "reference"},
                },
                {"rank": 3, "fix": "third fix that must be curated out", "taste_direction": "prep", "source": "gap"},
            ],
            "recognition": "he is pushing past his usual palette",
        },
    }
    v.update(over)
    return v


def test_all_three_reads_reach_coaching():
    """THE POINT OF (d): B's mechanics, the situation occasion read and C's taste read all arrive —
    where the pre-(d) narrator projected five scalars and dropped the rest."""
    block = render_advisor_block(_verdict())
    assert "MECHANICAL READ" in block and "OCCASION READ" in block and "TASTE READ" in block
    assert "a clean casual fit let down at the waist" in block  # B judgment
    assert "the olive overshirt" in block  # whats_carrying_it
    assert "the hem sits below the hip" in block  # a non-working mechanic, with its assessment
    assert "a real register clash" in block and "swap the tee" in block  # situation read + bridge
    assert "weekend errands" in block  # B's occasion_read
    assert "squarely his usual lane" in block and "he is pushing past his usual palette" in block  # C


def test_raw_schema_enums_never_reach_the_model():
    """Register bleed is the main risk of handing coaching more surface (ADVISOR_PREDICTION axis 3),
    and an underscored enum in view is the most quotable thing in the block. Every enum is glossed to
    English before it is rendered."""
    for aligned in ("on_lane", "adjacent", "off_lane"):
        v = _verdict()
        v["fit_block"]["direction_alignment"] = {"aligned": aligned}
        block = render_advisor_block(v)
        assert "on_lane" not in block and "off_lane" not in block
    block = render_advisor_block(_verdict())
    for token in ("occasion_fit", "direction_alignment", "whats_carrying_it", "addresses_break_id"):
        assert token not in block


def test_no_stated_occasion_makes_no_occasion_judgement():
    """run_ab writes a STRUCTURAL occasion_fit='on' when no occasion was stated (it skips the
    situation call entirely). Rendering that as 'right for where he's headed' would hand coaching a
    fact nobody established — on the Case-A turn, before she has even asked where he is going. The
    DESCRIPTIVE 'where it belongs' survives; the fit judgement does not."""
    v = _verdict()
    v["subject"] = {"occasion": None}
    v["situation_block"] = {"occasion_fit": "on", "what_clashes": "", "bridge": ""}
    block = render_advisor_block(v)
    assert "right for where he's headed" not in block
    assert "where this outfit belongs, descriptively: weekend errands" in block


def test_working_mechanics_are_named_not_essayed():
    """CURATED, NOT DUMPED: the problems carry their assessment; the working ones are named only, so
    a sub-30-word answer is not competing with four paragraphs. whats_carrying_it is the positive."""
    block = render_advisor_block(_verdict())
    assert "holding up fine: color, fit" in block
    assert "olive and ecru sit together well" not in block  # a working mechanic's essay is curated out
    assert "the shoulder is clean" not in block


def test_breaks_are_severity_ordered_and_capped():
    """Worst first — coaching chooses which to voice, so the ordering is the reasoner's last word on
    what matters most."""
    block = render_advisor_block(_verdict())
    assert block.index("the hem breaks the line") < block.index("no mid layer")
    assert "[major]" in block and "[minor]" in block


def test_fixes_ranked_capped_at_two_and_never_expose_item_ids():
    """Ranked fixes are the 'alternatives' #476 asked for (C ranks ACROSS breaks; there is no
    per-break alternate in the schema — #477/#478). The closet item is referenced by SOURCE only: an
    item_id spoken aloud is the loudest register bleed available, and the narrator holds no
    description to speak instead."""
    block = render_advisor_block(_verdict())
    assert "1. shorten the overshirt" in block and "2. add the grey knit" in block
    assert "third fix that must be curated out" not in block  # capped at two
    assert "item-9f3" not in block and "phrasing_tier" not in block
    assert "serves his workwear lane" in block  # taste_direction, the taste-bearing signal
    assert "something he already owns" in block  # source, in words


def test_gap_source_asks_before_assuming_ownership():
    """FIT_SYSTEM rule 5 (ask, do not infer ownership) has to survive the render or coaching will
    hand him a substitution he cannot make."""
    block = render_advisor_block(_verdict())
    assert "ask before assuming he does" in block


def test_off_lane_is_recognition_only():
    """The C-invariance rule (board #394 §5): off_lane never lowers anything. The block must not read
    as licence for coaching to mark the outfit down for being off his usual lane."""
    v = _verdict()
    v["fit_block"]["direction_alignment"] = {"aligned": "off_lane"}
    block = render_advisor_block(v)
    assert "RECOGNITION ONLY" in block and "never a reason to mark it down" in block


def test_conditional_read_flags_that_it_hinges():
    v = _verdict()
    v["situation_block"] = {
        "occasion_fit": "conditional",
        "what_clashes": "",
        "bridge": "fine for a beach bar, short for a lounge",
        "needs_clarification": True,
        "hinges_on": "venue formality",
        "clarifying_question": "where are you headed?",
    }
    block = render_advisor_block(v)
    assert "HINGES on venue formality" in block
    assert "do not commit past what is known" in block


def test_clean_verdict_renders_enhancement_and_no_fixes():
    v = _verdict()
    v["verdict_block"]["breaks"] = []
    v["verdict_block"]["mechanics"] = {
        m: {"assessment": "fine", "status": "working"} for m in v["verdict_block"]["mechanics"]
    }
    v["fit_block"] = {"fixes": [], "enhancement": "a watch would sharpen it"}
    block = render_advisor_block(v)
    assert "a watch would sharpen it" in block
    assert "fixes, RANKED" not in block
    assert "what is breaking" not in block


def test_empty_sections_are_omitted_not_placeholdered():
    """An absent section is a signal about B/C on that turn. A '(none)' line would invite coaching to
    remark on the absence — the one thing a spoken read must never do."""
    block = render_advisor_block({"verdict_block": {"whats_carrying_it": "the jacket"}})
    assert "MECHANICAL READ" in block
    assert "OCCASION READ" not in block and "TASTE READ" not in block
    assert "none" not in block.lower()


def test_malformed_payloads_render_nothing_rather_than_leaking_structure():
    """Defensive: a non-dict where a block belongs, or a non-string where prose belongs, must not put
    braces, reprs or None into a prompt that goes to the model."""
    assert render_advisor_block(None) == ""
    assert render_advisor_block("not a dict") == ""
    assert render_advisor_block({}) == ""
    weird = render_advisor_block(
        {
            "verdict_block": {"whats_carrying_it": {"nested": "dict"}, "mechanics": "not a dict", "breaks": "nope"},
            "situation_block": [1, 2],
            "fit_block": {"fixes": [{"fix": None}, "string"], "direction_alignment": "bad"},
        }
    )
    assert "{" not in weird and "None" not in weird and "[" not in weird


def test_choose_rule_carries_the_ratified_boundary():
    """#478 Q2 in prompt form: coaching picks and speaks; it does not re-decide. If this text drifts,
    the boundary drifts with it."""
    # Answer-what-he-asked comes FIRST, before any fix instruction — the ordering is the fix for the
    # axis-1 miss the behaviour sim caught (she voiced the top fix at a warmth question).
    assert CHOOSE_RULE.index("ANSWER THAT") < CHOOSE_RULE.index("Voice ONE fix")
    assert "what he actually wanted to know" in CHOOSE_RULE
    assert "Voice ONE fix" in CHOOSE_RULE
    assert "may NOT do" in CHOOSE_RULE and "change the level" in CHOOSE_RULE
    assert "not re-deciding" in CHOOSE_RULE
