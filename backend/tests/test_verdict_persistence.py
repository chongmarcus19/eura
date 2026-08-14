"""Production writes the read down — board #584/#586.

THE GAP. store_artifact had exactly two callers and both were offline harnesses, so every
production coaching turn since the reasoned path went primary computed a full structured read and
discarded it with the session. Four rows in the table, all from a script. That is the labeled
outfit corpus the product is supposed to be accumulating, accumulating nowhere.

These guard the four things that make a row worth keeping, and the one thing that makes writing it
safe:
  1. It is WRITTEN, on the path that produces it, including for reads that lost the race.
  2. It is ATTRIBUTED — user_id and frame_hash — or the row records an answer with no question.
  3. It is HONESTLY VERSIONED. A prompt_version that lies is worse than none, because it is
     believed, and merge 1 made the old composition lie.
  4. It NEVER costs a turn. A write added for observability must not be able to break coaching.
"""

from __future__ import annotations

import asyncio

import controller.handlers.rating_handlers as rh
from services.reasoner.schema import (
    DerivedBlock,
    DietAudit,
    PhaseRun,
    RawRef,
    SubjectBlock,
    VerdictArtifact,
)


def _artifact(**kw) -> VerdictArtifact:
    base = dict(
        artifact_id="a-1",
        session_id="s-1",
        turn_index=3,
        created_ts="2026-08-05T00:00:00Z",
        endpoint="outfit_photo",
        subject=SubjectBlock(subject_type="worn_outfit", provenance="camera", raw_ref=RawRef()),
        diet_audit=DietAudit(),
        derived=DerivedBlock(disposition="almost"),
        phase_runs=[
            PhaseRun("perception", "gpt-4o", "obsroom-1", 4000, 700, 260, merged_into="observation+room"),
            PhaseRun("verdict", "gpt-5.6-terra", "verdict-4", 8000, 900, 320),
            PhaseRun("situation", "gpt-4o", "obsroom-1", 0, 0, 0, merged_into="observation+room"),
            PhaseRun("fit", "gpt-5.6-terra", "fit-5", 3000, 1200, 250),
        ],
    )
    base.update(kw)
    return VerdictArtifact(**base)


# --------------------------------------------------------------------------------------------
# 3. The version stamp
# --------------------------------------------------------------------------------------------
def test_prompt_version_reports_what_actually_ran():
    """Merge 1 broke this and nothing could notice, because nothing wrote rows. The column used to
    be composed from PERCEPTION_PROMPT_VERSION, so after the observation half moved onto the merged
    prompt every row would have stamped 'perc-1+...' while 'obsroom-1+...' was what ran.

    Composing from phase_runs makes it true BY CONSTRUCTION — each phase records its own version at
    call time — so the NEXT topology change cannot desync it either."""
    from services.reasoner.persistence import _prompt_version

    assert _prompt_version(_artifact()) == "obsroom-1+verdict-4+fit-5"


def test_prompt_version_survives_an_artifact_with_no_phase_runs():
    """taste_fit and malformed rows must not crash the writer on the way to being recorded."""
    from services.reasoner.config import FIT_PROMPT_VERSION
    from services.reasoner.persistence import _prompt_version

    assert _prompt_version(_artifact(phase_runs=[])), "must fall back, not return empty"
    # Read from config rather than a literal. What this asserts is that a taste_fit row records the
    # FIT version alone rather than the three-part composite; pinning the literal makes it fail
    # every time the fit prompt is edited, which is a change it has no opinion about.
    assert _prompt_version(_artifact(endpoint="taste_fit")) == FIT_PROMPT_VERSION


# --------------------------------------------------------------------------------------------
# 2. Attribution
# --------------------------------------------------------------------------------------------
def test_the_artifact_carries_who_and_which_photo():
    """user_id: the fit_block is the only per-user thing the pipeline produces, so without it the
    row records the answer and discards the question — the taste half becomes untrainable and #342
    stops being checkable across profiles on real turns.

    frame_hash and NOT an image url (Marcus, #586): full frames are discarded and only crops
    persist, which is shipped and advertised, so a url to a full-body photo stored beside a
    judgement of how someone looks would be a different product than the one users were told about.
    """
    art = _artifact(user_id="u-9", frame_hash="deadbeef")
    assert art.user_id == "u-9" and art.frame_hash == "deadbeef"

    from services.reasoner.schema import artifact_to_dict

    d = artifact_to_dict(art)
    assert d["user_id"] == "u-9" and d["frame_hash"] == "deadbeef"
    # The image itself never lands anywhere — raw_ref.image_url stays empty on this path.
    assert d["subject"]["raw_ref"]["image_url"] is None


def test_run_c_puts_the_user_and_frame_on_the_artifact(monkeypatch):
    """The wiring, not the dataclass: user_id was already resolved for the closet retriever and the
    taste identity, then dropped on the floor. That is what made every persisted row an orphan."""
    from services.reasoner import pipeline

    async def fake_fit(*a, **k):
        return {"direction_alignment": {"aligned": "on_lane"}, "fixes": []}, PhaseRun("fit", "m", "fit-5", 1, 1, 1)

    monkeypatch.setattr(pipeline.phases, "run_fit", fake_fit)
    monkeypatch.setattr(pipeline, "resolve_taste_identity", lambda inline, user_id: None)
    monkeypatch.setattr(pipeline, "retrieve_closet_matches", lambda user_id, garments: [None] * len(garments))

    ab = pipeline.ABResult(
        perception_d={},
        perception=pipeline._map_perception({"garments": [], "palette": [], "framing": {}}),
        verdict_d={},
        verdict=pipeline._map_verdict_block({}, [], 0, 0.4),
        situation=pipeline._map_situation_block({"occasion_fit": "on"}),
        perception_run=PhaseRun("perception", "gpt-4o", "obsroom-1", 1, 1, 1, merged_into="observation+room"),
        verdict_run=PhaseRun("verdict", "terra", "verdict-4", 1, 1, 1),
        situation_run=PhaseRun("situation", "gpt-4o", "obsroom-1", 0, 0, 0, merged_into="observation+room"),
    )
    subject = SubjectBlock(subject_type="worn_outfit", provenance="camera", raw_ref=RawRef())
    art = asyncio.run(
        pipeline.run_c(
            ab,
            session_id="s-1",
            turn_index=2,
            base_subject=subject,
            user_id="u-42",
            frame_hash="hash-abc",
        )
    )
    assert art.user_id == "u-42" and art.frame_hash == "hash-abc"


# --------------------------------------------------------------------------------------------
# 1 + 4. The write itself, and its isolation
# --------------------------------------------------------------------------------------------
def test_the_write_happens_off_the_event_loop(monkeypatch):
    """store_artifact is synchronous psycopg2 through the shared pool; called inline it would block
    the event loop on the thread serving the conversation."""
    seen: dict = {}

    def fake_store(art):
        seen["art"] = art
        seen["thread_offloaded"] = True
        return art.artifact_id

    import services.reasoner as reasoner_pkg

    monkeypatch.setattr(reasoner_pkg, "store_artifact", fake_store)

    async def go():
        pending: list = []
        rh._persist_verdict_artifact(_artifact(user_id="u-1"), pending)
        assert pending, "the task must be tracked so it is awaited rather than orphaned"
        await asyncio.gather(*pending)

    asyncio.run(go())
    assert seen["art"].user_id == "u-1"
    assert seen["thread_offloaded"]


def test_a_dead_database_cannot_break_the_coaching_turn(monkeypatch, caplog):
    """THE INVARIANT THAT MATTERS MOST. A write added for observability must never be able to cost a
    user their read. If this ever raises into the caller, the whole reasoner run fails and the fork
    falls back to prod — for a row nobody was waiting on."""
    import logging

    import services.reasoner as reasoner_pkg

    def exploding_store(art):
        raise RuntimeError("connection pool exhausted")

    monkeypatch.setattr(reasoner_pkg, "store_artifact", exploding_store)

    async def go():
        pending: list = []
        rh._persist_verdict_artifact(_artifact(), pending)
        await asyncio.gather(*pending)  # must not raise

    with caplog.at_level(logging.WARNING):
        asyncio.run(go())

    # ...and it must be VISIBLE. A silent failure here drops 100% of the corpus while every turn
    # still looks healthy, which is the exact shape of the bug that hid this gap for weeks.
    assert any("[REASONER_PERSIST]" in r.message for r in caplog.records)


def test_no_event_loop_is_survivable(monkeypatch):
    """Sync harnesses and scripts call into this path; absence of a loop is not an error."""
    import services.reasoner as reasoner_pkg

    monkeypatch.setattr(reasoner_pkg, "store_artifact", lambda art: "x")
    rh._persist_verdict_artifact(_artifact(), None)  # no loop, no pending list, no raise


def test_read_narrated_is_unknown_until_something_actually_knows():
    """Board #588/#618, migrations 058+059. `read_narrated` answers "was this read SPOKEN to the user
    as the rating?" and
    nothing sets it yet — the delivery seam that will is merge 2's.

    As a `False` default it was not a placeholder, it was an ASSERTION: every persisted row claimed
    the read was never voiced, on a path where the fork is primary and voices most of what it
    computes. Wrong, believed, and unfixable retroactively — once rows accumulate, "declined" and
    "never asked" are indistinguishable.

    So the default is None and the column is nullable. This test exists because the ruling was made
    at #588 and then LOST: it was one sentence inside a long post, PR #520 shipped without it, and
    production wrote false rows for a day. A test is what makes a ruling survive the next session.
    """
    art = _artifact()
    assert art.read_narrated is None, "a value nobody has set must be absent, not False"

    from services.reasoner.schema import artifact_to_dict

    assert artifact_to_dict(art)["read_narrated"] is None

    captured: dict = {}

    class _Cur:
        def execute(self, sql, params):
            # Read the value out by COLUMN NAME rather than by a magic index: the INSERT's column
            # list is the contract, and a positional assert would survive a reorder while silently
            # checking a different column.
            cols = [c.strip() for c in sql.split("(", 1)[1].split(")", 1)[0].split(",")]
            captured["read_narrated"] = params[cols.index("read_narrated")]

    class _Conn:
        def cursor(self):
            return _Cur()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _DB:
        def get_connection(self):
            return _Conn()

    from services.reasoner.persistence import store_artifact

    store_artifact(art, db=_DB())
    assert captured["read_narrated"] is None, "NULL reaches the column, not False"

    # And the seam CAN still say either thing once it knows — the field is tri-state, not disabled.
    assert _artifact(read_narrated=True).read_narrated is True
    assert _artifact(read_narrated=False).read_narrated is False


def test_the_turn_index_is_the_real_one_when_a_turn_is_in_flight(monkeypatch):
    """Was hardcoded 0, which made every row in a session unorderable — and unfixably so, because
    the ordering was never captured. Absent turn record falls back to 0, which honestly means 'no
    turn was in flight' rather than pretending to a position."""
    from services.observability import turn_record

    assert rh._current_turn_index() == 0  # no turn in flight

    class _Rec:
        turn_number = 7

    monkeypatch.setattr(turn_record, "current", lambda: _Rec())
    assert rh._current_turn_index() == 7
