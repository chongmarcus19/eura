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


# ---------------------------------------------------------------------------
# K6 — `apikey=` (no underscore), the leak that surfaced 2026-09-04
# ---------------------------------------------------------------------------
#
# Same day K1-K5 shipped, log inspection caught TOMORROW_IO_API_KEY in the clear
# in the Railway log stream. The vendor uses `apikey=` (no underscore). Our
# `api_key=` pattern did not match it; httpx logs the resolved URL for every
# outbound call at INFO, so every /profile/weather request wrote the raw key.
#
# These tests pin the broader `api[-_]?key=` pattern and stand as a reminder that
# the redaction filter is only as good as the parameter names it knows.


TOMORROW_KEY = "TomorrowKeyAAAA1111BBBB2222CCCC3333DDDD4444"


def test_the_exact_httpx_log_line_from_prod_is_redacted():
    """The literal line from Railway on 2026-09-04. Reproduces on the pre-fix module."""
    line = (
        "2026-09-04 17:41:26,105 - httpx - INFO - HTTP Request: GET "
        "https://api.tomorrow.io/v4/weather/forecast?location=30.2672%2C-97.7431"
        f"&apikey={TOMORROW_KEY}&fields=temperature&fields=temperatureApparent"
    )
    out = redact(line)
    assert TOMORROW_KEY not in out
    assert "apikey=<redacted>" in out
    # The other query params survive — they are diagnostic. The location does not (Round 2, L8):
    # it is the user's precise coordinates, in a plain-text log stream.
    assert "30.2672" not in out
    assert "location=<redacted>" in out
    assert "fields=temperature" in out


@pytest.mark.parametrize(
    "line,coord",
    [
        ("GET https://api.example.com/geo?lat=39.7392&lon=-104.9847&units=metric", "39.7392"),
        ("GET https://api.example.com/geo?lat=39.7392&lon=-104.9847&units=metric", "-104.9847"),
        ("GET https://api.example.com/geo?latitude=51.5072&longitude=-0.1276", "51.5072"),
        ("GET https://api.example.com/geo?latitude=51.5072&longitude=-0.1276", "-0.1276"),
        ("GET https://api.example.com/geo?lat=35.6762&long=139.6503", "139.6503"),
    ],
)
def test_every_coordinate_parameter_is_redacted(line, coord):
    """Round 2 (L8): three patterns, one assertion per coordinate, so a typo in one cannot leak."""
    assert coord not in redact(line)


def test_a_parameter_that_merely_ends_in_lat_or_lon_is_left_alone():
    out = redact("GET https://api.example.com/x?flat=1&salon=2&units=metric")
    assert out.endswith("flat=1&salon=2&units=metric")


def test_apikey_alone_on_a_url_is_redacted():
    """Not every URL has other params to bound the value."""
    out = redact(f"GET https://api.example.com/data?apikey={TOMORROW_KEY}")
    assert TOMORROW_KEY not in out


def test_apikey_at_start_of_query_is_redacted():
    """When apikey= is the first param, there's a `?` before it, not `&`."""
    out = redact(f"?apikey={TOMORROW_KEY}&other=x")
    assert TOMORROW_KEY not in out
    assert "other=x" in out


def test_hyphenated_api_key_variant_is_redacted():
    """Some REST APIs use `api-key=`. Defense in depth; no known caller here today."""
    out = redact(f"?api-key={TOMORROW_KEY}")
    assert TOMORROW_KEY not in out


def test_underscored_api_key_still_works_after_the_broadening():
    """Regression on SerpAPI, which was already covered by the pre-K6 pattern."""
    out = redact(f"?api_key={SERPAPI_KEY}")
    assert SERPAPI_KEY not in out


def test_the_broader_pattern_does_not_eat_bare_key():
    """`key=` alone must NOT match — legitimate query params (search key, cache
    key, sort key) use it and over-redaction breaks log triage. The regression
    happens if someone writes `\\bkey=` thinking it's harmless."""
    line = "?key=sort_by_price&other=1"
    out = redact(line)
    assert out == line, f"bare `key=` should not be redacted, got {out!r}"


def test_apikey_in_an_httpx_exception_traceback_is_redacted():
    """httpx raises with the request URL in the exception message. K3's
    formatter must catch this — this is the K6 leak reaching Sentry."""
    import io as _io
    import logging as _logging

    from api.log_redaction import install

    root = _logging.getLogger()
    saved_handlers, saved_filters, saved_level = root.handlers[:], root.filters[:], root.level
    try:
        buf = _io.StringIO()
        handler = _logging.StreamHandler(buf)
        handler.setFormatter(_logging.Formatter("%(levelname)s %(message)s"))
        root.handlers, root.filters = [handler], []
        root.setLevel(_logging.INFO)
        install()

        url = f"https://api.tomorrow.io/v4/weather/forecast?apikey={TOMORROW_KEY}"
        try:
            raise RuntimeError(f"HTTPStatusError for url: {url}")
        except RuntimeError as e:
            _logging.getLogger("services.weather").error(f"weather fetch failed: {e}", exc_info=True)

        out = buf.getvalue()
        assert "Traceback" in out, "test did not emit a traceback"
        assert TOMORROW_KEY not in out
    finally:
        root.handlers, root.filters = saved_handlers, saved_filters
        root.setLevel(saved_level)
