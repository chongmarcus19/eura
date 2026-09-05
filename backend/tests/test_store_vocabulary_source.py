"""W9a — the coaching instructions must not teach the filing-cabinet register.

THE LEAK. `base__interrupts` T1 shipped "Black Chelseas work with basically everything you've got
on file." `_PHRASE_SUPPRESSION_TAIL` already bans that vocabulary and `detect_memory_narration`
already matches it (`response_rewriter._MEMORY_NARRATION_PATTERNS`) -- but the detector is
detect-only, so the ban was being taught and violated in the same prompt: "on file" appeared six
times in `_PROMPT_SECTIONS`' own instruction text, and the model read the register straight back.

So this is not a missing detector and not a missing rule. It is an unfixed SOURCE, and the fix is
deletions rather than additions.

WHY THIS TEST EXISTS RATHER THAN A BEHAVIOURAL ONE. A six-probe run against the real backend
scored 0/6 leaks -- and so did the same six probes against the UNCHANGED prompt. `memory_narration`
fired on 1 cell in 134 in the last full wave, so at that base rate six probes cannot tell 0 from
1%. The behavioural claim is unfalsified, not established. What IS mechanically checkable is that
the instructions no longer contain the register, and that is what this pins.

THE ONE DELIBERATE SURVIVOR. `scoped_memory` keeps `NOT "...I don't actually have boots on file
for you."` -- a NOT-exemplar inside the section headed WITHOUT OPENING THE FILING CABINET. That
line is the teaching, paired with two YES rewrites. Deleting the phrase from a negative example
destroys the lesson it exists to give, so it is allowlisted here by name rather than removed.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.eura_coaching_system import _PROMPT_SECTIONS  # noqa: E402

#: The register itself. Words for a table the user has never seen and should never need one for.
_STORE_VOCAB = re.compile(
    r"\bon file\b|\bon record\b|\bin my (?:records|data|notes)\b|\byour profile\b|\bwardrobe knowledge\b",
    re.I,
)

#: Sections permitted to contain the register, and why. Keep this list at one entry if possible --
#: every addition is another place the model can read the vocabulary off its own instructions.
_ALLOWED = {
    "scoped_memory": "carries the NOT-exemplar that teaches against the filing cabinet",
}


class TestTheInstructionsDoNotTeachTheStore:
    def test_no_section_uses_the_register_as_instruction(self):
        offenders = {
            key: [ln.strip() for ln in value.splitlines() if _STORE_VOCAB.search(ln)]
            for key, value in _PROMPT_SECTIONS.items()
            if isinstance(value, str) and key not in _ALLOWED and _STORE_VOCAB.search(value)
        }
        assert not offenders, (
            "_PROMPT_SECTIONS teaches the store vocabulary it also bans: "
            f"{offenders}. Say what you know, not where it is kept."
        )

    def test_the_allowlisted_exemplar_is_still_a_NOT(self):
        """The survivor earns its place only while it stays a negative example."""
        body = _PROMPT_SECTIONS["scoped_memory"]
        for line in body.splitlines():
            if _STORE_VOCAB.search(line):
                assert line.strip().startswith("NOT"), (
                    f"scoped_memory is allowlisted for a NOT-exemplar, but this line is not one: {line.strip()!r}"
                )

    def test_the_ban_is_still_in_the_tail(self):
        """The deletions do not replace the ban -- both halves stay."""
        from controller.eura_persona import _PHRASE_SUPPRESSION_TAIL

        assert "NEVER NAME THE STORE" in _PHRASE_SUPPRESSION_TAIL
        assert "on file" in _PHRASE_SUPPRESSION_TAIL
