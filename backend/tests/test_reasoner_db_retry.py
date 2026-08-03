"""The reasoner's taste read survives a reaped connection (board #539/#540).

CD's first inspect_call of a session died on "server closed the connection unexpectedly"; the retry
worked. The reasoner is unusually exposed: it is the one caller that reaches the DB after ~40s of
pure LLM work, from an MCP server that can sit idle for many minutes between calls, so its pooled
connection is far likelier to have been reaped at the far end than on a normal request.

THE TEST THAT MATTERS MOST is the one asserting the retry does NOT weaken the fail-loud guard.
resolve_taste_identity raises when a user_id resolves to nothing (#356) precisely so a missing taste
cannot silently become a no-taste run. A blanket retry-on-Exception would have blurred a dead socket
with an empty result, which is a worse bug than the one being fixed.
"""

import sys
from pathlib import Path

import pytest
from psycopg2 import InterfaceError, OperationalError

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.reasoner import taste as taste_mod


class _DB:
    """Stand-in for ClosetDatabase. `script` is consumed one entry per call: an exception class is
    raised, anything else is returned."""

    script: list = []
    calls = 0

    def get_taste_identity(self, user_id):
        type(self).calls += 1
        item = type(self).script.pop(0)
        if isinstance(item, type) and issubclass(item, Exception):
            raise item("server closed the connection unexpectedly")
        return item


@pytest.fixture(autouse=True)
def _stub_db(monkeypatch):
    _DB.script, _DB.calls = [], 0
    import services.storage.closet_db as cdb

    monkeypatch.setattr(cdb, "ClosetDatabase", _DB)
    yield


@pytest.mark.parametrize("err", [OperationalError, InterfaceError])
def test_a_reaped_connection_is_retried_once_and_succeeds(err):
    _DB.script = [err, {"anchor": "old money"}]
    got = taste_mod.resolve_taste_identity(user_id="u1")
    assert got == {"anchor": "old money"}
    assert _DB.calls == 2, "should have retried exactly once"


def test_the_retry_is_bounded_at_one():
    """A dead pool must not become an unbounded retry loop on a live coaching path."""
    _DB.script = [OperationalError, OperationalError]
    with pytest.raises(taste_mod.TasteResolutionError):
        taste_mod.resolve_taste_identity(user_id="u1")
    assert _DB.calls == 2, "one attempt, one retry, then fail loud"


def test_an_empty_result_still_fails_loud_and_is_NOT_retried():
    """THE GUARD. #356: a user_id resolving to nothing MUST raise rather than quietly become a
    no-taste run. A missing row is not a transport failure and must not be retried into one — that
    would blur "this profile is unseeded" with "the socket died", and the first is the bug the
    fail-loud rule exists to surface."""
    _DB.script = [None]
    with pytest.raises(taste_mod.TasteResolutionError) as e:
        taste_mod.resolve_taste_identity(user_id="u1")
    assert "no taste_identity" in str(e.value)
    assert _DB.calls == 1, "an empty result must NOT be retried"


def test_a_non_transport_error_is_not_retried():
    """Only connection errors get a second chance. A programming error retried is just the same
    crash twice, one round-trip later."""
    _DB.script = [ValueError]
    with pytest.raises(taste_mod.TasteResolutionError):
        taste_mod.resolve_taste_identity(user_id="u1")
    assert _DB.calls == 1


def test_an_inline_profile_never_touches_the_db():
    """Precedence (#350) is unchanged by any of this."""
    assert taste_mod.resolve_taste_identity(inline={"anchor": "x"}, user_id="u1") == {"anchor": "x"}
    assert _DB.calls == 0


def test_the_retry_is_LOUD(caplog):
    """The objection to a retry is that it hides the problem, and that objection is correct about a
    SILENT one. Every recovery logs at WARNING with the error, so a transient that turns out not to
    be transient is visible in the logs instead of absorbed. Today the failure leaves no trace at
    all, which is why nobody can tell how often it happens.
    """
    import logging

    _DB.script = [OperationalError, {"anchor": "old money"}]
    with caplog.at_level(logging.WARNING):
        taste_mod.resolve_taste_identity(user_id="u1")
    hits = [r for r in caplog.records if "[REASONER_DB_RETRY]" in r.message]
    assert len(hits) == 1, "a silent retry is the band-aid; a logged one is a recovery"
    assert hits[0].levelno >= logging.WARNING
    assert "OperationalError" in hits[0].getMessage()


def test_a_healthy_read_logs_nothing(caplog):
    """No noise on the happy path — the log has to MEAN something when it appears."""
    import logging

    _DB.script = [{"anchor": "old money"}]
    with caplog.at_level(logging.WARNING):
        taste_mod.resolve_taste_identity(user_id="u1")
    assert not [r for r in caplog.records if "[REASONER_DB_RETRY]" in r.message]


def test_a_retry_that_succeeds_into_an_EMPTY_result_reports_the_seeding_problem(caplog):
    """THE SEAM between the two mechanisms, and the case most likely to mislead someone at 2am.

    First attempt dies on a dead socket; the retry works and finds NO taste_identity. Two different
    problems happened in one call. The error must name the SEEDING one — that is the actionable
    fact — while the transport blip stays in the log where it belongs. Reporting the connection
    error here would send someone to debug the pool when the profile was simply never seeded.
    """
    import logging

    _DB.script = [OperationalError, None]
    with caplog.at_level(logging.WARNING), pytest.raises(taste_mod.TasteResolutionError) as e:
        taste_mod.resolve_taste_identity(user_id="u1")
    assert "no taste_identity" in str(e.value), "must report the seeding problem, not the socket"
    assert "OperationalError" not in str(e.value)
    assert [r for r in caplog.records if "[REASONER_DB_RETRY]" in r.message], "...but the blip is still logged"
    assert _DB.calls == 2


def test_the_second_failure_preserves_the_original_error_as_the_cause():
    """When both attempts die, the raised TasteResolutionError must carry the psycopg2 error as
    __cause__ — otherwise the traceback stops at our wrapper and the next person debugging this has
    strictly less information than we did tonight."""
    _DB.script = [OperationalError, OperationalError]
    with pytest.raises(taste_mod.TasteResolutionError) as e:
        taste_mod.resolve_taste_identity(user_id="u1")
    assert isinstance(e.value.__cause__, OperationalError)
    assert "server closed the connection" in str(e.value)


def test_the_no_user_id_paths_never_reach_the_db(monkeypatch):
    """#350 precedence 3 and 4 are untouched by this change: with no inline profile and no user_id,
    resolution falls to the env var and then to None — a DELIBERATE no-taste run. Neither path may
    acquire a connection, so a dead pool cannot break them."""
    monkeypatch.setenv("VISUAL_QA_TASTE_JSON", '{"anchor": "qa taste"}')
    assert taste_mod.resolve_taste_identity() == {"anchor": "qa taste"}
    assert _DB.calls == 0

    monkeypatch.delenv("VISUAL_QA_TASTE_JSON", raising=False)
    assert taste_mod.resolve_taste_identity() is None
    assert _DB.calls == 0
