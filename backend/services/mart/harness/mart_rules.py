"""Mart-actionable knowledge rules — the bridge that lets the mart ACT on the
knowledge layer's fit/silhouette opinions (board #88).

The coaching layer already knows "men's skinny jeans read dated in 2026" and Haiku
obeys it; the mart never saw it, so a slim-fit chino could still surface in the feed
(the board #90 miss). This module closes that gap: it reads the same opinions and
turns them into a deterministic query transform.

A rule is any knowledge entry carrying a `mart_rule` block:
    mart_rule: {
      applies_to: {categories: [<canonical slug>...], gender_scope: men|women|unisex},
      fit_default:   <cut>,          # from fit_vocab.CUTS  (the silhouette to prefer)
      query_hint:    <str>,          # folded into the SerpAPI query, e.g. "straight fit"
      exclude_terms: [<str>...],     # result titles hitting these are dropped/deranked
    }

Rules are read from ONE source — entries.jsonl, the curated corpus the coaching layer
also loads (board #103). This mirrors the brand graph exactly: brand_graph.py loads only
brand_graph.jsonl, and knowledge_staging.jsonl is a TRANSIENT intake buffer, never read
live. Eura's rule sourcer (step B) proposes into staging; knowledge_merge lands the valid
ones into entries.jsonl (so they go live locally, uncommitted, like the staged brands in
brand_graph.jsonl); open_knowledge_pr carries that onto main for the human vet. A rule is
"live" exactly when it sits in entries.jsonl — staging never shapes a real feed.

The live coaching loader ignores the mart_rule block; only the mart reads it. This is
intentionally a DETERMINISTIC consumer — it carries the trend currency. The feed judge
stays rule-independent (board #95/#96), so it can be an honest check that this worked.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from services.fashion.fit_vocab import is_cut, is_gender_scope

_DATA = Path(__file__).resolve().parents[2] / "fashion" / "data"
# ONE live source — the curated corpus. Staging is a transient intake buffer (written
# by the rule sourcer, landed via knowledge_merge), never read live. Mirrors the brand
# graph, where brand_graph.py loads only brand_graph.jsonl.
_SOURCES = ("entries.jsonl",)


@dataclass(frozen=True)
class MartRule:
    """One mart-actionable knowledge rule, normalized for query-shaping."""

    rule_id: str
    categories: frozenset[str]
    gender_scope: str  # men | women | unisex
    fit_default: str | None
    query_hint: str
    exclude_terms: tuple[str, ...]
    staged: bool  # True = from staging (not human-merged), False = from entries.jsonl

    def applies_to(self, category: str, gender: str) -> bool:
        """A rule fires when the Need's category matches AND the gender scope allows it.
        A men-scoped rule never applies to a women's account (and vice versa); a
        unisex rule applies to either."""
        if category.strip().lower() not in self.categories:
            return False
        return self.gender_scope == "unisex" or self.gender_scope == (gender or "").strip().lower()


@dataclass
class ShapedQuery:
    """The result of applying the matching rules to a Need's query."""

    query: str
    exclude_terms: tuple[str, ...] = ()
    applied: tuple[str, ...] = ()  # rule_ids that fired — for logging / measurement
    fit_default: str | None = None
    # rule_ids whose fit_default + query_hint were suppressed because the user's own taste
    # names a contradicting cut (CD Pass D). Their exclude_terms still apply. Diagnostics.
    fit_suppressed: tuple[str, ...] = ()


def _coerce_rule(entry: dict[str, Any], *, staged: bool) -> MartRule | None:
    """Pull a MartRule out of a knowledge entry, or None if it has no/invalid block.
    Validation is lenient-but-safe: an invalid cut or gender is dropped (logged by the
    caller's count), never crashes the feed."""
    block = entry.get("mart_rule")
    if not isinstance(block, dict):
        return None
    applies = block.get("applies_to") or {}
    cats = applies.get("categories") or []
    gender = (applies.get("gender_scope") or "").strip().lower()
    if not cats or not is_gender_scope(gender):
        return None
    fit_default = block.get("fit_default")
    if fit_default is not None and not is_cut(fit_default):
        fit_default = None  # unknown cut — ignore the default, keep the rest of the rule
    excludes = [str(t).strip().lower() for t in (block.get("exclude_terms") or []) if str(t).strip()]
    return MartRule(
        rule_id=str(entry.get("rule") or entry.get("id") or "unknown"),
        categories=frozenset(str(c).strip().lower() for c in cats if str(c).strip()),
        gender_scope=gender,
        fit_default=fit_default,
        query_hint=str(block.get("query_hint") or "").strip(),
        exclude_terms=tuple(dict.fromkeys(excludes)),  # dedup, preserve order
        staged=staged,
    )


_cache: list[MartRule] | None = None


def load_rules(*, force: bool = False) -> list[MartRule]:
    """Load + cache all mart rules from both sources. Missing files are skipped."""
    global _cache
    if _cache is not None and not force:
        return _cache
    rules: list[MartRule] = []
    for name in _SOURCES:
        path = _DATA / name
        if not path.exists():
            continue
        staged = name != "entries.jsonl"
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            rule = _coerce_rule(entry, staged=staged)
            if rule is not None:
                rules.append(rule)
    _cache = rules
    return rules


def rules_for(category: str, gender: str) -> list[MartRule]:
    """All rules that fire for this Need's category + account gender."""
    return [r for r in load_rules() if r.applies_to(category, gender)]


def _strip_excluded(query: str, exclude_terms: tuple[str, ...]) -> str:
    """Drop whole whitespace tokens that contain a banned cut word (hyphens read as
    spaces, word-bounded). Stops a generator-supplied 'slim-fit' from surviving right
    next to an appended 'straight fit' (board #101). Only ruled categories reach here,
    where 'slim'/'skinny' is always the dated cut — so dropping the token is safe."""
    if not exclude_terms:
        return query
    kept = [
        tok
        for tok in query.split()
        if not any(re.search(rf"\b{re.escape(term)}\b", tok.lower().replace("-", " ")) for term in exclude_terms)
    ]
    return " ".join(kept)


def shape_query(query: str, category: str, gender: str, *, taste: str = "", append_hint: bool = True) -> ShapedQuery:
    """Apply matching rules to a Need's query: STRIP any contradicting dated cut the
    query already carries, then append the rule's query_hint, and collect its
    exclude_terms for the post-fetch drop. No matching rule -> the query is returned
    byte-identical (an un-ruled Need's search is unchanged). The hint is only appended
    when absent, so 'mens straight fit jeans' doesn't gain a second 'straight fit'.

    `taste` is the user's free-text taste_identity, and it OVERRIDES a rule's silhouette
    opinion when the two disagree (CD Pass D). A mart_rule is scoped by {categories,
    gender_scope} and nothing else, so the men's "default to straight" trousers rule fired on
    EVERY man — including one whose stated taste is "streetwear, baggy fits". That appended
    "straight fit" to his baggy query, producing a self-contradicting search string.

    When the taste names a cut that contradicts a rule's fit_default, that rule's fit_default
    and query_hint are suppressed. Its `exclude_terms` are KEPT: those encode a trend opinion
    ("skinny reads dated"), which is true for the streetwear user too — he wants baggy, not
    skinny. So he loses the straight-fit steer and keeps the anti-skinny floor.

    Defaults to `taste=""` -> no cut named -> nothing suppressed, so every existing caller and
    the frozen fixtures are byte-identical.

    `append_hint=False` keeps everything EXCEPT the appended query_hint: the exclude strip, the
    exclude_terms and fit_default (so the post-fetch fit guard still arms). Used when the user
    named a brand — "zara pants" became "mens zara pants straight fit", a query Google Shopping
    has no results for, and a zero-result SerpAPI search is its slowest (measured 54s against a
    25s shop budget), so the turn timed out instead of shopping."""
    matched = rules_for(category, gender)
    if not matched:
        return ShapedQuery(query=query)
    from services.fashion.fit_vocab import contradicts_cut, looser_taste_cut, query_hint_for

    excludes: list[str] = []
    hints: list[str] = []
    applied: list[str] = []
    suppressed: list[str] = []
    fit_default: str | None = None
    for r in matched:
        applied.append(r.rule_id)
        excludes.extend(r.exclude_terms)  # the trend floor survives a taste override
        # The user's own words beat the category default when they name an opposing cut.
        if r.fit_default and contradicts_cut(taste, r.fit_default):
            suppressed.append(r.rule_id)
            # Directional re-steer (CD Pass B): when the taste names a single LOOSER cut, re-point
            # the default to it and steer the query toward it — arming the fit guard for the user's
            # OWN silhouette instead of leaving it disarmed (fit_default=None had let a straight jean
            # survive a baggy user, since the guard is gated on a non-None default). A tighter or
            # ambiguous taste returns None here and falls through to a plain suppression: the tight
            # side stays governed by the rule's exclude_terms trend floor, never a taste-driven steer.
            retarget = looser_taste_cut(taste, r.fit_default)
            if retarget is not None:
                if hint := query_hint_for(retarget):
                    hints.append(hint)
                if fit_default is None:
                    fit_default = retarget
            continue
        if r.query_hint:
            hints.append(r.query_hint)
        if fit_default is None:
            fit_default = r.fit_default
    excludes_t = tuple(dict.fromkeys(excludes))
    q = _strip_excluded(query, excludes_t)  # (b) remove the contradicting cut first
    q_lower = q.lower()
    for hint in dict.fromkeys(hints) if append_hint else ():
        if hint.lower() not in q_lower:
            q = f"{q} {hint}".strip()
            q_lower = q.lower()
    return ShapedQuery(
        query=q,
        exclude_terms=excludes_t,
        applied=tuple(applied),
        fit_default=fit_default,
        fit_suppressed=tuple(suppressed),
    )


def violates_exclude(title: str, exclude_terms: tuple[str, ...]) -> bool:
    """True if a product title contains any exclude term as a WHOLE WORD/phrase
    (case-insensitive). Word-bounded so 'slim' doesn't fire inside an unrelated word,
    while multi-word terms like 'slim fit' / 'spray-on' still match. Used to drop
    rule-violating results after fetch."""
    if not exclude_terms:
        return False
    low = title.lower()
    return any(re.search(rf"\b{re.escape(term)}\b", low) for term in exclude_terms)


def fit_guidance(gender: str) -> str:
    """A prompt-ready summary of the fit rules for this gender, so the need-generator
    can be made rule-aware and stop emitting dated cuts at the source (board #88 (a) /
    #101). Empty string when no rule applies -> the generator prompt is unchanged."""
    g = (gender or "").strip().lower()
    seen: set[tuple[str, str | None]] = set()
    parts: list[str] = []
    for r in load_rules():
        if r.gender_scope not in ("unisex", g):
            continue
        cats = "/".join(sorted(r.categories))
        key = (cats, r.fit_default)
        if key in seen:
            continue
        seen.add(key)
        avoid = ", ".join(r.exclude_terms)
        if r.fit_default:
            parts.append(f"{cats} -> default to {r.fit_default}, never {avoid}")
        elif avoid:
            parts.append(f"{cats} -> never {avoid}")
    return "; ".join(parts)
