"""Deterministic helpers for the junk + link axes: domain classification,
affiliate-link detection, price parsing, and token normalization.

Junk classification is intentionally PLUGGABLE and starts loose. Per the build
decision ("decide from baseline data"), v1 ships a minimal marketplace blocklist
and the runner records the full domain histogram of every run — so the rule gets
tuned against the domains real SerpAPI traffic actually returns, not guesses.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

# Known low-quality marketplaces / dropship aggregators. Loose by design — this
# is the v1 floor, widened from baseline domain histograms (see runner output).
JUNK_DOMAINS: frozenset[str] = frozenset(
    {
        "aliexpress.com",
        "alibaba.com",
        "temu.com",
        "dhgate.com",
        "wish.com",
        "shein.com",
        "lightinthebox.com",
        "banggood.com",
        "joom.com",
        "made-in-china.com",
        "ioffer.com",
    }
)

# Known dropship / white-label storefronts that masquerade as real brands. These
# are the ones the LLM taste judge can't catch — it happily scored Pomuyoo and
# Cicinia 0.9 on style (see harness findings). Distinct from JUNK_DOMAINS (open
# marketplaces): these present as a single "brand" with stock photos, drop-shipped
# inventory, and no real returns. Matched by normalized name fragment against a
# result's source / brand / domain / title, NOT just the host, because SerpAPI
# often surfaces them as source="Pomuyoo" with a Google Shopping redirect host.
#
# Seeded from the wedding-suit baseline run + well-documented dropship aggregators.
# Authored + conservative by design; grows from baseline source histograms, never
# from the taste judge. Keep entries lowercase and punctuation-free.
KNOWN_DROPSHIP: frozenset[str] = frozenset(
    {
        "pomuyoo",
        "cicinia",
        "suits outlets",
        "suitsoutlets",
        "milanoo",
        "dresslily",
        "ericdress",
        "rosewe",
        "rotita",
        "newchic",
    }
)

# Marketplaces that are not junk per se but mix first- and third-party sellers,
# so a hit there is "uncertain provenance" rather than clean. Tracked separately
# so we can decide later whether to gate them.
MARKETPLACE_DOMAINS: frozenset[str] = frozenset(
    {
        "ebay.com",
        "ebay.co.uk",
        "etsy.com",
        "poshmark.com",
        "mercari.com",
        "amazon.com",
        "amazon.co.uk",
        "walmart.com",
    }
)

# Substrings that signal an affiliate-wrapped / tracked link. Used by the link
# axis to check whether monetization is in place. Phase 1 (pre-wrapper) expects
# most links to be UNwrapped — that gap is exactly what the axis surfaces.
_AFFILIATE_SIGNALS: tuple[str, ...] = (
    "go.skimresources.com",
    "redirect.viglink.com",
    "go.sovrn.com",
    "prf.hn",  # Impact / Partnerize
    "awin1.com",
    "shareasale.com",
    "click.linksynergy.com",  # Rakuten
    "anrdoezrs.net",  # CJ
    "dpbolvw.net",  # CJ
    "/aff",
    "utm_medium=affiliate",
    "irclickid=",
    "ranmid=",
    "tag=",  # Amazon associates style
)

_CURRENCY_SYMBOLS: dict[str, str] = {
    "$": "USD",
    "£": "GBP",
    "€": "EUR",
    "¥": "JPY",
}

_PRICE_RE = re.compile(r"([£$€¥])?\s*([\d,]+(?:\.\d{1,2})?)")


def domain_of(url: str) -> str:
    """Return the registrable-ish host of a URL, lowercased, www-stripped.
    Best-effort: returns '' for blank/garbage input."""
    if not isinstance(url, str) or not url.strip():
        return ""
    parsed = urlparse(url if "://" in url else f"http://{url}")
    host = (parsed.netloc or "").lower().strip()
    if host.startswith("www."):
        host = host[4:]
    # Drop a port if present.
    return host.split(":", 1)[0]


def classify_domain(domain_or_url: str) -> str:
    """Classify a result's source as 'junk', 'marketplace', or 'ok'.

    'ok' here means "not on a known-bad/mixed list" — NOT "vetted retailer."
    Tightening this into an allowlist is a later, baseline-informed decision.
    """
    host = domain_of(domain_or_url) or (domain_or_url or "").lower().strip()
    if not host:
        return "ok"
    # Match on the host and any parent domain (sub.aliexpress.com -> aliexpress.com).
    parts = host.split(".")
    for i in range(len(parts) - 1):
        candidate = ".".join(parts[i:])
        if candidate in JUNK_DOMAINS:
            return "junk"
        if candidate in MARKETPLACE_DOMAINS:
            return "marketplace"
    return "ok"


def _alnum_phrase(text: str) -> str:
    """Lowercase, collapse non-alphanumerics to single spaces: 'Suits-Outlets!'
    and 'suits outlets' both reduce to 'suits outlets'. Used for blocklist match."""
    if not isinstance(text, str):
        return ""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def is_known_dropship(*fields: str) -> bool:
    """True if any provided field (source / brand / domain / title) contains a
    KNOWN_DROPSHIP name fragment. Deterministic and independent of the taste judge.

    Single-token entries ('pomuyoo') match on a whole-word basis to avoid
    accidental substring hits; multi-word entries ('suits outlets') match as a
    contiguous phrase.
    """
    for raw in fields:
        phrase = _alnum_phrase(raw)
        if not phrase:
            continue
        tokens = set(phrase.split())
        for bad in KNOWN_DROPSHIP:
            if " " in bad:
                if bad in phrase:
                    return True
            elif bad in tokens:
                return True
    return False


def is_affiliate_link(url: str) -> bool:
    """True if the URL looks affiliate-wrapped or carries tracking params."""
    if not isinstance(url, str) or not url:
        return False
    low = url.lower()
    return any(sig in low for sig in _AFFILIATE_SIGNALS)


def parse_price(raw: Any) -> tuple[float | None, str | None]:
    """Parse a price string ('$29.99', '£150', '1,299') into (amount, currency).

    Returns (None, None) when nothing numeric is found. Currency is inferred
    from a leading symbol only — SerpAPI rarely carries an ISO code inline.
    """
    if raw is None:
        return None, None
    if isinstance(raw, (int, float)):
        return float(raw), None
    if not isinstance(raw, str):
        return None, None
    m = _PRICE_RE.search(raw)
    if not m:
        return None, None
    symbol, number = m.group(1), m.group(2)
    try:
        amount = float(number.replace(",", ""))
    except ValueError:
        return None, None
    currency = _CURRENCY_SYMBOLS.get(symbol) if symbol else None
    return amount, currency


def normalize_tokens(text: str) -> str:
    """Lowercase + collapse whitespace for substring token checks."""
    if not isinstance(text, str):
        return ""
    return re.sub(r"\s+", " ", text.lower()).strip()
