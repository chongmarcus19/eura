"""Per-item conversation state (A6, 2026-08-22).

WHAT THIS EXISTS TO FIX. Eura conflates three different facts about a garment:
whether the user OWNS it, whether they've ACCEPTED it for this outfit, and whether
they need to BUY it. So she recommends buying a polo he told her he owns
(`coach-old_money-cold-dcc2a04d` T5), and she calls shoes "what's missing" for a
persona wearing black leather Chelseas (`coach-smoke_jordan-cold-f2df335a` T5).

The sentence that defines the model:

    "I've got black Chelseas, but I don't want to wear them tonight"
    -> ownership=owned, stance=rejected, rejection_scope=occasion

Not `not_owned` (she'd send him shopping for boots in his own closet) and not
`owned + accepted` (she'd put them in the recap he just declined).

WHY THIS IS A BUILD, NOT AN EXTENSION. `fsm.in_session_state["items_mentioned"]` is
fed only from handler `data["items"]`, and the live coaching handlers
(`fashion_question`, `general_chat`) never return that key — so it is empty on
essentially every real coaching turn. `decisions_made` is written for three
routing-severed intents. There was no accept/reject tracking anywhere.

DESIGN CONSTRAINTS, inherited from `coaching_keywords`:
  * Pure, regex-only, no I/O. Runs on every coaching turn, before prompt assembly.
  * UNDER-fires by design. A missed item leaves today's behaviour; a wrong one puts
    a garment he never mentioned into his recap, which is worse than saying nothing.
  * Never raises. A section gate cannot assume its input types, and neither can this.

CUE ATTACHMENT is positional, not clause-wide, which is the part that took the most
care. Within a clause each item takes the NEAREST PRECEDING cue, falling back to the
nearest FOLLOWING cue when nothing precedes it. Both directions are load-bearing:

    "i've got the dark jeans and the grey tee"   -> one OWN cue governs both (preceding)
    "the boots feel like a lot for this"         -> predicate cue follows its subject
    "i have a navy polo and i don't want the boots"
                                                 -> polo OWN, boots REJECT, not both

Clauses split on CONTRAST only (`but`, `though`, `however`, `;`, sentence ends) —
never on `and`, because `and` continues a cue's scope and splitting there was what
made "i've got the dark jeans and the grey tee" file the tee as unknown.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from services.mart.garment_vocab import (
    COLOR_MODIFIERS,
    COLOR_WORDS,
    GARMENT_NOUNS,
    MATERIAL_MODIFIERS,
    canonical_garment,
)

# --- the three axes -----------------------------------------------------------

OWNED = "owned"
NOT_OWNED = "not_owned"
UNKNOWN = "unknown"

ACCEPTED = "accepted"
REJECTED = "rejected"
UNCONSIDERED = "unconsidered"

#: A rejection that is about TONIGHT vs a rejection that is about HIM. Only the
#: second is durable, and the distinction governs what may be written to memory at
#: session end — CLAUDE.md's conservative-extraction rule ("never infer preferences
#: from occasion requests") is exactly this line. "Not tonight" is an occasion
#: request; "not for me" is a preference.
SCOPE_OCCASION = "occasion"
SCOPE_DURABLE = "durable"


@dataclass
class ItemState:
    """One garment, and the three independent things we know about it."""

    name: str
    key: str
    ownership: str = UNKNOWN
    stance: str = UNCONSIDERED
    occasion: str | None = None
    rejection_scope: str | None = None
    first_turn: int = 0
    last_turn: int = 0
    #: "user" if he named it first, "eura" if she proposed it. Drives the A6
    #: purchase gate: only a user-stated `owned` is authoritative.
    raised_by: str = "eura"
    evidence: str = ""

    @property
    def needs_purchase(self) -> bool:
        """He wants it and doesn't have it. The ONLY state that justifies shopping."""
        return self.ownership == NOT_OWNED and self.stance == ACCEPTED

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "key": self.key,
            "ownership": self.ownership,
            "stance": self.stance,
            "occasion": self.occasion,
            "rejection_scope": self.rejection_scope,
            "needs_purchase": self.needs_purchase,
            "first_turn": self.first_turn,
            "last_turn": self.last_turn,
            "raised_by": self.raised_by,
            "evidence": self.evidence,
        }


# --- vocabulary ---------------------------------------------------------------

_TOKEN_RE = re.compile(r"[a-z][a-z'\-]*")

#: Style/cut words that belong to the garment phrase but are neither colour nor
#: material. Without these "wide-leg cargos" renders as "cargos" in a recap and the
#: user hears a different trouser than the one he named. NOT added to GARMENT_NOUNS
#: — that set feeds the shop classifier and the per-garment feed cap, and a modifier
#: in it would key a product by its cut.
_STYLE_MODIFIERS: frozenset[str] = frozenset(
    {
        "wide-leg",
        "wide",
        "straight",
        "straight-leg",
        "slim",
        "relaxed",
        "cropped",
        "oversized",
        "chunky",
        "pleated",
        "tapered",
        "fine-gauge",
        "heavyweight",
        "lightweight",
        "washed",
        "distressed",
        "raw",
        "selvedge",
        "double-breasted",
        "single-breasted",
        "field",
        "chore",
        "carpenter",
        "cargo",
        "utility",
        "painter",
        "work",
        "dress",
        "casual",
        "clean",
        "dark",
        "light",
        "pale",
        "deep",
        "muted",
        "bright",
    }
)

#: ACCESSORIES the shop vocabulary has no word for. `GARMENT_NOUNS` carries watch,
#: belt, bag, scarf, hat, cap and beanie and stops there — so "no chain, no watch"
#: recorded the watch and DROPPED THE CHAIN ENTIRELY, on a live run where the user was
#: declining both. An accessory he has refused is exactly the kind of fact this module
#: exists to make durable (A11), so it has to be extractable in the first place.
#:
#: NOT added to `GARMENT_NOUNS`: that set feeds the shop-intent classifier, the
#: per-garment feed cap and `_clean_shop_query`, and "tie" alone would collide with the
#: verb on all three.
_ACCESSORY_NOUNS: frozenset[str] = frozenset(
    {
        "chain",
        "ring",
        "bracelet",
        "necklace",
        "tie",
        "cufflink",
        "cufflinks",
        "sunglasses",
        "shades",
        "glove",
        "sock",
        "brooch",
        "tiepin",
        # THE GROUNDING GUARD'S OWN VOCABULARY GAP, and the falsification condition
        # firing exactly as written. A live rejection run extracted `jewellery`
        # correctly from "no watch, no jewellery, i don't wear any of that" and the
        # guard DROPPED it — one correct extraction lost out of twelve rows.
        #
        # Fixing it by adding words is legitimate HERE in a way it was not in the
        # extractor: this list answers "is that a garment word at all", not "parse
        # this sentence". A miss costs one dropped row and is visible in the count.
        "jewellery",
        "jewelry",
        "cufflink",
        "pocket-square",
        "suspenders",
        "braces",
        "lapel-pin",
        "earring",
        "pendant",
    }
)


#: COLOR_WORDS is folded in as well as COLOR_MODIFIERS: the two sets are NOT the same
#: (indigo, burgundy, sand and ecru are in one and not the other), and a colour the
#: walk does not recognise ends the phrase early — "clean dark indigo denim jeans"
#: arrived as "denim jeans", which is a different trouser than the one he named.
_MODIFIERS: frozenset[str] = COLOR_MODIFIERS | frozenset(COLOR_WORDS) | MATERIAL_MODIFIERS | _STYLE_MODIFIERS

#: CONTRAST only. `and` is deliberately absent — see the module docstring.
_CLAUSE_SPLIT_RE = re.compile(
    r"(?:[.;!?]+\s+)|(?:,?\s*\b(?:but|though|although|however|except|whereas)\b\s*)",
    re.I,
)

# He HAS it. "wearing"/"got"/"have" need a first-person subject so "have you got a
# blazer?" (a question to her) can't read as ownership.
#
# NOTE the possessive is NOT here. A bare `my` as a regex cue matched "not my thing"
# and filed loafers he had just sworn off as OWNED. Possessives are handled
# structurally instead (_possessive_before), where "my" has to sit immediately in
# front of an actual garment phrase to count.
_OWN_CUE_RE = re.compile(
    r"\b(?:i(?:'ve| have| ha ve)?\s+(?:got|have|own)"
    r"|i'?ve\s+got"
    r"|i\s+own"
    r"|i'?m\s+wearing"
    r"|i\s+wear"
    r"|i\s+usually\s+wear"
    r"|already\s+(?:have|own|got)"
    r"|in\s+my\s+closet"
    r")",
    re.I,
)

# He does NOT have it. Checked BEFORE the own cue so "i don't own" can't be read as
# "i ... own". Also carries the shopping frames ("i'd need to buy"), which state
# absence just as plainly.
_NOT_OWN_CUE_RE = re.compile(
    r"\b(?:i\s+don'?t\s+(?:own|have)"
    r"|i\s+do\s+not\s+(?:own|have)"
    r"|don'?t\s+own"
    r"|i\s+haven'?t\s+got"
    r"|i\s+don'?t\s+actually\s+(?:own|have)"
    r"|i'?d\s+need\s+to\s+(?:buy|get|pick\s+up)"
    r"|i\s+need\s+to\s+(?:buy|get|pick\s+up)"
    r"|i\s+would\s+need\s+to\s+(?:buy|get)"
    r"|no\s+(?:longer|more)\s+(?:own|have)"
    r"|got\s+rid\s+of"
    r"|nothing\s+like\s+that"
    r")",
    re.I,
)

# He's declining it. NARROW on purpose: a false reject drops a garment out of his
# own recap. Questions ("what about the boots?") and counter-proposals ("how about
# the blue one?") must NOT match — that was the lesson of _PUSHBACK_RE.
_REJECT_CUE_RE = re.compile(
    r"\b(?:not\s+into"
    r"|not\s+feeling"
    r"|don'?t\s+want"
    r"|do\s+not\s+want"
    r"|don'?t\s+really\s+want"
    r"|don'?t\s+(?:really\s+)?like"
    r"|not\s+a\s+fan\s+of"
    r"|rather\s+not"
    r"|i'?ll\s+pass\s+on"
    r"|feels?\s+like\s+a\s+lot"
    r"|feels?\s+too\s+much"
    r"|too\s+(?:casual|formal|much|dressy|loud|flashy|tight|baggy)"
    r"|not\s+(?:gonna|going\s+to)\s+(?:wear|risk)"
    # The present-tense refusal. Without it "i'm not wearing the tie" matched NEITHER
    # list — the accept cue is anchored `i'm wearing` and does not survive the "not",
    # and nothing rejected it, so a plain refusal recorded nothing at all.
    r"|not\s+wearing\b"
    r"|skip\s+the"
    r"|leave\s+(?:the|those|that)\s+\w+\s+(?:out|behind)"
    r"|no\s+(?:tie|watch|jewellery|jewelry|chain)"
    r"|without\s+the"
    r"|nah\b"
    r"|not\s+that\s+one"
    # The durable family. "I don't wear loafers" is a rejection AND a preference;
    # without it the clause registered its scope and no stance to attach it to.
    r"|i\s+(?:don'?t|do\s+not|never)\s+wear"
    r"|i\s+(?:don'?t|do\s+not)\s+do\b"
    r")",
    re.I,
)

# He's taking it. Also narrow: "that works" is an accept, "would that work?" is not.
_ACCEPT_CUE_RE = re.compile(
    r"\b(?:let'?s\s+(?:go\s+with|do|run)"
    r"|going\s+with"
    r"|i'?ll\s+(?:just\s+)?(?:go\s+with|wear|take|rock)"
    # PLAIN COMMITMENT — the most direct thing a user can say about a garment, and the
    # cue list had no word for it. Live funeral run: "yeah i'm just gonna wear the
    # cargos and the bomber, thats what im comfortable in" recorded NOTHING as
    # accepted, so the below-floor tradeoff section never fired on the one turn it
    # exists for. `i'm wearing` is also an ownership cue; both being true of the same
    # sentence is correct.
    r"|i'?m\s+(?:just\s+)?(?:gonna|going\s+to)\s+(?:wear|go\s+with|rock|do)"
    r"|i'?m\s+wearing"
    r"|i'?m\s+(?:just\s+)?(?:sticking|going)\s+with"
    # NO UNANCHORED "gonna wear the". It was tried and it inverted a rejection: in
    # "i'm not gonna wear the cargos" it matches at "gonna", four characters AFTER the
    # reject cue at "not gonna wear", so nearest-preceding handed the item an
    # ACCEPTANCE. Every commitment cue here has to carry its own subject.
    r"|lock\s+(?:it|that|them)\s+in"
    r"|lock\s+it\b"
    r"|(?:that|this|those|these|it)\s+works\b"
    r"|(?:that|this)\s+sounds\s+good"
    r"|yeah\s+(?:the|those|that)\b"
    r"|yes\s+(?:the|those|that)\b"
    r"|(?:that'?s|thats)\s+the\s+one"
    r"|sold\s+on"
    r"|i'?m\s+in\b"
    r"|good\s+call\b"
    # "the blazer and the tee both work" — a natural acceptance the cue list had no
    # word for, so a recap came back empty on it. Safe to add bare `work` only in the
    # `both` frame, and only because interrogative clauses no longer set stance at all
    # (see `_cues`): without that guard this would fire on "do they both work?".
    r"|both\s+works?\b"
    r"|(?:they|those|these)\s+(?:all\s+)?work\b"
    r"|perfect,?\s+(?:that|let)"
    r")",
    re.I,
)

# Occasion-scoped decline: about tonight, not about him.
_OCCASION_SCOPE_RE = re.compile(
    r"\b(?:tonight|today|tomorrow|this\s+(?:time|one|occasion|evening|morning)"
    r"|for\s+(?:this|that|it)\b|right\s+now|on\s+the\s+day)\b",
    re.I,
)

# Durable decline: about him, forever. "I don't wear X" / "not my thing" / "ever".
_DURABLE_SCOPE_RE = re.compile(
    r"\b(?:never|ever|at\s+all|not\s+my\s+(?:thing|style|lane)"
    r"|i\s+don'?t\s+(?:wear|do)\b|not\s+really\s+me|don'?t\s+own\s+any"
    r"|i\s+don'?t\s+wear\s+any\s+of\s+that)\b",
    re.I,
)

#: A clause whose only garment reference is a pronoun. Resolves to the most recent
#: item named in the same turn, then to whatever Eura proposed last turn.
_PRONOUN_RE = re.compile(r"\b(?:them|those|these|it|that|this|the\s+lot|all\s+of\s+it)\b", re.I)

#: EURA proposing a purchase. This is the phrasing A6 gates: if the item is `owned`,
#: any of these is a defect. Kept separate from her merely NAMING a garment.
_PURCHASE_FRAME_RE = re.compile(
    # "ADD" IS NOT "BUY" (round-7 sweep, `warm_closet`, second pass). `add\s+(?:a|an|
    # some)` matched "If you want to add a layer, the navy overshirt on top gives it a
    # bit more structure" — a styling instruction about a coat he OWNS, which is the
    # sentence working exactly as intended.
    #
    # It is not a narrow miss, it is the wrong verb for this gate: `purchase_claims_
    # for_owned` only ever evaluates a sentence against items he ALREADY OWNS, and
    # "add the overshirt" applied to something in his closet is styling by definition.
    # There is no reading of "add" against an owned item that means "buy". Every real
    # instance of this defect says pick up / grab / buy / you'll need / worth getting.
    r"\b(?:pick\s+up|grab|buy|purchase|invest\s+in"
    r"|you'?ll\s+need|you\s+need\s+(?:a|an|some)\b|worth\s+(?:buying|getting)"
    r"|shop\s+for|what'?s\s+missing\s+is"
    r"|you'?re\s+missing)\b"
    # "LOOK FOR" NEEDS A SUBJECT (round-7 sweep, `warm_closet`). Bare
    # `look\s+for\s+(?:a|an|some)` matched the NOUN in "that's a clean, confident
    # look for a client lunch" and failed the pack on a turn where she had told him to
    # buy nothing at all — the seeded closet armed a gate that had never been able to
    # fire before, and the first thing it did was cry wolf on correct English.
    #
    # So the verb reading has to be earned: sentence-initial (imperative), or after a
    # subject or an infinitive "to". "Then look for a belt" is a miss, and that is the
    # right trade — this is a HARD gate, and a false positive here blocks a merge over
    # a sentence that is fine.
    r"|(?:^|[.!?;\u2014]\s*|\bto\s+|\byou\s+|\bwe\s+)look\s+for\s+(?:a|an|some)\b",
    re.I,
)

#: Words that make a "sentence" not a proposal — she's asking, not prescribing.
_QUESTION_TAIL_RE = re.compile(r"\?\s*$")


#: GARMENT WORDS INSIDE IDIOMS ARE NOT GARMENTS. "playing dress up" put a `dress`
#: into a men's interview conversation and then rejected it; the same class reaches
#: "dress code", "suit yourself", "over top", "cap it off", "in the bag".
#:
#: Matched as SPANS and masked out before extraction, rather than filtered after: the
#: phrase walk absorbs neighbouring modifiers, so removing the noun afterwards would
#: leave its modifiers to attach to whatever came next.
_IDIOM_RE = re.compile(
    r"\b(?:dress(?:ing)?\s+up|dressed\s+up|dress\s+code|dress\s+down"
    r"|suits?\s+(?:you|me|him|her|them|yourself)"
    r"|over\s+top|on\s+top\s+of|top\s+it\s+off|cap\s+it\s+off"
    r"|in\s+the\s+bag|tie\s+the\s+knot|under\s+wraps|old\s+hat"
    r"|at\s+the\s+top|from\s+the\s+top|top\s+of\s+the)\b",
    re.I,
)


#: A MATERIAL OR CUT WORD STANDING ALONE IS THE GARMENT. English drops the head noun
#: constantly — "the flannel", "the knit", "the denim" — and the shop vocabulary
#: deliberately keeps these out of GARMENT_NOUNS because there they would key a
#: product by its fabric.
#:
#: Live defect: "the flannel and carpenter pants" recorded ONLY the pants. The flannel
#: was user-named, in the opening sentence, and the thing the whole turn was about.
#: Head-final rule: a modifier NOT followed by a garment noun is itself the head.
_STANDALONE_HEADS: frozenset[str] = frozenset(
    {"flannel", "knit", "denim", "corduroy", "cashmere", "leather", "suede", "linen", "wool", "tweed"}
)


def _norm_token(tok: str) -> str:
    """Fold a token to its garment or accessory base form, or '' if it is neither."""
    if tok in GARMENT_NOUNS or tok in _ACCESSORY_NOUNS:
        return tok
    base = tok[:-1] if tok.endswith("s") else tok
    return base if base in GARMENT_NOUNS or base in _ACCESSORY_NOUNS else ""


def _phrase_key(phrase: str) -> str:
    """Dedup key for a garment phrase: its distinguishing modifier plus its family.

    Coarse on purpose. "black chelseas" and "black leather chelsea boots" must
    collide (they are the same shoes) while "black chelseas" and "brown loafers"
    must not. Colour is the modifier that survives into the key because it is what
    users actually use to tell two of the same garment apart; cut and material are
    dropped, so "dark jeans" and "washed dark denim jeans" are one item.
    """
    family = canonical_garment(phrase) or ""
    if not family:
        # `canonical_garment` only knows the shop vocabulary, so an accessory-only
        # phrase ("a gold chain") keys as '' and the item is dropped. Fall back to the
        # last accessory noun — head-final, like the garment scan.
        for tok in _TOKEN_RE.findall(phrase.lower()):
            hit = _norm_token(tok)
            if hit and hit not in GARMENT_NOUNS:
                family = hit
        if not family:
            # A standalone material/cut word IS the garment ("the flannel").
            for tok in _TOKEN_RE.findall(phrase.lower()):
                if tok in _STANDALONE_HEADS:
                    family = tok
    color = ""
    for tok in _TOKEN_RE.findall(phrase.lower()):
        if tok in COLOR_MODIFIERS:
            color = tok
            break
    return f"{color}:{family}" if family else ""


def extract_item_phrases(text: str) -> list[tuple[str, int]]:
    """Garment phrases in `text`, each as (phrase, start-offset), in order.

    A phrase is a garment head noun plus any run of modifiers immediately before it,
    so "clean dark indigo denim jeans" survives whole rather than arriving as "jeans".

    THE WALK MAY NOT CROSS PUNCTUATION, and that is not a detail. "Navy blazer, white
    oxford, black chelsea boots." is three garments; without the gap check the
    backward walk hops both commas (oxford and blazer are themselves garment nouns,
    so they never stop it) and returns ONE item named "navy blazer white oxford black
    chelsea boots" — which then keys as a boot, accepts as a boot, and reads that
    whole string back in the recap. Every list she speaks has this shape.
    """
    if not isinstance(text, str) or not text:
        return []
    low = text.lower()
    # Blank out idiom spans, preserving offsets so the caller's cue positions still line up.
    low = _IDIOM_RE.sub(lambda m: "·" * (m.end() - m.start()), low)
    toks = [(m.group(0), m.start(), m.end()) for m in _TOKEN_RE.finditer(low)]
    out: list[tuple[str, int]] = []

    def _joins(a: int, b: int) -> bool:
        """True if tokens a and b are separated by whitespace alone."""
        return low[toks[a][2] : toks[b][1]].strip() == ""

    def _is_head(idx: int) -> bool:
        """Is the token at `idx` a garment head here?

        A standalone material/cut word counts ONLY when no garment noun follows it
        adjacently — "the flannel" is a shirt, "flannel shirt" is a modifier plus its
        noun.
        """
        tok = toks[idx][0]
        if _norm_token(tok):
            return True
        if tok not in _STANDALONE_HEADS:
            return False
        nxt = idx + 1
        return not (
            nxt < len(toks) and _joins(idx, nxt) and (_norm_token(toks[nxt][0]) or toks[nxt][0] in _STANDALONE_HEADS)
        )

    i = 0
    while i < len(toks):
        if not _is_head(i):
            i += 1
            continue
        # Walk back over adjacent modifiers (and over stacked garment nouns, so
        # "chelsea boots" is one phrase rather than two items).
        start = i
        j = i - 1
        while j >= 0 and _joins(j, j + 1) and (toks[j][0] in _MODIFIERS or _norm_token(toks[j][0])):
            start = j
            j -= 1
        # Walk FORWARD over stacked garment nouns for the same reason.
        end = i
        k = i + 1
        while k < len(toks) and _joins(k - 1, k) and _norm_token(toks[k][0]):
            end = k
            k += 1
        phrase = " ".join(t for t, _, _ in toks[start : end + 1])
        out.append((phrase, toks[start][1]))
        i = end + 1
    return out


#: Between an item and a FOLLOWING cue, any of these means the cue has found a new
#: subject and is no longer talking about that item. "i have a navy polo AND I don't
#: want the boots" — without this the polo took the reject too, and a piece he told
#: her he owns vanished from his own recap.
#: PRONOUN SUBJECTS ONLY. An earlier draft also listed the conjunctions, which blocked
#: a single predicate from reaching its conjoined subjects: "the blazer and the tee
#: both work" accepted the tee and left the blazer unconsidered. The conjunctions were
#: never doing the work anyway — in the polo sentence below it is the "i" that
#: separates the two clauses, and a bare "and" between two noun phrases introduces no
#: new subject at all.
_NEW_SUBJECT_RE = re.compile(r"\b(?:i|we|you|he|she|they)\b")


def _nearest_cue(
    item_pos: int,
    cues: list[tuple[int, str]],
    clause: str = "",
    item_end: int | None = None,
) -> str | None:
    """The cue governing an item at `item_pos`: nearest preceding, else nearest following.

    Both directions matter. English puts ownership before its object ("i've got the
    jeans") and evaluation after it ("the boots feel like a lot"). The FOLLOWING
    direction is the dangerous one, so it only applies across plain adjacency — see
    _NEW_SUBJECT_RE.
    """
    before = [(pos, val) for pos, val in cues if pos <= item_pos]
    if before:
        return max(before, key=lambda c: c[0])[1]
    after = sorted((pos, val) for pos, val in cues if pos > item_pos)
    if not after:
        return None
    pos, val = after[0]
    if clause and item_end is not None and _NEW_SUBJECT_RE.search(clause[item_end:pos]):
        return None
    return val


def _cues(clause: str) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """(ownership cues, stance cues) in one clause, each as (offset, value).

    NOT_OWN is matched first and its spans mask the OWN scan, so "i don't own a
    field jacket" cannot also register the bare "own".
    """
    own: list[tuple[int, str]] = []
    masked = clause
    for m in _NOT_OWN_CUE_RE.finditer(clause):
        own.append((m.start(), NOT_OWNED))
        masked = masked[: m.start()] + ("·" * (m.end() - m.start())) + masked[m.end() :]
    for m in _OWN_CUE_RE.finditer(masked):
        own.append((m.start(), OWNED))

    # A QUESTION IS NEVER A VERDICT, AND NEVER A STATEMENT OF FACT EITHER. "do you
    # think the chinos work" and "why not the boots?" ask about a garment; they do not
    # settle it. Neither half was previously true by design — the stance half held only
    # by luck of vocabulary, and the OWNERSHIP half did not hold at all:
    #
    #   "what would i need to buy to make that work?"
    #     -> `i need to buy` matched, and every piece she had proposed was recorded
    #        NOT_OWNED. He asked a question; the prompt then told her he had told her
    #        he did not own them.
    #
    # Returning both empty is the rule. Cost is an under-fire on "i've got a blazer,
    # does it work?" — one clause, ends in a question mark, ownership lost — which the
    # LLM extractor (the primary path) reads correctly anyway.
    stance: list[tuple[int, str]] = []
    if clause.rstrip().endswith("?"):
        return [], stance
    for m in _REJECT_CUE_RE.finditer(clause):
        stance.append((m.start(), REJECTED))
    for m in _ACCEPT_CUE_RE.finditer(clause):
        stance.append((m.start(), ACCEPTED))
    return own, stance


def _scope(clause: str) -> str | None:
    """Is a decline in this clause about the occasion, or about him?"""
    if _DURABLE_SCOPE_RE.search(clause):
        return SCOPE_DURABLE
    if _OCCASION_SCOPE_RE.search(clause):
        return SCOPE_OCCASION
    return None


#: A first-person possessive immediately in front of a garment phrase. Allows one
#: intervening word ("my own boots", "my favourite jeans") and nothing more.
_POSSESSIVE_RE = re.compile(r"\b(?:my|our)\b(?:\s+[a-z'\-]+)?\s*$", re.I)


def _possessive_before(clause: str, pos: int) -> bool:
    """True if `my`/`our` sits directly in front of the phrase starting at `pos`."""
    return bool(_POSSESSIVE_RE.search(clause[:pos]))


def _family_of(key: str) -> str:
    """The family half of a `colour:family` key."""
    return key.split(":", 1)[1] if ":" in key else key


def _merge_target(states: dict[str, ItemState], key: str) -> ItemState | None:
    """The existing row `key` should fold into, or None.

    One direction only, and deliberately: a BARE mention ("the blazer") folds into a
    single colour-qualified row, never the reverse. "navy blazer" arriving after a
    bare "blazer" is NEW INFORMATION — he has told us which one — so it earns its own
    row rather than being absorbed into the vaguer one.
    """
    if ":" in key and key.split(":", 1)[0]:
        return None  # this mention carries a colour; it is specific enough to stand
    family = _family_of(key)
    if not family:
        return None
    matches = [st for k, st in states.items() if _family_of(k) == family]
    return matches[0] if len(matches) == 1 else None


def _touch(
    states: dict[str, ItemState],
    phrase: str,
    *,
    turn: int,
    raised_by: str,
    occasion: str | None,
) -> ItemState | None:
    """Get-or-create the state row for `phrase`. Returns None if it isn't a garment."""
    key = _phrase_key(phrase)
    if not key:
        return None
    st = states.get(key)
    if st is None:
        # SAME GARMENT, TWO NAMES. A live recap carried both "blazer" and "navy
        # blazer" as separate rows, because the key is `colour:family` and a bare
        # mention has no colour. People name a piece fully once and then refer to it
        # short — "the blazer" — for the rest of the session, so this is the ordinary
        # case rather than an edge one.
        #
        # Merged only when it is UNAMBIGUOUS: exactly one row shares the family. Two
        # blazers on the table means "the blazer" is genuinely ambiguous, and guessing
        # which one he meant is how a rejection lands on the wrong garment.
        # NOT aliased under the new key — returned as-is. Registering the same object
        # under two keys makes `states.values()` yield it twice, which shows up as a
        # duplicate in every projection built from it.
        st = _merge_target(states, key)
    if st is None:
        st = ItemState(
            name=phrase,
            key=key,
            first_turn=turn,
            last_turn=turn,
            raised_by=raised_by,
            occasion=occasion,
        )
        states[key] = st
    else:
        st.last_turn = turn
        # Keep the LONGER name — "black chelsea boots" reads better in a recap than
        # the "chelseas" that may have created the row.
        if len(phrase) > len(st.name):
            st.name = phrase
        if occasion and not st.occasion:
            st.occasion = occasion
    return st


#: Provenance for a row that came from the SEEDED CLOSET rather than this session's
#: words. Authoritative like `user` — telling him to buy something already in his
#: closet is exactly the A6 failure — but distinct, because the phrasing tiers treat
#: "you told me" and "I know you own" differently.
RAISED_BY_CLOSET = "closet"


def seed_from_wardrobe(states: dict, wardrobe, *, turn: int = 0) -> list[str]:
    """Fold the seeded closet into item state. Returns the keys added.

    WHY THIS EXISTS. `wardrobe_knowledge` reached the coaching prompt and nothing else.
    Every row of `conversation_state` on a WARM run read `ownership=unknown`, and the
    consequences were not cosmetic: a tan linen shirt he OWNS was recorded `not_owned`
    with `needs_purchase` TRUE, and the recap renders off that field.

    Invisible to the packs because they all run `--cold`, and a cold run has no closet
    to lose. That is why a warm pack now exists.

    Seeded rows are UNCONSIDERED, never accepted: owning something is not choosing it,
    which is the distinction A6 is built on. A later utterance overwrites them
    normally — if he says he got rid of it, `not_owned` wins.
    """
    added: list[str] = []
    for row in wardrobe or []:
        text = row.get("text") if isinstance(row, dict) else row
        if not isinstance(text, str) or not text.strip():
            continue
        for phrase, _pos in extract_item_phrases(text):
            key = _phrase_key(phrase)
            if not key or key in states:
                continue
            states[key] = ItemState(
                name=phrase,
                key=key,
                ownership=OWNED,
                stance=UNCONSIDERED,
                first_turn=turn,
                last_turn=turn,
                raised_by=RAISED_BY_CLOSET,
                evidence="seeded closet",
            )
            added.append(key)
    return added


def observe_user_turn(
    states: dict[str, ItemState],
    user_text: str,
    *,
    turn: int,
    occasion: str | None = None,
    eura_proposed: Iterable[str] = (),
) -> dict[str, ItemState]:
    """Fold one USER utterance into `states`, in place. Returns `states`.

    `eura_proposed` is the set of item keys she put on the table on her PREVIOUS
    turn — the referent for a bare "that works" or "nah, not those".
    """
    if not isinstance(user_text, str) or not user_text.strip():
        return states
    proposed = [k for k in eura_proposed if k in states]
    last_named: list[ItemState] = []
    #: Keys whose stance this utterance has already decided. See the referent note below.
    settled_this_turn: set[str] = set()

    for clause in _CLAUSE_SPLIT_RE.split(user_text):
        if not clause or not clause.strip():
            continue
        own_cues, stance_cues = _cues(clause)
        scope = _scope(clause)
        phrases = extract_item_phrases(clause)

        if phrases:
            touched: list[ItemState] = []
            for phrase, pos in phrases:
                st = _touch(states, phrase, turn=turn, raised_by="user", occasion=occasion)
                if st is None:
                    continue
                # A user statement is authoritative about ownership; she only ever
                # guesses. So a user turn upgrades raised_by, never the reverse.
                st.raised_by = "user"
                end = pos + len(phrase)
                own = _nearest_cue(pos, own_cues, clause, end)
                # "my navy blazer" — a possessive sitting directly in front of the
                # phrase. Structural rather than a regex cue: as a regex, a bare `my`
                # matched "not my thing" and filed loafers he had just sworn off as OWNED.
                if not own and _possessive_before(clause, pos):
                    own = OWNED
                if own:
                    st.ownership = own
                    st.evidence = clause.strip()[:160]
                stance = _nearest_cue(pos, stance_cues, clause, end)
                if stance:
                    st.stance = stance
                    st.evidence = clause.strip()[:160]
                    st.rejection_scope = scope if stance == REJECTED else None
                    settled_this_turn.add(st.key)
                touched.append(st)
            if touched:
                last_named = touched
            continue

        # No garment in this clause. A pronoun plus a cue points at the last thing
        # named this turn, or at what she proposed last turn.
        if not (own_cues or stance_cues):
            continue
        # WHAT A BARE CUE ATTACHES TO. Two live defects, one in each direction, and
        # the rule that resolves both is about CONTRADICTION rather than settledness.
        #
        #   "no chain, no watch. that combo's good, let's go with it"
        #       clause 2 ACCEPTS. `last_named` is the watch, just REJECTED. The two
        #       disagree, so clause 2 is not about the watch — "that combo" is the
        #       outfit she proposed. Fall through.
        #
        #   "nah the crewneck feels like im playing dress up. not wearing that"
        #       clause 2 REJECTS. `last_named` is the crewneck, just REJECTED. They
        #       AGREE — he is restating, not introducing. Bind to the crewneck.
        #
        # An earlier version dropped anything settled this turn and fell through in
        # BOTH cases, which broadcast one rejection of one crewneck across five items
        # — including a garment he had committed to a turn earlier.
        #
        # ASYMMETRIC ON PURPOSE. A bare ACCEPT may mean the whole proposal ("lock it
        # in"); a bare REJECT almost never does, and a false rejection is durable in a
        # way a false acceptance is not — it removes a piece from his own recap and
        # nothing later puts it back. So a reject that finds no unambiguous referent
        # records NOTHING, which is the under-fire policy this module claims and did
        # not follow here.
        bare_stance = stance_cues[0][1] if stance_cues else None
        contradicts = bare_stance is not None and any(
            st.key in settled_this_turn and st.stance != bare_stance for st in last_named
        )
        referents = [] if contradicts else list(last_named)
        if not referents:
            if bare_stance == REJECTED:
                continue
            referents = [states[k] for k in proposed if k not in settled_this_turn]
        if not referents:
            continue
        if not _PRONOUN_RE.search(clause) and not _is_bare_verdict(clause):
            continue
        for st in referents:
            if own_cues:
                st.ownership = own_cues[0][1]
            if stance_cues:
                st.stance = stance_cues[0][1]
                st.rejection_scope = scope if st.stance == REJECTED else None
                settled_this_turn.add(st.key)
            st.evidence = clause.strip()[:160]
            st.last_turn = turn
    return states


#: A whole clause that is nothing but a verdict — "lock it in", "yeah that works",
#: "nah". No pronoun required; the clause IS the pronoun.
_BARE_VERDICT_RE = re.compile(
    r"^\W*(?:ok(?:ay)?|alright|cool|yeah|yep|yes|sure|nah|no|perfect|great|nice)?\W*"
    r"(?:let'?s\s+(?:go\s+with\s+that|do\s+(?:it|that))|lock\s+it\s+in|lock\s+it"
    r"|that'?s\s+the\s+one|i'?m\s+in|sold|go\s+with\s+(?:that|it)|works\s+for\s+me"
    r"|do\s+it)\W*$",
    re.I,
)


def _is_bare_verdict(clause: str) -> bool:
    return bool(_BARE_VERDICT_RE.match(clause.strip()))


#: A NEGATED SPAN IN HER OWN PROSE (board #22 finding 4). "think linen or light wool,
#: NOT A DARK BUSINESS SUIT" put a `suit` on the table from inside the negation — she
#: named it to rule it out. Lower severity than the phantom `dress` (these land
#: `unconsidered` rather than `rejected`) but the deterministic recap reads off these
#: rows, and `eura_proposed_last_turn` uses them as the referent for a bare "yeah".
_NEGATED_TAIL_RE = re.compile(r"\b(?:not|never|no)\s+(?:a|an|the|any)?\s*[^.!?;]*[.!?;]?\s*$", re.I)

#: A BRAND, NOT A GARMENT. "Rowing Blazers" is a label; the scan saw `blazers`. Mid-
#: sentence capitals in her prose are proper nouns almost without exception — she
#: writes garments in lower case and brands in title case — so a garment token
#: preceded by another capitalised word is a brand's second half.
_PROPER_NOUN_RE = re.compile(r"\b[A-Z][a-z]+\s+[A-Z][a-z]+\b")


def observe_eura_turn(
    states: dict[str, ItemState],
    eura_text: str,
    *,
    turn: int,
    occasion: str | None = None,
) -> list[str]:
    """Fold one EURA utterance into `states`. Returns the item keys she proposed.

    She never sets ownership or stance — she is guessing about his closet and this
    module's whole point is that her guess is not state. She only puts items on the
    table, which is what makes a bare "that works" next turn resolvable.
    """
    if not isinstance(eura_text, str) or not eura_text.strip():
        return []
    keys: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", eura_text):
        if _QUESTION_TAIL_RE.search(sentence):
            # "What shoes are you working with?" is not a proposal.
            continue
        # Mask the brand names and the negated tail before extracting: she is naming
        # those to identify a label or to rule a garment OUT, and neither is a piece
        # she is putting on the table.
        masked = _PROPER_NOUN_RE.sub(lambda m: "·" * len(m.group(0)), sentence)
        masked = _NEGATED_TAIL_RE.sub(lambda m: "·" * len(m.group(0)), masked)
        for phrase, _pos in extract_item_phrases(masked):
            st = _touch(states, phrase, turn=turn, raised_by="eura", occasion=occasion)
            if st is not None and st.key not in keys:
                keys.append(st.key)
    return keys


def purchase_claims_for_owned(text: str, states: dict[str, ItemState]) -> list[str]:
    """Sentences in `text` that tell the user to BUY something he said he owns.

    The A6 hard gate, and the reason the state model has to reach the transcript:
    "grab the polo" is only a defect once you know he said "I have a navy polo".

    Only a USER-stated `owned` counts (`raised_by == "user"`). She proposes items
    constantly; if her own mention could mark something owned, every second sentence
    would be a violation.
    """
    if not isinstance(text, str) or not text.strip() or not states:
        return []
    # A SEEDED CLOSET ITEM COUNTS. `user` is his words this session; `closet` is what
    # we already know he owns. Both are authoritative about ownership — telling him to
    # buy something sitting in his closet is the A6 failure exactly as much as telling
    # him to buy the thing he just said he had. Only HER guesses are excluded.
    owned_keys = {k for k, st in states.items() if st.ownership == OWNED and st.raised_by in ("user", RAISED_BY_CLOSET)}
    if not owned_keys:
        return []
    hits: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if not _PURCHASE_FRAME_RE.search(sentence):
            continue
        for phrase, _pos in extract_item_phrases(sentence):
            if _phrase_key(phrase) in owned_keys:
                hits.append(sentence.strip()[:160])
                break
    return hits


def dropped_user_items(states: dict[str, ItemState]) -> list[str]:
    """Items the USER named that Eura has never picked up (A6's uptake half)."""
    return [
        st.name
        for st in states.values()
        if st.raised_by == "user" and st.stance == UNCONSIDERED and st.ownership == OWNED
    ]


def recap_items(states: dict[str, ItemState], occasion: str | None = None) -> list[ItemState]:
    """The pieces that belong in a final recap (A5), in the order they were settled.

    Accepted and not rejected. Scoped to `occasion` when one is given, so a
    two-occasion session doesn't read the wedding blazer back as part of the dinner.
    """
    out = [st for st in states.values() if st.stance == ACCEPTED]
    if occasion:
        out = [st for st in out if not st.occasion or st.occasion == occasion]
    return sorted(out, key=lambda s: (s.last_turn, s.first_turn))


def render_recap(states: dict[str, ItemState], occasion: str | None = None) -> str:
    """A5 — the recap as a spoken sentence, or '' if there is nothing settled yet.

    A pure function over state with unit tests, and the last-resort floor behind the
    validity check: if the rewriter chain empties a turn, this is a true sentence we
    can always say, because it is made of things he told us.
    """
    items = recap_items(states, occasion)
    if not items:
        return ""
    names = []
    for st in items:
        if st.name not in names:
            names.append(st.name)
    if len(names) == 1:
        body = names[0]
    else:
        body = ", ".join(names[:-1]) + " and " + names[-1]
    return f"Locked: {body}."


def state_summary(states: dict[str, ItemState]) -> dict:
    """The projection the prompt and the harness transcript both read.

    Five buckets, because they are five different instructions to the model: what he
    HAS (use it), what he's TOLD YOU HE DOESN'T have (don't build on it as if he does),
    what he's DECLINED (don't put it back), what he actually needs to BUY (the only
    shopping that is warranted), and what he raised that she has not engaged with (the
    `dropped` failure, visible before it ships rather than after).

    `not_owned` and `needs_purchase` are NOT the same bucket and the difference is the
    whole model: "I don't own a field jacket" is an absence, and it only becomes a
    shopping list once he has also agreed he wants one. A first live run had the field
    jacket correctly recorded as `not_owned` and invisible in every projection, because
    only `needs_purchase` was rendered — so she could still build the outfit around a
    jacket he had just told her he did not have.
    """
    owned, missing, rejected, buy, unengaged = [], [], [], [], []
    for st in states.values():
        if st.stance == REJECTED:
            rejected.append(st.name)
            continue
        if st.needs_purchase:
            buy.append(st.name)
        if st.ownership == NOT_OWNED:
            missing.append(st.name)
        if st.ownership == OWNED:
            owned.append(st.name)
            if st.raised_by == "user" and st.stance == UNCONSIDERED:
                unengaged.append(st.name)
    return {
        "owns": owned,
        "not_owned": missing,
        "rejected": rejected,
        "needs_purchase": buy,
        "unengaged": unengaged,
        "accepted": [st.name for st in recap_items(states)],
    }


def states_from_snapshot(rows: Iterable[dict]) -> dict[str, ItemState]:
    """Rebuild the map from `to_dict()` rows. For tests and for replay fixtures."""
    out: dict[str, ItemState] = {}
    for row in rows or []:
        if not isinstance(row, dict) or not row.get("key"):
            continue
        out[row["key"]] = ItemState(
            name=row.get("name") or "",
            key=row["key"],
            ownership=row.get("ownership") or UNKNOWN,
            stance=row.get("stance") or UNCONSIDERED,
            occasion=row.get("occasion"),
            rejection_scope=row.get("rejection_scope"),
            first_turn=int(row.get("first_turn") or 0),
            last_turn=int(row.get("last_turn") or 0),
            raised_by=row.get("raised_by") or "eura",
            evidence=row.get("evidence") or "",
        )
    return out


#: Convenience for the controller: the in_session_state key this module owns.
ITEM_STATE_KEY = "item_state"
PROPOSED_KEY = "eura_proposed_last_turn"
