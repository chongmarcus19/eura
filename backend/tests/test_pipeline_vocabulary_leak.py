"""The pipeline's own vocabulary must not reach speech — board #601/#602.

CAUGHT IN THE FIRST VOICE BASELINE, on main, in production code:

    "For a dinner date, this is under the floor — you want a casual shirt and chinos at minimum."

`floor` is our internal name for the occasion gate. She said it to a user.

WHY THE EXISTING SCREENS MISS IT. The schema-label check looks for FIELD NAMES — occasion_fit,
direction_alignment, taste_direction — and it will never catch this, because these are our words
used as ordinary English. Now that the pipeline has a vocabulary (floors, buckets, lanes, breaks,
registers, dispositions), its terms can learn to speak, and that is a harder leak than a stray
identifier because it reads as fluent.

BOTH HALVES ARE TESTED HERE ON PURPOSE. #602: prompt-only bans on natural phrases do not hold —
that is the entire reason the SWAP mechanism exists — and a fix in only one place is the version
that looks done and is not. There is also a decoy: eura_coaching_system.py carries a non-rendered
✗-marker docstring, and editing THAT one changes nothing while looking like a fix. The rendered ban
is _PHRASE_SUPPRESSION_TAIL in eura_persona.py.
"""

from __future__ import annotations

from controller.response_rewriter import scrub_phrase_tics


def test_the_exact_line_from_the_baseline_is_repaired():
    """The real defect, verbatim from evals/reasoner/voice_before.json."""
    said = "For a dinner date, this is under the floor — you want a casual shirt and chinos at minimum. Does that feel doable?"
    out = scrub_phrase_tics(said)
    assert "floor" not in out.lower()
    assert "underdressed" in out
    # ...and it must still be a sentence. SWAP rather than CUT because cutting a predicate orphans
    # its subject ("For a dinner date, this is — you want...").
    assert out.startswith("For a dinner date, this is underdressed")
    assert out.rstrip().endswith("?")


def test_the_other_shapes_the_predicate_pattern_alone_would_miss():
    """A bare noun phrase, and the possessive contraction — both real ways to say it."""
    assert "floor" not in scrub_phrase_tics("That's under the floor for a wedding.").lower()
    assert "floor" not in scrub_phrase_tics("This sits well below the floor for a gala.").lower()
    assert "floor" not in scrub_phrase_tics("The occasion floor here is stricter than you think.").lower()


def test_the_replacement_composes_instead_of_double_qualifying():
    """The first version replaced with 'is underdressed for it' and produced 'underdressed for it
    for a gala'. The bare word composes with whatever the sentence already says."""
    out = scrub_phrase_tics("This sits well below the floor for a gala.")
    assert out == "This is underdressed for a gala."
    assert "for it for" not in out


def test_ordinary_language_is_untouched():
    """The scrub must not fire on real speech. 'Floor' has innocent uses and this pass runs on every
    coaching turn — a rewriter that mangles ordinary sentences is worse than the leak."""
    for line in (
        "The jacket is carrying it — how does that feel?",
        "Those peak lapels are doing everything.",
        "The hem is pooling on the floor — get them taken up.",
    ):
        assert scrub_phrase_tics(line) == line


def test_the_prompt_ban_is_in_the_rendered_tail_not_the_decoy():
    """THE HALF THAT IS EASY TO GET WRONG. eura_coaching_system.py has a non-rendered ✗-marker
    docstring that looks like the right home and renders nowhere. The ban has to be in the tail that
    is actually appended to the system prompt."""
    from controller.eura_persona import _PHRASE_SUPPRESSION_TAIL

    banned = _PHRASE_SUPPRESSION_TAIL.lower()
    assert "under/below the floor" in banned or "under the floor" in banned
    assert "occasion fit" in banned
    assert "borderline" in banned
    # And it says what to do instead — a ban with no replacement just makes her vague.
    assert "underdressed" in banned


def test_both_halves_exist_because_either_alone_looks_fixed():
    """The invariant #602 named: prompt ban AND deterministic backstop. If someone deletes the SWAP
    believing the prompt covers it, this fails — which is the point, because the prompt did NOT
    cover it. The line in the baseline was produced with a phrase-suppression tail already active."""
    from controller.eura_persona import _PHRASE_SUPPRESSION_TAIL
    from controller.response_rewriter import _PHRASE_SWAP_PATTERNS

    assert "floor" in _PHRASE_SUPPRESSION_TAIL.lower(), "prompt half missing"
    assert any(p.search("this is under the floor") for p, _ in _PHRASE_SWAP_PATTERNS), "backstop half missing"
