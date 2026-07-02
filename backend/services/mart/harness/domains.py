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

# Open marketplace aggregators with high scam-seller risk (item not as pictured,
# counterfeits, no real returns). Distinct from VALUE_* below: these mix unknown
# third-party sellers, so provenance is genuinely unsafe. SHEIN deliberately is NOT
# here — it's branded fast-fashion that ships the real (cheap) thing (see VALUE_*).
JUNK_DOMAINS: frozenset[str] = frozenset(
    {
        "aliexpress.com",
        "alibaba.com",
        "temu.com",
        "dhgate.com",
        "wish.com",
        "lightinthebox.com",
        "banggood.com",
        "joom.com",
        "made-in-china.com",
        "ioffer.com",
    }
)

# Known SCAM storefronts that masquerade as real brands: stock photos, you get
# something other than pictured, no real returns. The wedding-suit dropship sites
# the LLM taste judge scored 0.9 (Pomuyoo/Cicinia). NARROW by design — this is the
# hard-defend list, ONLY genuine scams. Cheap-but-real fast-fashion (SHEIN, etc.)
# is NOT a scam and lives in VALUE_BRANDS, not here. Matched by normalized name
# fragment against source / brand / domain / title (SerpAPI surfaces them as
# source="Pomuyoo" behind a Google Shopping redirect). Lowercase, punctuation-free.
KNOWN_DROPSHIP: frozenset[str] = frozenset(
    {
        "pomuyoo",
        "cicinia",
        "suits outlets",
        "suitsoutlets",
    }
)

# Cheap-but-real "value" / fast-fashion brands: low quality + low ethics, but they
# ship the actual (if flimsy) item, so they're NOT scams. Eura SHOULD know them and
# may recommend them — ONLY when the user signals budget / fast-fashion preference /
# low-stakes function — with an honest caveat (see brand_graph_research caveat text),
# never as a taste vouch. Formerly mis-listed as dropship/junk; reclassified per the
# 2026-06-11 brand-safety policy. Matched like the scam list (name fragment).
VALUE_BRANDS: frozenset[str] = frozenset(
    {
        "shein",
        "romwe",
        "zaful",
        "cider",
        "dresslily",
        "rosewe",
        "rotita",
        "newchic",
        "milanoo",
        "ericdress",
        "yesstyle",
    }
)

# Value-brand hosts (so a product URL host also classifies as value, not junk).
VALUE_DOMAINS: frozenset[str] = frozenset(
    {
        "shein.com",
        "romwe.com",
        "zaful.com",
        "shopcider.com",
        "yesstyle.com",
    }
)

# Peer-to-peer RESALE platforms (CD #233 D1): a stranger's used/secondhand listing, not
# the brand or a clean retailer. A graph brand legitimately shows up here (Todd Snyder via
# Poshmark), but it's the wrong PROVENANCE — no affiliate attribution, no size/stock
# guarantee, condition unknown. Split out of MARKETPLACE_DOMAINS so the source-quality
# stage can FLOOR-BACKED DROP these (surface only when resale is the sole source), a step
# stronger than the demote MARKETPLACE_DOMAINS gets. eBay lives here (predominantly P2P
# resale) per CD's #233 list; amazon/walmart/etsy stay in MARKETPLACE (mixed, often the
# brand-direct or a fine retailer — must NOT be dropped).
RESALE_DOMAINS: frozenset[str] = frozenset(
    {
        "ebay.com",
        "ebay.co.uk",
        "poshmark.com",
        "mercari.com",
        "depop.com",
        "grailed.com",
        "vinted.com",
        "vestiairecollective.com",
        "thredup.com",
    }
)

# Marketplaces that are not junk per se but mix first- and third-party sellers, so a hit
# there is "uncertain provenance" rather than clean — DEMOTED, not dropped. Pure P2P resale
# moved to RESALE_DOMAINS above (a harder floor-backed drop, CD #233 D1); what remains is
# mixed 1st/3rd-party where the brand-direct or a legit retailer is common.
MARKETPLACE_DOMAINS: frozenset[str] = frozenset(
    {
        "etsy.com",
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
    """Classify a result's source as 'junk', 'value', 'resale', 'marketplace', or 'ok'.

    'value' = cheap-but-real fast-fashion (SHEIN etc.): real goods, low quality —
    knowable + recommendable with a caveat, NOT junk. 'resale' = peer-to-peer secondhand
    (Poshmark/eBay/Grailed): real brand, wrong provenance (a stranger's listing) — floor-
    dropped by the source-quality stage. 'ok' means "not on a known-bad/mixed list" — NOT
    "vetted retailer."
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
        if candidate in VALUE_DOMAINS:
            return "value"
        if candidate in RESALE_DOMAINS:
            return "resale"
        if candidate in MARKETPLACE_DOMAINS:
            return "marketplace"
    return "ok"


def _alnum_phrase(text: str) -> str:
    """Lowercase, collapse non-alphanumerics to single spaces: 'Suits-Outlets!'
    and 'suits outlets' both reduce to 'suits outlets'. Used for blocklist match."""
    if not isinstance(text, str):
        return ""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _matches_name_set(fields: tuple[str, ...], names: frozenset[str]) -> bool:
    """True if any field (source/brand/domain/title) contains a name from `names`.
    Single-token entries match whole-word (avoid accidental substrings); multi-word
    entries match as a contiguous phrase."""
    for raw in fields:
        phrase = _alnum_phrase(raw)
        if not phrase:
            continue
        tokens = set(phrase.split())
        for name in names:
            if " " in name:
                if name in phrase:
                    return True
            elif name in tokens:
                return True
    return False


def is_known_dropship(*fields: str) -> bool:
    """True if any field names a KNOWN_DROPSHIP scam. Deterministic; the one hard
    legitimacy override (independent of the taste judge / LLM)."""
    return _matches_name_set(fields, KNOWN_DROPSHIP)


def is_value_brand(*fields: str) -> bool:
    """True if any field names a cheap-but-real VALUE / fast-fashion brand (SHEIN
    etc.). Real goods, low quality — recommendable with a caveat, never a scam."""
    return _matches_name_set(fields, VALUE_BRANDS)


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
