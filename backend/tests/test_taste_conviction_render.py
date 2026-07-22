"""Stage 2 of the taste-memory lifecycle: conviction-tiered rendering (#59 -> #67).

Stage 1 stored, per taste term, how many separate sessions the user has raised it and how
confident that makes Eura. This is the half that reads it, and it changes what she says.

Three properties:

  1. A dislike EARNS non-negotiable status. Said once she holds it lightly; repeated across
     sessions it becomes a rule. Nothing decays — conviction only grows.
  2. The five avoids that reach the prompt are the five she is most sure of, not the five
     stored first — ranking happens before the cap.
  3. A profile with no meta — every user in prod today — renders EXACTLY as it did before,
     instruction included. Nothing softens on a guess.

The renderer tests go through the real `build_coaching_prompt` rather than reimplementing
the block, so a change to the surrounding template can't quietly invalidate them.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.eura_coaching_system import build_coaching_prompt
from services.taste.confidence import (
    LEGACY_CONFIDENCE,
    SOURCE_CONVERSATION,
    SOURCE_PINTEREST,
    rank_terms,
    stored_confidence,
    tier_for,
)


def meta(mentions: int, source: str = SOURCE_CONVERSATION, base: float = 0.75) -> dict:
    from services.taste.confidence import conviction

    return {
        "confidence": conviction(base, mentions),
        "source": source,
        "base": base,
        "mentions": mentions,
        "last_stated": "2026-07-21T12:00:00+00:00",
        "last_session": f"s{mentions}",
    }


# --------------------------------------------------------------------------- #
# Tiers                                                                        #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "mentions,tier",
    [
        (1, "medium"),  # 0.75 — said once, a strong lean but not yet a block (#71)
        (2, "high"),  # 0.90 — one re-statement in a later session: it's a rule
        (3, "high"),  # 0.95 — capped
    ],
)
def test_a_spoken_dislike_earns_non_negotiable_status_by_repetition(mentions, tier):
    assert tier_for(stored_confidence(meta(mentions))) == tier


def test_a_pinterest_term_takes_one_more_session_to_get_there():
    assert tier_for(stored_confidence(meta(3, SOURCE_PINTEREST, 0.50))) == "medium"  # 0.80
    assert tier_for(stored_confidence(meta(4, SOURCE_PINTEREST, 0.50))) == "high"  # 0.95


def test_a_term_with_no_meta_is_treated_as_high_conviction():
    """Every taste term written before this feature is in this state. We don't know how
    often they said it, and softening on that guess costs more than assuming they meant it."""
    assert stored_confidence(None) == LEGACY_CONFIDENCE
    assert tier_for(stored_confidence(None)) == "high"


def test_confidence_is_derivable_when_a_sidecar_only_recorded_mentions():
    """Hand-seeded fixtures and partial writes still rank correctly rather than falling
    back to the legacy default, which would over-promote them."""
    assert stored_confidence({"source": SOURCE_CONVERSATION, "mentions": 2}) == 0.90


# --------------------------------------------------------------------------- #
# Rank before truncate (board #61 finding 4)                                   #
# --------------------------------------------------------------------------- #


def test_a_repeated_avoid_outranks_a_passing_one_stored_before_it():
    term_meta = {"passing": meta(1), "repeated": meta(3)}
    ranked = rank_terms(["passing", "repeated"], term_meta)
    assert [t for t, _ in ranked] == ["repeated", "passing"]
    assert [tier for _, tier in ranked] == ["high", "medium"]


def test_the_cap_keeps_the_five_she_is_most_sure_of():
    term_meta = {f"weak{i}": meta(1) for i in range(6)}
    term_meta["strong"] = meta(3)
    ranked = rank_terms([f"weak{i}" for i in range(6)] + ["strong"], term_meta, limit=5)
    assert ranked[0] == ("strong", "high")
    assert len(ranked) == 5


def test_a_profile_with_no_meta_comes_back_in_stored_order_at_full_strength():
    ranked = rank_terms(["neon", "skinny", "logos"], {})
    assert ranked == [("neon", "high"), ("skinny", "high"), ("logos", "high")]


# --------------------------------------------------------------------------- #
# The renderer — through the real build_coaching_prompt                        #
# --------------------------------------------------------------------------- #


def _prompt(dislikes: dict) -> str:
    return build_coaching_prompt({"dislikes_constraints": dislikes, "transcript": "what should I wear tonight"})


def _dislikes_block(prompt: str) -> str:
    """Just the avoids block. Asserting against the whole 70k-char prompt gives false
    positives — garment words also appear in the fashion-knowledge entries."""
    out, grab = [], False
    for line in prompt.splitlines():
        if line.startswith("Explicit dislikes / avoids:"):
            grab = True
            continue
        if grab:
            if line.startswith("  "):
                out.append(line.strip())
            else:
                break
    return "\n".join(out)


def test_repeated_avoid_renders_hard_and_a_once_mentioned_one_renders_soft():
    prompt = _prompt(
        {
            "attributes": ["linen", "logos"],  # the passing one is stored FIRST on purpose
            "term_meta": {"linen": meta(1), "logos": meta(3)},
        }
    )
    block = _dislikes_block(prompt)
    hard = next(ln for ln in block.splitlines() if ln.startswith("Attributes to avoid:"))
    soft = next(ln for ln in block.splitlines() if ln.startswith("Mentioned once or twice"))
    assert hard == "Attributes to avoid: logos"
    assert "linen" in soft
    assert "linen" not in hard


def test_the_non_negotiable_instruction_changes_only_when_something_is_held_lightly():
    softened = _prompt({"attributes": ["linen"], "term_meta": {"linen": meta(1)}})
    assert "is NOT a hard block" in softened
    assert 'The "Explicit dislikes / avoids" block is non-negotiable' not in softened


def test_a_legacy_profile_renders_exactly_as_before():
    """Every taste term written before this feature has no meta. Those users must see the
    original block AND the original instruction, word for word — the change is scoped to
    people who actually have a lightly-held term."""
    prompt = _prompt(
        {"items": ["cargo pants"], "attributes": ["neon", "skinny"], "stated_reasons": {"neon": "too loud"}}
    )
    block = _dislikes_block(prompt)
    assert "Specific items to avoid: cargo pants" in block
    assert "Attributes to avoid: neon, skinny" in block
    assert "Mentioned once or twice" not in block
    assert 'The "Explicit dislikes / avoids" block is non-negotiable' in prompt
    assert "is NOT a hard block" not in prompt


def test_nothing_is_dropped_from_the_prompt_at_the_bases_we_actually_write():
    """The 'low' band exists for a future weaker source. No writer produces one today —
    Pinterest's 0.50 base sits exactly on the medium floor — so nothing silently vanishes.
    If a base ever drops below 0.50, this test is the reminder that terms start
    disappearing from the prompt entirely."""
    assert tier_for(stored_confidence(meta(1, SOURCE_PINTEREST, 0.50))) == "medium"
    block = _dislikes_block(_prompt({"attributes": ["logos"], "term_meta": {"logos": meta(1, SOURCE_PINTEREST, 0.50)}}))
    assert "logos" in block


# --------------------------------------------------------------------------- #
# Positive preferences + aesthetics (board #71 decision 2)                     #
# Same conviction tiers, flipped language: core = builds around it, considering #
# = aware of it, low = not rendered. Legacy (no meta) reads as core.            #
# --------------------------------------------------------------------------- #


def _lines(prompt: str, *prefixes: str) -> list[str]:
    return [ln.strip() for ln in prompt.splitlines() if ln.strip().startswith(prefixes)]


def _positive_prompt(style_prefs: dict, color_prefs: dict) -> str:
    return build_coaching_prompt(
        {
            "style_preferences": style_prefs,
            "color_preferences": color_prefs,
            "transcript": "what should I wear tonight",
        }
    )


def test_a_legacy_positive_profile_renders_exactly_as_before():
    """No meta on the positives — every user in prod today — must render the original
    single 'Aesthetic references' / 'gravitates toward' lines, no 'lighter' framing."""
    prompt = _positive_prompt(
        {"aesthetic_references": ["quiet luxury", "workwear"]},
        {"gravitates_toward": ["navy", "olive", "rust"]},
    )
    assert "Aesthetic references: quiet luxury, workwear" in prompt
    assert "Colors he gravitates toward (stated preference): navy, olive, rust" in prompt
    assert "Also drawn to" not in prompt
    assert "lighter interest in" not in prompt
    assert "not yet confirmed" not in prompt


def test_onboarding_positives_floor_at_core_a_single_spoken_one_stays_considering():
    """Board #76 (option b): a deliberately-picked onboarding/Pinterest positive is a
    commitment Eura builds around from session 1 — core. Only a positive stated ONCE in
    conversation sits at 'considering', because the floor is for the deliberate pick, and
    conversation grows on repetition."""
    prompt = _positive_prompt(
        {
            "aesthetic_references": ["quiet luxury", "80s casual"],
            "term_meta": {"quiet luxury": meta(1, "onboarding_quiz"), "80s casual": meta(1, SOURCE_CONVERSATION)},
        },
        {
            "gravitates_toward": ["navy", "camel"],
            "term_meta": {"navy": meta(1, "onboarding_quiz"), "camel": meta(1, SOURCE_PINTEREST, 0.50)},
        },
    )
    aesthetic = _lines(prompt, "Aesthetic references:", "Also drawn to")
    assert "Aesthetic references: quiet luxury" in aesthetic  # onboarding -> core
    assert any("80s casual" in ln and "lighter" in ln for ln in aesthetic)  # spoken once -> considering
    # onboarding + Pinterest colours both floor to core -> both on the main line, none lighter
    colors = _lines(prompt, "Colors he gravitates toward")[0]
    assert "navy" in colors and "camel" in colors
    assert "lighter" not in colors


def test_an_onboarding_only_user_gets_core_treatment_from_session_1():
    """The load-bearing case: a user who only onboarded. Their picks render CORE on the main
    line, no 'not yet confirmed' hedge — Eura runs with what they chose (#76)."""
    prompt = _positive_prompt(
        {"aesthetic_references": ["quiet luxury"], "term_meta": {"quiet luxury": meta(1, "onboarding_quiz")}},
        {
            "gravitates_toward": ["navy", "olive"],
            "term_meta": {"navy": meta(1, "onboarding_quiz"), "olive": meta(1, "onboarding_quiz")},
        },
    )
    assert "Aesthetic references: quiet luxury" in prompt
    colors = _lines(prompt, "Colors he gravitates toward")[0]
    assert "navy" in colors and "olive" in colors
    assert "not yet confirmed" not in prompt
    assert "Also drawn to" not in prompt


def test_core_colours_carry_a_considering_one_as_an_inline_aside():
    """A repeated colour (core) plus a once-said colour (considering): the core colour
    holds the main line and the lighter one rides along as an inline aside, not a hedge."""
    prompt = _positive_prompt(
        {},
        {"gravitates_toward": ["navy", "rust"], "term_meta": {"navy": meta(2), "rust": meta(1)}},
    )
    colors = _lines(prompt, "Colors he gravitates toward")[0]
    assert colors == "Colors he gravitates toward (stated preference): navy (lighter interest in rust)"


def test_a_colour_stated_once_in_conversation_is_considering_and_not_mislabelled():
    """The only way to reach the considering-only colour branch post-#76: a colour said
    ONCE in conversation (0.75). It must NOT be labelled 'from onboarding' — that would
    fabricate provenance into the prompt (the onboarding pick floors to core)."""
    prompt = _positive_prompt(
        {},
        {"gravitates_toward": ["navy"], "term_meta": {"navy": meta(1, SOURCE_CONVERSATION)}},
    )
    colors = _lines(prompt, "Colors he gravitates toward")[0]
    assert "navy" in colors
    assert "not yet confirmed" in colors
    assert "onboarding" not in colors  # it was stated in conversation, not picked at onboarding


def test_the_floor_is_positive_only_an_onboarding_dislike_stays_a_lean():
    """The asymmetry, at the ranking layer. Same onboarding term, same 0.75: as a POSITIVE
    it floors to core; as a DISLIKE it stays a lean until reconfirmed. The avoid renderer
    keeps rank_terms; only the positive renderer uses rank_positive_terms."""
    from services.taste.confidence import rank_positive_terms

    m = {"logos": meta(1, "onboarding_quiz")}  # 0.75
    assert rank_positive_terms(["logos"], m) == [("logos", "high")]
    assert rank_terms(["logos"], m) == [("logos", "medium")]


# --------------------------------------------------------------------------- #
# COLOUR avoids reach the block too (eura-board #79)                           #
#                                                                              #
# A stated dislike routes to one of TWO stores by kind: a colour to            #
# `color_preferences.avoids`, everything else to `dislikes_constraints`.       #
# Conviction grew in both, the renderer read only the second — so restating a  #
# COLOUR dislike never promoted it and it stayed a lean forever, while an      #
# identical non-colour dislike hard-blocked after two sessions.                #
# --------------------------------------------------------------------------- #


def _avoids_prompt(dislikes: dict, colors: dict) -> str:
    return build_coaching_prompt(
        {
            "dislikes_constraints": dislikes,
            "color_preferences": colors,
            "transcript": "what should I wear tonight",
        }
    )


def test_strongest_meta_keeps_the_more_convinced_record_for_a_term_in_both_stores():
    from services.taste.confidence import strongest_meta

    combined = strongest_meta({"neon": meta(1)}, {"neon": meta(2)})
    assert combined["neon"]["mentions"] == 2
    assert stored_confidence(combined["neon"]) == 0.90


def test_strongest_meta_never_downgrades_a_term_the_other_store_holds_weakly():
    from services.taste.confidence import strongest_meta

    combined = strongest_meta({"neon": meta(3)}, {"neon": meta(1)})
    assert stored_confidence(combined["neon"]) == 0.95


def test_strongest_meta_matches_across_spellings_and_answers_to_both():
    """The two stores are written by different callers and need not agree on case. The
    winning record is emitted under every spelling seen, so rank_terms' exact-match lookup
    finds it either way."""
    from services.taste.confidence import strongest_meta

    combined = strongest_meta({"Neon": meta(1)}, {"neon": meta(2)})
    assert stored_confidence(combined["Neon"]) == 0.90
    assert stored_confidence(combined["neon"]) == 0.90


def test_strongest_meta_leaves_unrelated_terms_alone_and_tolerates_junk():
    from services.taste.confidence import strongest_meta

    combined = strongest_meta({"neon": meta(1)}, None, {"logos": meta(2)}, {"skinny": "not a dict"})
    assert set(combined) == {"neon", "logos"}


def test_restating_a_colour_dislike_promotes_it_to_a_hard_block():
    """THE #79 BUG. Onboarding stored neon in dislikes_constraints at 0.75; the user then
    restated it in a later session, which the extractor routed to color_preferences.avoids,
    where it reached 0.90. Before this fix the renderer read only the 0.75 record and told
    Eura to hold it lightly — a restated colour dislike never promoted."""
    prompt = _avoids_prompt(
        {"attributes": ["neon"], "term_meta": {"neon": meta(1, "onboarding_quiz")}},
        {"avoids": ["neon"], "term_meta": {"neon": meta(2)}},
    )
    block = _dislikes_block(prompt)
    assert "Attributes to avoid: neon" in block
    assert "Mentioned once or twice" not in block
    assert 'The "Explicit dislikes / avoids" block is non-negotiable' in prompt


def test_a_colour_dislike_is_promoted_on_the_same_schedule_as_a_non_colour_one():
    """The point of the fix: identical conviction, identical treatment, whichever store the
    term happened to route to."""
    once = _dislikes_block(_avoids_prompt({}, {"avoids": ["neon"], "term_meta": {"neon": meta(1)}}))
    twice = _dislikes_block(_avoids_prompt({}, {"avoids": ["neon"], "term_meta": {"neon": meta(2)}}))
    assert "Mentioned once or twice" in once and "Colors to avoid" not in once
    assert twice.splitlines() == ["Colors to avoid: neon"]


def test_a_colour_only_avoid_gets_its_own_line():
    """Nothing in dislikes_constraints at all — the colour store is the only place the
    dislike lives, which is where a spoken colour dislike lands by default."""
    block = _dislikes_block(_avoids_prompt({}, {"avoids": ["neon", "mustard"], "term_meta": {"neon": meta(2)}}))
    assert block == "Colors to avoid: neon, mustard"  # mustard has no meta -> legacy high


def test_a_term_in_both_stores_renders_exactly_once():
    """Without dedupe the same block would say 'Attributes to avoid: neon' and 'hold
    lightly: neon' two lines apart — two different instructions about one term."""
    prompt = _avoids_prompt(
        {"attributes": ["neon"], "term_meta": {"neon": meta(1)}},
        {"avoids": ["Neon"], "term_meta": {"Neon": meta(2)}},
    )
    block = _dislikes_block(prompt)
    assert block.lower().count("neon") == 1
    assert "Attributes to avoid: neon" in block


def test_a_positive_colour_never_lends_its_conviction_to_a_same_named_avoid():
    """`color_preferences.term_meta` is shared by `avoids` and `gravitates_toward`. Only
    the meta of terms actually on the avoid list may inform the avoids block."""
    prompt = _avoids_prompt(
        {"attributes": ["olive"], "term_meta": {"olive": meta(1)}},
        {"gravitates_toward": ["olive"], "term_meta": {"olive": meta(3)}},  # a LIKED olive
    )
    block = _dislikes_block(prompt)
    assert "Mentioned once or twice" in block  # still 0.75 — the positive record is not evidence
    assert "Attributes to avoid" not in block


def test_the_colour_line_is_named_in_the_instruction_only_when_it_exists():
    """The soft-tier instruction quotes the hard lines by name. Adding 'Colors to avoid'
    unconditionally would change the prompt for every user with a soft non-colour dislike
    and no colour avoid at all."""
    with_color = _avoids_prompt(
        {"attributes": ["linen"], "term_meta": {"linen": meta(1)}},
        {"avoids": ["neon"], "term_meta": {"neon": meta(2)}},
    )
    without = _avoids_prompt({"attributes": ["linen"], "term_meta": {"linen": meta(1)}}, {})
    assert '"Attributes to avoid" and "Colors to avoid" lines are non-negotiable' in with_color
    assert '"Specific items to avoid" and "Attributes to avoid" lines are non-negotiable' in without
    assert "Colors to avoid" not in without


def test_a_profile_with_no_colour_avoids_is_byte_identical():
    """The regression guard. A non-colour dislike must behave EXACTLY as before, whether the
    colour store is absent, empty, or holds only positives."""
    dislikes = {"items": ["cargo pants"], "attributes": ["linen", "logos"], "term_meta": {"linen": meta(1)}}
    assert _avoids_prompt(dislikes, {}) == _avoids_prompt(dislikes, {"avoids": []})
    # ...and with the colour store populated on its POSITIVE side only, which is what a
    # normally-onboarded user actually has.
    positives = {"gravitates_toward": ["navy"], "term_meta": {"navy": meta(2)}}
    assert _avoids_prompt(dislikes, positives) == _avoids_prompt(dislikes, {**positives, "avoids": []})


def test_a_legacy_colour_avoid_with_no_meta_reads_as_high_conviction():
    """Consistent with every other legacy taste term (#414): we don't know how convinced
    they were, and softening on that guess costs more than assuming they meant it."""
    block = _dislikes_block(_avoids_prompt({}, {"avoids": ["bright colors"]}))
    assert block == "Colors to avoid: bright colors"
