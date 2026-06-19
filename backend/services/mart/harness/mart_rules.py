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

Rules are read from TWO sources, identically (board: A reads staging, B writes it):
  - entries.jsonl           the merged, human-approved corpus (Marcus's lane)
  - knowledge_staging.jsonl proposed-but-unmerged rules — the seed file for A, and the
                            knowledge-sourcer's staging output for B. NOT human-vouched.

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
_SOURCES = ("entries.jsonl", "knowledge_staging.jsonl")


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


def shape_query(query: str, category: str, gender: str) -> ShapedQuery:
    """Fold matching rules' query_hints into the query and collect their exclude_terms.
    No matching rule -> the query is returned byte-identical (so an un-ruled Need's
    search is unchanged). The hint is only appended when its words aren't already in the
    query, so 'mens straight fit jeans' doesn't become '... straight fit straight fit'."""
    matched = rules_for(category, gender)
    if not matched:
        return ShapedQuery(query=query)
    q = query
    q_lower = q.lower()
    excludes: list[str] = []
    applied: list[str] = []
    fit_default: str | None = None
    for r in matched:
        applied.append(r.rule_id)
        excludes.extend(r.exclude_terms)
        if fit_default is None:
            fit_default = r.fit_default
        if r.query_hint and r.query_hint.lower() not in q_lower:
            q = f"{q} {r.query_hint}".strip()
            q_lower = q.lower()
    return ShapedQuery(
        query=q,
        exclude_terms=tuple(dict.fromkeys(excludes)),
        applied=tuple(applied),
        fit_default=fit_default,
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
