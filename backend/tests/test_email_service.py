"""Email provider switch: SES when its keys are set, SendGrid otherwise, never raises.

What matters:
  1. With SES keys present every email goes through SES, From the eura.style sender,
     with Reply-To and both bodies; SendGrid isn't touched.
  2. A provider rejection is False, not an exception (mart publish rolls back on False).
  3. Password resets use the same path (they were a separate SendGrid copy before).

Offline: no provider is called for real.
Run:  cd backend && pytest tests/test_email_service.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

import services.email_service as email_service


class FakeSES:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def send_email(self, **request):
        if self.fail:
            raise RuntimeError("MessageRejected: Email address is not verified")
        self.calls.append(request)
        return {"MessageId": "x"}


@pytest.fixture
def ses(monkeypatch):
    fake = FakeSES()
    monkeypatch.setattr(email_service, "_ses_client", lambda: fake)
    monkeypatch.setattr(email_service, "_get_client", lambda: pytest.fail("SendGrid used while SES is configured"))
    return fake


def test_ses_sends_from_eura_style_with_reply_to_and_both_bodies(ses):
    assert email_service.send_email("a@example.com", "Subj", "<p>h</p>", "t", reply_to="eurastyleai@gmail.com")
    (req,) = ses.calls
    assert req["FromEmailAddress"] == email_service.SES_FROM_EMAIL
    assert "eura.style" in req["FromEmailAddress"]
    assert req["Destination"] == {"ToAddresses": ["a@example.com"]}
    assert req["ReplyToAddresses"] == ["eurastyleai@gmail.com"]
    body = req["Content"]["Simple"]["Body"]
    assert body["Html"]["Data"] == "<p>h</p>" and body["Text"]["Data"] == "t"


def test_ses_omits_reply_to_when_not_given(ses):
    assert email_service.send_email("a@example.com", "s", "<p>h</p>", "t")
    assert "ReplyToAddresses" not in ses.calls[0]


def test_ses_rejection_is_false_not_an_exception(monkeypatch):
    monkeypatch.setattr(email_service, "_ses_client", lambda: FakeSES(fail=True))
    assert email_service.send_email("a@example.com", "s", "<p>h</p>", "t") is False


def test_no_provider_is_false(monkeypatch):
    monkeypatch.setattr(email_service, "_ses_client", lambda: None)
    monkeypatch.setattr(email_service, "_get_client", lambda: None)
    assert email_service.send_email("a@example.com", "s", "<p>h</p>", "t") is False


def test_ses_client_needs_both_keys_and_ignores_standard_aws_vars(monkeypatch):
    monkeypatch.delenv("SES_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("SES_SECRET_ACCESS_KEY", raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAOTHER")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "other")
    assert email_service._ses_client() is None  # the generic AWS keys don't switch email on
    monkeypatch.setenv("SES_ACCESS_KEY_ID", "AKIASES")
    assert email_service._ses_client() is None
    monkeypatch.setenv("SES_SECRET_ACCESS_KEY", "secret")
    client = email_service._ses_client()
    assert client.meta.region_name == email_service.SES_REGION
    assert client._request_signer._credentials.access_key == "AKIASES"


def test_password_reset_goes_through_the_same_path(ses):
    assert email_service.send_password_reset_email("a@example.com", "tok123", "Sam")
    (req,) = ses.calls
    assert "tok123" in req["Content"]["Simple"]["Body"]["Text"]["Data"]
    assert "Reset" in req["Content"]["Simple"]["Subject"]["Data"]
