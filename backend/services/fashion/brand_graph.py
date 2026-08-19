"""
Brand graph — load brand_graph.jsonl, expose lookup + adjacency queries.

Separate from `entries.jsonl` because brands are relational data (slugs,
adjacencies, price tiers) with different access patterns than coaching
entries. Powers coaching brand suggestions and (Phase 4) Mart filtering.

Per Phase 2 plan §3.3:
- Class wrapper; module-level singleton via get_brand_graph().
- Case-insensitive slug lookup; brands keyed by lowercased slug.
- Missing adjacency targets dropped silently (debug-log) so incremental
  population doesn't crash callers.
- Missing file -> empty graph + warning (never raises).
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections import deque
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# Module-level singleton. None = not yet loaded. Initialized lazily by get_brand_graph().
_singleton: BrandGraph | None = None

# Capture two integers separated by either an ASCII hyphen or a Unicode en-dash
# (U+2013). Accepting both because Phase 3 sourcing came from mixed-source
# content where price_range strings carry either character.
_PRICE_RANGE_RE = re.compile("\\$?\\s*(\\d+)\\s*[-\u2013]\\s*\\$?\\s*(\\d+)")


def _fold_accents(value: str) -> str:
    """Strip diacritics so a brand is findable however the speaker (or the STT) spells it.

    Board id 8 P5. Fashion brand names carry accents that nobody types and no transcriber
    agrees on: `aime leon dore` and `ald` both resolved, and "Aimé Léon Dore" — the spelling
    the brand itself uses — did not, so a shop request naming it found no brand at all.
    Decomposes to NFD and drops the combining marks, which turns é into e and leaves every
    unaccented name byte-identical.
    """
    return "".join(c for c in unicodedata.normalize("NFD", value) if not unicodedata.combining(c))


def _normalize_lookup_key(value: str) -> str:
    """Collapse spaces, hyphens, and underscores to a single underscore so
    "Alex Mill", "alex-mill", "alex_mill" and "ALEX  MILL" all hash the same.
    Used for both the slug index and the alias index. Accents are folded first, so
    "Aimé Léon Dore" hashes with "aime_leon_dore"."""
    return re.sub(r"[\s_-]+", "_", _fold_accents(value).strip().lower()).strip("_")


class BrandGraph:
    """In-memory brand lookup table.

    Brands keyed by lowercased slug. Stores parsed numeric price bounds
    alongside the original `price_range` string so filter queries don't
    re-parse per call.

    Secondary `aliases` index maps normalized alternate names (and
    `full_name`) back to canonical slugs so user phrasing like "Alex Mill"
    or "the row" resolves without forcing the speaker to use the slug.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.brands: dict[str, dict[str, Any]] = {}
        self.aliases: dict[str, str] = {}
        # Lazy: built on first call to detect_brands_in_text() so test fixtures
        # that hand-craft tiny graphs don't pay regex-compile cost at __init__.
        self._detection_regex: re.Pattern[str] | None = None
        if path is None:
            path = Path(__file__).parent / "data" / "brand_graph.jsonl"
        self._load(path)

    def _load(self, path: Path) -> None:
        if not path.exists():
            logger.warning(f"brand_graph: {path} does not exist; graph is empty")
            return
        try:
            with path.open("r", encoding="utf-8") as f:
                for line_num, raw in enumerate(f, start=1):
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError as e:
                        logger.warning(f"brand_graph: skipping malformed JSON at line {line_num}: {e}")
                        continue
                    if not isinstance(record, dict):
                        continue
                    slug = record.get("brand")
                    if not isinstance(slug, str) or not slug.strip():
                        logger.warning(f"brand_graph: line {line_num} missing brand slug; skipped")
                        continue
                    key = slug.strip().lower()
                    self._enrich(record)
                    self.brands[key] = record
                    self._index_aliases(record, key, line_num)
        except OSError as e:
            logger.warning(f"brand_graph: read failed for {path}: {e}; graph is empty")
            return
        logger.info(f"brand_graph: loaded {len(self.brands)} brands ({len(self.aliases)} aliases) from {path.name}")

    def _index_aliases(self, record: dict[str, Any], canonical_key: str, line_num: int) -> None:
        """Index `full_name` and every entry in `aliases` to the canonical slug.
        Conflicting aliases (same normalized form pointing to different brands)
        are skipped with a warning so the first brand to claim them wins —
        deterministic by file order, debuggable from logs."""
        candidates: list[str] = []
        full_name = record.get("full_name")
        if isinstance(full_name, str) and full_name.strip():
            candidates.append(full_name)
        raw_aliases = record.get("aliases")
        if isinstance(raw_aliases, list):
            candidates.extend(a for a in raw_aliases if isinstance(a, str) and a.strip())
        for candidate in candidates:
            norm = _normalize_lookup_key(candidate)
            if not norm or norm == canonical_key:
                continue
            existing = self.aliases.get(norm)
            if existing is not None and existing != canonical_key:
                logger.warning(
                    f"brand_graph: alias {candidate!r} (line {line_num}) already maps to "
                    f"{existing!r}; ignoring duplicate from {canonical_key!r}"
                )
                continue
            self.aliases[norm] = canonical_key

    @staticmethod
    def _enrich(record: dict[str, Any]) -> None:
        """Parse price_range string into price_min / price_max if not already
        provided, and default/normalise the gender fields. In-place mutation.
        Tolerates missing or malformed strings."""
        BrandGraph._enrich_genders(record)
        if "price_min" in record and "price_max" in record:
            return
        pr = record.get("price_range")
        if not isinstance(pr, str):
            return
        m = _PRICE_RANGE_RE.search(pr)
        if not m:
            return
        try:
            record["price_min"] = int(m.group(1))
            record["price_max"] = int(m.group(2))
        except (TypeError, ValueError):
            pass

    @staticmethod
    def _enrich_genders(record: dict[str, Any]) -> None:
        """Default and normalise `genders` / `gender_lean` AT LOAD (board 26 piece 2).

        THE CURATED FILE IS NEVER EDITED FOR THIS, and that is the load-bearing part rather than a
        convenience. `brand_graph.jsonl` is human-vouched: `.githooks/pre-commit` refuses it outside
        a `brand-graph-update-*` branch and a CI guard fails any PR where it moves beside code. A
        138-row mechanical field addition would have to spend that whole ceremony — which exists to
        protect editorial judgement — on a value no human judged. Defaulting here costs one line and
        the file never moves. Precedent is directly above: `price_min`/`price_max` are synthesised
        from `price_range` for exactly this reason.

        NORMALISATION, NOT JUST A DEFAULT. `setdefault` alone leaves a hole: a row reading
        `["womens"]` HAS the key, so the default never fires, the plural resolves to nothing, and
        the brand matches neither a men's spec nor a women's — it vanishes from every feed with no
        error anywhere. That vocabulary is real (`mart_cache/gap_mapper.py` uses `mens`/`womens`,
        the Catalog wire uses `male`/`female`), so the spelling is normalised through
        `canonical_gender` and an unusable value FALLS BACK to the default rather than deleting the
        row. `validate_entry` warns about the same token, but a warning is diagnosis after the fact
        and this is prevention.

        `gender_lean` is defaulted and NOT read by anything — ranking, later. It is here now because
        the re-author pass over the womenswear houses is imminent and one editorial pass beats two.
        """
        from services.fashion.brand_graph_schema import GENDER_LEANS, canonical_genders

        resolved = canonical_genders(record.get("genders"))
        # Falls back when the key is absent AND when every token was unusable — the two cases a
        # bare `setdefault` cannot tell apart.
        record["genders"] = resolved or ["men"]
        lean = str(record.get("gender_lean") or "").strip().lower()
        record["gender_lean"] = lean if lean in GENDER_LEANS else "men"

    def get_brand(self, slug: str) -> dict[str, Any] | None:
        """Return the brand record by slug, full_name, or alias.

        Case-, whitespace-, and separator-insensitive: "alex_mill",
        "Alex Mill", "alex-mill", and "ALEX  MILL" all resolve to the same
        record. Falls through to the alias index when the direct slug lookup
        misses, so user phrasing like "the row" or "ami paris" resolves
        without forcing the speaker to use the canonical slug.
        """
        if not isinstance(slug, str):
            return None
        direct = self.brands.get(slug.strip().lower())
        if direct is not None:
            return direct
        norm = _normalize_lookup_key(slug)
        if not norm:
            return None
        # Try normalized form against the canonical slug index first
        # (handles "Alex Mill" → "alex_mill" canonical slug).
        canonical = self.brands.get(norm)
        if canonical is not None:
            return canonical
        # Then fall back to the alias index (handles full_name / aliases).
        alias_target = self.aliases.get(norm)
        if alias_target is not None:
            return self.brands.get(alias_target)
        return None

    # R5 Pass F (F1). The three authored edge sets, and the utterance shape each answers.
    # Measured on the current graph: 356 lateral, 232 budget, 273 aspiration across 109 brands.
    # The mapping from phrasing to edge type is CD's read at board id 25 and is pending Marcus's
    # ratification — it lives here, next to the data, rather than in the classifier prompt, so the
    # ruling changes one dict and not a model instruction.
    EDGE_FIELDS: dict[str, str] = {
        "lateral": "adjacencies",  # "who else makes stuff like X"
        "budget": "budget_alternatives",  # "something cheaper than X"
        "aspiration": "aspiration_alternatives",  # "a step up from X"
    }

    def get_adjacencies(self, slug: str, depth: int = 1, edge: str = "lateral") -> list[dict[str, Any]]:
        """Return brands adjacent to `slug`. depth=1 returns direct adjacencies;
        depth>=2 returns adjacencies-of-adjacencies (transitively, deduped,
        excluding `slug` itself). Targets missing from the graph are dropped
        silently with a debug log.

        `edge` (R5 Pass F, F1) selects WHICH authored edge set to walk — lateral, budget or
        aspiration. It defaults to `lateral`, which is the field this method has always walked, so
        every existing caller is byte-identical.

        THE DEFECT THIS OPENS A DOOR FOR. OBSERVED, Pass C probe on Cole: "who else makes stuff
        like Filson" wrote `toward Filson`, the reply confirmed leaning into Filson, and the next
        drop served a Filson cap. The user asked who ELSE and got more of the same brand. Filson
        has five authored lateral neighbours and none of them were reachable from typed feedback,
        because nothing above this method could ask for them.

        TRANSITIVITY STAYS ON THE CHOSEN EDGE. A depth-2 budget walk means "a cheaper alternative
        to a cheaper alternative", not "a lateral neighbour of a cheaper alternative" — mixing edge
        types across hops would make the result unattributable to any question the user asked.
        Every live caller uses depth=1; depth>=2 is kept because it already existed.
        """
        depth = max(1, depth)
        field_name = self.EDGE_FIELDS.get(edge)
        if field_name is None:
            logger.debug(f"brand_graph: unknown edge type {edge!r}; no adjacencies returned")
            return []
        start = self.get_brand(slug)
        if start is None:
            return []
        # Use the canonical slug from the resolved record, not the user input —
        # the input may be an alias or full_name ("Alex Mill") that doesn't
        # match self.brands' keys directly.
        start_key = str(start.get("brand", slug)).strip().lower()

        visited: set[str] = {start_key}
        queue: deque[tuple[str, int]] = deque([(start_key, 0)])
        results: list[dict[str, Any]] = []

        while queue:
            current_key, current_depth = queue.popleft()
            if current_depth >= depth:
                continue
            current_record = self.brands.get(current_key)
            if current_record is None:
                continue
            for adj_slug in current_record.get(field_name, []) or []:
                if not isinstance(adj_slug, str):
                    continue
                adj_key = adj_slug.strip().lower()
                if adj_key in visited:
                    continue
                visited.add(adj_key)
                adj_record = self.brands.get(adj_key)
                if adj_record is None:
                    logger.debug(
                        f"brand_graph: adjacency {adj_slug!r} listed by {current_key!r} not found in graph; skipped"
                    )
                    continue
                results.append(adj_record)
                queue.append((adj_key, current_depth + 1))

        return results

    def get_by_tier(self, tier: str) -> list[dict[str, Any]]:
        """All brands at a given tier (entry / accessible / premium / luxury / streetwear / outdoor)."""
        if not isinstance(tier, str):
            return []
        target = tier.strip().lower()
        return [b for b in self.brands.values() if str(b.get("tier", "")).lower() == target]

    def filter_for_user(
        self,
        taste_directions: list[str] | None = None,
        budget_max: int | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        """Filter brands by user taste + budget + category.

        Returns brands whose `taste_directions` overlap with the input list
        (case-insensitive), whose `price_min` is <= `budget_max`, AND whose
        `skip_categories` does NOT contain the requested `category`. All
        three filters are optional and combine with AND semantics.

        `category` is a hard exclusion gate, not a positive filter — we
        check `skip_categories` (brand is bad at this) rather than
        `best_categories` (brand is great at this), so brands without a
        documented best/skip stance still surface for any category.
        """
        out: list[dict[str, Any]] = []
        taste_set = None
        if taste_directions:
            taste_set = {str(t).strip().lower() for t in taste_directions if isinstance(t, str)}
        normalized_category = category.strip().lower() if isinstance(category, str) and category.strip() else None
        for record in self.brands.values():
            if taste_set is not None:
                brand_directions = {
                    str(t).strip().lower() for t in record.get("taste_directions", []) or [] if isinstance(t, str)
                }
                if not (brand_directions & taste_set):
                    continue
            if budget_max is not None:
                price_min = record.get("price_min")
                if price_min is not None and price_min > budget_max:
                    continue
            if normalized_category is not None:
                skip = {str(c).strip().lower() for c in record.get("skip_categories", []) or [] if isinstance(c, str)}
                if normalized_category in skip:
                    continue
            out.append(record)
        return out

    def detect_brands_in_text(self, text: str, max_brands: int = 3) -> list[dict[str, Any]]:
        """Find brand mentions in `text`. Returns deduped records in
        first-appearance order, capped at `max_brands`.

        Uses word-boundary regex matching against (slug + full_name + every
        alias) for every brand, sorted longest-first so multi-word names win
        over their prefixes. Case-insensitive.

        False positives are possible when a single-word alias collides with
        common English ("gap year" → Gap brand). Curate aliases in
        brand_graph.jsonl if a specific alias proves noisy. The cost of a
        false positive is wasted prompt tokens, never wrong coaching — the
        LLM treats the injected context as optional grounding.
        """
        if not isinstance(text, str) or not text.strip() or not self.brands:
            return []
        regex = self._get_or_build_detection_regex()
        if regex is None:
            return []
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        # Folded on BOTH sides — the terms when the regex is built, the transcript here — or a
        # user who spells the brand the way the brand does would miss it (board id 8 P5).
        for raw_match in regex.findall(_fold_accents(text.lower())):
            record = self.get_brand(raw_match)
            if record is None:
                continue
            canonical = str(record.get("brand", "")).strip().lower()
            if not canonical or canonical in seen:
                continue
            seen.add(canonical)
            out.append(record)
            if len(out) >= max_brands:
                break
        return out

    def _get_or_build_detection_regex(self) -> re.Pattern[str] | None:
        """Compile a word-boundary alternation of every brand name we know
        about. Cached after first build. Returns None if the graph is empty.
        """
        if self._detection_regex is not None:
            return self._detection_regex

        terms: set[str] = set()
        for record in self.brands.values():
            slug = record.get("brand")
            if isinstance(slug, str) and slug.strip():
                # Slugs use underscores; allow either underscore or space in the
                # transcript to match (e.g. "alex_mill" matches "Alex Mill").
                terms.add(_fold_accents(slug.strip().lower().replace("_", " ")))
                terms.add(_fold_accents(slug.strip().lower()))
            full_name = record.get("full_name")
            if isinstance(full_name, str) and full_name.strip():
                terms.add(_fold_accents(full_name.strip().lower()))
            for alias in record.get("aliases") or []:
                if isinstance(alias, str) and alias.strip():
                    terms.add(_fold_accents(alias.strip().lower()))

        if not terms:
            return None

        # Sort longest-first so the alternation prefers "aime leon dore" over
        # "ami" when both could fire — re's leftmost-first semantics otherwise
        # picks the first listed alternative.
        ordered = sorted(terms, key=len, reverse=True)
        # Use lookarounds instead of \b. \b only matches at word/non-word
        # boundaries, which fails for patterns ending in a non-word char like
        # "A.P.C." (the final "." is non-word, followed by space — no \b).
        # `(?<!\w)X(?!\w)` requires there's no word character immediately
        # before / after the match, which works for both "uniqlo" and "A.P.C.".
        pattern = r"(?<!\w)(" + "|".join(re.escape(t) for t in ordered) + r")(?!\w)"
        self._detection_regex = re.compile(pattern)
        return self._detection_regex


def get_brand_graph() -> BrandGraph:
    """Lazy singleton. First call loads from the default path."""
    global _singleton
    if _singleton is None:
        _singleton = BrandGraph()
    return _singleton


# Fallback vocabulary — the ten values the graph carries today. Used ONLY when the graph is
# unreachable, so a prompt still names a real vocabulary and a validator still rejects invented
# tags rather than accepting anything. Deliberately NOT the primary source: the graph is.
_TASTE_DIRECTION_FALLBACK: tuple[str, ...] = (
    "athletic",
    "casual-default",
    "classic",
    "creative",
    "fashion-forward",
    "minimalist",
    "outdoor",
    "prep",
    "streetwear",
    "workwear",
)


def taste_direction_vocabulary() -> list[str]:
    """The distinct `taste_directions` values the brand graph actually carries, sorted.

    R3 Pass D (P-D1). ONE definition, because this vocabulary is about to have two consumers
    that must not drift: the extraction prompt (which tells the model what it may choose from)
    and the code-side validator (which drops anything the model returns outside it). If those
    two disagree, the model is offered a tag and then silently stripped of it — a failure that
    looks exactly like the model ignoring instructions.

    Read from the graph rather than hardcoded so the vocabulary tracks the data. Falls back to
    the ten known values if the graph is unreachable — never to an empty list, which would make
    the validator reject every tag and reproduce P-D1 through a new door.
    """
    try:
        tags = {
            str(t).strip().lower()
            for rec in getattr(get_brand_graph(), "brands", {}).values()
            for t in (rec.get("taste_directions") or [])
            if isinstance(t, str) and str(t).strip()
        }
        if tags:
            return sorted(tags)
    except Exception as e:  # offline / unreadable graph — fall back, never return empty
        logger.warning("taste_direction_vocabulary: brand graph unavailable (%s); using fallback", e)
    return list(_TASTE_DIRECTION_FALLBACK)


def brand_slug(value: Any) -> str:
    """The canonical brand-graph SLUG for a free-text brand name, or "" if off-graph.

    R3 Pass E (Ruling 1 / P-D3). ONE resolver, because the "is this the same brand" question is
    about to have a new consumer — the continuous signal ledger — and it must key on exactly what
    the rerank looks up. A score written under "Taylor Stitch" and read under "taylor_stitch" is
    not an error anywhere; it is a miss, and a miss is indistinguishable from "no signal". That is
    the silent-failure class this pass has now hit four times.

    Delegates to `get_brand`, so it inherits the whole chain: direct slug, normalized slug, then
    the alias index over `full_name` + authored aliases. Returns the record's canonical `brand`
    key rather than the normalized input, so two spellings that resolve to one record produce one
    slug.

    OFF-GRAPH RETURNS "" DELIBERATELY, and callers must not fall back to the raw string. The
    display-name guessers in `harness/brands.py` emit a leading proper token when they cannot do
    better ("Bridger Jeans" -> "Bridger", "Waxed Trucker Jacket" -> "Waxed") and the bare source
    when even that fails. Keying a score on those would attach a user's signal to a retailer or to
    an adjective — re-opening the retailer-as-brand defect `resolve_brand` exists to close.
    """
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        rec = get_brand_graph().get_brand(value)
    except Exception as e:  # offline / unreadable graph — off-graph, never raise into a sort key
        logger.warning("brand_slug: brand graph unavailable (%s); treating %r as off-graph", e, value[:40])
        return ""
    if not rec:
        return ""
    return str(rec.get("brand") or "").strip().lower()
