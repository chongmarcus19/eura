"""#197 Step 1 — the two core clauses that CD1 and CD4 have to argue with, moved out of the core.

WHAT THIS FILE IS DEFENDING, and it is not "the sections exist".

`ACCESSORIES ARE THE FASTEST ELEVATION` and `LOW-VERBAL USERS` were paragraphs inside
`styling_knowledge` and `messy_user_resilience`, which are CORE sections. Core sections are the
cached prompt prefix, so a flag cannot select text inside one without mis-splitting the cache.
Both paragraphs are now conditional sections gated on NOT the CD flag.

THE FAILURE THIS FILE EXISTS FOR. The first implementation read the flag through
`from controller.cd_flags import cd_on`, which is a circular import -- `controller/__init__`
imports `MiraController`, which imports the prompt module -- so it took the `except` and
installed a stub returning False. The clause then rendered on BOTH arms and the flag looked
like a change with no effect rather than a flag that was never read. `test_on_arm_drops_*` is
the assertion that catches it; a test that only checked "the section exists" would have passed.

Three properties, and the round's lesson (agreement cannot tell right from wrong) is why the
first two are separate: the off arm asserting the text is PRESENT and the on arm asserting it is
ABSENT are different claims, and a broken flag satisfies exactly one of them.
"""

from __future__ import annotations

import pytest

from prompts.eura_coaching_system import (
    _CONDITIONAL_SECTIONS,
    _CORE_SECTIONS,
    _PROMPT_SECTIONS,
    build_coaching_prompt,
)

CD1 = "EURA_CD1_ACCESSORY_EARNED"
CD4 = "EURA_CD4_LOW_INFO_DEFAULT"

#: Verbatim first lines. The relocation is a MOVE, not a rewrite -- if these ever need editing,
#: that is a copy change and belongs in its own commit with its own before/after.
ACCESSORY_HEAD = "ACCESSORIES ARE THE FASTEST ELEVATION:"
ACCESSORY_TAIL = 'Default to "add one accessory" before "switch the top."'
LOW_VERBAL_HEAD = "LOW-VERBAL USERS:"
#: SPLIT ON 2026-09-04, deliberately, and the two halves are pinned separately below.
#:
#: This paragraph carried two rules. "Ask the smallest concrete question" is what CD4
#: contradicts, so the section is correctly dark when CD4 is armed. "One question per turn,
#: hard" is a CAP, which CD4 does not contradict -- stopping and capping at one are compatible
#: -- and Pass 6.1 treats it as always-on (`test_pass6_edge_hardening`).
#:
#: While `prompts.eura_coaching_system._cd_on` defaulted OFF the section always rendered and
#: nobody noticed they were bundled. Fixing that default suppressed the cap along with the
#: probe, on the default arm, for every sparse user. So the cap moved to its own core section.
#: NOT A REWRITE: both strings below are the original words, unchanged.
LOW_VERBAL_TAIL = "no elaboration they didn't ask for."
QUESTION_CAP_HEAD = "ONE QUESTION PER TURN:"
QUESTION_CAP_TAIL = "ask the single most load-bearing one and let the rest wait."

CTX = {"camera_active": False}


@pytest.fixture(autouse=True)
def _flags_off(monkeypatch):
    """Every test states its own arm. An inherited flag is how a control arm gets treated."""
    monkeypatch.setenv(CD1, "0")
    monkeypatch.setenv(CD4, "0")


# ---------------------------------------------------------------------------------------
# the move itself
# ---------------------------------------------------------------------------------------


def test_clauses_are_no_longer_in_any_core_section():
    """A flag cannot select text inside the cached prefix, so the text must be out of it."""
    core_body = "\n".join(_PROMPT_SECTIONS[s] for s in _CORE_SECTIONS if s in _PROMPT_SECTIONS)
    assert ACCESSORY_HEAD not in core_body
    assert LOW_VERBAL_HEAD not in core_body


def test_clauses_are_conditional_sections_with_gates():
    for name in ("accessory_default_elevation", "low_verbal_probe"):
        assert name in _PROMPT_SECTIONS, f"{name} has no body"
        assert name in _CONDITIONAL_SECTIONS, f"{name} has no gate"


def test_text_survived_the_move_verbatim():
    """Character for character. A summarised relocation is a copy change wearing a refactor."""
    acc = _PROMPT_SECTIONS["accessory_default_elevation"]
    low = _PROMPT_SECTIONS["low_verbal_probe"]
    assert acc.startswith(ACCESSORY_HEAD)
    assert acc.rstrip().endswith(ACCESSORY_TAIL)
    assert low.startswith(LOW_VERBAL_HEAD)
    assert low.rstrip().endswith(LOW_VERBAL_TAIL)
    cap = _PROMPT_SECTIONS["question_cap"]
    assert cap.startswith(QUESTION_CAP_HEAD)
    assert cap.rstrip().endswith(QUESTION_CAP_TAIL)
    # The split moved the words and changed none of them.
    assert "one question per turn, hard" in cap
    assert "one question per turn, hard" not in low


# ---------------------------------------------------------------------------------------
# the two arms -- separate assertions on purpose
# ---------------------------------------------------------------------------------------


def test_off_arm_still_says_both_things():
    """Production behaviour with no flag set: today's words, in today's order."""
    prompt = build_coaching_prompt(dict(CTX))
    assert ACCESSORY_HEAD in prompt
    assert ACCESSORY_TAIL in prompt
    assert LOW_VERBAL_HEAD in prompt
    assert LOW_VERBAL_TAIL in prompt
    assert QUESTION_CAP_TAIL in prompt


@pytest.mark.parametrize(
    ("flag", "head", "other_head"),
    [(CD1, ACCESSORY_HEAD, LOW_VERBAL_HEAD), (CD4, LOW_VERBAL_HEAD, ACCESSORY_HEAD)],
)
def test_on_arm_drops_only_its_own_clause(monkeypatch, flag, head, other_head):
    """THE ASSERTION THE CIRCULAR-IMPORT BUG GOT PAST.

    Also pins independence: #197 requires the flags be independent, and two gates reading one
    flag by copy-paste is the shape that breaks it silently.
    """
    monkeypatch.setenv(flag, "1")
    prompt = build_coaching_prompt(dict(CTX))
    assert head not in prompt, f"{flag}=1 but its clause still rendered"
    assert other_head in prompt, f"{flag}=1 dropped the OTHER flag's clause"


def test_flag_is_read_at_call_time_not_import_time(monkeypatch):
    """One process must serve both arms -- the wave and the probes depend on it.

    Every reasoner flag in this repo is read at import (handoff section 6), which is why the K
    probes set os.environ twice. These are not.
    """
    first = build_coaching_prompt(dict(CTX))
    monkeypatch.setenv(CD1, "1")
    second = build_coaching_prompt(dict(CTX))
    monkeypatch.setenv(CD1, "0")
    third = build_coaching_prompt(dict(CTX))
    assert ACCESSORY_HEAD in first
    assert ACCESSORY_HEAD not in second
    assert ACCESSORY_HEAD in third


@pytest.mark.parametrize("truthy", ["1", "true", "TRUE", "yes", "on"])
def test_flag_spellings_match_the_rest_of_the_repo(monkeypatch, truthy):
    """`_j5_enabled` and `_j6b_enabled` accept these; a flag set the last round's way must work."""
    monkeypatch.setenv(CD1, truthy)
    assert ACCESSORY_HEAD not in build_coaching_prompt(dict(CTX))


@pytest.mark.parametrize("falsy", ["0", "off", "no", "false"])
def test_off_spellings_leave_production_untouched(monkeypatch, falsy):
    monkeypatch.setenv(CD1, falsy)
    assert ACCESSORY_HEAD in build_coaching_prompt(dict(CTX))


@pytest.mark.parametrize("unset", ["", "   ", None])
def test_an_empty_value_is_unset_and_therefore_on(monkeypatch, unset):
    """`""` MOVED OUT OF THE FALSY LIST ON 2026-09-04, deliberately, and this is why.

    It sat beside "0" and "off" while `_cd_on` defaulted OFF, so it asserted that an unset CD1
    renders the clause -- which was true of the helper and wrong about production, because
    `cd_flags.cd_on` has read UNSET AS ON since the flags went default-on. The two helpers
    disagreed and this row pinned the losing one; the mirror row in
    `test_cd_flag_independence` (`test_an_empty_value_is_unset_and_therefore_on`) pinned the
    other. Moved rather than deleted: what it tested is still worth testing, in the other
    direction. See `tests/test_cd_on_parity.py` for the defect and the measurement.
    """
    if unset is None:
        monkeypatch.delenv(CD1, raising=False)
    else:
        monkeypatch.setenv(CD1, unset)
    assert ACCESSORY_HEAD not in build_coaching_prompt(dict(CTX))


# ---------------------------------------------------------------------------------------
# the cache split, which is the reason the move took this shape
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("arm", ["off", "on"])
def test_core_stays_a_literal_prefix_on_both_arms(monkeypatch, arm):
    """`_core_section_body()` must remain a literal prefix or the split degrades to one block.

    Silently: the caller falls back to today's behaviour, no error, no test failure, and the
    cost goes back to the 20%-miss baseline. That is exactly why this is asserted per arm.
    """
    from services.llm.persona_client import PersonaClient

    if arm == "on":
        monkeypatch.setenv(CD1, "1")
        monkeypatch.setenv(CD4, "1")
    prompt = build_coaching_prompt(dict(CTX))
    core = PersonaClient._core_section_body()
    assert core, "core body could not be derived — the cache split is off"
    assert prompt.startswith(core), f"core is not a literal prefix on the {arm} arm"


def test_the_question_cap_survives_cd4(monkeypatch):
    """THE POINT OF THE SPLIT. CD4 takes the probe and must not take the cap with it.

    Before the split, arming CD4 -- which is the DEFAULT since 2026-09-04 -- removed "one
    question per turn, hard" from every prompt, for every sparse user, silently.
    """
    monkeypatch.setenv(CD4, "1")
    prompt = build_coaching_prompt(dict(CTX))
    assert LOW_VERBAL_HEAD not in prompt, "the probe should be dark"
    assert QUESTION_CAP_TAIL in prompt, "the cap must not go dark with it"
