"""Garment-noun + color vocabulary shared across the conversational shop pipeline.

Lives in the services layer so BOTH the controller-side query cleaner
(`controller/handlers/chat_handlers._clean_shop_query`) and the services-side dedup
(`services/mart/recommend._dedup`) can use it. The controller imports from services
(the allowed dependency direction — the handler already imports `recommend_products`
from here); services must never import the controller, which is why this does not
live next to the classifier regex it mirrors.

The noun list mirrors the classifier's shop-intent garment vocabulary
(`controller/intent_classifier.py` regex pattern 4). Matching is word-level on a
lowercased string with a crude trailing-`s` plural strip, so "boots" hits "boot".
"""

from __future__ import annotations

import re
from typing import Any

# Singular base forms (plus the plural-only nouns jeans/chinos/trousers/shorts).
GARMENT_NOUNS: frozenset[str] = frozenset(
    {
        "jacket",
        "coat",
        "shirt",
        "tee",
        "t-shirt",
        "tshirt",
        "sweater",
        "sweatshirt",
        "hoodie",
        "crewneck",
        "knit",
        # BRITISH, AND THE WHOLE VOCABULARY WAS BLIND TO IT. `has_garment_noun("a navy jumper")`
        # returned False, so a jumper was invisible to item extraction (guard 2 drops a row with
        # no garment noun in its name), to the card path, to `grounding`'s attribution and to
        # G1's invention check. Found via the C4 card collision:
        # `WATCH_ROLLNECK_JUMPER_PALE_STONE` rendered for `watch` because the only word in that
        # title the vocabulary recognised was "watch" — the product is a jumper whose model name
        # is Watch, and nothing could see the jumper.
        "jumper",
        "jumpers",
        # JEWELLERY WAS INVISIBLE TOO, and it matters more than the jumper. Marcus's blind
        # labels name jewellery as the highest-leverage change on THREE OF FOUR frames -- "some
        # rings, bracelet or a chain/necklace" -- and `has_garment_noun` returned False for every
        # one of those words, so I1's accessory measurement, the card path and item extraction
        # were all blind to exactly what the human labeller asked for.
        #
        # `ring` IS THE ONE WITH A COST and it is taken knowingly: "give me a ring" is not a
        # garment. In a styling utterance that reading is rare, and the alternative is staying
        # blind to the piece a stylist recommends most.
        "chain",
        "chains",
        "necklace",
        "necklaces",
        "bracelet",
        "bracelets",
        "ring",
        "rings",
        "sunglasses",
        "rollneck",
        "rollnecks",
        "roll-neck",
        "jeans",
        "pant",
        "pants",
        "trousers",
        "chinos",
        "shorts",
        "boot",
        "shoe",
        "sneaker",
        "trainer",
        "loafer",
        "sandal",
        "belt",
        "watch",
        "bag",
        "scarf",
        # `tie` WAS MISSING AND A SNEAKER TOOK ITS PLACE. "A navy knit tie" reached the card path
        # as "navy knit" -- the compound walk heads RIGHTMOST through adjacent garment nouns and,
        # with `tie` absent, stopped on `knit` -- so the lookup returned a GREATS ROYALE KNIT
        # SNEAKER. The report names the same collision on runs 68 and 72; it was still in the
        # archive.
        #
        # IT COULD NOT BE ADDED UNTIL THE VERB GUARD LEARNED TO ASK WHAT FOLLOWS. `tie` is
        # polysemous, and `_used_as_a_verb`'s subject test read "a navy knit TIE" the same way it
        # reads "his boots SUIT the coat" -- identical tokens, identical order. See the object
        # test there.
        "tie",
        "hat",
        "cap",
        "beanie",
        "blazer",
        "suit",
        "overshirt",
        "cardigan",
        "polo",
        "henley",
        "vest",
        "parka",
        "trench",
        "chelsea",
        "derby",
        "oxford",
        # Board R4 P1 — common single-word garments that were missing, so a bare request
        # ("find me a bomber", "I want a windbreaker") is not wrongly deflected by the
        # noun-less guard in _handle_shop_for_item. Deliberately excludes ambiguous
        # material/color words (e.g. "flannel", already in MATERIAL_MODIFIERS) to avoid
        # cross-contaminating the modifier-reinjection surface.
        "bomber",
        "windbreaker",
        "puffer",
        "anorak",
        "peacoat",
        "overcoat",
        "raincoat",
        "gilet",
        "turtleneck",
        "mockneck",
        "joggers",
        "jogger",
        "sweatpants",
        "sweatpant",
        "tank",
        "chino",
        # Board id 5 P1. Three prod shop requests died on the noun-less guard in
        # `_handle_shop_for_item` — all three named slacks ("a pair of slacks", "some slacks from
        # Uniqlo"), which this set had no word for, so she answered "what are you hunting for?" to
        # a user who had just told her. PLURAL-ONLY, like jeans/shorts/trousers: `_norm` strips one
        # trailing 's' only when the singular is in this set, so adding "slack" here would fold
        # slacks -> slack and orphan the `_NOUN_TO_CATEGORY["slacks"]` key — the exact silent
        # bypass `chino` caused (board id 5 P4). The singular is handled by `_GARMENT_SINGULAR`.
        "slacks",
        # Board id 8 P5. "tops" is one of the commonest words a user reaches for and the set had
        # no entry for it, which is how "Just tops" and "skims tops" got deflected. NOT added to
        # `_NOUN_TO_CATEGORY`: there is no `tops` cell in the brand graph or NEED_TAXONOMY, and the
        # nearest mapped cell (`shirts`, aa-1-13-7) would quietly narrow a deliberately broad word
        # to button-ups — losing the tees and knits the user meant. Unmapped keeps the search open,
        # which is measurably fine (the open web answers "skims tops" with real SKIMS tops).
        # It earns its place here for the OTHER two readers of this set: `split_shop_requests`
        # ("a top and some jeans" is two requests) and `canonical_garment` (the per-garment cap).
        "top",
        "tops",
        # BGX board 113/118 (A2). The women's lane had no word for its two defining silhouettes,
        # and the absence was load-bearing in three separate places:
        #   * the per-garment cap — "Floral Midi Dress" keyed '' and fell back to `cat:dresses`
        #     while "...Tank Crewneck Dress" keyed `sweater` off its NECKLINE, so two dresses in
        #     one feed never compared and the cap was never consulted (board 112, measured).
        #   * `has_garment_noun` — so "find me a dress" was deflected by the noun-less guard in
        #     `_handle_shop_for_item` with "Name the piece", which she just had.
        #   * `split_shop_requests` — "a dress and some boots" returned ['some boots'], dropping
        #     the dress silently from a multi-item request.
        # Plurals are carried explicitly: `_norm` only depluralizes when the SINGULAR is in this
        # set, and 'dresses'[:-1] is 'dresse', so without the plural form here a title written
        # plural keys separately from one written singular — the same silent cap bypass board id=7
        # fixed for jean/short/trouser. `_GARMENT_FAMILY` folds them back together.
        # Both are also `_GARMENT_MODIFIERS` — see that set for why they cannot be a bare add.
        "dress",
        "dresses",
        "skirt",
        "skirts",
        # Streetwear vocabulary Eura uses constantly and this set did not carry: "wide-leg cargos"
        # extracted nothing at all, while "cargo pants" worked only because `pants` is the noun.
        # Folded to `pant` by `_GARMENT_FAMILY` below, which is where the index keys them.
        "cargo",
        "cargos",
        "cargoes",
    }
)

# A garment right after one of these is something the user already OWNS ("your navy knit"),
# not a piece being recommended. Lives HERE rather than in the handler that first needed it
# because two callers now share it: `_extract_offered_garment` (shop offers) and the reference
# -card extractor (services/mart/reference_card.py). services/ must not import controller/, and
# a second copy would be a second thing to keep in step.
OWNERSHIP_CUES: frozenset[str] = frozenset(
    {"your", "my", "you", "own", "owns", "owned", "have", "got", "wearing", "rocking"}
)


# Common apparel colors — used only to keep distinct colorways from collapsing in
# dedup. Not exhaustive; a miss just means two colorways might group (acceptable).
COLOR_WORDS: tuple[str, ...] = (
    "black",
    "white",
    "navy",
    "blue",
    "grey",
    "gray",
    "green",
    "olive",
    "brown",
    "tan",
    "beige",
    "cream",
    "khaki",
    "charcoal",
    "burgundy",
    "maroon",
    "red",
    "orange",
    "yellow",
    "pink",
    "purple",
    "rust",
    "camel",
    "stone",
    "sand",
    "ecru",
    "oatmeal",
    "indigo",
)

# Modifier vocab for query reconciliation (board R3 P2). SEPARATE from COLOR_WORDS on purpose:
# COLOR_WORDS feeds dedup / offer-extraction against PRODUCT TITLES (where "stone"->Stone Island
# etc. collide), whereas these sets are matched ONLY against the user's own utterance in
# reinject_modifiers — never against product data — so brand-name collisions can't reach them.
# Kept as a distinct surface so the two never drift into one another.
COLOR_MODIFIERS: frozenset[str] = frozenset(
    {
        "dark",
        "black",
        "white",
        "navy",
        "olive",
        "burgundy",
        "grey",
        "gray",
        "charcoal",
        "tan",
        "brown",
        "cream",
        "oatmeal",
        "khaki",
        "forest",
        "maroon",
        "camel",
        "beige",
    }
)

MATERIAL_MODIFIERS: frozenset[str] = frozenset(
    {
        "knit",
        "leather",
        "suede",
        "cotton",
        "wool",
        "linen",
        "denim",
        "corduroy",
        "flannel",
        "canvas",
        "silk",
        "cashmere",
        "quilted",
        "waxed",
        "brushed",
        "ribbed",
        "cable-knit",
        "pique",
        "terry",
        "chambray",
        "twill",
        "gabardine",
        "seersucker",
        # Added with the shop-path constraint filter. Every one of these was a MEASURED miss:
        # "Drake's lambswool crewneck" returned 0/4 lambswool, and `merino` existed only inside
        # reference_card's functional set, so the shop path could not see it at all.
        "lambswool",
        "merino",
        "shearling",
        "fleece",
        "moleskin",
        "tweed",
    }
)

# WEIGHT is a property a product HAS or does not, the same way insulation is — so it belongs with
# the constraint vocabulary rather than with silhouette words. Measured: "heavy wool trousers"
# carded a TROPICAL wool trouser (tropical wool is the lightweight one), which argues against the
# advice it was supposed to illustrate.
#
# A MATERIAL THAT IS ALSO SPOKEN AS A GARMENT, and it is a SEPARATE set rather than an addition
# to GARMENT_NOUNS because both facts about these words are true and the two surfaces need
# different ones.
#
# GARMENT_NOUNS excludes them on purpose (board R4 P1, recorded above the bomber block): they are
# material words, and putting them in would cross-contaminate the modifier-reinjection surface in
# `_handle_shop_for_item`. That decision stands and this does not touch it.
#
# But nobody says "a flannel shirt" out loud. Phase H's `polysemy` instance was "what you actually
# wear -- FLANNELS, carpenter pants, rust and olive" and Phase I's wave reproduced it three times
# with "burgundy pants, FLANNEL, chore jackets". `flannel` was invisible to G1's arm A, to
# grounding's attribution and to item extraction on every one of them, for the same reason
# `jumper` and `rollneck` were: the word was not in the vocabulary the instrument was handed.
#
# So: the GROUNDING surfaces union this in and the shop surface does not. Two callers, one source
# of truth each, and `test_grounding` pins the harness mirror of it the way it pins the other five.
BARE_MATERIAL_HEADS: frozenset[str] = frozenset(
    {
        "flannel",
        "chambray",
        "corduroy",
        "denim",
        "fleece",
    }
)


# Deliberately NOT here: `chunky`, `oversized`, `boxy`, `relaxed`, `fitted`, `wide-leg`. Those name
# a SILHOUETTE, and reference_card measured that requiring them drops real recommendations
# entirely — no product title contains the word "chunky".
WEIGHT_MODIFIERS: frozenset[str] = frozenset(
    {
        "heavy",
        "heavyweight",
        "midweight",
        "lightweight",
    }
)

# C3 — A SILHOUETTE HE RULED OUT IS NOT A SILHOUETTE HE ASKED FOR, and the asymmetry is the
# whole of this addition.
#
# `constraint_modifiers` deliberately excludes silhouette words, and its reasoning is measured
# and correct: REQUIRING "chunky" to appear in a title drops "chunky sneaker" entirely, because
# no product title contains the word. That decision stands.
#
# But the wave's defect runs the other way. He asked for slim, NOT chunky, and she returned and
# endorsed the Thursday Diplomat -- a moc-toe with a substantial wedge -- as "slim profile,
# nothing bulky about it." EXCLUDING a title that actively contradicts an explicit negation
# cannot drop everything: it only ever removes products whose own words argue against the
# advice, and a query with no negation in it is untouched.
#
# So this is not the silhouette-matching `constraint_modifiers` refused. It is the negation, and
# it is cheap because the title has to say the contradicting word out loud.
_SILHOUETTE_ANTONYMS: dict[str, frozenset[str]] = {
    "slim": frozenset({"chunky", "bulky", "oversized", "baggy", "wide", "relaxed", "boxy", "wedge", "lug", "platform"}),
    "fitted": frozenset({"oversized", "baggy", "relaxed", "boxy", "loose"}),
    "sleek": frozenset({"chunky", "bulky", "lug", "platform", "wedge"}),
    "tapered": frozenset({"wide", "baggy", "flared", "bootcut"}),
    "cropped": frozenset({"longline", "long-line", "elongated"}),
    "oversized": frozenset({"slim", "fitted", "skinny", "tailored"}),
    "relaxed": frozenset({"slim", "skinny", "fitted"}),
}

#: "not chunky", "nothing bulky", "no wedge", "without a platform" — how a negation is actually
#: spoken. The captured group is what he ruled out.
_NEGATED_SILHOUETTE_RE = re.compile(
    r"\b(?:not|no|nothing|without|avoid|steer\s+clear\s+of|less)\s+"
    r"(?:too\s+|a\s+|any\s+|the\s+)?([a-z][a-z-]+)",
    re.I,
)


def excluded_silhouettes(utterance: str) -> frozenset[str]:
    """Silhouette words a product title may not contain, given what he ruled out.

    Two sources, and the second is the one the wave needed. An explicit negation ("not chunky")
    names the excluded word directly. A stated PREFERENCE ("slim", "sleek") implies its
    antonyms, because "I want slim" and "I don't want chunky" are the same instruction and a user
    only says one of them.

    Never raises. Empty for an utterance with no silhouette language, which leaves retrieval
    exactly as it is today.
    """
    try:
        low = (utterance or "").lower()
        out: set[str] = set()
        for m in _NEGATED_SILHOUETTE_RE.finditer(low):
            word = m.group(1)
            if word in _SILHOUETTE_WORDS:
                out.add(word)
        for want, antonyms in _SILHOUETTE_ANTONYMS.items():
            if re.search(rf"\b{want}\b", low):
                out |= set(antonyms)
        return frozenset(out)
    except Exception:  # noqa: BLE001 -- a filter must never cost the search
        return frozenset()


def contradicts_silhouette(title: str, utterance: str) -> bool:
    """Does this product's own title argue against what he asked for? Never raises."""
    try:
        excluded = excluded_silhouettes(utterance)
        if not excluded:
            return False
        words = set(re.findall(r"[a-z][a-z-]*", (title or "").lower()))
        return bool(words & excluded)
    except Exception:  # noqa: BLE001
        return False


#: Every silhouette word this module knows, for the negation lookup above.
_SILHOUETTE_WORDS: frozenset[str] = frozenset(
    {
        "chunky",
        "bulky",
        "oversized",
        "baggy",
        "wide",
        "wide-leg",
        "relaxed",
        "boxy",
        "slim",
        "skinny",
        "fitted",
        "tailored",
        "tapered",
        "cropped",
        "longline",
        "long-line",
        "elongated",
        "flared",
        "bootcut",
        "loose",
        "sleek",
        "wedge",
        "lug",
        "platform",
    }
)

# PATTERN is the same kind of claim as colour, and just as visible in a picture. Measured: "a
# striped breton tee" carded a plain heather grey tee — neither striped nor breton — because
# `striped` was in none of the constraint sets and the fallback had nothing to reject it with. A
# plain tee shown for a striped one is a contradiction at a glance, exactly like a blue shirt for
# a white one.
#
# Only words that name a pattern a product either HAS or does not. `solid` is deliberately absent:
# it is the ABSENCE of a pattern, and product titles almost never say it, so requiring it would
# reject every correct answer.
PATTERN_MODIFIERS: frozenset[str] = frozenset(
    {
        "striped",
        "stripe",
        "checked",
        "check",
        "plaid",
        "tartan",
        "gingham",
        "houndstooth",
        "herringbone",
        "windowpane",
        "floral",
        "camo",
        "camouflage",
        "polka",
        "paisley",
        "argyle",
        "fair-isle",
        "pinstripe",
    }
)

_TOKEN_RE = re.compile(r"[a-z][a-z\-]*")


# Gender-value canonicalization. The mart engine's query gender (engine._gender_query /
# resolve_query_gender / recommend_products) speaks EXACTLY "men"/"women"; profiles and other
# callers use looser conventions ("male"/"female", gap_mapper's male/female). An unrecognized
# value silently drops the mens/womens SerpAPI prefix (a non-canonical value is WORSE than an
# unset one, which would fall back to the men-first default). Map every known spelling to the
# engine's convention; unknown -> "" so the caller applies its own default.
# NO SINGLE-LETTER KEYS. "m" and "f" used to canonicalize to men/women, and this map is asked
# about PRODUCT TAGS -- where a bare "M" or "S" is a SIZE, not a gender. No live row hits it
# today (the only 1-char tags in the index are shoe sizes 5-9 and CJK colour words), which is
# exactly why it would have gone unnoticed: one brand tagging sizes S/M/L re-genders its whole
# catalogue silently. Callers that legitimately mean the abbreviation should pass "male"/"female".
_GENDER_CANON: dict[str, str] = {
    "men": "men",
    "man": "men",
    "male": "men",
    "mens": "men",
    "menswear": "men",
    "women": "women",
    "woman": "women",
    "female": "women",
    "womens": "women",
    "womenswear": "women",
}


def normalize_gender(value: str | None) -> str:
    """Canonicalize a free-form gender value to the engine's "men"/"women" convention.
    Returns "" for empty/unknown so callers can apply their own default (men-first)."""
    return _GENDER_CANON.get((value or "").strip().lower(), "")


def _norm(tok: str) -> str:
    """Lowercase a token and strip a trailing plural 's' for noun matching."""
    return tok[:-1] if tok.endswith("s") and tok[:-1] in GARMENT_NOUNS else tok


# Garment nouns that are ALSO ordinary modifiers of another garment: "dress shirt", "dress belt",
# "dress watch", "skirt suit". They are head nouns in their own right ("Floral Midi Dress"), so they
# belong in GARMENT_NOUNS — but `first_garment_noun` returns the FIRST noun, and a bare scan would
# hand back `dress` for a dress SHIRT.
#
# MEASURED over the 274 eval reports on disk before this was added: `dress` appears 59 times as a
# modifier ("dress shirt" 37, "dress belt" 19, "dress watch" 3) against 8 times as a head noun. So
# the naive add is wrong roughly seven times out of eight on the corpus we actually have, and the
# damage is downstream in `recommend._dedup` and `infer_spec_category` — "dress shirt" would stop
# resolving to the `shirts` cell. Mapping `dress -> dresses` in `_NOUN_TO_CATEGORY` to compensate
# would be worse still: it steers a MEN'S dress-shirt query into the dresses cell.
#
# `canonical_garment` never needed this — it is head-final, so it already reads all four compounds
# correctly. This rule gives `first_garment_noun` the narrow half of that same insight: prefer a
# later true head noun, and fall back to the modifier only when it is the only noun present.
#
# ONLY NOUNS THAT ARE GENUINELY BOTH belong here. A noun that is only ever a modifier should stay
# out of GARMENT_NOUNS entirely (see `knit` in `_GARMENT_FAMILY`'s comment), and a noun that is only
# ever a head noun needs nothing.
_GARMENT_MODIFIERS: frozenset[str] = frozenset({"dress", "skirt"})


def first_garment_noun(text: str) -> str:
    """First garment noun in `text` (singular base form), or '' if none.

    "First" with one exception, `_GARMENT_MODIFIERS`: a noun that is also a common modifier yields
    to a later true head noun, so "Dress Shirt" is a shirt and "Floral Midi Dress" is still a dress.
    """
    if not text:
        return ""
    modifier = ""
    for tok in _TOKEN_RE.findall(text.lower()):
        if tok in GARMENT_NOUNS:
            hit = _norm(tok)
        else:
            base = tok[:-1] if tok.endswith("s") else tok
            if base not in GARMENT_NOUNS:
                continue
            hit = base
        # Held, not returned — and only the FIRST one, so "Dress Skirt" still resolves head-final
        # rather than holding both and returning neither.
        if hit in _GARMENT_MODIFIERS and not modifier:
            modifier = hit
            continue
        return hit
    return modifier


def has_garment_noun(text: str) -> bool:
    """True if `text` contains any garment noun."""
    return first_garment_noun(text) != ""


# Collapses only TRUE variants of one garment — spelling, dialect, and (editorially) the
# sweater necklines. Deliberately near-empty, for three reasons:
#   * `_norm` already folds the plurals (chinos->chino, boots->boot, joggers->jogger).
#   * Head-final extraction already resolves compounds in context ("Bomber Jacket" -> jacket,
#     "Oxford Shirt" -> shirt), so a cross-garment entry would only fire on a BARE head noun —
#     which is exactly where the word is ambiguous.
#   * Cross-garment collapse is a correctness bug, not a taste call: `oxford -> shirt` would key
#     "Allen Edmonds Leather Oxfords" (a dress SHOE) as `shirt`. Same for `derby -> boot`.
#
# EVERY KEY HERE MUST BE A HEAD NOUN, never a modifier. `knit` was tried and removed: it is
# usually a modifier, and when the real head noun is absent from GARMENT_NOUNS ("Knit Gloves",
# "Knit Tie" — glove/tie aren't nouns here) the head-final scan lands on `knit`, so `knit ->
# sweater` would key a glove as a sweater and DROP it against a real sweater. Leaving `knit`
# unmapped keys it as its own family: two knits don't collide with a sweater. That is an
# under-cap, which is the safe failure direction — a missed dedup, never a wrong drop.
# Grow this on evidence, not on intuition.
_GARMENT_FAMILY: dict[str, str] = {
    "tshirt": "tee",
    "t-shirt": "tee",
    "trainer": "sneaker",
    "crewneck": "sweater",
    "mockneck": "sweater",
    "turtleneck": "sweater",
    # The -es plurals, which `_norm` cannot fold on its own (it strips ONE trailing 's', and
    # 'dresse'/'skirte' are not nouns). Same job the `_GARMENT_SINGULAR` map does for
    # jean/short/trouser, in the opposite direction — and it is a TRUE variant collapse, not a
    # cross-garment one, so it does not violate the head-noun rule above.
    "dresses": "dress",
    "skirts": "skirt",
    # Board id 5 P1. Dialect variant of one garment, which is what this map is for — a drop
    # holding trousers and slacks is holding one silhouette twice, and without this the
    # per-garment cap would never compare them.
    "slacks": "trousers",
    # Cargos ARE pants — the index files 34 of them under `pant` and 23 under `shorts`, and a
    # separate `cargo` category would match neither. Same dialect-variant job as `slacks`.
    "cargo": "pant",
    "cargos": "pant",
    "cargoes": "pant",
}


# GARMENT_NOUNS stores these three as PLURAL-ONLY (jeans/shorts/trousers) — their singulars are
# absent, and _norm only depluralizes when the singular is in the set. So a title written in the
# SINGULAR ("Straight Jean", "Pleated Trouser") matched no noun and keyed '' — a silent cap
# bypass (board id=7: two jeans shipped). Normalize the singular to the plural key here, in
# canonical_garment's own helper, so GARMENT_NOUNS (shared with first_garment_noun / the intent
# classifier / _clean_shop_query) is untouched. Only these three need it; chinos already carries
# both 'chino' and 'chinos', which is why it never had the bug.
_GARMENT_SINGULAR: dict[str, str] = {
    "jean": "jeans",
    "short": "shorts",
    "trouser": "trousers",
    # Board id 5 P1 — same shape as the three above: retail titles write it singular ("Pleated
    # Slack"), and `slacks` is plural-only in GARMENT_NOUNS for the reason recorded there.
    "slack": "slacks",
}


def _garment_base(tok: str) -> str:
    """The GARMENT_NOUN `tok` denotes, singularized to its canonical key — or '' if none."""
    if tok in GARMENT_NOUNS:
        return _norm(tok)
    base = tok[:-1] if tok.endswith("s") else tok
    if base in GARMENT_NOUNS:
        return base
    return _GARMENT_SINGULAR.get(tok, "")


def _garment_in_token(tok: str) -> str:
    """The garment a single `_TOKEN_RE` token denotes, resolving hyphenated compounds.

    `_TOKEN_RE` keeps hyphens inside a token, which is what `first_garment_noun` needs (the
    vocabulary contains "t-shirt"). But retailers hyphenate freely — "Sweater-Neck",
    "Crew-Neck", "Button-Down" — and a bare `tok in GARMENT_NOUNS` misses all of them, so the
    item gets an empty key and silently bypasses the per-garment cap.

    Three attempts, in order. The whole token FIRST, or the fix would break the vocabulary's own
    hyphenated nouns: splitting "t-shirt" yields "shirt", which would collide every tee with
    every oxford shirt. Then the de-hyphenated join ("crew-neck" -> "crewneck", a real noun).
    Then the parts, last match winning, because compounds are head-final ("shirt-jacket" is a
    jacket). Resolved here rather than in `_TOKEN_RE`, which is shared with the intent
    classifier and `_clean_shop_query`.
    """
    hit = _garment_base(tok)
    if hit or "-" not in tok:
        return hit
    hit = _garment_base(tok.replace("-", ""))
    if hit:
        return hit
    for part in tok.split("-"):
        hit = _garment_base(part) or hit
    return hit


def canonical_garment(text: str) -> str:
    """The garment FAMILY `text` names — a cross-brand dedup key — or '' if none.

    Distinct from `first_garment_noun`, which returns the FIRST noun and is load-bearing for the
    intent classifier / `_clean_shop_query` / `recommend._dedup`. That makes it unusable as a
    dedup key: modifier nouns are themselves in GARMENT_NOUNS, so it yields "oxford" for "Oxford
    Shirt" and "bomber" for "Bomber Jacket" but "jacket" for "Puffy Jacket" — two shirts wouldn't
    collide. English garment compounds are head-final, so take the LAST noun instead.

    Coarse by construction: a denim jacket and a puffer jacket both key `jacket`. Two items with
    the same key are treated as one wasted feed slot (see feed_blend's per-garment cap).
    """
    if not text:
        return ""
    found = ""
    for tok in _TOKEN_RE.findall(text.lower()):
        found = _garment_in_token(tok) or found
    return _GARMENT_FAMILY.get(found, found)


# Conjunctions/commas that separate distinct shop items. Adjacent nouns with NO separator
# between them ("chelsea boots", "trench coat") stay in one segment — only a conjunction or
# comma splits items, so a compound single garment never false-splits.
_CONJ_SPLIT_RE = re.compile(r"\b(?:and|plus|also|then|as well as)\b|[,&/]")


def split_shop_requests(text: str) -> list[str]:
    """Conjunction/comma-separated segments of `text` that each contain a garment noun, in
    order. One (or zero) segment => a normal single-item query; two or more => a multi-item
    request ("find me a shirt and some pants" -> ["find me a shirt", "some pants"]).

    Conservative by design: a segment only counts if it holds a garment noun, so a color
    conjunction with a single garment ("black and navy overshirt") yields one segment, and
    adjacent style nouns in one segment ("chelsea boots", "trench coat") never split. No LLM.
    """
    if not text:
        return []
    return [seg.strip() for seg in _CONJ_SPLIT_RE.split(text) if seg.strip() and has_garment_noun(seg)]


def detected_color(text: str) -> str:
    """First apparel color word in `text`, or '' if none."""
    if not text:
        return ""
    low = text.lower()
    for c in COLOR_WORDS:
        if re.search(rf"\b{c}\b", low):
            return c
    return ""


def detected_colors(text: str) -> list[str]:
    """EVERY apparel color word in `text`, deduped, in COLOR_WORDS order. [] if none.

    The plural of `detected_color`, and it exists because a palette is not one colour. Eura opens
    an aesthetic answer by naming the range -- "deep burgundy, forest green, camel, and black" --
    and a caller that can only see the first of those has thrown away three quarters of what she
    said. `detected_color` stays as-is because its callers want a single constraint to put in a
    query; this is for the callers that want to SCORE against the whole palette.
    """
    if not text:
        return []
    low = text.lower()
    return [c for c in COLOR_WORDS if re.search(rf"\b{c}\b", low)]


_MODIFIER_WORDS: frozenset[str] = COLOR_MODIFIERS | MATERIAL_MODIFIERS


def reinject_modifiers(item: str, utterance: str) -> str:
    """Re-add color/material modifiers the utterance stated but the extracted `item` dropped.

    The gpt-4o-mini `item` extraction sometimes over-collapses ("dark knit sweaters" ->
    "sweaters"); the deterministic cleaner can't re-add words that never reached it. This
    restores any COLOR_MODIFIERS/MATERIAL_MODIFIERS token present in the raw utterance but
    absent from `item`, prepended in utterance order ("dark knit sweaters").

    Token-set membership only (never substring — "tan" never fires on "tanning"), and it reads
    the USER UTTERANCE ONLY, never product titles, so the dedup/offer collision surface (Stone
    Island etc.) is out of play. No-op unless the injection is safe:
      - `item` empty (the handler's empty-query deflect owns that case), or
      - `item` has no garment noun (don't graft modifiers onto a noun-less fallback), or
      - nothing is missing.
    Length is NOT capped here (no controller import); the caller re-caps to its word limit.
    """
    if not item or not has_garment_noun(item):
        return item
    item_tokens = set(_TOKEN_RE.findall(item.lower()))
    missing: list[str] = []
    seen: set[str] = set()
    for tok in _TOKEN_RE.findall(utterance.lower()):
        if tok in _MODIFIER_WORDS and tok not in item_tokens and tok not in seen:
            missing.append(tok)
            seen.add(tok)
    if not missing:
        return item
    return " ".join(missing) + " " + item


# R5 Pass A (Problem 15). A product NAMES something if its title carries a run of at least three
# letters. Lives here rather than in either caller because two layers need the identical rule: the
# blend DROPS an unnamed standalone piece, and the look grader FLAGS an unnamed look item (a look is
# a unit — removing an item moves role coverage, which moves selection). Two copies of a rule that
# decides what ships is how the two surfaces drift apart.
#
# Deliberately weak. This is not a quality bar: "1.75 Leather Belt" is a strap width used as a
# product name and it PASSES, because "Leather Belt" is a real thing a reviewer can judge. The rule
# only catches a title that names nothing at all — a bare SKU ("8438", "8533", both real cards), an
# empty string, a lone size token. Anything stricter starts deciding which real products are well
# enough named, which is an editorial judgment with no mandate behind it.
#
# `[^\W\d_]` rather than `[a-z]`: a title is a merchant string and may be non-ASCII.
_USABLE_NAME_RE = re.compile(r"[^\W\d_]{3,}")

# R6 C4 (rule 1). A title in a script the user cannot read is not a product listing. OBSERVED on
# CD's Set 2 slice: a Patagonia corduroy chino with a fully Japanese title carrying a size, a
# Japanese colour token and SKU 55920, from merchant `kon nichiwa mart`.
#
# THIS IS WHY IT LIVES HERE AND NOT IN THE TITLE STRIPPER. The Japanese case is not a tidy-up — no
# amount of stripping makes that card readable — so it is a DROP, and a drop is a decision about
# what the feed contains. `_USABLE_NAME_RE` above is deliberately non-ASCII-tolerant (a merchant
# string may legitimately carry accents), which is exactly why a CJK title passes it today: the two
# rules answer different questions and both are needed.
#
# LATIN SCRIPT INCLUDING ACCENTS. "Café Racer Jacket" and "Piñata" are English-readable; the bar is
# the SCRIPT, not the character set. The Italian case (`Timberland Felpe Uomo | TB0A6VG6`) is Latin
# and is deliberately NOT caught here — it is caught by the trailing-SKU rule in `display_title`,
# which is the two-mechanism split CD's spec called for. There is no locale field to shortcut it:
# `seller_domain` on a SerpAPI row is the Google interstitial's host, not the merchant's.
_NON_LATIN_RE = re.compile(
    r"[Ͱ-ϿЀ-ӿ԰-֏֐-׿؀-ۿऀ-ॿ"
    r"฀-๿぀-ヿ㐀-䶿一-鿿ꥠ-꥿가-힯]"
)


def is_readable_script(title: Any) -> bool:
    """False when the title carries non-Latin script (CJK, Cyrillic, Arabic, Hebrew, ...)."""
    return not _NON_LATIN_RE.search(str(title or ""))


def has_usable_name(title: Any) -> bool:
    """Does this title name a product at all, in a script the reader can use?

    See `_USABLE_NAME_RE` for why the naming bar is this low, and `_NON_LATIN_RE` for why the
    script check rides in the same predicate rather than in the display path."""
    t = str(title or "")
    return bool(_USABLE_NAME_RE.search(t)) and is_readable_script(t)


# --- shared constraint vocabulary (moved here from services/mart/reference_card.py) ------------
#
# It was invented there for the visual reference card and the rule generalises exactly: a product
# either HAS an attribute or does not, and one that lacks it ARGUES AGAINST the advice rather than
# merely under-specifying it. The conversational shop path needs the identical test, and two
# copies of a calibrated vocabulary would drift. reference_card.py re-imports these names.

# Attributes a product either HAS or does not. `MATERIAL_MODIFIERS` and `COLOR_WORDS` cover
# most of it; these are the functional claims that vocabulary has no reason to carry.
# Tone words. Not in COLOR_WORDS — those are hues — but they have real opposites, and in a
# PICTURE a light-wash jean shown for "dark jeans" contradicts at a glance exactly the way a
# lightweight parka does for "insulated". Colour is the most visible error a card can make.
_TONE_MODIFIERS: frozenset[str] = frozenset({"dark", "light", "pale", "bright", "deep"})

_FUNCTIONAL_MODIFIERS: frozenset[str] = frozenset(
    {
        "insulated",
        "waterproof",
        "water-resistant",
        "merino",
        "thermal",
        "technical",
        "lined",
        "padded",
        "down",
        "windproof",
        "shearling",
        "breathable",
        "packable",
    }
)


def constraint_modifiers(mods: list[str]) -> list[str]:
    """The modifiers a product can CONTRADICT, as opposed to merely under-specify.

    This distinction is the whole difference between two failures. "insulated parka" answered with
    a LIGHTWEIGHT parka is wrong — insulation is a property the product does or does not have, and
    the card argues against the advice. "chunky sneaker" answered with an ordinary sneaker is
    merely less specific; it still shows a sneaker, which is what the user needed to see.

    So colour, material and function must match before a fallback row is accepted, and silhouette
    words (chunky, oversized, relaxed, boxy, wide-leg, fitted) must not be required to. Requiring
    them was measured dropping "chunky sneaker" entirely — a real recommendation, carded as
    nothing, because no product title in the index contains the word "chunky".
    """
    return [
        m
        for m in mods
        if m in COLOR_WORDS
        or m in MATERIAL_MODIFIERS
        or m in _FUNCTIONAL_MODIFIERS
        or m in _TONE_MODIFIERS
        or m in WEIGHT_MODIFIERS
        or m in PATTERN_MODIFIERS
        # A garment word among the modifiers is a SUBTYPE the fold dropped (see `_search_tokens`).
        # "cargos" answered with a pleated trouser contradicts; it does not under-specify.
        or m in GARMENT_NOUNS
    ]


def subtype_token(phrase: str) -> str:
    """The garment word the FAMILY FOLD threw away, or '' when nothing was lost.

    `canonical_garment` deliberately folds onto a coarse family key — "cargos" -> `pant`,
    "hoodie" -> `sweatshirt` — which is right for finding the shelf and wrong for choosing what
    sits on it: every trouser in the catalogue is a `pant`, so "wide-leg cargos" comes back a
    pleated herringbone trouser and the word that carried the whole request is gone.

    So when the fold CHANGES the word, hand the original back as a token the caller can require.
    Returned SINGULAR, because the token goes into a substring test against product titles and the
    catalogue says "CARGO PANT" while the user says "cargos" — `cargos` matches nothing.

    Generalised from `reference_card._search_tokens`, which did this inline for one caller. '' when
    the fold was lossless (plural/singular folds share a stem and carry no extra meaning).
    """
    tokens = _TOKEN_RE.findall((phrase or "").lower())
    if not tokens:
        return ""
    head = tokens[-1]
    family = canonical_garment(phrase) or ""
    if not head or not family:
        return ""
    if family in head or head in family:
        return ""  # lossless fold — nothing was dropped
    return head[:-1] if head.endswith("s") and head[:-1] in GARMENT_NOUNS else head
