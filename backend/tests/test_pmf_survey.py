"""`/pmf` — the Sean Ellis question, and the rules that make its answer readable.

WHAT ACTUALLY NEEDS PROVING HERE is not that a row can be written. It is:

  - ONE POST carries both fields. An earlier design wrote the row on the three-way
    answer and sent the free text as a second call, where `ON CONFLICT DO NOTHING`
    swallowed it in silence. At this cohort size one sentence of "what would you use
    instead" outweighs the whole tally, so a test guards the shape.
  - ONCE PER USER is enforced by the database, not the client. A reinstall clears local
    storage; the UNIQUE constraint is the only thing that actually holds.
  - ELIGIBILITY is computed server-side from session_activity + users.created_at, which
    is what migration 071 made possible.

Runs against the REAL database, per backend/CLAUDE.md. Each test owns a throwaway user.

Run:  cd backend && .venv311/bin/python -m pytest tests/test_pmf_survey.py -q
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from api.routes.pmf import PmfSubmission, _eligibility, _insert_response
from services.observability import session_activity
from services.storage.closet_db import ClosetDatabase


@pytest.fixture()
def db() -> ClosetDatabase:
    return ClosetDatabase()


@pytest.fixture()
def user_id(db: ClosetDatabase):
    uid = db.create_user("pmf survey probe")
    try:
        yield uid
    finally:
        with db.get_connection() as conn:
            conn.cursor().execute("DELETE FROM users WHERE user_id = %s", (uid,))


def _row(db: ClosetDatabase, user_id: str):
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM pmf_survey WHERE user_id = %s", (user_id,))
        return cursor.fetchone()


def _age_account(db: ClosetDatabase, user_id: str, days: int) -> None:
    with db.get_connection() as conn:
        conn.cursor().execute(
            "UPDATE users SET created_at = NOW() - (%s * INTERVAL '1 day') WHERE user_id = %s",
            (days, user_id),
        )


def _sessions(db: ClosetDatabase, user_id: str, n: int) -> None:
    for _ in range(n):
        session_activity.upsert_turn(db, session_id=str(uuid.uuid4()), user_id=user_id, modality="voice", turn_count=1)


# ---------------------------------------------------------------------------
# Submission
# ---------------------------------------------------------------------------


def test_one_post_carries_the_answer_and_the_free_text(db, user_id):
    """THE regression this file exists for. Both fields land in a single write."""
    stored = _insert_response(
        user_id,
        PmfSubmission(disappointment_level="very", alternative_text="probably just ask a friend"),
    )
    assert stored is True
    row = _row(db, user_id)
    assert row["disappointment_level"] == "very"
    assert row["alternative_text"] == "probably just ask a friend"


def test_skipping_the_text_still_records_the_answer(db, user_id):
    """Skip sends the answer with a null. The row must still land — the three-way answer
    is the metric; the sentence is the bonus."""
    assert _insert_response(user_id, PmfSubmission(disappointment_level="somewhat")) is True
    row = _row(db, user_id)
    assert row["disappointment_level"] == "somewhat"
    assert row["alternative_text"] is None


def test_whitespace_only_text_is_recorded_as_no_answer(db, user_id):
    """An empty string would read as an answer in every query; NULL is how "skipped" is
    recorded, so the validator has to collapse the two."""
    _insert_response(user_id, PmfSubmission(disappointment_level="not", alternative_text="   \n  "))
    assert _row(db, user_id)["alternative_text"] is None


def test_a_second_submission_cannot_overwrite_the_first(db, user_id):
    """ONCE PER USER, enforced by UNIQUE(user_id) rather than by the client — a reinstall
    clears local storage and the phone would ask again."""
    _insert_response(user_id, PmfSubmission(disappointment_level="very", alternative_text="first"))
    stored_again = _insert_response(user_id, PmfSubmission(disappointment_level="not", alternative_text="second"))
    assert stored_again is False, "a repeat must not write"
    row = _row(db, user_id)
    assert (row["disappointment_level"], row["alternative_text"]) == ("very", "first")


@pytest.mark.parametrize("bad", ["", "VERY much", "disappointed", None])
def test_only_the_three_options_validate(bad):
    """The set is genuinely closed: a fourth option makes the result incomparable to every
    published Sean Ellis benchmark."""
    with pytest.raises(Exception):
        PmfSubmission(disappointment_level=bad)


def test_level_is_case_and_space_insensitive():
    assert PmfSubmission(disappointment_level="  Very  ").disappointment_level == "very"


def test_overlong_text_is_rejected():
    with pytest.raises(Exception):
        PmfSubmission(disappointment_level="very", alternative_text="x" * 1001)


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------


def test_a_new_user_with_no_sessions_is_not_asked(db, user_id):
    e = _eligibility(user_id)
    assert e == {"eligible": False, "answered": False, "sessions": 0}


def test_five_sessions_makes_a_user_eligible(db, user_id):
    _sessions(db, user_id, 4)
    assert _eligibility(user_id)["eligible"] is False, "four is not five"
    _sessions(db, user_id, 1)
    e = _eligibility(user_id)
    assert e["eligible"] is True and e["sessions"] == 5


def test_day_fourteen_makes_a_light_user_eligible(db, user_id):
    """The 'whichever comes first' arm. A user with one session at day 14 has an opinion
    worth recording, and is exactly the population a session threshold alone would miss."""
    _sessions(db, user_id, 1)
    assert _eligibility(user_id)["eligible"] is False
    _age_account(db, user_id, 14)
    assert _eligibility(user_id)["eligible"] is True


def test_answering_ends_eligibility_permanently(db, user_id):
    """Answered wins over both arms. Asked once, for the life of the account."""
    _sessions(db, user_id, 9)
    _age_account(db, user_id, 60)
    assert _eligibility(user_id)["eligible"] is True

    _insert_response(user_id, PmfSubmission(disappointment_level="very"))
    e = _eligibility(user_id)
    assert e["eligible"] is False and e["answered"] is True


def test_eligibility_failure_degrades_to_not_asking(monkeypatch):
    """The survey is once per user, so a false 'eligible' spends the only chance we get.
    A failed read must therefore fall to False, not to True."""
    from api.routes import pmf

    async def _run():
        def _boom(_uid):
            raise RuntimeError("db down")

        monkeypatch.setattr(pmf, "_eligibility", _boom)
        return await pmf.get_eligibility(current_user={"user_id": str(uuid.uuid4())})

    result = asyncio.run(_run())
    assert result["data"]["eligible"] is False


# ---------------------------------------------------------------------------
# The contract between the two halves of this change.
#
# The backend tests above call the handler's helpers directly, which proves the
# storage rules and proves nothing about whether the PHONE can talk to it. These
# go through the real ASGI app with the exact body pmf.service.ts builds, so a
# rename on either side fails here rather than in TestFlight.
# ---------------------------------------------------------------------------


def _client_and_auth(user_id: str):
    from fastapi.testclient import TestClient

    from api.auth import create_access_token
    from api.main import app

    return TestClient(app), {"Authorization": f"Bearer {create_access_token(user_id, 'pmf@example.com')}"}


def test_the_body_the_frontend_sends_is_accepted(db, user_id):
    """Field-for-field what submitPmfSurvey() posts: snake_case keys, and null rather
    than "" for a skipped sentence (an empty string would read as an answer in every
    query the backend runs)."""
    client, headers = _client_and_auth(user_id)
    with client as c:
        r = c.post(
            "/pmf",
            headers=headers,
            json={"disappointment_level": "very", "alternative_text": "probably ask a friend"},
        )
    assert r.status_code == 200
    assert r.json()["success"] is True
    assert r.json()["data"]["stored"] is True

    row = _row(db, user_id)
    assert row["alternative_text"] == "probably ask a friend", "the free text did not survive the round trip"


def test_a_skipped_sentence_posts_null_and_still_records(db, user_id):
    """What the Skip button sends. The three-way answer is the metric and must land."""
    client, headers = _client_and_auth(user_id)
    with client as c:
        r = c.post("/pmf", headers=headers, json={"disappointment_level": "not", "alternative_text": None})
    assert r.status_code == 200
    assert _row(db, user_id)["disappointment_level"] == "not"


def test_eligibility_returns_the_shape_the_hook_reads(db, user_id):
    """usePmfSurvey reads `res.eligible` off the unwrapped envelope. All three keys are
    part of the contract — `answered` and `sessions` are what make a surprising
    `eligible: false` diagnosable without a database session."""
    client, headers = _client_and_auth(user_id)
    with client as c:
        r = c.get("/pmf/eligibility", headers=headers)
    assert r.status_code == 200
    data = r.json()["data"]
    assert set(data) == {"eligible", "answered", "sessions"}
    assert isinstance(data["eligible"], bool)


def test_a_repeat_submit_is_a_200_not_an_error(db, user_id):
    """The client has already stopped showing the survey locally; a 4xx would make it
    retry something correctly finished. `stored` carries the fact, for anyone counting."""
    client, headers = _client_and_auth(user_id)
    with client as c:
        first = c.post("/pmf", headers=headers, json={"disappointment_level": "very"})
        second = c.post("/pmf", headers=headers, json={"disappointment_level": "not"})
    assert first.json()["data"]["stored"] is True
    assert second.status_code == 200 and second.json()["data"]["stored"] is False
    assert _row(db, user_id)["disappointment_level"] == "very"


def test_the_endpoint_requires_auth(db, user_id):
    client, _ = _client_and_auth(user_id)
    with client as c:
        assert c.get("/pmf/eligibility").status_code in (401, 403)
        assert c.post("/pmf", json={"disappointment_level": "very"}).status_code in (401, 403)
