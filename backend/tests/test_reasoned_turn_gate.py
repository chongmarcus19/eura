"""The reasoned turn is a CONDITIONAL SECTION, gated per-turn (board #3 convergence).

Successor to test_fork_plumbing.py. The fork clone is deleted, so its byte-identity, strip-registry
and mutation-prohibition tests went with it — they guarded a second builder that no longer exists.

What survives is the property those tests were protecting, restated against the section gate, plus
the one thing the fork's tests never asserted and could not have: THE GATE IS PER-TURN. That
omission is the C1/C2 defect Phase 0 (board #2) found. `verdict_present` reads SESSION state — the
verdict does not age, and frames stopped ageing when is_frame_stale lost its 30s window — so one
photo put every remaining turn in the session, general chat included, onto the reasoned prompt and
kept Pass 22 suppressed for all of them. test_chat_turn_holding_the_same_verdict_is_not_reasoned is
the assertion that would have caught it.

Pure: no LLM, no DB.
"""

from __future__ import annotations

import inspect

import controller.eura_persona as ep
import prompts.eura_coaching_system as ecs
from controller.session_state import CV_CONTEXT_MAX_AGE_SECONDS, SessionState

_VERDICT = {
    "artifact_id": "test",
    "verdict_block": {"verdict": {"judgment": "solid"}},
    "derived": {"disposition": "almost"},
}

# Distinctive head of the verdict_active section. Verbatim, so a reword in the section that is not
# mirrored here breaks this test rather than silently rendering nothing anyone asserts on.
_SECTION_MARK = "A READ HAS ALREADY BEEN WORKED OUT FOR THIS OUTFIT"

# The two clauses verdict_active supersedes. They still SHIP on a reasoned turn — a conditional
# section can only follow them, never replace them the way FORK_REASON_REWRITES did — so the
# override is carried by recency plus the section naming them. Asserted so that stays deliberate.
_SUPERSEDED_REASONING_MOMENTS = "Generate your own reason from the actual pieces in front of you."
_SUPERSEDED_DISAGREEMENT = "then say why you'd go a different way."

# A read-delivery turn: verdict present, rating intent, and the verdict's photo is the photo in hand.
_READ_TURN = {
    "transcript": "how does this look",
    "modality": "text",
    "_primary_intent": "rate_outfit",
    "verdict": _VERDICT,
    "verdict_frame_hash": "frame-A",
    "current_frame_hash": "frame-A",
}


def _prompt(ctx):
    return ep.get_system_prompt("rating", "text", coaching_context=ctx)


# --- The convergence contract -------------------------------------------------------------


def test_read_delivery_turn_renders_the_section():
    assert _SECTION_MARK in _prompt(_READ_TURN)
    assert ep.LAST_PROMPT_CAPTURE["verdict_active"] is True


def test_chat_turn_holding_the_same_verdict_is_not_reasoned():
    """THE C1/C2 REGRESSION TEST. Same session, same held verdict, same photo — a chat turn is not
    a read-delivery turn. Under the fork this rendered the reasoned prompt and suppressed Pass 22
    for the rest of the session."""
    ctx = {**_READ_TURN, "_primary_intent": "general_chat"}
    assert _SECTION_MARK not in _prompt(ctx)
    assert ep.LAST_PROMPT_CAPTURE["verdict_active"] is False


def test_a_verdict_for_another_photo_does_not_render():
    """Photo identity (#484 Q1). The section tells her to use a reason she was given; pointing it at
    a read of a DIFFERENT outfit points her at a reason that never arrives."""
    ctx = {**_READ_TURN, "current_frame_hash": "frame-B"}
    assert _SECTION_MARK not in _prompt(ctx)


def test_an_unstamped_verdict_does_not_render():
    """No frame hash on either side => OFF, not on. Deliberately stricter than
    rating_handlers._verdict_matches_frame, whose permissive 'no hash -> True' branch is right for
    the narrator and wrong here."""
    ctx = {**_READ_TURN, "verdict_frame_hash": None, "current_frame_hash": None}
    assert _SECTION_MARK not in _prompt(ctx)


def test_no_verdict_never_renders_on_any_intent():
    for intent in ("rate_outfit", "analyze_outfit", "general_chat", "fashion_question", "small_talk"):
        ctx = {**_READ_TURN, "_primary_intent": intent, "verdict": None}
        assert _SECTION_MARK not in _prompt(ctx), f"section rendered with no verdict on {intent}"
        assert ep.LAST_PROMPT_CAPTURE["verdict_active"] is False


def test_both_read_delivery_intents_are_reachable():
    """rate_outfit and analyze_outfit both reach the rating narrator, so both deliver a read."""
    for intent in ("rate_outfit", "analyze_outfit"):
        assert _SECTION_MARK in _prompt({**_READ_TURN, "_primary_intent": intent}), intent


#: EVERY section that keys on `is_read_delivery`, named. The test below subtracts exactly these
#: and requires the remainder to be byte-identical to a plain turn, so a section added to the
#: reasoned fork without being reasoned about still fails here.
#:
#: `accessory_earns_its_place` joined on the V1 commit (item 5). Its gate used to require three
#: ACCEPTED rows, and all five no-change contradictions in the 1,941-turn archive landed on turns
#: with `accepted=0` -- a photo verdict, nothing proposed and nothing agreed to -- so the copy
#: that forbids the shape was absent from every turn that produced it. A read of a whole look is
#: the same evidence as three accepted rows, arriving by camera.
_READ_DELIVERY_SECTIONS = ("verdict_active", "accessory_earns_its_place")


def test_the_read_delivery_sections_are_the_only_difference_between_the_two_turns():
    """Convergence property, restated from the deleted byte-identity test: one builder, and the
    reasoned turn differs from the plain turn by the sections named above and nothing else."""
    read = _prompt(_READ_TURN)
    chat = _prompt({**_READ_TURN, "_primary_intent": "general_chat"})
    assert len(read) > len(chat)
    stripped = read
    for name in _READ_DELIVERY_SECTIONS:
        block = "\n\n---\n\n" + ecs._PROMPT_SECTIONS[name]
        assert block in stripped, f"{name} did not render on a read-delivery turn"
        stripped = stripped.replace(block, "", 1)
    assert chat == stripped


def test_the_superseded_clauses_still_ship_on_a_reasoned_turn():
    """A rewrite became an OVERRIDE: both texts are present and recency resolves them. If this ever
    fails, someone has turned the section back into a replacement — which is a different design and
    needs the contradiction re-argued, not a test update."""
    read = _prompt(_READ_TURN)
    assert _SUPERSEDED_REASONING_MOMENTS in read
    assert _SUPERSEDED_DISAGREEMENT in read
    assert read.index(_SUPERSEDED_REASONING_MOMENTS) < read.index(_SECTION_MARK)


# --- Pass 22 fires in BOTH arms -------------------------------------------------------------

# A pushback turn: Eura suggested something last turn, the user just declined it.
_PUSHBACK = {
    "modality": "text",
    "transcript": "nah I'll keep the hoodie",
    "recent_conversation": "User: what do you think\nEura: I'd swap the hoodie for the navy blazer",
    "_primary_intent": "rate_outfit",
    "verdict_frame_hash": "frame-A",
    "current_frame_hash": "frame-A",
}


def test_pass_22_fires_with_and_without_a_verdict():
    """Cluster R commit B suppressed the opinion hold on ANY turn carrying a verdict, and the verdict
    is session-lived — so one photo killed it for the rest of the session, including chat turns where
    no reason had been handed to her at all. Phase 0 measured True/False here; both are True now.

    The original concern (do not invent a SECOND reason when THE TASTE already emitted one) is handled
    by the verdict_active section on the turn it actually applies to."""
    mark = ep._OPINION_HOLD_22.splitlines()[0]
    assert mark in _prompt(_PUSHBACK), "Pass 22 stopped firing on a plain pushback turn"
    assert mark in _prompt({**_PUSHBACK, "verdict": _VERDICT}), "Pass 22 still suppressed by a verdict"


def test_pass_22_and_verdict_active_can_coexist():
    """They constrain different things — whether she states a reason vs where it comes from — so
    co-firing is not a contradiction. Pass 22 sits at highest recency (adjacent to the user turn),
    which is correct: it wins on whether to speak."""
    prompt = _prompt({**_PUSHBACK, "verdict": _VERDICT})
    mark = ep._OPINION_HOLD_22.splitlines()[0]
    assert mark in prompt and _SECTION_MARK in prompt
    assert prompt.index(_SECTION_MARK) < prompt.index(mark), "Pass 22 must sit after the section"


# --- Section wiring -----------------------------------------------------------------------


def test_verdict_active_is_last_in_the_conditional_order():
    """Insertion order is recency. The section overrides two CORE sections, so any position clears
    those; last position also clears every other conditional.

    ONLY the last position is the invariant (board #2: add anywhere, reorder nothing). Everything
    before `verdict_active` is free to grow — round 7 added `item_state` and `multi_occasion` after
    `first_session`, which is a legitimate new section, not a reorder. Pinning exact upstream
    positions here would fail on every future addition for no reason; this test's job is only to
    catch `verdict_active` losing its spot."""
    keys = list(ecs._CONDITIONAL_SECTIONS.keys())
    assert keys[-1] == "verdict_active", f"verdict_active is not last: {keys[-1]!r}"


def test_verdict_active_is_excluded_from_the_backwards_compat_blob():
    """EURA_COACHING_PROMPT concatenates every section. A presence-signal section in there would
    assert a read exists on every turn — the opposite of what it means. Same class as
    commerce_empty_search / commerce_search_pending."""
    assert _SECTION_MARK not in ecs.EURA_COACHING_PROMPT


def test_core_sections_are_untouched_by_convergence():
    """The behavior register's fourteen, in order. Convergence adds a CONDITIONAL section only.

    `question_cap` is the fourteenth: S2 (dd15a390) split the one-question cap out of the
    conditional `low_verbal_probe` and made it core on purpose."""
    assert ecs._CORE_SECTIONS == [
        "identity",
        "personality",
        "core_coaching",
        "default_diversity",
        "taste_few_shots",
        "styling_knowledge",
        "reasoning_moments",
        "disagreement_register",
        "wardrobe_awareness",
        "body_rule",
        "messy_user_resilience",
        "never_does",
        "question_cap",
        "phrase_suppression",
    ]


def test_the_fork_builder_is_gone():
    """One builder. A reintroduced clone would silently re-split the prompt surface."""
    import pytest

    with pytest.raises(ImportError):
        import prompts.eura_coaching_fork  # noqa: F401

    assert "build_coaching_prompt_fork" not in inspect.getsource(ep.get_system_prompt)


# --- Predicate unit ------------------------------------------------------------------------


def test_verdict_present_predicate():
    assert ecs.verdict_present({"verdict": _VERDICT}) is True
    assert ecs.verdict_present({}) is False
    assert ecs.verdict_present({"verdict": None}) is False  # never a partial; None => no read
    assert ecs.verdict_present(None) is False


def test_is_read_delivery_predicate():
    assert ecs.is_read_delivery(_READ_TURN) is True
    assert ecs.is_read_delivery(None) is False
    assert ecs.is_read_delivery({**_READ_TURN, "verdict": None}) is False
    assert ecs.is_read_delivery({**_READ_TURN, "_primary_intent": "general_chat"}) is False
    assert ecs.is_read_delivery({**_READ_TURN, "_primary_intent": None}) is False
    assert ecs.is_read_delivery({**_READ_TURN, "current_frame_hash": "other"}) is False
    assert ecs.is_read_delivery({**_READ_TURN, "current_frame_hash": None}) is False


# --- Verdict state: session-lived, superseded by signal, never by a clock -------------------


def test_verdict_is_session_lived_not_aged():
    """get_verdict has no freshness window (unlike get_fresh_cv_context). A verdict stamped 'long
    ago' still returns — the turn-5 boots case needs it after cv_context has aged to None.

    Note this is exactly the property that made session-scoped ROUTING wrong: the verdict outliving
    the turn is correct for the DATA and wrong as a gate. Both live here on purpose."""
    from datetime import datetime, timedelta

    st = SessionState(user_id="u")
    st.set_verdict(_VERDICT)
    st.verdict_timestamp = datetime.now() - timedelta(seconds=CV_CONTEXT_MAX_AGE_SECONDS * 10)
    assert st.get_verdict() == _VERDICT


def test_verdict_supersede_and_clear():
    st = SessionState(user_id="u")
    assert st.get_verdict() is None
    st.set_verdict(_VERDICT)
    assert st.get_verdict() == _VERDICT
    newer = {"artifact_id": "newer"}
    st.set_verdict(newer)  # a new camera read supersedes
    assert st.get_verdict() == newer
    st.set_verdict(None)  # explicit invalidation
    assert st.get_verdict() is None
    st.set_verdict(_VERDICT)
    st.clear_temporary_state()  # session timeout
    assert st.get_verdict() is None
    assert st.verdict_timestamp is None


def test_build_coaching_context_wires_the_verdict_and_both_frame_hashes():
    """Source-level; end-to-end needs a full controller. current_frame_hash is what gives the gate
    something to compare the verdict's frame against — without it the photo-identity guard is dead."""
    from controller.mira_controller import MiraController

    src = inspect.getsource(MiraController._build_coaching_context)
    assert '"verdict":' in src and "get_verdict" in src, "verdict wiring dropped"
    assert '"verdict_frame_hash":' in src, "verdict_frame_hash wiring dropped"
    assert '"current_frame_hash":' in src, "current_frame_hash wiring dropped — the gate cannot compare"


# --- The diagnostic actually reaches the harness -------------------------------------------


def test_send_message_forwards_every_prompt_snapshot_key():
    """THREE LAYERS, TWO OF THEM HAND-LISTED, AND I MISSED BOTH IN TURN.

    eura_persona writes LAST_PROMPT_CAPTURE; diagnostics.prompt_snapshot() rebuilds it into an
    explicit dict; eura_mcp.server.send_message rebuilds THAT into another explicit dict. A field
    added at the bottom is invisible at the top unless every layer is edited, and the failure is
    silent — the harness reports a missing key as a missing behaviour, which is how CD's smoke came
    back saying the convergence looked inert when it was fine.

    So: every key prompt_snapshot() can return must appear in send_message's return construction.
    Source-level because calling send_message needs a controller pool, a DB and an LLM.
    """
    import inspect as _inspect

    import eura_mcp.diagnostics as diag
    import eura_mcp.server as server

    keys = set(diag.prompt_snapshot().keys())
    assert keys, "prompt_snapshot returned nothing — the shape check below would be vacuous"

    src = _inspect.getsource(server.send_message)
    missing = sorted(k for k in keys if f'prompt_diag.get("{k}")' not in src)
    assert not missing, (
        f"prompt_snapshot exposes {missing} but send_message never forwards them — "
        "add them to the return dict or the harness cannot see them"
    )


# --- Pass 22 is observable, not just present (board #29 item 2) -----------------------------


def test_the_opinion_hold_is_reported_on_the_turn_it_fires():
    """f6288dc3's entire behavioural delta, made mechanically checkable.

    Cluster R suppressed Pass 22 on any turn carrying a verdict, and the verdict is session-lived, so
    one photo switched opinion maintenance off for the rest of the session. Restoring it is one
    conjunct — and until this field existed nothing could tell "she was told to hold the opinion and
    did not" from "the gate never fired", which left the whole commit resting on a subjective read.

    INJECTION-SIDE on purpose. Whether she then holds it in one clause is a human's judgement; whether
    she was told to is a fact, and facts are what a regression run should assert."""
    mark = ep._OPINION_HOLD_22_SENTINEL
    assert mark in ep._OPINION_HOLD_22, "the sentinel must be a prefix of the block it detects"

    fired = _prompt(_PUSHBACK)
    assert mark in fired
    assert ep.LAST_PROMPT_CAPTURE["opinion_hold"] is True

    # A turn with no declined suggestion: the block is absent and the flag says so.
    _prompt({**_PUSHBACK, "transcript": "how do I look", "recent_conversation": "User: hi\nEura: hey"})
    assert ep.LAST_PROMPT_CAPTURE["opinion_hold"] is False


def test_the_opinion_hold_flag_survives_a_verdict():
    """The regression this exists to catch. Same pushback, with a verdict held — the flag must stay
    True, because that is exactly the turn Cluster R used to silence."""
    _prompt({**_PUSHBACK, "verdict": _VERDICT})
    assert ep.LAST_PROMPT_CAPTURE["opinion_hold"] is True


def test_prompt_snapshot_and_send_message_both_carry_the_opinion_hold():
    """Four layers between the write and the harness, two of them hand-listed. This field has a
    predecessor that was computed correctly, forwarded one layer, and dropped at the next — which is
    what made three clean smoke sessions unreadable. Asserted at every hop."""
    import inspect

    import eura_mcp.diagnostics as diag
    import eura_mcp.server as server

    _prompt(_PUSHBACK)
    assert diag.prompt_snapshot()["prompt_has_opinion_hold"] is True
    assert 'prompt_diag.get("prompt_has_opinion_hold")' in inspect.getsource(server.send_message)
