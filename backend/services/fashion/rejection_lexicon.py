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


# R5 Pass B (B2, CD board id 5 ruling A3). WRAPPER VOCABULARY — the content-free words a user puts
# AROUND a rejection. Stripping them is what lets an authored row reach a user who phrased it their
# own way, without authoring a row per phrasing.
#
# MEASURED GAP that motivated this: against the six shipped rows, 8 of 25 realistic phrasings
# resolved. `logo-heavy` is an authored alias and resolved; `logo-heavy stuff` did not. `too basic`
# is authored and resolved; `too flashy` is not authored and did not. `fast fashion brands` is
# authored; `fast-fashion brands` is not. The lexicon's CONTENT was fine — the lookup was literal.
#
# THE LISTS ARE DELIBERATELY SMALL AND CONTAIN NO GARMENT OR MATERIAL WORDS. That is the whole
# safety property. "flashy sneakers" must NOT resolve to the `flashy` row: the user constrained
# their rejection to a category, and expanding it to every flashy brand would prune far more than
# they asked for. Only words that carry no taste content at all may be dropped.
_WRAPPER_LEAD: frozenset[str] = frozenset(
    {
        # determiners
        "the",
        "a",
        "an",
        "all",
        "any",
        "some",
        "that",
        "those",
        "this",
        "these",
        # negation. Safe to drop ONLY here: this lexicon is consulted exclusively for terms the
        # user has already rejected, so "no logos" and "logos" are the same request. `nothing
        # flashy` and `no flashy` are both authored aliases today, which is this rule as data.
        "no",
        "not",
        "nothing",
        "never",
        "anything",
        # intensifiers
        "too",
        "very",
        "really",
        "so",
        "overly",
        "super",
        "big",
        "loud",
        "excessive",
        "excessively",
    }
)
_WRAPPER_TAIL: frozenset[str] = frozenset(
    {
        "stuff",
        "things",
        "thing",
        "brands",
        "brand",
        "pieces",
        "piece",
        "items",
        "item",
        "clothes",
        "clothing",
        "gear",
        "looks",
        "look",
        "vibes",
        "vibe",
        "styles",
        "style",
        "details",
        "detail",
        "aesthetic",
        "aesthetics",
    }
)


def _canon(value: str) -> str:
    """The wrapper-insensitive identity of a lexicon phrase. '' when nothing contentful is left.

    Folds punctuation to space (so `fast-fashion` and `fast fashion` agree), strips leading and
    trailing wrapper words, and singularises. Applied to BOTH the authored keys and the incoming
    term — normalising only the query would fix `logo-heavy stuff` against the `logo-heavy` alias
    and still miss `logo heavy` against it, and which side carries the hyphen is arbitrary.
    """
    t = re.sub(r"[^a-z0-9 &]+", " ", _norm(value))
    toks = t.split()
    while toks and toks[0] in _WRAPPER_LEAD:
        toks.pop(0)
    while toks and toks[-1] in _WRAPPER_TAIL:
        toks.pop()
    # Bare plural fold. Bounded at >3 chars and skips a doubled `s` so `basics`->`basic` and
    # `logos`->`logo` while `dress` and `less` are untouched.
    toks = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in toks]
    return " ".join(toks)


# Sentinel for a canon key two different rows both claim. Not a row, never returned.
_AMBIGUOUS: dict[str, Any] = {"term": "\x00ambiguous"}


class RejectionLexicon:
    """Abstract term -> concrete brands/merchants. Missing file => empty lexicon, never raises."""

    def __init__(self, path: Path | None = None) -> None:
        self.rows: dict[str, dict[str, Any]] = {}  # normalized term/alias -> row
        # R5 Pass B (B2): the wrapper-insensitive index, built from the SAME authored keys. Kept
        # separate from `rows` rather than merged into it so the literal index stays exactly what it
        # was — an exact hit can never be changed or shadowed by this, because `resolve` tries
        # `rows` first and only falls through on a miss.
        self._canon_rows: dict[str, dict[str, Any]] = {}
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
                # R4 Pass C (C3): PER-NAME source-only, naming individual merchants or brand slugs
                # that must never be title-matched even though the ROW is `match: any`. Optional and
                # absent from every existing row, so this is an entry extension rather than a
                # mechanism change and today's data behaves identically.
                "source_only": [_norm(n) for n in (rec.get("source_only") or []) if _norm(n)],
            }
            for key in (term, *(_norm(a) for a in (rec.get("aliases") or []))):
                if key:
                    self.rows[key] = row
                    self._index_canon(key, row)

    def _index_canon(self, key: str, row: dict[str, Any]) -> None:
        """Index one authored key under its wrapper-insensitive form, refusing collisions.

        A canon key that two DIFFERENT rows both claim identifies neither of them, so it is dropped
        rather than resolved to whichever row loaded last — the same ruling `_resolve_card` took for
        an ambiguous card ref (board #6 P2). Today's six rows produce six distinct canon keys, so
        this is a guard on future authoring rather than a live branch; it exists because the failure
        it prevents is silent and the file is edited by hand.
        """
        canon = _canon(key)
        if not canon:
            return
        existing = self._canon_rows.get(canon)
        if existing is not None and existing["term"] != row["term"]:
            logger.warning(
                "rejection_lexicon: %r canonicalizes to %r, already claimed by %r — not indexed",
                key,
                canon,
                existing["term"],
            )
            self._canon_rows[canon] = _AMBIGUOUS
            return
        if existing is _AMBIGUOUS:
            return
        self._canon_rows[canon] = row

    def resolve(self, term: str) -> dict[str, Any] | None:
        """The row for `term` (or one of its aliases), else None.

        R5 Pass B (B2). Two passes: the LITERAL index exactly as before, then the wrapper-insensitive
        one. Literal first is load-bearing — an authored key always resolves to its own row and this
        can only ever turn a MISS into a hit, never change an existing answer.

        This is where canonicalisation lives, and deliberately NOT in `mart._clean_term` (CD board
        id 5, ruling A3). `_clean_term` is the choke point on the way INTO the ledger, and the ledger
        is read back to the user in the activity panel — canonicalising there would show them a
        rejection they did not phrase. The ledger keeps the user's words; the LOOKUP is what
        forgives them. Two users phrasing the same rejection differently each see their own words
        and both get the same brands pruned.
        """
        row = self.rows.get(_norm(term))
        if row is not None:
            return row
        row = self._canon_rows.get(_canon(term))
        return None if row is None or row is _AMBIGUOUS else row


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
        return {"brands": [], "merchants": [], "match": MATCH_ANY, "source_only": [], "resolved": False}
    return {
        "brands": list(row["brands"]),
        "merchants": list(row["merchants"]),
        "match": row["match"],
        "source_only": list(row["source_only"]),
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
    """Per term: every matchable NAME it resolves to (merchants + brand display names), the row's
    match mode, and the subset of those names the row marked source-only. This is what the
    post-fetch drop matches against.

    `names_source_only` (R4 Pass C, C3) is the per-NAME half of the match decision. `match` is a
    per-ROW flag, so a row mixing a common-noun name with safe ones cannot be authored correctly —
    the shipped `fast fashion` row is `match: any` and lists `gap` among sixteen names, which was
    measured deleting "Anti-Gap Waistband Stretch Chino" and two more. Marking one name here fixes
    that name without weakening the other fifteen, which flipping the whole row to `source_only`
    was measured doing (it loses "H&M Regular Fit Cotton Tee" sourced from Nordstrom, where the
    brand field is empty and the name exists only in the title).

    A source-only entry may name a MERCHANT or a brand SLUG. A slug propagates to every display
    name it expands to, so an author marks `hm` once rather than having to list `h&m` / `h and m` /
    `hennes` — the whole reason `brand_display_names` exists in the first place.

    ADDITIVE: `names` and `match` are unchanged, so every existing caller keeps working and a row
    without `source_only` produces a byte-identical result.
    """
    out: dict[str, dict[str, Any]] = {}
    for term, exp in expand_rejections(terms, lexicon=lexicon).items():
        marked = set(exp.get("source_only") or [])
        names = list(exp["merchants"])
        src_only = [m for m in exp["merchants"] if m in marked]
        for slug in exp["brands"]:
            display = brand_display_names(slug)
            slug_marked = _norm(slug) in marked or _norm(slug.replace("_", " ")) in marked
            for n in display:
                if n not in names:
                    names.append(n)
                if (slug_marked or n in marked) and n not in src_only:
                    src_only.append(n)
        out[term] = {
            "names": names,
            "names_source_only": src_only,
            "match": exp["match"],
            "resolved": exp["resolved"],
        }
    return out
