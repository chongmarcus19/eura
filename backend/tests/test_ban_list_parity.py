"""THE BAN LIST LIVES IN THREE PLACES AND THEY HAD DRIFTED.

Eura's phrase suppression is enforced three times, deliberately, because each layer catches what the
others cannot:

  1. prompts/eura_coaching_system.py  _PROMPT_SECTIONS["phrase_suppression"]
     The long form, in the CACHED PREFIX. It is the only one that carries a REPLACEMENT for each
     ban, which is the half that matters: a ban with no replacement makes the output flatter rather
     than better, and flatter is its own regression on a product positioned on having opinions.
  2. controller/eura_persona.py  _PHRASE_SUPPRESSION_TAIL
     The condensed restatement, in the VOLATILE TAIL. It exists because the prefix sits at 37-60%
     prompt depth where the model under-attends (Pass 5A.2-tail). Recency is obedience.
  3. controller/response_rewriter.py  _PHRASE_CUT/SWAP/DETECT_PATTERNS
     The deterministic backstop, AFTER the model has spoken. The only one that cannot be ignored.

THE DRIFT THIS PINS. Before the 2026-08-12 review the three sets were not the same set. "in your
lane" / "fit your lane" was banned in the tail and nowhere else. The pipeline-vocabulary bans added
at #523 went into the tail and the rewriter but never into the prefix, so the one copy that teaches
a REPLACEMENT never learned these ones had one. Editing the ban list meant remembering three files,
and the evidence is that nobody did.

WHAT THIS TEST DOES NOT DO. It does not require the three to be identical — they are different
instruments and the rewriter in particular can only safely act on a subset (cutting a predicate tic
mangles grammar, which is why DETECT exists). It requires that every family named in the volatile
tail is also TAUGHT, with a replacement, in the prefix. That is the direction the drift actually
went, and it is the direction that costs something.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.eura_persona import _PHRASE_SUPPRESSION_TAIL
from prompts.eura_coaching_system import _CORE_SECTIONS, _PROMPT_SECTIONS

# Each entry is (a phrase the TAIL bans, a substring that must appear in the PREFIX section).
# The prefix is prose, so this matches on the distinctive phrase rather than on exact formatting —
# the point is that the family is present and carries a "→" replacement, not that the wording
# matches character for character.
_FAMILIES = [
    ("that's the move", "that's the move"),
    ("without trying", "without trying"),
    ("intentional", "intentional"),
    ("grounds it", "grounds it"),
    ("does the work", "does the work"),
    ("in your lane", "in your lane"),
    ("fit your lane", "fit your lane"),
    ("you're done", "you're done"),
    ("under/below the floor", "under the floor"),
    ("the occasion floor", "the occasion floor"),
    ("occasion fit", "occasion fit"),
    ("borderline", "borderline"),
]


def test_the_prefix_teaches_every_family_the_tail_bans():
    """The tail says DON'T; the prefix is the only place that says INSTEAD. A family banned in one
    and absent from the other is a ban with no replacement, and the model fills that gap by saying
    less rather than by saying something better."""
    prefix = _PROMPT_SECTIONS["phrase_suppression"]
    missing = [tail_phrase for tail_phrase, prefix_phrase in _FAMILIES if prefix_phrase.lower() not in prefix.lower()]
    assert not missing, (
        f"banned in _PHRASE_SUPPRESSION_TAIL but not taught in _PROMPT_SECTIONS['phrase_suppression']: {missing}. "
        "Add the family WITH a replacement line — a ban with no replacement flattens the voice."
    )


def test_every_prefix_ban_carries_a_replacement():
    """Every ✗ line must be followed by a → line. This is the invariant that makes the prefix worth
    having as a separate copy at all; without it, it is just a longer version of the tail."""
    prefix = _PROMPT_SECTIONS["phrase_suppression"]
    bans = [line for line in prefix.splitlines() if line.startswith("✗")]
    arrows = [line for line in prefix.splitlines() if line.startswith("→")]
    assert len(bans) >= 8, f"expected the full ban list, found {len(bans)} entries"
    assert len(bans) == len(arrows), (
        f"{len(bans)} ✗ bans but {len(arrows)} → replacements — every ban needs its instead-say-this line"
    )


def test_the_prefix_section_actually_renders():
    """The 2026-08-12 brief asserted this block was NOT rendered and could be ignored. It is in
    _CORE_SECTIONS, so it ships on every coaching turn. Pinned because acting on that belief would
    mean editing the tail alone and leaving the replacements permanently stale."""
    assert "phrase_suppression" in _CORE_SECTIONS


def test_the_tail_still_carries_the_pipeline_vocabulary_ban():
    """#523: production said "For a dinner date, this is under the floor". The schema's own words
    are the loudest possible register bleed and the ban is load-bearing, so it is pinned rather
    than trusted to survive an edit to a neighbouring line."""
    tail = _PHRASE_SUPPRESSION_TAIL.lower()
    for token in ("under/below the floor", "occasion fit", "borderline"):
        assert token in tail, f"{token!r} dropped out of _PHRASE_SUPPRESSION_TAIL"
