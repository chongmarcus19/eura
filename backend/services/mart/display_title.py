"""The card TITLE a human reads — one rule set, both surfaces.

R4 Pass A authored these rules inside `mart_mcp/server.py`, the harness REPORT renderer. R6 C4
found the consequence: `app_feed.serialize_item` passed `entry["title"]` RAW into the API response,
so every title rule shipped since — the FINAL SALE stripper, whitespace collapse, the size tails,
the leading-SKU rule — was visible in the report Marcus reads and invisible on the card the
TestFlight user sees. Ruling 1 of board id 6: extend to the app, via a module both surfaces import.

DISPLAY ONLY, AND THAT LINE IS LOAD-BEARING. The raw title stays on the item, stays the href's
source of truth, and above all stays the IDENTITY key — `identity.normalize_key` feeds `_entry_key`
and therefore change_rate 1.75. `app_feed._product_id_of` reads the RAW entry, not this function's
output, so bookmark and analytics identity are untouched by construction. There is a test saying so.

WHAT DOES NOT LIVE HERE: the DROPS. "This title names nothing" and "this title is unreadable" are
decisions about what the feed CONTAINS, and `feed_blend` already argues that case in place — they
belong at `garment_vocab.has_usable_name` / `feed_blend._drop_unnamed`, upstream of the ranker.
This module only ever tidies a title it has decided to keep.

THE GUARD THAT MAKES THE NEW RULES NON-TRIVIAL. A trailing number is often the product's ACTUAL
NAME: 996, 501, 517, 8111, 875, 111, 650R, RC56, 475, UB301 are model numbers, and in menswear the
model number IS the identity across exactly the categories Eura serves most. Strip and keep have the
same shape. This file has already been burned twice by that — see `_TITLE_HEAD` below, and the
letter-only restriction on the slash-size rule — so the new SKU rules delegate the decision to
`product_tokens.is_sku_token`, which C2 authored and which fails CLOSED: an unrecognised token is a
name. Where the rule cannot decide, THE TITLE IS LEFT INTACT. An ugly title is recoverable; a
mangled brand name is not.
"""

from __future__ import annotations

import re
from typing import Any

from services.mart.product_tokens import is_sku_token

# R4 Pass A (Problem 11). Merchant titles carry the listing's whole spec sheet, and the card
# rendered it raw: "Vegetable Tanned Leather Belt | Classic Brown - XXXL - Waist 126-136 cm /
# 50"-54" / No" is a real row from Richard wk3/wk9, trailing bare token and all. 43 of the 722
# distinct titles across the reports on disk (6%) carry size, waist, fabric, seller notes or a
# retailer suffix.
#
# RENDER-TIME ONLY — see the module docstring.
# Each pattern strips ONE trailing spec segment. Applied repeatedly until the title stops changing,
# so "…in Olive, Size XL, Merino Wool" peels both tails. Every pattern is anchored at the end and
# requires a leading delimiter, which is what keeps this from eating real product words: a title
# with no appended spec field is returned byte-identical.
_D = r"\s*[|;,–—-]\s*"  # noqa: RUF001 — en/em dashes are literally what merchants append with
_TITLE_TAILS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.I)
    for p in (
        rf"{_D}(?:size|sizes)\b[^|;,]*$",  # "Size L", "Size 32 Waist"
        rf"{_D}waist\b.*$",  # "Waist 126-136 cm / 50\"-54\" / No"
        rf"{_D}(?:100%\s*)?(?:waxed\s+|organic\s+|heavyweight\s+)?"
        r"(?:cotton(?:\s*canvas)?|merino(?:\s*wool)?|wool|linen|cashmere|leather|suede|nylon|"
        r"polyester|denim|silk|canvas|fleece|corduroy)\s*$",
        rf"{_D}(?:xx?x?[sml]|s/m|m/l|l/xl|\d{{1,2}}(?:\.\d)?[rwl]?)\s*$",  # XXXL, 38R, 30W, S/M
        rf"{_D}\d{{1,2}}\s*[wx]\s*\d{{1,2}}[lr]?$",  # "30W x 30L", "32x34"
        rf"{_D}\d{{1,2}}(?:\.\d)?\s+\d{{1,2}}$",  # "17.5 34" (collar/sleeve)
        rf"{_D}(?:no|n/a|none|regular|tall|one size)\s*$",  # the trailing bare token
        r"\s*[;,]\s*fits\b[^;,]*$",  # "; Fits Chest: 42 in. to 44 in."
        # Retailer suffix after a pipe — the card renders `source` in its own field already, so
        # this is duplication paid for in title space.
        r"\s*\|\s*(?:end clothing|end\.|ssense|farfetch|mr porter)\s*$",
        # R5 Pass A (Problem 15). Five more tails, measured on the 170 distinct titles across the
        # R4 validation reports. Same construction as the nine above: end-anchored, delimiter-led,
        # so a title with no appended spec field still returns byte-identical.
        #
        # A trailing COLOUR + SIZE pair — "…, Black, 2XL" / "… Brown XL". The size half alone is
        # already covered; what was not is the size arriving as the second of two appended fields,
        # which is how UNIQLO and the marketplace sources write it.
        rf"{_D}(?:xx?x?[sml]|[2-5]xl|one size)\s*$",
        # A trailing size with NO delimiter at all — "Brown XL", "Black 2XL". Restricted to the
        # multi-character forms: a whitespace-led bare "L" or "M" is indistinguishable from a real
        # last word, and the delimiter-led pattern above already covers those. `\S` before it so
        # the size is a TAIL on something, never the whole title.
        r"(?<=\S)\s+(?:xx?x?l|[2-5]xl)\s*$",
        rf"{_D}size\s+\d{{1,2}}\s+waist\s*$",  # "size 30 waist" — `size` tail stops at the delimiter
        # Merchandising, not description. NWT/FINAL SALE say something about the LISTING; the card
        # is judged on the garment. Both observed as trailing tails and mid-title.
        r"\s*[-|;,–—]?\s*\b(?:nwt|nwot|final\s+sale)\b\s*$",  # noqa: RUF001
        r"\s*\$\s?\d[\d,]*(?:\.\d{2})?\s*$",  # a trailing price — the card renders price in `meta`
        # PARENTHESISED spec. "Wool Tailored Trouser (36W X 29.5L)" is a real row and the
        # delimiter-led patterns above cannot see it: the delimiter is a bracket.
        r"\s*\(\s*(?:\d{1,2}(?:\.\d)?\s*w?\s*[x×]\s*\d{1,2}(?:\.\d)?\s*[lr]?"  # noqa: RUF001
        r"|xx?x?[sml]|[2-5]xl)\s*\)\s*$",
        # R5 Pass A (CD board id 5). Two shapes measured on CD's validation slice, neither of which
        # any pattern above could see. They shipped on LOOK cards, which briefly looked like a
        # third path bypassing this function — it is not: looks and standalone pieces share one
        # `_card` helper and both normalise. The rules simply did not cover these tails.
        #
        # A SLASH-SEPARATED size after a colour: "… Dress Shirt - White / M". Only the size half is
        # stripped, leaving "- White": the R4 belt case ("| Classic Brown") established that a
        # colour is part of the description and a size is not.
        #
        # `x{0,3}[sml]` and not the `xx?x?[sml]` used above, because that spelling requires a
        # LITERAL leading x — it matches XS and XL and has never matched a bare S, M or L. This is
        # the only rule that needs the bare letter, and it is safe here because a lone letter after
        # a slash at the end of a title is not a word.
        #
        # LETTER SIZES ONLY. A numeric branch here was measured eating "Nike Air Force 1 / 07",
        # where the number IS the model — the same over-reach as the whitespace-led SKU rule CD
        # caught at board id 3. The comma-led rule below covers the numeric case that was observed.
        r"\s*/\s*(?:x{0,3}[sml]|[2-5]xl)\s*$",
        # A gendered numeric size after a comma: "… in White, Men's 14". The bare-number rule above
        # requires a delimiter and a lone digit run, so the gender token hid it.
        rf"{_D}(?:men|women|kid|youth)(?:'?s)?\s+\d{{1,2}}(?:\.\d)?\s*$",
        # R6 C4 (board id 1, rule 4) — VARIANT COUNT and merchandising suffixes. Not a description
        # of the garment; a description of the LISTING, like the NWT/FINAL SALE tail above.
        # "+3 colors", "plus 2 more colours", "Adult Mens Adjustable".
        r"\s*[-|;,]?\s*(?:\+|plus\s+)\d{1,2}\s+(?:more\s+)?colou?rs?\s*$",
        r"\s*[-|;,]?\s*adult\s+(?:mens?|womens?)\s+adjustable\s*$",
        # R6 C4 (rule 5) — a SIZE token with no delimiter, in the two shapes the existing
        # delimiter-led rules cannot see: "Brown Size 10.5" and "28x30" / "30 x 32".
        r"(?<=\S)\s+size\s+\d{1,2}(?:\.\d)?\s*$",
        r"(?<=\S)\s+\d{2}\s*[x×]\s*\d{2}\s*$",  # noqa: RUF001
    )
)
# R5 Pass A (Problem 15) — a LEADING SKU. New direction: every pattern above is end-anchored.
#
# DELIMITER-LED ONLY, and the delimiter is the entire guard (CD board id 3, amendment 1). The first
# draft of this rule allowed a whitespace-led run too, guarded by "something with letters must
# remain" — which protects nothing. Measured against real model numbers, that draft produced:
#
#     '501 Original Fit' -> 'Original Fit'      '875 Moc Toe'  -> 'Moc Toe'
#     '574 Core'         -> 'Core'              '1000 Mile Boot' -> 'Mile Boot'
#
# A leading digit run separated by whitespace alone is INDISTINGUISHABLE from a heritage model
# number without brand knowledge, and the collateral lands precisely on the brands the graph
# vouches for. A space-padded dash is a merchant's field separator and carries no such ambiguity:
# "6042 - Arsenal Cargo Pants", "1227 - RockinLeather".
#
# So `83605 Irish Setter Men's Ashby` ships UNSTRIPPED and has a named test saying so. If we want
# it, it is a brand-graph-informed rule and belongs with the tiering work in Pass C.
_TITLE_HEAD = re.compile(r"^\d{3,6}\s*[|;,–—-]\s*")  # noqa: RUF001 — same dash set as _D
_TITLE_MAX = 78

# R6 C4 (rule 2) — a BRACKETED SKU prefix: "[26174046] Mens CLARKS DESERT COAL". Unambiguous
# because the brackets are the merchant's own field marker; no model number is ever bracketed.
_BRACKETED_HEAD = re.compile(r"^\s*[\[(]\s*\d{4,10}\s*[\])]\s*")

# R6 C4 (rule 3) — a TRAILING SKU, and DELIMITER-LED for exactly the reason `_TITLE_HEAD` is.
#
# The whitespace-led form was drafted and withdrawn on measurement, the third time this file has
# had to make that call. `is_sku_token` cannot separate a real trailing model number from a SKU
# when both are bare mixed alphanumerics:
#
#     "Timberland Felpe Uomo | TB0A6VG6"   SKU, and delimiter-led   -> stripped
#     "3sixteen RS-203x"                   MODEL, whitespace-led    -> would have been mangled
#
# `RS-203x` is a real 3sixteen product name (it is named as one in `catalog_mapper`'s docstring)
# and it is structurally indistinguishable from `Fit03-51`. So the delimiter is the whole guard,
# and a whitespace-led trailing SKU ships UNSTRIPPED — see the fixture, which pins
# "Dubinik Regular Fit03-51" as current behaviour and names it as Marcus's call rather than ours.
_TRAILING_SKU = re.compile(r"\s*[|;,–—-]\s*([A-Za-z0-9][A-Za-z0-9_-]*)\s*$")  # noqa: RUF001


def display_title(raw: Any) -> str:
    """A merchant title trimmed to the part a human is judging.

    Conservative by construction: it only ever strips TRAILING delimited segments that are entirely
    metadata, so a clean title comes back unchanged. Truncation is the last resort, not the
    mechanism — a title that is long because it is descriptive keeps its words."""
    s = " ".join(str(raw or "").split())
    if not s:
        return ""
    for _ in range(6):  # bounded: each pass strips at most one tail, and six is far past observed
        before = s
        for pat in _TITLE_TAILS:
            s = pat.sub("", s)
        s = _TITLE_HEAD.sub("", s)
        s = _BRACKETED_HEAD.sub("", s)
        # The trailing SKU is the one rule that consults a PREDICATE rather than a shape, because
        # the shape is shared with model numbers. `is_sku_token` fails closed, so a token it does
        # not recognise leaves the tail on.
        if (m := _TRAILING_SKU.search(s)) and is_sku_token(m.group(1)):
            s = s[: m.start()].rstrip()
        if s == before:
            break
    s = s.rstrip(" |;,–—-")  # noqa: RUF001 — same dash set as _D
    if not s:
        # Everything peeled. A title that is ENTIRELY spec ("- XXXL", "| END Clothing") would
        # otherwise render a card with no title and an empty link — strictly worse than the noisy
        # title this exists to tidy. Same never-render-nothing discipline as the filters' floors.
        return " ".join(str(raw or "").split())
    return s if len(s) <= _TITLE_MAX else s[: _TITLE_MAX - 1].rstrip() + "…"
