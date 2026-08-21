"""The sidecar's JWT was being written to Railway's logs and to backend.log on every
connect, by uvicorn's access logger rather than by any code of ours.

The real line from prod, which is what these tests are written against:

    INFO: 100.64.0.7:27436 - "WebSocket /ws/2b59fcd9-…?token=eyJhbGciOiJIUzI1NiIs…" [accepted]
"""

import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.log_redaction import RedactSecretsFilter, install, redact

# A structurally real JWT — three dot-separated segments — so a lazy pattern that stops at
# the first '.' would visibly fail instead of passing on a token shaped unlike a token.
_JWT = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiI2OWFhODRjZiJ9.RdLrBP5NiOuH4yeIzS5nG4s"


def test_the_exact_access_log_line_from_prod_is_redacted():
    line = f'INFO: 100.64.0.7:27436 - "WebSocket /ws/2b59fcd9-61af-444a-9efe-fca8491bc1ff?token={_JWT}" [accepted]'
    out = redact(line)
    assert _JWT not in out
    assert "token=<redacted>" in out
    # The rest of the line has to survive, or we have traded a leak for blind logs.
    assert "/ws/2b59fcd9-61af-444a-9efe-fca8491bc1ff" in out
    assert "[accepted]" in out


def test_only_the_value_is_taken_not_the_rest_of_the_query():
    out = redact(f"GET /chat/completions?token={_JWT}&lat=37.77&lon=-122.41 HTTP/1.1")
    assert _JWT not in out
    assert "lat=37.77" in out and "lon=-122.41" in out


@pytest.mark.parametrize(
    "line",
    [
        f"clm_key={_JWT}",
        f"api_key={_JWT}",
        f"access_token={_JWT}",
        f"Authorization: Bearer {_JWT}",
    ],
)
def test_the_other_credential_shapes(line):
    assert _JWT not in redact(line)


def test_a_line_with_no_secret_is_untouched():
    line = 'INFO: 100.64.0.2:45955 - "GET /health HTTP/1.1" 200 OK'
    assert redact(line) == line


def test_the_filter_rewrites_the_record_and_never_drops_it(caplog):
    logger = logging.getLogger("test_redaction_records")
    logger.addFilter(RedactSecretsFilter())
    with caplog.at_level(logging.INFO, logger="test_redaction_records"):
        logger.info("WebSocket /ws/abc?token=%s [accepted]", _JWT)
    assert len(caplog.records) == 1, "the filter must redact, not suppress"
    assert _JWT not in caplog.text
    assert "token=<redacted>" in caplog.text


def test_a_record_whose_args_do_not_format_does_not_raise():
    """A redaction bug must never be able to take logging down with it."""
    f = RedactSecretsFilter()
    bad = logging.LogRecord("x", logging.INFO, __file__, 1, "%d and %d", (1,), None)
    assert f.filter(bad) is True


def test_install_is_idempotent():
    install()
    install()
    access = logging.getLogger("uvicorn.access")
    assert sum(isinstance(f, RedactSecretsFilter) for f in access.filters) == 1
