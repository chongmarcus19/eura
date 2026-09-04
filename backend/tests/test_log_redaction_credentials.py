"""Credentials must not survive into a log line — audit K2 and K3.

`api/log_redaction.py` shipped for audit F5 (bearer tokens written to the uvicorn
access log via `?token=`) and had NO test. Two holes were found in it later:

  K2  The sidecar URL carries `voice_ticket=` alongside `token=`. The filter matched
      the JWT and not the ticket sitting next to it, so every connect logged a live
      30-minute session credential in the clear.

  K3  The filter rewrites `record.msg` and never `record.exc_info`. The traceback is
      rendered afterwards by the FORMATTER, so `exc_info=True` wrote a redacted
      message followed by an unredacted traceback whose last line is the exception's
      own str() — and `requests` puts the full request URL in an HTTPError message.

Both are regression tests: each one FAILS against the pre-fix module.
"""

import io
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.log_redaction import (
    RedactingFormatter,
    before_send,
    install,
    redact,
    scrub_event,
)

# Distinctive sentinels — a substring check for these is unambiguous.
TICKET = "VTicketAAAA1111BBBB2222CCCC3333DDDD4444EEEE"
JWT = "eyJhbGciOiJIUzI1NiJ9.PAYLOADAAAA1111.SIGNATUREBBBB2222"
SERPAPI_KEY = "SerpKeyAAAA1111BBBB2222CCCC3333DDDD4444EEEE5555FFFF6666"
SERPAPI_URL = f"https://serpapi.com/search?q=navy+blazer&api_key={SERPAPI_KEY}&num=10"


@pytest.fixture
def isolated_root():
    """install() mutates global logging state. Save and restore it."""
    root = logging.getLogger()
    saved_handlers, saved_filters, saved_level = root.handlers[:], root.filters[:], root.level

    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    root.handlers = [handler]
    root.filters = []
    root.setLevel(logging.INFO)

    yield buf

    root.handlers, root.filters = saved_handlers, saved_filters
    root.setLevel(saved_level)


# ---------------------------------------------------------------------------
# K2 — voice_ticket
# ---------------------------------------------------------------------------


def test_a_voice_ticket_is_redacted_out_of_a_sidecar_access_line():
    """The line uvicorn writes on every sidecar connect. Pre-fix this leaked."""
    line = f'INFO: 100.64.0.7:27436 - "WebSocket /ws/2b59fcd9?voice_ticket={TICKET}&token={JWT}" [accepted]'
    out = redact(line)
    assert TICKET not in out
    assert "voice_ticket=<redacted>" in out


def test_the_jwt_beside_the_ticket_is_still_redacted():
    """K2's fix must not regress F5's. Both credentials, one line, both gone."""
    line = f'INFO: - "WebSocket /ws/abc?voice_ticket={TICKET}&token={JWT}" [accepted]'
    out = redact(line)
    assert TICKET not in out
    assert JWT not in out


def test_a_ticket_alone_on_the_line_is_redacted():
    """No trailing `&token=` to anchor against — the ticket is the last param."""
    out = redact(f'INFO: - "WebSocket /ws/abc?voice_ticket={TICKET}" [accepted]')
    assert TICKET not in out


def test_a_ticket_on_the_clm_door_is_redacted():
    out = redact(f'INFO: - "POST /chat/completions?voice_ticket={TICKET} HTTP/1.1" 200')
    assert TICKET not in out


def test_the_surrounding_line_survives_redaction():
    """A filter that ate the status code would break log triage."""
    out = redact(f'INFO: 1.2.3.4:5 - "WebSocket /ws/abc?voice_ticket={TICKET}" [accepted]')
    assert "[accepted]" in out and "/ws/abc" in out and "1.2.3.4:5" in out


@pytest.mark.parametrize(
    "line,secret",
    [
        (f"?token={JWT}", JWT),
        (f"?api_key={SERPAPI_KEY}", SERPAPI_KEY),
        (f"?access_token={JWT}", JWT),
        (f"?clm_key={JWT}", JWT),
        (f"Authorization: Bearer {JWT}", JWT),
    ],
)
def test_the_pre_existing_patterns_still_hold(line, secret):
    """F5's coverage, pinned for the first time."""
    assert secret not in redact(line)


# ---------------------------------------------------------------------------
# K3 — the traceback
# ---------------------------------------------------------------------------


def test_a_credential_in_a_traceback_is_redacted(isolated_root):
    """THE K3 regression test.

    Pre-fix: the message redacted, the traceback line under it leaking the key in
    full. The filter alone cannot pass this — it never sees record.exc_info.
    """
    install()
    log = logging.getLogger("services.mart.search_service")
    try:
        raise RuntimeError(f"429 Client Error: Too Many Requests for url: {SERPAPI_URL}")
    except RuntimeError as e:
        log.error(f"Unhandled exception: {e}", exc_info=True)

    out = isolated_root.getvalue()
    assert "Traceback" in out, "the test did not actually emit a traceback"
    assert SERPAPI_KEY not in out
    assert "api_key=<redacted>" in out


def test_the_message_is_still_redacted_without_exc_info(isolated_root):
    install()
    logging.getLogger("services.mart.search_service").error(f"shop_search_empty url={SERPAPI_URL}")
    out = isolated_root.getvalue()
    assert SERPAPI_KEY not in out


def test_install_is_idempotent(isolated_root):
    """main.py calls install() twice — at import and again at startup."""
    install()
    install()
    install()

    root = logging.getLogger()
    handler = root.handlers[0]
    assert isinstance(handler.formatter, RedactingFormatter)
    assert not isinstance(handler.formatter.inner, RedactingFormatter), "formatter was double-wrapped"
    assert sum(1 for f in root.filters if type(f).__name__ == "RedactSecretsFilter") == 1


def test_the_wrapped_formatter_keeps_its_own_output_format(isolated_root):
    """Wrap, don't replace — uvicorn's access format is the line that matters most."""
    install()
    logging.getLogger("uvicorn.access").error("plain line, no credentials")
    out = isolated_root.getvalue()
    assert out.startswith("ERROR "), f"the original '%(levelname)s %(message)s' format was lost: {out!r}"


def test_a_formatter_that_raises_does_not_take_logging_down():
    """Fails open, the module's stated contract."""

    class Exploding(logging.Formatter):
        def format(self, record):
            raise ValueError("boom")

    wrapped = RedactingFormatter(Exploding())
    record = logging.LogRecord("t", logging.ERROR, __file__, 1, "msg", None, None)
    with pytest.raises(ValueError):
        # The inner formatter's failure is the caller's problem; what must NOT happen
        # is redact() masking it into something unrecognisable.
        wrapped.format(record)


# ---------------------------------------------------------------------------
# K3 — the Sentry half
# ---------------------------------------------------------------------------


def test_scrub_event_redacts_an_exception_value():
    """Sentry builds this field from record.exc_info, which no formatter ever sees."""
    event = {
        "exception": {"values": [{"type": "HTTPError", "value": f"429 for url: {SERPAPI_URL}"}]},
    }
    out = scrub_event(event)
    assert SERPAPI_KEY not in str(out)


def test_scrub_event_reaches_breadcrumbs_and_request_urls():
    event = {
        "request": {"url": f"https://api.eura.style/ws/abc?voice_ticket={TICKET}"},
        "breadcrumbs": {"values": [{"message": f"connecting ?token={JWT}"}]},
    }
    out = str(scrub_event(event))
    assert TICKET not in out and JWT not in out


def test_scrub_event_preserves_structure_and_non_strings():
    event = {"level": "error", "timestamp": 1234.5, "tags": {"env": "production"}, "ok": True}
    assert scrub_event(event) == event


def test_before_send_never_drops_an_event():
    event = {"exception": {"values": [{"value": f"url: {SERPAPI_URL}"}]}}
    out = before_send(event, None)
    assert isinstance(out, dict)
    assert SERPAPI_KEY not in str(out)


def test_before_send_fails_open_on_a_bad_payload():
    """A scrubbing bug must not silence error reporting."""

    class Hostile(dict):
        def items(self):
            raise RuntimeError("boom")

    event = Hostile(a=1)
    assert before_send(event, None) is event
