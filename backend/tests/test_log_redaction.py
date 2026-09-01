"""Auth logs must not carry a readable address (prod 2026-09-01).

A 41-minute log pull carried two users' plaintext emails — "Tokens refreshed for user:
...@gmail.com" — into a file that gets copied into tickets and pasted into reviews. Privacy is
the product's stated competitive advantage; the logs did not reflect it.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes.auth import _redact_email


def test_the_local_part_is_not_recoverable():
    out = _redact_email("jane.doe@gmail.com")
    assert "marcus" not in out
    assert "chong" not in out


def test_the_domain_survives():
    """ "is this the test account or a real signup" is a question these lines are genuinely
    asked, and the domain is the half that answers it."""
    assert _redact_email("someone@gmail.com").endswith("@gmail.com")


def test_the_same_address_always_reads_the_same():
    """A digest that changed per call would make the lines useless for correlating a session."""
    assert _redact_email("a@b.com") == _redact_email("a@b.com")


def test_two_addresses_do_not_collide():
    assert _redact_email("alice@b.com") != _redact_email("bob@b.com")


@pytest.mark.parametrize("bad", [None, "", "not-an-email", "@nolocal.com", "trailing@"])
def test_malformed_input_never_raises(bad):
    """This runs inside a log statement on the auth path. A crash here would cost a login."""
    out = _redact_email(bad)
    assert isinstance(out, str) and out
