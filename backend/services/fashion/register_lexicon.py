"""Register lexicon — resolve an away term to the STYLE REGISTERS it dials down, and recognise a
register in a product's own words.

WHY THIS EXISTS (R5 Pass C, Problem 1). An away steer today reaches only the 109 curated brands.
`engine._candidate_score` has two axes and an off-graph candidate misses both: the BRAND axis is
`brand_scores.get(_score_slug(p), 0.0)` and `_score_slug` returns '' for anything off-graph, so it
scores 0.0 by dict-miss; the TAG axis reads `dirs`, which is populated ONLY by
`_graph_brand_index`, so an off-graph candidate has no tags and the lane term is never computed.

Measured, on the real sort, with Marcus post-pivot ("less rugged workwear"):

    tier +0  5.11 Tactical        Defender-Flex Cargo Pant      <- off-graph, unscored
    tier +0  Billings Army Navy   Ripstop Cargo Trouser         <- off-graph, unscored
    tier -2  Filson               Dry Tin Cloth Utility Pant    <- curated, demoted
    tier -2  Taylor Stitch        Camp Pant in Rugged Canvas    <- curated, demoted

The demote does not leak past the graph — it INVERTS across it. It lowers the two brands the user
was shown and leaves the two that are further into the lane he just rejected sitting above them.
Confirmed in the field: across Marcus's post-pivot arc the feed served a literal "5.11 Tactical
ABR Pro Cargo Pant", an Ariat Rebar work boot and an ESTABLO Moc Toe work boot, while Filson
disappeared entirely.

WHY A REGISTER AND NOT A GARMENT (CD board id 5, Ruling 1). `garment_vocab.canonical_garment` is
FAMILY level — measured, "5.11 Tactical ABR Pro Cargo Pant" and "Alex Mill Double Pleated Pant"
both return 'pant'. A garment-axis away cannot separate them and would demote the trouser it was
supposed to promote. The distinguishing words live in the TITLE: tactical, moc toe, square toe,
barefoot. A register is that vocabulary, and reading the product rather than the seller is the only
mechanism that behaves identically on a vouched brand and on a merchant nobody has ever heard of.
That matters because brand-graph expansion is deferred and Shopify has 2M+ vendors, so the block
has to work off-graph by construction.

SHAPE. One JSONL row per register:

    {"register": "tactical",
     "triggers": ["rugged workwear", "tactical"],   # user phrases that SELECT this register
     "tokens":   ["tactical", "duty belt"],         # product words that MATCH this register
     "provenance": {...}}

The two lists point in opposite directions and must not be merged: `triggers` are matched against
what the USER said, `tokens` against what the PRODUCT says. One register is reached by several
triggers ("rugged workwear" selects tactical + western + workwear_safety) and one trigger reaches
several registers, so the relation is many-to-many in both directions.

TOKENS ARE MATCHED BY `domains.matches_attribute`, NOT by substring, and that is load-bearing. It
carries number agreement (users say "work boots", copy says "Work Boot") and a NEGATION GUARD —
without which 7 of 8 measured negation cases false-dropped ("No-Logo Crew Neck", "Non-Tight
Relaxed Trouser"). A product advertising the ABSENCE of the thing is the best possible match for
someone who rejected it, and deleting it is the worst possible failure. Do not "simplify" this to
`in`.

TRIGGER LOOKUP IS CANONICALISED AT THE LOOKUP, reusing `rejection_lexicon._canon` — the same
wrapper-stripping, punctuation-folding, singularising identity, and deliberately the same one, so
there is one definition of "these two phrasings are the same rejection" rather than two that drift.
Per CD board id 5 ruling A3 it does NOT move into `mart._clean_term`: the ledger keeps the user's
own words because they are read back to them in the activity panel; only the LOOKUP forgives.

FOUNDER-AUTHORED, and the file may be absent. `data/register_lexicon.jsonl` follows the same rule
as `brand_graph.jsonl`, `entries.jsonl` and `rejection_lexicon.jsonl`. Every function here degrades
to "no registers" when the file is missing, which is byte-identical to pre-Pass-C behaviour — so
this module can land on the code branch while the data lands on its own branch, which is what the
curated-data guard requires.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from services.fashion.rejection_lexicon import _canon, _norm

logger = logging.getLogger(__name__)

# Module-level singleton. None = not yet loaded; initialized lazily by get_register_lexicon().
_singleton: RegisterLexicon | None = None


class RegisterLexicon:
    """Trigger phrase -> registers, and register -> product tokens. Missing file => empty, never
    raises."""

    def __init__(self, path: Path | None = None) -> None:
        self.tokens: dict[str, list[str]] = {}  # register -> product tokens
        self._by_trigger: dict[str, list[str]] = {}  # literal trigger -> registers
        self._by_canon: dict[str, list[str]] = {}  # canonicalised trigger -> registers
        self._load(path)

    def _load(self, path: Path | None) -> None:
        if path is None:
            path = Path(__file__).parent / "data" / "register_lexicon.jsonl"
        if not path.exists():
            logger.info("register_lexicon: %s not present; no registers will resolve", path)
            return
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as e:
                logger.warning("register_lexicon: %s:%d is not valid JSON (%s); skipping", path.name, lineno, e)
                continue
            register = _norm(rec.get("register", ""))
            if not register:
                logger.warning("register_lexicon: %s:%d has no `register`; skipping", path.name, lineno)
                continue
            toks = [_norm(t) for t in (rec.get("tokens") or []) if _norm(t)]
            if not toks:
                # A register with no tokens can never match a product. Keeping it would make an
                # away term report `resolved` while enforcing nothing, which is the Problem 7
                # failure mode wearing a new hat.
                logger.warning("register_lexicon: %r has no tokens; not indexed", register)
                continue
            self.tokens[register] = toks
            for trigger in rec.get("triggers") or []:
                lit, canon = _norm(trigger), _canon(trigger)
                if lit:
                    self._by_trigger.setdefault(lit, []).append(register)
                if canon:
                    self._by_canon.setdefault(canon, []).append(register)
        logger.info("register_lexicon: %d register(s), %d trigger(s)", len(self.tokens), len(self._by_trigger))

    def registers_for(self, term: str) -> list[str]:
        """The registers `term` selects, order-stable and deduped; [] when it selects none.

        Literal index first, then the canonicalised one — the same two-pass discipline as
        `RejectionLexicon.resolve`, and for the same reason: an authored trigger always resolves to
        its own registers, so canonicalisation can only ever turn a MISS into a hit and never
        change an answer that already existed.

        UNLIKE the rejection lexicon there is no ambiguity sentinel, because a trigger legitimately
        selects several registers — "rugged workwear" is meant to reach tactical, western AND
        workwear_safety. Multiple claims on one key are the feature here, not a collision.
        """
        out: list[str] = []
        for regs in (self._by_trigger.get(_norm(term)), self._by_canon.get(_canon(term))):
            for r in regs or []:
                if r not in out:
                    out.append(r)
            if out:  # literal hit wins outright; only fall through on a complete miss
                break
        return out

    def matches(self, fields: tuple[str, ...], registers: Any) -> list[str]:
        """Which of `registers` this product's (source, brand, title) claims.

        Order follows `registers` so a caller reading the first hit gets a stable answer.
        """
        from services.mart.harness.domains import matches_attribute

        hits: list[str] = []
        for register in registers or []:
            for token in self.tokens.get(_norm(register), ()):
                if matches_attribute(fields, token):
                    hits.append(register)
                    break
        return hits


def get_register_lexicon() -> RegisterLexicon:
    """Lazy singleton. First call loads from the default path."""
    global _singleton
    if _singleton is None:
        _singleton = RegisterLexicon()
    return _singleton


def resolve_registers(terms: Any, *, lexicon: RegisterLexicon | None = None) -> dict[str, list[str]]:
    """Every term in `terms` -> the registers it selects. Order-stable, blank terms skipped.

    Terms selecting NO register are still present with an empty list, so a caller can report
    "this away term reached no register" rather than having to infer it from absence — the same
    resolved-vs-silent distinction `expand_rejections` exists to preserve.
    """
    lex = lexicon if lexicon is not None else get_register_lexicon()
    out: dict[str, list[str]] = {}
    for t in terms or []:
        key = str(t or "").strip()
        if key and key not in out:
            out[key] = lex.registers_for(key)
    return out
