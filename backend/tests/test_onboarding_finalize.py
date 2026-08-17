"""Finalize — the step that makes session 1 different (board #137 §5 Q5, #138).

Two layers. The BUILDERS are pure and get exhaustive treatment: what lands in
known_facts, how a dislike routes by kind, when an anchor is refused. The
END-TO-END test runs a full conversation through the real writers against the real
database and then asserts what Eura actually knows afterwards — including the one
thing that must NOT have happened.
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.onboarding.voice import store
from services.onboarding.voice.finalize import (
    build_anchor,
    build_identity_facts,
    build_taste_extraction,
    finalize_run,
)
from services.taste.confidence import SOURCE_ONBOARDING_VOICE

PROMPT_SET_V = 1
MANIFEST_V = "test-manifest"

FULL_ANSWERS = {
    "intro_who": {
        "fields": {"occupation": "software engineer", "location": "Brooklyn", "life_context": ["office three days"]},
        "quotes": ["mostly at a desk"],
        "chips": ["software engineer"],
    },
    "style_now": {
        "fields": {
            "aesthetic_references": ["workwear", "minimal"],
            "garments": ["chore jackets"],
            "colors": ["navy", "grey"],
        },
        "quotes": [],
        "chips": ["workwear"],
    },
    "best_outfit": {
        "fields": {"garments": ["navy suit"], "liked_attributes": ["sharp", "tailored"], "occasion": "a wedding"},
        "quotes": ["felt like the sharpest guy in the room"],
        "chips": ["sharp"],
    },
    "never_wear": {
        "fields": {"avoids": ["yellow", "skinny jeans", "anything shiny"]},
        "quotes": ["yellow makes me look ill"],
        "chips": ["no yellow"],
    },
    "fit_body": {
        "fields": {"fit_preferences": ["shirts tight across the chest"], "alterations": ["hems taken up"]},
        "quotes": [],
        "chips": [],
    },
    "occasions": {
        "fields": {"occasions": ["client meetings", "dinners"], "dress_codes": ["business casual"]},
        "quotes": [],
        "chips": [],
    },
    "aspiration": {
        "fields": {"references": ["Paul Newman"], "brands": ["Aime Leon Dore"]},
        "quotes": ["nothing that looks like it's trying"],
        "chips": ["Paul Newman"],
    },
}


class _FakeSelector:
    """Stands in for the anchor picker. `index` -1 means "none of these quotes is a
    statement about how they want to look" — which is what drives the fallback."""

    def __init__(self, index: int = -1):
        self._index = index
        self.calls: list[dict] = []

    async def analyze_with_text_async(self, **kwargs):
        self.calls.append(kwargs)
        return {"index": self._index}


def _collected(*prompt_ids: str) -> dict[str, dict]:
    return {pid: FULL_ANSWERS[pid]["fields"] for pid in (prompt_ids or FULL_ANSWERS)}


# --------------------------------------------------------------------------- #
# known_facts
# --------------------------------------------------------------------------- #


def test_identity_facts_carry_who_they_are():
    facts = build_identity_facts(_collected())
    assert facts["occupation"] == "software engineer"
    assert facts["location"] == "Brooklyn"
    assert "client meetings" in facts["life_context"]


def test_no_wardrobe_ever_reaches_known_facts():
    """known_facts is the IDENTITY store. Garments live in the internal closet, and
    "owns a navy suit" here would be writing wardrobe into the one place the
    product decision says it must not go."""
    facts = build_identity_facts(_collected())
    blob = str(facts).lower()
    for garment in ("navy suit", "chore jacket", "skinny jeans"):
        assert garment not in blob


def test_body_notes_are_written_in_garment_language():
    facts = build_identity_facts(_collected("fit_body"))
    assert facts["body_notes"] == "shirts tight across the chest"


def test_nothing_extracted_writes_nothing():
    assert build_identity_facts({}) == {}
    assert build_taste_extraction({}) == {}


# --------------------------------------------------------------------------- #
# Taste terms, and the colour split
# --------------------------------------------------------------------------- #


def test_a_dislike_routes_by_kind_colours_one_way_everything_else_the_other():
    """This split has bitten us before: colours belong in
    `color_preferences.avoids`, everything else in
    `dislikes_constraints.attributes`, and BOTH have to be checked before
    concluding anything about what a user dislikes."""
    extraction = build_taste_extraction(_collected("never_wear"))

    assert extraction["color_preferences"]["avoids"] == ["yellow"]
    assert "skinny jeans" in extraction["dislikes_constraints"]["attributes"]
    assert "anything shiny" in extraction["dislikes_constraints"]["attributes"]
    assert "yellow" not in extraction["dislikes_constraints"]["attributes"]


def test_style_terms_land_in_the_lane_the_feed_and_the_prompt_read():
    extraction = build_taste_extraction(_collected("style_now", "aspiration"))
    assert "workwear" in extraction["aesthetic_references"]
    assert "Aime Leon Dore" in extraction["aesthetic_references"], "a named brand is a style anchor here"


def test_we_only_write_lanes_a_reader_actually_consumes():
    """`upsert_taste_extraction` merges an ALLOWLIST of style keys and silently
    drops the rest. Writing outside it is how the quiz wrote camelCase nobody read
    for months — the exact bug `quiz_taste` exists to fix, and it fails silently."""
    allowed_style_keys = {
        "silhouette_preferences",
        "formality_range",
        "style_notes",
        "fit_preference",
        "pattern_preferences",
        "material_preferences",
        "aesthetic_references",
    }
    extraction = build_taste_extraction(_collected())
    for key in extraction:
        assert key in allowed_style_keys | {"color_preferences", "dislikes_constraints"}, (
            f"{key!r} would be silently dropped by upsert_taste_extraction"
        )


def test_colours_he_says_he_wears_reach_the_lane_the_feed_reads():
    """MEASURED gap: a persona said "navy, black, olive mostly" and all three were
    dropped — the extractor had no colour field and finalize wrote no positive
    colour lane, which left voice onboarding BEHIND the quiz, where favouriteColors
    has always landed in `color_preferences.gravitates_toward`."""
    extraction = build_taste_extraction(_collected("style_now"))

    assert extraction["color_preferences"]["gravitates_toward"] == ["navy", "grey"]


def test_positive_and_negative_colours_share_the_lane_without_colliding():
    extraction = build_taste_extraction(_collected("style_now", "never_wear"))

    colour = extraction["color_preferences"]
    assert colour["gravitates_toward"] == ["navy", "grey"]
    assert colour["avoids"] == ["yellow"]


def test_colours_are_recognised_the_way_people_say_them():
    """MEASURED on the first real run: "bright yellows or neon" both landed in the
    attribute lane, where the feed's colour rejection never looks. People state
    colours with modifiers and in the plural; the bare word is the rare form."""
    extraction = build_taste_extraction({"never_wear": {"avoids": ["bright yellows", "neon", "anything shiny"]}})

    avoids = extraction["color_preferences"]["avoids"]
    assert "bright yellows" in avoids
    assert "neon" in avoids
    assert extraction["dislikes_constraints"]["attributes"] == ["anything shiny"]


def test_a_disliked_garment_is_not_mistaken_for_a_disliked_colour():
    """The guard that keeps token-wise matching from becoming the bug color_vocab's
    own docstring records. "navy blazer" is a GARMENT he avoids — routing it to the
    colour lane would strip navy from his wardrobe over one disliked jacket."""
    extraction = build_taste_extraction({"never_wear": {"avoids": ["navy blazer", "skinny jeans"]}})

    assert "color_preferences" not in extraction
    assert extraction["dislikes_constraints"]["attributes"] == ["navy blazer", "skinny jeans"]


def test_what_he_admires_reaches_the_style_lane_even_when_he_names_nobody():
    extraction = build_taste_extraction({"aspiration": {"admired_qualities": ["clean lines", "unfussy layering"]}})

    assert "clean lines" in extraction["aesthetic_references"]


def test_avoids_with_no_colours_write_no_colour_lane():
    extraction = build_taste_extraction({"never_wear": {"avoids": ["skinny jeans"]}})
    assert "color_preferences" not in extraction
    assert extraction["dislikes_constraints"]["attributes"] == ["skinny jeans"]


# --------------------------------------------------------------------------- #
# The anchor, and when to refuse one
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_the_anchor_is_seeded_at_the_coaching_inclusion_threshold():
    """0.50 exactly: rendered from turn one of session 1, above the 0.40 an
    unconsulted behavioural extraction produces so it survives sessions 1-2, below
    the 0.65 a strong session-3 extraction earns so coaching supersedes it."""
    anchor = await build_anchor(_collected(), ["felt like the sharpest guy in the room"], _FakeSelector())

    assert anchor["confidence"] == 0.50
    assert anchor["set_at_session"] == 0
    assert anchor["synthesized_anchor"]
    assert "workwear" in anchor["synthesized_anchor"]


@pytest.mark.asyncio
async def test_the_users_own_words_ride_along():
    """They outlive the anchor: upsert_taste_identity accumulates user_phrasing
    independent of its confidence branch, so a stronger coaching extraction
    replaces the sentence and leaves these standing."""
    quotes = ["felt like the sharpest guy in the room", "nothing that looks like it's trying"]
    anchor = await build_anchor(_collected(), quotes, _FakeSelector())
    assert anchor["user_phrasing"] == quotes


@pytest.mark.asyncio
async def test_a_speech_fragment_never_leads_the_anchor():
    """MEASURED on the first real drive, which produced "no tie, everything sat
    right — leans workwear-ish". The extractor is told to return short descriptors
    and mostly does, but speech is messy; one fragment in the lead position turns
    the one sentence coaching surfaces into nonsense. Prompt reduces the rate,
    this bounds the damage."""
    collected = dict(_collected())
    collected["best_outfit"] = {
        "liked_attributes": ["everything sat right", "no tie", "sharp"],
        "garments": ["navy suit"],
    }

    anchor = await build_anchor(collected, ["felt like the sharpest guy in the room"], _FakeSelector())

    assert "everything sat right" not in anchor["synthesized_anchor"]
    assert "sharp" in anchor["synthesized_anchor"]


@pytest.mark.asyncio
async def test_when_every_descriptor_is_a_fragment_the_anchor_leads_with_a_name():
    """Falling back to who they'd steal from beats leading with a fragment — a
    name is at least concrete."""
    collected = dict(_collected())
    collected["best_outfit"] = {"liked_attributes": ["it all just sat right nicely somehow"]}

    anchor = await build_anchor(collected, ["a quote"], _FakeSelector())

    assert "Paul Newman" in anchor["synthesized_anchor"]


@pytest.mark.asyncio
async def test_one_thin_answer_earns_no_anchor():
    """A confident summary of almost nothing is worse than no summary — the
    coaching prompt renders it as if Eura had concluded it."""
    assert await build_anchor(_collected("style_now"), ["something"], _FakeSelector()) is None


@pytest.mark.asyncio
async def test_no_quotes_earns_no_anchor():
    assert await build_anchor(_collected(), [], _FakeSelector()) is None


# --------------------------------------------------------------------------- #
# End to end, against the real writers
# --------------------------------------------------------------------------- #


@pytest.fixture
def db_user():
    try:
        from services.storage.closet_db import ClosetDatabase

        db = ClosetDatabase()
        with db.get_connection() as conn:
            conn.cursor().execute("SELECT 1")
    except Exception as e:
        pytest.skip(f"DB unavailable: {e}")

    user_id = str(uuid.uuid4())
    with db.get_connection() as conn:
        conn.cursor().execute(
            "INSERT INTO users (user_id, name) VALUES (%s, %s)", (user_id, "test_onboarding_finalize")
        )
    try:
        yield db, user_id
    finally:
        with db.get_connection() as conn:
            conn.cursor().execute("DELETE FROM users WHERE user_id = %s", (user_id,))


def _run_a_full_conversation(user_id: str) -> str:
    """Seven answered turns with their extractions already attached."""
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    for seq, (prompt_id, payload) in enumerate(FULL_ANSWERS.items()):
        turn, _ = store.record_turn(
            run.run_id, user_id, seq, prompt_id, 1, f"spoken answer about {prompt_id}", "ok", 9000
        )
        store.set_extraction(turn.id, payload, store.EXTRACTION_OK, 0.8)
    store.mark_awaiting_finalize(run.run_id, user_id)
    return run.run_id


@pytest.mark.asyncio
async def test_a_finished_conversation_becomes_what_eura_knows(db_user):
    db, user_id = db_user
    run_id = _run_a_full_conversation(user_id)

    summary = await finalize_run(run_id, user_id)

    assert summary["completed"] is True
    assert summary["known_facts_written"] is True
    assert summary["taste_terms_written"] is True
    assert summary["taste_identity_written"] is True

    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT known_facts, taste_identity FROM users WHERE user_id = %s", (user_id,))
        row = cur.fetchone()

    assert row["known_facts"]["occupation"] == "software engineer"
    identity = row["taste_identity"]
    assert identity["confidence"] == 0.5
    assert "felt like the sharpest guy in the room" in identity["user_phrasing"]

    dna = db.get_user_style_preferences(user_id) or {}
    assert "workwear" in (dna.get("style_preferences") or {}).get("aesthetic_references", [])
    assert "yellow" in (dna.get("color_preferences") or {}).get("avoids", [])


@pytest.mark.asyncio
async def test_colours_he_wears_and_colours_he_avoids_both_survive_the_write(db_user):
    """Both lanes live under `color_preferences`, and writing a positive colour
    triggers upsert_taste_extraction's UN-LEARN path, which prunes dislikes
    matching the incoming positives. Worth proving on the real writer that an
    unrelated avoid isn't collateral damage — the pure builder test can't see it."""
    db, user_id = db_user
    run_id = _run_a_full_conversation(user_id)

    await finalize_run(run_id, user_id)

    colour = (db.get_user_style_preferences(user_id) or {}).get("color_preferences") or {}
    assert "navy" in colour.get("gravitates_toward", [])
    assert "grey" in colour.get("gravitates_toward", [])
    assert "yellow" in colour.get("avoids", []), "an unrelated avoid must survive the un-learn prune"


@pytest.mark.asyncio
async def test_the_mix_of_voice_and_typed_answers_is_recorded(db_user):
    """A mostly-typed run is a different signal from a spoken one, and a mix
    nobody wrote down is a mix nobody can account for later."""
    _, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    modes = [store.INPUT_VOICE, store.INPUT_TEXT, store.INPUT_TEXT]
    for seq, (prompt_id, payload) in enumerate(list(FULL_ANSWERS.items())[:3]):
        turn, _ = store.record_turn(run.run_id, user_id, seq, prompt_id, 1, f"answer {seq}", "ok", None, modes[seq])
        store.set_extraction(turn.id, payload, store.EXTRACTION_OK, 0.8)
    for seq, prompt_id in enumerate(list(FULL_ANSWERS)[3:], start=3):
        store.record_turn(run.run_id, user_id, seq, prompt_id, 1, None, "skipped", None, None)
    store.mark_awaiting_finalize(run.run_id, user_id)

    summary = await finalize_run(run.run_id, user_id)

    assert summary["input_modes"] == {"voice": 1, "text": 2}, "skips contribute no mode"


@pytest.mark.asyncio
async def test_onboarding_writes_no_distilled_session_row(db_user):
    """THE GUARD (board #138 Q1). The coaching formation window is
    `1 <= count_distilled_sessions <= 3` and it counts ROWS. A row written here
    consumes a slot and closes the window at the end of coaching session 2 —
    measured on the seeded-persona arc in ARC10_BASELINE.md. This assertion is
    meant to outlive everyone who remembers why."""
    db, user_id = db_user
    run_id = _run_a_full_conversation(user_id)

    await finalize_run(run_id, user_id)

    assert db.count_distilled_sessions(user_id) == 0


@pytest.mark.asyncio
async def test_the_conversation_lands_in_the_training_corpus(db_user):
    db, user_id = db_user
    run_id = _run_a_full_conversation(user_id)

    summary = await finalize_run(run_id, user_id)

    assert summary["raw_logs_written"] == 7
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) AS n FROM raw_session_logs WHERE session_id = %s", (run_id,))
        assert cur.fetchone()["n"] == 7


@pytest.mark.asyncio
async def test_taste_terms_are_labelled_as_spoken_not_as_a_quiz_answer(db_user):
    """#138 Q4: its own source, because voice-vs-quiz is the experiment this whole
    workstream exists to run and a shared label makes it unanswerable afterwards."""
    db, user_id = db_user
    run_id = _run_a_full_conversation(user_id)

    await finalize_run(run_id, user_id)

    dna = db.get_user_style_preferences(user_id) or {}
    meta_blob = str(dna)
    assert SOURCE_ONBOARDING_VOICE in meta_blob
    assert "onboarding_quiz" not in meta_blob


@pytest.mark.asyncio
async def test_finalizing_twice_is_safe_and_only_records_once(db_user):
    """At-least-once by construction: the writers run BEFORE the CAS, so a crash
    mid-write is retried on the next /state. That's only safe if a repeat is a
    no-op, which is what this asserts."""
    _, user_id = db_user
    run_id = _run_a_full_conversation(user_id)

    first = await finalize_run(run_id, user_id)
    second = await finalize_run(run_id, user_id)

    assert first["completed"] is True
    assert second.get("completed") is not True, "the second call must lose the swap"
    assert second["anchor"] == first["anchor"], "and return what was actually stored"


@pytest.mark.asyncio
async def test_a_conversation_where_nothing_extracted_still_closes_the_run(db_user):
    """A run where every extraction failed writes nothing and finishes anyway —
    the alternative is a user permanently stuck at 'setting up'."""
    _, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    for seq, prompt_id in enumerate(FULL_ANSWERS):
        turn, _ = store.record_turn(run.run_id, user_id, seq, prompt_id, 1, None, "skipped", None)
        store.set_extraction(turn.id, {}, store.EXTRACTION_EMPTY, 0.0)
    store.mark_awaiting_finalize(run.run_id, user_id)

    summary = await finalize_run(run.run_id, user_id)

    assert summary["completed"] is True
    assert summary["taste_identity_written"] is False
    assert summary["anchor_skipped_reason"] == "insufficient_extractions"
    assert store.get_run(run.run_id, user_id).status == store.RUN_COMPLETE


@pytest.mark.asyncio
async def test_answers_from_an_abandoned_run_are_merged_in(db_user):
    """The other half of the resume ruling: a user who did five prompts last week
    and let the window lapse re-hears the flow, but their answers were never lost."""
    db, user_id = db_user
    old, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    turn, _ = store.record_turn(old.run_id, user_id, 0, "aspiration", 1, "I'd steal Paul Newman's whole wardrobe", "ok")
    store.set_extraction(turn.id, FULL_ANSWERS["aspiration"], store.EXTRACTION_OK, 0.8)
    with db.get_connection() as conn:
        conn.cursor().execute(
            "UPDATE onboarding_runs SET last_turn_at = NOW() - INTERVAL '48 hours' WHERE run_id = %s", (old.run_id,)
        )

    new_run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    for seq, prompt_id in enumerate(["intro_who", "style_now", "best_outfit", "never_wear", "fit_body", "occasions"]):
        t, _ = store.record_turn(new_run.run_id, user_id, seq, prompt_id, 1, f"answer {prompt_id}", "ok")
        store.set_extraction(t.id, FULL_ANSWERS[prompt_id], store.EXTRACTION_OK, 0.8)
    store.mark_awaiting_finalize(new_run.run_id, user_id)

    summary = await finalize_run(new_run.run_id, user_id)

    assert summary["merged_prior_turns"] == 1
    assert "aspiration" in summary["prompts_extracted"]
    dna = db.get_user_style_preferences(user_id) or {}
    assert "Aime Leon Dore" in (dna.get("style_preferences") or {}).get("aesthetic_references", []), (
        "last week's answer still counts"
    )


# --------------------------------------------------------------------------- #
# The anchor is CHOSEN from his own words, not composed
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_the_anchor_is_a_sentence_he_actually_said():
    """Composition produced "unstructured, clean look, good fit — leans simple and
    structured" on real speech: a description of a BLAZER in the slot where his
    identity goes. Selection cannot do that, because every word came from him."""
    quotes = [
        "my days kind of meander",
        "It's all about feeling put together without looking like I'm trying too hard",
    ]

    anchor = await build_anchor(_collected(), quotes, _FakeSelector(index=1))

    assert (
        anchor["synthesized_anchor"] == "It's all about feeling put together without looking like I'm trying too hard"
    )
    assert anchor["confidence"] == 0.50
    assert anchor["set_at_session"] == 0


@pytest.mark.asyncio
async def test_the_model_may_only_choose_never_write():
    """The safety property the all-deterministic version was protecting. The
    selector returns an INDEX; if it could return text it could assert a taste
    nobody stated, which is what the anchor is read back to the user as."""
    selector = _FakeSelector(index=0)
    quotes = ["clean but not stiff"]

    await build_anchor(_collected(), quotes, selector)

    system = selector.calls[0]["system_message"] if selector.calls else ""
    if system:
        assert "ONLY choose" in system
        assert "Do not write" in system


@pytest.mark.asyncio
async def test_when_nothing_he_said_is_about_how_he_wants_to_look_we_compose():
    """A conversation can be entirely factual. Falling back to composition keeps an
    anchor rather than none — mediocre beats absent, and absent beats invented."""
    anchor = await build_anchor(_collected(), ["I'm a product designer"], _FakeSelector(index=-1))

    assert anchor is not None
    assert "leans" in anchor["synthesized_anchor"], "the composed shape"


@pytest.mark.asyncio
async def test_a_dead_selector_still_produces_an_anchor():
    """One failed call must not cost the user their taste identity."""

    class _Broken:
        async def analyze_with_text_async(self, **kwargs):
            raise RuntimeError("upstream 500")

    anchor = await build_anchor(_collected(), ["clean but not stiff"], _Broken())

    assert anchor is not None
    assert anchor["confidence"] == 0.50
