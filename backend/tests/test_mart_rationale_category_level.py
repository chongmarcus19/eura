"""Board 47 (Wahab ruling, fix option c) — the rationale stops promising what retrieval cannot keep.

A need's `rationale` is written before any product exists and never re-read, and a generated need
carries no attribute constraints at all. So an attribute in that sentence is a promise nothing
downstream was asked to honour. This is the cheap fix of the three that were scoped: not
constraining retrieval (which empties pools), not rewriting the rationale after selection (which is
expensive and touches coaching voice) — just stop making the promise.
"""

from __future__ import annotations

import pytest

import utils.config as cfg
from services.mart.harness.need_generator import build_generation_prompt

_PROFILE = {
    "gender": "men",
    "taste_identity": "rugged workwear, earth tones",
    "owns": ["carpenter pants", "brown leather boots"],
    "budget_posture": "mid",
}

_MARKER = "WHAT A `rationale` MAY AND MAY NOT PROMISE"


@pytest.fixture
def flag(monkeypatch):
    def _set(on: bool):
        monkeypatch.setattr(cfg, "EURA_MART_RATIONALE_CATEGORY_LEVEL", on, raising=False)

    return _set


def test_the_scope_block_is_in_the_prompt_by_default():
    """DEFAULT ON, which departs from the workstream's own default-off rule. Wahab ruled this ships
    for TestFlight, so a default-off flag would mean it does not."""
    assert cfg.EURA_MART_RATIONALE_CATEGORY_LEVEL is True
    assert _MARKER in build_generation_prompt(_PROFILE, n=7)


def test_the_flag_is_a_one_line_revert(flag):
    flag(False)
    assert _MARKER not in build_generation_prompt(_PROFILE, n=7)
    flag(True)
    assert _MARKER in build_generation_prompt(_PROFILE, n=7)


def test_flag_off_restores_the_prompt_byte_for_byte(flag):
    """The revert has to be a true no-op, or "turn it off" is not a rollback."""
    flag(True)
    on = build_generation_prompt(_PROFILE, n=7)
    flag(False)
    off = build_generation_prompt(_PROFILE, n=7)
    assert on != off
    assert on.replace(on[on.index(_MARKER) : on.index("Also write ONE `drop_summary`")], "") == off


def test_the_query_rule_is_untouched(flag):
    """THE QUERY IS THE RETRIEVAL BIAS AND MUST STAY SPECIFIC. Narrowing it would trade a copy
    defect for a retrieval one — the pools that colour hard-filtering already emptied once."""
    for on in (True, False):
        flag(on)
        prompt = build_generation_prompt(_PROFILE, n=7)
        assert "EFFECTIVE search string" in prompt
        assert "'waxed cotton field jacket' not 'a jacket'" in prompt
        assert '"query": "waxed cotton field jacket"' in prompt


def test_the_block_names_every_class_the_audit_measured(flag):
    """Colour, fabric, weight, cut, wash, pattern and sub-style are exactly the promise classes the
    S0a instrument found being broken. A class missing here is one the copy may still promise."""
    flag(True)
    block = build_generation_prompt(_PROFILE, n=7)
    for attribute in ("colour", "fabric", "weight", "cut", "wash", "pattern", "sub-style"):
        assert attribute in block[block.index(_MARKER) :], attribute


def test_describing_what_he_already_owns_stays_allowed(flag):
    """The possessive half of the copy is not the defect and must survive. "your brown boots are a
    go-to" is true, useful, and about something that exists; the rule is only about the offer."""
    flag(True)
    block = build_generation_prompt(_PROFILE, n=7)[build_generation_prompt(_PROFILE, n=7).index(_MARKER) :]
    assert "ALREADY OWNS" in block and "only about the thing being offered" in block


def test_the_second_person_voice_rule_still_applies(flag):
    """Board id 14's rule is upstream of this one and must not be displaced by it."""
    flag(True)
    prompt = build_generation_prompt(_PROFILE, n=7)
    assert "ALWAYS address him directly as 'you' / 'your'" in prompt
    assert prompt.index("VOICE — APPLIES TO EVERY") < prompt.index(_MARKER)
