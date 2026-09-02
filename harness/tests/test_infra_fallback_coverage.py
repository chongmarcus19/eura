"""R1 — every canned string that can reach a user is counted as one.

THE DEFECT, AND IT IS THE DERIVATION RULE RATHER THAN THE LIST. `_INFRA_FALLBACKS`'s own comment
says it was "derived by reading `response_formatter.error_messages`". That finds every canned
string the FORMATTER owns and structurally cannot see the ones hardcoded anywhere else, so three
literals that return straight to the user scored as clean generated replies for the life of the
list -- including both of the CLM's arms, which are the outermost pair on the voice path and
therefore the ones a user is most likely to actually hear.

`coach_scorecard.py:3103-3110` already states the cost: anything missing "scores as a clean
generated reply, which is strictly worse than scoring as broken -- `gate()` returns PASS instead
of UNVERIFIED and the run reads as evidence." The wave's headline was a 13% error-string rate, and
the list could see one of the four families producing it.

SO THE TEST READS THE SOURCE, NOT A SECOND HAND-WRITTEN LIST. A list of expected strings here
would be the same failure one file over: it would drift the moment someone adds a fallback, which
is exactly what happened. This scans the four modules that can return a canned response and fails
on any literal that `_is_infra_fallback` does not match.

WHY A HEURISTIC AND NOT AN AST WALK. These are string literals in a dozen shapes -- dict values,
bare assignments, f-strings with a `{query}` hole, a formatter table. What they share is the
APOLOGY-AND-RETRY register, which is also the only thing that matters: it is what the user hears.
The scan is deliberately over-inclusive and the exemption list below carries a reason per entry.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from harness.coach_scorecard import _is_infra_fallback

_REPO = Path(__file__).resolve().parents[2]

#: The modules that can put a canned string in front of a user. `response_formatter` owns the
#: table; the other three hardcode their own, which is the whole finding.
_SOURCES = (
    "backend/controller/response_formatter.py",
    "backend/api/routes/hume.py",
    "backend/controller/mira_controller.py",
    "backend/controller/handlers/chat_handlers.py",
)

#: The register: an apology or a failure report, paired with an invitation to retry. Every canned
#: string in the four modules matches this and no coaching line does -- Eura does not ask a user
#: to repeat himself when she has an answer.
#: NEWLINES EXCLUDED DELIBERATELY. Without that the scan matches COMMENT PROSE -- two comments in
#: `mira_controller` quote "I'm having a temporary hiccup" while explaining where it comes from,
#: wrapped across lines, and both were reported as uncounted literals on the first run. A canned
#: response is always one line; a paragraph about one is not the thing being tested.
_CANNED_RE = re.compile(
    r'"([^"\\\n]{20,160}?(?:try (?:that |again)?again|try again|say that again|hiccup'
    r"|taking too long|trouble right now|longer than expected|went wrong"
    r"|unexpected happened|bit more detail so i can be specific"
    r')[^"\\\n]{0,80}?)"',
    re.I,
)

#: Literals the scan finds that are NOT user-facing canned responses. One line each, saying why --
#: an exemption without a reason is how the next real one gets waved through.
_NOT_USER_FACING: dict[str, str] = {}


def _literals() -> list[tuple[str, int, str]]:
    out: list[tuple[str, int, str]] = []
    for rel in _SOURCES:
        src = (_REPO / rel).read_text()
        for m in _CANNED_RE.finditer(src):
            out.append((rel, src[: m.start()].count("\n") + 1, m.group(1)))
    return out


def test_the_scan_finds_the_known_fallbacks():
    """A scan that finds nothing would pass every test below while proving nothing. This is the
    guard on the guard: the four modules are known to carry at least the eight the list already
    had, so a regex that silently stops matching fails here first."""
    found = _literals()
    assert len(found) >= 8, f"the scan found only {len(found)} literals; the pattern has drifted"
    blob = " | ".join(t for _, _, t in found).lower()
    for anchor in ("temporary hiccup", "i had a hiccup", "taking too long", "trouble right now"):
        assert anchor in blob, anchor


@pytest.mark.parametrize("rel,line,text", _literals(), ids=lambda v: str(v)[:40])
def test_every_canned_literal_is_counted(rel, line, text):
    if text in _NOT_USER_FACING:
        pytest.skip(_NOT_USER_FACING[text])
    assert _is_infra_fallback(text), (
        f"{rel}:{line} ships a canned string that no instrument counts:\n  {text!r}\n"
        "Add a fragment to `_INFRA_FALLBACKS`, or add it to `_NOT_USER_FACING` with a reason."
    )


def test_a_real_coaching_line_is_not_counted_as_infrastructure():
    """THE FALSIFIER. A list wide enough to catch everything catches real turns too, and an
    instrument that scores good coaching as a canned fallback suppresses the gates on exactly the
    runs that were working."""
    for spoken in (
        "The trousers are what's making it. Cuff them once and the break sits right.",
        "Nothing. Leave it exactly as it is.",
        "Navy. It's warmer against the burgundy and brown tones you gravitate toward.",
        "That jacket's the whole fit. Bold without being flashy.",
        # Contains "again" and is still a real coaching turn.
        "Try it again with the shirt tucked and see how the proportion reads.",
    ):
        assert not _is_infra_fallback(spoken), spoken
