"""Stage 1 of the taste-memory lifecycle: the conviction sidecar (eura-board #59 -> #67).

Taste was a permanent boolean — every dislike Eura ever heard was rendered as an absolute
rule, so "not feeling green today" bound her exactly as hard as "I hate green". Stage 1
gives every taste term a provenance, a confidence, and a count of how many separate
sessions the user has brought it up. It stores that and reads none of it, so two properties
matter here and they pull in opposite directions:

  1. The meta must LAND, from every writer, with that writer's own base — and conviction
     must grow ONLY when the user comes back to it in a different session.
  2. Nothing about Eura's OUTPUT may change, because nothing reads it yet.

Property 2 is the one a "storage-only" PR gets wrong quietly, so it has its own guard: the
sidecar must not leak into `item_count`, which gates whether the taste block renders at all.

The wiring tests exist because a green test on a pure function proves nothing about whether
the writer calls it or the caller passes `source=`/`session=`. Each was confirmed to FAIL
with its call site removed.
"""

import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.storage.closet_db import ClosetDatabase
from services.taste.confidence import (
    CONFIDENCE_CAP,
    ONBOARDING_SESSION,
    PINTEREST_SESSION,
    SOURCE_CONVERSATION,
    SOURCE_ONBOARDING_QUIZ,
    SOURCE_PINTEREST,
    SOURCE_REJECTION,
    base_confidence,
    build_term_meta,
    conviction,
    reinforce_term_meta,
    term_is_attested,
)

NOW = datetime(2026, 7, 21, 12, 0, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# Bases and the conviction curve                                              #
# --------------------------------------------------------------------------- #


def test_stated_sources_start_higher_than_inferred_ones():
    """#71: speaking it, rejecting an outfit, and picking it off the quiz are all explicit
    statements (0.75); a pin is two inference hops from anything the user said (0.50)."""
    assert base_confidence(SOURCE_CONVERSATION) == 0.75
    assert base_confidence(SOURCE_REJECTION) == 0.75
    assert base_confidence(SOURCE_ONBOARDING_QUIZ) == 0.75
    assert base_confidence(SOURCE_PINTEREST) == 0.50


def test_an_unattributed_write_is_treated_as_inferred_not_stated():
    assert base_confidence(None) == 0.50
    assert base_confidence("something_new") == 0.50


@pytest.mark.parametrize(
    "mentions,expected",
    [(1, 0.75), (2, 0.90), (3, 0.95), (10, 0.95)],
)
def test_a_spoken_avoid_grows_with_repetition_and_caps(mentions, expected):
    """The curve from #71 at the conversation base: once 0.75 (strong lean), twice 0.90
    (non-negotiable), 3+ capped at 0.95."""
    assert conviction(0.75, mentions) == expected


def test_conviction_never_decreases():
    prev = 0.0
    for n in range(1, 12):
        c = conviction(0.50, n)
        assert c >= prev
        assert c <= CONFIDENCE_CAP
        prev = c


def test_a_pinterest_term_needs_more_repetition_than_a_spoken_one():
    """Starting lower means it takes an extra session to reach the same conviction —
    which is the whole point of having a base at all."""
    assert conviction(base_confidence(SOURCE_PINTEREST), 3) == 0.80  # still a soft lean
    assert conviction(base_confidence(SOURCE_CONVERSATION), 2) == 0.90  # non-negotiable in TWO


# --------------------------------------------------------------------------- #
# Reinforcement — the part that makes conviction mean something               #
# --------------------------------------------------------------------------- #


def test_restating_in_a_new_session_raises_conviction():
    first = build_term_meta(SOURCE_CONVERSATION, NOW, "session-1")
    assert first["mentions"] == 1 and first["confidence"] == 0.75

    second = reinforce_term_meta(first, SOURCE_CONVERSATION, NOW + timedelta(days=3), "session-2")
    assert second["mentions"] == 2 and second["confidence"] == 0.90

    third = reinforce_term_meta(second, SOURCE_CONVERSATION, NOW + timedelta(days=9), "session-3")
    assert third["mentions"] == 3 and third["confidence"] == 0.95


def test_repeating_it_within_one_session_does_not_raise_conviction():
    """THE guard. The extractor fires several times per session and re-emits an in-window
    term on ~40% of later turns (board #63) — none of that is the user insisting. Under the
    decay model this was safe by accident; here it is structural."""
    first = build_term_meta(SOURCE_CONVERSATION, NOW, "session-1")
    for i in range(5):
        first = reinforce_term_meta(first, SOURCE_CONVERSATION, NOW + timedelta(minutes=i), "session-1")
    assert first["mentions"] == 1
    assert first["confidence"] == 0.75


def test_an_unknown_session_does_not_count_as_a_new_one():
    """Miscounting toward conviction promotes a passing remark to a rule; miscounting away
    only leaves Eura slightly less sure. The asymmetry picks the direction."""
    first = build_term_meta(SOURCE_CONVERSATION, NOW, "session-1")
    assert reinforce_term_meta(first, SOURCE_CONVERSATION, NOW, None)["mentions"] == 1
    unknown_first = build_term_meta(SOURCE_CONVERSATION, NOW, None)
    assert reinforce_term_meta(unknown_first, SOURCE_CONVERSATION, NOW, "session-2")["mentions"] == 1


def test_resubmitting_the_quiz_cannot_manufacture_conviction():
    """Fixed session markers, not session ids: the same answer given twice is not the user
    telling Eura again."""
    meta = build_term_meta(SOURCE_ONBOARDING_QUIZ, NOW, ONBOARDING_SESSION)
    for _ in range(3):
        meta = reinforce_term_meta(meta, SOURCE_ONBOARDING_QUIZ, NOW + timedelta(days=1), ONBOARDING_SESSION)
    assert meta["mentions"] == 1 and meta["confidence"] == 0.75


def test_resyncing_pinterest_cannot_manufacture_conviction():
    meta = build_term_meta(SOURCE_PINTEREST, NOW, PINTEREST_SESSION)
    for _ in range(4):
        meta = reinforce_term_meta(meta, SOURCE_PINTEREST, NOW + timedelta(days=7), PINTEREST_SESSION)
    assert meta["mentions"] == 1 and meta["confidence"] == 0.50


def test_saying_a_pinterest_term_out_loud_promotes_its_base():
    """The user has now actually said it, so it stops being an inference."""
    pin = build_term_meta(SOURCE_PINTEREST, NOW, PINTEREST_SESSION)
    spoken = reinforce_term_meta(pin, SOURCE_CONVERSATION, NOW + timedelta(days=1), "session-1")
    assert spoken["mentions"] == 2
    assert spoken["source"] == SOURCE_CONVERSATION
    assert spoken["confidence"] == 0.90  # promoted to the 0.75 base + one extra mention


def test_a_pinterest_resync_cannot_demote_what_the_user_said_out_loud():
    spoken = build_term_meta(SOURCE_CONVERSATION, NOW, "session-1")
    resynced = reinforce_term_meta(spoken, SOURCE_PINTEREST, NOW + timedelta(days=2), PINTEREST_SESSION)
    assert resynced["source"] == SOURCE_CONVERSATION
    assert resynced["confidence"] == 0.90  # counted as a new session, but kept the 0.75 base


# --------------------------------------------------------------------------- #
# Attestation — a mention must come from the USER, not from Eura's own echo     #
# (measured: the loop below drove a once-stated dislike to 0.95 without it)     #
# --------------------------------------------------------------------------- #


def test_an_unattested_reinforcement_does_not_count():
    first = build_term_meta(SOURCE_CONVERSATION, NOW, "session-1")
    echoed = reinforce_term_meta(first, SOURCE_CONVERSATION, NOW + timedelta(days=3), "session-2", attested=False)
    assert echoed["mentions"] == 1
    assert echoed["confidence"] == 0.75


def test_an_unattested_echo_cannot_rewrite_a_terms_source():
    """Live-caught regression. Eura says "navy or olive"; the extractor re-emits them with
    source=conversation; the tie-break handed the newer source the label, which stripped
    the onboarding provenance. That silently demoted the user's own onboarding pick out of
    the #76 core floor. An echo re-asserts nothing, so it changes nothing."""
    onboarded = build_term_meta(SOURCE_ONBOARDING_QUIZ, NOW, ONBOARDING_SESSION)
    echoed = reinforce_term_meta(
        onboarded, SOURCE_CONVERSATION, NOW + timedelta(days=1), "live-session", attested=False
    )
    assert echoed["source"] == SOURCE_ONBOARDING_QUIZ
    assert echoed["base"] == 0.75
    assert echoed["mentions"] == 1


def test_an_echo_cannot_demote_an_onboarding_positive_out_of_core():
    """The same regression stated as the product invariant it protects: an onboarding
    positive stays CORE no matter how often Eura mentions it back."""
    from services.taste.confidence import positive_confidence, tier_for

    meta = build_term_meta(SOURCE_ONBOARDING_QUIZ, NOW, ONBOARDING_SESSION)
    assert tier_for(positive_confidence(meta)) == "high"
    for i in range(4):  # Eura keeps bringing it up; the user never re-states it
        meta = reinforce_term_meta(meta, SOURCE_CONVERSATION, NOW + timedelta(days=i), f"s{i}", attested=False)
    assert tier_for(positive_confidence(meta)) == "high"


def test_an_unattested_reinforcement_does_not_advance_the_session_pointer():
    """If the echo moved last_session, the user's NEXT genuine re-statement in that same
    session would look like a repeat and be skipped."""
    first = build_term_meta(SOURCE_CONVERSATION, NOW, "session-1")
    echoed = reinforce_term_meta(first, SOURCE_CONVERSATION, NOW + timedelta(days=3), "session-2", attested=False)
    assert echoed["last_session"] == "session-1"
    assert echoed["last_stated"] == first["last_stated"]
    # The real re-statement that follows still counts.
    real = reinforce_term_meta(echoed, SOURCE_CONVERSATION, NOW + timedelta(days=4), "session-2", attested=True)
    assert real["mentions"] == 2


def test_term_is_attested_needs_the_user_to_have_said_the_term():
    assert term_is_attested("linen", "I really hate linen") is True
    assert term_is_attested("linen", "I hate linens") is True  # simple plural
    assert term_is_attested("linen", "what about a cotton shirt") is False


def test_term_is_attested_distinguishes_no_utterance_from_an_empty_one():
    """None = caller has nothing to check against (onboarding/Pinterest) → attested.
    "" = caller HAS the words and judged them to carry no preference → not attested.
    This is the fix for the probe-turn case ("thinking about a LINEN shirt?"), where the
    user names the term while asking for it."""
    assert term_is_attested("linen", None) is True
    assert term_is_attested("linen", "") is False


# --------------------------------------------------------------------------- #
# _apply_term_meta                                                             #
# --------------------------------------------------------------------------- #


def test_meta_is_written_only_for_terms_this_write_carried():
    """No backfill: a legacy term of unknown provenance must not be handed an invented one."""
    merged = {"attributes": ["legacy_term", "new_term"]}
    out = ClosetDatabase._apply_term_meta(
        merged, {"attributes": ["new_term"]}, ClosetDatabase._DISLIKE_TERM_LANES, SOURCE_CONVERSATION, NOW, "s1"
    )
    assert set(out["term_meta"]) == {"new_term"}
    assert out["attributes"] == ["legacy_term", "new_term"]


def test_a_term_pruned_on_the_way_in_gets_no_meta():
    """The un-learn path runs first; a term that didn't survive it must not be stamped."""
    merged = {"attributes": []}  # 'slim' was pruned out by the reversal
    out = ClosetDatabase._apply_term_meta(
        merged, {"attributes": ["slim"]}, ClosetDatabase._DISLIKE_TERM_LANES, SOURCE_CONVERSATION, NOW, "s1"
    )
    assert "term_meta" not in out or "slim" not in out.get("term_meta", {})


def test_apply_term_meta_does_not_mutate_its_input():
    merged = {"attributes": ["neon"]}
    ClosetDatabase._apply_term_meta(
        merged, {"attributes": ["neon"]}, ClosetDatabase._DISLIKE_TERM_LANES, SOURCE_CONVERSATION, NOW, "s1"
    )
    assert merged == {"attributes": ["neon"]}


def test_style_and_color_lanes_get_meta_too():
    style = ClosetDatabase._apply_term_meta(
        {"silhouette_preferences": ["relaxed"]},
        {"silhouette_preferences": ["relaxed"]},
        ClosetDatabase._STYLE_TERM_LANES,
        SOURCE_PINTEREST,
        NOW,
        PINTEREST_SESSION,
    )
    assert style["term_meta"]["relaxed"]["confidence"] == 0.50
    color = ClosetDatabase._apply_term_meta(
        {"avoids": ["mustard"]},
        {"avoids": ["mustard"]},
        ClosetDatabase._COLOR_TERM_LANES,
        SOURCE_ONBOARDING_QUIZ,
        NOW,
        ONBOARDING_SESSION,
    )
    assert color["term_meta"]["mustard"]["confidence"] == 0.75


# --------------------------------------------------------------------------- #
# Inertness guards                                                             #
# --------------------------------------------------------------------------- #


def test_term_meta_is_excluded_from_item_count():
    """THE inertness guard. get_taste_context gates the whole 'MY NOTES ON THIS USER'
    block on item_count >= 3, so counting the sidecar would flip that gate on for users
    sitting just below it — a behaviour change smuggled into a storage-only change."""
    without = {"attributes": ["neon", "skinny"]}
    with_meta = {
        "attributes": ["neon", "skinny"],
        "term_meta": {
            "neon": build_term_meta(SOURCE_CONVERSATION, NOW, "s1"),
            "skinny": build_term_meta(SOURCE_CONVERSATION, NOW, "s1"),
        },
    }
    assert ClosetDatabase._count_taste_signals(with_meta) == ClosetDatabase._count_taste_signals(without) == 2


def test_deep_merge_carries_existing_meta_through_untouched():
    """_deep_merge_taste stays UNCHANGED per #409 discipline — the sidecar rides along
    as an ordinary dict key rather than being special-cased inside the merge."""
    existing = {"attributes": ["neon"], "term_meta": {"neon": build_term_meta(SOURCE_CONVERSATION, NOW, "s1")}}
    merged = ClosetDatabase._deep_merge_taste(existing, {"attributes": ["skinny"]})
    assert merged["attributes"] == ["neon", "skinny"]
    assert merged["term_meta"]["neon"]["source"] == SOURCE_CONVERSATION


# --------------------------------------------------------------------------- #
# #409's un-learn path must clear the sidecar too                              #
# --------------------------------------------------------------------------- #


def test_unlearning_a_term_also_clears_its_meta():
    """An orphaned conviction record would resurrect the avoid's ranking weight the moment
    anything re-added the bare string, and would keep asserting the user said it three
    times about something they have since taken back."""
    dislikes = {
        "attributes": ["slim", "neon"],
        "stated_reasons": {"slim": "too tight"},
        "term_meta": {
            "slim": build_term_meta(SOURCE_CONVERSATION, NOW, "s1"),
            "neon": build_term_meta(SOURCE_CONVERSATION, NOW, "s1"),
        },
    }
    pruned = ClosetDatabase._prune_dislikes(dislikes, ["slim"])
    assert pruned["attributes"] == ["neon"]
    assert set(pruned["term_meta"]) == {"neon"}
    assert pruned["stated_reasons"] == {}


def test_unlearn_meta_clearing_is_word_boundary_aware_like_the_terms():
    """Meta clearing uses the SAME matcher as the terms, so a phrase-vs-word mismatch
    can't leave meta behind for a term that was removed."""
    dislikes = {
        "attributes": ["slim cuts"],
        "term_meta": {"slim cuts": build_term_meta(SOURCE_CONVERSATION, NOW, "s1")},
    }
    pruned = ClosetDatabase._prune_dislikes(dislikes, ["slim"])
    assert pruned["attributes"] == []
    assert pruned["term_meta"] == {}


def test_unlearning_resets_conviction_rather_than_preserving_it():
    """A user who takes something back and later says it again starts over at one mention —
    they don't resume at the conviction they'd built before the reversal."""
    dislikes = {
        "attributes": ["slim"],
        "term_meta": {"slim": {"confidence": 0.90, "source": SOURCE_CONVERSATION, "base": 0.60, "mentions": 3}},
    }
    pruned = ClosetDatabase._prune_dislikes(dislikes, ["slim"])
    restated = ClosetDatabase._apply_term_meta(
        {**pruned, "attributes": ["slim"]},  # the term is back; its meta is not
        {"attributes": ["slim"]},
        ClosetDatabase._DISLIKE_TERM_LANES,
        SOURCE_CONVERSATION,
        NOW,
        "much-later-session",
    )
    assert restated["term_meta"]["slim"]["mentions"] == 1
    assert restated["term_meta"]["slim"]["confidence"] == 0.75


# --------------------------------------------------------------------------- #
# WIRING (1) — does the WRITER actually apply the sidecar?                      #
# Every test above passes even if the _apply_term_meta calls are deleted from   #
# upsert_taste_extraction. These are the ones that fail if the sidecar is       #
# unwired from the write. Same fake-connection harness as test_dislikes_prune.  #
# --------------------------------------------------------------------------- #

# INSERT param order (closet_db.upsert_taste_extraction):
#   (user_id, style_preferences, color_preferences, dislikes_constraints, item_count, ...)
_STYLE_IDX, _COLOR_IDX, _DISLIKES_IDX, _COUNT_IDX = 1, 2, 3, 4


def _mk_db(existing_dislikes=None, existing_style=None, existing_color=None):
    """ClosetDatabase with a fake connection: serves the SELECT FOR UPDATE and captures
    every param of the write-back."""
    captured = {}
    cursor = MagicMock()
    cursor.fetchone.return_value = {
        "style_preferences": existing_style or {},
        "color_preferences": existing_color or {},
        "dislikes_constraints": existing_dislikes or {},
    }
    cursor.rowcount = 1

    def _execute(sql, params=None):
        if params and "user_style_dna" in sql and "INSERT" in sql:
            captured["params"] = params

    cursor.execute.side_effect = _execute
    conn = MagicMock()
    conn.cursor.return_value = cursor

    @contextmanager
    def _fake_ctx():
        yield conn

    db = ClosetDatabase.__new__(ClosetDatabase)
    db.get_connection = _fake_ctx
    return db, captured


def _written(captured, idx):
    p = (captured.get("params") or [None] * 9)[idx]
    return p.adapted if hasattr(p, "adapted") else p


def test_wiring_upsert_stamps_the_sidecar_onto_what_it_persists():
    db, captured = _mk_db()
    db.upsert_taste_extraction(
        "user-1", {"dislikes_constraints": {"attributes": ["neon"]}}, source=SOURCE_CONVERSATION, session="s1"
    )
    stored = _written(captured, _DISLIKES_IDX)
    assert stored["attributes"] == ["neon"]
    assert stored["term_meta"]["neon"]["confidence"] == 0.75
    assert stored["term_meta"]["neon"]["source"] == SOURCE_CONVERSATION
    assert stored["term_meta"]["neon"]["mentions"] == 1
    assert stored["term_meta"]["neon"]["last_session"] == "s1"


def test_wiring_upsert_grows_conviction_across_sessions():
    """The end-to-end shape of #71, at the write site: same term, second session, higher
    conviction."""
    db, captured = _mk_db(
        existing_dislikes={
            "attributes": ["neon"],
            "term_meta": {"neon": build_term_meta(SOURCE_CONVERSATION, NOW, "s1")},
        }
    )
    db.upsert_taste_extraction(
        "user-1", {"dislikes_constraints": {"attributes": ["neon"]}}, source=SOURCE_CONVERSATION, session="s2"
    )
    stored = _written(captured, _DISLIKES_IDX)
    assert stored["term_meta"]["neon"]["mentions"] == 2
    assert stored["term_meta"]["neon"]["confidence"] == 0.90


def test_wiring_upsert_does_not_grow_conviction_on_an_unattested_echo():
    """The write-site guard against the self-reinforcing loop: a new session, but the term
    is not in the user's words for this turn, so conviction holds."""
    db, captured = _mk_db(
        existing_dislikes={
            "attributes": ["neon"],
            "term_meta": {"neon": build_term_meta(SOURCE_CONVERSATION, NOW, "s1")},
        }
    )
    db.upsert_taste_extraction(
        "user-1",
        {"dislikes_constraints": {"attributes": ["neon"]}},
        source=SOURCE_CONVERSATION,
        session="s2",
        user_text="what should I wear to dinner",  # names no avoid
    )
    assert _written(captured, _DISLIKES_IDX)["term_meta"]["neon"]["mentions"] == 1


def test_wiring_upsert_grows_conviction_when_the_user_restates_the_term():
    db, captured = _mk_db(
        existing_dislikes={
            "attributes": ["neon"],
            "term_meta": {"neon": build_term_meta(SOURCE_CONVERSATION, NOW, "s1")},
        }
    )
    db.upsert_taste_extraction(
        "user-1",
        {"dislikes_constraints": {"attributes": ["neon"]}},
        source=SOURCE_CONVERSATION,
        session="s2",
        user_text="ugh, still can't stand neon",
    )
    assert _written(captured, _DISLIKES_IDX)["term_meta"]["neon"]["mentions"] == 2


def test_wiring_upsert_does_not_grow_conviction_within_one_session():
    db, captured = _mk_db(
        existing_dislikes={
            "attributes": ["neon"],
            "term_meta": {"neon": build_term_meta(SOURCE_CONVERSATION, NOW, "s1")},
        }
    )
    db.upsert_taste_extraction(
        "user-1", {"dislikes_constraints": {"attributes": ["neon"]}}, source=SOURCE_CONVERSATION, session="s1"
    )
    assert _written(captured, _DISLIKES_IDX)["term_meta"]["neon"]["mentions"] == 1


def test_wiring_upsert_stamps_style_and_color_lanes_too():
    db, captured = _mk_db()
    db.upsert_taste_extraction(
        "user-1",
        {"silhouette_preferences": ["relaxed"], "color_preferences": {"gravitates_toward": ["olive"]}},
        source=SOURCE_PINTEREST,
        session=PINTEREST_SESSION,
    )
    assert _written(captured, _STYLE_IDX)["term_meta"]["relaxed"]["confidence"] == 0.50
    assert _written(captured, _COLOR_IDX)["term_meta"]["olive"]["confidence"] == 0.50


def test_wiring_upsert_does_not_inflate_item_count_with_the_sidecar():
    """The inertness guard at the write site rather than on the pure function: the
    persisted item_count must be what it would have been without the sidecar."""
    db, captured = _mk_db()
    db.upsert_taste_extraction(
        "user-1",
        {"dislikes_constraints": {"attributes": ["neon", "skinny"]}},
        source=SOURCE_CONVERSATION,
        session="s1",
    )
    assert "term_meta" in _written(captured, _DISLIKES_IDX), "precondition: the sidecar was written"
    assert _written(captured, _COUNT_IDX) == 2


def test_wiring_upsert_clears_meta_when_it_un_learns_a_term():
    db, captured = _mk_db(
        existing_dislikes={
            "attributes": ["slim", "neon"],
            "term_meta": {
                "slim": build_term_meta(SOURCE_CONVERSATION, NOW, "s1"),
                "neon": build_term_meta(SOURCE_CONVERSATION, NOW, "s1"),
            },
        }
    )
    db.upsert_taste_extraction("user-1", {"dislikes_removed": ["slim"]}, source=SOURCE_CONVERSATION, session="s2")
    stored = _written(captured, _DISLIKES_IDX)
    assert stored["attributes"] == ["neon"]
    assert set(stored["term_meta"]) == {"neon"}


def test_wiring_upsert_without_a_source_stores_the_inferred_base():
    """Backwards compatibility: an old 2-arg call still writes, and what it writes is not
    treated as something the user said out loud."""
    db, captured = _mk_db()
    db.upsert_taste_extraction("user-1", {"dislikes_constraints": {"attributes": ["neon"]}})
    assert _written(captured, _DISLIKES_IDX)["term_meta"]["neon"]["confidence"] == 0.50


# --------------------------------------------------------------------------- #
# WIRING (2) — do the call sites pass `source=` and `session=`?                 #
# Each was confirmed to FAIL with the kwargs removed from its caller.           #
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_wiring_conversation_extractor_declares_source_and_session():
    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.conversation_history = [{"user": "I hate neon", "mira": "Noted."}]
    ctrl.state.session_id = "live-session-7"
    ctrl.db = MagicMock()
    ctrl.user_id = "test-user"
    ctrl._extraction_turn_counter = 0
    ctrl._taste_context_cache = None
    ctrl._memory_model = MagicMock()
    ctrl.llm_client = MagicMock()
    ctrl.llm_client.analyze_with_text_async = AsyncMock(
        return_value={"taste_signals": {"dislikes_constraints": {"attributes": ["neon"]}}, "memories": []}
    )
    ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

    await ctrl._extract_signals_and_memories(user_input="I hate neon", response="Noted.", intents=["fashion_question"])

    ctrl.db.upsert_taste_extraction.assert_called_once()
    kwargs = ctrl.db.upsert_taste_extraction.call_args.kwargs
    assert kwargs["source"] == SOURCE_CONVERSATION
    assert kwargs["session"] == "live-session-7"
    # The turn carried a dislike signal ("I hate neon"), so it attests.
    assert kwargs["user_text"] == "I hate neon"


@pytest.mark.asyncio
async def test_wiring_conversation_extractor_passes_empty_user_text_on_a_non_preference_turn():
    """The measured fix. When the extractor emits a term the user did not actually state a
    preference about this turn — the classic case being a QUESTION that names the garment
    ("thinking about a linen shirt?") — the caller passes user_text="" so it cannot attest.
    Without this the self-reinforcing loop drives a once-stated dislike to 0.95."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.conversation_history = [{"user": "thinking about a linen shirt for dinner?", "mira": "..."}]
    ctrl.state.session_id = "live-session-7"
    ctrl.db = MagicMock()
    ctrl.user_id = "test-user"
    ctrl._extraction_turn_counter = 0
    ctrl._taste_context_cache = None
    ctrl._memory_model = MagicMock()
    ctrl.llm_client = MagicMock()
    ctrl.llm_client.analyze_with_text_async = AsyncMock(
        return_value={"taste_signals": {"dislikes_constraints": {"attributes": ["linen"]}}, "memories": []}
    )
    ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)

    await ctrl._extract_signals_and_memories(
        user_input="thinking about a linen shirt for dinner?", response="...", intents=["fashion_question"]
    )

    kwargs = ctrl.db.upsert_taste_extraction.call_args.kwargs
    assert kwargs["user_text"] == ""


@pytest.mark.asyncio
async def test_wiring_rejection_extractor_declares_source_and_session():
    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl.user_id = "test-user"
    ctrl.state = MagicMock()
    ctrl.state.session_id = "live-session-7"
    ctrl.db = MagicMock()
    ctrl.db.get_taste_context = MagicMock(return_value=None)
    ctrl.llm_client = MagicMock()
    ctrl._taste_context_cache = None

    extraction = {
        "categories": ["style"],
        "taste_signals": {"dislikes_constraints": {"items": ["cargo pants"]}},
        "confidence": 0.9,
    }
    with patch("methods.rejection_extractor.extract_rejection_reason", new_callable=AsyncMock, return_value=extraction):
        await MiraController._extract_and_store_rejection(ctrl, "outfit-1", "I hate cargo pants", {}, False)

    kwargs = ctrl.db.upsert_taste_extraction.call_args.kwargs
    assert kwargs["source"] == SOURCE_REJECTION
    assert kwargs["session"] == "live-session-7"


@pytest.mark.asyncio
async def test_wiring_onboarding_quiz_route_uses_a_fixed_session_marker():
    from api.routes import user as user_route
    from api.schemas import UpdateStyleProfileRequest

    req = UpdateStyleProfileRequest(preferred_styles=["minimalist"], favorite_colors=["navy"], avoid_colors=["mustard"])
    with patch.object(user_route, "db") as db:
        db.get_user_style_preferences.return_value = {}
        await user_route.update_style_profile(req, current_user={"user_id": "u1", "email": "u1@eura.test"})

    kwargs = db.upsert_taste_extraction.call_args.kwargs
    assert kwargs["source"] == SOURCE_ONBOARDING_QUIZ
    assert kwargs["session"] == ONBOARDING_SESSION


@pytest.mark.asyncio
async def test_wiring_pinterest_sync_uses_a_fixed_session_marker():
    from services.pinterest.sync import PinterestSyncService

    db = MagicMock()
    svc = PinterestSyncService(db=db)
    with patch("api.models.StyleDNAModel") as dna_model:
        dna_model.return_value.get_style_dna.return_value = None
        await svc._store_style_dna(
            "u1", None, "pinterest", 12, preferences={"color_palette": ["camel"], "avoid": ["logos"]}
        )

    kwargs = db.upsert_taste_extraction.call_args.kwargs
    assert kwargs["source"] == SOURCE_PINTEREST
    assert kwargs["session"] == PINTEREST_SESSION


# --------------------------------------------------------------------------- #
# WIRING (3) — the un-learn prune reaches the COLOUR store (eura-board #79)     #
# Every _prune_dislikes test passes with the colour call site deleted from      #
# upsert_taste_extraction. These are the ones that fail without it.             #
# --------------------------------------------------------------------------- #


def test_wiring_a_colour_reversal_prunes_the_colour_avoid_it_persists():
    """`dislikes_removed: ["olive"]` must clear the olive avoid from BOTH stores. Before
    #79's fix the coaching prompt never read colour avoids, so this silently didn't matter;
    now an un-pruned colour avoid keeps hard-blocking a colour they took back."""
    db, captured = _mk_db(
        existing_color={
            "avoids": ["olive", "neon"],
            "term_meta": {"olive": build_term_meta(SOURCE_CONVERSATION, NOW, "s1")},
        },
        existing_dislikes={"attributes": ["olive"]},
    )
    db.upsert_taste_extraction(
        "user-1",
        {"dislikes_removed": ["olive"], "color_preferences": {"gravitates_toward": ["olive"]}},
        source=SOURCE_CONVERSATION,
        session="s2",
    )
    stored_color = _written(captured, _COLOR_IDX)
    assert stored_color["avoids"] == ["neon"], "the reversed colour avoid must not survive"
    assert "olive" not in stored_color.get("term_meta", {}) or stored_color["gravitates_toward"] == ["olive"]
    assert _written(captured, _DISLIKES_IDX)["attributes"] == []


def test_wiring_an_unrelated_colour_avoid_survives_a_reversal():
    """The prune must be as narrow on the colour store as it is on the dislikes store."""
    db, captured = _mk_db(existing_color={"avoids": ["neon"]}, existing_dislikes={"attributes": ["olive"]})
    db.upsert_taste_extraction("user-1", {"dislikes_removed": ["olive"]}, source=SOURCE_CONVERSATION, session="s2")
    assert _written(captured, _COLOR_IDX)["avoids"] == ["neon"]
    assert _written(captured, _DISLIKES_IDX)["attributes"] == []
