"""Rejection lexicon — resolve an ABSTRACT rejection to a concrete set of brands and merchants.

WHY THIS EXISTS (R3 Pass B, Step 14 / Problem 7). A user rejection reaches the search path as a
free-text term, and the only resolver it ever had was `brand_gate._parse_taste`, which maps text to
brand-graph *taste directions*. That works for a taste rejection ("no streetwear" -> the streetwear
tag -> every streetwear brand leaves the pool) and resolves to the EMPTY SET for anything that is
not a taste direction. Measured on the shipped code:

    _parse_taste("fast fashion") -> set()
    _parse_taste("trendy")       -> set()

So an abstract rejection pruned nothing, demoted nothing and dropped nothing. It survived only as
one line in the need-generation prompt, which the model is free to ignore — and did.

WHY NOT A BRAND-GRAPH FIELD (Marcus, board #3 D2). The obvious fix — a market-tier field on the
graph — was rejected on two findings. The graph's existing `tier` is a PRICE band, and `entry`
holds both `shein` and `uniqlo`, a brand Eura vouches hardest at that price; and the brands that
actually collapsed Richard's week 7 (Old Navy, Kohl's, Walmart) have no graph row at all, so a
graph-resolved rejection is blind to them by construction.

SHAPE. One JSONL row per abstract term:

    {"term": "fast fashion",
     "aliases": ["fast-fashion"],
     "brands":    ["shein", "hm", "zara"],     # brand-graph SLUGS -> pre-query pool exclusion
     "merchants": ["old navy", "kohls"],       # display NAMES     -> post-fetch drop
     "match": "any",                           # or "source_only"  -> see below
     "provenance": {...}}

`brands` and `merchants` are separate because they enforce at different points: a graph slug can be
cut from the brand pool BEFORE the search call (SerpAPI only), while a merchant name can only be
recognized in the results — which is also the hop that reaches locally-injected Shopify rows, since
the post-fetch stage runs downstream of the local-index search wrapper.

`match` guards the common-noun class. Brand names that are ordinary English words — `gap`, `cos`,
`next` — are whole words in real product copy ("Anti-Gap Waistband Chino", "Cos Bar"), so
word-bounding alone does not save them. A row marked `source_only` is tested against the source and
brand fields and never the title. This is the same escape hatch `domains._SOURCE_ONLY_CURATED_RESALE`
already uses for "GOAT" the marketplace vs "goat" the leather.

FOUNDER-AUTHORED. `data/rejection_lexicon.jsonl` follows the same rule as `brand_graph.jsonl` and
`entries.jsonl`: contents are Marcus's, CC proposes candidates as a worklist, and the file is
guarded by `.githooks/pre-commit` + the CI "Curated Data Guard" so it can never ride into an
unrelated commit. The file ships EMPTY — every function here degrades to "no expansion", which is
exactly today's behavior — so the machinery lands and stays inert until the rows are vouched.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MATCH_ANY = "any"
MATCH_SOURCE_ONLY = "source_only"

# Module-level singleton. None = not yet loaded; initialized lazily by get_rejection_lexicon().
_singleton: RejectionLexicon | None = None


def _norm(value: str) -> str:
    """Lowercase + collapse internal whitespace, so 'Fast  Fashion' and 'fast fashion' agree.
    Deliberately NOT the slug normalizer — lexicon keys are phrases, not slugs."""
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


class RejectionLexicon:
    """Abstract term -> concrete brands/merchants. Missing file => empty lexicon, never raises."""

    def __init__(self, path: Path | None = None) -> None:
        self.rows: dict[str, dict[str, Any]] = {}  # normalized term/alias -> row
        if path is None:
            path = Path(__file__).parent / "data" / "rejection_lexicon.jsonl"
        self._load(path)

    def _load(self, path: Path) -> None:
        if not path.exists():
            # INFO, not WARNING (unlike brand_graph, whose file always exists): until Marcus
            # authors the first rows the file is SUPPOSED to be absent, and the machinery is
            # designed to be inert without it. The consequence is still loud where it matters —
            # every rejection reports `resolved: false` in the gate trace.
            logger.info("rejection_lexicon: %s not present; no abstract rejections will resolve", path)
            return
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as e:
                # One malformed row must not take the feed down — skip it, keep the rest.
                logger.warning("rejection_lexicon: %s:%d is not valid JSON (%s); skipping", path.name, lineno, e)
                continue
            term = _norm(rec.get("term", ""))
            if not term:
                logger.warning("rejection_lexicon: %s:%d has no `term`; skipping", path.name, lineno)
                continue
            row = {
                "term": term,
                "brands": [str(b).strip().lower() for b in (rec.get("brands") or []) if str(b).strip()],
                "merchants": [_norm(m) for m in (rec.get("merchants") or []) if _norm(m)],
                "match": MATCH_SOURCE_ONLY if rec.get("match") == MATCH_SOURCE_ONLY else MATCH_ANY,
            }
            for key in (term, *(_norm(a) for a in (rec.get("aliases") or []))):
                if key:
                    self.rows[key] = row

    def resolve(self, term: str) -> dict[str, Any] | None:
        """The row for `term` (or one of its aliases), else None."""
        return self.rows.get(_norm(term))


def get_rejection_lexicon() -> RejectionLexicon:
    """Lazy singleton. First call loads from the default path."""
    global _singleton
    if _singleton is None:
        _singleton = RejectionLexicon()
    return _singleton


def expand_rejection(term: str, *, lexicon: RejectionLexicon | None = None) -> dict[str, Any]:
    """One term -> {"brands": [graph slugs], "merchants": [names], "match": ..., "resolved": bool}.

    An unknown term resolves to nothing and reports `resolved: False` — the caller records that
    rather than silently treating "no expansion" as "nothing to enforce". That distinction is the
    Problem 7 acceptance criterion.
    """
    lex = lexicon if lexicon is not None else get_rejection_lexicon()
    row = lex.resolve(term)
    if not row:
        return {"brands": [], "merchants": [], "match": MATCH_ANY, "resolved": False}
    return {
        "brands": list(row["brands"]),
        "merchants": list(row["merchants"]),
        "match": row["match"],
        "resolved": bool(row["brands"] or row["merchants"]),
    }


def expand_rejections(terms: Any, *, lexicon: RejectionLexicon | None = None) -> dict[str, dict[str, Any]]:
    """Every term in `terms` -> its expansion. Order-stable, blank terms skipped."""
    out: dict[str, dict[str, Any]] = {}
    for t in terms or []:
        key = str(t).strip()
        if key and key not in out:
            out[key] = expand_rejection(key, lexicon=lexicon)
    return out


def rejected_brand_slugs(terms: Any, *, lexicon: RejectionLexicon | None = None) -> set[str]:
    """Brand-graph slugs the given rejection terms resolve to — the PRE-QUERY pool exclusion set."""
    return {slug for exp in expand_rejections(terms, lexicon=lexicon).values() for slug in exp["brands"]}


def brand_display_names(slug: str) -> list[str]:
    """Matchable NAMES for a `brands` slug, for the post-fetch pass.

    Without this, a `brands` entry only ever reached the pre-query pool exclusion, and that
    silently under-enforces the authored data in two ways:

      1. A slug the brand graph does not carry does NOTHING AT ALL. Marcus's `fast fashion` row
         lists forever_21 / boohoo / primark / fashion_nova, none of which have a graph row — so
         four of its seven brands would have been inert.
      2. Even an in-graph slug (shein / hm / zara) is only pruned from the OR-filter. The gate
         requeries the open web whenever it has no coverage for a category, and that requery is
         unconstrained — so the rejected brand can come straight back with nothing left to stop it.

    Resolving the slug to its graph `full_name` + aliases (and, off-graph, to the de-underscored
    slug) lets the same authored row enforce on both paths without the author having to repeat
    every brand under `merchants`.
    """
    names: list[str] = []
    try:
        from services.fashion.brand_graph import get_brand_graph

        rec = get_brand_graph().brands.get(slug) or {}
        for candidate in [rec.get("full_name"), *(rec.get("aliases") or [])]:
            n = _norm(str(candidate or ""))
            if n and n not in names:
                names.append(n)
    except Exception:  # graph optional; fall through to the slug form
        pass
    fallback = _norm(slug.replace("_", " "))
    if fallback and fallback not in names:
        names.append(fallback)
    return names


def rejected_names(terms: Any, *, lexicon: RejectionLexicon | None = None) -> dict[str, dict[str, Any]]:
    """Per term: every matchable NAME it resolves to (merchants + brand display names), plus the
    row's match mode. This is what the post-fetch drop matches against."""
    out: dict[str, dict[str, Any]] = {}
    for term, exp in expand_rejections(terms, lexicon=lexicon).items():
        names = list(exp["merchants"])
        for slug in exp["brands"]:
            for n in brand_display_names(slug):
                if n not in names:
                    names.append(n)
        out[term] = {"names": names, "match": exp["match"], "resolved": exp["resolved"]}
    return out
