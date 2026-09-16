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

3. GENDER IS A VALIDATED PARAMETER (board 26/27; it was hardcoded to `male` until then).
   The old note here said "making it un-passable is stronger than validating it", on the
   measured ground that a caller typo silently empties a feed. The objection was always an
   argument FOR validation — hardcoding was the cheaper stand-in while the product was
   men-only, and a women's feed cannot exist while it holds: every Catalog call, tier 1 and
   tier 2, returns nothing for a women's need.

   So the token is now caller-supplied and VALIDATED — an unrecognised value raises rather
   than silently emptying the feed, which is the opposite of the failure the hardcode feared.
   The accepted vocabulary is exactly {male, female, unisex}, PROBED against the live API
   rather than assumed:

       ["male"]   -> 6 rows, all menswear      ("Men's Long Sleeve Merino Crew")
       ["female"] -> 6 rows, all womenswear    ("Women's Merino Crew Sweater")
       ["unisex"] -> 6 rows, genuinely ungendered titles
       ["women"]  -> 0        <- a miss, not a synonym
       ["womens"] -> 0        <- likewise; the same trap as mens/men on the other side

   Multi-value is an OR: ["male","unisex"] returns unisex titles ["male"] alone does not, and
   ["male","female"] interleaves both. That last one is why validation rejects the male+female
   COMBINATION and not merely unknown tokens — two individually-valid values would otherwise
   defeat the gender guarantee silently.

   The engine speaks men/women; Catalog speaks male/female. That translation lives HERE, at
   the boundary that owns the wire format, so no caller has to know the wire vocabulary.

   UNISEX SHIPS IN BOTH LANES (Marcus, board 69). men -> ["male","unisex"], women ->
   ["female","unisex"]. His reasoning is about the world rather than the code: MOST brands are
   genuinely unisex, only some are truly men's- or women's-leaning, so excluding unisex made a
   default assumption that was already mostly wrong even worse.

   AND IT IS NOT A COVERAGE FIX — measured, and the measurement inverted my own board-27
   hypothesis. At a fixed limit the extra token DISPLACES rather than adds:

       heavyweight hoodie          male 10 -> male+unisex 10,  5 titles changed
       cotton crewneck sweatshirt  male 10 -> male+unisex 10,  6 titles changed
       leather belt                male 10 -> male+unisex 10,  1 title changed
       canvas tote bag             male 10 -> male+unisex 10, 10 — the entire men's set

   22 of 40 slots changed hands, ZERO net rows gained. The pool is limit-bound, not gender-bound,
   so this buys a different and larger set to rank from, not more product. Marcus ruled that the
   displacement IS the point: if a unisex result is better than the men's result it replaced, the
   system was serving worse product before. DO NOT raise the limit to compensate — that would
   convert a judgeable change into an unjudgeable one.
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

# The wire vocabulary, and the engine->wire translation. See module docstring point 3.
#
# UNISEX IS INCLUDED IN BOTH LANES (Marcus, board 69 ruling 1). A man should see men's AND unisex
# product; a woman, women's and unisex. Multi-value is an OR on this API — MEASURED, one call, so
# this costs nothing and there is no merge to arrange: `["male","unisex"]` returns men's titles plus
# unisex ones `["male"]` alone did not.
#
# IT IS NOT A COVERAGE FIX, and the difference matters for how it gets judged. At a fixed limit it
# DISPLACES rather than adds — measured across four queries, 22 of 40 slots changed hands and a tote
# query replaced the entire men's set. Marcus's ruling is explicit that this is the point: if unisex
# results are better than the men's results they replace, the system was serving worse product
# before. Do NOT raise the limit to compensate.
_CATALOG_GENDER_TOKENS = {"men": ["male", "unisex"], "women": ["female", "unisex"]}
_VALID_GENDER_VALUES = frozenset({"male", "female", "unisex"})
# The NO-CALLER path (adjacency, the GID resolver), deliberately left men's-only rather than widened
# with the lanes above: those callers never asked for a gender, and this is the value that keeps them
# byte-identical. Widening them is a separate question about brand discovery, not about a user's
# feed, and it has not been ruled on.
_DEFAULT_GENDER_VALUES = ["male"]


CATALOG_NOT_CONFIGURED = (
    "Shopify Catalog credentials are not configured: set SHOPIFY_CATALOG_CLIENT_ID and "
    "SHOPIFY_CATALOG_CLIENT_SECRET in this service's environment"
)


class CatalogError(RuntimeError):
    """Transport or protocol failure. Never raised for a legitimately empty result set —
    an empty Catalog response is DATA (it means the gated shop has no such product) and is
    the signal the router's fallback branch reads."""


def _gender_attribute(gender: str | None) -> dict[str, Any]:
    """The `Target gender` filter for one call. `None` -> the men's default, so every existing
    caller is byte-identical.

    RAISES on an unrecognised value rather than passing it through. That is the whole change
    from the hardcode: a typo used to be impossible, and the moment it becomes possible it has
    to be loud, because the failure mode it produces (`women` -> zero rows) reads exactly like
    an honest empty and would route to the SerpAPI fallback as though the gated shops simply
    had nothing."""
    if gender is None:
        return {"name": "Target gender", "values": list(_DEFAULT_GENDER_VALUES)}
    key = str(gender).strip().lower()
    token = _CATALOG_GENDER_TOKENS.get(key)
    if token is None:
        # Name the accepted set in the message: the caller that gets this wrong is a caller
        # that guessed the WIRE vocabulary ("female") or the plural ("womens"), and both
        # guesses are one word away from right.
        raise CatalogError(
            f"unknown gender {gender!r}: expected one of {sorted(_CATALOG_GENDER_TOKENS)} "
            f"(wire values are {sorted(_VALID_GENDER_VALUES)}, and `women`/`womens` return zero rows)"
        )
    return {"name": "Target gender", "values": list(token)}


class _RateLimiter:
    """Minimum interval between Catalog calls. Thread-safe because the feed builds needs
    concurrently and each would otherwise pace independently."""

    def __init__(self, min_interval: float = _MIN_INTERVAL_SEC):
        self._min_interval = min_interval
        self._lock = threading.Lock()
        self._next_at = 0.0

    def acquire(self, *, deadline_monotonic: float | None = None) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._next_at - now
            if deadline_monotonic is not None and now >= deadline_monotonic:
                raise CatalogError("catalog deadline elapsed before rate-limit acquisition")
            if wait > 0:
                if deadline_monotonic is not None and now + wait >= deadline_monotonic:
                    raise CatalogError("catalog deadline elapsed while rate-limited")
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

    def token(self, *, deadline_monotonic: float | None = None) -> str:
        # No credentials is a configuration failure, not a transient Catalog
        # miss. Fail before acquiring the shared lock or making a network call.
        if not self.configured:
            raise CatalogError(CATALOG_NOT_CONFIGURED)
        if deadline_monotonic is None:
            _TOKEN_LOCK.acquire()
        else:
            remaining = deadline_monotonic - time.monotonic()
            if remaining <= 0 or not _TOKEN_LOCK.acquire(timeout=remaining):
                raise CatalogError("catalog deadline elapsed waiting for token lock")
        try:
            cached, expires_at = _TOKEN_CACHE.get(self._id, ("", 0.0))
            if cached and time.time() < expires_at - _TOKEN_SKEW:
                return cached
            timeout = self._timeout
            if deadline_monotonic is not None:
                remaining = deadline_monotonic - time.monotonic()
                if remaining <= 0:
                    raise CatalogError("catalog deadline elapsed before token exchange")
                timeout = min(timeout, remaining)
            resp = self._session.post(
                TOKEN_URL,
                json={"client_id": self._id, "client_secret": self._secret, "grant_type": "client_credentials"},
                timeout=timeout,
            )
            if resp.status_code != 200:
                raise CatalogError(f"token exchange failed: HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            token = data.get("access_token") or ""
            if not token:
                raise CatalogError(f"no access_token in token response: {json.dumps(data)[:200]}")
            _TOKEN_CACHE[self._id] = (token, time.time() + float(data.get("expires_in") or _TOKEN_TTL_FALLBACK))
            return token
        finally:
            _TOKEN_LOCK.release()

    def search(
        self,
        query: str,
        *,
        shops: list[str] | None = None,
        taxonomy_ids: list[str] | None = None,
        limit: int = 10,
        country: str = "US",
        gender: str | None = None,
        deadline_monotonic: float | None = None,
        max_attempts: int | None = None,
        max_price: float | None = None,
    ) -> list[dict[str, Any]]:
        """One search_catalog call. Returns the raw `products` array (possibly empty).

        Raises CatalogError on transport/protocol failure. An empty list means the query
        genuinely matched nothing in the gated shops — which is a legitimate, and after the
        taxonomy filter a COMMON, answer. That distinction is the whole point: an honest
        empty routes to the SerpAPI fallback, while a plausible wrong product would not.

        `gender` is the ENGINE vocabulary ("men" / "women"), translated to the wire at
        `_gender_attribute`. Omitted -> men's, so every pre-existing call site is byte-identical
        — including `catalog_adjacency`, which is not part of this work.

        `max_price` is the need's ceiling in MAJOR units (dollars) and is sent as the Catalog
        `price` filter, which takes MINOR units — `max: 150` means $1.50 and returns beanies for a
        sweater query, which is how the unit was confirmed. Until 2026-09-16 we sent no price filter
        at all: a $150 need fetched $188-$295 sweaters and the post-fetch filter then dropped every
        one, emptying the need while in-budget merino crewnecks sat one filter away. Omitted -> no
        price filter, so every pre-existing call site is byte-identical."""
        catalog: dict[str, Any] = {
            "query": query,
            "filters": {
                "available": True,
                "ships_to": {"country": country},
                # Caller-supplied and validated since board 26/27. See module docstring point 3.
                "attributes": [_gender_attribute(gender)],
            },
            "context": {"address_country": country},
            "pagination": {"limit": limit},
        }
        if shops:
            catalog["filters"]["shops"] = shops
        if taxonomy_ids:
            catalog["filters"]["categories"] = taxonomy_ids
        if max_price is not None and max_price > 0:
            catalog["filters"]["price"] = {"min": 0, "max": int(round(float(max_price) * 100))}

        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "search_catalog",
                "arguments": {"meta": {"ucp-agent": {"profile": AGENT_PROFILE}}, "catalog": catalog},
            },
        }

        def _remaining() -> float | None:
            if deadline_monotonic is None:
                return None
            remaining = deadline_monotonic - time.monotonic()
            if remaining <= 0:
                raise CatalogError("catalog deadline elapsed")
            return remaining

        last_err = ""
        attempts = max(1, min(int(max_attempts or _MAX_ATTEMPTS), _MAX_ATTEMPTS))
        for attempt in range(attempts):
            _remaining()
            try:
                self._limiter.acquire(deadline_monotonic=deadline_monotonic)
            except TypeError:
                # Lightweight test/injected limiters predate the optional deadline
                # argument. They remain valid because the caller's next remaining
                # budget check still makes the visual path fail closed.
                self._limiter.acquire()
            remaining = _remaining()
            token = self.token(deadline_monotonic=deadline_monotonic)
            remaining = _remaining()
            resp = self._session.post(
                self._endpoint,
                json=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                timeout=min(self._timeout, remaining) if remaining is not None else self._timeout,
            )
            self.calls += 1

            # Status FIRST. A 429 body has no `result` key, so parsing it as success yields
            # [] and manufactures a coverage miss. This ordering is the bug fix.
            if resp.status_code == 429:
                self.throttled += 1
                last_err = f"HTTP 429: {resp.text[:200]}"
                delay = _MIN_INTERVAL_SEC * (attempt + 1) * 2
                remaining = _remaining()
                if remaining is not None and delay >= remaining:
                    raise CatalogError("catalog deadline elapsed during retry backoff")
                time.sleep(delay)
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
        raise CatalogError(f"rate limited after {attempts} attempts: {last_err}")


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
