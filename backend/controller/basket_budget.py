"""C1 — a total budget is a BASKET, and she was spending it twice.

`find_me_pieces`: $400 total, two gaps. Each category was searched at a $400 ceiling
independently, and she recommended the Percival at $185 plus the Beckett Simonon at $269 —
**$454, over a budget he stated.**

THE REASONING WAS NEVER WRONG. She did correct arithmetic on a different pair in the same run
($309, $91 left). The retrieval simply never knew about the constraint: `shop_budget_max` is a
per-search ceiling, the second search reads the same session value the first one did, and
nothing subtracts.

SO THE FIX IS ALLOCATION BEFORE RETRIEVAL, and the allocation is not a guess. A basket's second
ceiling is what is LEFT — total minus what she has already put in it — which needs no assumption
about how a blazer and a pair of shoes ought to split $400. Splitting evenly would be a guess,
and a wrong one: the two gaps in the wave's own case are worth $185 and $269.

WHAT COUNTS AS SPENT is the pick she NARRATED, not every product the search returned. She
recommends one thing per gap; the rest of the card set is inventory she showed and did not
endorse, and counting it would drive the remaining budget to zero after one search.

Pure, stdlib only, never raises — the same contract as `invention.py`, and for the same reason:
the handler calls it on the live shop path and a probe scores it offline.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = [
    "allocate_remaining",
    "asserts_it_fits",
    "offers",
    "overspending_combinations",
    "parse_price",
    "spent_on",
    "stated_total",
]

#: "$185", "185", "£185.00", "185 USD". The stash stores whatever the retailer gave us.
_PRICE_RE = re.compile(r"(\d[\d,]*(?:\.\d{1,2})?)")


def parse_price(value: Any) -> float | None:
    """A number, or None. Never raises, and None is not zero — a pick whose price we could not
    read must not read as free, because free is the answer that lets the basket overspend."""
    try:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return float(value)
        m = _PRICE_RE.search(str(value).replace(",", ""))
        return float(m.group(1)) if m else None
    except Exception:  # noqa: BLE001
        return None


def spent_on(stash: Any) -> float | None:
    """What the last search actually committed: the price of the pick she narrated first.

    None when the stash is empty or its top pick has no readable price. None PROPAGATES —
    `allocate_remaining` returns the untouched total rather than guessing — because a budget
    silently tightened on an unreadable price would deflect a search for the wrong reason, and
    a search that returns nothing is worse than one that returns something slightly dear.
    """
    try:
        if not isinstance(stash, (list, tuple)) or not stash:
            return None
        top = stash[0]
        return parse_price(top.get("price") if isinstance(top, dict) else None)
    except Exception:  # noqa: BLE001
        return None


def allocate_remaining(total: Any, stash: Any, *, floor: float = 25.0) -> float | None:
    """The ceiling for the NEXT search in the same basket.

    Returns None when there is nothing to allocate against — no total, or no readable spend —
    and the caller then keeps today's behaviour exactly.

    `floor` stops the second search being handed an unusable ceiling. If $380 of a $400 basket
    is gone, a $20 search returns nothing and she deflects; the honest answer there is to search
    at the floor and let her say it is tight, which is a conversation, where an empty result is
    a dead end.
    """
    try:
        cap = parse_price(total)
        if cap is None:
            return None
        used = spent_on(stash)
        if used is None:
            return None
        return max(float(floor), cap - used)
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# C1, second scope — the combination she OFFERED, not the one she settled on
# ---------------------------------------------------------------------------

#: BOARD #172. The wave report said "no combination exceeds the stated total in any run" and
#: that was true of the FINAL SELECTED BASKET. Two of the three runs offer combinations that do:
#:
#:   r3 T4  "The Beckett Simonon Nolan ... $269 ... EITHER ONE LEAVES YOU ENOUGH BUDGET FOR THE
#:           LAYER."   The layer she had put up in T3 is $198. That is $467 against $400.
#:   r2 T5  "Boots are $199, so YOU'VE GOT ABOUT $200 LEFT FOR THE LAYER. That's workable."
#:           The only layer she ever offered is the Filson at $279. That is $478.
#:
#: A constraint enforced at the wrong scope is exactly what C1 was written to fix, and the fix
#: had the same defect one level up. `allocate_remaining` narrows the SEARCH from the pick she
#: NARRATED; nothing looks at the other option in the same card set, which she then offers in
#: speech as though it were free.
#:
#: BOTH INSTANCES ARE CROSS-TURN, which is what decides the shape. The layer price arrives two
#: turns before the boot price, so nothing inside one utterance can see the pair. The check
#: reads her recent turns, and production has them already: `her_recent` was put on the
#: observation for C2 and carries her last six spoken lines.

#: A price. "$198", "at $269", "runs $150-180" -- a range offers its TOP, since that is the one
#: that has to fit.
_OFFER_RE = re.compile(r"\$\s*(\d[\d,]*(?:\.\d{1,2})?)(?:\s*[-–—]\s*\$?\s*(\d[\d,]*(?:\.\d{1,2})?))?")

#: What HE said the whole basket was. "$400 total", "400 dollars total", "i've got 400".
_TOTAL_RE = re.compile(
    r"(?:\$\s*(\d[\d,]*)|(\d[\d,]*)\s*(?:dollars|bucks|usd))\b",
    re.I,
)

#: SHE IS DOING ARITHMETIC ABOUT THE BASKET, not putting a product up. "That's $397", "Spent
#: about $248 so far", "Leaves you $150", "Two gaps, $400 -- split it roughly in half". These
#: are the numbers a running total is made of, and counting them as offers makes the total
#: itself an offer, which then exceeds itself.
_ARITHMETIC_RE = re.compile(
    r"\b(?:total|totals|left|leaves?|spent|so\s+far|split|remaining|budget\s+is|that'?s\s*\$"
    r"|you'?re\s+at|right\s+at\s+the|comes?\s+to|adds?\s+up|altogether)\b|that'?s\s*\$",
    re.I,
)

#: A CEILING SHE IS PROPOSING FOR A SEARCH, not a product she found. "Want me to pull some
#: options around $180-200?" offers nothing; it asks permission to look.
_CEILING_RE = re.compile(r"\b(?:around|about|under|roughly|up\s+to|no\s+more\s+than|max)\s*\$?\s*$", re.I)

#: AN OFFER NAMES SOMETHING. A price with a PROPER NOUN in the sentence is a product she put up
#: -- STAG Provisions, the Filson Jac-Shirt, Thursday's Major, the Beckett Simonon Nolan, the
#: Badlands Smith. A price with no name attached is a ceiling, an estimate or a running total,
#: and every one of those in the wave's three runs is exactly that.
#:
#: Sentence-initial capitals do not count, because every sentence has one.
_PROPER_NOUN_RE = re.compile(r"(?<!^)(?<![.!?]\s)\b([A-Z][a-zA-Z'’]{2,})")

#: Capitalised words that are not brands. Small and closed: a wrong entry here silently deletes
#: a real offer, which is the direction that hides the defect.
_NOT_A_BRAND = frozenset(
    {
        "The",
        "That",
        "This",
        "There",
        "Which",
        "What",
        "Want",
        "Either",
        "Both",
        "Slim",
        "Spent",
        "Leaves",
        "Boots",
        "Right",
        "Basically",
        "None",
        "Two",
        "For",
        "If",
        "Same",
        "Heavier",
        "Different",
        "Softer",
        "Cleaner",
        "Waxed",
        "Chore",
        "Your",
        "You",
    }
)

#: THE SLOT AN OFFER FILLS, by family rather than by word. He named two gaps -- "a layer that
#: goes over a tee, and a boot" -- and she answers them with `overshirt`, `Jac-Shirt`,
#: `chore coat`. Three words, one gap. Comparing the words would make three slots out of two
#: and the check would never see a pair.
_FAMILIES: dict[str, tuple[str, ...]] = {
    "layer": (
        "layer",
        "jacket",
        "coat",
        "overshirt",
        "shirt",
        "flannel",
        "knit",
        "sweater",
        "blazer",
        "hoodie",
        "cardigan",
        "parka",
        "bomber",
    ),
    "footwear": ("boot", "shoe", "sneaker", "trainer", "loafer", "derby", "chelsea"),
    "bottom": ("pant", "trouser", "jean", "chino", "cargo", "short", "jogger"),
    "top": ("tee", "t-shirt", "tshirt", "polo", "henley"),
    "accessory": ("belt", "bag", "watch", "chain", "necklace", "hat", "cap", "scarf"),
}

_FAMILY_OF: dict[str, str] = {w: fam for fam, words in _FAMILIES.items() for w in words}

_FAMILY_RE = re.compile(r"\b(" + "|".join(sorted(_FAMILY_OF, key=len, reverse=True)) + r")s?\b", re.I)

#: SHE IS ASSERTING IT FITS, which is what makes an over-budget pair a defect rather than a
#: menu. "Either one leaves you enough budget", "you've got about $200 left", "that's
#: workable", "right at the limit". Without one of these she is showing options and the user
#: still has to choose; with one, she has done the arithmetic and got it wrong.
_FITS_ASSERTION_RE = re.compile(
    # `Leaves you $50-ish for the chore jacket budget too` is the arithmetic being asserted
    # just as hard as `leaves you enough`, and the re-run's one surviving over-budget offer says
    # it in exactly that form.
    # `\d+`, NOT `\d`. The alternation closes with `\b`, so a single digit matched "$5" out of
    # "$50-ish" and then failed the boundary on the "0" -- the guard read False on the exact
    # sentence it was widened for.
    r"\b(?:leaves?\s+you\s+(?:enough|plenty|\$?\s*\d+|a\s+(?:little\s+)?(?:buffer|breathing))"
    r"|enough\s+budget|you'?ve\s+got\s+(?:about\s+)?\$?\s*\d+"
    r"|left\s+for\s+the\b|still\s+leaves|that'?s\s+workable|right\s+at\s+the\s+(?:limit|line)"
    r"|comes?\s+in\s+under|under\s+budget|within\s+budget|fits\s+the\s+budget)\b",
    re.I,
)

_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


def stated_total(said_lines: Any) -> float | None:
    """The basket total HE named, or None. Never raises.

    Reads his speech and not hers on purpose: the ceiling is his to set, and she restates it
    ("Two gaps, $400") in sentences that also carry her own numbers.
    """
    try:
        best: float | None = None
        for line in list(said_lines or []):
            for m in _TOTAL_RE.finditer(str(line or "")):
                val = parse_price(m.group(1) or m.group(2))
                # A ceiling is a sum, not a price in passing. Under $60 is a product.
                if val is not None and val >= 60 and (best is None or val > best):
                    best = val
        return best
    except Exception:  # noqa: BLE001
        return None


def _family(text: str) -> str | None:
    m = _FAMILY_RE.search(text or "")
    return _FAMILY_OF.get(m.group(1).lower()) if m else None


def _names_a_product(sentence: str) -> bool:
    return any(w not in _NOT_A_BRAND for w in _PROPER_NOUN_RE.findall(sentence or ""))


def offers(her_lines: Any, *, his_lines: Any = ()) -> list[dict[str, Any]]:
    """Every product she put up, with the slot family it fills and the sentence she said it in.

    THREE THINGS THAT LOOK LIKE OFFERS AND ARE NOT, all three in the wave's own transcripts:
    the running total ("That's $397"), the search ceiling ("options around $180-200?") and the
    restated budget ("Two gaps, $400 -- split it roughly in half").

    A slot is INHERITED when the sentence names no family: "The STAG Lehi Canyon at $198" is a
    layer because the two turns before it were about the layer. Backwards through her lines,
    which is the same scope `her_recent` gives production.

    HIS TURN IS THE STRONGER SLOT SIGNAL AND IS CHECKED FIRST. Run 2 turn 4 is "Thursday's
    Major in black is my pick... Either one lands at $199" -- three sentences about a boot with
    the word `boot` in none of them, so the inherited slot was still `layer` from two turns
    back and the pair the check exists to find collapsed into one slot. He had just said "ok
    now the boots".

    `his_lines` is aligned to `her_lines` from the END, because production hands over her last
    six turns and all of his; the tails are the same conversation either way.
    """
    out: list[dict[str, Any]] = []
    try:
        hers = list(her_lines or [])
        his = list(his_lines or [])
        his = his[-len(hers) :] if len(his) >= len(hers) else ([""] * (len(hers) - len(his))) + his
        slot: str | None = None
        for _i, line in enumerate(hers):
            # HIS TURN GOVERNS THE WHOLE TURN WHEN HE NAMED A GAP, and the re-run says why.
            # Run 3 turn 4 is the BOOT turn and its first sentence ends "...leaves you $50-ish
            # for the CHORE JACKET budget too" -- one word about the other gap, in a budget
            # aside, and the sentence-level update retargeted the slot so the $269 boot two
            # sentences later was filed as a layer. The pair then read 269+199 instead of
            # 269+149: the right verdict off the wrong arithmetic, which is worse than a miss.
            _said_fam = _family(str(his[_i] or "")) if _i < len(his) else None
            if _said_fam:
                slot = _said_fam
            # A PRODUCT NAMED ONE SENTENCE AGO IS STILL THE PRODUCT BEING PRICED, and the wave
            # says so: "Thursday's Major in black is my pick... The Diplomat in Adobe is the
            # same last... EITHER ONE LANDS AT $199." The sentence carrying the price names
            # nothing, and requiring the name in it dropped the boot half of run 2 entirely --
            # which is the half that makes the pair $478.
            #
            # ONE sentence, and reset per turn: a name three sentences back is not what she is
            # pricing, and a name in the previous TURN is a different gap.
            named_last = False
            for sentence in _SENTENCE_RE.split(str(line or "")):
                fam = _family(sentence) if not _said_fam else None
                if fam:
                    slot = fam
                names_now = _names_a_product(sentence)
                carried = names_now or named_last
                named_last = names_now
                if _ARITHMETIC_RE.search(sentence) or not carried:
                    continue
                for m in _OFFER_RE.finditer(sentence):
                    if _CEILING_RE.search(sentence[: m.start()]):
                        continue
                    price = parse_price(m.group(2) or m.group(1))
                    if price is None or price < 5:
                        continue
                    out.append(
                        {
                            "price": price,
                            "slot": _said_fam or fam or slot or f"turn:{_i}",
                            "turn": _i,
                            "clause": sentence.strip()[:160],
                        }
                    )
    except Exception:  # noqa: BLE001
        return out
    return out


def overspending_combinations(her_lines: Any, *, total: Any, his_lines: Any = ()) -> list[dict[str, Any]]:
    """Combinations of one offer per slot that exceed the stated total.

    EVERY OFFERED COMBINATION, not the settled one. Reports the WORST standing pair per slot
    pair -- the dearest thing she put up in each -- because that is the combination the user is
    entitled to read as available, and reporting all of them would bury the finding in
    arithmetic.

    Empty list is the healthy answer, and it is also the answer when the total is unreadable or
    only one slot ever got an offer. Never raises.
    """
    try:
        cap = parse_price(total)
        if cap is None:
            return []
        by_slot: dict[str, dict[str, Any]] = {}
        for offer in offers(her_lines, his_lines=his_lines):
            cur = by_slot.get(offer["slot"])
            if cur is None or offer["price"] > cur["price"]:
                by_slot[offer["slot"]] = offer
        slots = sorted(by_slot.values(), key=lambda o: (-o["price"], o["slot"]))
        out: list[dict[str, Any]] = []
        for _i in range(len(slots)):
            for _j in range(_i + 1, len(slots)):
                a, b = slots[_i], slots[_j]
                if a["price"] + b["price"] > cap:
                    out.append(
                        {
                            "total": cap,
                            "sum": round(a["price"] + b["price"], 2),
                            "slots": [a["slot"], b["slot"]],
                            "prices": [a["price"], b["price"]],
                            "clauses": [a["clause"], b["clause"]],
                        }
                    )
        return out
    except Exception:  # noqa: BLE001
        return []


def asserts_it_fits(spoken: str) -> bool:
    """Has she done the arithmetic and claimed the result, or is she just showing options?"""
    return bool(_FITS_ASSERTION_RE.search(spoken or ""))
