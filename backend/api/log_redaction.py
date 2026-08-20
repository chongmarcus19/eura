"""Redact credentials out of log records before they are written anywhere.

WHY THIS EXISTS. The sidecar carries the user's JWT as a query param
(`wss://…/ws/<chat_id>?token=<jwt>`, built in frontend/src/hooks/useEuraSidecar.ts),
and uvicorn's access logger writes the request line verbatim:

    INFO: 100.64.0.7:27436 - "WebSocket /ws/2b59fcd9…?token=eyJhbGciOiJIUzI1…" [accepted]

So every connect wrote a live access token into Railway's log storage AND into the
RotatingFileHandler on disk. `hume.py` documents the token as "Never logged", which was
true of our code and false of the server in front of it — nobody wrote the leak, it came
free with the transport.

This is the containment, not the cure. The cure is to stop putting the credential in the
URL at all — carry it in the WebSocket handshake instead — which is a protocol change
across the app and hume.py. Until then, a token in a URL is captured by anything that
logs URLs, and this filter only covers the loggers in THIS process. Rotate any token that
was already written.

Fails open by design: a redaction bug must never take logging down with it.
"""

import logging
import re

# Value-carrying query params. Bounded to the value: stop at & ? # whitespace or a quote,
# so the rest of the line — status code, "[accepted]" — survives intact.
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)\b(token=)[^&\s\"'#?]+"), r"\1<redacted>"),
    (re.compile(r"(?i)\b(clm_key=)[^&\s\"'#?]+"), r"\1<redacted>"),
    (re.compile(r"(?i)\b(api_key=)[^&\s\"'#?]+"), r"\1<redacted>"),
    (re.compile(r"(?i)\b(access_token=)[^&\s\"'#?]+"), r"\1<redacted>"),
    (re.compile(r"(?i)(authorization:\s*bearer\s+)\S+"), r"\1<redacted>"),
]


def redact(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class RedactSecretsFilter(logging.Filter):
    """Rewrites the record's message in place. Returns True always — this filter
    exists to change records, never to drop them."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            original = record.getMessage()
            cleaned = redact(original)
            if cleaned != original:
                # Collapse to a formatted message: args are already interpolated into
                # `cleaned`, so leaving them set would re-interpolate and raise.
                record.msg = cleaned
                record.args = ()
        except Exception:  # logging must not fail on a redaction bug
            pass
        return True


# uvicorn installs its own handlers with propagate=False, so a filter on the root logger
# alone never sees the access line that leaks. Name them explicitly.
_TARGET_LOGGERS = ("uvicorn.access", "uvicorn.error", "uvicorn", "")


def install() -> None:
    """Attach to the loggers AND their handlers, and make it idempotent.

    Handler-level too because a record reaching a handler by propagation has already
    passed the originating logger's filters — the logger-level attachment alone would
    miss it. Called twice (import time and startup) since uvicorn configures its
    loggers after this module is imported.
    """
    for name in _TARGET_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactSecretsFilter) for f in logger.filters):
            logger.addFilter(RedactSecretsFilter())
        for handler in logger.handlers:
            if not any(isinstance(f, RedactSecretsFilter) for f in handler.filters):
                handler.addFilter(RedactSecretsFilter())
