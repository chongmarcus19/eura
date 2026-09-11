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
    # audit K6. `api_key=` alone missed a real production leak.
    # `httpx` writes the resolved URL for every outbound call at INFO. The
    # weather client (services/weather/tomorrow_client.py, calling
    # https://api.tomorrow.io/…) passes the key as `apikey=` — the Tomorrow.io
    # convention, no underscore — and the pre-K6 pattern did not match it, so
    # every /profile/weather call wrote TOMORROW_IO_API_KEY into Railway's log
    # stream and into backend.log on the container fs. Found by log inspection
    # 2026-09-04, immediately post K1-K5 deploy. Broadening to api[-_]?key= to
    # cover `apikey=`, `api_key=` (SerpAPI, our existing case), and `api-key=`
    # (some REST APIs) in one pattern. Deliberately not broadening to bare
    # `key=` — legitimate query params (search keys, cache keys) use it and
    # over-redaction breaks log triage.
    (re.compile(r"(?i)\b(api[-_]?key=)[^&\s\"'#?]+"), r"\1<redacted>"),
    (re.compile(r"(?i)\b(access_token=)[^&\s\"'#?]+"), r"\1<redacted>"),
    # audit K2. The sidecar URL carries BOTH credentials — useEuraSidecar.ts:165-166
    # pushes voice_ticket first, then token — so every connect logged a line where the
    # JWT was redacted and the ticket beside it was not. `token=` does not match it:
    # the substring inside "voice_ticket=" is "ticket=", and the \b boundary does not
    # help. A voice ticket is a bearer credential, not a hint — resolve_voice_ticket()
    # is a bare `SELECT user_id WHERE ticket = %s`, it is the PREFERRED identity on
    # both the sidecar socket and the CLM door, it is reusable until expiry, and there
    # is no revocation path. Losing one is losing 30 minutes of that user's session.
    (re.compile(r"(?i)\b(voice_ticket=)[^&\s\"'#?]+"), r"\1<redacted>"),
    (re.compile(r"(?i)(authorization:\s*bearer\s+)\S+"), r"\1<redacted>"),
    # Round 2 (L8). The same httpx INFO line that leaked the Tomorrow.io key also writes the
    # user's coordinates (`location=39.7392%2C-104.9847`) for every weather call. Not a
    # credential, but a precise location in a plain-text log stream is exactly what a
    # privacy-first product must not keep.
    (re.compile(r"(?i)\b(location=)[^&\s\"'#?]+"), r"\1<redacted>"),
    (re.compile(r"(?i)\b(lat(?:itude)?=)[^&\s\"'#?]+"), r"\1<redacted>"),
    (re.compile(r"(?i)\b(lon(?:g|gitude)?=)[^&\s\"'#?]+"), r"\1<redacted>"),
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


class RedactingFormatter(logging.Formatter):
    """Wrap another formatter and redact its COMPLETE output — audit K3.

    WHY THE FILTER ABOVE IS NOT ENOUGH. `RedactSecretsFilter` rewrites `record.msg`.
    It never touches `record.exc_info`, and the traceback is rendered later, here, by
    the formatter — so `logger.error(..., exc_info=True)` wrote a redacted message
    followed by an unredacted traceback whose last line is the exception's own str().
    That matters because `requests` puts the full request URL in an HTTPError message,
    and SERPAPI_KEY is the one credential in this codebase that travels as a query
    parameter (search_service.py:129/254, reverse_search.py:215/466). Verified: the
    message redacted, the traceback line under it leaked the key in full.

    Redacting at the formatter covers message and traceback in one place, because by
    definition everything a handler writes passes through here.

    WRAPS rather than replaces. uvicorn installs its own access formatter, and that
    line — the one carrying `?token=` and `?voice_ticket=` — is the whole reason this
    module exists. Replacing it would reformat the access log; wrapping keeps every
    formatter's output and only rewrites the text.
    """

    def __init__(self, inner: logging.Formatter) -> None:
        super().__init__()
        self.inner = inner

    def format(self, record: logging.LogRecord) -> str:
        formatted = self.inner.format(record)
        try:
            return redact(formatted)
        except Exception:  # same contract as the filter: never break logging
            return formatted


def scrub_event(event: "object", _depth: int = 0) -> "object":
    """Redact every string in a Sentry event payload — audit K3.

    Sentry does not go through a formatter. sentry_sdk 2.64.0 patches
    `logging.Logger.callHandlers` and builds its event from `record.exc_info` via
    `event_from_exception`, which serialises the exception's own str() — a value
    neither the filter nor the formatter above has ever seen. Starlette's
    ServerErrorMiddleware also re-raises after `@app.exception_handler(Exception)`
    runs, so an unhandled exception reaches Sentry's ASGI integration with no logging
    record involved at all.

    A recursive walk rather than a field list on purpose: it covers exception values,
    logentry messages, breadcrumbs, and `request.url`/`query_string` without needing
    to know Sentry's event schema or track it across SDK versions.

    Wire it up as `sentry_sdk.init(before_send=...)`. Fails open, like everything here.
    """
    if _depth > 12:  # guard against a pathologically nested payload
        return event
    if isinstance(event, str):
        return redact(event)
    if isinstance(event, list):
        return [scrub_event(v, _depth + 1) for v in event]
    if isinstance(event, tuple):
        return tuple(scrub_event(v, _depth + 1) for v in event)
    if isinstance(event, dict):
        return {k: scrub_event(v, _depth + 1) for k, v in event.items()}
    return event


def before_send(event: dict, hint: "object" = None) -> dict:
    """`sentry_sdk.init(before_send=...)` hook. Never drops an event, only rewrites it."""
    try:
        scrubbed = scrub_event(event)
        return scrubbed if isinstance(scrubbed, dict) else event
    except Exception:
        return event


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

            # audit K3: wrap the handler's formatter so the TRACEBACK is covered too,
            # not just the message the filter rewrote. Idempotent — install() runs
            # twice, and double-wrapping would redact already-redacted text (harmless
            # but a sign the guard is missing, so keep the guard).
            if not isinstance(handler.formatter, RedactingFormatter):
                # handler.formatter is None for a handler that never had one set;
                # logging falls back to a bare Formatter() in that case, so mirror it.
                handler.setFormatter(RedactingFormatter(handler.formatter or logging.Formatter()))
