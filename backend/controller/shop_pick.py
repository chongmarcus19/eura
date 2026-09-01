"""C2 — WHICH of the shown products a purchase request is about.

`0ce28fd8` is the motivating instance and the shape is worth stating exactly, because the turn
that ships the wrong link is not the turn that lost the referent:

    T1  she shows five hoodies and asks "more graphic-forward, or keep it subtle like the Wrangler?"
    T2  "yeah that one -- does anyone have it under two hundred"        <- the deictic, unresolved
    T3  (a temporary hiccup)
    T4  "ok, send me the link"
        "The Stussy motif hoodie is right there on your screen. $140, direct from Stussy."

Nothing resolved "that one". The Stussy is simply what she narrated first and what the LLM had
most salient; `_purchase_fallback_line` would have picked it too, by `products[0]`. So the user
who meant the Wrangler is sent a link for a hoodie costing more than twice as much, in a sentence
with no hedge in it. THERE IS NO PRODUCT-ID RESOLUTION ANYWHERE: `_SHOP_STASH_FIELDS` carries no
id and no index, and the deictic is resolved -- when it is resolved at all -- by the model against
a rendered list in the prompt.

THE RULE IS NOT "ALWAYS ASK". A clarification on a turn whose referent is perfectly clear is worse
than the defect, because it costs a turn on every legitimate purchase. So resolution is attempted
from three places first, in descending strength, and only a genuine tie asks:

  1. HIS WORDS       "send me the stussy link" names exactly one row. He resolved it himself.
  2. HER LAST TURN   if she named exactly one row last turn, the deictic points at it -- this is
                     the ordinary case ("the Wrangler's your pick" / "send me the link") and
                     leaving it out would have the rule nag on the most common good path.
  3. A STASH OF ONE  nothing to be ambiguous between.

Only then: ambiguous. And ambiguity asks ONCE -- `shop_pick_clarified` fails the rule open on the
second pass, because a user who answers a clarification and still cannot be resolved needs a link,
not a second question. Failing open lands on the existing behaviour, which is where we started.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

#: Words that carry no product identity. A row matches on the tokens LEFT after these come out,
#: so "hoodie" cannot resolve a stash of five hoodies and "the" cannot resolve anything.
_STOP = frozenset(
    """
    a an the this that these those it its one ones link links url page site send me my your his her
    get buy purchase cop order grab take show find where can i you it's ok okay yeah yes sure please
    just and or but for with from at on in to of under over about around still now then
    hoodie hoodies shirt shirts tee tees jacket jackets pants trousers jeans shoes sneakers boots
    coat coats sweater sweaters cardigan blazer chinos shorts belt bag hat cap scarf socks
    dollars dollar bucks price cheaper cheapest expensive size sizing fit
    """.split()
)

_WORD_RE = re.compile(r"[a-z0-9À-ɏ&']+", re.I)


def _norm(tok: str) -> str:
    """Fold to the form a person would type. Both halves are load-bearing on the ONE instance:
    "send me the stussy link" has to reach `Stussy`, and "the Wrangler's your pick" has to reach
    `Wrangler` -- without the fold and the possessive strip the resolver asked a clarification on
    two turns whose referent was completely explicit, which is the failure mode that makes a rule
    like this worse than nothing."""
    t = unicodedata.normalize("NFKD", tok.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return t[:-2] if t.endswith("'s") else t


def _words(text: str) -> set[str]:
    return {_norm(t) for t in _WORD_RE.findall(text or "")}


def _row_tokens(row: dict) -> set[str]:
    """The tokens that could identify this row: brand, retailer and title, minus the generic ones.

    Price is handled separately -- as a number it is a strong identifier ("the $63 one") and as a
    token it collides with every other price in the stash.
    """
    text = " ".join(str(row.get(k) or "") for k in ("brand", "source", "title"))
    return {t for t in _words(text) if t not in _STOP and len(t) > 2}


def _price_ints(row: dict) -> set[str]:
    raw = str(row.get("price") or "")
    return {m.split(".")[0] for m in re.findall(r"\d+(?:\.\d+)?", raw)}


def _rows_named_in(text: str, stash: list[dict]) -> list[int]:
    """Indices of the stash rows that `text` names. Distinctive tokens only -- a token shared by
    two rows identifies neither, which is what makes this a resolver rather than a first-match."""
    if not text:
        return []
    said = _words(text)
    said_nums = {t for t in said if t.isdigit()}
    per_row = [_row_tokens(r) for r in stash]
    shared = {t for i, a in enumerate(per_row) for j, b in enumerate(per_row) if i != j for t in (a & b)}
    hits = []
    for i, row in enumerate(stash):
        distinctive = (per_row[i] - shared) & said
        if distinctive or (said_nums & _price_ints(row)):
            hits.append(i)
    return hits


def resolve_shop_pick(
    user_input: str,
    stash: list[dict] | None,
    *,
    her_last_turn: str = "",
) -> tuple[dict | None, bool]:
    """`(row, ambiguous)`. Never raises: a resolver that costs a purchase turn is worse than the bug.

    `ambiguous` True means the caller should ask once and not guess. `row` None with `ambiguous`
    False means there is nothing to resolve against at all (no stash), which is the pre-existing
    path and is left exactly as it was.
    """
    try:
        rows = [r for r in (stash or []) if isinstance(r, dict)]
        if not rows:
            return None, False
        if len(rows) == 1:
            return rows[0], False

        his = _rows_named_in(user_input or "", rows)
        if len(his) == 1:
            return rows[his[0]], False
        if len(his) > 1:
            return None, True  # he named two of them; that is the clearest possible ambiguity

        hers = _rows_named_in(her_last_turn or "", rows)
        if len(hers) == 1:
            return rows[hers[0]], False

        return None, True
    except Exception:  # noqa: BLE001
        return None, False


def clarification_line(stash: list[dict] | None) -> str:
    """One question, naming two rows so it is answerable in a word.

    Named rather than numbered ("the first one") on purpose: this is a voice product and an ordinal
    over a list he heard thirty seconds ago is a memory test. Brand is the handle people use.
    """
    rows = [r for r in (stash or []) if isinstance(r, dict)]
    names = []
    for r in rows:
        n = str(r.get("brand") or r.get("source") or "").strip()
        if n and n.lower() not in [x.lower() for x in names]:
            names.append(n)
        if len(names) == 2:
            break
    if len(names) == 2:
        # NO EM DASH: this is built after the rewrite chain, out of reach of
        # `reduce_em_dash_density`, so the ban is honoured at the source.
        return f"Which one, the {names[0]} or the {names[1]}?"
    if len(names) == 1:
        return f"The {names[0]}?"
    return "Which one of those?"
