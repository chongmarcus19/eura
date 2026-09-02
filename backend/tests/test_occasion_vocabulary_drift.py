"""O1 — the occasion vocabulary lives in four hardcoded tuples across three files.

THE VOCABULARY IS THE GATE, so a word in one list and not the others is a floor that silently
does not fire. `eura_coaching_system.py` books this defect in its own comments TWICE:

    "The occasion registered as 'dinner with a client thursday' and this list only knew
     'client dinner', so no floor applied... THE VOCABULARY IS THE GATE, so the vocabulary is
     the defect."

    "Mirrors the same addition to `occasion_state._OCCASION_NOUNS`, which is the layer that
     decides whether the occasion registers at all."

Both were fixed by hand, in the commit that found them, by remembering to edit the other file.
Nothing checked. This file checks.

WHAT IT ALREADY CAUGHT, on the commit that adds it: `court` was in `_FLOOR_OCCASION_TOKENS` and
not in `_OCCASION_NOUNS`, so "I have court on Monday" -- the way an American actually says it --
registered as NO OCCASION AT ALL and the floor it has a token for could never apply. `deposition`,
`hearing` and `trial` were all in the registry; the plain word was not. That is board #22 finding
5 one word over, live, in the highest-formality civilian occasion there is.

THE FOUR LISTS:
  `occasion_state._OCCASION_NOUNS`               decides whether an occasion registers AT ALL
  `eura_coaching_system._FLOOR_OCCASION_TOKENS`  decides whether the floor sections render
  `eura_coaching_system._SENSITIVE_OCCASION_TOKENS`  the bereavement subset
  `response_rewriter._PLAIN_ENDORSEMENT_RE`      a hardcoded alternation in a regex
"""

from __future__ import annotations

import pytest

from controller.occasion_state import occasion_head
from controller.response_rewriter import _PLAIN_ENDORSEMENT_RE
from prompts.eura_coaching_system import (
    _FLOOR_OCCASION_TOKENS,
    _SENSITIVE_OCCASION_TOKENS,
    _occasion_has_floor,
)

#: Floor tokens that are MODIFIERS rather than occasion heads. They cannot register on their own
#: and are not supposed to: they always ride on a noun the registry does know, and the test asserts
#: that noun registers instead. A reason per entry -- an exemption without one is how the next real
#: gap gets waved through.
_MODIFIERS: dict[str, str] = {
    "with a client": "a modifier on a meal or meeting; 'dinner with a client' registers as `dinner`",
    "with the client": "same, and the pair exists because 'client dinner' alone missed P1-3",
    "meeting a client": "registers as `meeting`",
    "meeting the client": "registers as `meeting`",
    "investor": "a modifier on a meeting or pitch; 'meeting an investor' registers as `meeting`",
    "black tie": "a dress code, not an occasion; 'black tie gala' registers as `gala`",
    "celebration of life": "registers via `memorial`/`funeral` in practice; kept as a floor phrase",
}

#: A natural sentence for each modifier, asserting the head it rides on really does register.
_MODIFIER_CARRIERS: dict[str, str] = {
    "with a client": "dinner with a client thursday",
    "with the client": "drinks with the client tonight",
    "meeting a client": "meeting a client on friday",
    "meeting the client": "meeting the client on friday",
    "investor": "meeting an investor tomorrow",
    "black tie": "a black tie gala saturday",
    "celebration of life": "a memorial on sunday",
}


@pytest.mark.parametrize("token", sorted(t for t in _FLOOR_OCCASION_TOKENS if t not in _MODIFIERS))
def test_every_floor_occasion_can_actually_register(token):
    """A floor token the registry cannot name is a floor that never fires. This is the assertion
    `court` failed."""
    assert occasion_head(f"i have a {token} on saturday") or occasion_head(f"i have {token} on saturday"), (
        f"`{token}` is in _FLOOR_OCCASION_TOKENS and `occasion_state` cannot name it, so the "
        "occasion never registers and its floor can never apply. Add it to _OCCASION_NOUNS, or "
        "to _MODIFIERS here with the head it rides on."
    )


@pytest.mark.parametrize("token,phrase", sorted(_MODIFIER_CARRIERS.items()))
def test_every_modifier_rides_on_a_head_that_registers(token, phrase):
    """The exemption has to earn itself: if the carrier phrase stops registering, the modifier is
    no longer exempt, it is just missing."""
    assert occasion_head(phrase), f"`{token}` is exempt because `{phrase}` registers, and it does not"
    assert _occasion_has_floor(phrase), f"`{phrase}` registers but no floor applies to it"


def test_the_modifier_exemptions_are_all_still_floor_tokens():
    """A stale exemption is worse than none: it silences the check for a word that has since been
    removed, so the next addition of that word arrives unguarded."""
    stale = sorted(set(_MODIFIERS) - set(_FLOOR_OCCASION_TOKENS))
    assert not stale, f"exempted but no longer a floor token: {stale}"


def test_every_exemption_states_a_reason():
    assert all((why or "").strip() for why in _MODIFIERS.values())


def test_sensitive_occasions_are_a_strict_subset_of_floor_occasions():
    """The docstring on `_SENSITIVE_OCCASION_TOKENS` says strict subset. A bereavement word that is
    sensitive but carries no floor gets the silence rule and no formality minimum -- which is the
    funeral case, handled gently and dressed wrong."""
    missing = sorted(set(_SENSITIVE_OCCASION_TOKENS) - set(_FLOOR_OCCASION_TOKENS))
    assert not missing, f"sensitive but no floor: {missing}"


@pytest.mark.parametrize("word", ["funeral", "wedding", "interview", "service", "meeting"])
def test_the_hardcoded_alternation_names_only_occasions_the_floor_knows(word):
    """`_PLAIN_ENDORSEMENT_RE` carries `fine for a (funeral|wedding|interview|service|meeting)` as
    a literal alternation -- a FOURTH copy of the vocabulary, in a regex. It may name fewer
    occasions than the floor knows; it must not name one the floor does not."""
    assert word in _PLAIN_ENDORSEMENT_RE.pattern
    carrier = {"service": "a funeral service saturday", "meeting": "a client meeting friday"}.get(
        word, f"a {word} on saturday"
    )
    assert _occasion_has_floor(carrier), f"`{word}` is in the endorsement regex and carries no floor"


def test_court_registers_the_way_a_person_says_it():
    """The regression for what this file found. Kept as its own named test rather than only as a
    parametrised row, because the phrasing is the defect -- `deposition` and `hearing` were both
    already registered and the plain word was not."""
    for phrase in ("i have court on monday", "i'm in court tomorrow", "court appearance monday"):
        assert occasion_head(phrase) == "court", phrase
        assert _occasion_has_floor(phrase), phrase
