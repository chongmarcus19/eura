"""ONE token vocabulary for the two R6 commits that both have to tell a variant from a product.

R6 C2 authors this; R6 C4 consumes it. They are the same question seen from two sides:

    C2 asks  "is this the SAME product in another colourway?"   -> strip the variant tail, compare
    C4 asks  "is this trailing token metadata or the product's NAME?" -> strip the SKU, keep the model

Both answers turn on one predicate — whether a trailing alphanumeric run is a SKU or a model
number — and if the two commits author that predicate separately they will drift. The drift lands
precisely on heritage menswear (501, 996, 8111, UB301), which is to say on the brands the graph
vouches for and the pulls we most want to keep. So it lives here once.

WHY A PREDICATE AND NOT A LIST. An enumerated model-number list is unmaintainable (every brand
invents new ones) and, worse, it fails OPEN: an unlisted model number gets stripped. `is_sku_token`
fails CLOSED — it recognises a small set of high-confidence SKU SHAPES and calls everything else a
name. An ugly title is recoverable; a mangled brand name is not.

THE MEASURED PRECEDENT THIS INHERITS. `mart_mcp/server.py` has been forced into this discipline
twice already, both times by measurement rather than by argument:

    a whitespace-led leading-digit rule produced   '501 Original Fit' -> 'Original Fit'
                                                   '875 Moc Toe'      -> 'Moc Toe'
                                                   '574 Core'         -> 'Core'
                                                   '1000 Mile Boot'   -> 'Mile Boot'
    a numeric slash-size rule ate                  'Nike Air Force 1 / 07'

Both were narrowed to delimiter-led / letter-only after the fact. This module starts where those
rules ended up rather than re-deriving it: EVERY rule here is end-anchored and delimiter-led, and a
segment that contains one token the vocabulary does not recognise is left entirely alone.

Stdlib only, and it imports nothing from `harness/` — `harness/variant_key.py`, `app_feed.py` and
`mart_mcp/server.py` all need it, and the last two live outside the harness package. Same
dependency discipline as `harness/identity.py`, and for the same reason.
"""

from __future__ import annotations

import re
from typing import Any

from services.mart.garment_vocab import COLOR_WORDS, MATERIAL_MODIFIERS

# --- the vocabulary --------------------------------------------------------------------

# Colourway names. COLOR_WORDS is REUSED rather than forked — it is already matched against product
# titles (garment_vocab:122 says so explicitly), so a second colour list on the same surface is the
# drift this module exists to prevent.
#
# The extension is the leather/denim/heritage palette, which is where the observed defect actually
# lives: Thursday's three colourways are Tobacco, Hickory and Camel, and only Camel is a colour word
# in the ordinary sense. These are authored from the merchant titles on disk, not invented.
#
# `natural` and `stone` are the risky members — both are ordinary adjectives and `stone` is also a
# brand (Stone Island). They are safe HERE and only here, because this vocabulary is consulted on a
# TRAILING DELIMITED SEGMENT and never on a whole title: "Stone Island Overshirt" has no trailing
# segment to test, so the collision cannot fire.
_COLOURWAY_EXTRA: frozenset[str] = frozenset(
    {
        "tobacco",
        "hickory",
        "whiskey",
        "chestnut",
        "walnut",
        "cognac",
        "oak",
        "teak",
        "mocha",
        "espresso",
        "chocolate",
        "honey",
        "amber",
        "wheat",
        "bone",
        "oatmeal",
        "natural",
        "clay",
        "slate",
        "ash",
        "sage",
        "moss",
        "loden",
        "ink",
        "midnight",
        "raw",
        "washed",
        "faded",
        "vintage",
        "heather",
        "melange",
        "off-white",
        "multi",
    }
)
COLOURWAY_TOKENS: frozenset[str] = frozenset(COLOR_WORDS) | _COLOURWAY_EXTRA

# Size / cut tokens as they appear in a TRAILING segment. The inseam pair (`long`/`short`) is the
# Patagonia case from Set 2 probe 11 — two variants of one product inside a single feed.
#
# TAIL-ONLY, and that restriction is load-bearing: "Men's Long Sleeve Merino Crew" carries `long`
# mid-title and must never be touched. Nothing here is ever tested against a whole title.
_SIZE_TOKENS: frozenset[str] = frozenset(
    {
        "xxs",
        "xs",
        "s",
        "m",
        "l",
        "xl",
        "xxl",
        "xxxl",
        "2xl",
        "3xl",
        "4xl",
        "5xl",
        "small",
        "medium",
        "large",
        "long",
        "short",
        "regular",
        "tall",
        "petite",
        "inseam",
        "size",
        "sizes",
        "fit",
        "one",
    }
)

# Merchandising, not description. These say something about the LISTING; the card is judged on the
# garment. Mirrors the `nwt` / `final sale` tail already stripped by `_display_title`.
_MERCH_TOKENS: frozenset[str] = frozenset(
    {
        "nwt",
        "nwot",
        "final",
        "sale",
        "clearance",
        "exclusive",
        "limited",
        "edition",
        "colors",
        "colours",
        "color",
        "colour",
        "new",
    }
)

# Filler that survives a strip and would otherwise block one: "| Classic Brown" is a colour with a
# qualifier, "- 14.5oz Indigo Selvedge Denim" is a weight with a fabric.
_FILLER_TOKENS: frozenset[str] = frozenset({"and", "in", "the", "with", "classic", "solid", "plain"})

# A weight ("14.5oz", "21 oz") or a bare measurement. Weight distinguishes a real product from a
# colourway (UB301 14.5oz vs UB321 21oz are different jeans) — but the MODEL NUMBER carries that
# distinction in the head of the title, so stripping the weight tail cannot merge them.
_WEIGHT_RE = re.compile(r"^\d+(?:\.\d+)?\s*(?:oz|g|gsm)$")
# A numeric size: "32", "10.5", "30x32", "17.5".
_NUMERIC_SIZE_RE = re.compile(r"^\d{1,3}(?:\.\d)?(?:[wxl×]\d{1,3}[lr]?)?$")  # noqa: RUF001

# Delimiters a merchant appends a spec field with. Same set `_display_title._D` uses.
_DELIMS = "|;,/–—"  # noqa: RUF001 — en/em dashes are literally what merchants append with

# --- the SKU / model-number predicate --------------------------------------------------

# A SKU SHAPE, defined narrowly and on purpose. Three forms, each measured off a real card:
#
#   MIXED alphanumeric, no separator, 6+ chars   B6U014CRPC, TB0A6VG6
#   MIXED alphanumeric with an inner separator   Fit03-51
#   a bracketed prefix                            [26174046] Mens CLARKS DESERT COAL
#
# What is DELIBERATELY NOT a SKU shape: a bare short numeric. 996, 501, 517, 8111, 875, 111, 650R,
# 475, RC56, UB301 are all model numbers and all must survive. That is the whole reason this
# function exists rather than a trailing-alphanumeric regex.
#
# UB301 and RC56 are the instructive pair — mixed alphanumeric, but only 5 and 4 characters. The
# 6-character floor is what separates them from TB0A6VG6, and it was chosen by measuring the two
# lists in CD's spec against each other rather than by taste.
_SKU_MIXED_RE = re.compile(r"^(?=.*[a-z])(?=.*\d)[a-z0-9]{6,}$")
_SKU_SEPARATED_RE = re.compile(r"^(?=.*[a-z])(?=.*\d)[a-z0-9]+[-_][a-z0-9]+$")

# The bracketed-prefix and leading-"NNNN - " shapes named in the spec are POSITIONAL rather than
# token-level, so they live with the other positional rules in `display_title` (`_BRACKETED_HEAD`
# and `_TITLE_HEAD`) rather than here. This module holds the token predicates both commits share.


def is_sku_token(token: Any) -> bool:
    """True only for a HIGH-CONFIDENCE SKU shape. Fails closed — an unrecognised token is a name.

    >>> is_sku_token("B6U014CRPC"), is_sku_token("TB0A6VG6"), is_sku_token("Fit03-51")
    (True, True, True)
    >>> is_sku_token("996"), is_sku_token("501"), is_sku_token("UB301"), is_sku_token("650R")
    (False, False, False, False)
    """
    t = str(token or "").strip().lower()
    if not t:
        return False
    if len(t) < 6:  # UB301, RC56, 650R, 8111 — every model number in CD's keep list is shorter
        return False
    return bool(_SKU_MIXED_RE.match(t) or _SKU_SEPARATED_RE.match(t))


def is_model_number(token: Any) -> bool:
    """True for a token that reads as product IDENTITY — a bare numeric or a short alphanumeric.

    The inverse guard to `is_sku_token`, stated positively because both C2's stem rule and C4's
    stripper need to ask the question in that direction: "may I remove this?" is answered by
    `is_sku_token`, "must I keep this?" by this one.
    """
    t = str(token or "").strip().lower()
    if not t or not any(c.isdigit() for c in t):
        return False
    return not is_sku_token(t)


# --- the variant-tail vocabulary test ---------------------------------------------------


def _is_variant_token(token: str) -> bool:
    """Is one token pure variant metadata? Every token in a segment must pass for it to strip."""
    t = token.strip().lower()
    if not t:
        return True
    if t in COLOURWAY_TOKENS or t in _SIZE_TOKENS or t in _MERCH_TOKENS or t in _FILLER_TOKENS:
        return True
    if t in MATERIAL_MODIFIERS:
        return True
    # Anything else — including a model number — is IDENTITY, not metadata. "Iron Ranger - 8111"
    # must not lose its tail, and a False here stops the whole strip rather than just this token.
    return bool(_WEIGHT_RE.match(t) or _NUMERIC_SIZE_RE.match(t))


def strip_variant_tail(title: Any, *, max_passes: int = 4) -> str:
    """Remove trailing delimited segments that are ENTIRELY variant metadata.

    The stem C2 compares two products on. Case-preserving and whitespace-collapsed; the caller
    lowercases if it is building a key (`variant_key` does).

        "Premier Low Top | Tobacco"                 -> "Premier Low Top"
        "Premier Low Top | Hickory"                 -> "Premier Low Top"
        "UB301 Straight Fit - 14.5oz Indigo Selvedge Denim" -> "UB301 Straight Fit"
        "UB321 Straight Fit - 21oz Heavyweight ..." -> "UB321 Straight Fit"     (distinct — correct)
        "Nomad Chino - Slim"                        -> "Nomad Chino - Slim"     (fit, not a variant)
        "Red Wing 8111 Iron Ranger"                 -> unchanged (no trailing delimiter at all)

    FAILS CLOSED IN THREE WAYS, each of which is the difference between a fix and a regression:
      * one unrecognised token in a segment leaves the whole segment on
      * a segment carrying a model number is identity, and stops the strip
      * a strip that would empty the title is refused — the raw title comes back
    """
    s = " ".join(str(title or "").split())
    if not s:
        return ""
    for _ in range(max_passes):
        cut = max(s.rfind(d) for d in _DELIMS)
        # A space-padded ASCII hyphen is a merchant field separator; a bare one is a compound word
        # ("cable-knit", "off-white", "T-Shirt"), so it is not a delimiter here.
        dash = s.rfind(" - ")
        if dash > cut:
            cut, width = dash, 3
        else:
            width = 1
        if cut <= 0:
            break
        head, tail = s[:cut].strip(), s[cut + width :].strip()
        if not head or not tail:
            break
        if not all(_is_variant_token(t) for t in tail.split()):
            break
        s = head
    return s or " ".join(str(title or "").split())
