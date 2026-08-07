"""Transport for the Shopify Global Catalog MCP endpoint: auth, pacing, error discipline.

THREE THINGS THIS FILE EXISTS TO GET RIGHT, all of them measured rather than assumed.

1. A 429 MUST NEVER READ AS ZERO RESULTS.
   The 429 body carries no `result` key, so an unchecked `.json()` looks like an empty
   success. During the investigation that defect silently manufactured four zero-coverage
   results and produced a 4-of-10 quality figure that was pure artefact. Status code is
   checked FIRST, and a throttled call retries or raises — it never returns [].

2. THE CEILING IS ~2 CALLS/SEC AND THE RETRIEVER OWNS IT.
   Measured: 50 calls at 1.76/s ran clean; ~3/s throttled 2 of 12; concurrency 8 threw 429
   on 41 of 50. `build_feed` defaults to max_concurrency=8, which is almost exactly the
   burst that failed — so the bucket serialises UNDERNEATH the caller rather than asking
   callers to behave. No caller changes, and SerpAPI concurrency is untouched.

3. GENDER IS NOT A PARAMETER.
   `Target gender` is hardcoded to the literal `male`. It is not caller-supplied, because
   `mens` and `men` both return ZERO results — they are misses, not synonyms, and a caller
   typo would silently empty a feed. Making it un-passable is stronger than validating it.
   This ships BEFORE category stamping: the apparel gate currently drops womenswear by
   accident, stamping removes that accidental protection, so the deliberate protection has
   to exist first or the feed regresses.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

import requests

logger = logging.getLogger(__name__)

# Shopify's published example agent profile. Production wants one hosted on a domain we
# control (eura.style); that is founder work and is NOT a blocker for a flag-off build.
AGENT_PROFILE = "https://shopify.dev/ucp/agent-profiles/2026-04-08/valid-with-capabilities.json"

# ONE canonical public endpoint. Not per-developer. The Dev Dashboard's "Copy URL" belongs to
# a SAVED catalog, which we deliberately do not use — saved filters act as a boundary that
# cannot be widened at request time, so a saved catalog would cap coverage at our own config.
# (Distinct from https://{shop}/api/ucp/mcp, the per-merchant Storefront endpoint.)
DEFAULT_MCP_URL = "https://catalog.shopify.com/api/ucp/mcp"
TOKEN_URL = "https://api.shopify.com/auth/access_token"

_TOKEN_TTL_FALLBACK = 3600.0  # docs say 60 minutes
_TOKEN_SKEW = 300.0  # refresh early; a mid-sweep expiry fails the whole run

# Measured ceiling is ~2/sec. 0.55s between calls is ~1.8/sec, inside the clean band.
_MIN_INTERVAL_SEC = 0.55
_MAX_ATTEMPTS = 4

# The hardcoded gender token. See module docstring point 3.
_GENDER_ATTRIBUTE = {"name": "Target gender", "values": ["male"]}


class CatalogError(RuntimeError):
    """Transport or protocol failure. Never raised for a legitimately empty result set —
    an empty Catalog response is DATA (it means the gated shop has no such product) and is
    the signal the router's fallback branch reads."""


class _RateLimiter:
    """Minimum interval between Catalog calls. Thread-safe because the feed builds needs
    concurrently and each would otherwise pace independently."""

    def __init__(self, min_interval: float = _MIN_INTERVAL_SEC):
        self._min_interval = min_interval
        self._lock = threading.Lock()
        self._next_at = 0.0

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._next_at - now
            if wait > 0:
                time.sleep(wait)
                now = time.monotonic()
            self._next_at = now + self._min_interval


# PROCESS-WIDE, and that scope is the whole point. Shopify's rate limit is per ACCOUNT, so
# pacing has to be shared by every client in the process or it does not exist.
#
# It was per-instance and that was a live defect. `build_feed` runs needs concurrently
# (max_concurrency=8) and `runner.run_spec` resolves a fresh search_fn PER NEED when the
# caller injects none — so eight needs each built their own client, each with its own
# limiter, and the ceiling this class exists to enforce was enforced eight times in parallel
# against one account. That is the exact burst that threw 429 on 41 of 50 calls in the probe.
# The validation run did not catch it because it pinned a singleton retriever.
_SHARED_LIMITER = _RateLimiter()

# Same reasoning for the token: it is an ACCOUNT credential with a 60-minute TTL, so caching
# it per client object means a fresh token exchange per need — seven extra round trips on a
# seven-need feed, each one a chance to fail. Keyed by client id so two credential sets in one
# process (a test and the real one) cannot read each other's token.
_TOKEN_CACHE: dict[str, tuple[str, float]] = {}
_TOKEN_LOCK = threading.Lock()


class CatalogClient:
    """Authenticated, paced access to search_catalog."""

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
        endpoint: str | None = None,
        *,
        session: Any = None,
        limiter: _RateLimiter | None = None,
        timeout: float = 30.0,
    ):
        import utils.config as cfg

        self._id = client_id if client_id is not None else getattr(cfg, "SHOPIFY_CATALOG_CLIENT_ID", "")
        self._secret = client_secret if client_secret is not None else getattr(cfg, "SHOPIFY_CATALOG_CLIENT_SECRET", "")
        self._endpoint = endpoint or getattr(cfg, "SHOPIFY_CATALOG_MCP_URL", "") or DEFAULT_MCP_URL
        self._session = session or requests
        self._limiter = limiter or _SHARED_LIMITER
        self._timeout = timeout
        # Counters — the economic case rests on a modelled fallback rate, and a model that
        # ships without instrumentation cannot be confirmed. Read by the retriever.
        self.calls = 0
        self.throttled = 0
        self.errors = 0

    @property
    def configured(self) -> bool:
        return bool(self._id and self._secret)

    def token(self) -> str:
        with _TOKEN_LOCK:
            cached, expires_at = _TOKEN_CACHE.get(self._id, ("", 0.0))
            if cached and time.time() < expires_at - _TOKEN_SKEW:
                return cached
            resp = self._session.post(
                TOKEN_URL,
                json={"client_id": self._id, "client_secret": self._secret, "grant_type": "client_credentials"},
                timeout=self._timeout,
            )
            if resp.status_code != 200:
                raise CatalogError(f"token exchange failed: HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            token = data.get("access_token") or ""
            if not token:
                raise CatalogError(f"no access_token in token response: {json.dumps(data)[:200]}")
            _TOKEN_CACHE[self._id] = (token, time.time() + float(data.get("expires_in") or _TOKEN_TTL_FALLBACK))
            return token

    def search(
        self,
        query: str,
        *,
        shops: list[str] | None = None,
        taxonomy_ids: list[str] | None = None,
        limit: int = 10,
        country: str = "US",
    ) -> list[dict[str, Any]]:
        """One search_catalog call. Returns the raw `products` array (possibly empty).

        Raises CatalogError on transport/protocol failure. An empty list means the query
        genuinely matched nothing in the gated shops — which is a legitimate, and after the
        taxonomy filter a COMMON, answer. That distinction is the whole point: an honest
        empty routes to the SerpAPI fallback, while a plausible wrong product would not.
        """
        catalog: dict[str, Any] = {
            "query": query,
            "filters": {
                "available": True,
                "ships_to": {"country": country},
                # Hardcoded. Not a parameter. See module docstring point 3.
                "attributes": [_GENDER_ATTRIBUTE],
            },
            "context": {"address_country": country},
            "pagination": {"limit": limit},
        }
        if shops:
            catalog["filters"]["shops"] = shops
        if taxonomy_ids:
            catalog["filters"]["categories"] = taxonomy_ids

        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "search_catalog",
                "arguments": {"meta": {"ucp-agent": {"profile": AGENT_PROFILE}}, "catalog": catalog},
            },
        }

        last_err = ""
        for attempt in range(_MAX_ATTEMPTS):
            self._limiter.acquire()
            resp = self._session.post(
                self._endpoint,
                json=body,
                headers={"Authorization": f"Bearer {self.token()}", "Content-Type": "application/json"},
                timeout=self._timeout,
            )
            self.calls += 1

            # Status FIRST. A 429 body has no `result` key, so parsing it as success yields
            # [] and manufactures a coverage miss. This ordering is the bug fix.
            if resp.status_code == 429:
                self.throttled += 1
                last_err = f"HTTP 429: {resp.text[:200]}"
                time.sleep(_MIN_INTERVAL_SEC * (attempt + 1) * 2)
                continue
            if resp.status_code != 200:
                self.errors += 1
                raise CatalogError(f"HTTP {resp.status_code}: {resp.text[:300]}")

            payload = resp.json()
            if isinstance(payload.get("error"), dict):
                self.errors += 1
                raise CatalogError(f"JSON-RPC error: {json.dumps(payload['error'])[:300]}")
            result = payload.get("result")
            if isinstance(result, dict) and result.get("isError"):
                self.errors += 1
                raise CatalogError(f"MCP tool error: {json.dumps(result)[:300]}")
            return extract_products(payload)

        self.errors += 1
        raise CatalogError(f"rate limited after {_MAX_ATTEMPTS} attempts: {last_err}")


def extract_products(payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Pull the products array out of an MCP tools/call envelope.

    Tolerant by design: the envelope nests the payload as a JSON STRING inside
    `result.content[].text`, and a brittle path would return [] on any shape change —
    reporting zero coverage for every brand, the worst failure this layer can produce.
    """
    if not payload:
        return []

    def walk(node: Any, depth: int = 0) -> list[dict[str, Any]]:
        if depth > 8:
            return []
        if isinstance(node, dict):
            got = node.get("products")
            if isinstance(got, list) and all(isinstance(x, dict) for x in got):
                return got
            for value in node.values():
                found = walk(value, depth + 1)
                if found:
                    return found
        elif isinstance(node, list):
            for value in node:
                found = walk(value, depth + 1)
                if found:
                    return found
        elif isinstance(node, str) and node.strip().startswith("{"):
            try:
                return walk(json.loads(node), depth + 1)
            except (ValueError, TypeError):
                return []
        return []

    return walk(payload)
